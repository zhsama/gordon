// These words are contextual. They remain ordinary identifiers outside a
// file's import prefix, including in programs written before imports existed.
var use_name: i64 = 0;
var as_name: i64 = 0;
var aliases: vec32 = vec32(0);
var has_aliases: bool = false;
var first_import: i64 = 0;

fn source_name(id: i64) -> i64 {
    return if id < len(aliases) && aliases[id] != 0 { aliases[id] } else { id };
}

fn parse_import() {
    let at = position;
    if token < USER_NAME || !qualified {
        fail(at, "expected a qualified name after use");
    }
    let end = cursor;
    let target = identifier();
    var alias = 0;
    var where = at;
    if take(as_name) {
        where = position;
        if token < USER_NAME || qualified {
            fail(where, "expected an unqualified alias after as");
        }
        alias = identifier();
    } else {
        var start = end - 1;
        while source[start - 1] != ':' {
            start = start - 1;
        }
        alias = intern(source, start, end, 0);
        if alias < USER_NAME {
            fail(at, "reserved import name, use an explicit alias");
        }
    }
    expect(';');
    if alias >= len(aliases) {
        aliases = resize_ids(aliases, len(aliases), len(sizes));
    }
    if aliases[alias] != 0 {
        fail(where, concat("duplicate import name: ", spelling(alias)));
    }
    aliases[alias] = target;
    has_aliases = true;
    // Keep both spellings' source positions for deferred diagnostics.
    let d = basic_node(D_USE, at, where, target, alias);
    link[d] = first_import;
    first_import = d;
}

// Record canonical names before forming generic application keys. Source
// locations still identify the user's spelling, even in copied templates.
fn parse_file(index: i64, input: str) {
    source = input;
    reserve_tree(len(source) / SOURCE_BYTES_PER_NODE, 1048576);
    file_arg = index;
    cursor = 0;
    row = 1;
    line_bias = (index << 48) | (1 << 24) | 1;
    line_limit = 0xffffff;
    advance();
    let mark = first_import;
    while take(use_name) {
        parse_import();
    }
    while token != 0 {
        if token == use_name {
            fail(position, "use declarations must precede all definitions in this file");
        }
        let start = nodes + 1;
        let d = item_decl();
        finish_decl(d, start);
    }
    var d = first_import;
    while d != mark {
        aliases[right[d]] = 0;
        d = link[d];
    }
    has_aliases = false;
}

fn check_imports() {
    var d = first_import;
    while d != 0 {
        let target = left[d];
        let alias = right[d];
        if items[target] == 0 && !is_template(target) {
            named_error(d, "unknown import: ", target);
        }
        if items[alias] != 0 || is_template(alias) {
            fail(val[d], concat("import conflicts with top-level name: ", spelling(alias)));
        }
        d = link[d];
    }
}
