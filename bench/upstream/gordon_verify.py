"""Source hygiene, default output, RSS/stack, and perturbation verification for Gordon ports."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import re
import resource
import shutil
import subprocess
import sys
from typing import Any

from common import DEFAULT_JSON_FIXTURE, PINS, run_cmd, sha256_bytes
from gordon_oracles import (
    oracle_base64_bench,
    oracle_binary_trees,
    oracle_churn_bench,
    oracle_collatz,
    oracle_crc32c_bench,
    oracle_crc32c_bytes,
    oracle_fannkuch_redux,
    oracle_heap_bench,
    oracle_json_doc_len,
    oracle_json_strict_score,
    oracle_mandelbrot,
    oracle_mapint_bench,
    oracle_nbody,
    oracle_quicksort,
    oracle_sha256_bench,
    oracle_sieve,
    oracle_sort_bench,
    oracle_spectral_norm,
    oracle_tail_lcg_iter,
    oracle_tail_lcg_pow,
    oracle_vec_sum,
)

BT_ARENA_N18_BYTES = 400
BT_ARENA_N18_SHA256 = str(PINS["bt_arena_n18_sha256"])

_RSS_HELPER = (
    "import json, os, selectors, sys\n"
    "argv = json.loads(sys.argv[1])\n"
    "out_r, out_w = os.pipe()\n"
    "err_r, err_w = os.pipe()\n"
    "in_fd = os.open(os.devnull, os.O_RDONLY)\n"
    "fa = [(os.POSIX_SPAWN_DUP2, in_fd, 0), (os.POSIX_SPAWN_DUP2, out_w, 1), "
    "(os.POSIX_SPAWN_DUP2, err_w, 2), (os.POSIX_SPAWN_CLOSE, out_r), "
    "(os.POSIX_SPAWN_CLOSE, err_r), (os.POSIX_SPAWN_CLOSE, out_w), "
    "(os.POSIX_SPAWN_CLOSE, err_w), (os.POSIX_SPAWN_CLOSE, in_fd)]\n"
    "pid = os.posix_spawn(argv[0], argv, os.environ, file_actions=fa)\n"
    "os.close(out_w); os.close(err_w); os.close(in_fd)\n"
    "sel = selectors.DefaultSelector()\n"
    "sel.register(out_r, selectors.EVENT_READ, 1)\n"
    "sel.register(err_r, selectors.EVENT_READ, 2)\n"
    "out_b, err_b = [], []\n"
    "while sel.get_map():\n"
    "    for k, _ in sel.select():\n"
    "        c = os.read(k.fd, 65536)\n"
    "        if not c: sel.unregister(k.fd)\n"
    "        elif k.data == 1: out_b.append(c)\n"
    "        else: err_b.append(c)\n"
    "sel.close(); os.close(out_r); os.close(err_r)\n"
    "_, st, ru = os.wait4(pid, 0)\n"
    "sys.stdout.write(json.dumps({'rc': os.waitstatus_to_exitcode(st), "
    "'out': b''.join(out_b).decode('latin1'), 'err': b''.join(err_b).decode('latin1'), "
    "'rss': int(ru.ru_maxrss)}))\n"
)

_INVALID_JSON_VECTORS: tuple[tuple[str, bytes], ...] = (
    ("empty", b""), ("ws_only", b"   \t\r\n "), ("trailing_comma_arr", b"[1,]"),
    ("trailing_comma_obj", b'{"a":1,}'), ("missing_comma", b"[1 2]"), ("missing_colon", b'{"a" 1}'),
    ("non_string_key", b"{1:2}"), ("leading_zero", b"[01]"), ("leading_plus", b"[+1]"),
    ("trailing_dot", b"[1.]"), ("bad_exp", b"[1e+]"), ("unescaped_nl", b'"a\nb"'),
    ("bad_escape", b'"\\x41"'), ("bad_unicode", b'"\\u123g"'), ("trailing_garbage", b"[1] 2"),
    ("unclosed_arr", b"[1, 2"), ("bad_literal", b"[tru]"), ("invalid_utf8", b'"\xff"'),
    ("lone_high_surrogate_prefix", b'[{"\\uD800score": 42}]'),
    ("lone_high_surrogate_middle", b'[{"sc\\uD800ore": 42}]'),
    ("lone_low_surrogate_suffix", b'[{"score\\uDC00": 42}]'),
    ("reversed_surrogate_pair", b'[{"\\uDC00\\uD800score": 42}]'),
    ("lone_high_surrogate_before_bmp", b'[{"\\uD800\\u0041": 42}]'),
    ("lone_high_surrogate_eof", b'["\\uD800"]'),
    ("lone_high_followed_by_valid_pair", b'["\\uD800\\uD83D\\uDE80"]'),
    ("lone_surrogate_in_value", b'[{"name": "\\uD800", "score": 7}]'),
)


def run_capture(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stack_limit_bytes: int | None = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess[bytes]:
    preexec = None
    if stack_limit_bytes is not None:
        def _limit_stack() -> None:
            soft, hard = resource.getrlimit(resource.RLIMIT_STACK)
            new_soft = min(stack_limit_bytes, hard) if hard != resource.RLIM_INFINITY else stack_limit_bytes
            resource.setrlimit(resource.RLIMIT_STACK, (new_soft, hard))
        preexec = _limit_stack
    return subprocess.run(
        cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, preexec_fn=preexec,
    )


def run_with_rss(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> tuple[int, bytes, bytes, int]:
    """Run child via a fresh minimal Python helper + posix_spawn/wait4 to avoid parent RSS inflation."""
    child_env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
    proc = subprocess.run(
        [sys.executable, "-B", "-c", _RSS_HELPER, json.dumps(argv)],
        cwd=cwd, env=child_env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180, check=True,
    )
    data = json.loads(proc.stdout.decode("utf-8"))
    return int(data["rc"]), data["out"].encode("latin1"), data["err"].encode("latin1"), int(data["rss"])


def substitute_consts(source_text: str, replacements: dict[str, int]) -> str:
    out = source_text
    for name, value in replacements.items():
        pattern = re.compile(rf"^(const\s+{re.escape(name)}:\s*i64\s*=\s*)[^;]+(;)$", re.MULTILINE)
        matches = pattern.findall(out)
        if len(matches) != 1:
            raise RuntimeError(f"expected exactly 1 const {name} declaration, found {len(matches)}")
        out = pattern.sub(rf"\g<1>{value}\g<2>", out, count=1)
    return out


def verify_static_elf(binary: Path, target: str, check_format_fn: Any, env: dict[str, str]) -> dict[str, Any]:
    check_format_fn(binary, target)
    sectionless = None
    if shutil.which("readelf"):
        headers = run_cmd(["readelf", "-WlSd", str(binary)], env=env).stdout.decode("utf-8", errors="replace")
        if "INTERP" in headers or "(NEEDED)" in headers:
            raise RuntimeError(f"expected static executable without INTERP/NEEDED: {binary}")
        sectionless = "There are no sections in this file" in headers
    return {"static_elf": True, "sectionless": sectionless}


def check_sources_hygiene(
    selected: list[Any],
    *,
    ports_dir: Path,
    gordon: Path,
    std_pkg_root: Path | None,
    env: dict[str, str],
) -> None:
    single_files = [ports_dir / s.rel_source for s in selected if not s.is_std_pkg]
    if single_files:
        run_cmd([str(gordon), "fmt", "--check", *(str(p) for p in single_files)], cwd=ports_dir, env=env)
        for p in single_files:
            run_cmd([str(gordon), "check", str(p)], cwd=ports_dir, env=env)
            run_cmd([str(gordon), "lint", "--unused", "--deny-warnings", str(p)], cwd=ports_dir, env=env)

    std_cases = [s.case for s in selected if s.is_std_pkg]
    if std_cases:
        assert std_pkg_root is not None
        needs_json_lib = any("json_lib" in comp for s in selected for comp in s.companion_sources)
        pkgs = (["json_lib"] if needs_json_lib else []) + std_cases
        for pkg in pkgs:
            pkg_dir = std_pkg_root / pkg
            for subcmd in (("fmt", "--check"), ("check", "--locked"), ("lint", "--locked")):
                run_cmd([str(gordon), "-C", str(pkg_dir), *subcmd], env=env)


def _compute_full_default_oracles(selected_names: set[str], json_fixture: Path) -> dict[str, str]:
    oracles: dict[str, str] = {}
    if "collatz" in selected_names:
        oracles["collatz"] = f"{oracle_collatz(1_000_000)}\n"
    if "vec_sum" in selected_names:
        oracles["vec_sum"] = f"{oracle_vec_sum(1_000_000, 500)}\n"
    if "sieve_50m" in selected_names:
        oracles["sieve_50m"] = f"{oracle_sieve(50_000_000)}\n"
    if selected_names & {"quicksort_2m", "quicksort_2m_ichor_rec"}:
        qs = f"{oracle_quicksort(2_000_000, 42)}\n"
        oracles["quicksort_2m"] = oracles["quicksort_2m_ichor_rec"] = qs
    if selected_names & {"tail_lcg", "tail_lcg_iter"}:
        tp, ti = oracle_tail_lcg_pow(50_000_000, 42), oracle_tail_lcg_iter(50_000_000, 42)
        if tp != ti:
            raise RuntimeError(f"internal oracle mismatch on tail_lcg: {tp} != {ti}")
        oracles["tail_lcg"] = oracles["tail_lcg_iter"] = f"{ti}\n"
    if selected_names & {"json", "json_strict"}:
        raw = json_fixture.read_bytes()
        if "json" in selected_names:
            oracles["json"] = f"{oracle_json_doc_len(raw)}\n"
        if "json_strict" in selected_names:
            oracles["json_strict"] = f"{oracle_json_strict_score(raw)}\n"
    return oracles


def verify_default_outputs(
    selected: list[Any],
    backends: list[str],
    built_bins: dict[tuple[str, str], Path],
    *,
    work_dir: Path,
    json_fixture: Path,
    check_full_oracles: bool = True,
) -> dict[str, Any]:
    """Run every built binary on its canonical input and verify outputs, RSS, and stack bounds."""
    summary: dict[str, Any] = {}
    selected_names = {s.case for s in selected}
    full_oracles = _compute_full_default_oracles(selected_names, json_fixture) if check_full_oracles else {}

    for spec in selected:
        if spec.case in full_oracles and full_oracles[spec.case] != spec.expected_stdout:
            raise RuntimeError(f"oracle mismatch for {spec.case}: {full_oracles[spec.case]!r} != {spec.expected_stdout!r}")
        if spec.case in ("tail_lcg", "tail_lcg_iter") and f"{oracle_tail_lcg_pow(50_000_000, 42)}\n" != spec.expected_stdout:
            raise RuntimeError(f"tail_lcg affine oracle mismatch for {spec.case}")
        if spec.case in ("binary-trees", "binary-trees-arena") and oracle_binary_trees(16) != spec.expected_stdout:
            raise RuntimeError(f"binary-trees oracle mismatch for {spec.case}")

        case_res: dict[str, Any] = {}
        for backend in backends:
            exe = built_bins[(spec.case, backend)]
            extra_args = list(spec.default_argv)
            if spec.uses_json and json_fixture.resolve() != DEFAULT_JSON_FIXTURE.resolve():
                extra_args = [str(json_fixture.resolve())]

            if spec.case == "churn":
                rc, out, err, rss_kib = run_with_rss([str(exe), *extra_args], cwd=work_dir)
                if rss_kib > 65_536:
                    raise RuntimeError(f"churn ({backend}) peak RSS {rss_kib} KiB > 65536 KiB; arena reclamation failed")
            else:
                proc = run_capture([str(exe), *extra_args], cwd=work_dir)
                rc, out, err, rss_kib = proc.returncode, proc.stdout, proc.stderr, None

            out_sha = sha256_bytes(out)
            if rc != 0 or err != b"" or len(out) != spec.expected_stdout_bytes or out_sha != spec.expected_stdout_sha256:
                raise RuntimeError(
                    f"default output check failed for {spec.case}/gordon-{backend}: "
                    f"rc={rc} bytes={len(out)}/{spec.expected_stdout_bytes} "
                    f"sha={out_sha[:12]}/{spec.expected_stdout_sha256[:12]} stderr={err[:200]!r}"
                )
            if spec.expected_stdout is not None and out != spec.expected_stdout.encode("utf-8"):
                raise RuntimeError(f"default text check failed for {spec.case}/gordon-{backend}")

            row: dict[str, Any] = {"ok": True, "stdout_bytes": len(out), "stdout_sha256": out_sha}
            if rss_kib is not None:
                row["peak_rss_kib"] = rss_kib
            if spec.group == "clbg":
                p0 = run_capture([str(exe)], cwd=work_dir)
                if p0.returncode != 0 or p0.stderr != b"" or sha256_bytes(p0.stdout) != spec.expected_stdout_sha256:
                    raise RuntimeError(f"implicit default check failed for {spec.case}/gordon-{backend}")
                row["implicit_default_ok"] = True
            if spec.case == "tail_lcg":
                ps = run_capture([str(exe)], cwd=work_dir, stack_limit_bytes=256 * 1024)
                if ps.returncode != 0 or ps.stderr != b"" or ps.stdout != out:
                    raise RuntimeError(f"256 KiB RLIMIT_STACK check failed for tail_lcg/gordon-{backend}")
                row["stack_256k_ok"] = True
            case_res[f"gordon-{backend}"] = row
        summary[spec.case] = case_res
    return summary


def _prepare_json_fixtures(vdir: Path) -> tuple[list[tuple[str, Path, bytes]], list[tuple[str, Path]]]:
    def _make_grace_like(k: int) -> bytes:
        rows = [
            f'{{"id":{i},"name":"user_{i:06d}","score":{(i * 37) % 10000},'
            f'"active":{"true" if (i & 1) == 0 else "false"},"tags":["a","b"]}}'
            for i in range(k)
        ]
        return ("[" + ",".join(rows) + "]").encode("utf-8")

    complex_json = (
        '[\n'
        '  {"id": 0, "name": "中文🚀", "score": -125, "nested": {"k": [1, 2.5e-2, null, true, false]}},\n'
        '  {"id": 1, "sc\\u006fre": 42, "tags": []},\n'
        '  {"id": 2, "score": "not_an_int"},\n'
        '  {"id": 3, "score": 3.14},\n'
        '  {"id": 4, "other": 999},\n'
        '  {"id": 5, "score": 1000000000000, "esc": "a\\"b\\\\c\\/\\b\\f\\n\\r\\t\\u4e2d"},\n'
        '  {"id": 6, "score": 9223372036854775807},\n'
        '  {"id": 7, "score": -9223372036854775808}\n'
        ']\n'
    ).encode("utf-8")

    valid_specs = (
        ("small_10", _make_grace_like(10)),
        ("small_500", _make_grace_like(500)),
        ("complex_utf8_escapes", complex_json),
        ("valid_surrogate_pair_and_escapes", b'[{"k\\uD83D\\uDE80": 1, "sc\\u006fre": 19, "val": "\\uD83D\\uDE80\\u4e2d\\b\\f\\n\\r\\t\\"\\\\\\/"}]'),
        ("escaped_nul_key_no_false_match", b'[{"\\u0000score": 42, "score": 5}]'),
        ("empty_array", b"  []  \n"),
        ("root_object", b'{"a": 1, "b": [true, false, null]}'),
        ("scalar_root", b"42"),
    )
    valid_files = []
    for label, raw in valid_specs:
        p = vdir / f"json_{label}.json"
        p.write_bytes(raw)
        valid_files.append((label, p, raw))

    invalid_files = []
    for label, raw in _INVALID_JSON_VECTORS:
        p = vdir / f"json_bad_{label}.json"
        p.write_bytes(raw)
        invalid_files.append((label, p))
    return valid_files, invalid_files


def _core_perturbations(case: str) -> list[tuple[str, dict[str, int], int]]:
    table = {
        "collatz": [("limit_1", {"LIMIT": 1}, oracle_collatz(1)), ("limit_10000", {"LIMIT": 10_000}, oracle_collatz(10_000)), ("limit_123456", {"LIMIT": 123_456}, oracle_collatz(123_456))],
        "vec_sum": [("len17_p7", {"LENGTH": 17, "PASSES": 7}, oracle_vec_sum(17, 7)), ("len5003_p37", {"LENGTH": 5_003, "PASSES": 37}, oracle_vec_sum(5_003, 37)), ("len100000_p13", {"LENGTH": 100_000, "PASSES": 13}, oracle_vec_sum(100_000, 13))],
        "sieve_50m": [("limit_30", {"LIMIT": 30}, oracle_sieve(30)), ("limit_10000", {"LIMIT": 10_000}, oracle_sieve(10_000)), ("limit_1000003", {"LIMIT": 1_000_003}, oracle_sieve(1_000_003))],
        "quicksort_2m": [("len1_seed999", {"LENGTH": 1, "SEED": 999}, oracle_quicksort(1, 999)), ("len1023_seed7", {"LENGTH": 1_023, "SEED": 7}, oracle_quicksort(1_023, 7)), ("len50000_seed1337", {"LENGTH": 50_000, "SEED": 1337}, oracle_quicksort(50_000, 1337))],
        "tail_lcg": [("steps0_seed123456789", {"STEPS": 0, "SEED": 123_456_789}, oracle_tail_lcg_pow(0, 123_456_789)), ("steps17_seed99999", {"STEPS": 17, "SEED": 99_999}, oracle_tail_lcg_pow(17, 99_999)), ("steps1234567_seed7", {"STEPS": 1_234_567, "SEED": 7}, oracle_tail_lcg_pow(1_234_567, 7))],
        "quicksort_2m_ichor_rec": [("len1023_seed7", {"LENGTH": 1_023, "SEED": 7}, oracle_quicksort(1_023, 7)), ("len50000_seed1337", {"LENGTH": 50_000, "SEED": 1337}, oracle_quicksort(50_000, 1337))],
        "tail_lcg_iter": [("steps17_seed99999", {"STEPS": 17, "SEED": 99_999}, oracle_tail_lcg_pow(17, 99_999)), ("steps1234567_seed7", {"STEPS": 1_234_567, "SEED": 7}, oracle_tail_lcg_pow(1_234_567, 7))],
    }
    return table[case]


def verify_perturbations_and_variants(
    selected: list[Any],
    backends: list[str],
    built_bins: dict[tuple[str, str], Path],
    *,
    ports_dir: Path,
    target: str,
    gordon: Path,
    env: dict[str, str],
    cache_dir: Path,
    work_dir: Path,
) -> dict[str, int]:
    """Run independent non-hardcoded perturbation, variant, and error-contract checks."""
    counts: dict[str, int] = {}
    vdir, pdir = cache_dir / "verify_inputs", cache_dir / "perturb"
    vdir.mkdir(parents=True, exist_ok=True)
    pdir.mkdir(parents=True, exist_ok=True)

    def check_cli(case: str, label: str, extra_args: list[str], expected: bytes, expected_rc: int = 0) -> None:
        for b in backends:
            proc = run_capture([str(built_bins[(case, b)]), *extra_args], cwd=work_dir)
            if proc.returncode != expected_rc:
                raise RuntimeError(f"variant failed {case}/gordon-{b} [{label}]: rc={proc.returncode} != {expected_rc} stderr={proc.stderr[:200]!r}")
            if expected_rc == 0 and (proc.stderr != b"" or proc.stdout != expected):
                raise RuntimeError(f"variant output mismatch {case}/gordon-{b} [{label}]: got={proc.stdout[:120]!r} want={expected[:120]!r}")
            if expected_rc != 0 and proc.stdout != b"":
                raise RuntimeError(f"variant error case wrote stdout {case}/gordon-{b} [{label}]")
        counts[case] = counts.get(case, 0) + 1

    json_valid, json_invalid = _prepare_json_fixtures(vdir) if {s.case for s in selected} & {"json", "json_strict"} else ([], [])
    clbg_bad = ("abc", "-1", "", "99999999999999999999999999")

    for spec in selected:
        case = spec.case
        if spec.group == "core":
            base_src = (ports_dir / spec.rel_source).read_text(encoding="utf-8")
            for label, params, expected_int in _core_perturbations(case):
                gd_file = pdir / f"{case}_{label}.gd"
                gd_file.write_text(substitute_consts(base_src, params), encoding="utf-8")
                expected_bytes = f"{expected_int}\n".encode("utf-8")
                for b in backends:
                    pbin = pdir / f"{case}_{label}_{b}"
                    run_cmd([str(gordon), "build", "--backend", b, "--target", target, str(gd_file), "-o", str(pbin)], cwd=pdir, env=env)
                    proc = run_capture([str(pbin)], cwd=pdir, stack_limit_bytes=(256 * 1024 if case == "tail_lcg" else None))
                    if proc.returncode != 0 or proc.stderr != b"" or proc.stdout != expected_bytes:
                        raise RuntimeError(f"perturbation failed {case}/{label}/gordon-{b}: rc={proc.returncode} got={proc.stdout!r}")
                counts[case] = counts.get(case, 0) + 1
        elif case == "crc32c":
            for n in (0, 1, 7, 8, 100, 5000, 65537):
                check_cli(case, f"n={n}", [str(n)], oracle_crc32c_bench(n).encode())
            for label, payload in (("rfc3720_empty", b""), ("rfc3720_123456789", b"123456789"), ("dense_10003B", bytes((i * 73 + 19) & 255 for i in range(10003)))):
                p = vdir / f"crc_{label}.bin"
                p.write_bytes(payload)
                check_cli(case, f"file:{label}", ["--file", str(p)], f"{oracle_crc32c_bytes(payload)}\n".encode())
        elif case == "sha256":
            for n in (0, 55, 56, 64, 4097, 65536):
                check_cli(case, f"n={n}", [str(n)], oracle_sha256_bench(n).encode())
            for label, payload in (
                ("fips_empty", b""), ("fips_abc", b"abc"), ("fips_448bit", b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
                ("boundary_55B", b"a" * 55), ("boundary_56B", b"a" * 56), ("boundary_63B", b"a" * 63),
                ("boundary_64B", b"a" * 64), ("boundary_65B", b"a" * 65), ("dense_10003B", bytes((i * 97 + 11) & 255 for i in range(10003))),
            ):
                p = vdir / f"sha_{label}.bin"
                p.write_bytes(payload)
                check_cli(case, f"file:{label}", ["--file", str(p)], f"{hashlib.sha256(payload).hexdigest()}\n".encode())
        elif case == "base64":
            for n in (0, 1, 2, 3, 5000, 65537):
                check_cli(case, f"n={n}", [str(n)], oracle_base64_bench(n).encode())
            for label, payload in (
                ("empty", b""), ("f", b"f"), ("fo", b"fo"), ("foo", b"foo"), ("foob", b"foob"),
                ("fooba", b"fooba"), ("foobar", b"foobar"), ("all_256", bytes(range(256))),
                ("dense_1001B", bytes((i * 41 + 3) & 255 for i in range(1001))),
            ):
                raw_p, enc_p = vdir / f"b64_{label}.raw", vdir / f"b64_{label}.enc"
                raw_p.write_bytes(payload)
                enc = base64.b64encode(payload)
                enc_p.write_bytes(enc)
                check_cli(case, f"enc:{label}", ["--encode-file", str(raw_p)], enc)
                check_cli(case, f"dec:{label}", ["--decode-file", str(enc_p)], payload)
            for label, bad in (("len3", b"abc"), ("char", b"ab$d"), ("pad2", b"AB=="), ("pad1", b"AAB="), ("midpad", b"AA=A")):
                p = vdir / f"b64_bad_{label}.enc"
                p.write_bytes(bad)
                check_cli(case, f"reject:{label}", ["--decode-file", str(p)], b"", expected_rc=2)
        elif case == "churn":
            for n, rounds in ((0, 5), (100, 3), (2048, 7), (10000, 5)):
                check_cli(case, f"n={n},r={rounds}", [str(n), str(rounds)], oracle_churn_bench(n, rounds).encode())
        elif case == "mapint":
            for n, del_n in ((0, 0), (1, 0), (100, 50), (5000, 2500), (1000, 1000)):
                check_cli(case, f"n={n},del={del_n}", [str(n), str(del_n)], oracle_mapint_bench(n, del_n).encode())
        elif case == "heap":
            for n in (0, 1, 17, 1000, 20000):
                check_cli(case, f"n={n}", [str(n)], oracle_heap_bench(n).encode())
        elif case == "sort":
            for n in (0, 1, 25, 1000, 20000):
                check_cli(case, f"n={n}", [str(n)], oracle_sort_bench(n).encode())
        elif case in ("json", "json_strict"):
            fn = oracle_json_doc_len if case == "json" else oracle_json_strict_score
            for label, p, raw in json_valid:
                check_cli(case, f"valid:{label}", [str(p)], f"{fn(raw)}\n".encode())
            for label, p in json_invalid:
                check_cli(case, f"reject:{label}", [str(p)], b"", expected_rc=2)
        elif case == "nbody":
            for n in (0, 1, 1000, 5000):
                check_cli(case, f"n={n}", [str(n)], oracle_nbody(n).encode())
            for bad in clbg_bad:
                check_cli(case, f"err:{bad}", [bad], b"", expected_rc=2)
        elif case == "spectral-norm":
            for n in (1, 10, 100):
                check_cli(case, f"n={n}", [str(n)], oracle_spectral_norm(n).encode())
            for bad in (*clbg_bad[:3], "1000000001", clbg_bad[3]):
                check_cli(case, f"err:{bad}", [bad], b"", expected_rc=2)
        elif case == "fannkuch-redux":
            for n in (0, 1, 7, 8):
                check_cli(case, f"n={n}", [str(n)], oracle_fannkuch_redux(n).encode())
            for bad in clbg_bad:
                check_cli(case, f"err:{bad}", [bad], b"", expected_rc=2)
        elif case == "mandelbrot":
            for n in (0, 13, 64, 200):
                check_cli(case, f"n={n}", [str(n)], oracle_mandelbrot(n))
            for bad in clbg_bad:
                check_cli(case, f"err:{bad}", [bad], b"", expected_rc=2)
        elif case == "binary-trees":
            for n in (0, 6, 10, 14):
                check_cli(case, f"n={n}", [str(n)], oracle_binary_trees(n).encode())
            for bad in clbg_bad:
                check_cli(case, f"err:{bad}", [bad], b"", expected_rc=2)
        elif case == "binary-trees-arena":
            for n in (0, 6, 10, 18):
                exp = oracle_binary_trees(n).encode()
                if n == 18 and (len(exp) != BT_ARENA_N18_BYTES or sha256_bytes(exp) != BT_ARENA_N18_SHA256):
                    raise RuntimeError("binary-trees-arena N=18 oracle digest mismatch")
                check_cli(case, f"n={n}", [str(n)], exp)
            for bad in (*clbg_bad[:3], "31", clbg_bad[3]):
                check_cli(case, f"err:{bad}", [bad], b"", expected_rc=2)
    return counts
