"""Verify callers of the standard library, then exercise the resulting binaries."""

import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


@unittest.skipUnless(CLI.is_file() and (ROOT / "bin/gordanc").is_file(), "build native Gordan first")
class StandardLibraryProofs(unittest.TestCase):
    def verified_program(self, code):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        source = Path(directory.name) / "main.gd"
        source.write_text(code)
        binary = source.with_suffix("")
        sources = sorted((ROOT / "std/src").glob("*.gd"))
        result = subprocess.run(
            [CLI, "verify", *sources, source, "--total", "--allow-io", "--erase-contracts", "-o", binary],
            # Verifying a caller also proves the complete sort and its loop invariants.
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return binary

    def test_sift_with_an_unpaired_child_then_sort_the_full_vector(self):
        binary = self.verified_program("""
            fn main() {
                let v = vec(5);
                v[1] = 9;
                v[2] = 5;
                v[3] = 4;
                v[4] = 12;
                vec_sift_down(v, 0, 4);
                println(v[0]);
                assert(v[4]==12);
                println(v[4]);
                vec_sort(v);
                assert(vec_is_sorted(v));
                for i in 0..len(v) { println(v[i]); }
            }
        """)
        output = subprocess.check_output([binary], timeout=3)
        self.assertEqual(output.splitlines(), [b"9", b"12", b"0", b"4", b"5", b"9", b"12"])

    def test_fresh_vector_clone_and_chained_writes(self):
        binary = self.verified_program("""
            fn main(){
                let a=vec(3);
                a[0]=12;
                let b=vec_clone(a);
                assert(len(b)==3 && b[0]==a[0] && b[2]==a[2]);
                println(b[0]);
                b[0]=-1;
                assert(a[0]==12);
                let out=buf(16);
                let used=buf_append(out,0,"id=");
                let text_all=text(out,buf_append(out,used,"xy"));
                assert(len(text_all)==5);
                assert(out[0]=='i' && out[3]=='x' && out[5]==0);
                println(text_all);
                let encoded=bytes_hex(text_all);
                assert(len(encoded)==10);
                let decoded=bytes_unhex(encoded);
                if decoded.ok { assert(len(decoded.value)==5); println(decoded.value); }
            }
        """)
        self.assertEqual(subprocess.check_output([binary], timeout=3), b"12\nid=xy\nid=xy\n")

    def test_verified_collection_caller_can_reuse_the_state(self):
        binary = self.verified_program("""
            fn main() {
                let map=int_map(2);
                let queue=int_queue(2);
                assert(int_map_capacity(map)==2 && int_queue_capacity(queue)==2);
                assert(int_map_size(map)==0 && int_queue_size(queue)==0);
                if int_map_put(map,42,7) {
                    if int_queue_push(queue,42) {
                        let k=int_queue_pop_or(queue,-1);
                        println(int_map_get_or(map,k,-1));
                        if int_map_remove(map,k) { println(int_map_size(map)); }
                    }
                }
            }
        """)
        self.assertEqual(subprocess.check_output([binary], timeout=3), b"7\n0\n")

    def test_sorted_scan_justifies_binary_search_for_arbitrary_vectors(self):
        binary = self.verified_program("""
            fn find(v:vec, key:i64)->i64 {
                if !vec_is_sorted(v) { return -2; }
                let pos = vec_binary_search(v, key);
                assert(pos == -1 || v[pos] == key);
                return pos;
            }
            fn main(){
                let v=vec(3);
                v[2]=7;
                println(find(v, 0));
                println(find(v, 1));
                v[0]=9;
                println(find(v, 7));
            }
        """)
        self.assertEqual(subprocess.check_output([binary], timeout=3), b"0\n-1\n-2\n")

    def test_scan_bounds_feed_search_and_slice_on_arbitrary_input(self):
        binary = self.verified_program("""
            fn main() {
                let data = read_stdin();
                let words = str_word_count(data);
                println(words);
                assert(str_find(data, "", words) == words);
                if len(data) <= I64_MAX - 4135 {
                    let line = str_ascii_lower(str_trim(data));
                    let pos = str_find(line, "=", 0);
                    if pos != -1 {
                        print(slice(line, pos + 1, len(line)));
                    }
                }
            }
        """)
        for data in (b"", b" \r\n", b"a b c", b" X=A\0B\tC\xff \n", b"key="):
            with self.subTest(data=data):
                output = subprocess.check_output([binary], input=data, timeout=3)
                expected = str(len(data.split())).encode() + b"\n" + data.strip().lower().partition(b"=")[2]
                self.assertEqual(output, expected)

    def test_verified_batched_writer_lines_and_oversized_fallback(self):
        binary = self.verified_program(r"""
            fn flush_out(w: Writer)
                requires _writer_valid(w);
                modifies w;
                ensures writer_valid(w) && w.used[0] == 0;
            {
                if writer_size(w) > 0 {
                    arena {
                        print(writer_text(w));
                    }
                    writer_clear(w);
                }
            }

            fn emit_int(w: Writer, value: i64)
                requires writer_valid(w);
                modifies w;
                ensures writer_valid(w);
            {
                if !writer_append_int_line(w, value) {
                    flush_out(w);
                    if !writer_append_int_line(w, value) {
                        println(value);
                    }
                }
            }

            fn emit_str(w: Writer, line: str)
                requires writer_valid(w);
                modifies w;
                ensures writer_valid(w);
            {
                if !writer_append_line(w, line) {
                    flush_out(w);
                    if !writer_append_line(w, line) {
                        println(line);
                    }
                }
            }

            fn main() {
                let parsed = int_parse(read_stdin());
                if !parsed.ok || parsed.value < 0 || parsed.value > 65536 {
                    return;
                }
                let w = writer(parsed.value);
                emit_int(w, 0);
                emit_int(w, -1);
                emit_int(w, I64_MIN);
                emit_int(w, I64_MAX);
                emit_str(w, "");
                emit_str(w, "a\0b\xff");
                emit_str(w, "012345678901234567890123456789");
                emit_str(w, "tail");
                assert(writer_remaining(w) <= writer_capacity(w));
                flush_out(w);
            }
        """)
        expected = (
            b"0\n-1\n-9223372036854775808\n9223372036854775807\n"
            b"\na\x00b\xff\n012345678901234567890123456789\ntail\n"
        )
        for cap in (0, 1, 2, 20, 21, 32, 4096):
            with self.subTest(cap=cap):
                output = subprocess.check_output([binary], input=str(cap).encode(), timeout=3)
                self.assertEqual(output, expected)

    @unittest.skipUnless(sys.platform == "linux", "RLIMIT_AS and pipe checks target Linux")
    def test_batched_writer_bounded_memory_and_default_print_contracts(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        sources = sorted((ROOT / "std/src").glob("*.gd"))

        # 1) Bounded memory across many flushes under 16 MiB RLIMIT_AS, plus flush/error semantics.
        batch_src = root / "batch.gd"
        batch_bin = root / "batch"
        batch_src.write_text(r"""
            fn flush_out(w: Writer) {
                if writer_size(w) > 0 {
                    arena { print(writer_text(w)); }
                    writer_clear(w);
                }
            }
            fn main() {
                let mode = arg(1);
                if mode == "lines" {
                    let n = parse_int(arg(2));
                    let w = writer(16384);
                    for i in 0..n {
                        if !writer_append_int_line(w, i) {
                            flush_out(w);
                            assert(writer_append_int_line(w, i));
                        }
                    }
                    flush_out(w);
                } else if mode == "epipe_mid" {
                    let w = writer(64);
                    for i in 0..200 {
                        if !writer_append_int_line(w, i) {
                            flush_out(w);
                            assert(writer_append_int_line(w, i));
                        }
                    }
                    flush_out(w);
                } else if mode == "epipe_oversized" {
                    let w = writer(4);
                    let big = "0123456789";
                    if !writer_append_line(w, big) {
                        flush_out(w);
                        if !writer_append_line(w, big) {
                            println(big);
                        }
                    }
                } else if mode == "unflushed_panic" {
                    let w = writer(64);
                    assert(writer_append_line(w, "lost_without_flush"));
                    panic("boom");
                } else if mode == "flushed_panic" {
                    let w = writer(64);
                    assert(writer_append_line(w, "kept_after_flush"));
                    flush_out(w);
                    panic("boom");
                } else if mode == "interleave_ordered" {
                    let w = writer(64);
                    assert(writer_append_line(w, "1-buf"));
                    flush_out(w);
                    eprintln("2-err");
                    assert(writer_append_line(w, "3-buf"));
                    flush_out(w);
                }
            }
        """)
        subprocess.run([CLI, "build", *sources, batch_src, "-o", batch_bin], check=True, timeout=30)

        def limit_memory():
            resource.setrlimit(resource.RLIMIT_AS, (16 << 20, 16 << 20))

        result = subprocess.run(
            [batch_bin, "lines", "200000"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=limit_memory, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(result.stdout, "".join(f"{i}\n" for i in range(200000)).encode())

        # Closed pipe on final flush, mid-stream flush, and oversized fallback fails with exit 101.
        for args in (["lines", "100"], ["epipe_mid"], ["epipe_oversized"]):
            with self.subTest(epipe=args[0]):
                r_fd, w_fd = os.pipe()
                os.close(r_fd)
                with os.fdopen(w_fd, "wb") as pipe:
                    epipe = subprocess.run([batch_bin, *args], stdout=pipe, stderr=subprocess.PIPE, timeout=5)
                self.assertEqual(epipe.returncode, 101)
                self.assertIn(b"write failed", epipe.stderr)

        # Explicit flush ordering and pre-trap visibility semantics.
        unflushed = subprocess.run([batch_bin, "unflushed_panic"], capture_output=True, timeout=5)
        self.assertEqual(unflushed.returncode, 101)
        self.assertEqual(unflushed.stdout, b"")
        self.assertIn(b"panic: boom", unflushed.stderr)

        flushed = subprocess.run([batch_bin, "flushed_panic"], capture_output=True, timeout=5)
        self.assertEqual(flushed.returncode, 101)
        self.assertEqual(flushed.stdout, b"kept_after_flush\n")
        self.assertIn(b"panic: boom", flushed.stderr)

        merged = subprocess.run(
            [batch_bin, "interleave_ordered"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5
        )
        self.assertEqual(merged.returncode, 0)
        self.assertEqual(merged.stdout, b"1-buf\n2-err\n3-buf\n")

        # 2) Default print/println keep immediate visibility before read_stdin and before traps/exit.
        inter_src = root / "inter.gd"
        inter_bin = root / "inter"
        inter_src.write_text("""
            fn main() {
                if argc() == 2 && arg(1) == "panic" {
                    println("before_panic");
                    panic("boom");
                }
                if argc() == 2 && arg(1) == "exit7" {
                    println("before_exit");
                    exit(7);
                }
                print("READY:");
                let data = read_stdin();
                println(data);
            }
        """)
        subprocess.run([CLI, "build", inter_src, "-o", inter_bin], check=True, timeout=30)

        with subprocess.Popen([inter_bin], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                ready, _, _ = select.select([proc.stdout], [], [], 2.0)
                self.assertTrue(ready, "default print() must be immediately visible before read_stdin()")
                self.assertEqual(os.read(proc.stdout.fileno(), 16), b"READY:")
                proc.stdin.write(b"ok")
                proc.stdin.close()
                self.assertEqual(proc.stdout.read(), b"ok\n")
                self.assertEqual(proc.stderr.read(), b"")
                self.assertEqual(proc.wait(timeout=2), 0)
            except BaseException:
                proc.kill()
                raise

        trapped = subprocess.run([inter_bin, "panic"], capture_output=True, timeout=5)
        self.assertEqual(trapped.returncode, 101)
        self.assertEqual(trapped.stdout, b"before_panic\n")
        self.assertIn(b"panic: boom", trapped.stderr)

        exited = subprocess.run([inter_bin, "exit7"], capture_output=True, timeout=5)
        self.assertEqual(exited.returncode, 7)
        self.assertEqual(exited.stdout, b"before_exit\n")
        self.assertEqual(exited.stderr, b"")

    def test_writer_external_preconditions_and_atomicity(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        sources = sorted((ROOT / "std/src").glob("*.gd"))

        neg_src = root / "neg.gd"
        neg_bin = root / "neg"
        neg_src.write_text(r"""
            fn malformed(kind: str) -> Writer {
                if kind == "len0" {
                    return Writer(buf(4), vec(0));
                }
                if kind == "len2" {
                    return Writer(buf(4), vec(2));
                }
                if kind == "neg1" {
                    let u = vec(1);
                    u[0] = -1;
                    return Writer(buf(4), u);
                }
                let u = vec(1);
                u[0] = 5;
                return Writer(buf(4), u);
            }

            fn main() {
                let mode = arg(1);
                if mode == "digits_pos1" {
                    println(_int_digits(1));
                } else if mode == "digits_pos100" {
                    println(_int_digits(100));
                } else if mode == "digits_max" {
                    println(_int_digits(I64_MAX));
                } else if mode == "last_digit_pos1" {
                    println(_int_last_digit(1));
                } else if mode == "last_digit_pos9" {
                    println(_int_last_digit(9));
                } else if mode == "last_digit_max" {
                    println(_int_last_digit(I64_MAX));
                } else if mode == "write_gt_len" {
                    println(_int_write(buf(5), 10, 0));
                } else if mode == "write_i64min" {
                    println(_int_write(buf(5), I64_MIN, 0));
                } else if mode == "write_neg1_val0" {
                    println(_int_write(buf(5), -1, 0));
                } else if mode == "write_neg1_val10" {
                    let b = buf(5);
                    b[0] = 65;
                    println(_int_write(b, -1, 10));
                } else if mode == "cap_neg1" {
                    let w = writer(-1);
                    println(writer_capacity(w));
                } else if mode == "cap_over" {
                    let w = writer(I64_MAX - 4134);
                    println(writer_capacity(w));
                } else if mode == "malformed" {
                    let w = malformed(arg(2));
                    let op = arg(3);
                    if op == "size" { println(writer_size(w)); }
                    else if op == "remaining" { println(writer_remaining(w)); }
                    else if op == "clear" { writer_clear(w); }
                    else if op == "text" { println(writer_text(w)); }
                    else if op == "append" { println(writer_append(w, "")); }
                    else if op == "append_line" { println(writer_append_line(w, "")); }
                    else if op == "append_byte" { println(writer_append_byte(w, 65)); }
                    else if op == "append_int" { println(writer_append_int(w, 0)); }
                    else if op == "append_int_line" { println(writer_append_int_line(w, 0)); }
                } else if mode == "compat_and_atomicity" {
                    let good = writer(22);
                    assert(writer_valid(good) && _writer_valid(good));
                    assert(!writer_valid(malformed("len0")) && !_writer_valid(malformed("len0")));
                    assert(!writer_valid(malformed("len2")) && !_writer_valid(malformed("len2")));
                    assert(!writer_valid(malformed("neg1")) && !_writer_valid(malformed("neg1")));
                    assert(!writer_valid(malformed("gt")) && !_writer_valid(malformed("gt")));

                    let raw = good.data;
                    for i in 0..22 { raw[i] = 0x55; }
                    assert(writer_append(good, "AB"));
                    let snap = buf(22);
                    for i in 0..22 { snap[i] = raw[i]; }

                    // 20 bytes remain: neither I64_MIN + LF nor 20-byte str + LF fits.
                    assert(!writer_append_int_line(good, I64_MIN));
                    assert(!writer_append_line(good, "01234567890123456789"));
                    assert(writer_size(good) == 2 && writer_remaining(good) == 20);
                    for i in 0..22 { assert(raw[i] == snap[i]); }

                    // Self-snapshot append through alias keeps snapshot immutable.
                    let alias = good;
                    let t = writer_text(good);
                    assert(writer_append_line(alias, t));
                    assert(t == "AB" && writer_text(good) == "ABAB\n");
                    println("OK");
                }
            }
        """)
        subprocess.run([CLI, "build", *sources, neg_src, "-o", neg_bin], check=True, timeout=30)

        # Positive inputs and out-of-range offsets to external-callable helpers must trap like baseline.
        for mode in (
            "digits_pos1", "digits_pos100", "digits_max",
            "last_digit_pos1", "last_digit_pos9", "last_digit_max",
            "write_gt_len", "write_i64min", "write_neg1_val0", "write_neg1_val10",
            "cap_neg1", "cap_over",
        ):
            with self.subTest(mode=mode):
                res = subprocess.run([neg_bin, mode], capture_output=True, text=True, timeout=5)
                self.assertEqual(res.returncode, 101, f"{mode}: out={res.stdout!r} err={res.stderr!r}")
                self.assertIn("precondition failed", res.stderr)
                self.assertEqual(res.stdout, "")

        # Malformed Writers must fail precondition across all 9 public operations.
        for kind in ("len0", "len2", "neg1", "gt"):
            for op in (
                "size", "remaining", "clear", "text",
                "append", "append_line", "append_byte", "append_int", "append_int_line",
            ):
                with self.subTest(malformed=kind, op=op):
                    res = subprocess.run([neg_bin, "malformed", kind, op], capture_output=True, text=True, timeout=5)
                    self.assertEqual(res.returncode, 101, f"{kind}/{op}: err={res.stderr!r}")
                    self.assertIn("precondition failed", res.stderr)

        ok = subprocess.run([neg_bin, "compat_and_atomicity"], capture_output=True, text=True, timeout=5)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout, "OK\n")

    def test_str_find_contract_proves_earliest_match_and_bounds_for_callers(self):
        binary = self.verified_program("""
            fn check_find(s: str, needle: str, start: i64, earlier: i64) -> i64
                requires start >= 0 && start <= len(s);
                requires earlier >= start && earlier <= len(s);
            {
                if len(needle) == 0 {
                    assert(str_find(s, needle, start) == start);
                    return start;
                }
                let pos = str_find(s, needle, start);
                if pos == -1 {
                    assert(!str_match_at(s, needle, earlier));
                    return -1;
                }
                assert(pos >= start && pos <= len(s) - len(needle));
                assert(str_match_at(s, needle, pos));
                if earlier < pos {
                    assert(!str_match_at(s, needle, earlier));
                }
                return pos;
            }
            fn main() {
                let s = read_stdin();
                println(check_find(s, "", len(s), len(s)));
                println(check_find(s, "aba", 0, 0));
                if len(s) >= 2 {
                    println(check_find(s, "aba", 1, 1));
                }
            }
        """)
        for data in (b"", b"a", b"ababa", b"zzababa", b"\x00\xffaba"):
            with self.subTest(data=data):
                out = subprocess.check_output([binary], input=data, timeout=3)
                want = [str(len(data)), str(data.find(b"aba", 0))]
                if len(data) >= 2:
                    want.append(str(data.find(b"aba", 1)))
                self.assertEqual(out.splitlines(), [x.encode() for x in want])
