#!/usr/bin/env python3
"""Build the compiler from trusted source, check the fixed point and run tests."""

import argparse
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
BIN = ROOT / "bin"
sys.path.insert(0, str(ROOT / "tools"))
if __name__ == "__main__":
    # Running the installed uninstaller must leave the installation unchanged.
    sys.dont_write_bytecode = True
from gordon import __version__
from gordon.targets import HOST, NATIVE

SUFFIX = ".exe" if os.name == "nt" else ""
RELEASE = f"gordon-{__version__}-{'linux-x86_64' if HOST == NATIVE else HOST}"
RECEIPT = ".gordon-install.sha256"

# Each entry names an input, even when a checkout has no Git metadata. Globs would
# also select local projects, verification records and unreviewed source files.
COMMANDS = ("gordon", "gordonc")
SYMLINKS = () if SUFFIX else COMMANDS
EXECUTABLES = {"build.py", "gordon", *("bin/" + name + SUFFIX for name in COMMANDS)}
RELEASE_INPUTS = {
    ".": "README.md assets/icon.svg build/runtime.gd",
    "bootstrap": "launcher.c portable.py seed.h seed.py seed_windows.h windows.c",
    "compiler": """
        a32_arith.gd a32_encode.gd rv32_arith.gd rv32_encode.gd x32_arith.gd x32_encode.gd calls32.gd elf32.gd equality.gd
        lanes.gd lanes_emit.gd lanes_float.gd lanes_width.gd lanes_avx2.gd lanes_avx512.gd lanes_y32.gd lanes_z32.gd
        a64_arith.gd a64_encode.gd neon.gd neon_arith.gd neon_data.gd neon_reduce.gd neon_search.gd sse_reduce.gd sse_search.gd la64_arith.gd la64_encode.gd ppc64_arith.gd ppc64_encode.gd ppc64_link.gd
        s390x_arith.gd s390x_encode.gd s390x_link.gd amd64.gd amd64_math.gd arm64.gd arm64_math.gd machine.gd rv64_arith.gd rv64_encode.gd rv_encode.gd array_loops.gd asm.gd asm_bits.gd asm_branch.gd asm_calls.gd asm_control.gd asm_expr.gd asm_extern.gd asm_frames.gd asm_ops.gd asm_packed.gd asm_parallel.gd asm_search.gd riscv64.gd riscv64_math.gd
        avx2.gd avx512.gd bit_lower.gd bitops.gd blocks.gd bounds.gd calls.gd check.gd checked.gd codec_accel.gd codesign.gd constraints.gd debug.gd debug_elf.gd distinct.gd effects.gd elf.gd expressions.gd fills.gd flags.gd float.gd float_simd.gd float_recurrence.gd float_pairs.gd float_pairs_x86.gd fold.gd frame_alloc.gd generics.gd imports.gd infer.gd
        extern.gd histogram.gd hm_accel.gd inline.gd ir.gd library.gd link.gd liveness.gd llvm.gd llvm_control.gd llvm_expr.gd llvm_extern.gd llvm_math.gd llvm_module.gd llvm_parallel.gd loop_opts.gd loop_promo.gd macho.gd madd.gd main.gd masks.gd names.gd output.gd ownership.gd
        packed.gd parallel.gd parallel_x86.gd parameters.gd parse.gd patterns.gd pe.gd periods.gd portable.gd portable_control.gd portable_expr.gd portable_parallel.gd predicates.gd quantifiers.gd quotients.gd range.gd
        records.gd recursion.gd reductions.gd regions.gd registers.gd reroll.gd rows.gd scan.gd search.gd search_avx.gd select.gd series.gd specialize.gd statements.gd
        std_accel.gd streams.gd strides.gd suite.gd tree.gd types.gd unsigned.gd wasm.gd wasm_control.gd wasm_effects.gd wasm_expr.gd wasm_library.gd wasm_math.gd wasm_module.gd a64_frame.gd x64_encode.gd x64_math.gd word_search.gd x86.gd zero_elim.gd
    """,
    "runtime": """
        arena.s array_loops.s base64.s crypto.s json_simd.s decimal.gd equality.gd uint_io.gd uint_math.gd direct.c direct.ld direct.py embed.py freeze.py linux.json LICENSE-Zig flag_queue.s flags.s float_io.gd float_text.gd hashmap.s heap.s io.s library.h llvm.c macos.json macos.py madd.s parallel.c parallel.s partition.s parallel_linux.h reduce.h schedule.c schedule.h spawn_legacy.h spawn_mainframe.h spawn_risc.h portable_core.h portable_io.h rows.s runtime.s scan.s snapshots.s sort.s streams.s strides.s strings.s wasm.c wasm.json wasm.py wasm_alloc.h wasm_io.h windows.c windows.json windows.py x86.py x86.json
    """,
    "tools": "bench_report.py bench_samples.py benchmarks.html check_abi.py check_exports.py check_host.py check_seed.py check_targets.py check_x86.py cli.py distribute.py",
    "tools/gordon": """
        __init__.py artifacts.py backend_plugin.py binary.py bootstrap.py catalog.py commands.py dev.py doc.py doctor.py export.py fmt.py lex.py library.py link.py lint.py lsp.py
        lsp_actions.py lsp_calls.py lsp_document.py lsp_features.py lsp_index.py lsp_project.py lsp_references.py lsp_syntax.py packages.py project.py
        registry.py replay.py sdk.py sdk_payload.py source_build.py targets.py toolchain.py wasm_library.mjs workspace.py z3.py
    """,
    "tools/gordon/verify": """
        __init__.py bitops.py branches.py checked.py counts.py division.py effects.py engine.py errors.py finite.py floats.py function.py loops.py permutations.py quantifiers.py recursion.py relations.py sequences.py
        solver.py trials.py values.py
    """,
    "std": """
        gordon.lock gordon.toml src/base64.gd src/binary.gd src/bytes.gd src/collections.gd src/crc32c.gd src/hashmap.gd src/heap.gd src/json.gd
        src/lib.gd src/option.gd src/parse.gd src/radix.gd src/sha256.gd src/strings.gd src/utf8.gd src/vec.gd src/writer.gd
        tests/base64.gd tests/binary.gd tests/collections.gd tests/crc32c.gd tests/hashmap.gd tests/heap.gd tests/integers.gd tests/json.gd tests/option.gd
        tests/sha256.gd tests/text.gd tests/utf8.gd tests/vec.gd tests/writer.gd
    """,
    "examples/backends": "calls.gd",
    "examples/frequencies": "gordon.lock gordon.toml src/main.gd tests/count.gd",
    "examples/generics": "gordon.lock gordon.toml src/main.gd src/types.gd tests/values.gd",
    "examples/interop": "calibrate.c calibrate.gd sort.c sort.mjs sort.py sort.rs",
    "examples/language": "events.gd imports.gd",
    "examples/names": """
        gordon.lock gordon.toml src/main.gd tests/points.gd metric/gordon.toml
        metric/src/lib.gd pixels/gordon.toml pixels/src/lib.gd
    """,
    "examples/proofs": """
        affine.gd binary_search.gd bindings.gd bitops.gd checked_input.gd checked_math.gd choices.gd color.gd counterexamples.gd grayscale.gd in_place.gd interval.gd line_count.gd mutual.gd packet.gd parallel.gd permutation.gd polynomial.gd pure.gd quantified.gd range_guard.gd recursion.gd
        sequences.gd series.gd stack.gd sum.gd swap_prefix.gd transfer.gd updates.gd verified.gd
    """,
    "examples/stats": "gordon.lock gordon.toml src/main.gd",
    "examples/verified_search": """
        gordon.lock gordon.toml src/main.gd src/search.gd tests/cli.py tests/search.gd
    """,
    "examples/wordcount": "gordon.lock gordon.toml src/main.gd",
    "editors/vscode": """
        .gitignore .vscodeignore extension.js language-configuration.json package.json
        package-lock.json syntaxes/gordon.tmLanguage.json
    """,
    "docs": """
        android.md architecture.md arm64.md backend-bench.md backend-plugins.md backends.md benchmarks.md binary-search.md bootstrap.md catalog.md checked-math.md comparators.md debugging.md distribution.md doctor.md edit-distance.md editor.md extern.md find.md
        format.md in-place.md interop.md language.md lint.md linux-abi.md loongarch64.md macos.md matmul.md packages.md parallel.md replay.md results.md riscv64.md runtime.md scaling.md seed.md stdlib.md wasm.md
        streams.md targets.md toolchain.md tutorial.md utf8.md vectorization.md verification.md windows.md workspaces.md
    """,
    "bench": "backends.py oracle.py run.py scale.py",
    "bench/results": "linux-x86_64.json scaling.json streams.json matmul.json edit-distance.json find.json backends.json",
    "bench/nostd": "heap.rs linux.rs numeric.rs",
    "bench/find": "main.blood main.gd main.rs measure.py package.blood",
    "bench/matmul": "main.gd measure.py",
    "bench/levenshtein": "main.gd measure.py",
    "bench/streams": "main.blood main.gd main.rs measure.py package.blood",
    **{f"bench/{name}": "main.blood main.gd main.rs nostd.rs package.blood"
       for name in ("echo", "heapsort", "mix", "scan", "sieve")},
    "tests": """
        abi.gd abi_parallel.gd extern.c extern.gd test_android.py test_amd64_platforms.py test_arm64.py test_arm_platforms.py test_direct.py test_backend_bench.py test_backend_plugin.py test_bench_report.py test_binary_search_proof.py test_bitops.py test_bitops_tools.py test_packed.py test_parallel.py test_workers_cli.py test_bootstrap.py test_catalog.py test_checked_math.py test_uint.py test_uint_ffi.py test_uint_tools.py test_verify_uint.py test_codegen.py test_compiler.py test_conditional.py test_conditional_proof.py test_conditional_tools.py test_concurrency.py test_counts.py test_debug.py test_debug_cli.py test_collection_contracts.py test_decimal.py test_dev.py test_differential.py test_distribute.py test_distribution.py
        test_doc.py test_doctor.py test_edit_distance.py test_editor.js test_equality.py test_equality_proof.py test_exports.py test_extern.py test_extern_tools.py test_find_bench.py test_flags.py test_float.py test_float_text.py test_float_tools.py test_fmt.py test_fold_left.py test_fold_tools.py test_generics.py test_ghost.py test_ghost_tools.py test_imports.py test_in_place.py test_int_contracts.py test_lanes.py test_launcher.py test_library_driver.py test_link_inputs.py test_lint.py test_lsp.py test_lsp_actions.py test_lsp_calls.py test_lsp_generics.py test_lsp_imports.py test_lsp_lint.py test_lsp_match.py test_lsp_patterns.py test_lsp_semantic.py
        test_loop_regions.py test_macho.py test_madd.py test_masks.py test_matmul.py test_matrix_report.py test_native_packages.py test_patterns.py test_pe.py test_periods.py test_permutations.py test_predicates.py test_project.py test_pure.py test_pure_tools.py test_quantified_division.py test_quantifiers.py
        test_ranges.py test_records.py test_recursion.py test_reductions.py test_reference_updates.py test_registry.py test_replay.py test_replay_models.py test_reroll.py test_riscv64.py
        test_runtime.py test_scalar_loops.py test_scale.py test_scanner.py test_sdk.py test_search.py test_seed.py test_x86_snapshot.py test_series.py test_std_proofs.py test_streams.py test_strides.py test_vec32.py
        test_targets.py test_toolchain.py test_verified_build.py test_verify.py test_verify_effects.py test_verify_examples.py test_verify_multi_effects.py
        test_verify_bitops.py test_verify_checked.py test_verify_float.py test_verify_fold.py test_verify_io.py test_verify_match.py test_verify_patterns.py test_verify_pure.py test_verify_recursion.py test_verify_sequences.py test_verify_tests.py test_verify_values.py test_wasm.py test_web_exports.py test_witnesses.py test_word_contracts.py test_workspace.py
    """,
}


# Explicit allowlist of optional supplemental benchmark tracks promoted after Stage 1.
# Declaring them here avoids editing build.py after find.json hashes build.py.
OPTIONAL_BENCH_RESULTS = (
    "scaling-8cpu.json",
    "scaling-8cpu-meta.json",
    "fair-scaling-1cpu.json",
    "fair-scaling-1cpu-meta.json",
    "fair-scaling-8cpu.json",
    "fair-scaling-8cpu-meta.json",
    "fair-scaling-1cpu-overwrite.json",
    "fair-scaling-1cpu-overwrite-meta.json",
    "fair-scaling-8cpu-overwrite.json",
    "fair-scaling-8cpu-overwrite-meta.json",
)


def run(*args, **options):
    return subprocess.run(args, check=True, **options)


def fingerprint(file: Path):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def replace(source: Path, destination: Path):
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        shutil.copyfile(source, temporary)
        temporary.chmod(0o755)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def bootstrap(*, release=False, frozen_x86=False):
    from gordon.source_build import build_from_seed

    BUILD.mkdir(exist_ok=True)
    BIN.mkdir(exist_ok=True)
    compiler = ROOT / "compiler"
    # A local compiler module must not change a binary rebuilt from the release manifest.
    if release:
        modules = (compiler / name for name in RELEASE_INPUTS["compiler"].split())
    else:
        modules = compiler.glob("*.gd")
    binary, launcher = build_from_seed(ROOT, modules, frozen_x86=frozen_x86)
    replace(binary, BIN / ("gordonc" + SUFFIX))
    replace(launcher, BIN / launcher.name)
    print(f"stage1 = stage2 = stage3  sha256 {fingerprint(binary)}", flush=True)


def release_files(root=None):
    root = root or ROOT
    files = [root / name for name in EXECUTABLES]
    files.extend(root / folder / name for folder, names in RELEASE_INPUTS.items()
                 for name in names.split())
    for name in OPTIONAL_BENCH_RESULTS:
        path = root / "bench/results" / name
        if path.exists() or path.is_symlink():
            files.append(path)
    for path in sorted(files, key=str):
        if not path.is_file() or path.resolve() != path:
            raise SystemExit(f"expected regular release file without symlinks: {path}")
        yield path


def release_mode(relative: Path):
    return 0o755 if relative.as_posix() in EXECUTABLES else 0o644


def copy_release(destination: Path):
    for source in release_files():
        relative = source.relative_to(ROOT)
        path = destination / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, path)
        path.chmod(release_mode(relative))


def test(root: Path, *, release=False):
    if HOST != NATIVE:
        print(f"Running {HOST} SDK and project tests", flush=True)
        run(sys.executable, "tools/check_host.py", "--backend", "native", cwd=root)
        cli = root / "bin" / ("gordon" + SUFFIX)
        env = os.environ.copy()
        env.pop("GORDONC", None)
        for lock in sorted(root.rglob("gordon.lock")):
            run(cli, "test", "--locked", cwd=lock.parent, env=env)
        return
    env = dict(os.environ, PATH=f"{root / 'bin'}:{os.environ['PATH']}")
    env.pop("GORDONC", None)
    cli = root / "bin/gordon"
    run(cli, "doctor", cwd=root, env=env)
    run(cli, "bootstrap", "--backend", "native", cwd=root, env=env)
    sources = sorted(root.rglob("*.gd"))
    print(f"Checking formatting of {len(sources)} Gordon sources", flush=True)
    run(cli, "fmt", "--check", *sources, cwd=root, env=env)

    # Keep local test discovery during development. A release must pass on its own.
    suite = root if release else ROOT
    env["PYTHONPATH"] = str(suite / "tools")
    run(sys.executable, "-m", "unittest", "discover", "-s", "tests", cwd=suite, env=env)

    for mode in ((), ("--parallel",)):
        run(sys.executable, "tools/check_abi.py", *mode, "--backend", "native",
            "--target", "x86_64-linux", "--require-run", cwd=root, env=env)
    for lock in sorted(root.rglob("gordon.lock")):
        print(f"Testing {lock.parent.relative_to(root)} --locked", flush=True)
        run(cli, "test", "--locked", cwd=lock.parent, env=env)

    examples = root / "examples"
    for name, data, expected in (
        ("frequencies", b"7 2 7 -1 2 7\n", b"7 3\n2 2\n-1 1\n"),
        ("generics", b"", b"12 apples\nno note\n"),
        ("names", b"", b""),
        ("stats", b"4 -2 1 0\n", b"count 4\nmin -2\nmax 4\nmedian 0.5\n"),
        ("wordcount", b"one two\n", b"1 2 8\n"),
    ):
        result = run(cli, "run", "--locked", cwd=examples / name, env=env,
                     input=data, stdout=subprocess.PIPE)
        if result.stdout != expected:
            raise SystemExit(f"{name}: expected {expected!r}, got {result.stdout!r}")

    run(cli, "verify", "std", "--locked", "--total", "-j", "4", "--timeout-ms", "30000", cwd=root, env=env)
    run(cli, "verify", "examples/proofs/verified.gd", "--total", cwd=root, env=env)
    run(cli, "run", "examples/proofs/verified.gd", cwd=root, env=env)
    run(cli, "verify", "examples/proofs/checked_math.gd", "--total", cwd=root, env=env)
    for name in ("bindings", "packet", "bitops"):
        binary = root / "build" / name
        run(cli, "verify", f"examples/proofs/{name}.gd", "--total", "--erase-contracts", "-o", binary,
            cwd=root, env=env)
        run(binary, cwd=root)
    color = root / "build/color"
    run(cli, "verify", "examples/proofs/color.gd", "--total", "--allow-io", "--erase-contracts",
        "-o", color, "--emit-smt", root / "color-trace", cwd=root, env=env)
    run(cli, "replay", root / "color-trace", "--source", "examples/proofs/color.gd",
        "--binary", color, cwd=root, env=env)
    if run(color, stdout=subprocess.PIPE).stdout != b"0\n128\n255\n":
        raise SystemExit("verified floating-point color conversion failed")
    search = examples / "verified_search"
    (search / "target").mkdir(exist_ok=True)
    binary = search / "target/verified_search"
    trace = root / "trace"
    run(cli, "verify", "--locked", "--total", "--allow-io", "--timeout-ms", "30000",
        "-o", binary, "--emit-smt", trace, cwd=search, env=env)
    run(cli, "replay", trace, "--source", ".", "--locked", "--binary", binary, cwd=search, env=env)
    run(sys.executable, "tests/cli.py", cwd=search, env=env)


def write_archive(root: Path, paths, output: Path, release: str):
    files = sorted((path.relative_to(root).as_posix(), path) for path in paths)
    if output.suffix == ".zip":
        with zipfile.ZipFile(output, "w") as package:
            for name, path in files:
                info = zipfile.ZipInfo(f"{release}/{name}", date_time=(1980, 1, 1, 0, 0, 0))
                info.create_system = 3
                mode = 0o755 if name in {"bin/gordon.exe", "bin/gordonc.exe"} else release_mode(Path(name))
                info.external_attr = (0o100000 | mode) << 16
                package.writestr(info, path.read_bytes(), zipfile.ZIP_DEFLATED, compresslevel=9)
        return
    with output.open("wb") as raw, gzip.GzipFile(
        fileobj=raw, filename="", mode="wb", mtime=0, compresslevel=9
    ) as gz, tarfile.open(mode="w|", fileobj=gz) as package:
        for name, path in files:
            info = tarfile.TarInfo(f"{release}/{name}")
            info.size = path.stat().st_size
            info.mode = release_mode(Path(name))
            with path.open("rb") as stream:
                package.addfile(info, stream)


def dist(root=None):
    root = root or ROOT
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        archive = Path(tmp) / (RELEASE + (".zip" if SUFFIX else ".tar.gz"))
        write_archive(root, release_files(root), archive, RELEASE)
        checksum = f"{fingerprint(archive)}  {archive.name}\n"
        digest = archive.with_name(archive.name + ".sha256")
        digest.write_bytes(checksum.encode("ascii"))
        archive.replace(BUILD / archive.name)
        digest.replace(BUILD / digest.name)
    print(checksum, end="")


def _manifest():
    return {
        "RELEASE": RELEASE,
        "EXECUTABLES": EXECUTABLES,
        "RELEASE_INPUTS": RELEASE_INPUTS,
        "OPTIONAL_BENCH_RESULTS": OPTIONAL_BENCH_RESULTS,
        "release_files": release_files,
    }


def installed_digest(root: Path):
    from gordon import sdk

    try:
        return sdk.installed_digest(root)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def install(prefix: Path, *, source: Path | None = None, from_source: bool = False,
            sha256: str | None = None, frozen_x86: bool = False):
    from gordon import sdk

    try:
        return sdk.install(prefix, root=ROOT, manifest=_manifest(), source=source,
                           from_source=from_source, sha256=sha256, frozen_x86=frozen_x86)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def upgrade(prefix: Path, *, source: Path | None = None, from_source: bool = False,
            sha256: str | None = None, frozen_x86: bool = False):
    from gordon import sdk

    try:
        return sdk.upgrade(prefix, root=ROOT, manifest=_manifest(), source=source,
                           from_source=from_source, sha256=sha256, frozen_x86=frozen_x86)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def uninstall(prefix: Path):
    from gordon import sdk

    try:
        return sdk.uninstall(prefix, release=RELEASE)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("command", choices=("build", "test", "dist", "install", "upgrade", "uninstall"),
                        nargs="?", default="build")
    parser.add_argument("--prefix", type=Path, default=None,
                        help="installation prefix (default: ~/.local)")
    parser.add_argument("--from", dest="source", type=Path, metavar="PATH",
                        help="install or upgrade from a pre-built release archive or SDK directory")
    parser.add_argument("--sha256", metavar="FILE|HEX",
                        help="expected SHA-256 digest or .sha256 file for a --from archive")
    parser.add_argument("--frozen-x86", action="store_true",
                        help="use the checked x86-64 runtime snapshot even with GNU binutils installed")
    args = parser.parse_args(argv)
    if args.source is not None and args.command not in {"install", "upgrade"}:
        parser.error("--from is only valid with install or upgrade")
    if args.sha256 is not None and args.source is None:
        parser.error("--sha256 requires --from ARCHIVE")
    if args.frozen_x86 and (args.command == "uninstall" or args.source is not None):
        parser.error("--frozen-x86 cannot be combined with uninstall or --from")
    if args.command == "uninstall":
        prefix = args.prefix if args.prefix is not None else Path.home() / ".local"
        uninstall(prefix)
        return
    if args.command in {"install", "upgrade"}:
        prefix = args.prefix if args.prefix is not None else Path.home() / ".local"
        action = install if args.command == "install" else upgrade
        action(prefix, source=args.source, from_source=args.source is None,
               sha256=args.sha256, frozen_x86=args.frozen_x86)
        return
    bootstrap(release=args.command == "dist", frozen_x86=args.frozen_x86)
    if args.command in {"test", "dist"}:
        # Package the tested copy even if the working tree changes during the suite.
        with tempfile.TemporaryDirectory(prefix="gordon release ") as directory:
            root = Path(directory).resolve()
            copy_release(root)
            test(root, release=args.command == "dist")
            if args.command == "dist":
                dist(root)


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(errors="backslashreplace")
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode or 1)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"build: {exc}")
