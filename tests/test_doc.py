import io
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from gordon import doc
from gordon.fmt import format_source


class DocumentationTests(unittest.TestCase):
    def test_imports_expand_in_public_declarations_but_not_fields_or_prose(self):
        source = '''/// Import note.
use // namespace
geo::math::Point;
use util::Box as Cell; use math::max as // predicate
cap;
use math::N; // limit
/// Store a Point.
struct Entry {
    /// Wrapped Point.
    Point // label
    : Cell[Point],
    cap: i64
}
enum Reply { Ok(Cell[Point]), Missing }
fn find(e: Entry) -> Point
    requires cap[i64](e. // field
        cap, N) >= N;
{ return e.Point.value; }
const K: i64 = N + 2;
var data: buf = buf(N);
const TEXT: str = "Point cap N";
'''
        sections = doc.sections(source)
        self.assertEqual(sections, doc.sections(format_source(source)))
        entry, reply, find, constant, variable, text = sections
        self.assertNotIn("Import note", entry)
        self.assertIn("Store a Point.", entry)
        self.assertIn("struct Entry { Point: util::Box[geo::math::Point], cap: i64 }", entry)
        self.assertIn("- `Point` — Wrapped Point.", entry)
        self.assertIn("enum Reply { Ok(util::Box[geo::math::Point]), Missing }", reply)
        self.assertIn("fn find(e: Entry) -> geo::math::Point\n"
                      "    requires math::max[i64](e.cap, math::N) >= math::N;", find)
        self.assertIn("const K: i64 = math::N + 2;", constant)
        self.assertIn("var data: buf = buf(math::N);", variable)
        self.assertIn('const TEXT: str = "Point cap N";', text)

    def test_import_aliases_are_file_local_and_contextual(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            Path("a.gd").write_text("use metric::Point; fn use(p: Point) -> Point {return p;}")
            Path("b.gd").write_text("use screen::Pixel as Point; fn as(p: Point) -> Point {return p;}")
            status, output, errors = self.command("a.gd", "b.gd")
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("fn use(p: metric::Point) -> metric::Point", output)
        self.assertIn("fn as(p: screen::Pixel) -> screen::Pixel", output)
        self.assertEqual(doc.sections("use math::use; // no public declarations"), [])

    def test_generic_member_docs_skip_nested_type_arguments(self):
        source = """struct Entry[K,V] {
    /// Stored pair.
    pair:data::Pair[K,
        /// Type argument note.
        V],
    /// Fallback.
    other:Maybe[V]
}
enum Maybe[T] {
    /// A value.
    Some(T),
    /// No value.
    None
}
"""
        sections = doc.sections(source)
        self.assertEqual(sections, doc.sections(format_source(source)))
        self.assertEqual(sections, ["""## `Entry`

```gordon
struct Entry[K, V] { pair: data::Pair[K, V], other: Maybe[V] }
```

- `pair` — Stored pair.
- `other` — Fallback.""", """## `Maybe`

```gordon
enum Maybe[T] { Some(T), None }
```

- `Some` — A value.
- `None` — No value."""])

    def test_multiline_generic_signature_across_files(self):
        source = """/// Wrap a pair.
fn api::wrap[
    K, // key
    V
](
    pair: data::Pair[K, V],
    fallback: data::Maybe[data::Pair[K, V]],
    keep: bool
) -> data::Maybe[data::Pair[K, V]]
requires keep;
{
    if keep { return data::Some[data::Pair[K,V]](pair); }
    return fallback;
}
"""
        types = """struct data::Pair[K,V]{left:K,right:V}
enum data::Maybe[T]{data::Some(T),data::None}"""
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            Path("api.gd").write_text(source)
            Path("types.gd").write_text(types)
            status, output, errors = self.command("api.gd", "types.gd")
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(output, """# Gordon API

## `api::wrap`

Wrap a pair.

```gordon
fn api::wrap[K, V](
    pair: data::Pair[K, V],
    fallback: data::Maybe[data::Pair[K, V]],
    keep: bool
) -> data::Maybe[data::Pair[K, V]]
    requires keep;
```

## `data::Pair`

```gordon
struct data::Pair[K, V] { left: K, right: V }
```

## `data::Maybe`

```gordon
enum data::Maybe[T] { data::Some(T), data::None }
```
""")

    def test_enum_variant_docs_exclude_payload_types_and_match_arms(self):
        source = """/// The result.
enum Reply {
    /// No value.
    Missing,
    /// Text and count.
    Message(str,
        /// Payload note.
        i64),
}
fn show(reply:Reply){match reply{
    /// Implementation detail.
    Missing=>{}
    Message(s,n)=>{for i in 0..n{println(s);}},
}}
"""
        sections = doc.sections(source)
        self.assertEqual(sections, doc.sections(format_source(source)))
        self.assertEqual(sections, ["""## `Reply`

The result.

```gordon
enum Reply { Missing, Message(str, i64), }
```

- `Missing` — No value.
- `Message` — Text and count.""", """## `show`

```gordon
fn show(reply: Reply)
```"""])

    def test_match_contracts_keep_patterns_and_end_before_the_body(self):
        source = """use data::Maybe as Opt; use data::Point;
use data::Some as Hit; use data::None as Miss;
use limits::max as x;
/// Read the x coordinate.
fn read(v:Opt[Point],fallback:Point)->i64
requires match v{Hit(p)=>{p.x<x}Miss=>{true}};
ensures result==match v{
    /// Internal note.
    Hit(p) // pattern
    =>{p},Miss()=>{fallback},}.x;
{return match v{Hit(item)=>{item.x}Miss=>{fallback.x}};}
/// Check the limit.
pure fn valid(v:Opt[Point])->bool{return match v{Hit(item)=>{item.x<x}Miss=>{true}};}
"""
        sections = doc.sections(source)
        self.assertEqual(sections, doc.sections(format_source(source)))
        self.assertEqual(sections, ["""## `read`

Read the x coordinate.

```gordon
fn read(v: data::Maybe[data::Point], fallback: data::Point) -> i64
    requires match v {
        data::Some(p) => { p.x < limits::max }
        data::None => { true }
    };
    ensures result == match v {
        data::Some(p) => { p },
        data::None() => { fallback },
    }.x;
```""", """## `valid`

Check the limit.

```gordon
pure fn valid(v: data::Maybe[data::Point]) -> bool
```"""])

    def test_signatures_and_contracts_exclude_function_bodies(self):
        source = '''/// Take the larger of `a` and `b`.
///
/// Preserves **nonnegative** inputs.
fn larger(a:i64, b:i64)->i64
requires a>=0; // internal
ensures result>=a&&result>=b;{
    /// Local note.
    if a>b{println("} fn fake() {");return a;}
    return b;
}
var count:i64=0;
const TEXT:str="// ; { }";
'''
        sections = doc.sections(source)
        self.assertEqual(len(sections), 3)
        self.assertEqual(sections[0], """## `larger`

Take the larger of `a` and `b`.

Preserves **nonnegative** inputs.

```gordon
fn larger(a: i64, b: i64) -> i64
    requires a >= 0;
    ensures result >= a && result >= b;
```""")
        self.assertIn("var count: i64 = 0;", sections[1])
        self.assertIn('const TEXT: str = "// ; { }";', sections[2])

    def test_attachment_rules_survive_formatting(self):
        source = """/// Detached.

fn one(){} /// Trailing.
/// Struct docs.
struct Point {
    /// Vertical coordinate.
    /// In pixels.
    y:i64,
    /// Ignore this text.
    // Ordinary comment.
    x:i64
}
/// Last.
fn two(){}""".replace("\n", "\r\n")
        sections = doc.sections(source)
        self.assertEqual(sections, doc.sections(format_source(source)))
        self.assertIn("Struct docs.", sections[1])
        self.assertIn("struct Point { y: i64, x: i64 }", sections[1])
        self.assertIn("- `y` — Vertical coordinate.\n  In pixels.", sections[1])
        self.assertIn("Last.", sections[2])
        for excluded in ("Detached", "Trailing", "Ignore", "Ordinary"):
            self.assertNotIn(excluded, "".join(sections))

    def command(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            status = doc.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_package_output_order_scope_and_stdin(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            Path("gordon.toml").write_text('[package]\nname="api"\nversion="0.1.0"\n'
                                           '[dependencies]\nlib={path="lib"}\n')
            Path("src").mkdir()
            Path("tests").mkdir()
            Path("src/lib.gd").write_text("/// 文档\nfn last(){}", encoding="utf-8")
            Path("src/a.gd").write_text("fn first(){}")
            Path("tests/other.gd").write_text("fn test_one(){}")
            self.assertEqual(self.command("-o", "api.md"), (0, "", ""))
            output = Path("api.md").read_text("utf-8")
            self.assertIn("文档", output)
            self.assertLess(output.index("first"), output.index("last"))
            self.assertNotIn("test_one", output)
            self.assertFalse(Path("gordon.lock").exists())
            self.assertEqual(self.command(".", "src/a.gd"), (0, output, ""))
            self.assertEqual(self.command("-", stdin="fn first(){}\n/// 文档\nfn last(){}"),
                             (0, output, ""))

    def test_errors_preserve_existing_output_and_input(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            source = Path("lib.gd")
            output = Path("api.md")
            output.write_bytes(b"previous")
            for text in ("fn x()", "fn x() {", "var a:i64=0", "fn () {}", "unknown",
                         "use Point;", "use a::Point as ;", "use a::Point fn f() {}",
                         "fn f() {} use a::Point;", "use a::Point; use b::Pixel as Point;"):
                with self.subTest(text=text):
                    source.write_text(text)
                    status, stdout, stderr = self.command("-o", "api.md", "lib.gd")
                    self.assertEqual((status, stdout), (1, ""))
                    self.assertIn("lib.gd:1:", stderr)
                    self.assertEqual(output.read_bytes(), b"previous")
            source.write_bytes(b"fn okay(){}")
            self.assertEqual(self.command("-o", "lib.gd", "lib.gd")[0], 1)
            self.assertEqual(source.read_bytes(), b"fn okay(){}")
