"""Exercise foreground development sessions through the installed CLI."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gordan.dev import session


CLI = Path(__file__).resolve().parents[1] / "bin/gordan"


class DevelopmentSession(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="gordan dev ")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "demo"
        subprocess.run([CLI, "new", self.root], capture_output=True, check=True, timeout=10)
        self.source = self.root / "src/main.gd"

    def dev(self, *steps, stdin=b"", timings=False, status=0):
        flags = ["--timings"] if timings else []
        for command in steps:
            flags.extend(["-c", command])
        result = subprocess.run([CLI, "dev", *flags], cwd=self.root, input=stdin,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        return result

    def test_help_is_read_only_for_commands_tools_and_subcommands(self):
        def call(*words):
            return subprocess.run([CLI, *words], cwd=self.root, capture_output=True,
                                  stdin=subprocess.DEVNULL, timeout=10)
        for topic in ((), ("build",), ("check",), ("run",), ("verify",), ("toolchain", "install")):
            with self.subTest(topic=topic):
                expected = call(*topic, "--help")
                self.assertEqual(expected.returncode, 0, expected.stderr)
                help_command = call("help", *topic)
                self.assertEqual(help_command.returncode, 0, help_command.stderr)
                self.assertEqual(help_command.stdout, expected.stdout)
        self.assertEqual(call().stdout, call("--help").stdout)
        self.source.write_text('fn main() { write_file("called", "yes"); }')
        self.assertEqual(call("help", "run", "--").returncode, 0)
        self.dev("help run --")
        self.dev("help -- run --", status=2)
        self.assertFalse((self.root / "called").exists())

    def test_directory_selects_project_and_scopes_the_entire_session(self):
        self.source.write_text('fn main() {\n    write_file("result", arg(1));\n}\n')

        def call(*words):
            return subprocess.run([CLI, *words], cwd=self.root.parent, capture_output=True,
                                  stdin=subprocess.DEVNULL, timeout=10)
        result = call("-C", self.root.parent, "-C", "demo", "dev", "-c", "lock", "-c", "build --locked",
                      "-c", "run -- -C")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "result").read_bytes(), b"-C")
        self.assertFalse((self.root.parent / "result").exists())
        self.assertEqual(call("-C", "demo", "fmt", "--check", "src/main.gd").returncode, 0)
        for words in (("-C",), ("-C", "missing", "run"), ("-C", self.source, "check"),
                      ("help", "-C", "demo", "run"), ("dev", "-c", "-C demo dev")):
            with self.subTest(words=words):
                rejected = call(*words)
                self.assertEqual(rejected.returncode, 2, rejected.stderr)
                self.assertNotIn(b"Traceback", rejected.stderr)

    def test_each_command_observes_the_current_source(self):
        self.source.write_text(r'''
            fn main() {
                println("first");
                write_file("src/main.gd","fn main() { println(\"second\"); }\n");
            }
        ''')
        result = self.dev("lock", "build --locked", "run --locked", "run --locked", timings=True)
        self.assertTrue(result.stdout.endswith(b"first\nsecond\n"))
        self.assertEqual([line.split()[0] for line in result.stderr.splitlines()],
                         [b"lock", b"build", b"run", b"run"])

    def test_input_and_quoted_arguments_belong_to_the_program(self):
        self.source.write_text("""
            fn main() {
                println(arg(1));
                println(len(arg(2)));
                print(read_stdin());
            }
        """)
        result = self.dev('run -- "two words $(pwd) $HOME" ""', "help check", "check --locked",
                          stdin=b"input\nexit\n")
        self.assertTrue(result.stdout.startswith(b"two words $(pwd) $HOME\n0\ninput\nexit\nusage:"))
        self.assertIn(b"Checked bin demo", result.stdout)
        self.assertEqual(result.stderr, b"")

    def test_script_stops_on_program_failure_parse_error_or_stale_lock(self):
        self.source.write_text("fn main() -> i64 { return 37; }")
        self.dev("run", "clean", status=37)
        self.assertTrue((self.root / "target/gordan/demo").is_file())
        self.dev("test --no-such-option", "clean", status=2)
        self.dev("run -- 'unfinished", "clean", status=2)
        self.dev("dev", "clean", status=2)
        self.dev("lsp", "clean", status=2)
        self.assertTrue((self.root / "target/gordan/demo").is_file())
        lock = self.root / "gordan.lock"
        lock.unlink()
        self.assertIn(b"missing or stale", self.dev("check --locked", "lock", status=1).stderr)
        self.assertFalse(lock.exists())
        self.assertIn(b"terminal", self.dev(stdin=b"lock\n", status=2).stderr)
        self.assertFalse(lock.exists())

    def test_interactive_mode_recovers_after_a_bad_command(self):
        commands = []

        def invoke(words):
            commands.append(words)
            if words == ["bad"]:
                raise SystemExit(2)
            return 0

        inputs = ["bad", "help check", KeyboardInterrupt(), "build --locked", EOFError()]
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", side_effect=inputs), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(session(None, False, invoke), 0)
        self.assertEqual(commands, [["bad"], ["help", "check"], ["build", "--locked"]])
