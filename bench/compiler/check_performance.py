"""Catch repeated work proportional to the full width of an existing type."""

import os
from pathlib import Path
import resource
from statistics import median
import subprocess
import tempfile


COMPILER = Path(__file__).resolve().parents[2] / "bin/gordonc"
LIMIT = 4.0


def cases():
    # Both files declare the same instances. Only the type used repeatedly differs.
    n = 4096
    params = ",".join(f"T{i}" for i in range(n))
    args = ",".join(["i64"] * n)
    header = f"""
        struct Wide[{params}] {{ value:T0 }}
        struct Slim[T0] {{ value:T0 }}
        enum Many[{params}] {{ Full(T0) }}
        enum Few[T0] {{ Item(T0) }}
        fn keep[T](v:T)->T {{ return v; }}
        fn main() {{
            var w:Wide[{args}]=Wide(0);
            var s:Slim[i64]=Slim(0);
            var a:Many[{args}]=Full(0);
            var b:Few[i64]=Item(0);
            var x=0;
    """
    for name, control, wide in (
        ("struct constructor", "s=Slim(1);", "w=Wide(1);"),
        ("enum constructor", "b=Item(1);", "a=Full(1);"),
        ("pattern binding", "match b { Item(v)=>{x=v;} }", "match a { Full(v)=>{x=v;} }"),
        ("inferred call", "s=keep(s);", "w=keep(w);"),
        ("field projection", "x=(if true{s}else{s}).value;", "x=(if true{w}else{w}).value;"),
    ):
        yield name, header + (control + "\n") * n + "}", header + (wide + "\n") * n + "}"

    yield "immutable return types", pure(False), pure(True)


def pure(distinct):
    parts = []
    for i in range(32000):
        result = f"Box{i if distinct else 0:05}"
        parts.append(f"struct Box{i:05} {{ v:i64 }}\n"
                     f"pure fn keep{i}(x:{result})->{result} {{ return x; }}\n")
    return "".join(parts) + "fn main() {}"


def check_time(source):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run([COMPILER, "--check", source], check=True, timeout=30)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return after.ru_utime - before.ru_utime + after.ru_stime - before.ru_stime


def main():
    os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})
    failures = []
    with tempfile.TemporaryDirectory() as directory:
        paths = [Path(directory) / name for name in ("control.gd", "stress.gd")]
        for name, control, stress in cases():
            paths[0].write_text(control)
            paths[1].write_text(stress)
            # Discard the warm-up pair and alternate the order of the measured pairs.
            samples = [[], []]
            for i in range(6):
                for j in (i % 2, 1 - i % 2):
                    samples[j].append(check_time(paths[j]))
            normal, heavy = (row[1:] for row in samples)
            ratio = median(h / n for n, h in zip(normal, heavy))
            print(f"{name} CPU medians {median(normal) * 1000:.2f} ms -> {median(heavy) * 1000:.2f} ms "
                  f"(paired {ratio:.2f}x, limit {LIMIT:g}x)", flush=True)
            if ratio > LIMIT:
                failures.append(name)
    if failures:
        raise SystemExit("Excessive type-checking cost in " + ", ".join(failures))


if __name__ == "__main__":
    main()
