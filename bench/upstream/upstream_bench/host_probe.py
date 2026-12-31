"""Low-overhead child execution probe, startup reference, and privacy-safe host telemetry.

Preserves default OS ASLR and privileges (never alters system settings or elevates privileges).
Records only public numeric host counters (loadavg, pinned CPU steal/busy ticks, cgroup throttle)
with zero PIDs, process lists, hostnames, or private paths.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
from time import perf_counter_ns
from typing import Any

from .schema import sha256_file
from .stats import summarize_ns

HERE = Path(__file__).resolve().parent
EXEC_PROBE_C = HERE / "exec_probe.c"


@dataclass
class SingleRunResult:
    wall_ns: int
    exit_code: int
    signal_num: int
    timed_out: bool
    maxrss_kib: int | None
    minflt: int | None
    majflt: int | None
    utime_s: float | None
    stime_s: float | None
    stdout: bytes
    stderr: bytes


def ensure_exec_probe(work_tmp: Path, use_c_probe: bool) -> tuple[Path | None, dict[str, Any]]:
    """Compile tiny C fork+execvp+wait4 probe once into isolated work_tmp."""
    if not use_c_probe or not EXEC_PROBE_C.is_file():
        return None, {"rss_method": "python_wait4_floor_caveat", "probe_binary_sha256": None}

    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        return None, {"rss_method": "python_wait4_floor_caveat", "probe_binary_sha256": None}

    src_hash = sha256_file(EXEC_PROBE_C)[:16]
    probe_bin = work_tmp / f"exec_probe_{src_hash}"
    if not probe_bin.is_file():
        cmd = [cc, "-O2", "-Wall", "-Wextra", str(EXEC_PROBE_C), "-o", str(probe_bin)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            err_log = work_tmp / f"exec_probe_{src_hash}.build.stderr"
            try:
                err_log.write_text((proc.stderr or proc.stdout).strip(), encoding="utf-8")
            except OSError:
                pass
            return None, {
                "rss_method": "python_wait4_floor_caveat",
                "probe_binary_sha256": None,
                "probe_build_failed": True,
                "probe_build_exit_code": proc.returncode,
            }
    return probe_bin, {
        "rss_method": "c_exec_probe_wait4",
        "probe_source_sha256": sha256_file(EXEC_PROBE_C),
        "probe_binary_sha256": sha256_file(probe_bin),
    }


def build_child_env(
    entry_env: dict[str, str],
    isolated_home: Path,
    isolated_tmp: Path,
) -> dict[str, str]:
    base = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C",
        "LC_ALL": "C",
        "HOME": str(isolated_home),
        "TMPDIR": str(isolated_tmp),
    }
    base.update(entry_env)
    return base


def run_once(
    argv: list[str],
    cwd: str,
    env: dict[str, str],
    stdin_path: str | None,
    timeout_sec: float,
    scratch_dir: Path,
    probe_bin: Path | None,
) -> SingleRunResult:
    if probe_bin is not None:
        return _run_with_c_probe(probe_bin, argv, cwd, env, stdin_path, timeout_sec, scratch_dir)
    return _run_with_python_wait4(argv, cwd, env, stdin_path, timeout_sec, scratch_dir)


def _run_with_c_probe(
    probe_bin: Path,
    argv: list[str],
    cwd: str,
    env: dict[str, str],
    stdin_path: str | None,
    timeout_sec: float,
    scratch_dir: Path,
) -> SingleRunResult:
    out_file = scratch_dir / "stdout.tmp"
    err_file = scratch_dir / "stderr.tmp"
    met_file = scratch_dir / "metrics.json"
    timeout_ms = max(1, int(math.ceil(timeout_sec * 1000.0)))

    cmd = [
        str(probe_bin),
        "--cwd", cwd,
        "--stdin", stdin_path or "",
        "--stdout", str(out_file),
        "--stderr", str(err_file),
        "--metrics", str(met_file),
        "--timeout-ms", str(timeout_ms),
        "--",
        *argv,
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if proc.returncode != 0 or not met_file.is_file():
        raise RuntimeError(
            f"exec_probe failed (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()}"
        )
    m = json.loads(met_file.read_text(encoding="utf-8"))
    return SingleRunResult(
        wall_ns=int(m["wall_ns"]),
        exit_code=int(m["exit_code"]),
        signal_num=int(m["signal"]),
        timed_out=bool(m["timed_out"]),
        maxrss_kib=int(m["maxrss_kib"]) if m.get("maxrss_kib") is not None else None,
        minflt=int(m["minflt"]) if m.get("minflt") is not None else None,
        majflt=int(m["majflt"]) if m.get("majflt") is not None else None,
        utime_s=float(m["utime_s"]) if m.get("utime_s") is not None else None,
        stime_s=float(m["stime_s"]) if m.get("stime_s") is not None else None,
        stdout=out_file.read_bytes() if out_file.is_file() else b"",
        stderr=err_file.read_bytes() if err_file.is_file() else b"",
    )


def _run_with_python_wait4(
    argv: list[str],
    cwd: str,
    env: dict[str, str],
    stdin_path: str | None,
    timeout_sec: float,
    scratch_dir: Path,
) -> SingleRunResult:
    out_file = scratch_dir / "stdout.tmp"
    err_file = scratch_dir / "stderr.tmp"
    timed_out = False

    def _on_alarm(signum: int, frame: Any) -> None:
        nonlocal timed_out
        timed_out = True
        raise TimeoutError()

    prev_handler = signal.signal(signal.SIGALRM, _on_alarm)
    try:
        in_f = open(stdin_path, "rb") if stdin_path else open(os.devnull, "rb")
        with in_f, out_file.open("wb") as out_f, err_file.open("wb") as err_f:
            t0 = perf_counter_ns()
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=in_f,
                stdout=out_f,
                stderr=err_f,
                start_new_session=True,
            )
            ru = None
            status = 0
            try:
                signal.setitimer(signal.ITIMER_REAL, timeout_sec, 0.05)
                _, status, ru = os.wait4(proc.pid, 0)
            except TimeoutError:
                timed_out = True
                signal.setitimer(signal.ITIMER_REAL, 0)
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                try:
                    _, status, ru = os.wait4(proc.pid, 0)
                except ChildProcessError:
                    pass
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
            wall_ns = perf_counter_ns() - t0
            exit_code = os.waitstatus_to_exitcode(status) if status or not timed_out else -signal.SIGKILL
            proc.returncode = exit_code
            sig_num = -exit_code if exit_code < 0 else 0
    finally:
        signal.signal(signal.SIGALRM, prev_handler)

    return SingleRunResult(
        wall_ns=wall_ns,
        exit_code=exit_code,
        signal_num=sig_num,
        timed_out=timed_out,
        maxrss_kib=int(ru.ru_maxrss) if ru is not None else None,
        minflt=int(ru.ru_minflt) if ru is not None else None,
        majflt=int(ru.ru_majflt) if ru is not None else None,
        utime_s=float(ru.ru_utime) if ru is not None else None,
        stime_s=float(ru.ru_stime) if ru is not None else None,
        stdout=out_file.read_bytes() if out_file.is_file() else b"",
        stderr=err_file.read_bytes() if err_file.is_file() else b"",
    )


def probe_startup_reference(
    runs: int,
    isolated_home: Path,
    isolated_tmp: Path,
    scratch_dir: Path,
    probe_bin: Path | None,
) -> dict[str, Any]:
    """Measure /bin/true as a dynamic-ELF startup reference (never subtracted from scores)."""
    true_bin = shutil.which("true") or "/bin/true"
    if not Path(true_bin).is_file():
        return {"available": False, "probe_command": "true"}
    env = build_child_env({}, isolated_home, isolated_tmp)
    samples: list[int] = []
    rss_vals: list[int] = []
    for i in range(-2, max(1, runs)):
        res = run_once([true_bin], str(isolated_tmp), env, None, 10.0, scratch_dir, probe_bin)
        if i >= 0 and res.exit_code == 0 and not res.timed_out:
            samples.append(res.wall_ns)
            if res.maxrss_kib is not None:
                rss_vals.append(res.maxrss_kib)
    st = summarize_ns(samples)
    return {
        "available": bool(samples),
        "probe_command": "true",
        "note": "Dynamic-ELF startup reference only; NEVER subtracted from benchmark wall times. Static ELFs start faster; dynamic runtime binaries may incur higher init overhead.",
        "runs": len(samples),
        "raw_wall_ns": samples,
        "stats": st,
        "median_ms": (st["median_ns"] / 1e6) if st["median_ns"] is not None else None,
        "noop_maxrss_kib": int(sorted(rss_vals)[len(rss_vals) // 2]) if rss_vals else None,
    }


def read_host_telemetry(pinned_cpus: list[int]) -> dict[str, Any]:
    """Capture public numeric load, per-CPU steal/busy ticks, and cgroup throttle counters."""
    snap: dict[str, Any] = {
        "loadavg_1m": None,
        "loadavg_5m": None,
        "running_tasks": None,
        "pinned_cpu_ticks": {},
        "other_cpus_busy_ticks": 0,
        "other_cpus_total_ticks": 0,
        "cgroup_nr_throttled": None,
        "cgroup_throttled_usec": None,
    }
    try:
        parts = Path("/proc/loadavg").read_text(encoding="utf-8").split()
        snap["loadavg_1m"] = float(parts[0])
        snap["loadavg_5m"] = float(parts[1])
        if "/" in parts[3]:
            snap["running_tasks"] = int(parts[3].split("/", 1)[0])
    except OSError:
        pass

    pinned_set = set(pinned_cpus)
    try:
        for line in Path("/proc/stat").read_text(encoding="utf-8").splitlines():
            m = re.match(r"^cpu(\d+)\s+(.+)$", line)
            if not m:
                continue
            cid = int(m.group(1))
            vals = [int(x) for x in m.group(2).split()]
            # user, nice, system, idle, iowait, irq, softirq, steal
            user = vals[0] if len(vals) > 0 else 0
            nice = vals[1] if len(vals) > 1 else 0
            system = vals[2] if len(vals) > 2 else 0
            idle = vals[3] if len(vals) > 3 else 0
            iowait = vals[4] if len(vals) > 4 else 0
            irq = vals[5] if len(vals) > 5 else 0
            softirq = vals[6] if len(vals) > 6 else 0
            steal = vals[7] if len(vals) > 7 else 0
            busy = user + nice + system + irq + softirq
            total = busy + idle + iowait + steal
            if cid in pinned_set:
                snap["pinned_cpu_ticks"][str(cid)] = {
                    "busy": busy, "idle": idle, "iowait": iowait, "steal": steal, "total": total
                }
            else:
                snap["other_cpus_busy_ticks"] += busy
                snap["other_cpus_total_ticks"] += total
    except OSError:
        pass

    # Cgroup v2 throttle stats (public numeric counters only; path never exposed)
    for cg_stat in (Path("/sys/fs/cgroup/cpu.stat"),):
        try:
            if cg_stat.is_file():
                for line in cg_stat.read_text(encoding="utf-8").splitlines():
                    k, *rest = line.split()
                    if k == "nr_throttled" and rest:
                        snap["cgroup_nr_throttled"] = int(rest[0])
                    elif k == "throttled_usec" and rest:
                        snap["cgroup_throttled_usec"] = int(rest[0])
        except OSError:
            pass
    return snap


def diff_host_telemetry(pre: dict[str, Any], post: dict[str, Any]) -> dict[str, Any]:
    """Summarize actual host contention, steal, and throttling observed during a group."""
    steal_delta = 0
    pinned_total_delta = 0
    for cid, post_c in post.get("pinned_cpu_ticks", {}).items():
        pre_c = pre.get("pinned_cpu_ticks", {}).get(cid, {})
        steal_delta += max(0, int(post_c.get("steal", 0)) - int(pre_c.get("steal", 0)))
        pinned_total_delta += max(0, int(post_c.get("total", 0)) - int(pre_c.get("total", 0)))

    other_busy = max(0, int(post.get("other_cpus_busy_ticks", 0)) - int(pre.get("other_cpus_busy_ticks", 0)))
    other_total = max(0, int(post.get("other_cpus_total_ticks", 0)) - int(pre.get("other_cpus_total_ticks", 0)))
    other_busy_pct = round((other_busy / other_total * 100.0), 2) if other_total > 0 else 0.0
    steal_pct = round((steal_delta / pinned_total_delta * 100.0), 2) if pinned_total_delta > 0 else 0.0

    thr_nr = None
    thr_us = None
    if pre.get("cgroup_nr_throttled") is not None and post.get("cgroup_nr_throttled") is not None:
        thr_nr = max(0, int(post["cgroup_nr_throttled"]) - int(pre["cgroup_nr_throttled"]))
    if pre.get("cgroup_throttled_usec") is not None and post.get("cgroup_throttled_usec") is not None:
        thr_us = max(0, int(post["cgroup_throttled_usec"]) - int(pre["cgroup_throttled_usec"]))

    flags: list[str] = []
    if steal_delta > 0:
        flags.append("HOST_STEAL_DETECTED")
    if thr_us and thr_us > 0:
        flags.append("HOST_CGROUP_THROTTLED")
    if other_busy_pct >= 15.0:
        flags.append("HOST_OTHER_CPU_ACTIVITY")
    if (pre.get("running_tasks") or 0) > 2 or (post.get("running_tasks") or 0) > 2:
        flags.append("HOST_CONCURRENT_RUNNABLE")

    return {
        "loadavg_1m_pre": pre.get("loadavg_1m"),
        "loadavg_1m_post": post.get("loadavg_1m"),
        "running_tasks_pre": pre.get("running_tasks"),
        "running_tasks_post": post.get("running_tasks"),
        "pinned_cpu_steal_ticks_delta": steal_delta,
        "pinned_cpu_steal_pct": steal_pct,
        "other_cpus_busy_pct": other_busy_pct,
        "cgroup_nr_throttled_delta": thr_nr,
        "cgroup_throttled_usec_delta": thr_us,
        "flags": flags,
    }


def machine_info(affinity: list[int], probe_info: dict[str, Any], utc_iso: str) -> dict[str, Any]:
    """Non-private OS & CPU metadata (no hostname, username, or PIDs)."""
    cpu_model = "unknown"
    try:
        cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.M)
        if m:
            cpu_model = m.group(1).strip()
    except OSError:
        pass
    aslr_mode = None
    try:
        aslr_mode = int(Path("/proc/sys/kernel/randomize_va_space").read_text().strip())
    except OSError:
        pass
    return {
        "utc": utc_iso,
        "platform": platform.platform(),
        "arch": platform.machine(),
        "cpu_model": cpu_model,
        "logical_cpus": os.cpu_count(),
        "pinned_cpus": affinity,
        "single_core_pinned": len(affinity) == 1,
        "aslr_default_va_space": aslr_mode,
        "python_version": platform.python_version(),
        "rss_method": probe_info.get("rss_method"),
    }
