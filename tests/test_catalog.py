"""Exercise static registry exports and HTTPS commands without opening a socket."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import ssl
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import cli
from gordon import catalog, packages
from gordon.project import fingerprint


REPO = Path(__file__).resolve().parents[1]
URL = "https://packages.invalid:8443/public/gordon/"


class Response(io.BytesIO):
    def __init__(self, data, status=200, length=None):
        super().__init__(data)
        self.status = status
        self.length = length

    def getheader(self, name):
        return self.length if name == "Content-Length" else None


def contents(directory):
    return {p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*") if p.is_file()}


def archive(entries):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as stream:
        for path, kind, data in entries:
            info = tarfile.TarInfo(path)
            info.type = kind
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                info.linkname = "../outside"
            info.size = len(data)
            stream.addfile(info, io.BytesIO(data))
    return output.getvalue()


@unittest.skipUnless((REPO / "bin/gordonc").is_file(), "native compiler has not been built")
class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon catalog "))).resolve()
        self.enterContext(chdir(self.root))
        self.registry = self.root / "local registry"
        self.site = self.root / "static files"
        self.index = self.site / "index.json"
        self.enterContext(patch.dict(os.environ, GORDONC=str(REPO / "bin/gordonc")))
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("unexpected network")))
        self.connect = self.enterContext(patch("http.client.HTTPSConnection"))
        self.connection = self.connect.return_value
        self.connection.getresponse.side_effect = self.response
        self.requests = []

    def response(self):
        host, port = self.connect.call_args.args
        self.assertEqual((host, port), ("packages.invalid", 8443))
        context = self.connect.call_args.kwargs["context"]
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertGreater(self.connect.call_args.kwargs["timeout"], 0)
        method, path = self.connection.request.call_args.args
        self.assertEqual(method, "GET")
        self.assertTrue(path.startswith("/public/gordon/"))
        filename = path.removeprefix("/public/gordon/")
        self.assertNotIn("/", filename)
        self.requests.append(filename)
        data = (self.site / filename).read_bytes()
        return Response(data, length=str(len(data)))

    def cli(self, *args, cwd=None, status=0):
        stdout, stderr = io.StringIO(), io.StringIO()
        with chdir(cwd or self.root), redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                result = cli.main(list(map(str, args)))
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, status, f"{args}\n{stdout.getvalue()}\n{stderr.getvalue()}")
        return stderr.getvalue() if status else stdout.getvalue()

    def create(self, name, *, binary=False):
        self.cli("new", name, "--bin" if binary else "--lib")
        return self.root / name

    def publish(self, package, *versions):
        manifest = package / "gordon.toml"
        template = manifest.read_text()
        for version in versions or ["0.1.0"]:
            manifest.write_text(template.replace('version = "0.1.0"', f'version = "{version}"'))
            self.cli("publish", "--registry", self.registry, cwd=package)

    def export(self):
        self.cli("index", "--registry", self.registry, "--output", self.site)

    def test_reproducible_complete_snapshot_and_atomic_failure(self):
        lib = self.create("numbers")
        (lib / "src/算法.gd").write_text("fn answer() -> i64 { return 42; }")
        (lib / "README.md").write_text("source docs")
        (lib / "secret").write_text("excluded")
        self.publish(lib, "1.2.10", "1.2.9")
        self.export()
        first = contents(self.site)
        local = self.registry / "numbers/1.2.10/package"
        for file in local.rglob("*.gd"):
            os.utime(file, (1, 1))
            file.chmod(0o755)
        self.cli("index", "--registry", self.registry, "--output", "second")
        self.assertEqual(contents(self.root / "second"), first)
        with tarfile.open(self.site / "numbers-1.2.10.tar.gz") as stream:
            self.assertEqual({str(Path(m.name).relative_to("numbers-1.2.10")):
                              stream.extractfile(m).read() for m in stream}, contents(local))
            self.assertFalse(any(m.mode & 0o111 for m in stream))
        self.assertFalse((local / "secret").exists())
        self.cli("index", "--registry", self.registry, "--output", self.site, status=1)
        self.cli("index", "--registry", self.registry, "--output", local / "snapshot", status=1)
        self.assertFalse((local / "snapshot").exists())
        (local / "src/lib.gd").write_text("changed")
        self.assertIn("checksum", self.cli("index", "--registry", self.registry,
                                          "--output", "partial", status=1))
        self.assertFalse((self.root / "partial").exists())
        self.assertEqual(contents(self.site), first)
        self.connect.assert_not_called()

    def test_index_rechecks_the_bytes_archived_after_local_validation(self):
        self.publish(self.create("numbers"))
        write_archive = packages.write_archive

        def change_before_copy(output, prefix, root, files, **kwargs):
            (root / "src/lib.gd").write_text("fn changed() {}")
            write_archive(output, prefix, root, files, **kwargs)

        with patch.object(packages, "write_archive", change_before_copy):
            error = self.cli("index", "--registry", self.registry, "--output", self.site, status=1)
        self.assertIn("checksum", error)
        self.assertFalse(self.site.exists())

    def test_failed_first_add_preserves_an_unmanaged_lock_and_existing_directories(self):
        self.publish(self.create("numbers"))
        self.export()
        app = self.create("app")
        (app / "gordon.lock").write_bytes(b"keep")
        before = contents(app)
        for existing in (False, True):
            if existing:
                (app / "vendor").mkdir()
            error = self.cli("add", "numbers@0.1.0", "--registry", URL, cwd=app, status=1)
            self.assertIn("unrecognized", error)
            self.assertEqual(contents(app), before)
            self.assertEqual((app / "vendor").exists(), existing)

    def test_search_selects_no_archive_and_dev_builds_offline_with_transitive_sources(self):
        common = self.create("common")
        numbers = self.create("numbers")
        self.cli("add", "--path", common, cwd=numbers)
        (numbers / "src/lib.gd").write_text("fn answer() -> i64 { return common_answer(); }")
        self.publish(numbers, "1.2.10", "1.2.9", "1.3.0", "2.0.0")
        self.export()
        doc = json.loads(self.index.read_bytes())
        doc["releases"].reverse()
        self.index.write_text(json.dumps(doc))
        result = self.cli("search", "NuM", "--registry", URL)
        self.assertEqual(result, self.cli("search", "--registry", self.registry))
        self.assertEqual(self.requests, ["index.json"])
        app = self.create("app", binary=True)
        (app / "src/main.gd").write_text("fn main() { println(answer()); }")
        self.cli("dev", "-c", f"add numbers@~1.2.8 --registry {URL}", "-c", "check --locked", cwd=app)
        self.assertEqual(self.requests, ["index.json", "index.json", "numbers-1.2.10.tar.gz"])
        self.site.rename(self.root / "offline")
        self.registry.rename(self.root / "moved")
        self.connect.reset_mock()
        self.cli("update", cwd=app)
        self.cli("build", "--locked", cwd=app)
        tree = self.cli("tree", "--locked", cwd=app)
        self.assertIn("vendor/numbers-1.2.10", tree)
        self.assertIn("vendor/common-0.1.0", tree)
        for name in ("gordon.toml", "gordon.lock"):
            self.assertNotIn(URL, (app / name).read_text())
        self.connect.assert_not_called()

    def test_workspace_pins_one_download_for_all_selected_members(self):
        self.publish(self.create("lib"), "1.0.0", "1.10.0", "1.9.0", "2.0.0")
        self.export()
        members = [self.create(name) for name in ("first", "second")]
        for root in members:
            self.cli("add", "lib@1.0.0", "--registry", self.registry, cwd=root)
        (self.root / "gordon.toml").write_text('[workspace]\nmembers = ["first", "second"]\n')
        self.cli("update", "lib@^1.0.1", "--registry", URL, "--workspace", cwd=members[0])
        self.assertEqual(self.requests, ["index.json", "lib-1.10.0.tar.gz"])
        for root in members:
            self.assertIn("lib v1.10.0", self.cli("tree", "--locked", cwd=root))
        self.cli("update", "lib@1.0.0", "--registry", URL, "--package", "second")
        self.assertIn("lib v1.0.0", self.cli("tree", "--locked", cwd=members[1]))
        self.assertIn("lib v1.10.0", self.cli("tree", "--locked", cwd=members[0]))

    def test_install_builds_source_without_running_or_overwriting_it(self):
        app = self.create("app", binary=True)
        (app / "src/main.gd").write_text('fn main() { write_file("ran", "yes"); }')
        self.publish(app)
        self.export()
        install = ("install", "app@0.1.0", "--locked", "--registry", URL, "--root", "prefix")
        self.cli(*install)
        self.assertEqual(self.requests, ["index.json", "app-0.1.0.tar.gz"])
        prefix = self.root / "prefix"
        self.assertTrue(os.access(prefix / "bin/app", os.X_OK))
        installed = contents(prefix)
        self.cli(*install, status=1)
        self.assertEqual(contents(prefix), installed)
        self.assertFalse((self.root / "ran").exists())
        self.cli("uninstall", "app", "--root", prefix)
        self.assertEqual(contents(prefix), {})

    def test_reject_non_https_and_credentials_before_any_request_or_local_edit(self):
        library = self.create("lib")
        before = contents(library)
        for value in ("http://packages.invalid", "file:///tmp/site", "ftp://packages.invalid"):
            self.cli("search", "--registry", value, status=2)
        for value in ("https:///path", "https://user:secret@host/", "https://host/?secret",
                      "https://host/#secret", "https://host:99999", "https://host/\nsecret"):
            error = self.cli("search", "--registry", value, status=1)
            self.assertNotIn("secret", error)
        self.cli("publish", "--registry", URL, cwd=library, status=2)
        self.cli("index", "--registry", URL, "--output", "site", status=2)
        self.cli("index", "--registry", library, "--output", URL, status=2)
        self.cli("add", "lib@latest", "--registry", URL, cwd=library, status=1)
        self.assertEqual(contents(library), before)
        self.connect.assert_not_called()

    def test_failed_transport_rejects_redirect_truncation_and_oversized_downloads(self):
        app = self.create("app", binary=True)
        self.cli("build", cwd=app)
        before = contents(app)
        empty = b'{"version":1,"releases":[]}'
        for response in (Response(empty, status=302), Response(empty, status=404),
                         Response(empty, length=str(len(empty) + 1)),
                         Response(empty, length=str(catalog.MAX_INDEX + 1)),
                         Response(b" " * (catalog.MAX_INDEX + 1)), TimeoutError("timeout"),
                         ssl.SSLCertVerificationError("untrusted")):
            with self.subTest(response=response):
                self.connection.getresponse.side_effect = [response]
                self.connect.reset_mock()
                self.cli("add", "numbers@0.1.0", "--registry", URL, cwd=app, status=1)
                self.connect.assert_called_once()
                self.connection.close.assert_called_once()
                self.assertEqual(contents(app), before)
                self.assertFalse((app / "vendor").exists())

    def test_invalid_or_ambiguous_indexes_never_trigger_archive_requests(self):
        self.publish(self.create("numbers"))
        self.export()
        entry = json.loads(self.index.read_bytes())["releases"][0]
        app = self.create("app")
        docs = ['{"version":1,"version":1,"releases":[]}', '[]', 'null', '{',
                '{"version":true,"releases":[]}', '{"version":2,"releases":[]}']
        for invalid in (None, [], entry, dict(entry, size=True), dict(entry, size=catalog.MAX_ARCHIVE + 1),
                        dict(entry, name="../escape"), dict(entry, version="0.1.00"),
                        dict(entry, sha256="abc"), dict(entry, url="https://other.invalid"),
                        dict(entry, kind="plugin")):
            docs.append(json.dumps({"version": 1, "releases": [entry, invalid]}))
        for doc in docs:
            with self.subTest(doc=doc):
                self.index.write_text(doc)
                self.requests.clear()
                self.cli("add", "numbers@0.1.0", "--registry", URL, cwd=app, status=1)
                self.assertEqual(self.requests, ["index.json"])
        self.assertFalse((app / "vendor").exists())

    def test_broken_winner_never_falls_back_or_changes_project_or_artifacts(self):
        self.publish(self.create("numbers"), "0.1.0", "0.1.1")
        self.export()
        app = self.create("app", binary=True)
        self.cli("add", "numbers@0.1.0", "--registry", URL, cwd=app)
        self.cli("build", "--locked", cwd=app)
        before = contents(app)
        doc = json.loads(self.index.read_bytes())
        item = doc["releases"][-1]
        for key, value in (("sha256", "0" * 64), ("checksum", "0" * 64), ("kind", "bin"),
                           ("size", item["size"] + 1)):
            with self.subTest(field=key):
                doc["releases"][-1] = dict(item, **{key: value})
                self.index.write_text(json.dumps(doc))
                self.requests.clear()
                self.cli("update", "numbers@^0.1.0", "--registry", URL, cwd=app, status=1)
                self.assertEqual(self.requests, ["index.json", "numbers-0.1.1.tar.gz"])
                self.assertEqual(contents(app), before)

    def test_archive_and_index_digests_do_not_bypass_lock_identity_or_confinement(self):
        self.publish(self.create("numbers"))
        self.export()
        app = self.create("app")
        before = contents(app)
        doc = json.loads(self.index.read_bytes())
        source = self.registry / "numbers/0.1.0/package"
        original = (source / "gordon.toml").read_text()
        for filename, change, error in (("gordon.toml", original.replace("numbers", "another"), "identity"),
                                        ("gordon.toml", original + 'other = {path = ".."}\n', "escapes"),
                                        ("gordon.lock", "", "unrecognized")):
            with self.subTest(filename=filename, change=change):
                (source / "gordon.toml").write_text(original)
                (source / filename).write_text(change)
                files = sorted(p for p in source.rglob("*") if p.is_file())
                data = archive([(f"numbers-0.1.0/{p.relative_to(source)}", tarfile.REGTYPE, p.read_bytes())
                                for p in files])
                (self.site / "numbers-0.1.0.tar.gz").write_bytes(data)
                doc["releases"][0].update(size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                                          checksum=fingerprint(files, source))
                self.index.write_text(json.dumps(doc))
                failure = self.cli("add", "numbers@0.1.0", "--registry", URL, cwd=app, status=1)
                self.assertIn(error, failure)
                self.assertEqual(contents(app), before)

    def test_legacy_catalog_release_verifies_and_imports_canonically(self):
        release = self.registry / "oldlib/0.1.0"
        source = release / "package"
        (source / "src").mkdir(parents=True)
        (source / "gordan.toml").write_text('[package]\nname = "oldlib"\nversion = "0.1.0"\n\n[dependencies]\n')
        (source / "gordan.lock").write_text(
            "# Generated by Gordan. Commit this file with your project.\n"
            'version = 1\n\n[[package]]\nname = "oldlib"\nversion = "0.1.0"\n'
            'kind = "lib"\npath = "."\ndependencies = []\n'
        )
        (source / "src/lib.gd").write_text("fn oldlib_answer() -> i64 { return 42; }\n")
        files = sorted((p for p in source.rglob("*") if p.is_file()), key=lambda p: p.parts)
        (release / "sha256").write_text(fingerprint(files, source) + "\n")
        self.export()
        app = self.create("app", binary=True)
        self.cli("add", "oldlib@0.1.0", "--registry", URL, cwd=app)
        self.assertTrue((app / "vendor/oldlib-0.1.0/gordon.toml").is_file())
        self.cli("check", "--locked", cwd=app)


class ArchiveTests(unittest.TestCase):
    def test_unpack_refuses_escaping_paths_links_devices_and_conflicts_in_either_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            outside = Path(temporary) / "outside"
            outside.write_text("untouched")
            bad = [(name, tarfile.REGTYPE, b"bad") for name in
                   (str(outside), "other/src/a", "pkg/../outside", "pkg/./file", "pkg/a//b",
                    "pkg/tool./data", "pkg/src /unit.gd", "pkg/NUL.c", "pkg/D:module.h", "pkg/a?.gd",
                    "pkg/a/../../outside", "pkg/..\\outside", "pkg/" + "a/" * 33 + "b")]
            bad.extend(("pkg/file", kind, b"") for kind in
                       (tarfile.LNKTYPE, tarfile.SYMTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE,
                        tarfile.BLKTYPE, tarfile.DIRTYPE, tarfile.CONTTYPE))
            file = ("pkg/file", tarfile.REGTYPE, b"contents")
            child = ("pkg/file/nested", tarfile.REGTYPE, b"other")
            cases = [[entry] for entry in bad] + [[file, file], [file, child], [child, file]]
            for entries in cases:
                with self.subTest(entries=entries), tempfile.TemporaryDirectory(dir=temporary) as root:
                    with self.assertRaises((ValueError, OSError)):
                        catalog._unpack(archive(entries), Path(root), "pkg")
                    self.assertEqual(outside.read_text(), "untouched")

    def test_archive_limits_and_truncated_or_concatenated_streams(self):
        data = archive([("pkg/src/lib.gd", tarfile.REGTYPE, b"a" * 50000)])
        for raw, limits in ((data[:-1], {}), (data + data, {}), (b"bad gzip", {}),
                            (data, {"MAX_TAR": 4096}), (data, {"MAX_FILES": 0})):
            with tempfile.TemporaryDirectory() as root, self.assertRaises(ValueError):
                if limits:
                    with patch.multiple(catalog, **limits):
                        catalog._unpack(raw, Path(root), "pkg")
                else:
                    catalog._unpack(raw, Path(root), "pkg")


if __name__ == "__main__":
    unittest.main()
