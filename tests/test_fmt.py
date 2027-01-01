import io
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path

from gordon.fmt import format_source, main
from gordon.lex import tokens


class LexerTests(unittest.TestCase):
    def test_range_and_pattern_tokens_do_not_split_fields_or_literals(self):
        source = 'for i in 0..p.hi { match v { X=>{print("a..b");} } } // =>'
        stream = tokens(source)
        self.assertEqual([t.text for t in stream if t.kind == "symbol"],
                         ["..", ".", "{", "{", "=>", "{", "(", ")", ";", "}", "}", "}"])
        self.assertEqual([t.text for t in stream if t.kind == "name"],
                         ["for", "i", "in", "p", "hi", "match", "v", "X", "print"])
        self.assertEqual([t.text for t in tokens(". . = >")], [".", ".", "=", ">"])

    def test_exact_spelling_and_character_offsets(self):
        text = r'''print("🪐 // \"}"); // 注释  ''' + "\r\n" + r"""_n2=0xA_B>>'\x02';"""
        stream = tokens(text)
        self.assertEqual(
            [(t.kind, t.text) for t in stream if t.kind != "symbol"],
            [
                ("name", "print"), ("string", r'''"🪐 // \"}"'''),
                ("comment", "// 注释  "), ("name", "_n2"),
                ("number", "0xA_B"), ("char", r"'\x02'"),
            ],
        )
        for token in stream:
            self.assertEqual(text[token.start:token.end], token.text)
        self.assertEqual(stream[-5].start, text.index("="))
        self.assertEqual(stream[-3].text, ">>")
        self.assertEqual(stream[-1].end, len(text))

    def test_literal_limits_preserve_magnitudes_and_recover_whole_tokens(self):
        for word in ("-0009_223_372_036_854_775_808", "0x0_ffff_ffff_ffff_ffff",
                     "1.7976931348623158e308", "1e-900", "9" * 308 + ".0", "0" * 5000 + "1"):
            with self.subTest(word=word[:32]):
                self.assertIn(word, format_source(f"println({word});"))
        for word in ("9223372036854775809", "0x10000000000000000", "1e+3_09"):
            with self.subTest(word=word):
                stream = tokens(word + "+2", recover_numbers=True)
                self.assertEqual([(t.kind, t.text) for t in stream],
                                 [("invalid_number", word), ("symbol", "+"), ("number", "2")])

    def test_reject_invalid_tokens_with_byte_columns(self):
        with self.assertRaisesRegex(ValueError, r"^2:8: error:"):
            tokens('// first\r\n"🪐" @')
        for text in ("'é'", "''", "'ab'", "'x", '"unterminated', '"a\nb"',
                     r'"\q"', r"'\xF'", r'"\x0z"', "0x", "0xG", "1a", "1__0", "2_", "é"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                tokens(text)


class FormatTests(unittest.TestCase):
    def test_file_imports_keep_order_comments_and_contextual_names(self):
        source = """// file
use // namespace
geo::math::Point // target
as// alias
Spot // local name
;use math::as as as;// conversion
// Another function.
use math::use; // call
const N:i64=1;fn f(p:Spot){use(as(N));}"""
        self.assert_format(source.replace("\n", "\r\n"), """// file
use  // namespace
geo::math::Point  // target
as  // alias
Spot  // local name
;
use math::as as as;  // conversion
// Another function.
use math::use;  // call

const N: i64 = 1;

fn f(p: Spot) {
    use(as(N));
}
""")
        self.assert_format("use  math::Point  ;use math::clamp   as cap;fn use(){as();}fn as(){}",
                           """use math::Point;
use math::clamp as cap;

fn use() {
    as();
}

fn as() {}
""")

    def test_nested_paths_are_kept_distinct_from_type_annotations(self):
        self.assert_format("fn io::new(x:net::Packet){net::log(x.id);}",
                           "fn io::new(x: net::Packet) {\n    net::log(x.id);\n}\n")

    def test_generic_calls_nested_types_and_subscripts(self):
        source = """struct data::Pair [ A,B ]{left:A,right:B}enum Maybe[T]{Some(T),None}
        fn choose [ T ] (flag:bool,a:T,b:T)->T{if flag{return a;}return b;}
        fn read(flag:bool,a:vec,i:i64)->i64{
        let p=data::Pair [i64,str] (a [ i ],"x");
        let m:Maybe[data::Pair[i64,str]]=Some[data::Pair[i64,str]](p);
        let empty=None [data::Pair[i64,str]] ();
        match choose [Maybe [data::Pair [i64,str]]] (flag,m,empty){
        Some(v)=>{return v.left;}None=>{return a [choose [i64] (flag,i,0)];}}}"""
        self.assert_format(source, """struct data::Pair[A, B] { left: A, right: B }

enum Maybe[T] { Some(T), None }

fn choose[T](flag: bool, a: T, b: T) -> T {
    if flag {
        return a;
    }
    return b;
}

fn read(flag: bool, a: vec, i: i64) -> i64 {
    let p = data::Pair[i64, str](a[i], "x");
    let m: Maybe[data::Pair[i64, str]] = Some[data::Pair[i64, str]](p);
    let empty = None[data::Pair[i64, str]]();
    match choose[Maybe[data::Pair[i64, str]]](flag, m, empty) {
        Some(v) => {
            return v.left;
        }
        None => {
            return a[choose[i64](flag, i, 0)];
        }
    }
}
""")

    def test_generic_signature_width_and_commented_type_arguments(self):
        source = """fn api::pick[K,V](flag:bool,first:Maybe[Pair[K,V]],second:Maybe[Pair[K,V]])->Maybe[Pair[K,V]]{
        return choose[ // nested
        Maybe[Pair[K,V]] ](flag,first,second);}"""
        self.assert_format(source, """fn api::pick[K, V](
    flag: bool,
    first: Maybe[Pair[K, V]],
    second: Maybe[Pair[K, V]]
) -> Maybe[Pair[K, V]] {
    return choose[  // nested
        Maybe[Pair[K, V]]
    ](flag, first, second);
}
""")

    def assert_format(self, text, expected):
        actual = format_source(text)
        self.assertEqual(actual, expected)
        self.assertEqual(format_source(actual), actual)
        self.assertEqual([(t.kind, t.text) for t in tokens(actual)],
                         [(t.kind, t.text) for t in tokens(text)])

    def test_nested_contracts_and_operator_context(self):
        source = """struct Pair{x:i64,y:i64}fn f(p:Pair,n:i64)->i64
        requires n>=0;ensures result>=-1&&result<=n;{var i:i64=0;
        while i<n invariant i>=0;decreases n-i;
        {if !(p.x==i||p.y==-i){i=i+1;continue;}else if i==3{break;}
        else{return(i- -1)%n;}}return -1;}"""
        self.assert_format(source, """struct Pair { x: i64, y: i64 }

fn f(p: Pair, n: i64) -> i64
    requires n >= 0;
    ensures result >= -1 && result <= n;
{
    var i: i64 = 0;
    while i < n
        invariant i >= 0;
        decreases n - i;
    {
        if !(p.x == i || p.y == -i) {
            i = i + 1;
            continue;
        } else if i == 3 {
            break;
        } else {
            return (i - -1) % n;
        }
    }
    return -1;
}
""")

    def test_enum_match_and_range_bounds(self):
        source = """const ZERO:i64=0;enum Reply{Missing,Count(i64),Message(str,i64),}
        fn show(r:Reply){match(r){Missing=>{},Count(n)=>{for i in -2 .. (n+1){println(i);}},// count
        Message(s,k)=>{print(s);println(k);}}}"""
        self.assert_format(source, """const ZERO: i64 = 0;

enum Reply { Missing, Count(i64), Message(str, i64), }

fn show(r: Reply) {
    match (r) {
        Missing => {},
        Count(n) => {
            for i in -2..(n + 1) {
                println(i);
            }
        },  // count
        Message(s, k) => {
            print(s);
            println(k);
        }
    }
}
""")

    def test_match_fallback_has_its_own_line_while_conditional_else_stays_attached(self):
        source = "fn f(x:E)->i64{match x{A=>{if true{}else{}}else=>{}}return match x{A=>{1}else=>{2}};}"
        output = format_source(source)
        self.assertEqual(output.count("\n        else => "), 2)
        self.assertIn("if true {} else {}", output)
        self.assertEqual(format_source(output), output)

    def test_multiline_enum_and_match_without_commas(self):
        source = """enum Action{Pass,// skip
        Send(str,i64)}fn run(p:Pair){for j in p.x .. -p.y{
        match choose(j){Pass()=>{continue;}Send(s,n)=>{println(s);}}}}"""
        self.assert_format(source, """enum Action {
    Pass,  // skip
    Send(str, i64)
}

fn run(p: Pair) {
    for j in p.x..-p.y {
        match choose(j) {
            Pass() => {
                continue;
            }
            Send(s, n) => {
                println(s);
            }
        }
    }
}
""")

    def test_match_values_keep_postfixes_and_statement_blocks_distinct(self):
        source = """fn read(ok:bool,a:Maybe[Box],b:Maybe[Box],fallback:Box)->i64{
let first=match if ok{a}else{b}{Some(v)=>{v}None=>{fallback}}.values[0];
match a{Some(x)=>{return match b{Some(y)=>{y.values[0]}None=>{first}};}None=>{return first;}}}"""
        self.assert_format(source, """fn read(ok: bool, a: Maybe[Box], b: Maybe[Box], fallback: Box) -> i64 {
    let first = match if ok { a } else { b } {
        Some(v) => { v }
        None => { fallback }
    }.values[0];
    match a {
        Some(x) => {
            return match b {
                Some(y) => { y.values[0] }
                None => { first }
            };
        }
        None => {
            return first;
        }
    }
}
""")

    def test_nested_match_values_in_quantifiers_and_if_arms(self):
        source = """pure fn safe(m:Maybe[Maybe[i64]],n:i64)->bool{
return forall(i in 0..n,match m{Some(inner)=>{match inner{
Some(v)=>{// test bound
i<v}None=>{false}}},None=>{true},});}
fn scale(v:Maybe[i64],flag:bool)->i64{
return if match v{Some(n)=>{n>0}None=>{flag}}{match v{Some(m)=>{m}None=>{1}}}else{0};}"""
        self.assert_format(source, """pure fn safe(m: Maybe[Maybe[i64]], n: i64) -> bool {
    return forall(
        i in 0..n,
        match m {
            Some(inner) => {
                match inner {
                    Some(v) => {  // test bound
                        i < v
                    }
                    None => { false }
                }
            },
            None => { true },
        }
    );
}

fn scale(v: Maybe[i64], flag: bool) -> i64 {
    return if match v {
        Some(n) => { n > 0 }
        None => { flag }
    } {
        match v {
            Some(m) => { m }
            None => { 1 }
        }
    } else {
        0
    };
}
""")

    def test_match_arm_width_includes_optional_comma_and_preserves_index(self):
        text = "x" * 78
        source = ('fn byte(m:Maybe[Flag])->i64{return match match m{Some(v)=>{v}None=>{Head()}}'
                  f'{{Head=>{{"{text}"}},Tail=>{{"{text}"}}}}[0];}}')
        self.assert_format(source, f'''fn byte(m: Maybe[Flag]) -> i64 {{
    return match match m {{
        Some(v) => {{ v }}
        None => {{ Head() }}
    }} {{
        Head => {{
            "{text}"
        }},
        Tail => {{ "{text}" }}
    }}[0];
}}
''')

    def test_comments_literals_and_empty_blocks(self):
        source = r'''/// 说明
fn f(){// {
  println ( " // } \\ \" \n\x2f " );// 你好
  // ; }
  arena{let a=buf(2); a [0]= '\'';a[1]=~(0xF_F<<1)&255;}
  if true{}else{}
}''' + " // tail  "
        self.assert_format(source.replace("\n", "\r\n"), r'''/// 说明
fn f() {  // {
    println(" // } \\ \" \n\x2f ");  // 你好
    // ; }
    arena {
        let a = buf(2);
        a[0] = '\'';
        a[1] = ~(0xF_F << 1) & 255;
    }
    if true {} else {}
}''' + "  // tail  \n")

    def test_width_breaks_and_argument_comments(self):
        arg = "parameter_" + "x" * 65
        self.assert_format(f"fn demo(){{let item=choose({arg},-2,other());}}", f"""fn demo() {{
    let item = choose(
        {arg},
        -2,
        other()
    );
}}
""")
        self.assert_format("fn demo(){choose(foo(1,2), // a\n-2);}", """fn demo() {
    choose(
        foo(1, 2),  // a
        -2
    );
}
""")

    def test_blank_lines_and_detached_docs(self):
        self.assert_format("\t\n ", "")
        self.assert_format("\n/// detached\n\n\nfn f(){a();\n\n\n b();}\n\n",
                           "/// detached\n\nfn f() {\n    a();\n\n    b();\n}\n")

    def test_unbalanced_delimiters_are_not_repaired(self):
        for source in ("fn a( { }", "([)]", "fn x() }"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                format_source(source)


class FormatCommandTests(unittest.TestCase):
    def command(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_stdin_and_check_are_distinct(self):
        def invoke(source, *args):
            return subprocess.run([sys.executable, "-m", "gordon.fmt", *args],
                                  input=source, capture_output=True)

        source = b"fn main(){return;}"
        result = invoke(source, "-")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"fn main() {\n    return;\n}\n")
        self.assertEqual(invoke(result.stdout, "--stdin", "--check").returncode, 0)
        self.assertEqual(invoke(result.stdout.replace(b"\n", b"\r\n"), "--check", "-").returncode, 1)
        self.assertEqual(invoke(source, "--check", "-").stdout, b"<stdin>\n")
        invalid = invoke(b"// \xff", "-")
        self.assertEqual(invalid.returncode, 1)
        self.assertIn(b"<stdin>:1:4: error: invalid UTF-8", invalid.stderr)
        self.assertEqual(invoke(source, "-", "other.gd").returncode, 2)

    def test_preflight_all_files_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "one.gd"
            second = Path(tmp) / "two.gd"
            first.write_bytes(b"fn one(){}")
            first.chmod(0o640)
            for literal in (b'"bad', b"9_223_372_036_854_775_809", b"0x1_0000_0000_0000_0000",
                            b"1.7976931348623159e308", b"9" * 309 + b".0", b"9" * 5000):
                with self.subTest(literal=literal[:32]):
                    original = b"fn two(){println(\n" + literal + b");}"
                    second.write_bytes(original)
                    status, output, errors = self.command(str(first), str(second))
                    self.assertEqual((status, output), (1, ""))
                    self.assertIn("two.gd:2:1: error:", errors)
                    self.assertEqual(first.read_bytes(), b"fn one(){}")
                    self.assertEqual(second.read_bytes(), original)
            self.assertEqual(self.command(str(first)), (0, "", ""))
            self.assertEqual(first.read_bytes(), b"fn one() {}\n")
            self.assertEqual(first.stat().st_mode & 0o777, 0o640)

    def test_package_scope_and_check(self):
        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            Path("gordon.toml").write_text('[package]\nname="app"\nversion="0.1.0"\n'
                                           '[dependencies]\nlib={path="lib"}\n')
            files = ["src/main.gd", "src/nested/a.gd", "tests/test.gd", "benches/bench.gd"]
            for name in files + ["lib/src/lib.gd"]:
                path = Path(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fn x(){}")
            status, output, errors = self.command("--check")
            self.assertEqual((status, errors), (1, ""))
            self.assertCountEqual(output.splitlines(), [str(Path(p).resolve()) for p in files])
            self.assertTrue(all(Path(p).read_bytes() == b"fn x(){}" for p in files))
            self.assertEqual(self.command(".", files[0]), (0, "", ""))
            self.assertEqual(self.command("--check"), (0, "", ""))
            self.assertEqual(Path("lib/src/lib.gd").read_bytes(), b"fn x(){}")
            self.assertFalse(Path("gordon.lock").exists())
