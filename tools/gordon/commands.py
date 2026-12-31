"""Compiler invocations, cached project builds and isolated test entry points."""

from __future__ import annotations

import hashlib
import json
import os
import time
from argparse import Namespace
from contextlib import ExitStack
from pathlib import Path

from .artifacts import LEGACY_TARGET, TARGET, clean, directory_lock, generate, staged, write_project
from .project import (LEGACY_LOCK, LEGACY_MANIFEST, LOCK, MANIFEST, Project, canonical, find_root,
                      fingerprint, regular_file, resolve, source_files, sources)
from .targets import DIRECT, HOST, NATIVE, WASI, artifact_name, list_targets, select_backend, target_output


BUNDLED_COMPILER = Path(__file__).resolve().parents[2] / "bin" / artifact_name("gordonc", HOST)


def _compiler() -> Path:
    if "GORDONC" in os.environ:
        return canonical(Path(os.environ["GORDONC"]))
    local = BUNDLED_COMPILER
    if local.is_file():
        return local
    import shutil

    executable = shutil.which("gordonc")
    if not executable:
        raise ValueError("cannot find gordonc, build the compiler or set GORDONC")
    return Path(executable).resolve()


def _run(path: Path, args: list[str], cwd: Path | None = None, snapshot: Path | None = None,
         runner: list[str] | None = None) -> int:
    import subprocess

    executable = snapshot / path.name if snapshot else path
    if runner:
        # A runner opens its argument itself, so pass the pinned image, not the cache path.
        status = subprocess.run([*runner, executable, *args], cwd=cwd).returncode
    else:
        status = subprocess.run([path, *args], executable=executable, cwd=cwd).returncode
    return status if status >= 0 else 128 - status


def _check(files: list[Path], *, library: bool, stats: bool = False) -> None:
    flags = ["--check"]
    if stats:
        flags.append("--stats")
    if library:
        flags.append("--lib")
    import subprocess

    subprocess.run([_compiler(), *flags, *files], check=True)


def _check_project(project: Project) -> None:
    _check(project.sources(), library=project.package.kind == "lib")


def _destination(path: Path) -> Path:
    destination = canonical(path.parent) / path.name
    if (os.path.normcase(path.name) in {MANIFEST, LOCK, LEGACY_MANIFEST, LEGACY_LOCK}
            or os.path.normcase(path.suffix) == ".gd" or path.is_symlink()
            or any(parent.match(str(managed)) for managed in (TARGET, LEGACY_TARGET)
                   for parent in (destination, *destination.parents))
            or (path.exists() and regular_file(path).stat().st_nlink > 1)):
        raise ValueError(f"refusing to overwrite an input, alias or managed output: {path}")
    return destination


def _check_link_output(output: Path, inputs: tuple[Path, ...]) -> None:
    if inputs and output.exists() and any(output.samefile(path) for path in inputs):
        raise ValueError(f"output would overwrite a --link input: {output}")


class Build:
    """Share a content fingerprint across multiple entry points of one suite."""

    def __init__(self, root: Path, files: list[Path], project: Project | None = None,
                 extra: Path | None = None, *, link_inputs: tuple[Path, ...] = ()):
        self.root = root
        self.files = files
        self.project = project
        self.extra = extra
        self.native = project.native_files() if project else ()
        self.link_inputs = link_inputs
        self.compiler = _compiler()
        self.revision = self._revision()
        self.inputs = fingerprint([self.compiler, *files, *self.native], root)

    def _revision(self) -> list[tuple[int, int, int]]:
        # ctime also catches an edit reverted before the compiler exits.
        return [(s.st_dev, s.st_ino, s.st_ctime_ns)
                for s in map(Path.stat, [self.compiler, *self.files, *self.native])]

    def validate(self, *, compiled: bool = False) -> None:
        compiler = _compiler()
        changed = compiler != self.compiler or self._revision() != self.revision
        if compiled and not changed:
            # Discover added files and changed dependency edges as well as edits
            # to known inputs, even on filesystems with coarse timestamps.
            project = resolve(self.root) if self.project else None
            files = project.sources() if project else self.files
            if self.extra:
                files = files + source_files(self.extra)
            changed = (project != self.project or
                       fingerprint([compiler, *files, *self.native], self.root) != self.inputs)
        if changed:
            raise ValueError("compiler or source changed during build, please retry")

    def artifact(self, name: str, flags: tuple[str, ...] = (), *, target: str | None = HOST,
                 output: Path | None = None, backend: str = "auto", plugin: Path | None = None) -> Path:
        """A null target requests the selected backend's textual representation."""
        inputs = self.link_inputs
        if target is not None and self.native:
            inputs = tuple(p for p in self.native if p.suffix == ".c") + inputs
            backend = select_backend(target, backend, linked=True)
            if plugin or any(f in flags for f in ("--debug", "--sse2", "--avx2")):
                raise ValueError("projects with [native] C sources cannot use --backend-plugin, --debug, --sse2 or --avx2")
            if backend != "native" and "--scalar" in flags:
                raise ValueError("--scalar requires --backend native with [native] C sources")

        def compile_to(path: Path) -> None:
            with target_output(path, target, backend, inputs) as (mode, dest):
                if plugin:
                    from .backend_plugin import emit

                    emit(plugin, self.compiler, flags, self.files, dest, target, backend)
                else:
                    import subprocess

                    subprocess.run([self.compiler, *flags, *mode, "-o", dest, *self.files], check=True)
            if target not in (None, WASI) and not os.access(path, os.X_OK):
                raise ValueError(f"compiler did not produce an executable for {name}")
            self.validate(compiled=True)

        self.validate()
        if plugin:
            name += ".plugin"
        final = output or self.root / TARGET / artifact_name(name, target, backend, linked=bool(inputs))
        _check_link_output(final, self.native + self.link_inputs)
        if plugin and final.exists() and final.samefile(plugin):
            raise ValueError(f"output would overwrite the backend plugin: {final}")
        if output is not None:
            with staged(output) as path:
                compile_to(path)
            return output
        key = None
        if not plugin and not inputs and target in DIRECT and select_backend(target, backend) == "native":
            # Statistics describe this invocation. Rebuild to print them, but
            # the resulting binary is reusable by a subsequent ordinary run.
            options = tuple(flag for flag in flags if flag != "--stats")
            key = hashlib.sha256(json.dumps([str(self.root), self.inputs, options, target]).encode()).hexdigest()
        return generate(self.root, final.name, key, compile_to, force="--stats" in flags)


def _binary(project: Project, target: str | None = HOST, output: Path | None = None,
            backend: str = "auto", plugin: Path | None = None, *, flags: tuple[str, ...] = (),
            link_inputs: tuple[Path, ...] = ()) -> Path:
    build = Build(project.package.root, project.sources(), project, link_inputs=link_inputs)
    return build.artifact(project.package.name, flags, target=target, output=output, backend=backend, plugin=plugin)


def has_entry_prefix(name: str, prefix: str) -> bool:
    return name.rsplit("::", 1)[-1].startswith(prefix)


def _entries(files: list[Path], prefix: str) -> list[str]:
    from .lex import tokens

    names = set()
    for path in files:
        try:
            stream = tokens(path.read_text("utf-8"))
        except ValueError as exc:
            raise ValueError(f"{path}:{exc}") from exc
        previous = None
        foreign = False
        for token in stream:
            if token.kind == "comment":
                continue
            if token.text == "extern":
                foreign = True
            if previous == "fn" and not foreign and token.kind == "name" and has_entry_prefix(token.text, prefix):
                if token.text in names:
                    raise ValueError(f"{path}: duplicate function {token.text}")
                names.add(token.text)
            if previous == "fn":
                foreign = False
            previous = token.text
    return sorted(names)


def suite_inputs(command: str, project: Project | None,
                 files: list[Path]) -> tuple[list[Path], list[str], Path | None]:
    candidates = files
    extra_dir = None
    if project:
        extra_dir = project.package.root / ("benches" if command == "bench" else "tests")
        extra = source_files(extra_dir)
        files = files + extra
        candidates = project.package.files + extra
    return files, _entries(candidates, command + "_"), extra_dir


def _test_batches(selected: list[str], args: Namespace):
    # Bound extra argv space as well as the number of hard links per image.
    # Windows has a 32767-character command line including source paths.
    batch = {}
    size = 0
    for name in selected:
        label = artifact_name("test." + name.replace("::", "."), args.target, args.backend, linked=bool(args.link))
        cost = len(name) + len(label) + 16
        if batch and size + cost > 8192:
            yield batch
            batch = {}
            size = 0
        batch[name] = label
        size += cost
    if batch:
        yield batch


def _suite(args: Namespace, project: Project | None, files: list[Path],
           root: Path, runs: ExitStack) -> tuple[dict[str, Path], int]:
    benchmark = args.command == "bench"
    files, entries, extra_dir = suite_inputs(args.command, project, files)
    selected = [name for name in entries if args.filter in name]
    if args.list:
        for name in selected:
            print(name)
        return {}, 0
    if not selected:
        _check(files, library=not project or project.package.kind == "lib")
        return {}, len(entries)
    build = Build(root, files, project, extra_dir, link_inputs=args.link)
    options = _compiler_flags(args)
    images = {}
    # Third-party compiler overrides only need to support the ordinary entry flag.
    if (not benchmark and len(selected) > 1 and not args.no_batch
            and build.compiler == BUNDLED_COMPILER.resolve()):
        for i, batch in enumerate(_test_batches(selected, args)):
            flags = tuple(arg for name, label in batch.items() for arg in ("--test-case", name, label))
            image = build.artifact(f"test.suite.{i}", options + flags, target=args.target, backend=args.backend)
            images.update((name, (label, image)) for name, label in batch.items())
    else:
        for name in selected:
            artifact = name.replace("::", ".")
            image = build.artifact(f"{args.command}.{artifact}", (*options, "--entry", name),
                                   target=args.target, backend=args.backend)
            images[name] = image.name, image

    # Keep this generation alive after releasing the project lock. Each new
    # process sees its own test basename without consuming a program argument.
    import tempfile

    snapshot = Path(runs.enter_context(tempfile.TemporaryDirectory(dir=root / TARGET)))
    executables = {}
    for name, (label, image) in images.items():
        alias = snapshot / label
        if alias.exists():  # Distinct case-sensitive names on a case-insensitive volume.
            alias = snapshot / str(len(executables)) / label
            alias.parent.mkdir()
        os.link(image, alias)
        executables[name] = alias
    return executables, len(entries) - len(selected)


def _run_suite(args: Namespace, executables: dict[str, Path], filtered: int,
               cwd: Path | None = None) -> int:
    if args.list:
        return 0
    benchmark = args.command == "bench"
    if benchmark:
        from statistics import median

    failed = []
    for name, executable in executables.items():
        samples = []
        for _ in range(args.iterations if benchmark else 1):
            start = time.perf_counter_ns()
            status = _run(executable, [], cwd, runner=args.runner)
            samples.append(time.perf_counter_ns() - start)
            if status:
                failed.append(name)
                print(f"{args.command} {name} ... FAILED (exit {status})", flush=True)
                break
        else:
            result = "ok"
            if benchmark:
                result = f"{median(samples) / 1000:.1f} us median ({len(samples)} runs)"
            print(f"{args.command} {name} ... {result}", flush=True)
    print(f"{len(executables) - len(failed)} passed, {len(failed)} failed, {filtered} filtered out")
    return int(bool(failed))


def _compiler_flags(args: Namespace) -> tuple[str, ...]:
    flags = tuple("--" + name for name in ("debug", "stats", "scalar", "sse2", "avx2")
                  if getattr(args, name, False))
    if getattr(args, "workers", None):
        flags += ("--workers", str(args.workers))
    return flags


def _standalone(args: Namespace) -> int:
    if args.locked:
        raise ValueError("--locked requires a project")
    flags = list(_compiler_flags(args))
    if args.command in {"build", "check"}:
        if args.command == "check":
            flags.append("--check")
        if args.lib:
            flags.append("--lib")
        if args.dump_ir:
            flags.append("--dump-ir")
        if args.entry:
            flags.extend(["--entry", args.entry])
        # Debuggers may start in another directory. Give gordonc absolute source paths.
        if args.command == "build" and (args.debug or args.workers or args.target or args.emit or args.backend_plugin
                                        or args.backend != "auto" or (HOST != NATIVE and not args.dump_ir)):
            files = []
            for path in map(Path, args.files):
                if not path.is_file():
                    raise ValueError(f"expected a .gd file: {path}")
                files.extend(sources(path))
            target = None if args.emit else args.target or HOST
            default = "a.out" if target == HOST and os.name != "nt" else artifact_name("a", target, args.emit or "auto")
            build = Build(Path.cwd(), files, link_inputs=args.link)
            output = _destination(Path(args.output or default))
            build.artifact(default, tuple(flags), target=target, output=output, backend=args.backend,
                           plugin=args.backend_plugin)
            return 0
        if args.output:
            flags.extend(["-o", args.output])
        return _run(_compiler(), [*flags, *args.files])
    if not args.file.is_file():
        raise ValueError(f"expected a .gd file: {args.file}")
    files = sources(args.file)
    import tempfile

    with tempfile.TemporaryDirectory(prefix="gordon-") as directory:
        if args.command == "run":
            import subprocess

            output = Path(directory) / artifact_name("main", args.target)
            with target_output(output, args.target, args.backend, args.link) as (mode, dest):
                subprocess.run([_compiler(), *flags, *mode, "-o", dest, *files], check=True)
            return _run(output, args.program_args, runner=args.runner)
        with ExitStack() as runs:
            return _run_suite(args, *_suite(args, None, files, Path(directory), runs))


def execute(args: Namespace, resources: ExitStack) -> int:
    command = args.command
    if command == "targets":
        list_targets()
        return 0
    if command in {"init", "new"}:
        from .packages import scaffold

        scaffold(args.directory, new=command == "new", library=args.lib, name=args.name)
        return 0
    if args.file or args.files:
        return _standalone(args)
    if command == "index":
        from . import catalog

        catalog.export(args.registry, args.output)
        return 0
    if command == "search":
        if isinstance(args.registry, Path):
            from . import registry

            registry.search(args.registry, args.query)
        else:
            from . import catalog

            catalog.search(args.registry, args.query)
        return 0
    if command in {"add", "update", "install"} and args.registry is not None:
        spec = args.name if command == "add" else args.release
        if isinstance(args.registry, Path):
            from . import registry

            args.selected = registry.lookup(args.registry, spec)
        elif not hasattr(args, "selected"):
            from . import catalog

            # Resolve once after workspace selection, before taking any project locks.
            args.selected = resources.enter_context(catalog.download(args.registry, spec))
    if command == "uninstall":
        from . import registry

        registry.uninstall(args.root, args.name)
        return 0
    if command == "install":
        from . import registry

        if args.registry:
            project = args.selected
        else:
            root = canonical(args.path) if args.path else find_root(Path.cwd())
            with directory_lock(root):
                project = resolve(root)
                write_project(project, locked=args.locked)
        # Record the selected sources before waiting on another install. An
        # explicit output bypasses the cache and keeps revision checks active.
        build = Build(project.package.root, project.sources(), project, link_inputs=args.link)
        registry.install(project, args.root, lambda path: build.artifact(
            project.package.name, output=path, backend=args.backend))
        return 0
    root = find_root(Path.cwd())
    with ExitStack() as runs:
        with directory_lock(root):
            if command not in {"run", "test", "bench"}:
                return _project(args, root)
            project = resolve(root)
            if command == "run" or not args.list or args.locked:
                write_project(project, locked=args.locked)
            if command == "run":
                if project.package.kind != "bin":
                    raise ValueError("cannot run a library, use 'gordon test' or add src/main.gd")
                binary = _binary(project, args.target, backend=args.backend, flags=_compiler_flags(args),
                                 link_inputs=args.link)
                import tempfile

                snapshot = Path(runs.enter_context(tempfile.TemporaryDirectory(dir=root / TARGET)))
                os.link(binary, snapshot / binary.name)
            else:
                suite, filtered = _suite(args, project, project.sources(), root, runs)
        if command == "run":
            return _run(binary, args.program_args, snapshot=snapshot, runner=args.runner)
        return _run_suite(args, suite, filtered, root)


def _project(args: Namespace, root: Path) -> int:
    command = args.command
    if command == "clean":
        print(f"Removed {clean(root)} generated files")
        return 0
    if command == "update" and args.release is not None:
        from . import registry

        registry.import_library(root, args.selected, _check_project, update=True)
        return 0
    if command in {"add", "remove"}:
        if command == "add" and args.path is None:
            from . import registry

            if args.registry:
                library = args.selected
            else:
                library = resolve(Path(__file__).resolve().parents[2] / "std", confined=True)
                if library.package.name != "std":
                    raise ValueError("the bundled standard library must be named std")
            registry.import_library(root, library, _check_project)
        else:
            from .packages import change_dependency

            change_dependency(root, args.name, args.path)
        return 0

    project = resolve(root)
    pkg = project.package
    output = None
    header = command == "build" and args.emit == "extern-header"
    if command == "build" and pkg.kind == "lib" and not header:
        # A mixed workspace checks libraries and links only binary members.
        if args.binary_option and not (args.workspace or args.package):
            raise ValueError(f"{args.binary_option} requires a binary package, libraries are only type-checked")
        if args.debug or args.output:
            option = "--debug" if args.debug else "-o"
            raise ValueError(f"{option} requires a binary package, libraries are only type-checked")
    if command == "build" and args.output:
        output = _destination(Path(args.output))
        if output == root / TARGET.parent:
            raise ValueError(f"refusing to overwrite the target directory: {output}")
    if command not in {"tree", "metadata"} or args.locked:
        write_project(project, locked=args.locked)
    if command in {"lock", "update"}:
        print(f"Locked {len(project.packages) - 1} dependencies")
    elif command == "metadata":
        print(json.dumps(dict(root=pkg.name, packages=project.records(),
                              sources=[str(p) for p in project.sources()],
                              target_directory=str(root / TARGET)), indent=2))
    elif command == "tree":
        print(project.tree())
    elif command == "vendor":
        from .packages import vendor

        vendor(project, args.directory)
    elif command == "package":
        from .packages import package

        package(project)
    elif command == "publish":
        from . import registry

        registry.publish(project, args.registry, _check_project)
    elif command == "check" or (pkg.kind == "lib" and not header):
        _check(project.sources(), library=pkg.kind == "lib", stats=command == "build" and args.stats)
        print(f"Checked {pkg.kind} {pkg.name}")
    else:
        target = None if args.emit else args.target or HOST
        binary = _binary(project, target, output, args.backend, args.backend_plugin, flags=_compiler_flags(args),
                         link_inputs=args.link)
        print(f"Finished {binary}")
    return 0
