"""Check stack placement through memory use and escaping object lifetimes."""

from pathlib import Path
import resource
import subprocess
import tempfile
import unittest

CC = Path(__file__).resolve().parents[1] / "bin/gordonc"


def limit_memory():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


class LocalValues(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "main.gd"

    def build(self, source, scalar=False, metric="stack_values"):
        self.file.write_text(source)
        binary = self.file.with_suffix(".scalar" if scalar else ".native")
        mode = ["--scalar"] if scalar else []
        result = subprocess.run([CC, self.file, *mode, "--stats", "-o", binary],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        stats = dict(item.split("=") for item in result.stderr.split())
        return binary, int(stats[metric])

    def check_both(self, source, expected):
        for scalar in (False, True):
            with self.subTest(scalar=scalar):
                binary, _ = self.build(source, scalar)
                self.assertEqual(subprocess.check_output([binary], timeout=5), expected)

    def test_radix_sort_storage_is_bounded_without_automatic_reclamation(self):
        # --scalar disables lifetime inference. Neither the range record nor
        # the bucket tables may accumulate between calls in this mode.
        self.file.write_text("""
            fn main() {
                let v = vec(33);
                for round in 0..550000 {
                    v[0] = 1;
                    v[32] = 0;
                    vec_radix_sort(v);
                    assert(v[0] == 0 && v[32] == 1);
                }
            }
        """)
        binary = self.file.with_suffix(".scalar")
        library = CC.parents[1] / "std/src"
        subprocess.run([CC, "--scalar", self.file, *sorted(library.glob("*.gd")), "-o", binary],
                       check=True, timeout=10)
        subprocess.run([binary], check=True, preexec_fn=limit_memory, timeout=10)

    def test_dynamic_temporaries_reclaimed_at_frame_and_loop_boundaries(self):
        source = """
            fn temporary(n:i64) -> i64
                requires 0 < n;
                ensures result == 257;
            {
                let words = vec(n);
                assert(words[n-1] == 0);
                words[n-1] = 257;
                return words[n-1];
            }
            fn main() {
                let n = parse_int(arg(1));
                var checksum = 0;
                for i in 0..n {
                    checksum = checksum + temporary(512 + i%7);
                }
                println(checksum);
                var i = 0;
                while len(concat("turn",str_int(i))) > 0 {
                    let bytes = buf(4096+i%3);
                    assert(bytes[7] == 0);
                    bytes[7] = 1;
                    i = i+1;
                    if i == n { break; }
                    if (i & 1) == 0 { continue; }
                    checksum = checksum + bytes[7];
                }
                println(checksum);
            }
        """
        binary, _ = self.build(source)
        # The two loops each allocate over 120 MiB in total.
        n = 32768
        result = subprocess.check_output([binary, str(n)], preexec_fn=limit_memory, timeout=5)
        self.assertEqual(result, f"{257*n}\n{257*n + n//2}\n".encode())

    def test_loop_scratch_is_independent_of_the_result_and_borrowed_assignments(self):
        source = """
            fn compute(n:i64, initial:str) -> str {
                var header = initial;
                var total = 0;
                for i in 0..n {
                    if i % 3 == 0 { header = header; }
                    else if i % 3 == 1 { header = "start"; }
                    else { var alias = initial; header = alias; }
                    let tmp = vec32(1024 + i%2);
                    tmp[0] = i;
                    total = total + tmp[0];
                }
                return concat(header, str_int(total));
            }
            fn main() {
                let result = compute(16000, "first");
                let other = compute(16001, "again");
                println(result);
                println(other);
            }
        """
        binary, _ = self.build(source)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"first127992000\nstart128008000\n")

    def test_rebound_references_survive_loop_and_tail_backedges(self):
        self.check_both("""
            var published:str = "";
            fn publish(seed:str) {
                for i in 0..3 {
                    var row = seed;
                    for j in 0..2 {
                        if i == 1 && j == 1 { published = row; }
                        if j == 0 {
                            let fresh = concat("row", str_int(i));
                            row = fresh;
                        }
                        if i == 2 { row = seed; }
                    }
                }
            }
            fn carry(n:i64, seed:str) -> str {
                let fresh = concat("item", str_int(n));
                var next = seed;
                if n == 2 { next = fresh; }
                if n == 0 { return concat(next, fresh); }
                return carry(n-1, next);
            }
            fn main() {
                publish("initial");
                println(carry(4, "initial"));
                println(published);
            }
        """, b"item2item0\nrow1\n")

    def test_assigning_older_references_keeps_only_their_owning_iteration(self):
        binary, _ = self.build("""
            struct Meta { name:str }
            fn run(input:Meta) -> str {
                let seed = concat("id", str_int(len(input.name)));
                var kept = "";
                var copy = "";
                var field = "";
                for i in 0..3 {
                    let row = Meta(concat("row", str_int(i)));
                    var inner = "";
                    for j in 0..4096 {
                        let scratch = vec32(1024+j%2);
                        scratch[0] = j;
                        copy = seed;
                        var alias = input.name;
                        if j%2 == 0 { alias = row.name; }
                        if j == 1 { alias = seed; }
                        field = alias;
                        inner = copy;
                        if i == 1 && scratch[0] == 2 { kept = row.name; }
                    }
                    assert(inner == seed);
                }
                return concat(concat(copy, field), kept);
            }
            fn main() {
                let a = run(Meta("one"));
                let b = run(Meta("four"));
                println(a);
                println(b);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"id3onerow1\nid4fourrow1\n")

    def test_branches_and_patterns_preserve_the_reference_lifetime(self):
        binary, _ = self.build("""
            enum Item { Some(str), None }
            fn run(input:Item) -> str {
                let seed = Some(concat("seed", str_int(1)));
                var first = "";
                var second = "";
                for i in 0..4096 {
                    let scratch = vec32(1024+i%2);
                    scratch[0] = i;
                    match input {
                        Some(s) => { first = s; }
                        None => { first = "none"; }
                    }
                    let selected = if scratch[0]%2 == 0 { input } else { seed };
                    second = match selected { Some(t)=>{t}, None=>{first} };
                }
                var kept = "";
                for j in 0..3 {
                    let fresh = Some(concat("item", str_int(j)));
                    if j == 1 {
                        let choice = if len(first)>0 { fresh } else { input };
                        kept = match choice { Some(v)=>{v}, None=>{second} };
                    }
                }
                return concat(concat(first, second), kept);
            }
            fn main() {
                let a = run(Some("one"));
                let b = run(None());
                println(a);
                println(b);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"oneseed1item1\nnoneseed1item1\n")

    def test_borrowed_calls_keep_the_shortest_argument_lifetime(self):
        binary, _ = self.build("""
            struct Row { label:str }
            fn make(s:str) -> Row { return Row(s); }
            fn name(row:Row) -> str { return row.label; }
            fn pick[T](first:bool, a:T, b:T) -> T {
                if first { return a; }
                return b;
            }
            fn run(input:Row, n:i64) -> str {
                let other = make(concat("row", str_int(n)));
                var saved = "";
                for i in 0..n {
                    let scratch = vec32(1024+i%2);
                    scratch[0] = i;
                    saved = name(pick(scratch[0]%2==0, input, other));
                }
                var kept = input;
                for j in 0..3 {
                    let fresh = make(if j==1 { "live" } else { "new" });
                    if j==1 { kept = pick(j==0, input, fresh); }
                }
                return concat(saved, kept.label);
            }
            fn main() {
                println(run(Row("in"),4096));
                println(run(Row("in"),4097));
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"row4096live\ninlive\n")

    def test_rebound_choices_use_the_lifetime_of_the_matching_subject(self):
        binary, _ = self.build("""
            enum Item { Some(str), None }
            fn identity[T](x:T) -> T { return x; }
            fn pick(q:bool, x:str, y:str) -> str {
                if q { return x; }
                return y;
            }
            fn choose(n:i64, a:Item, b:Item) -> str {
                var saved = "";
                for i in 0..n {
                    let scratch = buf(4096+i%2);
                    scratch[4095] = i;
                    var value = "empty";
                    value = match a {
                        Some(x) => { match b {
                            Some(y) => {pick(scratch[4095]%2==0,identity(x),y)},
                            None => {x}
                        } },
                        None => {value}
                    };
                    var alias = "";
                    alias = if len(value)>0 { identity(value) } else { alias };
                    saved = alias;
                }
                return saved;
            }
            fn main() {
                let a = Some("first");
                let b = Some("second");
                println(choose(4096,a,b));
                println(choose(4097,a,b));
                println(choose(4096,None(),b));
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"second\nfirst\nempty\n")

    def test_rebinding_from_an_enclosing_pattern_preserves_its_payload(self):
        self.check_both("""
            enum Item { Some(str), None }
            fn carry(n:i64, input:Item, seed:str) -> str {
                var saved = seed;
                match Some(concat("item",str_int(n))) {
                    Some(outer) => {
                        if n == 3 {
                            saved = match input {
                                Some(inner) => { if n>0 { outer } else { inner } },
                                None => {saved}
                            };
                        }
                    }
                    None => {}
                }
                if n == 0 { return saved; }
                return carry(n-1,input,saved);
            }
            fn main() { println(carry(6,Some("initial"),"seed")); }
        """, b"item3\n")

    def test_loop_results_and_pattern_payloads_survive_later_allocations(self):
        self.check_both("""
            enum Item { Some(str), None }
            fn pick(n:i64) -> str {
                for i in 0..n {
                    let value = Some(concat("pick", str_int(i)));
                    for j in 0..n {
                        match value {
                            Some(s) => { if j == 1 { return s; } }
                            None => {}
                        }
                    }
                }
                return "";
            }
            fn carry(n:i64) -> str {
                var last = "";
                for i in 0..n {
                    match Some(concat("save", str_int(i))) {
                        Some(s) => { last = s; }
                        None => {}
                    }
                }
                return last;
            }
            fn main() {
                let a = pick(3);
                let b = carry(4);
                let c = carry(7);
                println(a);
                println(b);
                println(c);
            }
        """, b"pick0\nsave3\nsave6\n")

    def test_early_return_keeps_only_the_iterations_that_produce_the_result(self):
        binary, _ = self.build("""
            struct Hit { row:vec32, label:str }
            fn find(stop:i64) -> Hit ensures len(result.label)>0; {
                for i in 0..16000 {
                    let row = vec32(1024 + i%2);
                    row[0] = i;
                    if i%2 == 0 { continue; }
                    for j in 0..2 {
                        let label = concat("id", str_int(row[0]+j));
                        if i == stop && j == 1 { return Hit(row, label); }
                    }
                }
                return Hit(vec32(1), "end");
            }
            fn main() {
                let a = find(15999);
                let b = find(-1);
                println(a.row[0]);
                println(a.label);
                println(b.label);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"15999\nid16000\nend\n")

    def test_only_loops_publishing_new_objects_retain_their_storage(self):
        binary, _ = self.build("""
            var first: str = "";
            var second: str = "";
            fn save(s:str) { second = s; }
            fn forward(s:str) { save(s); }
            fn compute(n:i64) -> i64 {
                first = "xy";
                var total = len(first);
                for i in 0..n {
                    let data = vec32(1024 + i%2);
                    data[0] = i;
                    total = total + data[0];
                }
                for i in 0..3 {
                    let fresh = concat("a",str_int(i));
                    if i == 1 { first = fresh; }
                }
                for j in 0..3 {
                    for k in 0..2 {
                        let fresh = concat("b",str_int(j+k));
                        if j == 1 && k == 1 { forward(fresh); }
                    }
                }
                return total;
            }
            fn main() {
                println(compute(16000));
                println(concat("c",str_int(3)));
                println(first);
                println(second);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"127992002\nc3\na1\nb2\n")

    def test_borrowed_and_stack_returns_need_no_arena(self):
        binary, marks = self.build("""
            struct Box { x: i64 }
            fn make(i:i64) -> Box { return Box(i); }
            fn borrow(s:str) -> str { return s; }
            fn wrap(s:str) -> str { return borrow(s); }
            fn width(s:str) -> i64 { return len(wrap(s)); }
            fn main() {
                let s = "abc";
                var count = 0;
                for i in 0..1000000 {
                    count = count + width(s) + make(i).x;
                }
                println(count);
            }
        """, metric="local_arenas")
        self.assertEqual(marks, 0)
        self.assertEqual(subprocess.check_output([binary], timeout=5), b"500002500000\n")

    def test_nested_transitive_allocations_live_until_the_owning_iteration(self):
        binary, _ = self.build("""
            struct Block { data: buf }
            fn pass(data:buf) -> buf { return data; }
            fn make(n:i64) -> Block { return Block(pass(buf(n))); }
            fn main() {
                var count = 0;
                for i in 0..4096 {
                    var carry = buf(1);
                    for j in 0..2 {
                        carry = make(4096+i%3).data;
                        carry[4] = i+j;
                    }
                    let overwrite = make(4096+i%3);
                    overwrite.data[4] = 7;
                    count = count + carry[4];
                }
                println(count);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"522240\n")

    def test_stream_storage_released_before_local_scopes(self):
        binary, streams = self.build("""
            fn scan(s:str) -> i64 {
                var hits = 0;
                for i in 0..len(s) { if s[i] == 120 { hits = hits + 1; } }
                let prior = buf(300000 + hits);
                prior[7] = hits;
                for i in 0..4096 {
                    let a = buf(4096+i%3);
                    hits = hits+a[5];
                    a[5] = i;
                }
                return hits + prior[7] + len(s);
            }
            fn main() { println(scan(read_stdin())); }
        """, metric="streams")
        self.assertEqual(streams, 1)
        self.assertEqual(subprocess.check_output([binary], input=b"x xx\n", preexec_fn=limit_memory,
                                                 timeout=5), b"11\n")

    def test_implicit_and_explicit_regions_unwind_on_all_loop_exits(self):
        source = """
            fn sweep(v:vec, size:i64, stop:i64) -> i64
                modifies v;
                ensures result == v[0] - old(v)[0];
            {
                var total = 0;
                for i in 0..size {
                    let scratch = buf(size + 257);
                    scratch[0] = i;
                    arena {
                        let current = str_int(i);
                        if i == stop { return total; }
                        if i == 7 { break; }
                        if i%3 == 0 { continue; }
                        let n = scratch[0] + len(current) + v[i];
                        v[0] = v[0]+n;
                        total = total+n;
                    }
                }
                return total;
            }
            fn main() {
                let prior = concat("pre", "fix");
                let v = vec(10);
                println(sweep(v,10,5));
                println(sweep(v,9,-1));
                println(v[0]);
                println(prior);
            }
        """
        self.check_both(source, b"10\n16\n26\nprefix\n")

    def test_references_carried_out_of_iterations_and_functions_survive(self):
        self.check_both("""
            var global: str = "prior";
            fn publish(s:str) { global = s; }
            fn indirect() { publish(concat("saved", "!")); }
            fn name() -> str { return concat("local", "!"); }
            fn retain() -> i64 {
                var keep = "";
                for i in 0..5 {
                    if i == 1 { keep = name(); }
                    let next = concat("temp", str_int(i));
                    assert(len(next) == 5);
                }
                println(keep);
                return len(keep);
            }
            fn main() {
                indirect();
                println(retain());
                println(concat("other", "!"));
                println(global);
            }
        """, b"local!\n6\nother!\nsaved!\n")

    def test_tail_recursion_keeps_reference_arguments_and_constant_stack(self):
        source = """
            fn step(n:i64, s:str) -> i64 {
                while n>0 {
                    let next=str_int(n);
                    return step(n-1, next);
                }
                return parse_int(s);
            }
            fn main() { println(step(200000,"7")); }
        """
        binary, _ = self.build(source)
        self.assertEqual(subprocess.check_output([binary], timeout=5), b"1\n")

    def test_loops_reclaim_scratch_before_borrowing_or_carrying_tail_jumps(self):
        binary, _ = self.build("""
            fn find(n:i64, target:i64, label:str, acc:i64) -> str decreases n; {
                if n == 0 { return concat(label,str_int(acc)); }
                for i in 0..4096 {
                    let row = vec32(1024+i%2);
                    row[0] = i;
                    for j in 0..2 {
                        let data = vec32(2+n%2);
                        data[0] = row[0]+j;
                        if data[0] == target { return find(n-1,target,label,acc+data[0]); }
                    }
                }
                return "miss";
            }
            fn carry(n:i64, prev:str) -> str {
                if n == 0 { return prev; }
                for i in 0..4096 {
                    let row = vec32(1024+i%2);
                    row[0] = i;
                    if row[0] == 4095 {
                        if n == 2 { return carry(n-1,concat("id", str_int(row[0]))); }
                        return carry(n-1,prev);
                    }
                }
                return "";
            }
            fn main() {
                let a = carry(3,"old");
                let b = find(3,4096,"hit",0);
                println(find(1,-1,"",0));
                println(a);
                println(b);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"miss\nid4095\nhit12288\n")

    def test_tail_calls_release_only_when_all_sites_forward_outer_references(self):
        binary, _ = self.build("""
            fn sum(n:i64, s:str, acc:i64)->i64 requires 0<=n; decreases n; {
                if n==0 { return acc; }
                if n==2 {
                    let extra = sum(0,str_int(n),n);
                    assert(extra==n);
                }
                let data = buf(4096+n%3);
                assert(data[0]==0);
                data[0]=n;
                return sum(n-1,s,acc+data[0]+s[0]);
            }
            fn forward(n:i64, s:str)->i64 {
                if n==0 { return parse_int(s); }
                if n==3 {
                    let fresh = str_int(n);
                    return forward(n-1,fresh);
                }
                let other = str_int(n+6);
                assert(len(other)>0);
                return forward(n-1,s);
            }
            fn main(){
                println(sum(32768,concat("a","z"),0));
                println(forward(5,"0"));
            }
        """)
        expected = sum((i & 255) + ord("a") for i in range(1, 32769))
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         f"{expected}\n3\n".encode())

    def test_tail_jumps_reclaim_scratch_but_preserve_the_final_string(self):
        binary, _ = self.build("""
            fn label(n:i64, s:str, total:i64) -> str {
                if n==0 { return concat(s,str_int(total)); }
                let data = vec32(1024 + n%2);
                data[0] = n;
                let saved = s;
                var alias = saved;
                if n%2==0 { return label(n-1,alias,total+data[0]); }
                return label(n-1,s,total+data[0]);
            }
            fn main() {
                let first = label(16000,concat("a","a"),0);
                let second = label(16001,"b",0);
                println(first);
                println(second);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"aa128008000\nb128024001\n")

    def test_reuse_across_loops_generic_matches_and_calls(self):
        source = """
            struct Pair { a: i64, b: i64 }
            enum Choice[T] { Empty, Value(T) }
            pure fn first(p: Pair) -> i64 { return p.a; }
            fn total(p: Pair) -> i64 { return first(p) + p.b; }
            fn main() {
                var sum = 0;
                for i in 0..parse_int(arg(1)) {
                    let p = Pair(i, i + 1);
                    let c = Value[i64](total(p));
                    match c {
                        Empty => { assert(false); }
                        Value(x) => { sum = sum + x + p.b - first(p); }
                    }
                }
                println(sum);
            }
        """
        native, count = self.build(source)
        scalar, _ = self.build(source, True)
        self.assertEqual(count, 2)
        for exe, n in ((native, 2000000), (native, 143), (scalar, 143)):
            got = subprocess.check_output([exe, str(n)], timeout=5, preexec_fn=limit_memory)
            self.assertEqual(got, f"{n * (n + 1)}\n".encode())


    def test_factories_stack_arguments_and_mixed_width_variants(self):
        source = """
            struct Pair { a:i64, b:i64 }
            enum Choice[T] { Empty, Full(T,T), Single(T) }
            fn factory(a:i64, b:i64, c:i64, d:i64, e:i64, f:i64, g:i64) -> Pair
                ensures result.a==a && result.b==b+c+d+e+f+g;
            {
                return Pair(a,b+c+d+e+f+g);
            }
            fn choose(i:i64)->Choice[i64] {
                if i%3 == 0 {return Empty[i64]();}
                if i%3 == 1 {return Single[i64](i);}
                return Full[i64](i,2);
            }
            fn total(p:Pair) -> i64 { return p.a+p.b; }
            fn main() {
                let n=parse_int(arg(1));
                var s=0;
                for i in 0..n {
                    let a=factory(i,1,2,3,4,5,6);
                    s=s+total(a)+total(factory(i,1,2,3,4,5,6));
                    s=s+factory(i,1,2,3,4,5,6).b+Pair(i,2).b;
                    match choose(i) {
                        Empty=> { s=s+3; }
                        Single(x)=> { s=s+x; }
                        Full(x,y)=> { s=s+x+y; }
                    }
                }
                println(s);
            }
        """
        native, count = self.build(source)
        self.assertEqual(count, 5)
        for exe, groups in ((native, 300000), (self.build(source, True)[0], 77)):
            n = groups * 3
            got = subprocess.check_output([exe, str(n)], timeout=5, preexec_fn=limit_memory)
            total = n * (n - 1) + 65 * n + 3 * groups * groups + 5 * groups
            self.assertEqual(int(got), total)

    def test_factory_keeps_escaping_calls_and_borrowed_returns_alive(self):
        self.check_both("""
            struct Box { x:i64 }
            fn create(x:i64)->Box ensures result.x==x; { return Box(x); }
            fn pick(x:i64, prior:Box)->Box {
                if x<0 { return prior; }
                return Box(x);
            }
            fn countdown(n:i64)->Box requires n>=0; decreases n; {
                if n==0 { return Box(73); }
                return countdown(n-1);
            }
            fn main() {
                let a=create(12);
                var keep=create(42);
                for i in 0..1234 {
                    if i==6 { keep=create(i); }
                    let r=pick(i,a);
                    assert(r.x==i);
                    assert(pick(-1,a).x==12);
                    assert(create(i+1).x==i+1);
                }
                println(keep.x);
                println(countdown(15).x);
            }
        """, b"6\n73\n")

    def test_constructor_order_distinct_slots_and_projected_references(self):
        self.check_both("""
            struct Batch { data: vec, x: i64, y: i64 }
            var clock: i64 = 0;
            fn tick() -> i64 { clock = clock + 1; return clock; }
            fn make() -> vec {
                let a = Batch(vec(1), tick(), tick());
                let b = Batch(vec(1), tick(), tick());
                a.data[0] = 1000*a.x + 100*a.y + 10*b.x + b.y;
                return a.data;
            }
            fn main() {
                let keep = make();
                println(make()[0]);
                println(keep[0]);
            }
        """, b"5678\n1234\n")

    def test_returns_rebindings_nested_payloads_and_tail_calls_escape(self):
        self.check_both("""
            struct Box { value: i64 }
            enum Saved { Keep(Box), Nothing }
            fn make(i: i64) -> Box { let v = Box(i); return v; }
            fn wrap(v: Box) -> Saved { return Keep(v); }
            fn prev(p: Box, i: i64) -> i64 {
                let next = Box(i);
                if i == 0 { return p.value; }
                return prev(next, i-1);
            }
            fn main() {
                let a = make(33);
                let b = make(44);
                println(a.value + b.value);
                var first = Box(-1);
                var second = Nothing();
                for i in 0..10 {
                    let x = Box(i);
                    let y = Box(i + 100);
                    if i == 1 { first = x; second = wrap(y); }
                }
                println(first.value);
                match second { Keep(z) => { println(z.value); } Nothing => { assert(false); } }
                println(prev(a, 100));
            }
        """, b"77\n1\n101\n1\n")

    def test_local_arrays_are_zeroed_on_reentry_under_a_memory_limit(self):
        source = """
            const CAP: i64 = 31;
            fn fill(a: buf, b: vec, c: vec32, d: vecf, i: i64) {
                assert(a[30]==0 && b[2]==0 && c[4]==0 && f64_bits(d[1])==0);
                a[30]=i;
                b[2]=-i;
                c[4]=i+4294967296;
                d[1]=to_f64(i);
            }
            fn main() {
                var total=0;
                for i in 0..parse_int(arg(1)) {
                    let a=buf(CAP);
                    let b=vec(3);
                    let c=vec32(5);
                    let d=vecf(2);
                    let z=buf(0);
                    assert(len(a)+len(b)+len(c)+len(d)+len(z)==41);
                    fill(a,b,c,d,i);
                    assert(a[30]==(i&255) && b[2]==-i && c[4]==i && to_i64(d[1])==i);
                    if i%2==0 { continue; }
                    total=total+c[4];
                }
                println(total);
            }
        """
        native, count = self.build(source, metric="stack_arrays")
        self.assertEqual(count, 5)
        for exe, n in ((native, 2000000), (native, 143), (self.build(source, True)[0], 143)):
            output = subprocess.check_output([exe, str(n)], timeout=5, preexec_fn=limit_memory)
            self.assertEqual(int(output), (n // 2) ** 2)

    def test_arrays_survive_indirect_publication_aliases_and_recursive_calls(self):
        source = """
            var saved: vec=vec(0);
            fn publish(v:vec) { saved=v; }
            fn forward(v:vec) { publish(v); }
            fn previous(v:vec,i:i64)->i64 {
                let next=vec(1);
                next[0]=i;
                if i==0 { return v[0]; }
                return previous(next,i-1);
            }
            fn create(i:i64)->vec {
                let a=vec(1);
                a[0]=i;
                READS
                return a;
            }
            fn main() {
                var alias=vec(0);
                var keep="";
                for i in 0..100 {
                    let a=vec(1);
                    let b=vec(1);
                    let c=buf(1);
                    a[0]=i;
                    b[0]=-i;
                    c[0]=i;
                    if i==65 { alias=a; forward(b); keep=text(c,1); }
                }
                let a=create(12);
                let b=create(24);
                println(a[0]+b[0]);
                println(keep);
                println(alias[0]);
                println(saved[0]);
                println(previous(a,100));
            }
        """.replace("READS", "assert(a[0]==i);\n"*260)
        self.check_both(source, b"36\nA\n65\n-65\n1\n")
        self.assertEqual(self.build(source, metric="stack_arrays")[1], 1)

    def test_local_arrays_preserve_checks_and_old_snapshots(self):
        source = """
            fn inc(v:vec) requires len(v)==2; modifies v;
                ensures v[1]==old(v)[1]+1 && v[0]==old(v)[0];
            { v[1]=v[1]+1; }
            fn main() {
                let a=vec(2);
                inc(a);
                inc(a);
                println(a[1]);
                let b=vec32(0);
                println(b[0]);
            }
        """
        for scalar in (True, False):
            exe, count = self.build(source, scalar, "stack_arrays")
            self.assertEqual(count, 0 if scalar else 2)
            result = subprocess.run([exe], capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"2\n")
            self.assertIn(b"bounds", result.stderr)

    def test_spilled_fields_large_values_and_saturated_use_count(self):
        fields = ", ".join(f"a{i}: i64" for i in range(35))
        values = ", ".join(str(2 * i) for i in range(35))
        source = """
            struct Big { FIELDS }
            struct Box { value: i64 }
            fn make() -> Box {
                let a = Box(73);
                READS
                return a;
            }
            fn main() {
                let b = Big(VALUES);
                let c = make();
                println(c.value + b.a0 + b.a33 + b.a34);
            }
        """.replace("FIELDS", fields).replace("VALUES", values)
        source = source.replace("READS", "assert(a.value == 73);\n" * 300)
        self.check_both(source, b"207\n")
        self.assertEqual(self.build(source)[1], 0)


if __name__ == "__main__":
    unittest.main()
