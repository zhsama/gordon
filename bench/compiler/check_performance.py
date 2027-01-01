"""Catch repeated scans of shared types, reference bindings and strings."""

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

    # Split a field chain below the per-expression parser limit. Projecting
    # directly from a match should only visit each field a constant number of times.
    depth = 704
    layers = "".join(f"struct L{i + 1} {{ v:L{i} }}\n" for i in range(depth - 1))
    prefix = ("struct L0 { v:i64 }\n" + layers + "enum Opt[T] { Some(T), None }\n"
              f"fn read(x:L{depth - 1}, m:Opt[L{depth - 1}]) {{ var y=0;\n")
    half = ".v" * (depth // 2)
    direct = f"y=(x{half}){half};\n"
    matched = f"y=((match m {{ Some(v)=>{{v}} None=>{{x}} }}){half}){half};\n"
    yield "nested projections", prefix + direct * 64 + "} fn main() {}", prefix + matched * 64 + "} fn main() {}"


def pure(distinct):
    parts = []
    for i in range(32000):
        result = f"Box{i if distinct else 0:05}"
        parts.append(f"struct Box{i:05} {{ v:i64 }}\n"
                     f"pure fn keep{i}(x:{result})->{result} {{ return x; }}\n")
    return "".join(parts) + "fn main() {}"


def rebindings(late, local):
    n = 2048
    seed = 'concat(input,"!")' if local else 'input'
    expected = "ok!" if local else "ok"
    targets = "".join(f"var x{i}=seed;\n" for i in range(n))
    source = "var shared=seed;\n"
    declarations = targets + source if late else source + targets
    writes = "shared=seed;\n" * n + "".join(f"x{i}=shared;\n" for i in range(n))
    return f"""
        fn last(n:i64,input:str)->str {{
            let seed={seed};
            var saved=seed;
            for i in 0..n {{
                let tmp=buf(4096+i);
                {declarations}
                {writes}
                saved=x{n - 1};
            }}
            return saved;
        }}
        fn main() {{ assert(last(2048,"ok")=="{expected}"); }}
    """


def shared_payload(inline):
    n = 256
    params = ",".join(f"x{i}:T" for i in range(n))
    names = ",".join(f"x{i}" for i in range(n))
    fields = ",".join(["str"] * n)
    values = ",".join(['"ok"'] + ['"other"'] * (n - 1))
    call = "first(" + ",".join(["row"] * n) + ")"
    subject = f"match {call}" if inline else f"let temp={call}; match temp"
    return f"""
        enum Row {{ Full({fields}) }}
        fn first[T]({params})->T {{ return x0; }}
        fn main() {{
            let row=Full({values});
            var saved="";
            for i in 0..2048 {{
                let scratch=buf(4096+i);
                var selected="";
                {subject} {{
                    Full({names})=>{{ selected=first({names}); }}
                }}
                saved=selected;
            }}
            assert(saved=="ok");
        }}
    """


def limit_memory():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


def commands(directory):
    paths = [directory / name for name in ("control.gd", "stress.gd")]
    for name, control, stress in cases():
        paths[0].write_text(control)
        paths[1].write_text(stress)
        yield name, [[COMPILER, "--check", path] for path in paths]

    # Lifetime planning runs during code generation. A missed opportunity
    # to reclaim the scratch buffers would exhaust the address space.
    for name, control, stress in (
        ("shared reference writes", rebindings(False, False), rebindings(True, False)),
        ("shared local reference writes", rebindings(False, True), rebindings(True, True)),
        ("shared match subject", shared_payload(False), shared_payload(True)),
    ):
        for path, source in zip(paths, (control, stress)):
            path.write_text(source)
        yield name, [[COMPILER, path, "-o", path.with_suffix("")] for path in paths]
        for path in paths:
            subprocess.run([path.with_suffix("")], preexec_fn=limit_memory, check=True, timeout=5)

    # Build once. Both runs compare two references to the same string.
    source = directory / "strings.gd"
    binary = directory / "strings"
    source.write_text("""
        fn count(a: str, b: str) -> i64 {
            var matches = 0;
            for i in 0..32768 {
                if a == b { matches = matches + 1; }
            }
            return matches;
        }
        fn main() {
            let s = text(buf(32768), parse_int(arg(1)));
            assert(count(s, s) == 32768);
        }
    """)
    subprocess.run([COMPILER, source, "-o", binary], check=True, timeout=30)
    yield "shared string equality", [[binary, "16"], [binary, "32768"]]


def cpu_time(command):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    subprocess.run(command, check=True, timeout=30)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return after.ru_utime - before.ru_utime + after.ru_stime - before.ru_stime


def main():
    os.sched_setaffinity(0, {max(os.sched_getaffinity(0))})
    failures = []
    with tempfile.TemporaryDirectory() as directory:
        for name, pair in commands(Path(directory)):
            # Discard the warm-up pair and alternate the order of the measured pairs.
            samples = [[], []]
            for i in range(6):
                for j in (i % 2, 1 - i % 2):
                    samples[j].append(cpu_time(pair[j]))
            normal, heavy = (row[1:] for row in samples)
            ratio = median(h / n for n, h in zip(normal, heavy))
            print(f"{name} CPU medians {median(normal) * 1000:.2f} ms -> {median(heavy) * 1000:.2f} ms "
                  f"(paired {ratio:.2f}x, limit {LIMIT:g}x)", flush=True)
            if ratio > LIMIT:
                failures.append(name)
    if failures:
        raise SystemExit("Excessive cost in " + ", ".join(failures))


if __name__ == "__main__":
    main()
