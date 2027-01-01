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
