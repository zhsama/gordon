"""Exercise simultaneous project commands at explicit compiler and program barriers."""

import os
import select
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from gordan.artifacts import clean, generate

TOOLS = Path(__file__).resolve().parents[1] / "tools"
CLI = [sys.executable, TOOLS / "cli.py"]

COMPILER = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path

if os.environ.get("PAUSE") == "compile":
    print("compiling", flush=True)
    input()
source = Path(sys.argv[-1]).read_text()
output = Path(sys.argv[sys.argv.index("-o") + 1])
output.write_text("""#!/usr/bin/env python3
import os, sys
if os.environ.get("PAUSE") == "program":
    print("running", flush=True)
    sys.stdin.readline()
print(%r)
""" % ("compiler A: " + source))
output.chmod(0o755)
'''

# Report real contention before blocking so the test can release the first writer.
WAITER = r'''
import fcntl, sys
from cli import main

flock = fcntl.flock
def observed(fd, operation):
    try:
        flock(fd, operation | fcntl.LOCK_NB)
    except BlockingIOError:
        print("waiting", flush=True)
        flock(fd, operation)
fcntl.flock = observed
sys.exit(main(sys.argv[1:]))
'''


_CLI_RUNNER = "import sys; sys.path.insert(0, sys.argv[1]); import cli; sys.exit(cli.main(sys.argv[2:]))"


def _readline_timeout(stream, timeout: float = 15.0) -> str:
    lines: list[str] = []
    reader = threading.Thread(target=lambda: lines.append(stream.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    if reader.is_alive():
        raise TimeoutError(f"timed out after {timeout}s waiting for child output")
    return lines[0]


def _assert_directory_lock_contended(case: unittest.TestCase, directory: Path) -> None:
    if os.name == "nt":
        from gordan import artifacts

        info = directory.lstat()
        name = rf"Global\Gordan.{info.st_dev:x}.{info.st_ino:x}"
        handle = artifacts._kernel32.CreateMutexW(None, False, name)
        case.assertTrue(handle)
        try:
            case.assertEqual(artifacts._kernel32.WaitForSingleObject(handle, 0), 0x102)
        finally:
            artifacts._kernel32.CloseHandle(handle)
        return
    import fcntl

    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with case.assertRaises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        os.close(fd)


def _assert_virtual_workspace_does_not_wait_on_root_lock(
    case: unittest.TestCase, root: Path, env: dict[str, str] | None = None
) -> None:
    ws = root / "ws_locked"
    (ws / "app/src").mkdir(parents=True)
    (ws / "app/gordan.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n')
    (ws / "app/src/main.gd").write_text("fn main() {}\n")
    (ws / "gordan.toml").write_text('[workspace]\nmembers = ["app"]\n')
    unlisted = ws / "unlisted"
    unlisted.mkdir()

    holder = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from gordan.artifacts import directory_lock
with directory_lock(Path.cwd()):
    print("locked", flush=True)
    sys.stdin.read(1)
"""
    run_env = dict(os.environ if env is None else env)
    with subprocess.Popen([sys.executable, "-c", holder, str(TOOLS)], cwd=ws, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as lock_holder:
        try:
            case.assertEqual(_readline_timeout(lock_holder.stdout, 15.0), "locked\n")
            _assert_directory_lock_contended(case, ws)
            cases = [
                (("build",), ws),
                (("build",), unlisted),
                (("check",), ws),
                (("test", "--list"), ws),
                (("bench", "--list"), ws),
                (("lock",), ws),
                (("clean",), ws),
            ]
            for cmd, cwd in cases:
                try:
                    result = subprocess.run([sys.executable, "-c", _CLI_RUNNER, str(TOOLS), *cmd],
                                            cwd=cwd, env=run_env, capture_output=True, text=True, timeout=15)
                except subprocess.TimeoutExpired:
                    case.fail(f"{cmd} in {cwd.name} waited on locked virtual workspace root")
                case.assertEqual(result.returncode, 1, f"{cmd}: {result.stdout}{result.stderr}")
                case.assertIn("is a virtual workspace", result.stderr, cmd)
                case.assertNotIn("Traceback", result.stderr, cmd)
            case.assertIsNone(lock_holder.poll())
            _, holder_err = lock_holder.communicate("x", timeout=10)
            case.assertEqual(lock_holder.returncode, 0, holder_err)
        finally:
            if lock_holder.poll() is None:
                lock_holder.kill()


def _assert_member_manifest_deleted_mid_build(
    case: unittest.TestCase, root: Path, compiler: Path | None = None, env: dict[str, str] | None = None
) -> None:
    ws = root / "ws_member"
    app = ws / "app"
    (app / "src").mkdir(parents=True)
    manifest = app / "gordan.toml"
    manifest.write_text('[package]\nname = "app"\nversion = "0.1.0"\n')
    (app / "src/main.gd").write_text("original")
    (ws / "gordan.toml").write_text('[workspace]\nmembers = ["app"]\n')

    run_env = dict(os.environ if env is None else env)
    if os.name == "nt":
        impl = ws / "gordanc_impl.py"
        impl.write_text(COMPILER, encoding="utf-8")
        shim = ws / "gordanc.cmd"
        shim.write_bytes(b'@echo off\r\n"%GORDAN_TEST_PY%" "%~dp0gordanc_impl.py" %*\r\n')
        run_env["GORDANC"] = str(shim)
        run_env["GORDAN_TEST_PY"] = sys.executable
    elif compiler is not None:
        run_env["GORDANC"] = str(compiler)

    with subprocess.Popen([sys.executable, "-c", _CLI_RUNNER, str(TOOLS), "build"], cwd=app,
                          env=run_env | {"PAUSE": "compile"}, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as build:
        try:
            case.assertEqual(_readline_timeout(build.stdout, 15.0).strip(), "compiling")
            manifest.unlink()
            out, err = build.communicate("\n", timeout=15)
            case.assertEqual(build.returncode, 1, out + err)
            case.assertNotIn("Traceback", err)
            case.assertNotIn("is a virtual workspace", err)
            case.assertIn("gordan.toml", err)
        finally:
            if build.poll() is None:
                build.kill()


@unittest.skipUnless(os.name == "nt", "Windows directory mutexes")
class WindowsLockTests(unittest.TestCase):
    def test_directory_lock_waits_for_another_process_and_survives_its_exit(self):
        from gordan import artifacts

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        holder = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from gordan.artifacts import directory_lock
with directory_lock(Path.cwd()):
    print("locked", flush=True)
    sys.stdin.read(1)
"""
        wait = artifacts._kernel32.WaitForSingleObject

        def observed(handle, timeout):
            self.assertEqual(wait(handle, 0), 0x102)  # WAIT_TIMEOUT
            process.kill()
            process.wait(timeout=10)
            return wait(handle, min(timeout, 10_000))

        with subprocess.Popen([sys.executable, "-c", holder, TOOLS], cwd=root, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                self.assertEqual(process.stdout.readline(), "locked\n")
                with patch.object(artifacts._kernel32, "WaitForSingleObject", observed), \
                        artifacts.directory_lock(root):
                    self.assertIsNotNone(process.poll())
            finally:
                if process.poll() is None:
                    process.kill()
        self.assertEqual(list(root.iterdir()), [])

    def test_virtual_workspace_selection_errors_do_not_wait_on_root_lock(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        _assert_virtual_workspace_does_not_wait_on_root_lock(self, root)

    def test_member_manifest_deleted_mid_build_is_not_masked_by_parent_workspace(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        _assert_member_manifest_deleted_mid_build(self, root)


class ConcurrencyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.compiler = self.root / "gordanc"
        self.compiler.write_text(COMPILER)
        self.compiler.chmod(0o755)
        self.env = dict(os.environ, GORDANC=str(self.compiler), PYTHONPATH=str(TOOLS))
        self.cli("init", "--name", "app")
        self.source = self.root / "src/main.gd"
        self.source.write_text("original")
        self.output = self.root / "target/gordan/app"

    def cli(self, *args):
        result = subprocess.run([*CLI, *args], cwd=self.root, env=self.env, capture_output=True,
                                text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    @contextmanager
    def paused(self, barrier, *args, **env):
        cli = [sys.executable, "-c", WAITER] if barrier == "waiting" else CLI
        with subprocess.Popen([*cli, *args], cwd=self.root, env=self.env | env, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            try:
                self.assertTrue(select.select([process.stdout], [], [], 10)[0], args)
                self.assertEqual(process.stdout.readline().strip(), barrier, args)
                yield process
            finally:
                if process.poll() is None:
                    process.kill()

    def finish(self, process, status=0):
        out, err = process.communicate("\n", timeout=10)
        self.assertEqual(process.returncode, status, out + err)
        self.assertNotIn("Traceback", err)
        return out if not status else err

    def test_competing_builds_never_run_the_other_compiler_output(self):
        other = self.root / "other"
        other.write_text(COMPILER.replace("compiler A", "compiler B"))
        other.chmod(0o755)
        with self.paused("compiling", "run", PAUSE="compile") as first:
            with self.paused("waiting", "run", GORDANC=str(other)) as second:
                self.assertEqual(self.finish(first), "compiler A: original\n")
                self.assertEqual(self.finish(second), "compiler B: original\n")
        self.assertEqual(self.cli("run"), "compiler A: original\n")

    def test_clean_lock_and_dependency_edits_wait_for_build_and_read_latest_manifest(self):
        self.cli("new", "one", "--lib")
        self.cli("new", "two", "--lib")
        with self.paused("compiling", "build", PAUSE="compile") as build, ExitStack() as stack:
            commands = [("clean",), ("add", "one"), ("add", "two"), ("lock",)]
            waiting = [stack.enter_context(self.paused("waiting", *args)) for args in commands]
            self.finish(build)
            for process in waiting:
                self.finish(process)
        self.assertFalse(self.output.exists())
        tree = self.cli("tree", "--locked")
        self.assertIn("one v", tree)
        self.assertIn("two v", tree)

    def test_user_code_can_clean_without_affecting_later_suite_entries_and_iterations(self):
        self.source.write_text("fn test_a() {} fn test_b() {} fn bench_a() {}")
        for args in [("run",), ("test",), ("test", "--runner", sys.executable),
                     ("bench", "--iterations", "2")]:
            with self.subTest(args=args), self.paused("running", *args, PAUSE="program") as program:
                self.cli("clean")
                self.assertFalse(self.output.exists())
                result = self.finish(program)
                self.assertEqual(result.count("compiler A:"), 1 if args == ("run",) else 2)

    def test_uninstall_waits_for_installation_before_checking_ownership(self):
        prefix = self.root / "prefix"
        with self.paused("compiling", "install", "--root", prefix, PAUSE="compile") as install:
            with self.paused("waiting", "uninstall", "app", "--root", prefix) as uninstall:
                self.finish(install)
                self.finish(uninstall)
        self.assertEqual(list((prefix / "bin").iterdir()), [])

    def test_locked_install_rejects_a_dependency_edited_during_compilation(self):
        self.cli("new", "dep", "--lib")
        self.cli("add", "dep")
        lock = self.root / "gordan.lock"
        original = lock.read_bytes()
        prefix = self.root / "prefix"
        with self.paused("compiling", "install", "--locked", "--root", prefix, PAUSE="compile") as install:
            (self.root / "dep/src/lib.gd").write_text("changed")
            self.assertIn("changed during build", self.finish(install, 1))
        self.assertEqual(lock.read_bytes(), original)
        self.assertEqual(list((prefix / "bin").iterdir()), [])

    def test_changed_inputs_cannot_publish_a_wrong_cache_key(self):
        self.cli("build")
        original = self.output.read_bytes()
        for path in [self.source, self.compiler]:
            with self.subTest(path=path):
                self.source.write_text("needs rebuild")
                before = path.read_bytes()
                with self.paused("compiling", "build", PAUSE="compile") as build:
                    path.write_bytes(before + b"\n# changed\n")
                    self.assertIn("changed during build", self.finish(build, 1))
                self.assertEqual(self.output.read_bytes(), original)
                path.write_bytes(before)
                self.assertEqual(self.cli("run"), "compiler A: needs rebuild\n")
                self.source.write_text("original")
                self.cli("build")

    def test_new_source_during_build_invalidates_the_resolved_file_list(self):
        with self.paused("compiling", "build", PAUSE="compile") as build:
            (self.source.parent / "extra.gd").write_text("fn extra() {}")
            self.assertIn("changed during build", self.finish(build, 1))
        self.assertFalse(self.output.exists())
        self.cli("build")

    def test_user_file_created_or_edited_during_compilation_is_preserved(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    self.cli("build")
                    self.source.write_text("changed")
                with self.paused("compiling", "build", PAUSE="compile") as build:
                    self.output.write_text("mine")
                    self.finish(build, 1)
                self.assertEqual(self.output.read_text(), "mine")
                self.output.unlink()

    def test_interrupted_publish_recovers_the_generation_actually_on_disk(self):
        replace = Path.replace

        def interrupt(path, destination):
            if destination == self.output:
                if after:
                    replace(path, destination)
                raise KeyboardInterrupt
            return replace(path, destination)

        def build(value):
            return generate(self.root, "app", value * 64, lambda out: out.write_text(value))

        for after in (False, True):
            with self.subTest(after=after):
                build("a")
                with patch.object(Path, "replace", interrupt), self.assertRaises(KeyboardInterrupt):
                    build("b")
                self.assertEqual(self.output.read_text(), "b" if after else "a")
                self.assertEqual(build("a" if after else "b").read_text(), "a" if after else "b")
                self.assertEqual(clean(self.root), 1)

    def test_virtual_workspace_selection_errors_do_not_wait_on_root_lock(self):
        _assert_virtual_workspace_does_not_wait_on_root_lock(self, self.root, self.env)

    def test_member_manifest_deleted_mid_build_is_not_masked_by_parent_workspace(self):
        _assert_member_manifest_deleted_mid_build(self, self.root, None if os.name == "nt" else self.compiler, self.env)


if __name__ == "__main__":
    unittest.main()
