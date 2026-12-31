// A suite is one executable with a different basename for each test. No
// selector leaks into argc/arg, and each process starts with fresh globals.
var suite_count: i64 = 0;
var suite_names: vec32 = vec32(0);
var suite_files: vec32 = vec32(0);

fn add_test_case(name: str, file: str) {
    if len(name) == 0 || len(file) == 0 {
        usage(2);
    }
    if suite_count == 0 {
        suite_names = vec32(argc());
        suite_files = vec32(argc());
    }
    suite_names[suite_count] = intern(name, 0, len(name), 0);
    suite_files[suite_count] = intern(file, 0, len(file), 0);
    suite_count = suite_count + 1;
}

fn suite_literal(id: i64) -> i64 {
    // A literal needs its own relocation, even if a user symbol happens
    // to have the same spelling as this executable.
    let literal_id = new_name(start_at[id], sizes[id]);
    return basic_node(E_STR, 0, literal_id, 0, 0);
}

fn suite_branch(f: i64, selector: i64, file: i64) -> i64 {
    let subject = basic_node(E_NAME, 0, selector, 0, 0);
    let test = basic_node(E_BINARY, 0, T_EQ, subject, suite_literal(file));
    let invoke = basic_node(E_CALL, location(f), val[f], 0, 0);
    var action = 0;
    if ty[f] == VOID {
        action = basic_node(S_EXPR, 0, 0, invoke, 0);
        let done = basic_node(S_RETURN, 0, 0, basic_node(E_INT, 0, 0, 0, 0), 0);
        link[action] = done;
    } else {
        action = basic_node(S_RETURN, 0, 0, invoke, 0);
    }
    return basic_node(S_IF, 0, 0, test, action);
}

fn suite_entry() -> i64 {
    // File zero gives all helper identifiers a compiler-private prefix.
    parse_file(
        0,
        "fn case_label() -> str { let p = arg(0); var i = len(p); while i > 0 && p[i-1] != 47 && p[i-1] != 92 { i = i - 1; } return slice(p, i, len(p)); }"
    );
    let selector = private_name("$selected_test");
    let start = basic_node(E_CALL, 0, val[last_decl], 0, 0);
    let first = basic_node(S_LET, 0, selector, start, 0);
    let declarations = vec32(next_name);
    var d = first_decl;
    while d != 0 {
        declarations[val[d]] = d;
        d = link[d];
    }
    let seen = buf(next_name);
    var tail = first;
    var i = 0;
    while i < suite_count {
        let file = suite_files[i];
        if seen[file] != 0 {
            fail(0, concat("duplicate test executable name: ", spelling(file)));
        }
        seen[file] = 1;
        let f = declarations[suite_names[i]];
        check_entry(f, suite_names[i]);
        let branch_node = suite_branch(f, selector, file);
        link[tail] = branch_node;
        tail = branch_node;
        i = i + 1;
    }
    let message = suite_literal(private_name("unknown test executable name"));
    let stop = basic_node(S_EXPR, 0, 0, basic_node(E_CALL, 0, B_PANIC, message, 0), 0);
    link[tail] = stop;
    let entry = private_name("$test_dispatch");
    let dispatch = basic_node(D_FN, 0, entry, 0, first);
    ty[dispatch] = I64;
    append_decl(dispatch);
    return entry;
}
