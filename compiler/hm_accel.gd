// Native x86-64 SwissTable acceleration hook for std/src/hashmap.gd.
// Matches only functions defined in the same source file as the verified
// _HASH_MAP_SWISS_ABI marker and exact HashMap{ctrl: buf, kv: vec, groups: i64, cap: i64}.
const HM_ABI_MARKER: i64 = 0x5357_4953_5348_4d32;

// Verified x86-64 baseline SSE2 machine-code fragments for inline 1st-group fast paths.
// All fragments touch only caller-saved registers and preserve rdi (map), rsi (key),
// and r10 (saved 3rd argument) until the cold fallback call.
const HM_HASH_COMMON: str = "\x48\x8b\x4f\x10\x48\xb8\xb9\xe5\xe4\x1c\x6d\x47\x58\xbf\x48\x0f\xaf\xc6\x49\x89\xc3\x48\xf7\xe1\x4c\x8b\x07\x4c\x8b\x4f\x08\x49\xc1\xeb\x20\x44\x89\xd8\xc1\xe8\x19\x41\x31\xc3\x41\x80\xcb\x80\x41\x0f\xb6\xc3\x69\xc0\x01\x01\x01\x01\x66\x0f\x6e\xd8\x66\x0f\x70\xdb\x00\x48\xc1\xe2\x04";
const HM_GET_PROBE: str = "\x66\x41\x0f\x74\x5c\x10\x10\x66\x0f\xd7\xc3\x85\xc0";
const HM_GET_HIT1: str = "\xf3\x0f\xbc\xc8\x48\x01\xd1\x48\xc1\xe1\x04\x49\x39\x74\x09\x20";
const HM_GET_LOADVAL: str = "\x49\x8b\x44\x09\x28";
const HM_REM_HIT1: str = "\xf3\x0f\xbc\xc8\x48\x01\xd1\x49\x89\xca\x48\xc1\xe1\x04\x49\x39\x74\x09\x20";
const HM_REM_WRITE: str = "\x43\xc6\x44\x10\x10\x01\x49\xff\x41\x10\x49\xff\x49\x08\xb8\x01\x00\x00\x00";
const HM_PUT_HEAD_R10: str = "\x4c\x8b\x4f\x08\x49\x83\x79\x10\x00";
const HM_PUT_HASH: str = "\x48\x8b\x4f\x10\x48\xb8\xb9\xe5\xe4\x1c\x6d\x47\x58\xbf\x48\x0f\xaf\xc6\x49\x89\xc3\x48\xf7\xe1\x4c\x8b\x07\x49\xc1\xeb\x20\x44\x89\xd8\xc1\xe8\x19\x41\x31\xc3\x41\x80\xcb\x80\x41\x0f\xb6\xc3\x69\xc0\x01\x01\x01\x01\x66\x0f\x6e\xd8\x66\x0f\x70\xdb\x00\x48\xc1\xe2\x04\x66\x41\x0f\x6f\x4c\x10\x10\x66\x0f\x74\xd9\x66\x0f\xd7\xc3\x85\xc0";
const HM_PUT_EMP: str = "\x66\x0f\xd7\xc1\x35\xff\xff\x00\x00";
const HM_PUT_CHECK_CAP: str = "\xf3\x0f\xbc\xc0\x48\x01\xd0\x49\x8b\x49\x08\x48\x3b\x4f\x18";
const HM_PUT_WRITE: str = "\x48\xff\xc1\x49\x89\x49\x08\x45\x88\x5c\x00\x10\x48\xc1\xe0\x04\x49\x89\x74\x01\x20\x4d\x89\x54\x01\x28\xb8\x01\x00\x00\x00";
const HM_M2_STEP: str = "\x8d\x48\xff\x21\xc8";
const HM_SAVE_R10: str = "\x49\x89\xd2";
const HM_RESTORE_RDX: str = "\x4c\x89\xd2";
const HM_RET_ONE: str = "\xb8\x01\x00\x00\x00";

var hm_abi_checked: bool = false;
var hm_sealed: bool = false;
var hm_struct_ty: i64 = 0;
var hm_struct_decl: i64 = 0;
var hm_put_fn: i64 = 0;
var hm_get_or_fn: i64 = 0;
var hm_contains_fn: i64 = 0;
var hm_remove_fn: i64 = 0;

fn hm_resolve_abi() {
    hm_abi_checked = true;
    var abi_file = -1;
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_CONST && sizes[val[d]] == 19 && spelling(val[d]) == "_HASH_MAP_SWISS_ABI" {
            if tag[left[d]] == E_INT && val[left[d]] == HM_ABI_MARKER && std_source(d, "hashmap.gd") {
                abi_file = location(d) >> 48;
                break;
            }
        }
        d = link[d];
    }
    if abi_file < 0 || !std_decl_from(D_CONST, "I64_MAX", "lib.gd") {
        return;
    }
    d = first_decl;
    while d != 0 {
        if tag[d] == D_STRUCT && (location(d) >> 48) == abi_file && sizes[val[d]] == 7 && spelling(
            val[d]
        ) == "HashMap" {
            let f0 = left[d];
            let f1 = link[f0];
            let f2 = link[f1];
            let f3 = link[f2];
            if f0 != 0 && f1 != 0 && f2 != 0 && f3 != 0 && link[f3] == 0 && ty[f0] == BUF && ty[f1] == VEC && ty[
                f2
            ] == I64 && ty[f3] == I64 && spelling(val[f0]) == "ctrl" && spelling(val[f1]) == "kv" && spelling(
                val[f2]
            ) == "groups" && spelling(val[f3]) == "cap" {
                hm_struct_ty = val[d];
                hm_struct_decl = d;
                break;
            }
        }
        d = link[d];
    }
    if hm_struct_ty == 0 {
        return;
    }
    d = first_decl;
    while d != 0 {
        if tag[d] == D_FN && (location(d) >> 48) == abi_file {
            let p0 = left[d];
            let p1 = link[p0];
            let p2 = link[p1];
            let nlen = sizes[val[d]];
            if p0 != 0 && p1 != 0 && ty[p0] == hm_struct_ty && ty[p1] == I64 {
                if nlen == 12 && p2 != 0 && link[p2] == 0 && ty[p2] == I64 && ty[d] == BOOL && spelling(
                    val[d]
                ) == "hash_map_put" {
                    hm_put_fn = d;
                } else if nlen == 15 && p2 != 0 && link[p2] == 0 && ty[p2] == I64 && ty[d] == I64 && spelling(
                    val[d]
                ) == "hash_map_get_or" {
                    hm_get_or_fn = d;
                } else if nlen == 17 && p2 == 0 && ty[d] == BOOL && spelling(val[d]) == "hash_map_contains" {
                    hm_contains_fn = d;
                } else if nlen == 15 && p2 == 0 && ty[d] == BOOL && spelling(val[d]) == "hash_map_remove" {
                    hm_remove_fn = d;
                }
            }
        }
        d = link[d];
    }
    // Whole-program encapsulation check: HashMap invariants hold automatically
    // whenever no code outside std/src/hashmap.gd constructs HashMap(...),
    // accesses its private fields (.ctrl, .kv, .groups, .cap), calls internal
    // _hm_* helpers, or imports an extern HashMap. Unsealed maps fall back to
    // the ordinary verified Gordon implementation.
    hm_sealed = true;
    var i = 1;
    while i <= nodes {
        if (location(i) >> 48) != abi_file {
            let t = tag[i];
            let callee = if t == E_CALL { binding[i] } else { 0 };
            if (t == E_CALL && callee == hm_struct_decl) || (
                callee != 0 && tag[callee] == D_FN && (location(callee) >> 48) == abi_file && sizes[
                    val[callee]
                ] > 0 && spelling(val[callee])[0] == '_'
            ) || (t == E_FIELD && ty[left[i]] == hm_struct_ty) || (
                t == D_EXTERN && ty[i] == hm_struct_ty
            ) {
                hm_sealed = false;
                break;
            }
        }
        i = i + 1;
    }
}

// True when evaluating another argument expression cannot clobber or mutate n.
fn hm_safe_atom(n: i64) -> bool {
    if tag[n] == E_INT || tag[n] == E_BOOL {
        return true;
    }
    if tag[n] != E_NAME || tag[binding[n]] == D_GLOBAL {
        return false;
    }
    let r = local_register(n);
    return r == 0 || r == BX || (r >= 12 && r <= 14);
}

fn hm_pass_args(first: i64) {
    let a0 = first;
    let a1 = link[a0];
    let a2 = link[a1];
    if a2 == 0 {
        if tag[a1] > E_NAME && hm_safe_atom(a0) {
            generate(a1);
            mov(SI, AX);
            atom(a0, DI);
            return;
        }
    } else if link[a2] == 0 {
        if tag[a2] > E_NAME && hm_safe_atom(a0) && hm_safe_atom(a1) {
            generate(a2);
            mov(DX, AX);
            atom(a1, SI);
            atom(a0, DI);
            return;
        }
    }
    pass_args(first);
}

fn hm_emit_inline_put(first: i64) {
    let a0 = first;
    let a1 = link[a0];
    let a2 = link[a1];
    if tag[a2] > E_NAME && hm_safe_atom(a0) && hm_safe_atom(a1) {
        generate(a2);
        mov(10, AX);
        atom(a1, SI);
        atom(a0, DI);
    } else {
        hm_pass_args(first);
        append(HM_SAVE_R10);
    }
    append(HM_PUT_HEAD_R10);
    var slow = branch(CC_NE, 0);
    append(HM_PUT_HASH);
    slow = branch(CC_NE, slow);
    append(HM_PUT_EMP);
    slow = branch(CC_EQ, slow);
    append(HM_PUT_CHECK_CAP);
    slow = branch(CC_EQ, slow);
    append(HM_PUT_WRITE);
    let done = branch(ALWAYS, 0);
    resolve(slow, offset);
    append(HM_RESTORE_RDX);
    byte(0xe8);
    runtime_ref(RT_HM_PUT_FAST);
    resolve(done, offset);
}

fn hm_emit_inline_get_or(first: i64) {
    let a0 = first;
    let a1 = link[a0];
    let a2 = link[a1];
    var lazy_fb = hm_safe_atom(a2);
    if lazy_fb {
        if tag[a1] > E_NAME && hm_safe_atom(a0) {
            generate(a1);
            mov(SI, AX);
            atom(a0, DI);
        } else if hm_safe_atom(a0) && hm_safe_atom(a1) {
            atom(a0, DI);
            atom(a1, SI);
        } else {
            hm_pass_args(first);
            append(HM_SAVE_R10);
            lazy_fb = false;
        }
    } else {
        hm_pass_args(first);
        append(HM_SAVE_R10);
    }
    append(HM_HASH_COMMON);
    append(HM_GET_PROBE);
    var slow = branch(CC_EQ, 0);
    append(HM_GET_HIT1);
    let try_m2 = branch(CC_NE, 0);
    append(HM_GET_LOADVAL);
    var done = branch(ALWAYS, 0);
    // Out-of-line 2nd tag-match check eliminates ~95% of false-tag slow calls.
    resolve(try_m2, offset);
    append(HM_M2_STEP);
    slow = branch(CC_EQ, slow);
    append(HM_GET_HIT1);
    slow = branch(CC_NE, slow);
    append(HM_GET_LOADVAL);
    done = branch(ALWAYS, done);
    resolve(slow, offset);
    if lazy_fb {
        atom(a2, DX);
    } else {
        append(HM_RESTORE_RDX);
    }
    byte(0xe8);
    runtime_ref(RT_HM_GET_OR_FAST);
    resolve(done, offset);
}

fn hm_emit_inline_contains() {
    append(HM_HASH_COMMON);
    append(HM_GET_PROBE);
    var slow = branch(CC_EQ, 0);
    append(HM_GET_HIT1);
    let try_m2 = branch(CC_NE, 0);
    append(HM_RET_ONE);
    var done = branch(ALWAYS, 0);
    resolve(try_m2, offset);
    append(HM_M2_STEP);
    slow = branch(CC_EQ, slow);
    append(HM_GET_HIT1);
    slow = branch(CC_NE, slow);
    append(HM_RET_ONE);
    done = branch(ALWAYS, done);
    resolve(slow, offset);
    byte(0xe8);
    runtime_ref(RT_HM_CONTAINS_FAST);
    resolve(done, offset);
}

fn hm_emit_inline_remove() {
    append(HM_HASH_COMMON);
    append(HM_GET_PROBE);
    var slow = branch(CC_EQ, 0);
    append(HM_REM_HIT1);
    let try_m2 = branch(CC_NE, 0);
    append(HM_REM_WRITE);
    var done = branch(ALWAYS, 0);
    resolve(try_m2, offset);
    append(HM_M2_STEP);
    slow = branch(CC_EQ, slow);
    append(HM_REM_HIT1);
    slow = branch(CC_NE, slow);
    append(HM_REM_WRITE);
    done = branch(ALWAYS, done);
    resolve(slow, offset);
    byte(0xe8);
    runtime_ref(RT_HM_REMOVE_FAST);
    resolve(done, offset);
}

fn hm_accel_call(n: i64) -> bool {
    if scalar_only || compact_vec {
        return false;
    }
    if !hm_abi_checked {
        hm_resolve_abi();
    }
    if hm_struct_ty == 0 || !hm_sealed {
        return false;
    }
    let f = binding[n];
    var kind = 0;
    if f == hm_put_fn {
        kind = 1;
    } else if f == hm_get_or_fn {
        kind = 2;
    } else if f == hm_contains_fn {
        kind = 3;
    } else if f == hm_remove_fn {
        kind = 4;
    } else {
        return false;
    }
    save_volatile();
    if kind == 1 {
        hm_emit_inline_put(left[n]);
    } else if kind == 2 {
        hm_emit_inline_get_or(left[n]);
    } else if kind == 3 {
        hm_pass_args(left[n]);
        hm_emit_inline_contains();
    } else {
        hm_pass_args(left[n]);
        hm_emit_inline_remove();
    }
    restore_volatile();
    return true;
}
