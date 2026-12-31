// CLBG binary-trees-arena: idiomatic-safe flat array arena variant.
// Ported from anomalyco/blood-benchmarks (ea998302e1b75bf83ada955fad752a2c7487bb68)
// benches/clbg-kernels/binary-trees-arena/{main.blood,c_arena.c,bench.toml}.
//
// Tier: idiomatic-safe (separate from strict-1to1-per-node-alloc binary-trees).
// Layout and rules matching c_arena.c and main.blood:
// - 8 bytes per node (two interleaved u32 child indices in a single flat vec32,
//   4-byte element alignment, NONE = 0xffff_ffff leaf sentinel).
// - 1 heap allocation per tree of 2 * (2^(depth + 1) - 1) u32 slots storing all
//   2^(depth + 1) - 1 nodes including leaves (no leaf elision).
// - Post-order recursive build_node and recursive item_check, released in one
//   region reset (`arena`) per temporary tree.

const NONE: i64 = 0xffff_ffff;
const MIN_DEPTH: i64 = 4;
const DEFAULT_N: i64 = 16;

// stretch_depth = max_depth + 1. At depth 31, 2^32 - 1 nodes use u32 indices
// 0..=0xffff_fffe, staying strictly below NONE.
const MAX_N: u64 = 30u64;

struct ParseU64 { status: i64, value: u64, }

struct Tree { nodes: vec32, root: i64, }

fn parse_u64_strict(s: str) -> ParseU64 {
    let n = len(s);
    if n == 0 {
        return ParseU64(1, 0u64);
    }
    var acc = 0u64;
    var overflow = false;
    let cutoff = 0xffff_ffff_ffff_ffffu64 / 10u64;
    for i in 0..n {
        let ch = s[i];
        if ch < '0' || ch > '9' {
            return ParseU64(1, 0u64);
        }
        let d = u64(ch - '0');
        if acc > cutoff || (acc == cutoff && d > 5u64) {
            overflow = true;
        } else {
            acc = acc * 10u64 + d;
        }
    }
    if overflow {
        return ParseU64(2, 0u64);
    }
    return ParseU64(0, acc);
}

fn node_count(depth: i64) -> i64 {
    return (1 << (depth + 1)) - 1;
}

fn build_node(nodes: vec32, cursor: vec, depth: i64) -> i64 {
    if depth == 0 {
        let idx = cursor[0];
        cursor[0] = idx + 1;
        let off = idx << 1;
        nodes[off] = NONE;
        nodes[off + 1] = NONE;
        return idx;
    }
    let d = depth - 1;
    let left = build_node(nodes, cursor, d);
    let right = build_node(nodes, cursor, d);
    let idx = cursor[0];
    cursor[0] = idx + 1;
    let off = idx << 1;
    nodes[off] = left;
    nodes[off + 1] = right;
    return idx;
}

fn bottom_up_tree(depth: i64, cursor: vec) -> Tree {
    let count = node_count(depth);
    let nodes = vec32(count << 1);
    cursor[0] = 0;
    let root = build_node(nodes, cursor, depth);
    return Tree(nodes, root);
}

fn item_check(nodes: vec32, idx: i64) -> i64 {
    let off = idx << 1;
    let left = nodes[off];
    if left == NONE {
        return 1;
    }
    return 1 + item_check(nodes, left) + item_check(nodes, nodes[off + 1]);
}

fn main() -> i64 {
    var n = DEFAULT_N;
    if argc() > 1 {
        let raw = arg(1);
        let parsed = parse_u64_strict(raw);
        if parsed.status == 1 {
            eprint("error: invalid N: ");
            eprintln(raw);
            return 2;
        }
        if parsed.status == 2 || parsed.value > MAX_N {
            eprint("error: N out of range (max 30): ");
            eprintln(raw);
            return 2;
        }
        n = i64(parsed.value);
    }

    let max_depth = if MIN_DEPTH + 2 > n { MIN_DEPTH + 2 } else { n };
    let stretch_depth = max_depth + 1;
    let cursor = vec(1);

    var stretch_check = 0;
    arena {
        let stretch = bottom_up_tree(stretch_depth, cursor);
        stretch_check = item_check(stretch.nodes, stretch.root);
    }
    print("stretch tree of depth ");
    print(stretch_depth);
    print("\t check: ");
    println(stretch_check);

    let long_lived = bottom_up_tree(max_depth, cursor);

    var depth = MIN_DEPTH;
    while depth <= max_depth {
        let iterations = 1 << (max_depth - depth + MIN_DEPTH);
        var check = 0;
        for i in 0..iterations {
            arena {
                let t = bottom_up_tree(depth, cursor);
                check = check + item_check(t.nodes, t.root);
            }
        }
        print(iterations);
        print("\t trees of depth ");
        print(depth);
        print("\t check: ");
        println(check);
        depth = depth + 2;
    }

    let long_check = item_check(long_lived.nodes, long_lived.root);
    print("long lived tree of depth ");
    print(max_depth);
    print("\t check: ");
    println(long_check);
    return 0;
}
