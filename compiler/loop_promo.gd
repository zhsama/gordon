// Range bound coalescing and SI/DI loop-scoped register promotion for the
// Linux x86-64 ELF backend. Only SI and DI are borrowed, and only when every
// expression in the loop passes the positive inline_budget whitelist (no calls,
// matches, quantifiers, or string equality) and no reroll sequence is present.

// Coalesce a range loop's immutable $bound temporary with its source binding
// when the source cannot change and shares the same frame addressing convention.
fn bound_alias(d: i64) -> bool {
    if scalar_only || parallel_workers > 1 || tag[d] != S_LET || extra[d] != 0 {
        return false;
    }
    let loop = link[d];
    if tag[loop] != S_WHILE || val[loop] == 0 {
        return false;
    }
    if binding[right[left[loop]]] != d {
        return false;
    }
    let init = left[d];
    if tag[init] != E_NAME {
        return false;
    }
    let origin = binding[init];
    if tag[origin] != S_LET && tag[origin] != D_PARAM {
        return false;
    }
    if range_alias(origin) {
        return false;
    }
    // Stacked parameters live above RBP; a coalesced S_LET would address below RBP.
    if stack_params != 0 && tag[origin] == D_PARAM {
        return false;
    }
    return true;
}

fn coalesced_alias(d: i64) -> bool {
    return range_alias(d) || bound_alias(d);
}

// Bit 0 records SI and bit 1 records DI claimed by loop_registers.
var loop_reg_mask: i64 = 0;

// The body runs after any vector prefix and its own declarations die before
// the backedge. Apply the leaf emitter's clobber check to each expression
// before borrowing the first two argument registers for spilled locals.
// Return the first unused register for a guarded range's address calculations.
fn loop_registers(first: i64, guarded: bool, assign: bool) -> i64 {
    loop_reg_mask = 0;
    if scalar_only || (!guarded && !frame_pointer) {
        return 0;
    }
    var best = 0;
    var next = 0;
    var n = first;
    while n != 0 {
        var stmt = n;
        if guarded && tag[n] == S_IF {
            stmt = right[n];
            if tag[stmt] != S_SET || link[stmt] != 0 || extra[n] != 0 {
                return 0;
            }
            if inline_budget(left[n], nodes, false) < 0 {
                return 0;
            }
        }
        let k = tag[stmt];
        if k != S_LET && k != S_VAR && k != S_SET {
            return 0;
        }
        let a = left[stmt];
        if inline_budget(a, nodes, false) < 0 || inline_budget(right[stmt], nodes, false) < 0 {
            return 0;
        }
        if k == S_SET {
            // Recovering a run of repeated assignments uses both SI and DI.
            let following = link[stmt];
            if tag[a] == E_NAME && tag[following] == S_SET && refers(left[following], binding[a]) {
                return 0;
            }
        } else if registers[n] == 0 && frequency[binding[n]] != 0 {
            let score = frequency[binding[n]];
            if score >= frequency[binding[best]] {
                next = best;
                best = n;
            } else if score >= frequency[binding[next]] {
                next = n;
            }
        }
        n = link[n];
    }
    if !assign {
        return SI;
    }
    if best != 0 {
        registers[best] = SI;
        loop_reg_mask = 1;
    }
    if next != 0 {
        registers[next] = DI;
        loop_reg_mask = 3;
        return 0;
    }
    return if best == 0 { SI } else { DI };
}

const PROMO_CAP: i64 = 32;
var promo_cand: vec32 = vec32(PROMO_CAP);
var promo_score: vec32 = vec32(PROMO_CAP);
var promo_mod: buf = buf(PROMO_CAP);
var promo_local: buf = buf(PROMO_CAP);
var promo_cands: i64 = 0;
var promo_local_min: i64 = 0;
var promo_allow_locals: bool = false;

var promo_decl: vec32 = vec32(2);
var promo_reg: buf = buf(2);
var promo_dirty: buf = buf(2);
var promo_count: i64 = 0;

// Classify body-locals structurally via lexical binding order: every binding
// introduced inside the loop has binding[d] >= promo_local_min, whereas every
// outer binding in scope precedes it.
fn promo_note(d: i64, weight: i64, written: bool, is_local: bool, item: i64, cursor: i64) {
    if d == 0 || d == item || d == cursor || registers[d] != 0 {
        return;
    }
    if tag[d] != S_LET && tag[d] != S_VAR && tag[d] != D_PARAM {
        return;
    }
    if coalesced_alias(d) {
        return;
    }
    let body_local = is_local || binding[d] >= promo_local_min;
    if body_local && !promo_allow_locals {
        return;
    }
    var i = 0;
    while i < promo_cands {
        if promo_cand[i] == d {
            promo_score[i] = promo_score[i] + weight;
            if written {
                promo_mod[i] = 1;
            }
            return;
        }
        i = i + 1;
    }
    // Only top-level body declarations enter as body-local candidates; reads of
    // branch-local declarations inside S_IF arms must not be misclassified.
    if body_local && !is_local {
        return;
    }
    if promo_cands < PROMO_CAP {
        promo_cand[promo_cands] = d;
        promo_score[promo_cands] = weight;
        promo_mod[promo_cands] = if written { 1 } else { 0 };
        promo_local[promo_cands] = if body_local { 1 } else { 0 };
        promo_cands = promo_cands + 1;
    }
}

fn promo_scan_expr(n: i64, item: i64, cursor: i64) {
    if n == 0 {
        return;
    }
    let k = tag[n];
    if k == E_NAME {
        promo_note(binding[n], 1, false, false, item, cursor);
        return;
    }
    if k == E_UNARY || k == E_FIELD {
        promo_scan_expr(left[n], item, cursor);
        return;
    }
    if k == E_BINARY {
        promo_scan_expr(left[n], item, cursor);
        promo_scan_expr(right[n], item, cursor);
        return;
    }
    if k == E_INDEX {
        // Shifted range bases already hold base + offset in SI/DI.
        if registers[n] != 0 {
            return;
        }
        promo_scan_expr(left[n], item, cursor);
        promo_scan_expr(right[n], item, cursor);
        return;
    }
    if k == E_CALL {
        var a = left[n];
        while a != 0 {
            promo_scan_expr(a, item, cursor);
            a = link[a];
        }
    }
}

fn promo_scan_block(first: i64, item: i64, cursor: i64, top_level: bool) -> bool {
    var n = first;
    while n != 0 {
        let k = tag[n];
        if k == S_LET || k == S_VAR {
            let a = left[n];
            if inline_budget(a, nodes, false) < 0 {
                return false;
            }
            promo_scan_expr(a, item, cursor);
            if binding[n] < promo_local_min {
                promo_local_min = binding[n];
            }
            if top_level && promo_allow_locals && registers[n] == 0 {
                promo_note(n, 2, false, true, item, cursor);
            }
        } else if k == S_SET {
            let a = left[n];
            let b = right[n];
            if inline_budget(a, nodes, false) < 0 || inline_budget(b, nodes, false) < 0 {
                return false;
            }
            promo_scan_expr(b, item, cursor);
            if tag[a] == E_NAME {
                let following = link[n];
                if tag[following] == S_SET && refers(left[following], binding[a]) {
                    return false;
                }
                promo_note(binding[a], 2, true, false, item, cursor);
            } else {
                promo_scan_expr(a, item, cursor);
            }
        } else if k == S_IF {
            if inline_budget(left[n], nodes, false) < 0 {
                return false;
            }
            promo_scan_expr(left[n], item, cursor);
            if !promo_scan_block(right[n], item, cursor, false) {
                return false;
            }
            if extra[n] != 0 && !promo_scan_block(extra[n], item, cursor, false) {
                return false;
            }
        } else {
            return false;
        }
        n = link[n];
    }
    return true;
}

// Promote up to two hottest spilled locals (body-locals or outer variables)
// into free SI/DI across a call-free, single-exit innermost loop.
fn begin_loop_promotion(loop: i64, first: i64, entered: bool, filter: i64) -> bool {
    promo_count = 0;
    if scalar_only || !frame_pointer || slot[loop] != 0 || extra[loop] != 0 || filter != 0 || histogram_call != 0 {
        return false;
    }
    let used_mask = if entered { guarded_reg_mask } else { 0 };
    if used_mask == 3 || inline_budget(left[loop], nodes, false) < 0 {
        return false;
    }
    let item = val[loop];
    let cursor = if item != 0 { binding[left[item]] } else { 0 };
    promo_cands = 0;
    promo_local_min = if item != 0 { binding[item] } else { 0x7fffffff };
    promo_allow_locals = !entered;
    promo_scan_expr(left[loop], item, cursor);
    if !promo_scan_block(first, item, cursor, true) {
        return false;
    }
    var reg_slot = 0;
    while reg_slot < 2 {
        if (used_mask & (1 << reg_slot)) == 0 {
            var best = -1;
            var i = 0;
            while i < promo_cands {
                if promo_score[i] > 0 && (best < 0 || promo_score[i] > promo_score[best]) {
                    best = i;
                }
                i = i + 1;
            }
            if best < 0 {
                break;
            }
            let d = promo_cand[best];
            let reg = if reg_slot == 0 { SI } else { DI };
            let is_local = promo_local[best] != 0;
            promo_score[best] = 0;
            if !is_local {
                read_value(d, reg);
            }
            registers[d] = reg;
            promo_decl[promo_count] = d;
            promo_reg[promo_count] = reg;
            promo_dirty[promo_count] = if !is_local && promo_mod[best] != 0 { 1 } else { 0 };
            promo_count = promo_count + 1;
        }
        reg_slot = reg_slot + 1;
    }
    return promo_count != 0;
}

fn end_loop_promotion() {
    var i = 0;
    while i < promo_count {
        let d = promo_decl[i];
        registers[d] = 0;
        if promo_dirty[i] != 0 {
            save_value(d, promo_reg[i]);
        }
        i = i + 1;
    }
    promo_count = 0;
}
