"""Check the lifetimes of references after assignment and tail calls."""

import subprocess

if __package__:
    from .test_records import ValueCases, limit_memory
else:
    from test_records import ValueCases, limit_memory


class ReferenceUpdates(ValueCases):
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

    def test_shared_chain_preserves_independent_initial_lifetimes(self):
        consumers = "".join(f"var v{i}=outer;" for i in range(32))
        writes = "".join(f"v{i}=shared;" for i in range(32))
        chain = "".join(f"let x{i+1}=pick(x{i}, input, k>=0);" for i in range(12))
        # Both the shared expression and its individual inputs are used.
        # Their lifetimes must not depend on the order of the arguments.
        shared = "x12"
        for i in reversed(range(12)):
            shared = f"pick(x{i}, {shared}, k%2==0)"
        binary, _ = self.build(f"""
            fn pick(a:str, b:str, c:bool) -> str {{ if c {{ return a; }} return b; }}
            fn run(input:str) -> str {{
                let local = concat("frame-", input);
                var result = input;
                for j in 0..2 {{
                    let outer = concat("epoch-", str_int(j));
                    var kept = outer;
                    for k in 0..2048 {{
                        let scratch = buf(4096+k%2);
                        scratch[0] = k;
                        {consumers}
                        var selected = input;
                        let x0 = local;
                        {chain}
                        let shared = {shared};
                        {writes}
                        assert(v0 == local);
                        selected = shared;
                        kept = selected;
                    }}
                    result = kept;
                }}
                return result;
            }}
            fn main() {{ println(run("ok")); }}
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"frame-ok\n")

    def test_a_shared_cycle_can_keep_borrowing_across_tail_calls(self):
        consumers = "".join(f"var v{i}=local;" for i in range(24))
        writes = "".join(f"v{i}=a;" for i in range(24))
        cycle = "a=pick(b,b); b=pick(a,a);" * 16
        binary, _ = self.build(f"""
            fn pick(a:str,b:str) -> str {{ if len(a)>0 {{ return a; }} return b; }}
            fn walk(seed:str,n:i64) -> str {{
                if n == 0 {{ return seed; }}
                let local = concat(seed, "!");
                for i in 0..1 {{
                    let scratch = buf(4096+n%2);
                    scratch[0] = n;
                    {consumers}
                    var next = seed;
                    var a = seed;
                    var b = seed;
                    {cycle}
                    {writes}
                    next = a;
                    assert(v0 == next);
                    return walk(next,n-1);
                }}
                return "missed";
            }}
            fn main() {{ println(walk("ok",2048)); }}
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5), b"ok\n")

    def test_shared_payload_needs_a_distinct_bound_in_each_enclosing_loop(self):
        consumers = "".join(f"var v{i}=base;" for i in range(12))
        writes = "".join(f"v{i}=selected;" for i in range(12))
        expr = "r"
        for _ in range(30):
            expr = f"pick({expr},r,r,r,r,r,r,r)"
        binary, _ = self.build(f"""
            enum Entry[T] {{ Some(T) }}
            fn pick(a:str,b:str,c:str,d:str,e:str,f:str,g:str,h:str) -> str {{ return a; }}
            fn run(base:str) -> str {{
                {consumers}
                var last = base;
                for i in 0..2 {{
                    var middle = base;
                    for j in 0..2 {{
                        let row = Some(concat(base,str_int(10*i+j)));
                        var inner = base;
                        for k in 0..2048 {{
                            let scratch = buf(4096+k%2);
                            scratch[0] = k;
                            var selected = base;
                            match row {{ Some(r) => {{ selected = {expr}; }} }}
                            {writes}
                            last = selected;
                            middle = selected;
                            inner = selected;
                        }}
                        assert(last == inner && inner == middle && v0 == last);
                    }}
                }}
                let after = concat("xx","22");
                return concat(last,after);
            }}
            fn main() {{ println(run("id")); }}
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"id11xx22\n")

    def test_writes_in_reverse_order_keep_the_outer_value_after_the_loop(self):
        self.check_both("""
            fn last(seed:str) -> str {
                var result = seed;
                for i in 0..100 {
                    let item = concat("row",str_int(i));
                    for k in 0..2 {
                        var first = seed;
                        var second = seed;
                        var a = seed;
                        var b = seed;
                        var c = seed;
                        var d = seed;
                        d = item;
                        c = d;
                        b = c;
                        a = b;
                        first = if k == 0 { a } else { d };
                        second = a;
                        assert(first == item);
                        result = second;
                    }
                }
                let after = concat("new","99");
                return concat(result,after);
            }
            fn main() { println(last("initial")); }
        """, b"row99new99\n")

    def test_match_only_retains_the_payload_when_the_result_uses_it(self):
        binary, _ = self.build("""
            enum Token { Listed(str), Absent }
            fn choose(original:str) -> str {
                var result = original;
                for i in 0..2048 {
                    let scratch = buf(4096+i%2);
                    scratch[0] = i;
                    var selected = original;
                    selected = match Listed(concat("key",str_int(i))) {
                        Listed(name) => { if len(name)>3 { original } else { "short" } },
                        Absent => { "missing" }
                    };
                    result = selected;
                }
                return result;
            }
            fn last(original:str) -> str {
                var result = original;
                for i in 0..3 {
                    let label = match Listed(concat("row",str_int(i))) {
                        Listed(name) => { name },
                        Absent => { original }
                    };
                    var selected = label;
                    result = selected;
                    selected = original;
                }
                return result;
            }
            fn main() {
                println(choose("steady"));
                let saved = last("initial");
                let next = concat("new",str_int(7));
                println(saved);
                println(next);
            }
        """)
        self.assertEqual(subprocess.check_output([binary], preexec_fn=limit_memory, timeout=5),
                         b"steady\nrow2\nnew7\n")

    def test_a_long_alias_chain_preserves_the_last_escaping_value(self):
        depth = 140
        chain = "".join(f"let v{i+1}=v{i};" for i in range(depth))
        self.check_both(f"""
            fn last(seed:str) -> str {{
                var result = seed;
                for i in 0..3 {{
                    let v0 = concat("row",str_int(i));
                    {chain}
                    var selected = v{depth};
                    result = selected;
                    selected = seed;
                }}
                return result;
            }}
            fn main() {{
                let saved = last("initial");
                let next = concat("new",str_int(7));
                println(saved);
                println(next);
            }}
        """, b"row2\nnew7\n")
