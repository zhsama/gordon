"""Check concrete instances as programs, proof subjects and distinct IR types."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
COMPILER = ROOT / "bin/gordonc"


class Generics(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon generic ")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.source = self.dir / "app.gd"
        self.binary = self.dir / "app"

    def invoke(self, *args, status=0):
        proc = subprocess.run(args, capture_output=True, cwd=self.dir, text=True, timeout=30)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stdout if not status else proc.stderr

    def test_generic_package_and_proof_round_trip(self):
        project = ROOT / "examples/generics"
        proof = self.dir / "trace"
        report = self.invoke(CLI, "verify", project, "--total", "--locked", "--allow-io",
                             "--emit-smt", proof, "--erase-contracts", "-o", self.binary)
        self.assertIn("verified demo::flip[str,i64]", report)
        self.assertIn("concrete instances", report)
        self.assertEqual(self.invoke(self.binary), "12 apples\nno note\n")
        self.invoke(CLI, "replay", proof, "--binary", self.binary)
        self.invoke(CLI, "verify", project, "--function", "demo::flip[str,i64]")
        instances = self.dir / "instances"
        selected = self.invoke(CLI, "verify", project, "--function", "demo::value_or",
                               "--total", "--emit-smt", instances)
        self.assertIn("concrete instances", selected)
        data = json.loads((instances / "report.json").read_bytes())
        self.assertCountEqual(data["roots"], ["demo::value_or[str]", "demo::value_or[demo::Pair[str,i64]]"])
        self.assertNotIn("demo::flip", selected)
        self.invoke(CLI, "replay", instances)

    def test_reused_instance_still_supports_contract_erasure(self):
        self.source.write_text("""
            fn keep[T](a:T)->T { return a; }
            fn size(s:str)->i64 requires s!=""; { return len(s); }
            fn main() {
                println(keep[i64](1));
                println(keep(2));
                println(size("abc"));
            }
        """ + "fn more_calls() {" + "keep(2);" * 1400 + "}")
        trace = self.dir / "trace"
        self.invoke(CLI, "verify", self.source, "--allow-io", "--erase-contracts",
                    "--emit-smt", trace, "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), "1\n2\n3\n")
        self.invoke(CLI, "replay", trace, "--source", self.source, "--binary", self.binary)

    def test_uninstantiated_and_incorrect_templates_cannot_pass_a_family_proof(self):
        template = "fn pick[T](a:T,b:T)->T ensures result==a; {return b;}\n"
        self.source.write_text(template)
        hint = self.invoke(CLI, "verify", self.source, "--function", "pick", status=1)
        self.assertIn("add a call", hint)
        self.source.write_text(template + "fn main(){pick[bool](true,true);pick[i64](2,2);}")
        error = self.invoke(CLI, "verify", self.source, "--function", "pick", status=1)
        self.assertIn("counterexample", error)

    def test_forward_declarations_distinct_types_and_one_instance_per_argument_list(self):
        lib = self.dir / "decls.gd"
        lib.write_text("""
            enum Maybe[T] { Some(T), None }
            struct Pair[A,B] { first: A, second: B }
            fn unwrap[T](v:Maybe[T], d:T)->T {
                match v { Some(p)=>{return p;} None=>{return d;} }
            }
            fn pair[T](x:T,y:T)->Maybe[Pair[T,T]] {
                return Some[Pair[T,T]](Pair[T,T](x,y));
            }
        """)
        self.source.write_text("""
            fn main(){
                let p=unwrap[Pair[i64,i64]](pair[i64](11,12),Pair[i64,i64](0,0));
                let q=unwrap[Pair[i64, i64]](pair[i64](32,34),p);
                println(p.first+q.second);
                println(unwrap[bool](None[bool](),true));
                println(unwrap[str](Some[str]("abc"),"def"));
            }
        """)
        for files in ([self.source, lib], [lib, self.source]):
            data = json.loads(self.invoke(COMPILER, "--dump-ir", "--lib", *files))
            instances = {item["name"]: item["instances"] for item in data["templates"]}
            self.assertEqual(instances, {"Maybe": 3, "Pair": 1, "unwrap": 3, "pair": 1})
            self.assertEqual(len(data["functions"]), 5)
            self.assertEqual(len(data["enums"]), 3)
            for flags in ([], ["--scalar"]):
                self.invoke(COMPILER, *files, *flags, "-o", self.binary)
                self.assertEqual(self.invoke(self.binary), "45\ntrue\nabc\n")

    def test_inference_through_nested_variants_and_contracts_shares_explicit_instances(self):
        self.source.write_text("""
            struct Pair[A,B]{left:A,right:B}
            enum Maybe[T]{Some(T),None}
            pure fn pick[T](ok:bool,a:T,b:T)->T { return if ok {a} else {b}; }
            fn pair[A,B](left:A,right:B)->Maybe[Pair[B,A]] {return Some(Pair(right,left));}
            fn unwrap[X,Y](p:Maybe[Pair[Y,X]],x:X)->X {
                match p {Some(v)=>{return v.right;} None=>{return x;}}
            }
            fn twice[T](x:T)->T ensures result==pick(true,x,x); {return pick(true,x,x);}
            fn main(){
                let left=42;
                let right="ok";
                let value=pair(left,right);
                assert(unwrap(value,0)==42);
                assert(twice(unwrap(value,1))==twice[i64](left));
                assert(pick(true,right,"fail")=="ok");
            }
        """)
        ir = json.loads(self.invoke(COMPILER, "--dump-ir", self.source))
        self.assertEqual({t["name"]: t["instances"] for t in ir["templates"]},
                         {"Pair": 1, "Maybe": 1, "pick": 2, "pair": 1, "unwrap": 1, "twice": 1})
        for flags in ([], ["--scalar"]):
            self.invoke(COMPILER, self.source, *flags, "-o", self.binary)
            self.invoke(self.binary)
        proof = self.dir / "inferred"
        report = self.invoke(CLI, "verify", self.source, "--function", "twice", "--total",
                             "--emit-smt", proof)
        self.assertIn("verified twice[i64]", report)
        self.invoke(CLI, "replay", proof, "--source", self.source)

    def test_expected_types_reach_nested_calls_assignments_and_branches(self):
        self.source.write_text("""
            use data::Fail as Err;
            enum data::Result[T,E] { Ok(T), data::Fail(E) }
            enum Maybe[T] { Some(T), None }
            struct Pair[A,B] { first:A, second:B }
            fn empty[T]() -> Maybe[T]
                ensures match result { None=>{true} Some(n)=>{false} };
            { return None(); }
            pure fn value[T](s:Maybe[T], alt:T)->T {
                return match s { None=>{alt}, Some(n)=>{n} };
            }
            fn fallback(s:Maybe[i64])->i64
                ensures result==value(s,42);
            { return value(s,42); }
            fn main(){
                let outer:Maybe[Maybe[i64]]=Some(None());
                let nested:Pair[Maybe[i64],Maybe[str]]=Pair(empty(),None());
                let field:Maybe[i64]=Pair("ok",Pair(None(),0)).second.first;
                let peer=if true {Pair(empty(),false).first} else {Some(1)};
                assert(fallback(field)==42 && fallback(peer)==42);
                let both:i64=value(None(),fallback(empty()));
                assert(both==42);
                assert(fallback(nested.first)==42);
                assert(value(nested.second,"empty")=="empty");
                var item:data::Result[i64,str]=Ok(1);
                item=if both>0 { Err("no") } else { Ok(2) };
                let reply:data::Result[str,i64]=match item {
                    Ok(x)=>{Err(x)}, Err(s)=>{Ok(s)}
                };
                assert(match reply {Ok(s)=>{s=="no"},Err(e)=>{false}});
                assert(match outer {Some(inner)=>{value(inner,41)==41},None=>{false}});
                assert(fallback(None())==42);
                assert(fallback(empty[i64]())==42);
            }
        """)
        proof = self.dir / "context"
        self.invoke(CLI, "verify", self.source, "--total", "--erase-contracts",
                    "--emit-smt", proof, "-o", self.binary)
        self.invoke(CLI, "replay", proof, "--source", self.source, "--binary", self.binary)
        self.invoke(self.binary)
        ir = json.loads(self.invoke(COMPILER, "--dump-ir", self.source))
        self.assertEqual(next(t["instances"] for t in ir["templates"] if t["name"] == "empty"), 1)
        for flags in ([], ["--scalar"]):
            self.invoke(COMPILER, *flags, self.source, "-o", self.binary)
            self.invoke(self.binary)

    def test_calls_and_branches_combine_partial_types_and_replay(self):
        self.source.write_text("""
            use lib::Err as Fail;
            enum M[T] {None, Some(T)}
            enum R[A,B] {Ok(A), lib::Err(B)}
            struct Box[T] {value:T}
            fn pick[T](x:T, y:T)->T ensures result==x; {return x;}
            fn take[T](m:M[T], alt:T)->T
                ensures result==match m {None=>{alt},Some(v)=>{v}};
            {return match m {None=>{alt},Some(v)=>{v}};}
            fn mixed[A,B](x:M[A], y:B)->M[A] ensures result==x; {return x;}
            fn main(){
                let x=pick(None(),Some(1));
                let y:M[str]=mixed(None(),true);
                let a=take(None(),take(None(),Box(7)));
                let ok=if a.value>0 {Ok(a)} else {Fail("no")};
                let r=match ok {Ok(v)=>{Ok(Some(v))},Fail(s)=>{Fail(s)}};
                assert(x==None() && y==None());
                assert(Ok(1)!=Fail("no"));
                assert(match r {Ok(m)=>{take(m,Box(0)).value==7},else=>{false}});
                assert(pick(None(),None())!=Some(0));
            }
        """)
        proof = self.dir / "peers"
        self.invoke(CLI, "verify", self.source, "--total", "--erase-contracts",
                    "--emit-smt", proof, "-o", self.binary)
        self.invoke(CLI, "replay", proof, "--source", self.source, "--binary", self.binary)
        self.invoke(self.binary)
        ir = json.loads(self.invoke(COMPILER, "--dump-ir", self.source))
        self.assertEqual({t["name"]: t["instances"] for t in ir["templates"]},
                         {"M": 3, "R": 3, "Box": 1, "pick": 1, "take": 1, "mixed": 1})

    def test_joint_check_preserves_binding_lifetimes_and_left_to_right_effects(self):
        self.source.write_text("""
            enum E[T] {Some(T),None}
            enum R[A,B] {Ok(A),Err(B)}
            fn log(x:i64)->i64 {print(x);return x;}
            fn keep[T](x:T,y:T)->T {return x;}
            fn second[A,B](a:A,b:B,c:E[B])->B {return b;}
            pure fn seed[T]()->T {return 10u64;}
            fn main(){
                let m=Some(log(1));
                let r=keep(match m {
                    Some(x)=>{Ok(if x>0 {log(x+1)}else{log(9)})},None=>{Err("a")}
                }, if log(3)>0 {Err("b")}else{Ok(log(8))});
                let n=second(log(4),log(5),None());
                println(match r {Ok(x)=>{x+n},else=>{0}});
                let total=keep(fold_left(i in 0..3,a=seed(),a+u64(i)),0u64);
                assert(total==13u64);
                assert(add_fits(seed(),keep(seed(),0u64)));
                assert(checked_add(seed(),keep(seed(),0u64))==20u64);
                let promoted:u64=seed()+seed();
                assert(~~seed()==10u64 && -seed()==-10u64);
                assert(seed()+seed()+1u64==21u64);
                assert(keep(seed()*seed(),1u64)==100u64 && promoted==20u64);
            }
        """)
        for flags in ([], ["--scalar"]):
            self.invoke(COMPILER, self.source, *flags, "-o", self.binary)
            self.assertEqual(self.invoke(self.binary), "123457\n")

    def test_explicit_type_nesting_does_not_depend_on_declaration_order(self):
        def nested(t, count):
            return "Box[" * count + t + "]" * count

        depth = 65
        box = "struct Box[T]{v:T} "
        short = f"fn short(x:{nested('i64', 32)}){{}} "
        deep = f"fn read(x:{nested('i64', depth)})->i64{{return x" + ".v" * depth + ";} "
        value = "Box(" * depth + "42" + ")" * depth
        wrapped = (f"struct Root[T]{{x:{nested('T', depth)}}} "
                   "fn read(r:Root[i64])->i64{return r.x" + ".v" * depth + ";} ")
        for declarations, argument in ((short + deep, value), (deep + short, value),
                                       (wrapped, f"Root({value})")):
            with self.subTest(declarations=declarations[:30]):
                self.source.write_text(box + declarations + f"fn main(){{println(read({argument}));}}")
                self.invoke(COMPILER, self.source, "-o", self.binary)
                self.assertEqual(self.invoke(self.binary), "42\n")

    def test_deep_source_calls_do_not_count_as_recursive_template_expansion(self):
        depth = 260

        def box(x):
            return "Box(" * depth + x + ")" * depth

        self.source.write_text("struct Box[T]{v:T} fn same[T](x:T,y:T)->T{return x;}"
                               "fn id[T](x:T)->T{return x;} fn main(){let a=" + box("17")
                               + ";let b=" + box("a") + ";let c=same(id(b),b);"
                               + "let d=c" + ".v"*depth + ";println(d" + ".v"*depth + ");}")
        self.assertEqual(self.invoke(CLI, "run", self.source), "17\n")

    def test_joint_inference_rejects_cycles_ambiguity_and_impure_steps(self):
        for source, message in (
            ("struct Pair[A,B]{a:A,b:B} struct Box[T]{v:T} fn f[T](x:Pair[T,T]){} "
             'fn g[U]()->Pair[U,Box[U]]{panic("no");} fn main(){f(g());}', "infinite type"),
            ("enum M[T]{None} fn main(){let t=if true {None()}else{None()};}", "cannot infer"),
            ("enum M[T]{None} fn main(){let m=None();let t:M[i64]=m;}", "cannot infer"),
            ("enum M[V]{None} struct P[A,B]{a:A,b:B} fn main(){let x:M[i64]=P(None(),None()).a;}",
             "missing type arguments for None: cannot infer V"),
            ("struct Box[T]{v:T} fn main(){let x:i64=Box(true).v;}", "conflicting types"),
            ("enum M[T]{Some(T),None} fn f[T](x:M[T],y:T){} fn main(){f(Some(2),3u64);}",
             "conflicting types"),
            ("fn make[T]()->T{return 0;} fn main(){let x=make()+make();}", "cannot infer"),
            ("fn make[T]()->T{return 0;} fn main(){let x:bool=make()==make();}", "cannot infer"),
            ("fn f[T](x:T,y:T){} fn make[T]()->T{return 0;}"
             "fn main(){f(fold_left(i in 0..1,a=make(),a),1);}", "pure functions"),
            ("pure fn seed[T]()->T{return 0;} fn main(){let v=fold_left(i in 0..1,a=seed(),1);}",
             "cannot infer"),
        ):
            with self.subTest(source=source):
                self.source.write_text(source)
                self.assertIn(message, self.invoke(COMPILER, "--check", self.source, status=1))

    def test_branch_diagnostic_points_at_the_value_conflicting_with_the_annotation(self):
        for branch in ("if true {\nSome[i64](1)\n} else {None()}",
                       "match Some(1) { Some(v)=>{\nSome[i64](v)\n}, None=>{None()} }"):
            with self.subTest(branch=branch):
                self.source.write_text(f"enum M[T]{{Some(T),None}}\nfn main(){{let m:M[str]={branch};}}")
                error = self.invoke(COMPILER, "--check", self.source, status=1)
                self.assertIn("app.gd:3:1", error)
                self.assertIn("expected M[str], got M[i64]", error)

    def test_inference_diagnostic_identifies_the_call_with_the_unsolved_parameter(self):
        for branch, call, param in (
            ("if true {Ok(1)} else {Err(\nNone())}", "None", "V"),
            ("match Some(1) {Some(v)=>{\nempty()} None=>{empty()}}", "empty", "U"),
        ):
            with self.subTest(branch=branch):
                self.source.write_text("enum M[V]{Some(V),None} enum R[A,B]{Ok(A),Err(B)}\n"
                                       "fn empty[U]()->M[U]{return None();}\n"
                                       f"fn main(){{let m={branch};}}")
                error = self.invoke(COMPILER, "--check", self.source, status=1)
                self.assertIn(f"app.gd:4:1: error: missing type arguments for {call}: cannot infer {param}", error)

    def test_concrete_result_and_arguments_bind_distinct_parameters_once(self):
        self.source.write_text("""
            enum E[T]{Some(T),None}
            fn nothing[T,U](input:U)->E[T] { return None(); }
            fn side()->i64 { print(1); return 7; }
            fn fixed[T]()->T { return true; }
            fn main() {
                let no:E[str]=nothing(side());
                assert(fixed() && !(!fixed()));
                assert(match no {Some(s)=>{false} None=>{true}});
            }
        """)
        self.invoke(COMPILER, self.source, "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), "1")

    def test_inference_rejects_ambiguity_conflicts_and_implicit_conversions(self):
        for source, message in (
            ("enum E[T]{None,Some(T)} fn main(){let n=None();}", "cannot infer T"),
            ("enum E[T]{None} fn wrap[T]()->E[T]{return None();} fn main(){wrap();}", "cannot infer T"),
            ("enum E[T]{None} fn f[T](a:E[T],b:E[T]){} fn main(){f(None(),None());}", "cannot infer T"),
            ("enum E[T]{None} fn main(){let n:E[bool]=None(3);}", "wrong number of arguments"),
            ("enum E[T]{Some(T)} fn main(){let n:E[bool]=Some(1);}", "expected bool"),
            ("enum E[T]{None} enum Q[T]{Nil} fn main(){let n:Q[i64]=None();}", "cannot infer T"),
            ("enum E[T]{None} fn main(){let n:E[i64]=None[bool]();}", "expected E[i64]"),
            ("struct P[T]{v:T} fn f[T](v:T)->P[T]{return P(v);} fn main(){let n:P[str]=f(1);}",
             "expected str"),
            ("struct P[A,B]{a:A,b:B} fn f[T]()->P[T,T]{return P(1,1);} fn main(){let p:P[i64,bool]=f();}",
             "conflicting types for T"),
            ("enum E[T]{None} fn f[A,B](a:A,b:B)->A{return a;} fn main(){let x:i64=f(true,1);}",
             "conflicting types for A"),
            ("fn f[A,B](a:A){} fn main(){f(1);}", "cannot infer B"),
            ("fn f[T](a:T,b:T){} fn main(){f(1,true);}", "conflicting types for T"),
            ("struct P[T]{x:T} fn f[T](p:P[T],v:T){} fn main(){f(P(1),1.0);}", "conflicting types"),
            ("struct P[T]{x:T} struct Q[T]{x:T} fn f[T](p:P[T]){} fn main(){f(Q(1));}", "expected P[T]"),
            ("fn f[T](x:T){} fn main(){f(println(1));}", "void has no values"),
            ("struct P[T]{x:T} fn f[T](x:T){f(P(x));} fn main(){f(0);}", "generic expansion too deep"),
            ("fn f[T](x:T,x:T){} fn main(){f(1,1);}", "duplicate name"),
            ("fn f[T](x:T)->T{return x;} pure fn p()->i64{return f(1);}", "pure functions"),
        ):
            with self.subTest(source=source):
                self.source.write_text(source)
                error = self.invoke(COMPILER, self.source, "--lib", "--check", status=1)
                self.assertIn(message, error)
                self.assertIn("app.gd:", error)

    def test_contracts_regions_ranges_and_specialized_recursion(self):
        self.source.write_text("""
            fn repeat[T](a:T, n:i64)->T
                requires n>=0;
                ensures result==a;
                decreases n;
            {
                if n==0 {return a;}
                return repeat(a,n-1);
            }
            fn fill[V](a:V)
                modifies a;
                ensures forall(i in 0..len(a), a[i]==3);
            {
                for i in 0..len(a)
                    invariant forall(j in 0..i, a[j]==3);
                { a[i]=3; }
            }
            fn main(){
                let b=buf(8);
                let v=vec32(3);
                fill[buf](b);
                fill(v);
                assert(b[3]==3 && v[0]==3);
                assert(repeat[i64](9,3)==9 && repeat(true,5));
            }
        """)
        for flags in ([], ["--erase-contracts"]):
            self.invoke(CLI, "verify", self.source, "-o", self.binary, *flags)
            self.invoke(self.binary)
        self.source.write_text(self.source.read_text().replace("a[i]=3", "a[i]=4"))
        why = self.invoke(CLI, "verify", self.source, "--total", status=1)
        self.assertIn("cannot prove invariant preservation", why)
        self.invoke(COMPILER, self.source, "-o", self.binary)
        self.assertIn("invariant failed", self.invoke(self.binary, status=101))

    def test_indexing_and_multiline_type_arguments_remain_unambiguous(self):
        self.source.write_text("""
            fn take[T](a:T)->T { return a; }
            fn main(){
                let b=buf(2); b[1]=1;
                let key=take[ // any type
                    i64, // trailing comma
                ] // call on next line
                (1);
                println(b[take[i64](b[b[key]])]);
                println(take[str]("[]()")[0]);
                println(b[ // ]( in a comment
                    key
                ]);
            }
        """)
        self.assertEqual(self.invoke(CLI, "run", self.source), "1\n91\n1\n")

    def test_specializing_across_multiple_tree_and_name_table_growths(self):
        names = tuple(f"Wrapper{i}" for i in range(400))
        self.source.write_text(
            "struct Box[T]{value:T} fn make[T](x:T)->Box[T]{return Box[T](x);}\n"
            + "".join(f"struct {name} {{v:i64}}\n" for name in names)
            + "fn main(){ var total=0;\n"
            + "".join(f"total=total+make[{name}]({name}({i})).value.v;\n"
                      for i, name in enumerate(names))
            + "println(total); }")
        explicit = self.source.read_text()
        inferred = explicit.replace("Box[T](x)", "Box(x)")
        for name in names:
            inferred = inferred.replace(f"make[{name}](", "make(")
        for program in (explicit, inferred):
            self.source.write_text(program)
            self.assertEqual(self.invoke(CLI, "run", self.source), f"{sum(range(len(names)))}\n")

    def test_inferred_application_reuses_a_name_already_interned_as_the_entry(self):
        self.source.write_text("""
            fn answer[T]()->T { println("answer"); return 0; }
            fn main() {
                let a:i64 = answer();
                let b:i64 = answer();
                println(a + b);
            }
        """)
        self.invoke(COMPILER, self.source, "--entry", "answer[i64]", "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), "answer\n")

    def test_wide_formals_resolve_by_position_across_nested_arguments_and_projections(self):
        names = [f"T{i}" for i in range(17)]
        fields = ",".join(f"f{i}:{name}" for i, name in enumerate(names))
        types = ",".join(["bool"] + ["i64"] * 14 + ["Maybe[str]", "str"])
        values = ",".join(["true"] + ["1"] * 14 + ['Some("middle")', '"last"'])
        self.source.write_text(f"""
            enum Maybe[T] {{ Some(T), None }}
            struct Wide[{",".join(names)}] {{ {fields} }}
            fn last[{",".join(reversed(names))}](x:Wide[{",".join(names)}])->T16 {{
                return x.f16;
            }}
            fn main() {{
                let a = Wide[{types}]({values});
                let m:Maybe[str] = Wide({values.replace('Some("middle")', 'None()')}).f15;
                assert(a.f0 && a.f15 == Some("middle") && m == None[str]());
                println(last(a));
                println(last(Wide({values})));
            }}
        """)
        self.invoke(COMPILER, self.source, "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), "last\nlast\n")

    @unittest.skipUnless(sys.platform == "linux", "requires Linux address space limits")
    def test_concrete_field_projections_stay_small_in_one_inference_group(self):
        import resource

        def limit_memory():
            resource.setrlimit(resource.RLIMIT_AS, (32 << 20, 32 << 20))

        # All arguments share an inference group until the type of None is known.
        # Expanding every Wide argument for each projection exceeds the budget.
        n = 1024
        names = ",".join(f"T{i}" for i in range(n))
        types = ",".join(["i64"] * (n - 1) + ["Maybe[str]"])
        params = ",".join(f"a{i}:T" for i in range(n))
        projections = ",".join(["(if true { x } else { x }).tail"] * (n - 1))
        self.source.write_text(f"""
            enum Maybe[T] {{ Some(T), None }}
            struct Wide[{names}] {{ tail:T{n - 1} }}
            fn first[T]({params})->T {{ return a0; }}
            fn main() {{
                let x = Wide[{types}](Some("ok"));
                let m = first({projections}, None());
                assert(m == Some("ok"));
            }}
        """)
        subprocess.run([COMPILER, self.source, "-o", self.binary], preexec_fn=limit_memory,
                       check=True, timeout=10)
        self.invoke(self.binary)

    def test_field_diagnostic_uses_the_specialized_type_of_a_known_receiver(self):
        self.source.write_text("""
            enum Maybe[T] { Some(T), None }
            struct Row[T] { value:Maybe[T] }
            fn main() {
                let x = Row[i64](None());
                let y:bool = (if true { x } else { x }).value;
            }
        """)
        error = self.invoke(COMPILER, "--check", self.source, status=1)
        self.assertIn("expected bool, got Maybe[i64]", error)

    def test_inferred_variant_uses_its_own_payload_after_explicit_specialization(self):
        variants = ",".join(f"V{i}(T)" for i in range(256))
        self.source.write_text(f"""
            use data::Last as End;
            enum Many[T] {{ {variants}, data::Last(bool,T) }}
            fn wrap[T](x:T)->Many[T] {{ return End[T](true,x); }}
            fn main() {{
                let a = wrap[str]("hello");
                let b = End(false,42);
                let End(flag,n) = b else {{ panic("unexpected variant"); }};
                assert(!flag && a == End(true,"hello"));
                println(n);
            }}
        """)
        self.invoke(COMPILER, self.source, "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), "42\n")

    def test_known_constructors_and_patterns_use_their_own_nested_instances(self):
        self.source.write_text("""
            use reply::Done as Done;
            struct Box[T] { value:T }
            enum Reply[V,E] { Pending, Retry(Box[E],i64), reply::Done(Box[Box[V]]) }
            fn done[V,E](v:V)->Reply[V,E] { return Done(Box(Box(v))); }
            fn main() {
                var a:Reply[str,i64] = Pending();
                var b:Reply[i64,str] = Pending();
                a = done("ready");
                b = Retry(Box("wait"), 3);
                let Done(saved) = a else { panic("missing result"); };
                let Retry(reason,n) = b else { panic("missing error"); };
                a = Retry(Box(n), 4);
                b = done(42);
                assert(a == Retry(Box(3), 4) && b == Done(Box(Box(42))));
                println(saved.value.value);
                println(reason.value);
                println(match b { Done(x)=>{x.value.value}, else=>{0} });
            }
        """)
        self.invoke(COMPILER, self.source, "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), "ready\nwait\n42\n")

    def test_unused_templates_check_builtin_arity_but_defer_argument_types(self):
        for call in ("len()", "checked_add(x)", "str_int(x,x)", "parse_int()", "str_float()",
                     "argc(x)", "read_stdin(x)", "print()", "slice(x,x,x,x)", "text(x)",
                     "vec32(x,x)", "u64()", "rotl(x)", "count_ones(x,x)", "old()", "permutation(x)"):
            with self.subTest(call=call):
                self.source.write_text(f"fn unused[T](x:T) {{\n    {call};\n}}\nfn main() {{}}")
                error = self.invoke(COMPILER, "--check", self.source, status=1)
                name = call.split("(")[0]
                self.assertIn(f"app.gd:2:5: error: wrong number of arguments to {name}", error)
        template = """
            fn size[T](x:T)->i64 { return len(if true { x } else { x }); }
            fn preserve[T](x:T) modifies x; ghost ensures permutation(old(x),x); {}
            fn twice[T](x:T)->T { return checked_add(x,x); }
        """
        self.source.write_text(template + """
            fn main() {
                preserve(buf(1));
                assert(size("ab") == twice(1) && twice(2u64) == 4u64);
            }
        """)
        self.invoke(COMPILER, "--check", self.source)
        self.source.write_text(template + "fn main() { size(42); }")
        self.assertIn("len expects", self.invoke(COMPILER, "--check", self.source, status=1))

    def test_type_identity_arity_scopes_and_unbounded_specialization_diagnostics(self):
        for source, message in (
            ("fn f[T,T](){}", "duplicate type parameter"),
            ("fn f[" + ",".join(f"T{i}" for i in range(1024)) + ",T0](){}", "duplicate type parameter"),
            ("struct Q[T]{x:T,x:T}", "duplicate name: x"),
            ("fn unused[T](a:T,a:T){}", "duplicate name: a"),
            ("fn unused[T](){id[T]();} fn id[A](x:A){}", "wrong number of arguments to id[T]"),
            ("struct Q[T]{x:T} fn unused[T](){Q[T]();}", "wrong number of arguments to Q[T]"),
            ("enum M[T]{Some(T),None} fn unused[T](){None[T](1);}", "wrong number of arguments to None[T]"),
            ("enum M[T]{Some(T)} fn main(){M(1);}", "expected a variant constructor of M"),
            ("enum M[T]{Some(T)} fn unused[T](){M[T](1);}", "expected a variant constructor of M[T]"),
            ("fn unused[T](){plain();} fn plain(x:i64){}", "wrong number of arguments to plain"),
            ("fn f[](){}", "nonempty type argument"),
            ("fn f[T](a:Missing)->T{return a;}", "unknown type"),
            ("fn f[T](){} fn main(){f[Missing]();}", "unknown type"),
            ("fn f[T](){} fn main(){f[void]();}", "void"),
            ("fn f[T](){} fn main(){f();}", "missing type arguments"),
            ("fn f[T](){} fn main(){f[i64,str]();}", "wrong number of type arguments"),
            ("fn f(){} fn main(){f[i64]();}", "expected a generic declaration"),
            ("struct P[T]{x:T} fn f(a:P){}", "missing type arguments"),
            ("struct P[T]{x:T} fn main(){let p:P[bool]=P[i64](1);}", "expected P[bool]"),
            ("struct P[T]{a:T} struct P{x:i64}", "duplicate definition"),
            ("enum E[T]{One(T),Two} fn f(v:E[bool]){match v{One(n)=>{}}}", "missing Two[bool]"),
            ("fn add[T](x:T)->T{return x+1;} fn main(){add[bool](true);}", "expected bool"),
            ("struct R[T]{x:T} fn escape[T](a:T)->R[T]{arena{return R[T](a);}}"
             "fn main(){escape[i64](1);}", "escape its arena"),
            ("struct X[T]{v:T} fn f[A](x:A){f[X[A]](X[A](x));} fn main(){f[i64](0);}",
             "generic expansion too deep"),
        ):
            with self.subTest(source=source):
                self.source.write_text(source)
                error = self.invoke(COMPILER, self.source, "--lib", "--check", status=1)
                self.assertIn(message, error)
                self.assertIn("app.gd:", error)

    def test_deferred_tables_survive_specialization_growth_and_contract_erasure(self):
        # Allocate every deferred table (region_of, publishes, contract_reads,
        # array_borrows) before 280 inferred specializations
        # grow both the name and node arenas.
        params = ", ".join(f"p{i}: i64" for i in range(18))
        psum = " + ".join(f"p{i}" for i in range(18))
        pargs = ", ".join(str(i) for i in range(18))
        wrappers = "".join(f"struct Tag{i} {{ v: i64 }}\n" for i in range(280))
        calls = "".join(
            f"total = total + wrap(Tag{i}({i})).v.v + wrap(Tag{i}({i})).v.v;\n"
            for i in range(280)
        )
        base = f"""
            struct Box[T] {{ v: T }}
            fn wrap[T](x: T) -> Box[T] {{ return Box(x); }}
            {wrappers}
            fn wide({params}) -> i64 {{ return {psum}; }}
            fn read_contract(s: str) -> i64
                requires len(s) >= 1;
                ensures result == len(s);
            {{
                return len(s);
            }}
            fn main() {{
                var total = wide({pargs}) + read_contract("ok");
                let scratch = vec(4);
                scratch[0] = 5;
                arena {{
                    let local = buf(2);
                    local[0] = 3;
                    total = total + local[0] + scratch[0];
                }}
                {calls}
                println(total);
            }}
        """
        expected = f"{sum(range(18)) + 2 + 3 + 5 + 2 * sum(range(280))}\n"
        self.source.write_text(base)
        # Verify --emit-ir --await-proof contract erasure after specialization growth.
        for reply in ("keep-contracts\n", "erase-contracts\n"):
            proc = subprocess.run(
                [COMPILER, "--emit-ir", "--await-proof", self.source, "-o", self.binary],
                cwd=self.dir, input=reply, text=True, capture_output=True, timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(self.invoke(self.binary), expected)
        # Also exercise publishes + arena escape diagnostic and C backend execution.
        with_pub = "var saved: vec = vec(0);\nfn keep(v: vec) { saved = v; }\n" + base.replace(
            "scratch[0] = 5;", "scratch[0] = 5; keep(scratch);", 1
        )
        self.source.write_text(with_pub)
        self.invoke(COMPILER, self.source, "-o", self.binary)
        self.assertEqual(self.invoke(self.binary), expected)
        cc = shutil.which("cc") or shutil.which("gcc")
        if cc:
            c_out = self.dir / "gen.c"
            c_bin = self.dir / "gen_bin"
            self.invoke(COMPILER, "--emit-c", self.source, "-o", c_out)
            self.invoke(cc, "-O1", c_out, "-o", c_bin, "-lm")
            self.assertEqual(self.invoke(c_bin), expected)
        escaped = with_pub.replace("local[0] = 3;", "local[0] = 3; let esc = vec(1); keep(esc);", 1)
        self.source.write_text(escaped)
        self.assertIn("escape", self.invoke(COMPILER, "--check", self.source, status=1))
