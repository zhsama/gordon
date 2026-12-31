"""Shared helpers for pinned upstream benchmark preparation (hashing, fetch, fixture guard, verification)."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "pins.json").read_text(encoding="utf-8"))
NET_ENV_KEYS = (
    "http_proxy", "https_proxy", "no_proxy",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR",
)
DEFAULT_JSON_FIXTURE = Path(PINS["json_fixture"]["default_path"])
JSON_BYTES = int(PINS["json_fixture"]["bytes"])
JSON_SHA256 = str(PINS["json_fixture"]["sha256"])


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_sha256(path: Path, expected: str, label: str) -> str:
    if not path.is_file():
        raise RuntimeError(f"missing {label}: {path}")
    actual = sha256_file(path)
    if actual != expected:
        raise RuntimeError(f"SHA-256 mismatch for {label} ({path}): got {actual}, expected {expected}")
    return actual


def parse_semver(text: str) -> str | None:
    m = re.search(r"\b(\d+\.\d+\.\d+)\b", text)
    return m.group(1) if m else None


def run_cmd(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        out = proc.stdout.decode("utf-8", "replace").strip()
        err = proc.stderr.decode("utf-8", "replace").strip()
        detail = "\n".join(s for s in (out, err) if s)[-1500:]
        raise RuntimeError(f"command failed (rc={proc.returncode}): {' '.join(cmd)}\n{detail}")
    return proc


def isolated_env(
    cache_dir: Path,
    *,
    path_str: str = "/usr/bin:/bin",
    ld_library_path: Path | None = None,
    extra: dict[str, str] | None = None,
    inherit_net: bool = False,
) -> dict[str, str]:
    home, tmp = cache_dir / "home", cache_dir / "tmp"
    home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": path_str,
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "XDG_CACHE_HOME": str(cache_dir / "xdg-cache"),
        "XDG_CONFIG_HOME": str(cache_dir / "xdg-config"),
        "XDG_DATA_HOME": str(cache_dir / "xdg-data"),
        "LC_ALL": "C",
        "LANG": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
    if inherit_net:
        for k in NET_ENV_KEYS:
            if k in os.environ:
                env[k] = os.environ[k]
    if ld_library_path is not None:
        env["LD_LIBRARY_PATH"] = str(ld_library_path)
    if extra:
        env.update(extra)
    return env


def generate_grace_json_payload() -> bytes:
    """Generate the 100,000-record zero-padded Grace JSON fixture (7,827,791 bytes)."""
    parts = ["["]
    for i in range(100_000):
        comma = "," if i else ""
        active = "true" if (i & 1) == 0 else "false"
        parts.append(
            f'{comma}{{"id":{i},"name":"user_{i:06d}","score":{(i * 37) % 10000},"active":{active},"tags":["a","b"]}}'
        )
    parts.append("]")
    data = "".join(parts).encode("utf-8")
    if len(data) != JSON_BYTES or sha256_bytes(data) != JSON_SHA256:
        raise RuntimeError("generated JSON fixture failed self-check")
    return data


def ensure_shared_json_fixture(fixture_path: Path) -> Path:
    """Ensure the shared Grace JSON fixture exists without ever overwriting a conflicting file."""
    if os.path.lexists(fixture_path):
        if fixture_path.is_symlink() or not fixture_path.is_file():
            raise RuntimeError(
                f"refusing to overwrite non-regular shared fixture path {fixture_path}; inspect or remove it manually"
            )
        actual_bytes, actual_sha = fixture_path.stat().st_size, sha256_file(fixture_path)
        if actual_bytes == JSON_BYTES and actual_sha == JSON_SHA256:
            return fixture_path
        raise RuntimeError(
            f"refusing to overwrite conflicting shared fixture {fixture_path}: "
            f"found {actual_bytes} B (sha256={actual_sha}), expected {JSON_BYTES} B (sha256={JSON_SHA256}; "
            "ichor run_3way_bench generates unpadded user_0 names). Remove or back up manually."
        )
    data = generate_grace_json_payload()
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".payload.json.", dir=str(fixture_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
        os.chmod(tmp_path, 0o644)
        try:
            # os.link publishes atomically and fails with EEXIST rather than clobbering.
            os.link(tmp_path, fixture_path)
        except FileExistsError:
            tmp_path.unlink(missing_ok=True)
            return ensure_shared_json_fixture(fixture_path)
    finally:
        tmp_path.unlink(missing_ok=True)
    return fixture_path


def _extract_tar_obj(tf: tarfile.TarFile, dst_dir: Path) -> None:
    dst_root = dst_dir.resolve()
    dst_root.mkdir(parents=True, exist_ok=True)
    members = tf.getmembers()
    for m in members:
        target = (dst_root / m.name).resolve()
        if target != dst_root and dst_root not in target.parents:
            raise RuntimeError(f"unsafe archive entry escapes destination: {m.name}")
        if m.issym() or m.islnk():
            lt = (target.parent / m.linkname).resolve()
            if lt != dst_root and dst_root not in lt.parents:
                raise RuntimeError(f"unsafe archive link escapes destination: {m.name} -> {m.linkname}")
    if hasattr(tarfile, "data_filter"):
        tf.extractall(dst_root, members=members, filter="data")
    else:
        tf.extractall(dst_root, members=members)


def safe_extract_tar(tar_path: Path, dst_dir: Path) -> None:
    with tarfile.open(tar_path, "r:gz") as tf:
        _extract_tar_obj(tf, dst_dir)


def fetch_url(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "gordon-upstream-prepare/1"})
        with urllib.request.urlopen(req, timeout=180) as resp, tmp_path.open("wb") as out:
            shutil.copyfileobj(resp, out)
        os.replace(tmp_path, dest)
    finally:
        tmp_path.unlink(missing_ok=True)


def ensure_release_binary(
    key: str,
    *,
    explicit_bin: Path | None,
    explicit_tar: Path | None,
    work_dir: Path,
    allow_fetch: bool,
    verify_bin_sha: bool = True,
) -> Path:
    spec = PINS["releases"][key]
    if explicit_bin is not None:
        bp = explicit_bin.resolve()
        if not bp.is_file() or not os.access(bp, os.X_OK):
            raise RuntimeError(f"explicit binary for {key} not executable: {bp}")
        if verify_bin_sha:
            verify_sha256(bp, spec["bin_sha256"], f"{key} binary")
        return bp
    dst_dir = work_dir / "toolchains" / key
    dst_bin = dst_dir / spec["bin_rel"]
    if dst_bin.is_file() and os.access(dst_bin, os.X_OK):
        if verify_bin_sha:
            verify_sha256(dst_bin, spec["bin_sha256"], f"{key} binary")
        return dst_bin
    tar_path = explicit_tar.resolve() if explicit_tar is not None else (work_dir / "downloads" / spec["filename"])
    if not tar_path.is_file():
        if not allow_fetch:
            raise RuntimeError(f"missing {key} toolchain; pass --fetch to download {spec['url']} or pass --*-bin / --*-tar")
        fetch_url(spec["url"], tar_path)
    verify_sha256(tar_path, spec["tar_sha256"], f"{key} archive")
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    safe_extract_tar(tar_path, dst_dir)
    os.chmod(dst_bin, os.stat(dst_bin).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    verify_sha256(dst_bin, spec["bin_sha256"], f"{key} binary")
    return dst_bin


def ensure_git_checkout(
    name: str,
    repo_url: str,
    commit: str,
    *,
    explicit_src: Path | None,
    work_dir: Path,
    cache_dir: Path,
    allow_fetch: bool,
) -> Path:
    if explicit_src is not None:
        src = explicit_src.resolve()
        if not src.is_dir():
            raise RuntimeError(f"explicit {name} source directory not found: {src}")
        return src
    src = work_dir / "src" / name
    env = isolated_env(cache_dir, path_str=os.environ.get("PATH", "/usr/bin:/bin"), inherit_net=True)
    if not (src / ".git").exists():
        if not allow_fetch:
            raise RuntimeError(
                f"missing {name} source at {src}; pass --fetch to fetch {repo_url} @ {commit} or supply --{name}-src"
            )
        src.mkdir(parents=True, exist_ok=True)
        run_cmd(["git", "-C", str(src), "init", "-q"], env=env)
        run_cmd(["git", "-C", str(src), "remote", "add", "origin", repo_url], env=env)
        run_cmd(["git", "-C", str(src), "-c", "core.hooksPath=/dev/null", "fetch", "--depth", "1", "origin", commit], env=env)
        run_cmd(["git", "-C", str(src), "-c", "core.hooksPath=/dev/null", "checkout", "--detach", "-q", "FETCH_HEAD"], env=env)
    cur = run_cmd(["git", "-C", str(src), "rev-parse", "HEAD"], env=env).stdout.decode().strip()
    if cur != commit:
        if allow_fetch:
            run_cmd(["git", "-C", str(src), "-c", "core.hooksPath=/dev/null", "fetch", "--depth", "1", "origin", commit], env=env)
        run_cmd(["git", "-C", str(src), "-c", "core.hooksPath=/dev/null", "checkout", "--detach", "-q", commit], env=env)
        cur = run_cmd(["git", "-C", str(src), "rev-parse", "HEAD"], env=env).stdout.decode().strip()
    if cur != commit:
        raise RuntimeError(f"{name} checkout revision mismatch: got {cur}, expected {commit}")
    return src


def ensure_ichor_010_source(
    *,
    explicit_010_src: Path | None,
    ichor_src: Path,
    work_dir: Path,
    cache_dir: Path,
    allow_fetch: bool,
) -> Path:
    if explicit_010_src is not None:
        src = explicit_010_src.resolve()
        if not src.is_dir():
            raise RuntimeError(f"explicit ichor-0.1.0 source directory not found: {src}")
        return src
    dst = work_dir / "src" / "ichor-v0.1.0"
    if (dst / "compiler/ichorc.ichor").is_file() and (dst / "bootstrap/ichor_stage0.ll.gz").is_file():
        return dst
    rev010 = PINS["repos"]["ichor"]["rev_v010"]
    env = isolated_env(cache_dir, path_str=os.environ.get("PATH", "/usr/bin:/bin"), inherit_net=True)
    if (ichor_src / ".git").exists():
        probe = subprocess.run(["git", "-C", str(ichor_src), "cat-file", "-e", f"{rev010}^{{commit}}"], env=env, capture_output=True)
        if probe.returncode == 0:
            archive = run_cmd(["git", "-C", str(ichor_src), "archive", rev010], env=env).stdout
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tf:
                _extract_tar_obj(tf, dst)
            return dst
    return ensure_git_checkout(
        "ichor-v0.1.0", PINS["repos"]["ichor"]["url"], rev010,
        explicit_src=None, work_dir=work_dir, cache_dir=cache_dir, allow_fetch=allow_fetch,
    )


def resolve_clang(
    clang_arg: Path | None,
    clang_libdir: Path | None,
    cache_dir: Path,
) -> tuple[Path, str, Path | None, str]:
    found = str(clang_arg) if clang_arg is not None else (shutil.which("clang") or shutil.which("clang-19"))
    if not found:
        raise RuntimeError("missing clang; pass --clang /path/to/clang (and optional --clang-libdir)")
    clang_bin = Path(found).resolve()
    if not clang_bin.is_file() or not os.access(clang_bin, os.X_OK):
        raise RuntimeError(f"clang is not executable: {clang_bin}")
    libdir = clang_libdir.resolve() if clang_libdir is not None else None
    if libdir is not None and not libdir.is_dir():
        raise RuntimeError(f"--clang-libdir is not a directory: {libdir}")
    path_dirs = [str(clang_bin.parent)]
    if clang_bin.name != "clang":
        shim_dir = cache_dir / "clang-shim"
        shim_dir.mkdir(parents=True, exist_ok=True)
        shim = shim_dir / "clang"
        shim.unlink(missing_ok=True)
        shim.symlink_to(clang_bin)
        path_dirs.insert(0, str(shim_dir))
    clang_path = ":".join([*path_dirs, "/usr/bin", "/bin"])
    ver = run_cmd(
        [str(clang_bin), "--version"],
        env=isolated_env(cache_dir, path_str=clang_path, ld_library_path=libdir),
    ).stdout.decode("utf-8", "replace").splitlines()[0].strip()
    return clang_bin, clang_path, libdir, ver


def verify_binary(
    binary: Path,
    argv_extra: list[str],
    *,
    expected_stdout: str | None,
    expected_sha256: str,
    expected_bytes: int,
    cwd: Path,
    extra_env: dict[str, str] | None = None,
) -> bytes:
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", **(extra_env or {})}
    proc = run_cmd([str(binary), *argv_extra], cwd=cwd, env=env)
    if proc.stderr:
        raise RuntimeError(f"{binary.name} wrote unexpected stderr: {proc.stderr[:400]!r}")
    if len(proc.stdout) != expected_bytes:
        raise RuntimeError(f"{binary.name} stdout byte count mismatch: got {len(proc.stdout)}, expected {expected_bytes}")
    actual_sha = sha256_bytes(proc.stdout)
    if actual_sha != expected_sha256:
        raise RuntimeError(f"{binary.name} stdout sha256 mismatch: got {actual_sha}, expected {expected_sha256}")
    if expected_stdout is not None and proc.stdout != expected_stdout.encode("utf-8"):
        raise RuntimeError(f"{binary.name} stdout text mismatch")
    return proc.stdout


def make_entry(
    *,
    suite: str, case: str, language: str, role: str, kind: str, is_primary: bool,
    binary: Path, argv_extra: list[str], work_dir: Path, source: Path, source_sha256: str,
    revision: str, flags: str, expected_stdout: str | None, expected_sha256: str,
    expected_bytes: int, version: str | None, compiler_version: str, origin_url: str,
    license_name: str, notes: str, env: dict[str, str] | None = None,
    track: str | None = None, semantic_tier: str | None = None, variant: str | None = None,
    variant_id: str | None = None, is_reference: bool = False, work_class: str | None = None,
    work_note: str | None = None, source_tag: str | None = None,
    reported_version: str | None = None, json_fixture: Path | None = None,
) -> dict:
    verify_binary(
        binary, argv_extra, expected_stdout=expected_stdout,
        expected_sha256=expected_sha256, expected_bytes=expected_bytes, cwd=work_dir, extra_env=env,
    )
    item = {
        "suite": suite, "case": case, "language": language, "role": role, "kind": kind,
        "is_primary": is_primary, "host_tier": "A", "argv": [str(binary), *argv_extra],
        "cwd": str(work_dir), "env": env or {}, "stdin": None, "source": str(source),
        "revision": revision, "flags": flags, "expected_stdout": expected_stdout,
        "expected_stdout_sha256": expected_sha256, "expected_stdout_bytes": expected_bytes,
        "binary_sha256": sha256_file(binary), "source_sha256": source_sha256,
        "version": version,
        "reported_version": reported_version if reported_version is not None else parse_semver(compiler_version),
        "compiler_version": compiler_version, "origin_url": origin_url, "license": license_name,
        "notes": notes,
    }
    for k, v in (
        ("track", track), ("tier", semantic_tier), ("variant", variant),
        ("variant_id", variant_id), ("work_class", work_class),
        ("work_note", work_note), ("source_tag", source_tag),
    ):
        if v is not None:
            item[k] = v
    if is_reference:
        item["is_reference"] = True
    if json_fixture is not None:
        item.update(input_file=str(json_fixture), input_file_sha256=JSON_SHA256, input_file_bytes=JSON_BYTES)
    return item


def write_outputs(work_dir: Path, entries: list[dict]) -> tuple[Path, Path]:
    cases_path = work_dir / "cases.json"
    cases_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    root, rels, seen = work_dir.resolve(), [], set()
    for e in entries:
        try:
            rel = Path(e["argv"][0]).resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        if rel not in seen:
            seen.add(rel)
            rels.append(rel)
    rels.append("cases.json")
    sums_path = work_dir / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(f"{sha256_file(root / r)}  {r}" for r in rels) + "\n", encoding="utf-8")
    return cases_path, sums_path
