"""Run ordinary CLI commands in one foreground process without caching projects."""

from collections.abc import Callable
import shlex
import sys
import time


def session(commands: list[str] | None, timings: bool, invoke: Callable[[list[str]], int]) -> int:
    interactive = commands is None
    if interactive:
        if not sys.stdin.isatty():
            print("error: gordon dev needs a terminal or one or more -c COMMAND options",
                  file=sys.stderr)
            return 2
        try:
            import readline  # noqa: F401  Enable terminal editing without a persistent history file.
        except ImportError:
            pass
        print("Gordon project shell. Type a command such as check, run, test, help or exit.")

    status = 0
    script = iter(commands or ())
    while True:
        try:
            line = input("gordon> ") if interactive else next(script)
        except (EOFError, StopIteration):
            return status
        except KeyboardInterrupt:
            print()
            continue
        if interactive and line.strip() == "exit":
            return status
        started = time.perf_counter_ns()
        try:
            args = shlex.split(line)
            if not args:
                continue
            if args[0] in {"dev", "lsp"} and "--help" not in args:
                raise ValueError(f"start 'gordon {args[0]}' outside a development session")
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            status = 2
        else:
            try:
                status = invoke(args)
            except SystemExit as exit_:
                # argparse reports errors and help via SystemExit.
                status = exit_.code or 0
            sys.stdout.flush()
            if timings:
                elapsed = (time.perf_counter_ns() - started) / 1e6
                print(f"{args[0]}  {elapsed:.3f} ms  exit {status}", file=sys.stderr)
        if status and not interactive:
            return status
