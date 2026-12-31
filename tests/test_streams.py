"""Require bounded input storage only for nonescaping, single-pass reductions."""

import errno
import os
from pathlib import Path
import random
import resource
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def memory_limit():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


class StreamedInput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordan streams ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.input = self.root / "data file"
        self.counter = (ROOT / "bench/streams/main.gd").read_text()

    def build(self, code, streams=1, mode="default"):
        src = self.root / "test.gd"
        src.write_text(code)
        exe = self.root / mode
        flags = ["--" + mode] if mode != "default" else []
        result = subprocess.run([ROOT / "bin/gordanc", src, "--stats", *flags, "-o", exe],
                                capture_output=True, text=True, timeout=5, check=True)
        stats = dict(field.split("=") for field in result.stderr.split())
        self.assertEqual(int(stats["streams"]), 0 if mode == "scalar" else streams)
        return exe

    def test_binary_word_boundaries_short_reads_and_oversized_input(self):
        for stdin in (False, True):
            code = self.counter.replace("read_file(arg(1))", "read_stdin()") if stdin else self.counter
            native = self.build(code)
            middle = self.build(code, mode="avx2")
            narrow = self.build(code, mode="sse2")
            scalar = self.build(code, mode="scalar")
            cases = [b"", b"\0", b"X" * 65535 + b"\r\nword", b"A" * 65536 + b"Q\n",
                     b"a " * 65536, random.Random(345).randbytes(65536*3+17)]
            for data in cases:
                lines = data.count(b"\n")
                expected = f"{lines} {len(data.split())} {len(data)}\n".encode()
                self.input.write_bytes(data)
                for exe in (native, middle, narrow, scalar):
                    out = subprocess.check_output([exe, self.input], timeout=5,
                                                  input=data if stdin else None)
                    self.assertEqual(out, expected)
            data = (b"x"*65535 + b"\n") * 256 + b" y"
            self.input.write_bytes(data)
            out = subprocess.check_output([native, self.input], timeout=10, preexec_fn=memory_limit,
                                          input=data if stdin else None)
            self.assertEqual(out, f"256 257 {len(data)}\n".encode())

    def run_packets(self, exe, packets, kind=socket.SOCK_SEQPACKET):
        sender, receiver = socket.socketpair(socket.AF_UNIX, kind)
        with sender, receiver:
            sender.settimeout(5)
            sender.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 18)
            with subprocess.Popen([exe], stdin=receiver, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, preexec_fn=memory_limit) as process:
                receiver.close()
                try:
                    for packet in packets:
                        if kind == socket.SOCK_STREAM:
                            sender.sendall(packet)
                        else:
                            self.assertEqual(sender.send(packet), len(packet))
                    if kind == socket.SOCK_DGRAM:
                        sender.send(b"")  # Datagram sockets have no peer EOF.
                    else:
                        sender.shutdown(socket.SHUT_WR)
                    out, err = process.communicate(timeout=5)
                finally:
                    if process.poll() is None:
                        process.kill()
                self.assertEqual(process.returncode, 0, err)
                return out

    def test_packet_stdin_preserves_whole_records_and_word_carry(self):
        code = self.counter.replace("read_file(arg(1))", "read_stdin()")
        # The first materialized string has 256 KiB minus the block and
        # string headers. Exercise both an exact fill and a short tail.
        half = ((1 << 18) - 40) // 2
        cases = (
            (b"a" * 65537,),
            (b"a" * half, b"b" * half, b"c\nsecond word\0"),
            (b"a" * half, b"b" * (half - 3), b"c\nsecond word\xff"),
            (b"x" * 65537, b"y" * 150000 + b"\n", b"z" * 90000),
        )
        for mode in ("default", "avx2", "sse2", "scalar"):
            exe = self.build(code, mode=mode)
            for kind in (socket.SOCK_SEQPACKET, socket.SOCK_DGRAM):
                for packets in cases:
                    with self.subTest(mode=mode, kind=kind, sizes=list(map(len, packets))):
                        data = b"".join(packets)
                        lines = data.count(b"\n")
                        expected = f"{lines} {len(data.split())} {len(data)}\n".encode()
                        self.assertEqual(self.run_packets(exe, packets, kind), expected)

    def test_packet_input_moves_out_of_a_shared_block_without_losing_bytes(self):
        exe = self.build("""
            fn main() {
                let pad = buf(262048);
                pad[0] = 42;
                let data = read_stdin();
                assert(pad[0] == 42);
                print(data);
            }
        """, streams=0)
        rng = random.Random(394)
        packets = [bytes(range(32)), rng.randbytes(131073), rng.randbytes(140000)]
        self.assertEqual(self.run_packets(exe, packets), b"".join(packets))

    def test_packet_scan_reuses_space_under_memory_limit(self):
        exe = self.build(self.counter.replace("read_file(arg(1))", "read_stdin()"))
        packets = [b"x" * 131071 + b"\n"] * 128
        for kind in (socket.SOCK_SEQPACKET, socket.SOCK_STREAM):
            self.assertEqual(self.run_packets(exe, packets, kind), b"128 128 16777216\n")

    def test_sum_and_length_only_consume_the_input_once(self):
        code = """
            fn sum(s:str) -> i64 {
                var total=9223372036854775807;
                for i in 0..len(s) { total=s[i]+total; }
                return total+len(s);
            }
            fn main() {
                if argc()>1 {
                    println(sum(read_file(arg(1))));
                    println(len(read_file(arg(1))));
                    let data=read_stdin();
                    println(len(data));
                    println(len(read_stdin()));
                } else { println(sum(read_stdin())); }
            }
        """
        exe = self.build(code)
        packets = [bytes(range(256)) * 257, b"x\0\xff" * 45000, b"\0\xff"]
        raw = b"".join(packets)
        value = sum(raw) + len(raw)
        for kind in (socket.SOCK_SEQPACKET, socket.SOCK_DGRAM):
            self.assertEqual(self.run_packets(exe, packets, kind), f"{value-(1<<63)-1}\n".encode())
        self.input.write_bytes(raw * 48)
        out = subprocess.check_output([exe, self.input], input=raw * 43, timeout=10,
                                      preexec_fn=memory_limit)
        self.assertEqual(out, f"{48*value-(1<<63)-1}\n{48*len(raw)}\n{43*len(raw)}\n0\n".encode())

    def test_quantified_input_uses_one_seed_and_the_final_length(self):
        src = """
            fn sum(s:str)->i64 {
                return fold_left(i in 0..len(s), a=9223372036854775807, s[i]+a);
            }
            fn main() {
                if argc()>1 {
                    println(sum(read_file(arg(1))));
                    let data=read_stdin();
                    let key=255;
                    let n=count_if(i in 0..len(data), key!=data[i]);
                    println(n); println(len(data));
                } else {
                    println(sum(read_stdin()));
                }
            }
        """
        packets = [b"\xff"*65537, bytes(range(256))*512, b"tail"]
        data = b"".join(packets)
        self.input.write_bytes(data)
        total = sum(data) - (1 << 63) - 1
        for mode in ("default", "sse2", "avx2", "scalar"):
            exe = self.build(src, streams=2, mode=mode)
            out = subprocess.check_output([exe, self.input], input=data, timeout=5)
            self.assertEqual(out, f"{total}\n{len(data)-data.count(255)}\n{len(data)}\n".encode())
            self.assertEqual(subprocess.check_output([exe], input=b""), b"9223372036854775807\n")
            for kind in (socket.SOCK_SEQPACKET, socket.SOCK_DGRAM):
                self.assertEqual(self.run_packets(exe, packets, kind), f"{total}\n".encode())

    def test_query_cannot_restart_an_observable_index_or_seed(self):
        data = b"\0"*65537
        for expr, expected in (
            ("count_if(i in 0..len(s), s[i]==i)", 1),
            ("count_if(i in 1..len(s), s[i]==0)", len(data)-1),
            ("fold_left(i in 0..len(s), a=len(s), a+s[i])", len(data)),
            ("fold_left(i in 0..len(s), a=0, a+s[i]+i)", sum(range(len(data)))),
        ):
            src = "fn main(){ let s=read_stdin(); println(" + expr + "); }"
            exe = self.build(src, streams=0)
            self.assertEqual(subprocess.check_output([exe], input=data, timeout=5),
                             f"{expected}\n".encode())

    def test_streamed_sum_and_conditional_increments_share_a_counter(self):
        src = """
            fn main() {
                let data=read_file(arg(1));
                var total=9223372036854775807;
                var previous=false;
                for i in 0..len(data) {
                    let b=data[i];
                    total=total+b;
                    let high=b>=128;
                    if !previous && high { total=total+1; }
                    previous=high;
                }
                println(total); println(previous); println(len(data));
            }
        """
        block = b"\xff"*65535 + b"\x01"
        data = block*160 + b"\x80"
        self.input.write_bytes(data)
        total = sum(data) + 161 - (1 << 63) - 1
        for mode in ("default", "sse2", "avx2"):
            out = subprocess.check_output([self.build(src, mode=mode), self.input],
                                          timeout=5, preexec_fn=memory_limit)
            self.assertEqual(out, f"{total}\ntrue\n{len(data)}\n".encode())

    def test_direct_stdin_preserves_read_errors_and_offset(self):
        # The prefix aligns the chunk to a sector boundary but leaves the
        # ordinary length-prefixed string payload unaligned.
        code = self.counter.replace("let data = read_file(arg(1));", """
            let pad=buf(3952); pad[0]=37;
            let data=read_stdin();
        """).replace("print(lines);", "assert(pad[0]==37); print(lines);")
        self.input.write_bytes(bytes(range(256)) * 512)
        try:
            fd = os.open(self.input, os.O_RDONLY | os.O_DIRECT)
        except OSError as exc:
            if exc.errno in (errno.EINVAL, errno.EOPNOTSUPP):
                self.skipTest("O_DIRECT unavailable on this filesystem")
            raise
        results = []
        with os.fdopen(fd, "rb", buffering=0) as f:
            for mode in ("scalar", "default"):
                f.seek(0)
                out = subprocess.run([self.build(code, mode=mode)], stdin=f,
                                     capture_output=True, timeout=5)
                results.append((out.returncode, out.stdout, out.stderr, f.tell()))
        self.assertEqual(results[0], results[1])

    def test_proof_releases_only_contract_reads_for_streaming(self):
        src = ROOT / "examples/proofs/line_count.gd"
        exe = self.root / "count"
        trace = self.root / "proof"
        cli = ROOT / "bin/gordan"
        subprocess.run([cli, "verify", src, "--allow-io", "--total", "--erase-contracts",
                        "--emit-smt", trace, "-o", exe], capture_output=True, check=True, timeout=20)
        subprocess.run([cli, "replay", trace, "--binary", exe], capture_output=True,
                       check=True, timeout=20)
        original = self.build(src.read_text(), streams=0)
        for raw in (b"", b"a", b"\n\n", b"abc\n\x00\xff", b"\r\n"*130):
            for program in (original, exe):
                self.assertEqual(subprocess.check_output([program], input=raw, timeout=5),
                                 f"{raw.count(10)}\n".encode())
        raw = (b"x"*65535+b"\n")*256
        self.assertEqual(subprocess.check_output([exe], input=raw, timeout=10,
                                                 preexec_fn=memory_limit), b"256\n")
        # A real payload read in the body must still see the original string.
        residual = self.root / "more.gd"
        residual.write_text(src.read_text().replace("return lines;", """
            if len(data)>0 { println(data[len(data)-1]); }
            return lines;
        """))
        subprocess.run([cli, "verify", residual, "--allow-io", "--erase-contracts",
                        "-o", exe], capture_output=True, check=True, timeout=20)
        self.assertEqual(subprocess.check_output([exe], input=b"a"*65536+b"\nZ",
                                                 timeout=5), b"90\n1\n")

    def test_all_callers_must_supply_direct_streams_to_a_reduction(self):
        scan = """
            fn ok(b:i64)->bool { return b==120 || b>=249; }
            fn scan(s:str)->i64 {
                var count=0;
                for i in 0..len(s) {
                    if ok(s[i]) { count=count+1; }
                }
                return count+len(s);
            }
        """
        source = scan + """
            fn main() {
                println(scan(read_file(arg(1))));
                println(scan(read_stdin()));
            }
        """
        data = b"x" * 65536 + b"q" * 33 + bytes(range(256))
        raw = b"abc\xff"
        self.input.write_bytes(data)
        expected = f"{len(data)+65536+8}\n5\n".encode()
        for mode in ("default", "avx2", "sse2", "scalar"):
            exe = self.build(source, mode=mode)
            self.assertEqual(subprocess.check_output([exe, self.input], input=raw, timeout=5),
                             expected)
        mixed = source.replace("println(scan(read_stdin()));",
                               'println(scan(read_stdin())); println(scan("x"));')
        for text, expected_out in [
            (mixed, expected + b"2\n"),
            (source.replace("->i64 {", "->i64 requires len(s)>0; {"), expected),
            (source.replace("var count=0;", "var count=0; println(len(s));"),
             f"{len(data)}\n{len(data)+65536+8}\n4\n5\n".encode()),
        ]:
            exe = self.build(text, streams=0)
            self.assertEqual(subprocess.check_output([exe, self.input], input=raw, timeout=5),
                             expected_out)

    def test_real_wordcount_project_stays_bounded_for_file_and_stdin(self):
        source = ROOT / "examples/wordcount/src/main.gd"
        exe = self.root / "words"
        subprocess.run([ROOT / "bin/gordanc", *sorted((ROOT / "std/src").glob("*.gd")),
                        source, "-o", exe], check=True, timeout=5)
        raw = (b"x" * 65535 + b"\t\xff\n") * 256
        self.input.write_bytes(raw)
        for args in ([], ["-"], [self.input]):
            out = subprocess.check_output([exe, *args], input=None if args == [self.input] else raw,
                                          timeout=10, preexec_fn=memory_limit)
            self.assertEqual(out, f"256 512 {len(raw)}\n".encode())

    def test_all_payload_uses_must_belong_to_the_same_reduction(self):
        template = """
            fn first(s:str)->i64 { return s[0]; }
            fn main() {
                let data=read_stdin();
                var hits=0;
                for i in 0..len(data) {
                    if data[i] == 120 || data[i] == 97 { hits=hits+1; }
                }
                println(hits);
                OUTPUT
            }
        """
        for statement, expected, streams in (
            ("println(len(data)); println(len(data)-2);", b"70004\n70002\n", 1),
            ("println(first(data));", b"120\n", 0),
            ("let copy=data; println(copy[1]);", b"97\n", 0),
            ("println(data[len(data)-1]);", b"90\n", 0),
            ("println(slice(data,0,2));", b"xa\n", 0),
            ("println(exists(i in 0..len(data), data[i]==90));", b"true\n", 0),
        ):
            with self.subTest(output=statement):
                exe = self.build(template.replace("OUTPUT", statement), streams)
                data = b"xa" + bytes(70000) + b"\nZ"
                self.assertEqual(subprocess.check_output([exe], input=data, timeout=3),
                                 b"2\n" + expected)

    def test_escape_and_observable_io_before_scan_disable_fusion(self):
        for before in ("let saved=data;", "let size=len(data);", "println(1);"):
            self.build(self.counter.replace("var lines", before + " var lines"), streams=0)
        self.build(self.counter.replace("was_space = space;", "was_space = space; println(i);"),
                   streams=0)
        self.build(self.counter.replace("0..len(data)", "0..len(data)+1"), streams=0)

    def test_original_open_and_read_failures_and_repeated_nested_cleanup(self):
        code = """
            fn scan(path:str) {
                let data=read_file(path);
                var hits=0;
                for i in 0..len(data) { if data[i]==0 { hits=hits+1; } }
                assert(hits==len(data));
            }
            fn main() {
                let path=arg(1);
                for i in 0..180 {
                    arena { scan(path); }
                }
                println(path);
            }
        """
        exe = self.build(code)
        for bad in (self.input, self.root):
            result = subprocess.run([exe, bad], capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 101)
            self.assertEqual(result.stdout, b"")
            self.assertIn(b"read failed", result.stderr)
        self.input.write_bytes(bytes(132001))
        out = subprocess.check_output([exe, self.input], timeout=5, preexec_fn=memory_limit)
        self.assertEqual(out, f"{self.input}\n".encode())
