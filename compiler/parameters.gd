// Wide lists share a scratch table for duplicate checks. Retain the tables
// for struct fields and type parameters used after parsing. Relative node IDs
// let every copy of a template share the same index.
var parameter_index: vec32 = vec32(0);
var parameter_index_end: i64 = 0;

fn parameter_bucket(base: i64, first: i64, id: i64) -> i64 {
    let mask = parameter_index[base - 1];
    // Mix the high bits too: names from different files can occupy
    // consecutive runs of IDs that overlap modulo the table size.
    var i = ((id * 0x9e3779b1) >> 16) & mask;
    while parameter_index[base + i] != 0 {
        if val[first + parameter_index[base + i] - 1] == id {
            break;
        }
        i = (i + 1) & mask;
    }
    return base + i;
}

fn find_parameter(first: i64, end: i64, id: i64) -> i64 {
    var p = first;
    while p != end {
        if val[p] == id {
            return p;
        }
        p = link[p];
    }
    return 0;
}

fn index_parameters(d: i64, first: i64) {
    if link[first] == 0 {
        return;
    }
    let count = list_size(first);
    var base = 0;
    if count >= 16 {
        var size = 32;
        while size < count * 2 {
            size = size * 2;
        }
        base = parameter_index_end + 1;
        let end = base + size;
        if end > len(parameter_index) {
            parameter_index = resize_ids(parameter_index, parameter_index_end, end * 2);
        } else {
            var i = base;
            while i < end {
                parameter_index[i] = 0;
                i = i + 1;
            }
        }
        parameter_index[base - 1] = size - 1;
        if tag[d] == D_STRUCT || tag[d] == TYPE_ITEM {
            slot[d] = base;
            parameter_index_end = end;
        }
    }
    var p = first;
    while p != 0 {
        var duplicate = false;
        if base == 0 {
            duplicate = find_parameter(first, p, val[p]) != 0;
        } else {
            let i = parameter_bucket(base, first, val[p]);
            duplicate = parameter_index[i] != 0;
            parameter_index[i] = p - first + 1;
        }
        if duplicate {
            if tag[p] == TYPE_ITEM {
                bad(p, "duplicate type parameter");
            }
            named_error(p, "duplicate name: ", val[p]);
        }
        p = link[p];
    }
}

fn lookup_parameter(base: i64, first: i64, id: i64) -> i64 {
    if base == 0 {
        return find_parameter(first, 0, id);
    }
    let offset = parameter_index[parameter_bucket(base, first, id)];
    return if offset == 0 { 0 } else { first + offset - 1 };
}

// Formal type names are consecutive TYPE_ITEM nodes, so subtracting the
// first node gives the ordinal even when the actual arguments are nested.
fn type_parameter(params: i64, id: i64) -> i64 {
    return lookup_parameter(slot[params], params, id);
}

fn struct_field(d: i64, n: i64) -> i64 {
    let field = lookup_parameter(slot[d], left[d], val[n]);
    if field == 0 {
        named_error(n, "unknown field: ", val[n]);
    }
    return field;
}
