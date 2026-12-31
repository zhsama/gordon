"""Reproducible static registries and explicitly requested HTTPS downloads."""

from __future__ import annotations

import hashlib
import json
import re
import tarfile
import tempfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import packages, registry
from .artifacts import directory_lock
from .project import LEGACY_MANIFEST, MANIFEST, VERSION, Project, canonical, check_name, portable_path, regular_file

MAX_INDEX = 2 << 20
MAX_ARCHIVE = 16 << 20
MAX_TAR = 64 << 20
MAX_FILES = 1024
MAX_MANIFEST = 256 << 10


@dataclass(frozen=True)
class Release:
    name: str
    version: str
    kind: str
    size: int
    sha256: str
    checksum: str

    def __post_init__(self) -> None:
        check_name(self.name)
        if (not isinstance(self.version, str) or not VERSION.fullmatch(self.version)
                or len(self.prefix) > 128 or self.kind not in ("lib", "bin")
                or type(self.size) is not int or not 0 < self.size <= MAX_ARCHIVE
                or not all(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
                           for value in (self.sha256, self.checksum))):
            raise ValueError("invalid catalog release metadata or size")

    @property
    def prefix(self) -> str:
        return f"{self.name}-{self.version}"


def _member(name: str, size: int, prefix: str) -> Path:
    parts = name.split("/")
    if (not 2 <= len(parts) <= 33 or parts[0] != prefix or not portable_path(parts)
            or not 0 <= size <= MAX_TAR or (parts[-1] in {MANIFEST, LEGACY_MANIFEST} and size > MAX_MANIFEST)):
        raise ValueError(f"invalid catalog member path or size: {name!r}")
    return Path(*parts[1:])


def _archive(project: Project, directory: Path) -> Release:
    pkg = project.package
    prefix = f"{pkg.name}-{pkg.version}"
    archive = directory / f"{prefix}.tar.gz"
    files = registry.release_files(pkg.root)
    if len(files) > MAX_FILES or sum(path.stat().st_size for path in files) > MAX_TAR:
        raise ValueError(f"catalog archive too large: {prefix}")
    checksum = regular_file(pkg.root.parent / "sha256").read_text("ascii").strip()
    packages.write_archive(archive, prefix, pkg.root, files, ustar=True)
    with archive.open("rb") as stream:
        data = stream.read(MAX_ARCHIVE + 1)
    entry = Release(pkg.name, pkg.version, pkg.kind, len(data), hashlib.sha256(data).hexdigest(), checksum)
    # Verify the bytes we will serve, including any changes during archiving.
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        _verify(data, Path(temporary), entry)
    return entry


def export(source: Path, output: Path) -> None:
    if output.is_symlink() or output.exists():
        raise ValueError(f"destination already exists: {output}")
    output = canonical(output, strict=False)
    if output.is_relative_to(canonical(source)):
        raise ValueError("catalog output must be outside the registry")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        staging = Path(temporary) / "catalog"
        staging.mkdir()
        entries = [asdict(_archive(project, staging)) for project in registry.releases(source, strict=True)]
        data = json.dumps({"version": 1, "releases": entries}, separators=(",", ":")) + "\n"
        if len(data) > MAX_INDEX:
            raise ValueError("catalog index too large")
        (staging / "index.json").write_text(data, "ascii")
        with directory_lock(output.parent):
            if output.is_symlink() or output.exists():
                raise ValueError(f"destination already exists: {output}")
            staging.rename(output)
    print(f"Indexed {len(entries)} releases in {output}")


def _get(base: str, filename: str, limit: int) -> bytes:
    from http.client import HTTPException, HTTPSConnection
    import ssl

    try:
        url = urlsplit(base)
        port = url.port
    except ValueError:
        raise ValueError("invalid HTTPS registry URL") from None
    if (url.scheme != "https" or not url.hostname or port == 0 or url.netloc.endswith(":")
            or "@" in url.netloc or "%" in url.netloc or not base.isascii()
            or not base.isprintable() or any(c in base for c in " ?#\\")):
        raise ValueError("expected an HTTPS registry URL without credentials, query or fragment")

    # Direct HTTPS requests have no redirect, proxy, cookie or authentication handlers.
    connection = HTTPSConnection(url.hostname, port, timeout=15, context=ssl.create_default_context())
    try:
        connection.request("GET", f"{url.path.rstrip('/')}/{filename}")
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"cannot download {filename}: HTTP {response.status}")
            length = response.getheader("Content-Length")
            if length is not None and (not length.isdecimal() or int(length) > limit):
                raise ValueError(f"invalid or excessive Content-Length for {filename}")
            data = response.read(limit + 1)
            if len(data) > limit or (length is not None and len(data) != int(length)):
                raise ValueError(f"invalid download size for {filename}")
            return data
    except HTTPException as exc:
        raise ValueError(f"cannot download {filename}: invalid HTTP response") from exc
    finally:
        connection.close()


def _object(pairs: list) -> dict:
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate field in catalog index")
    return result


def _index(base: str) -> dict[str, dict[str, Release]]:
    data = _get(base, "index.json", MAX_INDEX)
    try:
        doc = json.loads(data.decode("utf-8"), object_pairs_hook=_object)
        if (not isinstance(doc, dict) or doc.keys() != {"version", "releases"}
                or type(doc["version"]) is not int or doc["version"] != 1
                or not isinstance(doc["releases"], list)):
            raise ValueError("invalid or unsupported catalog index")
        result = {}
        for record in doc["releases"]:
            entry = Release(**record)
            versions = result.setdefault(entry.name, {})
            if entry.version in versions:
                raise ValueError(f"duplicate release in catalog: {entry.prefix}")
            versions[entry.version] = entry
        return result
    except (TypeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("invalid catalog index") from exc


def search(base: str, query: str) -> None:
    for name, versions in sorted(_index(base).items()):
        if query.casefold() in name.casefold():
            for version in sorted(versions, key=registry.version_key):
                print(f"{name}@{version} ({versions[version].kind})")


def _unpack(data: bytes, root: Path, prefix: str) -> None:
    try:
        gzip = zlib.decompressobj(wbits=31)
        raw = gzip.decompress(data, MAX_TAR + 1)
        if not gzip.eof or gzip.unused_data or len(raw) > MAX_TAR or len(raw) % 512:
            raise ValueError("invalid or oversized catalog archive")
        # Decode only regular USTAR headers. Do not interpret extension records
        # (including sparse files) or let the archive set permissions or links.
        offset = 0
        for count in range(MAX_FILES + 1):
            block = raw[offset:offset + 512]
            if block == bytes(512):
                if len(raw) - offset < 1024 or raw.count(0, offset) != len(raw) - offset:
                    raise ValueError("invalid catalog archive trailer")
                return
            info = tarfile.TarInfo.frombuf(block, encoding="utf-8", errors="strict")
            if count == MAX_FILES or info.type != tarfile.REGTYPE or info.linkname:
                raise ValueError("expected only regular files within catalog limits")
            path = root / _member(info.name, info.size, prefix)
            offset += 512
            if offset + info.size > len(raw):
                raise ValueError("truncated catalog archive")
            # The root is private and empty. Exclusive creation also rejects
            # duplicate names and file/directory conflicts in either order.
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(memoryview(raw)[offset:offset + info.size])
            offset += (info.size + 511) // 512 * 512
    except (zlib.error, tarfile.TarError, OverflowError) as exc:
        raise ValueError("invalid catalog archive") from exc


def _verify(data: bytes, source: Path, entry: Release) -> Project:
    _unpack(data, source, entry.prefix)
    try:
        project = registry.verify(source, entry.name, entry.version, entry.checksum)
    except RecursionError as exc:
        raise ValueError("catalog package nesting is too deep") from exc
    if project.package.kind != entry.kind:
        raise ValueError(f"unexpected package kind for {entry.name}@{entry.version}")
    return project


@contextmanager
def download(base: str, spec: str) -> Iterator[Project]:
    """Keep the verified source tree private and alive until the command completes."""
    available = {}

    def versions(name: str) -> dict[str, Release]:
        available.update(_index(base).get(name, {}))
        if not available:
            raise ValueError(f"package {name} not found in {base}")
        return available

    name, version = registry.select(base, spec, versions)
    entry = available[version]
    data = _get(base, entry.prefix + ".tar.gz", entry.size)
    if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
        raise ValueError(f"archive checksum mismatch for {name}@{version}")
    with tempfile.TemporaryDirectory(prefix="gordon-catalog-") as temporary:
        yield _verify(data, Path(temporary), entry)
