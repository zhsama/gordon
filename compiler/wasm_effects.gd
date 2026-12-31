fn wm_part(owner: i64, p: i64, part: i64) {
    wm_read(owner);
    if part != p {
        byte(0xa7);
        wm_load(8, slot[part] * 8);
    }
}

fn wm_free(word: i64) {
    wm_get(word);
    wm_runtime("drop");
    byte(0x1a);
}

fn wm_advance(word: i64) {
    wm_get(word);
    wm_const(8);
    byte(0x7c);
    wm_set(word);
}

// As on the native backends, gather the addresses once for a large record.
// Every writable field is compared with its successors, and read-only
// fields remain free to alias each other.
fn wm_distinct(group: vec32, count: i64, limit: i64) {
    let base = wm_scratch(0);
    let p = wm_scratch(1);
    let q = wm_scratch(2);
    wm_const(count);
    wm_runtime("temp");
    wm_set(base);
    var i = 0;
    while i < count {
        let owner = group[2 * i + 1];
        wm_get(base);
        byte(0xa7);
        wm_part(owner, owner, group[2 * i + 2]);
        wm_store(8, i * 8);
        i = i + 1;
    }
    wm_get(base);
    wm_set(p);
    let outer = wm_control(0x03);
    wm_get(p);
    wm_const(8);
    byte(0x7c);
    wm_set(q);
    let inner = wm_control(0x03);
    wm_get(p);
    byte(0xa7);
    wm_load(8, 0);
    wm_get(q);
    byte(0xa7);
    wm_load(8, 0);
    byte(0x52);
    wm_guard(6);
    wm_advance(q);
    wm_get(q);
    wm_get(base);
    wm_const(count * 8);
    append("\x7c\x52");
    wm_branch(0x0d, inner);
    wm_end();
    wm_advance(p);
    wm_get(p);
    wm_get(base);
    wm_const(limit * 8);
    append("\x7c\x52");
    wm_branch(0x0d, outer);
    wm_end();
    wm_free(base);
}

fn wm_effect(effect: i64) {
    let p = binding[left[effect]];
    var part = p;
    if ty[p] >= USER_NAME {
        part = left[items[ty[p]]];
        wm_const(list_size(part));
        wm_runtime("temp");
        wm_assign(effect);
    }
    while part != 0 {
        if part != p {
            wm_read(effect);
            byte(0xa7);
        }
        wm_part(p, p, part);
        if array_type(ty[part]) {
            wm_const(element_size(ty[part]));
            wm_runtime("snapshot");
        }
        if part == p {
            wm_assign(effect);
            return;
        }
        wm_store(8, 8 * slot[part]);
        part = link[part];
    }
}

fn wm_drop(effect: i64) {
    let p = binding[left[effect]];
    var part = first_part(p);
    while part != 0 {
        wm_part(effect, p, part);
        wm_runtime("drop");
        byte(0x1a);
        part = next_part(p, part);
    }
    if ty[p] >= USER_NAME {
        wm_free(wm_local(effect));
    }
}

fn wm_check(first: i64, kind: i64, code: i64) {
    var rule = first;
    while rule != 0 {
        if tag[rule] == kind {
            wm_eval(left[rule]);
            byte(0xa7);
            wm_guard(code);
        }
        rule = link[rule];
    }
}

fn wm_mark(n: i64) {
    wm_marks[n] = wm_fresh();
    wm_runtime("mark");
    wm_set(wm_marks[n]);
}

fn wm_reset(n: i64) {
    wm_get(wm_marks[n]);
    wm_runtime("reset");
}

fn wm_enter(n: i64) {
    wm_mark(n);
    region_of[n] = arena_top;
    arena_top = n;
}

fn wm_unwind(stop: i64) {
    var n = arena_top;
    if n != stop {
        while region_of[n] != stop {
            n = region_of[n];
        }
        wm_reset(n);
    }
}
