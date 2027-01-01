// Call-aware interval DP register grouping and first-fit frame compaction for
// x86-64 ELF functions.
var frame_compacted: bool = false;
var frame_slots: vec32 = vec32(0);
var slot_mask: buf = buf(0);
var slot_busy: vec32 = vec32(0);

var local_group: buf = buf(0);
var dp_scores: vec = vec(0);
var group_calls: vec = vec(0);
var group_cs: buf = buf(0);
var group_phys: buf = buf(0);
var whole_calls: i64 = 0;
var dp_whole: i64 = 0;
var fp_bonus: i64 = 0;

// Compute the best single function-wide binding or disjoint interval set.
fn score_dp(count: i64, volatile_mode: bool) -> i64 {
    dp_whole = -1;
    var best_whole = 0;
    let whole_penalty = if volatile_mode { 2 * whole_calls - fp_bonus } else { 0 };
    var idx = count;
    while idx > 0 {
        idx = idx - 1;
        if live_start[idx] == 0 && local_group[idx] == 0 && !coalesced_alias(
            local_ids[scan_first + idx]
        ) {
            let freq = frequency[scan_first + idx];
            if freq != 0 {
                let w = freq - whole_penalty;
                if w > best_whole {
                    best_whole = w;
                    dp_whole = idx;
                }
            }
        }
    }
    if scoped_count == 0 {
        return best_whole;
    }
    let m = scan_pos;
    if m + 2 > len(dp_scores) {
        dp_scores = vec(grow_capacity(len(dp_scores), m + 2));
    }
    dp_scores[m + 1] = 0;
    var k = scoped_count - 1;
    var p = m;
    while p >= 1 {
        var best = dp_scores[p + 1];
        while k >= 0 && live_start[scan_order[k]] == p {
            let cur = scan_order[k];
            if local_group[cur] == 0 {
                let freq = frequency[scan_first + cur];
                if freq != 0 && (!volatile_mode || block_calls[cur] >= 0) {
                    let w = if volatile_mode {
                        freq + fp_bonus - 2 * block_calls[cur]
                    } else {
                        freq
                    };
                    if w > 0 {
                        let cand = w + dp_scores[live_end[cur] + 1];
                        if cand > best {
                            best = cand;
                        }
                    }
                }
            }
            k = k - 1;
        }
        dp_scores[p] = best;
        p = p - 1;
    }
    if best_whole >= dp_scores[1] {
        return best_whole;
    }
    dp_whole = -1;
    return dp_scores[1];
}

fn commit_group(gid: i64, volatile_mode: bool, in_cs: i64) -> i64 {
    group_cs[gid] = in_cs;
    if dp_whole >= 0 {
        local_group[dp_whole] = gid + 1;
        group_calls[gid] = whole_calls;
        return 1;
    }
    var taken = 0;
    var calls = 0;
    var p = 1;
    var k = 0;
    while p <= scan_pos {
        while k < scoped_count && live_start[scan_order[k]] < p {
            k = k + 1;
        }
        if dp_scores[p] == dp_scores[p + 1] {
            p = p + 1;
        } else {
            var chosen = -1;
            while k < scoped_count && live_start[scan_order[k]] == p {
                let cur = scan_order[k];
                if local_group[cur] == 0 {
                    let freq = frequency[scan_first + cur];
                    if freq != 0 && (!volatile_mode || block_calls[cur] >= 0) {
                        let w = if volatile_mode {
                            freq + fp_bonus - 2 * block_calls[cur]
                        } else {
                            freq
                        };
                        if w > 0 && w + dp_scores[live_end[cur] + 1] == dp_scores[p] {
                            chosen = cur;
                            break;
                        }
                    }
                }
                k = k + 1;
            }
            local_group[chosen] = gid + 1;
            taken = taken + 1;
            if block_calls[chosen] < 0 {
                calls = -1;
            } else if calls >= 0 {
                calls = calls + block_calls[chosen];
            }
            p = live_end[chosen] + 1;
        }
    }
    group_calls[gid] = calls;
    return taken;
}

fn assign_register_groups(
    f: i64,
    active_count: i64,
    alias_count: i64,
    param_count: i64,
    stacked: bool
) {
    let first = scan_first;
    let count = scan_end - first + 1;
    whole_calls = scan_calls + 2 * bit(slot[f] > frame_sizes[val[f]]);
    // Avoid opening a frame pointer purely to spill one or two bindings across
    // a single call when no non-local slots or stack parameters exist.
    fp_bonus = if !stacked && slot[f] == count && active_count + alias_count == count {
        2
    } else {
        0
    };
    var remaining = active_count;
    var group_count = 0;
    var cs_used = 0;
    var vol_used = 0;
    while group_count < len(BANK) && remaining > 0 {
        if cs_used < 4 {
            if score_dp(count, false) <= 0 {
                break;
            }
            remaining = remaining - commit_group(group_count, false, 1);
            cs_used = cs_used + 1;
            group_count = group_count + 1;
        } else {
            var demote = -1;
            var g = 0;
            while g < group_count {
                if group_cs[g] != 0 && group_calls[g] >= 0 {
                    if demote < 0 || group_calls[g] < group_calls[demote] {
                        demote = g;
                    }
                }
                g = g + 1;
            }
            if demote >= 0 && group_calls[demote] == 0 {
                if score_dp(count, false) <= 0 {
                    break;
                }
                remaining = remaining - commit_group(group_count, false, 1);
                if group_calls[group_count] == 0 {
                    group_cs[group_count] = 0;
                } else {
                    group_cs[demote] = 0;
                }
                vol_used = vol_used + 1;
                group_count = group_count + 1;
                continue;
            }
            let gain_vol = score_dp(count, true);
            var gain_demote = 0;
            if demote >= 0 {
                gain_demote = score_dp(count, false) - 2 * group_calls[demote];
            }
            if gain_vol <= 0 && gain_demote <= 0 {
                break;
            }
            if gain_demote > gain_vol {
                group_cs[demote] = 0;
                remaining = remaining - commit_group(group_count, false, 1);
            } else {
                if demote >= 0 {
                    score_dp(count, true);
                }
                remaining = remaining - commit_group(group_count, true, 0);
            }
            vol_used = vol_used + 1;
            group_count = group_count + 1;
        }
    }
    let vol_limit = if !stacked && param_count > 4 && vol_used <= 2 { 2 } else { 4 };
    var g = 0;
    while g < group_count && vol_used < vol_limit {
        if group_cs[g] != 0 && group_calls[g] == 0 {
            group_cs[g] = 0;
            cs_used = cs_used - 1;
            vol_used = vol_used + 1;
        }
        g = g + 1;
    }
    g = 0;
    while g < group_count {
        if group_cs[g] != 0 {
            group_phys[g] = BANK[saved_count];
            saved_count = saved_count + 1;
        } else {
            group_phys[g] = BANK[4 + register_count];
            register_count = register_count + 1;
        }
        g = g + 1;
    }
    var idx = 0;
    while idx < count {
        let gid = local_group[idx];
        let d = local_ids[first + idx];
        if gid != 0 {
            registers[d] = group_phys[gid - 1];
        }
        if live_start[idx] == 0 && !coalesced_alias(d) {
            keep_register(d);
        }
        idx = idx + 1;
    }
}

// Leaves hold inclusive live ends in stack-slot order. Each parent records
// the earliest end in its subtree, so first-fit can skip entire busy ranges.
fn occupy_slot(leaf: i64, end: i64) {
    var node = leaf;
    var earliest = end;
    while slot_busy[node] != earliest {
        slot_busy[node] = earliest;
        if node == 1 {
            return;
        }
        let sibling = slot_busy[node ^ 1];
        if sibling < earliest {
            earliest = sibling;
        }
        node = node >> 1;
    }
}

// Keep struct old(r) snapshots at their original offsets because effects.gd
// computes field addresses directly from slot[effect]. Pack all other spilled
// locals by interval first-fit and keep multi-word non-local runs contiguous.
fn compact_frame(f: i64, first: i64, count: i64, param_count: i64, stacked: bool) {
    let total = slot[f];
    if total == 0 {
        frame_compacted = false;
        return;
    }
    var base = 1;
    while base < total {
        base = base * 2;
    }
    if total >= len(frame_slots) {
        let cap = if base < 32 { 32 } else { base };
        frame_slots = vec32(cap + 1);
        slot_mask = buf(cap + 1);
        slot_busy = vec32(cap * 2);
    }
    var s = 0;
    while s < base {
        frame_slots[s + 1] = 0;
        slot_mask[s + 1] = 0;
        slot_busy[s] = 0;
        slot_busy[base + s] = 0;
        s = s + 1;
    }
    var max_pinned = 0;
    var rule = find_rule(f, S_MODIFIES);
    while rule != 0 {
        let base_slot = slot[rule];
        if base_slot != 0 {
            let t = ty[binding[left[rule]]];
            if t >= USER_NAME {
                let span = list_size(left[items[t]]);
                var k = 0;
                while k <= span {
                    slot_mask[base_slot + k] = 2;
                    frame_slots[base_slot + k] = base_slot + k;
                    occupy_slot(base + base_slot + k - 1, 0x7fffffff);
                    k = k + 1;
                }
                if base_slot + span > max_pinned {
                    max_pinned = base_slot + span;
                }
            }
        }
        rule = next_effect(rule);
    }
    var idx = 0;
    while idx < count {
        let d = local_ids[first + idx];
        if slot[d] == 0 {
            slot[d] = idx + 1;
        }
        slot_mask[slot[d]] = slot_mask[slot[d]] | 1;
        idx = idx + 1;
    }
    var words = 0;
    var k = 0;
    while k < scoped_count {
        idx = scan_order[k];
        let d = local_ids[first + idx];
        if registers[d] == 0 {
            let start = live_start[idx];
            var node = 1;
            while node < base {
                node = node * 2;
                if slot_busy[node] >= start {
                    node = node + 1;
                }
            }
            occupy_slot(node, live_end[idx]);
            let w = node - base + 1;
            frame_slots[slot[d]] = w;
            if w > words {
                words = w;
            }
        }
        k = k + 1;
    }
    // Whole-function spills only use slots untouched by the interval pass.
    var free_slot = base;
    idx = 0;
    while idx < count {
        let d = local_ids[first + idx];
        if (scoped_count == 0 || live_start[idx] == 0) && !coalesced_alias(d) && !(
            stacked && idx < param_count
        ) && registers[d] == 0 {
            while slot_busy[free_slot] != 0 {
                free_slot = free_slot + 1;
            }
            let w = free_slot - base + 1;
            free_slot = free_slot + 1;
            frame_slots[slot[d]] = w;
            if w > words {
                words = w;
            }
        }
        idx = idx + 1;
    }
    var contig = if words > max_pinned { words } else { max_pinned };
    s = 1;
    while s <= total {
        if slot_mask[s] == 0 {
            contig = contig + 1;
            frame_slots[s] = contig;
        }
        s = s + 1;
    }
    if contig > total {
        frame_compacted = false;
        return;
    }
    frame_compacted = true;
    slot[f] = contig;
}

fn coalesce_aliases(first: i64, count: i64) {
    var idx = 0;
    while idx < count {
        let d = local_ids[first + idx];
        if coalesced_alias(d) {
            let origin = binding[left[d]];
            registers[d] = registers[origin];
            slot[d] = slot[origin];
        }
        idx = idx + 1;
    }
}
