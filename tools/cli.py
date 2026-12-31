"""Unified Gordon package and developer command line."""

import argparse
import os
import sys
from contextlib import ExitStack, chdir
from pathlib import Path

from gordon import __version__
from gordon.project import canonical, regular_file, require_workspace_selection
from gordon.targets import (DIRECT, EMISSIONS, HOST, NATIVE, WASI, add_backend, add_link, add_workers,
                            parse_backend, parse_links, parse_target, parse_workers, select_backend, wasi_runner)

TOOLS = {
    "doctor": "Check the compiler, standard library and optional tools",
    "bootstrap": "Rebuild the host compiler and check that it reproduces itself",
    "toolchain": "Manage Zig and Z3 installations",
    "link": "Link emitted LLVM IR, C or assembly for a target",
    "export": "Export functions as a C ABI or WebAssembly library",
    "fmt": "Format Gordon source code",
    "lint": "Find likely mistakes without changing or running the program",
    "doc": "Generate API documentation",
    "verify": "Verify function contracts",
    "replay": "Recheck proofs and optionally compare sources and executables",
    "lsp": "Start the language server on standard I/O",
}
WORKSPACE_COMMANDS = ("build", "check", "test", "bench", "clean", "lock", "update", "fmt", "lint", "doc", "verify")
LINK_COMMANDS = ("build", "run", "test", "bench", "install")
WORKSPACE_HELP = ("From a workspace root or member, use --workspace or --package NAME with "
                  f"{', '.join(WORKSPACE_COMMANDS)}.")
REGISTRY_HELP = ("local directory or HTTPS catalog for NAME@X.Y.Z (exact), NAME@^X.Y.Z or NAME@~X.Y.Z "
                 "(highest matching version)")


def _directory(value: str) -> Path:
    if "://" in value or value.lower().startswith(("http:", "https:")):
        raise argparse.ArgumentTypeError("expected a local directory")
    return Path(value)


def _registry(value: str) -> Path | str:
    if value.lower().startswith("https://"):
        return value
    return _directory(value)


def _executable(cli: argparse.ArgumentParser, option: str, paths: list[Path]) -> Path:
    if len(paths) != 1:
        cli.error(f"specify {option} only once")
    # Resolve explicit paths before entering workspace members. Never search PATH.
    path = regular_file(canonical(paths[0]))
    if not os.access(path, os.X_OK) or (os.name == "nt" and path.suffix.lower() != ".exe"):
        raise ValueError(f"expected an executable for {option}: {path}")
    return path


def _check_debug_target(cli: argparse.ArgumentParser, target: str, backend: str) -> None:
    if target not in DIRECT or not target.endswith("-linux") or select_backend(target, backend) != "native":
        cli.error("--debug requires a direct Linux ELF target with --backend auto or native")


def _select_codegen(cli: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.command in {"build", "run", "test"}:
        if args.target:
            args.target = parse_target(cli, args.target)
        elif args.command != "build":
            args.target = HOST
    if args.command == "build" and args.emit:
        if args.backend:
            cli.error("select either --backend or a textual output")
        args.backend = args.emit
    else:
        args.backend = parse_backend(cli, args.backend, getattr(args, "target", None) or HOST,
                                     linked=bool(args.link))
    if getattr(args, "workers", None):
        args.workers = parse_workers(cli, args.workers)
        for option in ("scalar", "debug", "list", "lib", "dump_ir", "backend_plugin"):
            if getattr(args, option, False):
                cli.error(f"--workers cannot be combined with --{option.replace('_', '-')}")
        if args.backend == "extern-header":
            cli.error("--workers cannot be combined with --emit-extern-header")
    if args.link:
        if args.command == "build" and (args.emit or args.backend_plugin or args.lib or args.dump_ir):
            cli.error("--link cannot be combined with --emit-*, --backend-plugin, --lib or --dump-ir")
        if getattr(args, "debug", False):
            cli.error("--link cannot be combined with --debug")
        if getattr(args, "list", False):
            cli.error("--link cannot be combined with --list")
        if args.command == "build" and (args.sse2 or args.avx2):
            cli.error("--sse2 and --avx2 require direct output and cannot be combined with --link")
    args.link = parse_links(cli, args.link)


def _add_selection(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("workspace selection").add_mutually_exclusive_group()
    group.add_argument("--workspace", action="store_true", help="run for all listed workspace members")
    group.add_argument("--package", action="append", metavar="NAME",
                       help="select a workspace member by package name (repeatable)")


def parser(first: str | None = None) -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="gordon", description="Gordon package and developer tools",
                                  epilog="Use -C DIR before COMMAND to run from another directory. " + WORKSPACE_HELP,
                                  allow_abbrev=False)
    cli.set_defaults(file=None, files=None)
    cli.add_argument("-V", "--version", action="version", version=f"gordon {__version__}")
    commands = cli.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, help_text, *, lock=False):
        sub = commands.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        if name in WORKSPACE_COMMANDS:
            _add_selection(sub)
        if lock:
            sub.add_argument("--locked", action="store_true", help="require an up-to-date gordon.lock")
        if name in LINK_COMMANDS:
            add_backend(sub)
            add_link(sub)
            sub.epilog = ("With --link, auto selects LLVM. Use --backend c for C11 or --backend native "
                          "for targets with a Gordon assembly emitter.")
        if name in {"build", "run", "test", "bench"}:
            add_workers(sub)
        if name in {"build", "run"}:
            sub.add_argument("-g", "--debug", action="store_true",
                             help="include debug information in a direct native Linux ELF executable")
        if name in {"run", "test"}:
            sub.add_argument("--target", action="append", metavar="TARGET", help="default: current host")
            sub.add_argument("--runner", action="append", type=Path, metavar="PATH",
                             help="runner for cross execution, required except for WASI with Node.js")
            sub.add_argument("--runner-arg", action="append", default=[], metavar="VALUE",
                             help="pass VALUE before the program path (repeatable, use --runner-arg=-FLAG)")
        return sub

    def compile_command(name: str) -> None:
        if name == "run":
            sub = command("run", "Run a binary or FILE.gd, passing arguments after --", lock=True)
            sub.add_argument("file", metavar="FILE.gd", type=Path, nargs="?")
            return

        help_text = "Build a project or source files" if name == "build" else "Type-check without building"
        sub = command(name, help_text, lock=True)
        if name == "build":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--target", action="append", metavar="TARGET",
                              help="build for a target listed by 'gordon targets'")
            for key, plan in EMISSIONS.items():
                mode.add_argument(plan.emit, dest="emit", action="store_const", const=key,
                                  help=f"emit {plan.description} without linking")
            sub.add_argument("--backend-plugin", metavar="PATH", type=Path, action="append",
                             help="run an explicit code generator on the typed tree and selected backend output")
            sub.add_argument("-o", dest="output", metavar="FILE",
                             help="output for explicit files, --debug, --workers, a selected backend, target, "
                                  "link inputs or textual output (one package)")
        sub.add_argument("files", metavar="FILE.gd", nargs="*")
        flags = sub.add_argument_group("explicit file options")
        flags.add_argument("--lib", action="store_true")
        codegen = sub.add_argument_group("code generation options") if name == "build" else flags
        codegen.add_argument("--stats", action="store_true", help="compile again and report compilation statistics")
        codegen.add_argument("--scalar", action="store_true", help="disable optional loop and scalar optimizations")
        codegen.add_argument("--sse2", action="store_true", help="limit x86_64-linux vector instructions to SSE2")
        codegen.add_argument("--avx2", action="store_true", help="limit x86_64-linux vector instructions to AVX2")
        flags.add_argument("--entry")
        flags.add_argument("--dump-ir", action="store_true")
        if name == "check":
            flags.add_argument("-o", dest="output")

    # Preserve the cwd diagnostic before parsing, including for --help.
    cwd = Path.cwd()
    # Help and dev reuse the full parser for commands that are not known yet.
    if first in {"build", "check", "run"}:
        compile_command(first)
        return cli

    for name, help_text in (("new", "Create a project"), ("init", "Initialize a project in place")):
        sub = command(name, help_text)
        if name == "init":
            sub.add_argument("directory", type=Path, nargs="?", default=cwd)
        else:
            sub.add_argument("directory", type=Path)
        sub.add_argument("--name", help="override the directory name")
        kind = sub.add_mutually_exclusive_group()
        kind.add_argument("--bin", action="store_true", help="create a binary (default)")
        kind.add_argument("--lib", action="store_true", help="create a library")

    command("targets", "List supported build targets and aliases")
    compile_command("build")
    compile_command("check")

    sub = command("dev", "Run commands in the same foreground session")
    sub.add_argument("-c", "--command", dest="steps", action="append", metavar="COMMAND",
                     help="run a quoted command, repeat to chain steps and stop at the first error")
    sub.add_argument("--timings", action="store_true", help="show per-command wall time on stderr")

    compile_command("run")
    for name, help_text in (("test", "Run test_* functions in separate processes"),
                            ("bench", "Time bench_* functions including process startup")):
        sub = command(name, help_text, lock=True)
        sub.add_argument("file_or_filter", metavar="FILE.gd", nargs="?")
        sub.add_argument("filter", metavar="FILTER", nargs="?", default="", help="name substring")
        sub.add_argument("--list", action="store_true", help="only list matching names")
        if name == "test":
            sub.add_argument("--no-batch", action="store_true", help="compile a separate image for each test")
        else:
            sub.set_defaults(target=HOST, runner=None)
            sub.add_argument("--iterations", type=int, default=5, help="runs per benchmark (default 5)")

    command("clean", "Remove managed build outputs")
    sub = command("add", "Add std, a path dependency, or a registry release")
    sub.add_argument("name", nargs="?", help="std, NAME@VERSION, a path or the expected package name")
    source = sub.add_mutually_exclusive_group()
    source.add_argument("--path", type=Path, help="path to a library package")
    source.add_argument("--registry", type=_registry, metavar="DIR|HTTPS_URL", help=REGISTRY_HELP)
    sub = command("remove", "Remove a direct dependency")
    sub.set_defaults(path=None)
    sub.add_argument("name")
    sub = command("update", "Refresh checksums or switch a direct vendored library to a registry release",
                  lock=True)
    sub.add_argument("release", nargs="?", metavar="NAME@VERSION")
    sub.add_argument("--registry", type=_registry, metavar="DIR|HTTPS_URL", help=REGISTRY_HELP)
    for name, help_text in (("lock", "Create or refresh gordon.lock"),
                            ("tree", "Show the dependency tree"),
                            ("metadata", "Print package metadata as JSON"),
                            ("package", "Create a reproducible source archive")):
        command(name, help_text, lock=True)
    sub = command("vendor", "Export a self-contained project with its dependencies", lock=True)
    sub.add_argument("directory", type=Path)
    sub = command("publish", "Check and publish an immutable local source release", lock=True)
    sub.add_argument("--registry", type=_directory, metavar="DIR", required=True)
    sub = command("index", "Export a local registry as a static catalog for HTTPS hosting")
    sub.add_argument("--registry", type=_directory, metavar="DIR", required=True)
    sub.add_argument("--output", type=_directory, metavar="DIR", required=True,
                     help="create a new directory containing index.json and source archives")
    sub = command("search", "List registry releases by name and ascending version")
    sub.add_argument("query", nargs="?", default="")
    sub.add_argument("--registry", type=_registry, metavar="DIR|HTTPS_URL", required=True)
    sub = command("install", "Compile and install a project or a registry release", lock=True)
    sub.add_argument("release", nargs="?", metavar="NAME@VERSION")
    source = sub.add_mutually_exclusive_group()
    source.add_argument("--path", type=Path, metavar="PROJECT")
    source.add_argument("--registry", type=_registry, metavar="DIR|HTTPS_URL", help=REGISTRY_HELP)
    sub.add_argument("--root", type=Path, metavar="DIR", required=True, help="install into DIR/bin")
    sub = command("uninstall", "Remove an unmodified installed executable")
    sub.add_argument("name")
    sub.add_argument("--root", type=Path, metavar="DIR", required=True)
    sub = command("help", "Show general help or help for a command")
    sub.add_argument("topic", metavar="COMMAND", nargs="*", help="e.g. build or toolchain install")
    for name, help_text in TOOLS.items():
        command(name, help_text)
    return cli


def _tool(command: str, argv: list[str]) -> int:
    """Keep the existing tools' parsers in charge of their own command lines."""
    import importlib

    tool = importlib.import_module("gordon." + command)
    invoke = tool.main
    if command not in WORKSPACE_COMMANDS:
        return invoke(argv)
    from gordon import workspace

    parser = argparse.ArgumentParser(prog=f"gordon {command}", add_help=False,
                                     usage=argparse.SUPPRESS, allow_abbrev=False)
    _add_selection(parser)
    selection, flags = parser.parse_known_args(argv)
    options = flags[:flags.index("--")] if "--" in flags else flags
    if "-h" in options or "--help" in options:
        parser.epilog = "Workspace selection excludes explicit input paths and stdin."
        if command in {"doc", "verify"}:
            parser.epilog += " File and directory outputs require one member and are relative to it."
        try:
            return invoke(flags)
        finally:
            print()
            parser.print_help()
    if command == "lint":
        # Report all selected packages together, including when warnings fail CI.
        return invoke(flags, selection=selection)
    if not selection.workspace and not selection.package:
        if not argv:
            workspace.require_selection()
        return invoke(argv)

    # Let the tool consume its own options, including short forms such as -j4.
    # Resolve default paths only when invoked inside each member directory.
    args = tool.argument_parser().parse_args(flags)
    if args.paths or getattr(args, "stdin", False):
        parser.error("workspace selection cannot be combined with paths or stdin")
    output = getattr(args, "output", None)
    if command == "doc" and output == Path("-"):
        output = None
    return workspace.run(command, selection.package, lambda: invoke(flags),
                         output=output, trace=getattr(args, "emit_smt", None))


def main(argv: list[str], cli: argparse.ArgumentParser | None = None) -> int:
    try:
        if argv and argv[0] in TOOLS:
            return _tool(argv[0], argv[1:])
        program_args = []
        if argv[:1] == ["run"] and "--" in argv:
            pos = argv.index("--")
            program_args = argv[pos + 1:]
            argv = argv[:pos]
        if cli is None:
            cli = parser(argv[0] if argv else None)
        args = cli.parse_args(argv or ["--help"])
        if args.command == "help":
            # Neither a forwarded -- nor a program argument may turn help into a run.
            if any(not word.isidentifier() for word in args.topic):
                cli.error("help expects command names")
            return main([*args.topic, "--help"], cli)
        if args.command == "dev":
            from gordon.dev import session

            return session(args.steps, args.timings, lambda words: main(words, cli))
        args.program_args = program_args
        if args.command in {"test", "bench"} and args.file_or_filter:
            if args.file_or_filter.endswith(".gd"):
                args.file = Path(args.file_or_filter)
            elif args.filter:
                cli.error("expected a .gd file before the name filter")
            else:
                args.filter = args.file_or_filter
        selected_build = args.command == "build" and bool(
            args.target or args.emit or args.backend or args.backend_plugin or args.debug or args.link or args.workers)
        if args.command in LINK_COMMANDS:
            _select_codegen(cli, args)
        if args.command in {"run", "test"}:
            if args.command == "run" and args.debug:
                _check_debug_target(cli, args.target, args.backend)
            if args.runner:
                args.runner = [str(_executable(cli, "--runner", args.runner)), *args.runner_arg]
            elif args.runner_arg:
                cli.error("--runner-arg requires --runner PATH")
            elif args.target != HOST and not (args.command == "test" and args.list):
                import shutil

                node = shutil.which("node") if args.target == WASI else None
                if not node:
                    hint = " or Node.js with WASI Preview 1" if args.target == WASI else ""
                    cli.error(f"running target {args.target} on {HOST} requires --runner PATH{hint}")
                args.runner = wasi_runner(str(Path(node).resolve()))
        if args.command == "build":
            args.binary_option = "--link" if args.link else "--workers" if args.workers else None
            if args.emit == "extern-header" and (args.backend_plugin or args.entry):
                cli.error("--emit-extern-header cannot be combined with --backend-plugin or --entry")
            if args.debug and (args.emit or args.lib or args.dump_ir or args.backend_plugin):
                cli.error("--debug cannot be combined with --emit-*, --lib, --dump-ir or --backend-plugin")
            if args.backend_plugin:
                if args.stats:
                    cli.error("--stats cannot be combined with --backend-plugin")
                args.backend_plugin = _executable(cli, "--backend-plugin", args.backend_plugin)
            target = args.target or HOST
            if args.debug:
                _check_debug_target(cli, target, args.backend)
            if selected_build and (args.lib or args.dump_ir):
                cli.error("--lib and --dump-ir cannot be combined with backend or target selection")
            if args.scalar or args.sse2 or args.avx2:
                if args.emit or select_backend(target, args.backend) != "native":
                    cli.error("--scalar, --sse2 and --avx2 require the native backend")
                if (args.sse2 or args.avx2) and target != NATIVE:
                    cli.error("--sse2 and --avx2 require the x86_64-linux target")
            if args.output == "" or args.entry == "":
                cli.error("expected a non-empty output path or entry name")
        if args.command in {"build", "check"} and not args.files:
            if ((args.output and not selected_build) or args.entry or args.dump_ir or args.lib or
                    (args.command == "check" and (args.stats or args.scalar or args.sse2 or args.avx2))):
                cli.error("compiler flags require explicit .gd inputs")
        if args.command == "add" and args.path is None:
            if not args.name:
                cli.error("expected a package name or path")
            if args.registry is None and args.name != "std":
                if "@" in args.name:
                    cli.error("adding NAME@VERSION requires --registry DIR|HTTPS_URL")
                args.path, args.name = Path(args.name), None
        if args.command == "update":
            if (args.release is None) != (args.registry is None):
                cli.error("updating a release requires NAME@VERSION and --registry DIR|HTTPS_URL together")
            if args.release is not None:
                if args.locked:
                    cli.error("--locked cannot be combined with a release update")
                # Resolve relative registry arguments before entering workspace members.
                if isinstance(args.registry, Path):
                    args.registry = Path.cwd() / args.registry
        if args.command == "install" and bool(args.release) != bool(args.registry):
            cli.error("install a release with NAME@VERSION --registry DIR|HTTPS_URL, or use --path PROJECT")
        if args.command == "bench" and args.iterations < 1:
            cli.error("--iterations must be positive")
        from gordon.commands import execute

        with ExitStack() as resources:
            if args.command in WORKSPACE_COMMANDS:
                if args.workspace or args.package:
                    from gordon import workspace

                    if args.file or args.files:
                        cli.error("workspace selection cannot be combined with explicit files")
                    output = Path(args.output) if selected_build and args.output else None
                    return workspace.run(args.command, args.package, lambda: execute(args, resources),
                                         output=output, binary_option=getattr(args, "binary_option", None))
                if not args.file and not args.files:
                    require_workspace_selection()
            return execute(args, resources)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        sp = sys.modules.get("subprocess")
        if sp is not None and isinstance(exc, sp.CalledProcessError):
            return exc.returncode if exc.returncode > 0 else 128 - exc.returncode
        raise


def entry(argv: list[str]) -> int:
    # Only the outer invocation can change the session directory. Help topics,
    # dev commands and arguments after "run --" never re-enter this parser.
    with ExitStack() as directories:
        while argv[:1] == ["-C"]:
            if len(argv) < 2 or not argv[1]:
                parser().error("-C requires a directory")
            try:
                directories.enter_context(chdir(argv[1]))
            except OSError as exc:
                parser().error(f"-C: {exc}")
            argv = argv[2:]
        return main(argv)


if __name__ == "__main__":
    sys.exit(entry(sys.argv[1:]))
