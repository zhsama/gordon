"""Check reference lifetimes across loop iterations, calls and early exits."""

import subprocess

if __package__:
    from .test_records import ValueCases, limit_memory
else:
    from test_records import ValueCases, limit_memory


class LoopRegions(ValueCases):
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
                var next = seed;
                let fresh = concat("item", str_int(n));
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

    def test_later_aliases_can_share_a_borrow_without_sharing_other_writes(self):
        binary, _ = self.build("""
            enum Entry[T] { Some(T), None }
            fn keep[T](x:T) -> T { return x; }
            fn last(entry:Entry[str]) -> str {
                var saved = concat("initial", "!");
                for i in 0..4096 {
                    let scratch = buf(4096+i%2);
                    scratch[0] = i;
                    var transient = "";
                    var selected = "missing";
                    match entry {
                        Some(label) => {
                            let shared = keep(label);
                            let fresh = concat("item",str_int(i));
                            if scratch[0] == 0 { transient = fresh; }
                            else { transient = shared; }
                            assert(len(transient) > 0);
                            var next = selected;
                            next = shared;
                            selected = next;
                        }
                        None => {}
                    }
                    saved = selected;
                }
                return saved;
            }
            fn main() { println(last(Some("input"))); println(last(None())); }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"input\nmissing\n")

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

    def test_counted_ranges_keep_the_last_replacement_under_a_memory_limit(self):
        source = """
            struct Row { name:str, data:buf }
            fn last(n:i64, initial:Row) -> Row {
                var saved = initial;
                for i in 0..n {
                    let data = buf(4096);
                    assert(data[4095] == 0);
                    data[4095] = i;
                    saved = Row(concat("row",str_int(i)), data);
                    assert(saved.data[4095] == i%256);
                }
                return saved;
            }
            fn main() {
                let first = Row("empty",buf(1));
                let a = last(0,first);
                let b = last(1,first);
                let c = last(16000,first);
                let d = last(3,first);
                println(a.name);
                println(b.name);
                println(c.name);
                println(c.data[4095]);
                println(d.name);
            }
        """
        binary, _ = self.build(source)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"empty\nrow0\nrow15999\n127\nrow2\n")

    def test_counted_ranges_observe_carried_and_published_results(self):
        self.check_both("""
            var published:str = "";
            fn save(i:i64, text:str) { if i == 1 { published = text; } }
            fn forward(i:i64, text:str) { save(i,text); }
            fn publish() -> str {
                var saved = "";
                for i in 0..4 {
                    let temp = buf(4096);
                    temp[0] = i;
                    let word = concat("word",str_int(temp[0]));
                    forward(i, word);
                    saved = word;
                }
                return saved;
            }
            fn accumulate() -> str {
                var result = "";
                for i in 0..4 {
                    let temp = buf(4096);
                    temp[0] = i;
                    let word = concat("k",str_int(temp[0]));
                    result = concat(result,word);
                }
                return result;
            }
            fn main() {
                let saved = publish();
                println(accumulate());
                println(published);
                println(saved);
            }
        """, b"k0k1k2k3\nword1\nword3\n")

    def test_small_replacements_avoid_per_iteration_arena_work(self):
        binary, marks = self.build("""
            fn main() {
                var text = "";
                var data = buf(1);
                for i in 0..4 { text = concat("item",str_int(i)); }
                for i in 0..3 {
                    data = buf(8);
                    data[0] = i;
                }
                println(text);
                println(data[0]);
            }
        """, metric="local_arenas")
        self.assertEqual(marks, 0)
        self.assertEqual(subprocess.check_output([binary], timeout=5), b"item3\n2\n")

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
