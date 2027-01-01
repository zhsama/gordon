// Source files share one namespace. Only definitions from the standard
// library beside this compiler may use its runtime's representation.
fn std_source(f: i64, file: str) -> bool {
    let exe = arg(0);
    var i = len(exe);
    while i > 0 && exe[i - 1] != '/' && exe[i - 1] != 92 {
        i = i - 1;
    }
    let path = concat(slice(exe, 0, i), concat("../std/src/", file));
    return i > 0 && same_file(arg(location(f) >> 48), path);
}

fn std_heap_layout(f: i64, t: i64) -> bool {
    let h = items[t];
    if tag[h] != D_STRUCT || spelling(t) != "IntHeap" || location(h) >> 48 != location(f) >> 48 {
        return false;
    }
    let data = left[h];
    let state = link[data];
    return ty[data] == VEC && ty[state] == VEC && link[state] == 0 && spelling(val[data]) == "data" && spelling(
        val[state]
    ) == "state";
}

// Called only by the direct Linux x86-64 ELF emitter after argument
// placement. Zero leaves ordinary Gordon call lowering intact.
fn std_kernel(f: i64) -> i64 {
    if scalar_only || storage_width(VEC) != 8 || tag[f] != D_FN {
        return 0;
    }
    let p = left[f];
    let q = link[p];
    let id = val[f];
    if ty[p] == VEC && q == 0 && ty[f] == VOID {
        if spelling(id) == "vec_radix_sort" && std_source(f, "radix.gd") {
            return RT_RADIX_SORT;
        }
        return 0;
    }
    if ty[p] < USER_NAME || (sizes[id] != len("int_heap_push") && sizes[id] != len("int_heap_pop")) {
        return 0;
    }
    let name = spelling(id);
    let pop = name == "int_heap_pop" && q == 0 && ty[f] == I64;
    let push_value = name == "int_heap_push" && ty[q] == I64 && link[q] == 0 && ty[f] == BOOL;
    if (pop || push_value) && std_heap_layout(f, ty[p]) && std_source(f, "heap.gd") {
        return if pop { RT_INT_HEAP_POP } else { RT_INT_HEAP_PUSH };
    }
    return 0;
}
