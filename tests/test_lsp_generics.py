"""Generic declarations and their use sites through the stdio language server."""

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import at


class GenericLspTests(LspSession):
    def labels(self):
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(100, 0)})
        return [hint["label"] for hint in hints]

    def hover(self, point):
        return self.feature("hover", point)["contents"]["value"]

    def test_cross_file_calls_match_fields_and_unsaved_substitutions(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        declarations = """struct lib::Pair[A, B] { left: A, right: B }
enum lib::Maybe[T] { lib::Some(T), lib::None }
fn lib::choose[T](flag: bool, a: T, b: T) -> T { if flag { return a; } return b; }"""
        dep.write_text(declarations)
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        lines = [
            "fn read(x: lib::Maybe[lib::Pair[str, i64]]) -> str {",
            "    match x {",
            "        lib::Some(v) => { let word = v.left; return word; }",
            '        lib::None => { return ""; }',
            "    }",
            "}",
            "fn main() {",
            '    let p = lib::Pair[str, i64]("x", 1);',
            "    let q = lib::choose[lib::Pair[str, i64]](true, p, p);",
            "    let s = lib::Some[lib::Pair[str, i64]](q);",
            "    let empty = lib::None[lib::Pair[str, i64]]();",
            "    let n = q.right;",
            "    let m = lib::choose[lib::Pair[str, i64]](false, p, q).right;",
            "}",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def at(line, text):
            return pos(line, lines[line].index(text))

        pair = "lib::Pair[str, i64]"
        maybe = f"lib::Maybe[{pair}]"
        self.assertEqual(self.labels(), [f": {pair}", ": str", f": {pair}", f": {pair}",
                                         f": {maybe}", f": {maybe}", ": i64", ": i64"])
        self.assertEqual(self.feature("definition", at(0, "Pair"))["uri"], dep.as_uri())
        self.assertEqual(self.feature("definition", at(8, "choose"))["range"], span(2, 3, 14))
        self.assertEqual(self.hover(at(2, "v.left")), f"v: {pair}")
        self.assertEqual(self.hover(at(2, "left")), "left: str")
        self.assertEqual(self.hover(at(10, "None")), f"lib::None[{pair}]() -> {maybe}")
        self.assertIn(f" -> {pair}", self.hover(at(8, "choose")))
        self.assertEqual(self.hover(at(2, "Some")), f"lib::Some({pair}) -> {maybe}")
        variants = self.feature("completion", at(3, "None"))
        self.assertEqual([v["label"] for v in variants], ["None"])
        fields = self.feature("completion", at(12, "right"))
        self.assertEqual({v["detail"] for v in fields}, {"left: str", "right: i64"})
        self.assertEqual(self.feature("definition", at(12, "right"))["uri"], dep.as_uri())
        for point, name in [(at(12, "right"), "count"), (at(2, "Some"), "lib::Found")]:
            edits = self.feature("rename", point, newName=name)["changes"]
            self.assertEqual({uri: len(e) for uri, e in edits.items()}, {self.uri: 2, dep.as_uri(): 1})
        signature = self.feature("signatureHelp", at(8, "p);"))
        self.assertEqual(signature["activeParameter"], 2)
        self.assertEqual([p["label"] for p in signature["signatures"][0]["parameters"]],
                         ["flag: bool", f"a: {pair}", f"b: {pair}"])
        self.open(declarations.replace("left: A", "left: B"), dep.as_uri())
        self.assertEqual(self.hover(at(2, "left")), "left: i64")
        self.assertEqual(self.labels(), [f": {pair}", ": i64", f": {maybe}"])
        self.stop()

    def test_inferred_nested_calls_and_patterns_across_files(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        declarations = """struct lib::Pair[A, B] { left: A, right: B }
struct lib::Box[T] { value: T }
enum lib::Choice[A, B] { lib::Both(lib::Pair[A, lib::Box[B]], B), lib::Empty }
fn lib::swap[B, A](row: lib::Pair[A, lib::Box[B]], other: B) -> lib::Pair[B, A] {
    return lib::Pair(row.right.value, row.left);
}"""
        dep.write_text(declarations)
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        lines = [
            "pure fn pick[T](a: T, b: T) -> T { return a; }",
            "fn main() {",
            '    let row = lib::Pair("a", lib::Box(pick(1, 2)));',
            "    let item = lib::Both(row, 3);",
            "    let count = lib::swap(row, 4).left;",
            "    match lib::Both(row, 3) {",
            "        lib::Both(p, n) => { let value = p.right.value; let q = lib::swap(p, n); }",
            "        lib::Empty => {}",
            "    }",
            "}",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def at(line, text):
            return pos(line, lines[line].index(text))

        row = "lib::Pair[str, lib::Box[i64]]"
        choice = "lib::Choice[str, i64]"
        swapped = "lib::Pair[i64, str]"
        self.assertEqual(self.labels(), [f": {row}", f": {choice}", ": i64", f": {row}", ": i64",
                                         ": i64", f": {swapped}"])
        self.assertEqual(self.hover(at(2, "pick")), "pure fn pick[i64](a: i64, b: i64) -> i64")
        self.assertEqual(self.hover(at(2, "Pair")), f"struct {row}(left: str, right: lib::Box[i64])")
        self.assertEqual(self.hover(at(3, "item")), f"let item: {choice}")
        self.assertEqual(self.hover(at(3, "Both")), f"lib::Both[str, i64]({row}, i64) -> {choice}")
        self.assertEqual(self.hover(at(6, "Both")), f"lib::Both({row}, i64) -> {choice}")
        self.assertEqual(self.hover(at(6, "p.right")), f"p: {row}")
        self.assertEqual(self.hover(at(6, "value;")), "value: i64")
        signature = self.feature("signatureHelp", at(4, "4)"))
        self.assertEqual(signature["activeParameter"], 1)
        self.assertEqual(signature["signatures"][0]["label"],
                         f"fn lib::swap[i64, str](row: {row}, other: i64) -> {swapped}")
        self.assertEqual(self.feature("signatureHelp", at(6, "n)"))["signatures"][0]["label"],
                         f"lib::Both({row}, i64) -> {choice}")
        variants = self.feature("completion", at(7, "Empty"))
        self.assertEqual([v["detail"] for v in variants], [f"lib::Empty() -> {choice}"])
        field = at(4, "left")
        self.assertEqual({f["detail"] for f in self.feature("completion", field)}, {"left: i64", "right: str"})
        self.assertEqual(self.feature("definition", field)["uri"], dep.as_uri())
        refs = self.feature("references", field, context={"includeDeclaration": False})
        self.assertEqual([(r["uri"], r["range"]["start"]["line"]) for r in refs],
                         [(self.uri, 4), (dep.as_uri(), 4)])
        changes = self.feature("rename", field, newName="first")["changes"]
        self.assertEqual({uri: len(e) for uri, e in changes.items()}, {self.uri: 1, dep.as_uri(): 2})
        self.open(declarations.replace("other: B", "other: bool"), dep.as_uri())
        self.assertEqual(self.feature("completion", field), [])
        self.assertIsNone(self.feature("definition", field))
        self.assertEqual(self.labels(), [f": {row}", f": {choice}", f": {row}", ": i64", ": i64"])
        self.stop()

    def test_inference_requires_all_arguments_and_consistent_types(self):
        self.start()
        lines = [
            "struct Pair[A, B] { left: A, right: B }",
            "struct Box[T] { value: T }",
            "enum Maybe[T] { Some(T), None }",
            "fn hold[T](x: T, y: T) -> Box[T] { return Box(x); }",
            "fn pack[A, B](x: A) -> Maybe[B] { return None[B](); }",
            "fn check[T](x: Pair[T, Box[T]], flag: bool) -> Box[T] { return x.right; }",
            "fn use() {",
            "    let mixed = hold(1, 2.0).value;",
            "    let zero = None(); let annotated: Maybe[i64] = None();",
            "    let extra = hold(1, 2, 3); let short = hold(1); let unknown = hold(1, other);",
            "    let empty = hold[](1, 2); let partial = Pair[i64](1, true); let unused = pack(1);",
            "    let conflict = check(Pair(1, Box(false)), true);",
            "    let wrong = check(Pair(1, Pair(2, 3)), true);",
            "    let fixed = check(Pair(1, Box(2)), 1);",
            "    let broken = hold(1, 2 + );",
            "    match Some(hold(1, false)) { Some(v) => { let x = v.value; } None => {} }",
            "    match other + Some(1) { Some(n) => {} None => {} }",
            "    let incomplete = hold(1, ",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.labels(), [])
        self.assertEqual(self.hover(pos(8, lines[8].index("None"))), "None[T]() -> Maybe[T]")
        self.assertEqual(self.hover(pos(8, lines[8].rindex("None"))), "None[i64]() -> Maybe[i64]")
        self.assertEqual(self.feature("completion", pos(7, lines[7].index("value"))), [])
        self.assertIsNone(self.feature("definition", pos(15, lines[15].index("value"))))
        self.assertEqual(self.feature("completion", pos(15, lines[15].index("Some(v"))), [])
        template = "fn hold[T](x: T, y: T) -> Box[T]"
        self.assertEqual(self.hover(pos(7, lines[7].index("hold"))), template)
        hint = self.feature("signatureHelp", pos(17, len(lines[17])))
        self.assertEqual(hint["activeParameter"], 1)
        self.assertEqual(hint["signatures"][0]["label"], template)
        self.stop()

    def test_context_reaches_nested_imports_and_tracks_unsaved_signatures(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        declarations = """enum lib::Maybe[T] { lib::None, lib::Some(T) }
struct lib::Box[T] { value: T }
fn lib::empty[T]() -> lib::Maybe[T] { return lib::None(); }
fn lib::read(x: lib::Maybe[i64]) -> lib::Box[i64] { return lib::Box(1); }
fn lib::value[T](x: lib::Maybe[T], alt: T) -> T { return alt; }"""
        dep.write_text(declarations)
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        lines = [
            "use lib::Maybe; use lib::None as Empty; use lib::value; use lib::empty;",
            "fn make[U]() -> Maybe[U] { return (Empty()); }",
            "fn main() {",
            "    let x = value(Empty(), value(make(), \"x\"));",
            "    let y: Maybe[Maybe[bool]] = lib::Some(empty());",
            "    let z = lib::Box[Maybe[str]](Empty()).value;",
            "    let v = lib::read(empty()).value;",
            "    let a: Maybe[bool] = lib::Box(Empty()).value;",
            "    let b = if true { lib::Box(empty()).value } else { lib::Some(1) };",
            "}",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def at(line, text):
            return pos(line, lines[line].index(text))

        self.assertEqual(self.hover(at(1, "Empty")), "lib::None[U]() -> lib::Maybe[U]")
        self.assertEqual(self.hover(at(3, "make")), "fn make[str]() -> lib::Maybe[str]")
        self.assertEqual(self.hover(at(3, "Empty")), "lib::None[str]() -> lib::Maybe[str]")
        signature = self.feature("signatureHelp", at(3, "value(make"))
        self.assertEqual(signature["activeParameter"], 1)
        self.assertEqual(signature["signatures"][0]["label"],
                         "fn lib::value[str](x: lib::Maybe[str], alt: str) -> str")
        self.assertEqual(self.hover(at(4, "empty")), "fn lib::empty[bool]() -> lib::Maybe[bool]")
        self.assertEqual(self.hover(at(5, "Empty")), "lib::None[str]() -> lib::Maybe[str]")
        self.assertEqual(self.hover(at(6, "empty")), "fn lib::empty[i64]() -> lib::Maybe[i64]")
        self.assertEqual(self.hover(at(7, "Empty")), "lib::None[bool]() -> lib::Maybe[bool]")
        self.assertEqual(self.hover(at(7, "value")), "value: lib::Maybe[bool]")
        self.assertEqual(self.hover(at(8, "empty")), "fn lib::empty[i64]() -> lib::Maybe[i64]")
        self.assertEqual(self.labels(), [": str", ": lib::Maybe[str]", ": i64", ": lib::Maybe[i64]"])
        self.assertEqual(self.feature("definition", at(6, "value"))["uri"], dep.as_uri())
        self.open(declarations.replace("i64", "str").replace("Box(1)", 'Box("s")'), dep.as_uri())
        self.assertEqual(self.hover(at(6, "empty")), "fn lib::empty[str]() -> lib::Maybe[str]")
        self.assertEqual(self.labels(), [": str", ": lib::Maybe[str]", ": str", ": lib::Maybe[i64]"])
        self.assertEqual(self.feature("completion", at(6, "value"))[0]["detail"], "value: str")
        self.stop()

    def test_assignments_and_branch_results_share_the_enclosing_context(self):
        self.start(native=COMPILER.is_file())
        lines = [
            "enum Maybe[T] { None, Some(T) }",
            "enum Result[A, B] { Ok(A), Err(B) }",
            "struct Pair[A, B] { first: A, second: B }",
            "fn pack[A, B](x: A) -> Maybe[B] { return None(); }",
            "fn main() {",
            '    var r: Result[Maybe[i64], str] = id(Ok(None()));',
            '    r = if true { Err("e") } else if false { Ok(None()) } else { Ok(Some(1)) };',
            "    var item = Some(false);",
            "    item = (match r { Ok(x) => { (None()) }, Err(s) => { pack(s) } });",
            "    let pair: Pair[Maybe[str], Maybe[bool]] = Pair(pack(1), None());",
            "}",
            "pure fn id[T](x: T) -> T { return x; }",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def at(line, text):
            return pos(line, lines[line].index(text))

        self.assertEqual(self.hover(at(5, "Ok")), "Ok[Maybe[i64], str](Maybe[i64]) -> Result[Maybe[i64], str]")
        self.assertEqual(self.hover(at(6, "Err")), "Err[Maybe[i64], str](str) -> Result[Maybe[i64], str]")
        self.assertEqual(self.hover(at(6, "None")), "None[i64]() -> Maybe[i64]")
        self.assertEqual(self.hover(at(8, "None")), "None[bool]() -> Maybe[bool]")
        self.assertEqual(self.hover(at(8, "pack")), "fn pack[str, bool](x: str) -> Maybe[bool]")
        self.assertEqual(self.hover(at(9, "pack")), "fn pack[i64, str](x: i64) -> Maybe[str]")
        self.assertEqual(self.hover(at(9, "None")), "None[bool]() -> Maybe[bool]")
        self.stop()

    def test_fixed_parameter_types_conditions_and_indexed_assignments(self):
        self.start(native=COMPILER.is_file())
        lines = [
            "pure fn flag[T]() -> T { return true; }",
            "pure fn count[T]() -> T { return 1; }",
            "fn fraction[T]() -> T { return 1.0; }",
            "fn check() requires flag(); {}",
            "fn main() {",
            "    let data = vecf(count());",
            "    data[count()] = fraction();",
            "    let both = flag() && !(!flag());",
            "    if flag() { check(); }",
            "    let sum = fold_left(i in count()..count(), acc = count[i64](), count());",
            "    let value = to_f64(count());",
            "}",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": vecf", ": bool", ": i64", ": i64", ": i64", ": f64"])
        for line, call, expected in ((3, "flag", "bool"), (6, "count", "i64"),
                                     (6, "fraction", "f64"), (8, "flag", "bool")):
            self.assertIn(f"{call}[{expected}]()", self.hover(pos(line, lines[line].index(call))))
        self.stop()

    def test_partial_results_and_peers_constrain_only_the_same_expression(self):
        self.start()
        lines = [
            "enum E[T] { None, Some(T) }",
            "struct Pair[A, B] { a: A, b: B }",
            "fn pick[T](x: T, y: T) -> T { return x; }",
            "fn mixed[A, B](x: E[A], y: B) -> A { panic(\"no\"); }",
            "fn same[T]() -> Pair[T, T] { return Pair(0, 0); }",
            "fn make[T]() -> T { return 1; }",
            "fn use() {",
            "    let a = pick(Some(1), None());",
            "    let b: i64 = mixed(None(), true);",
            "    let c: i64 = mixed(Some(false), true);",
            "    let d: Pair[i64, bool] = same();",
            "    let e: E[bool] = Some(1);",
            "    let f: i64 = make() + make();",
            "    let g: i64 = make().a;",
            "    let h: E[str] = unknown(None());",
            "    let i: Missing = make();",
            "    let j = if false { Some(1) } else { None() };",
            "    let k = true && -make() == 0;",
            "    let l = pick(None(), None()) == Some(1);",
            "    println(make());",
            "}",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.labels(), [": E[i64]", ": E[i64]", ": bool", ": bool"])
        for line in (12, 17):
            self.assertIn("make[i64]", self.hover(pos(line, lines[line].index("make"))))
        for line in (7, 8, 16, 18):
            self.assertEqual(self.hover(pos(line, lines[line].index("None"))), "None[i64]() -> E[i64]")
        self.assertIn("mixed[i64, bool]", self.hover(pos(8, lines[8].index("mixed"))))
        self.assertIn("mixed[A, B]", self.hover(pos(9, lines[9].index("mixed"))))
        for line, call in ((14, "None"), (13, "make"), (15, "make"),
                           (10, "same"), (11, "Some"), (19, "make")):
            self.assertIn(f"{call}[T]", self.hover(pos(line, lines[line].index(call))))
        self.stop()

    def test_complementary_arguments_branches_and_equal_operands(self):
        self.start(native=COMPILER.is_file())
        source = """enum Result[T, E] { Ok(T), Err(E) }
enum Maybe[T] { None, Some(T) }
struct Box[T] { value: T }
fn pick[T](x: T, y: T) -> T { return x; }
fn get[T](x: Maybe[T], fallback: T) -> T { return fallback; }
fn f(b: bool, m: Maybe[i64]) {
    let a = pick(None(), Some(1));
    let r = if b { Ok(1) } else if !b { Err("e") } else { Ok(2) };
    let s = match m { Some(n) => { Err("e") }, None => { Ok(0) } };
    let same = (Ok(1)) == Err("e");
    let other = Err("e") != pick(Ok(1), Ok(2));
    let n = get(None(), get(None(), Box(2))).value;
    let t = pick(Box(Ok(Some(1))), Box(Err(false))).value;
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": Maybe[i64]", ": Result[i64, str]", ": Result[i64, str]",
                                         ": i64", ": bool", ": bool", ": i64", ": Result[Maybe[i64], bool]"])
        for line in (7, 8, 9, 10):
            self.assertEqual(self.hover(at(source, line, "Ok")), "Ok[i64, str](i64) -> Result[i64, str]")
            self.assertEqual(self.hover(at(source, line, "Err")), "Err[i64, str](str) -> Result[i64, str]")
        self.assertEqual(self.hover(at(source, 11, "None")), "None[Box[i64]]() -> Maybe[Box[i64]]")
        self.assertEqual(self.hover(at(source, 12, "value")), "value: Result[Maybe[i64], bool]")
        sig = self.feature("signatureHelp", at(source, 6, "Some"))
        self.assertEqual(sig["signatures"][0]["parameters"][0]["label"], "x: Maybe[i64]")
        self.stop()

    def test_local_constraints_reject_cycles_conflicts_and_later_uses(self):
        self.start()
        source = """struct Pair[A, B] { left: A, right: B }
struct Box[T] { x: T }
enum Maybe[T] { None, Some(T) }
enum Other[T] { Empty, Present(T) }
fn repeat[T]() -> Pair[T, T] { panic("unused"); }
fn grow[T]() -> Pair[T, Box[T]] { panic("unused"); }
fn pick[T](a: T, b: T) -> T { return a; }
fn f() {
    let cycle = repeat() == grow();
    let wrong = pick(None(), Present(1));
    let mixed = if true { Some(1) } else { Some(0u64) };
    let missing = None() == None();
    let x = None();
    let later: Maybe[i64] = x;
    let explicit = pick(None[bool](), Some(1));
    let partial = pick(None(), Some("""
        self.open(source)
        self.assertEqual(self.labels(), [])
        for line, call in ((8, "repeat"), (8, "grow"), (9, "None"), (10, "Some"),
                           (11, "None"), (12, "None"), (14, "pick"), (15, "None")):
            self.assertIn(f"{call}[T]", self.hover(at(source, line, call)))
        self.assertIn("None[bool]", self.hover(at(source, 14, "None")))
        self.stop()

    def test_operator_chains_take_context_but_comparison_results_do_not(self):
        self.start(native=COMPILER.is_file())
        source = """fn make[T]() -> T { panic("unused"); }
fn take[T](a: T, b: T) -> T { return a; }
fn f() {
    let a = """ + "make() + " * 40 + """1;
    let b = take(make() + make(), 1);
    let c = -make() == 0;
    let d: u64 = ~(make() | make()) << make();
    let e: f64 = make() * -make() + make() / make();
    let f = !make() && make();
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": i64", ": i64", ": bool", ": bool"])
        for line, kind in enumerate(("i64", "i64", "i64", "u64", "f64", "bool"), 3):
            row = source.splitlines()[line]
            for column in {row.index("make"), row.rindex("make")}:
                self.assertIn(f"make[{kind}]", self.hover(pos(line, column)))
        invalid = source[:source.index("    let a")] + """    let x = make() + make();
    let y: bool = make() == make();
    let z = !(make() < make());
}"""
        self.change(2, {"text": invalid})
        self.assertEqual(self.labels(), [])
        for line in (3, 4, 5):
            self.assertIn("make[T]", self.hover(at(invalid, line, "make")))
        self.stop()

    def test_integer_peers_resolve_nested_calls_without_using_a_fold_step(self):
        self.start(native=COMPILER.is_file())
        source = """pure fn word[T]() -> T { return 0u64; }
pure fn identity[T](x: T) -> T { return x; }
fn f() {
    let a = checked_add(identity(word()), identity(1u64));
    let b = sub_fits(identity(word()), checked_sub(1u64, word()));
    let c = identity(word()) + identity(1u64);
    let d = fold_left(i in 0..3, s = identity(word()), s + word()) == identity(1u64);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": u64", ": bool", ": u64", ": bool", ": i64", ": u64"])
        for line in (3, 4, 5, 6):
            self.assertIn("word[u64]", self.hover(at(source, line, "word")))
        self.stop()

    def test_binary_contexts_drive_signatures_fields_and_quick_fixes(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        self.uri = main.as_uri()
        declarations = """struct Box[T] { value: T }
enum E[T] { data::None, Some(T), Other(Box[T]) }
fn data::select[T](x: T, y: T) {}
fn wrong::select(x: i64, y: bool) {}"""
        dep.write_text(declarations)
        self.start(initialize=False, native=COMPILER.is_file())
        self.initialize(capabilities={"textDocument": {"codeAction": {"codeActionLiteralSupport": {}}}})
        source = """use data::None;
fn make[T]() -> T { return 1; }
fn f(m: E[i64]) {
    let a = m == None();
    let b = (None()) != m;
    let c = None() == Some(1);
    let d = true && make() == 0;
    let e = Box(1) == Box(2);
    let f = Box(m == if true { None() } else { Some(2) }).value;
    let g = (match m { else => { None() } }) != m;
    let h = make() + make() * 2;
    select(m == None(), true);
}"""
        self.open(source)
        self.diagnostics()
        self.assertEqual(self.labels(), [": bool"] * 7 + [": i64"])
        for line in (3, 4, 5, 8, 9):
            self.assertEqual(self.hover(at(source, line, "None")), "data::None[i64]() -> E[i64]")
        self.assertEqual(self.hover(at(source, 6, "make")), "fn make[i64]() -> i64")
        self.assertEqual(self.hover(at(source, 8, "Box")), "struct Box[bool](value: bool)")
        field = at(source, 8, "value")
        self.assertEqual([x["detail"] for x in self.feature("completion", field)], ["value: bool"])
        point = at(source, 11, "select")
        fixes = self.feature("codeAction", range={"start": point, "end": point}, context={"diagnostics": []})
        self.assertEqual([a["title"] for a in fixes], ["Import data::select", "Replace with data::select"])
        edit, = fixes[1]["edit"]["changes"][self.uri]
        self.change(2, {"range": edit["range"], "text": edit["newText"]})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.open(declarations.replace("Other(Box[T])", "Other(Box[vecf])"), dep.as_uri())
        self.assertEqual(self.labels(), [": bool", ": bool", ": i64"])
        self.assertEqual(self.feature("completion", field), [])
        self.stop()

    def test_equality_checks_reachable_layouts_and_terminates_on_cycles(self):
        self.start()
        source = """struct Box[T] { value: T }
struct Tag[T] {}
enum Chain[T] { End, Next(Box[Chain[T]]) }
enum E[T] { Ok, Err(Box[T]) }
struct Growing[T] { next: Growing[Box[T]] }
fn check(c: Chain[i64], g: Growing[str], e: E[buf], deep: D0) {
    let cycle = c == c;
    let growing = g != g;
    let mutable = e == e;
    let mixed = Box(1) == Box(false);
    let unknown = Ok() == Ok();
    let nested = Box(Box(1)) == Box(Box(2));
    let phantom = Tag[vec]() != Tag[vec]();
    let diamond = deep == deep;
    let different = Tag[vec]() == Tag[bool]();
}
"""
        layers = "".join(f"struct D{i} {{ l: D{i + 1}, r: D{i + 1} }}\n" for i in range(1100))
        self.open(source + layers + "struct D1100 { value: str }")
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(16, 0)})
        self.assertEqual([(h["position"]["line"], h["label"]) for h in hints],
                         [(11, ": bool"), (12, ": bool"), (13, ": bool")])
        self.stop()

    def test_nested_calls_stop_at_the_specialized_name_limit(self):
        self.start()
        nested = "twice(" * 32 + "1" + ")" * 32
        downward = "first(" * 32 + "make()" + ")" * 32
        self.open("""struct Pair[A, B] { left: A, right: B }
fn twice[T](x: T) -> Pair[T, T] { return Pair(x, x); }
fn first[T](x: Pair[T, T]) -> T { return x.left; }
fn make[T]() -> T { return 1; }
fn use() {
    let value = twice(twice(1)).left.right;
    let oversized = """ + nested + """;
    let y: i64 = """ + downward + """;
}""")
        self.assertEqual(self.labels(), [": i64"])
        self.assertEqual(self.hover(pos(7, len("    let y: i64 = ") + downward.index("make"))), "fn make[T]() -> T")
        self.stop()

    def test_type_parameter_rename_is_local_and_does_not_capture_indices(self):
        self.start(native=COMPILER.is_file())
        lines = [
            "struct Pair[T, U] { x: T, y: U }",
            "enum Tag[T] { Wrapped(Pair[T, i64]) }",
            "fn id[T](value: T) -> T { return value; }",
            "fn wrap[T, U](x: T, xs: vec, T: i64, other: U) -> Tag[T] {",
            "    let n = xs[T];",
            "    let p: Pair[T, i64] = Pair[T, i64](id[T](x), n);",
            "    return Wrapped[T](p);",
            "}",
            "fn use() { let tag = wrap[str, bool](\"a\", vec(1), 0, true); }",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": i64", ": Tag[str]"])
        point = pos(5, lines[5].rindex("T"))
        self.assertEqual(self.feature("definition", point)["range"], span(3, 8, 9))
        self.assertEqual(self.feature("prepareRename", point)["placeholder"], "T")
        edits = self.feature("rename", point, newName="Element")["changes"][self.uri]
        rewritten = lines.copy()
        for edit in reversed(edits):
            start, end = edit["range"]["start"], edit["range"]["end"]
            i = start["line"]
            rewritten[i] = rewritten[i][:start["character"]] + edit["newText"] + rewritten[i][end["character"]:]
        self.assertEqual(rewritten[3:7], [
            "fn wrap[Element, U](x: Element, xs: vec, T: i64, other: U) -> Tag[Element] {",
            "    let n = xs[T];",
            "    let p: Pair[Element, i64] = Pair[Element, i64](id[Element](x), n);",
            "    return Wrapped[Element](p);",
        ])
        self.assertEqual(rewritten[:3] + rewritten[7:], lines[:3] + lines[7:])
        for bad in ("U", "pkg::T"):
            self.feature("rename", point, newName=bad, error=-32602)
        for line in (0, 1, 2):
            formal = pos(line, lines[line].index("[") + 1)
            refs = self.feature("references", formal, context={"includeDeclaration": False})
            self.assertEqual([ref["range"]["start"]["line"] for ref in refs], [line] * (2 if line == 2 else 1))
        payload = self.feature("completion", pos(1, lines[1].index("Pair")))
        self.assertIn("T", {item["label"] for item in payload})
        subscript = pos(4, lines[4].index("T"))
        self.assertEqual(self.feature("definition", subscript)["range"], span(3, 29, 30))
        self.assertIsNone(self.feature("signatureHelp", subscript))
        self.assertEqual(self.hover(subscript), "T: i64")
        kinds = {item["label"]: item["kind"] for item in self.feature("completion", point)}
        self.assertEqual((kinds["T"], kinds["U"]), (25, 25))
        self.assertNotIn("xs", kinds)
        self.assertNotIn("T", {item["label"] for item in self.feature("completion", pos(8, 26))})
        self.stop()

    def test_generic_type_and_its_argument_can_share_a_name(self):
        self.start(native=COMPILER.is_file())
        header = "fn wrap[Pair](x: Pair) -> Pair[Pair, i64]"
        self.open("struct Pair[A, B] { left: A, right: B }\n" + header + """
    ensures result.right == 0;
{ return Pair[Pair, i64](x, 0); }
fn use() {
    let p = wrap[str]("value");
    let first = p.left;
}""")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        outer = pos(1, header.index("Pair["))
        inner = pos(1, header.rindex("Pair"))
        self.assertEqual(self.feature("definition", outer)["range"], span(0, 7, 11))
        self.assertEqual(self.feature("definition", inner)["range"], span(1, 8, 12))
        self.assertEqual(self.hover(pos(2, 20)), "right: i64")
        edits = self.feature("rename", inner, newName="Value")["changes"][self.uri]
        self.assertEqual([e["range"]["start"]["line"] for e in edits], [1, 1, 1, 3])
        self.assertEqual(self.labels(), [": Pair[str, i64]", ": str"])
        self.stop()

    def test_nested_result_fields_and_incomplete_signature(self):
        self.start()
        start = """struct Pair[A, B] { left: A, right: B }
struct Box[T] { value: T }
fn box[T](a: T, b: bool) -> Box[T] { return Box[T](a); }
fn f[Item](x: Item) {
    let p = Pair[Item, bool](x, true);
    let v = box[Pair[Item, bool]](p, false).value.left;
    let inferred = box(p, false);
    let extra = box[Item, bool](x, true);
    let wrong = box[bool](x, true);
    let missingType = box[Pair](p, true);
"""
        partial = "    let next = box[Pair[Item, bool]](Pair[Item, bool](x, false), "
        self.open(start + partial)
        self.assertEqual(self.labels(), [": Pair[Item, bool]", ": Item", ": Box[Pair[Item, bool]]"])
        signature = self.feature("signatureHelp", pos(10, len(partial)))
        self.assertEqual(signature["activeParameter"], 1)
        self.assertEqual(signature["signatures"][0]["label"],
                         "fn box[Pair[Item, bool]](a: Pair[Item, bool], b: bool) -> Box[Pair[Item, bool]]")
        partial = "    let next = box[Pair[Box[Item], "
        self.change(2, {"text": start + partial})
        cursor = pos(10, len(partial))
        signature = self.feature("signatureHelp", cursor)
        self.assertEqual(signature["activeParameter"], 1)
        self.assertEqual(signature["signatures"][0]["parameters"][1]["label"], "B")
        self.assertIn("Item", {item["label"] for item in self.feature("completion", cursor)})
        self.assertEqual(self.feature("definition", pos(10, partial.index("Item")))["range"],
                         span(3, 5, 9))
        self.stop()

    def test_match_payloads_follow_the_scrutinee_and_preserve_nested_arguments(self):
        self.start(native=COMPILER.is_file())
        branch = "        Both(p, n) => { let name = p.left; let size = n; }"
        self.open("""struct Pair[A, B] { left: A, right: B }
enum Choice[A, B] { Both(Pair[B, A], A), Empty }
fn use() {
    match Both[i64, str](Pair[str, i64]("x", 1), 2) {
""" + branch + """
        Empty => {}
    }
}""")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": Pair[str, i64]", ": i64", ": str", ": i64"])
        hint = self.feature("signatureHelp", pos(4, branch.index("n)")))
        self.assertEqual(hint["activeParameter"], 1)
        self.assertEqual(hint["signatures"][0]["label"], "Both(Pair[str, i64], i64) -> Choice[i64, str]")
        self.assertEqual(hint["signatures"][0]["parameters"], [{"label": "Pair[str, i64]"}, {"label": "i64"}])
        self.stop()

    def test_old_fields_require_a_flat_record_with_an_array(self):
        self.start(native=COMPILER.is_file())
        source = """struct State[T] { data: T, count: i64 }
fn update(s: State[vec]) modifies s;
    ensures old(s).count == s.count;
    ensures old(s).data[0] == s.data[0];
{}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertIn("flat struct", self.hover(pos(2, 13)))
        self.assertEqual(self.hover(pos(3, 20)), "data: vec")
        self.assertEqual(self.feature("definition", pos(2, 20))["range"], span(0, 27, 32))
        old = source.replace("State[vec]", "State[State[vec]]")
        self.change(2, {"text": old})
        self.assertEqual(self.feature("completion", pos(2, 19)), [])
        self.change(3, {"text": source.replace("State[vec]", "State[i64]")})
        self.assertIsNone(self.feature("definition", pos(2, 20)))
        self.stop()
