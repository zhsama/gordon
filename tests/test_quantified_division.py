"""Exact and bounded trials for divided indices in symbolic ranges."""

import json
import re

if __package__:
    from .test_quantifiers import QuantifiedProgram
else:
    from test_quantifiers import QuantifiedProgram


class QuantifiedDivision(QuantifiedProgram):
    def test_backward_quotient_ranges_cover_every_cell_across_zero(self):
        source = """
            pure fn scale(x:i64) -> i64 { return x/2/2/2/2/2/2/2/2; }
            fn main() {
                let low = -17;
                let a = vec(20);
                assert(forall(i in low..low+20, scale(a[i-low]) == 0));
                a[19] = 256;
                assert(forall(i in low..low+19, scale(a[i-low]) == 0));
            }
        """
        # The last batch contains one cell. Excluding the write must be
        # provable and replayable, including across a signed zero crossing.
        self.file.write_text(source)
        trace = self.directory / "proof"
        self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.cli("replay", trace, "--source", self.file)
        for at in (0, 9, 18):
            with self.subTest(at=at):
                self.check_failure(source.replace("a[19]", f"a[{at}]"), "counterexample", trap="assertion")
        # A trial with a finite cutoff may never drop the older cells.
        longer = source.replace("20", "34").replace("19", "33")
        self.check_failure(longer.replace("a[33]", "a[0]"), "counterexample", trap="assertion")

    def test_backward_division_checks_polarity_and_unsigned_distance(self):
        scale = "pure fn scale(x:i64) -> i64 { return x/2/2/2/2/2/2/2/2; }"
        # The unchanged cells cannot establish the conclusion if the earlier
        # universal is negated or if the goal itself is negated.
        for value, prior, goal in ((256, "!", ""), (0, "", "!")):
            with self.subTest(value=value):
                self.check_failure(scale + f"""
                    fn check(a:vec, lo:i64)
                        requires len(a) == 20 && lo == -17;
                        requires {prior}forall(i in lo..3, scale(a[i-lo]) == 0);
                        ensures {goal}forall(i in lo..2, scale(a[i-lo]) == 0);
                    {{}}
                    fn main() {{
                        let a = vec(20);
                        a[0] = {value};
                        check(a, -17);
                    }}
                """, "cannot prove postcondition", trap="postcondition")
        # The shorter interval contains 2^64 - 2 cells. Signed comparison
        # of its wrapped length against zero would skip the first cell.
        self.check_failure(scale + """
            fn wide(lo:i64, hi:i64)
                requires lo == -9223372036854775807 - 1 && hi == 9223372036854775807;
                ghost requires forall(i in lo..hi, scale(if i == lo { 1 } else { 0 }) == 0);
                ghost ensures forall(i in lo..hi-1, scale(if i == lo { 256 } else { 0 }) == 0);
            {}
        """, "cannot prove postcondition")

    def test_quotient_feasibility_requires_an_exact_model(self):
        source = """
            pure fn scale(x:i64) -> i64 { return x/2/2/2/2/2/2/2/2; }
            fn f(x:i64)
                requires x == 0;
                requires forall(i in 0..2, scale(x+i) == 1);
                ensures x == 0;
            {}
        """
        self.check_failure(source, "vacuous: inconsistent preconditions")
        # This model lies outside the sample inputs.
        wrong = source.replace("requires x == 0", "requires x == 300") + "fn main(){ f(300); }"
        self.assertIn("x=300", self.check_failure(wrong, "counterexample", trap="postcondition"))

    def test_signed_remainder_stays_exact_in_quantified_models(self):
        source = """
            fn f(d: i64)
                requires d > 0 && d <= 2;
                requires forall(i in 0..d, i < d);
                requires exists(i in 0..d, i == 0);
                requires !exists(i in 0..d, i < 0);
            {
                let r = -3 % d;
                assert(forall(i in 0..d, exists(j in 0..d, j == i && r <= 0)));
            }
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        # Only the non-unit divisor yields a counterexample.
        error = self.check_failure(source.replace("r <= 0", "r == 0"), "cannot prove assertion")
        self.assertIn("d=2", error)
        self.check_failure(source.replace(
            "requires !exists(i in 0..d, i < 0);", "requires -3 % d > 0;"
        ), "vacuous")

    def test_quantified_remainders_use_the_correct_pure_function(self):
        source = """
            pure fn lower(x: i64) -> i64 { return x - 3; }
            pure fn raise_by_three(x: i64) -> i64 { return x + 3; }
            fn check(d: i64)
                requires d > 0 && d <= 2;
            {
                let r = lower(0) % d;
                assert(forall(i in 0..d, forall(j in 0..d,
                    i != j || lower(i - j) % d == r)));
            }
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        # The same argument gives opposite signed residues only for d = 2.
        error = self.check_failure(source.replace("lower(i - j)", "raise_by_three(i - j)"),
                                   "cannot prove assertion")
        self.assertIn("d=2", error)

    def test_negative_input_can_reach_a_quantified_remainder_branch(self):
        # A model using distinct positive arguments cannot enter this branch.
        source = """
            fn check(a: vec, x: i64)
                requires len(a) == 2;
                requires x < 0;
                requires forall(i in 0..len(a), forall(j in 0..len(a), a[j] % len(a) <= 1));
                requires forall(i in 0..len(a), exists(j in 0..len(a), a[j] == x));
                requires forall(i in 0..len(a), exists(j in 0..len(a), a[j] == -x));
            {
                let r = x % len(a);
                if x == -1 { assert(r <= 0); }
            }
            fn main() {
                let a = vec(2);
                a[0] = -1;
                a[1] = 1;
                check(a, -1);
            }
        """
        self.file.write_text(source)
        report = self.cli("verify", self.file, "--total")
        self.assertRegex(report, r"verified check: .*1 assertion.*0 unreachable")
        error = self.check_failure(source.replace("r <= 0", "r == 0"), "cannot prove assertion", trap="assertion")
        self.assertIn("x=-1", error)

    def test_symbolic_dividend_with_a_fixed_array_length(self):
        source = """
            fn check(a: vec, x: i64)
                requires len(a) == 1;
                requires forall(i in 0..len(a), a[i] % len(a) == 0);
            {
                let r = x % len(a);
                if a[0] == 0 { assert(r == 0); }
                if a[0] == 1 { assert(r == 0); }
                if x == 3 { assert(r == 0); }
            }
        """
        self.file.write_text(source)
        trace = self.directory / "trace"
        report = self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.assertRegex(report, r"verified check: .*3 assertion.*0 unreachable")
        self.cli("replay", trace, "--source", self.file)
        bad = source.replace("len(a) == 1", "len(a) == 2 && x == -3")
        self.assertIn("x=-3", self.check_failure(bad, "cannot prove assertion"))

    def test_remainder_with_a_self_inverse_permutation(self):
        source = """
            fn index(keys: vec, key: i64)
                requires len(keys) > 0 && len(keys) <= 2 && key >= 0;
                requires forall(i in 0..len(keys), keys[i] >= 0);
                requires forall(i in 0..len(keys), keys[i] < len(keys));
                requires forall(i in 0..len(keys), forall(j in 0..len(keys),
                    i == j || keys[i] != keys[j]));
                requires forall(i in 0..len(keys), keys[keys[i]] == i);
            {
                let p = key % len(keys);
                assert(p >= 0 && p < len(keys));
            }
            fn main() {
                let keys = vec(2);
                keys[1] = 1;
                index(keys, 1);
            }
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        trace = self.directory / "trace"
        self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.cli("replay", trace, "--source", self.file)
        reports = {r["name"]: r for r in json.loads((trace / "report.json").read_bytes())["reports"]}
        self.assertIs(reports["index"]["propagated_divisors"], True)
        self.assertNotIn("propagated_divisors", reports["main"])
        bad = source.replace("p >= 0 && p < len(keys)", "p == 0")
        error = self.check_failure(bad, "cannot prove assertion", trap="assertion")
        self.assertIn("len(keys)=2", error)

    def test_previous_array_model_cannot_rule_out_a_loop_entry(self):
        # The first branch supplies a feasible zero cell, but a different
        # input can still enter the loop. A failed hint must fall back.
        self.check_failure("""
            fn check(a: vec)
                requires len(a) == 1;
                requires forall(i in 0..len(a), a[i] % len(a) == 0);
            {
                let r = 3 % len(a);
                if a[0] == 0 { assert(r == 0); }
                for j in 0..a[0] { assert(false); }
            }
            fn main() {
                let a = vec(1);
                a[0] = 2;
                check(a);
            }
        """, "cannot prove assertion", trap="assertion failed")

    def test_dependent_last_witness_on_both_sides_of_the_short_model(self):
        # With d=2 the final offset is span-1. For the second outer index
        # this needs j=span, including the first cell beyond the short model.
        for span in (15, 16):
            error = self.check_failure(f"""
                pure fn covers(span: i64, offset: i64) -> bool {{
                    return forall(i in 0..2, exists(j in i..i + span, j - i == offset));
                }}
                fn check(d: i64)
                    requires d > 0 && d <= 2;
                {{
                    let r = -3 % d;
                    assert(!(covers(2, 1) && covers(4, 3) && covers(8, 7)
                        && covers(12, 11) && covers({span}, {span} + r)));
                }}
            """, "cannot prove assertion")
            self.assertIn("d=2", error)

    def test_nested_signed_remainder_with_shifted_loop_and_outlying_cell(self):
        for last in (101, 1001):
            # The first table can be evaluated around the loop cursor.
            # The second has a genuine counterexample outside that window.
            error = self.check_failure(f"""
                pure fn negate(x: i64) -> i64 {{ return -x; }}
                fn main() {{
                    let a = vec(2);
                    a[0] = 100;
                    a[1] = {last};
                    for cursor in 100..101
                        ghost invariant forall(i in cursor..cursor+1,
                            exists(j in 0..len(a), a[j] == i));
                        ghost invariant forall(i in 0..len(a),
                            forall(j in 0..len(a), negate(a[j]) % len(a) <= 0));
                    {{
                        assert(negate(a[1]) % len(a) == 0);
                    }}
                }}
            """, "cannot prove assertion", trap="assertion")
            self.assertRegex(error, r"cursor@loop:\d+=100")

    def test_short_loop_remainders_preserve_reachability_and_replay(self):
        # Even unused cells of a full table would have to support every
        # offset j. Here only the first two offsets can actually occur.
        source = """
            pure fn offset(x: i64) -> i64 { return if x == 3 { 3 - x } else { x - 3 }; }
            fn check(a: vec, x: i64)
                requires len(a) == 2 && x == 3;
                requires a[0] == x && a[1] == x + 1;
            {
                let d = len(a);
                let r = offset(3) % d;
                for cursor in 3..4
                    ghost invariant forall(i in cursor..cursor + 1,
                        exists(j in 0..d, a[j] == i));
                    ghost invariant forall(i in 0..d, forall(j in 0..d,
                        offset(x) % d == r && offset(j + a[i]) % d == (j + a[i] - 3) % d));
                {
                    if cursor == x { assert(r == 0); }
                    if cursor != x { assert(false); }
                    assert(offset(x) % d == r);
                }
            }
            fn main() {
                let a = vec(2);
                a[0] = 3;
                a[1] = 4;
                check(a, 3);
            }
        """
        self.file.write_text(source)
        trace = self.directory / "trace"
        report = self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.assertRegex(report, r"verified check: .*2 assertion.*1 unreachable")
        self.cli("replay", trace, "--source", self.file)
        bad = source.replace("assert(offset(x)", "assert(offset(x + 1)")
        error = self.check_failure(bad, "cannot prove assertion", trap="assertion failed")
        self.assertRegex(error, r"cursor@loop:\d+=3")

    def test_inner_residue_uses_the_outer_divisor(self):
        source = """
            const SHIFT: i64 = 3;
            pure fn adjust(x:i64) -> i64 { return x + SHIFT; }
            fn main() {
                let a = vec(2);
                a[0] = 3;
                a[1] = 5;
                let d = len(a);
                let r = adjust(3) % d;
                for k in 3..4
                    ghost invariant forall(i in k..k+1, exists(j in 0..d, a[j]==i));
                {
                    if exists(i in 0..2, exists(j in 0..2,
                        adjust(3) % d != r || adjust(a[j]) % (i+2) != (a[j]+3) % (i+2))) {
                        assert(false);
                    }
                    break;
                }
            }
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        # Only i=1 and j=1 distinguish the inner divisor from len(a).
        bad = source.replace("(a[j]+3) % (i+2)", "(a[j]+3) % d")
        self.check_failure(bad, "cannot prove assertion", trap="assertion")

    def test_shifted_table_at_the_signed_upper_endpoint(self):
        # The range ends exactly at INT64_MAX. Only sampling a wider window
        # at this cursor would wrap through INT64_MIN.
        source = """
            pure fn adjust(x:i64) -> i64 { return x - 3; }
            fn main() {
                let a = vec(2);
                let start = 9223372036854775805;
                a[0] = start;
                a[1] = start + 1;
                let d = len(a);
                let r = adjust(start) % d;
                for cursor in start..start+1
                    ghost invariant forall(i in cursor..cursor+2, exists(j in 0..d, a[j]==i));
                {
                    if forall(i in cursor..cursor+2, exists(j in 0..d,
                        a[j] == i && adjust(if j==0 { start } else { start+1 }) % d == r)) {
                        assert(false);
                    }
                    assert(r == 0);
                    break;
                }
            }
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        bad = source.replace("% d == r", "% d == i-start")
        self.check_failure(bad, "cannot prove assertion", trap="assertion")

    def test_pinned_division_feasibility_covers_wide_bounds_shapes_and_exclusions(self):
        # Wide bounds (>16) bypass short_models while non-Writer chained divisions
        # still reach exact pinned inputs across struct fields, match arms, u64
        # casts, and constant-forced values, without weakening soundness.
        helper = """
            pure fn div9(x: i64) -> i64 { return x / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10; }
        """
        source = helper + """
            struct Boxed { val: i64 }
            enum Mode { A, B, C }
            fn check_shapes(b: Boxed, m: Mode, u: u64, x: i64, min_cap: i64, a: vec)
                requires len(a) >= 24 && min_cap >= 25;
                requires match m { A => { false }, B => { false }, C => { true } };
                requires forall(i in 0..len(a), a[i] == div9(b.val));
                requires forall(i in 0..len(a), a[i] == div9(match m { A => { x + 1 }, B => { x + 2 }, C => { x } }));
                requires forall(i in 0..len(a), a[i] == div9(i64(u)));
            {
                if b.val >= -9 && b.val <= 9 && div9(b.val) != 0 {
                    assert(false);
                }
                assert(len(a) >= 24 && min_cap >= 25);
            }
            fn check_u64_only(u: u64, a: vec)
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(i64(u)));
            {
                assert(len(a) >= 24);
            }
            fn check_match_only(m: Mode, x: i64, a: vec)
                requires len(a) >= 24;
                requires match m { A => { false }, B => { false }, C => { true } };
                requires forall(i in 0..len(a), a[i] == div9(match m { A => { x + 1 }, B => { x + 2 }, C => { x } }));
            {
                assert(len(a) >= 24);
            }
            fn check_const_outside_samples(x: i64, a: vec)
                requires len(a) >= 24 && x == 42;
                requires forall(i in 0..len(a), a[i] == div9(x));
            {
                assert(a[0] == 0);
            }
        """
        self.file.write_text(source)
        trace = self.directory / "pinned_shapes"
        out = self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.assertRegex(out, r"verified check_shapes: .*1 assertion.*1 unreachable")
        self.cli("replay", trace, "--source", self.file)
        reports = {item["name"]: item for item in json.loads((trace / "report.json").read_bytes())["reports"]}
        for name in ("check_shapes", "check_u64_only", "check_match_only", "check_const_outside_samples"):
            self.assertTrue(reports[name].get("pinned_divisions"), name)
        # Match tag must not be pinned: check_match_only must satisfy a pinned-inputs query.
        match_smt = next(trace.glob("*-check_match_only.smt2")).read_text()
        self.assertRegex(match_smt, r"; 'feasibility \(pinned inputs\)'\n\(push 1\)\n.*\n.*\n; expected sat")

        # Vacuous exact-division precondition, off-sample reachable branch/loop,
        # bad postcondition, and INT64_MIN / -1 boundary must all stay sound.
        self.check_failure(helper + """
            fn f(x: i64, a: vec)
                requires len(a) >= 24 && x >= -9 && x <= 9;
                requires forall(i in 0..len(a), div9(x) == 1 && a[i] == 0);
            { assert(false); }
        """, "vacuous: inconsistent preconditions")
        self.check_failure(helper + """
            fn f(x: i64, a: vec)
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(x));
            {
                if x == 1000000000 { assert(false); }
            }
        """, "cannot prove assertion")
        self.check_failure(helper + """
            fn f(x: i64, a: vec)
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(x));
            {
                var k: i64 = 0;
                while x == 42 && k < 1
                    invariant k >= 0;
                    decreases 1 - k;
                {
                    assert(false);
                    k = k + 1;
                }
            }
        """, "cannot prove assertion")
        self.check_failure(helper + """
            fn f(x: i64, a: vec) -> i64
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(x));
                ensures result == 0;
            { return a[0]; }
        """, "cannot prove postcondition")
        overflow = """
            pure fn div_m1(x: i64) -> i64 { return x / -1 / -1 / -1 / -1 / -1 / -1 / -1 / -1; }
            fn f(x: i64, a: vec)
                requires len(a) >= 24 && x == -9223372036854775807 - 1;
                requires forall(i in 0..len(a), a[i] == div_m1(x));
            {
                assert(a[0] == x && x % -1 == 0);
            }
        """
        self.file.write_text(overflow)
        self.cli("verify", self.file, "--total")
        self.check_failure(overflow.replace("a[0] == x && x % -1 == 0", "a[0] > 0"), "cannot prove assertion")

    def test_pinned_division_skips_prefix_quantifiers_and_dead_match_arms(self):
        # Prefix quantifiers (fold_left) combined with chained division must not
        # run pinned exact queries that time out and poison --emit-smt traces.
        # Unreachable match-arm payloads must not pollute dividend root collection.
        source = """
            pure fn div9(x: i64) -> i64 { return x / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10; }
            enum Tag {
                One(i64),
                Dead(i64, i64, i64, i64, i64, i64, i64, i64)
            }
            fn fold_and_div(x: i64, a: vec)
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(x));
            {
                let s = fold_left(k in 0..len(a), acc = 0, acc + a[k]);
                if s == 0 {
                    assert(len(a) >= 24);
                }
            }
            fn sparse_fold_and_div(x: i64, a: vec)
                requires len(a) == 100000;
                requires forall(i in 0..len(a), a[i] == div9(x));
            {
                let s = fold_left(k in 0..100000, acc = 0, if k == 50000 { acc + 1 } else { acc });
                assert(s == 1);
            }
            fn dead_arm_div(x: i64, a: vec)
                requires len(a) >= 24;
            {
                let t = One(x);
                if forall(i in 0..len(a), a[i] == match t {
                    One(v) => { div9(v) },
                    Dead(d1, d2, d3, d4, d5, d6, d7, d8) => { div9(d1 + d2 + d3 + d4 + d5 + d6 + d7 + d8) }
                }) {
                    assert(len(a) >= 24);
                }
            }
        """
        self.file.write_text(source)
        trace = self.directory / "prefix_and_dead"
        self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.cli("replay", trace, "--source", self.file)
        reports = {item["name"]: item for item in json.loads((trace / "report.json").read_bytes())["reports"]}
        # Without dead-arm filtering, Dead's 8 payloads push div_inputs to 9 (>8) and skip pinning.
        self.assertTrue(reports["dead_arm_div"].get("pinned_divisions"))
        self.check_failure(source.replace("assert(s == 1);", "assert(s == 2);"), "cannot prove assertion")
