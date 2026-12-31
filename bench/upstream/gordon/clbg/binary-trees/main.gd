// CLBG binary-trees: per-node heap-allocated binary tree build, walk, and reclaim.
// Ported from anomalyco/blood-benchmarks (ea998302e1b75bf83ada955fad752a2c7487bb68)
// benches/clbg-kernels/binary-trees/{main.blood,c/main.c}.
//
// Tier: strict-1to1-per-node-alloc (separate from binary-trees-arena).
// Every tree node including leaves allocates a distinct recursive enum cell
// (2^(depth + 1) - 1 allocations per tree, no leaf elision): Leaf is 1 word
// (16 B aligned) and Node(left, right) is 3 words (32 B aligned), averaging
// 24 B/node across a full binary tree. Because Gordon has no per-node free or
// GC, temporary trees are reclaimed via explicit region scopes (`arena`).

const DEFAULT_N: i64 = 16;
const MIN_DEPTH: i64 = 4;
const MAX_N: u64 = 60u64;

struct ParseU64 { status: i64, value: u64, }

enum Tree { Leaf, Node(Tree, Tree), }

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

fn bottom_up_tree(depth: i64) -> Tree {
    if depth == 0 {
        return Leaf();
    }
    let d = depth - 1;
    return Node(bottom_up_tree(d), bottom_up_tree(d));
}

fn item_check(t: Tree) -> i64 {
    match t {
        Leaf => {
            return 1;
        }
        Node(left, right) => {
            return 1 + item_check(left) + item_check(right);
        }
    }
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
            eprint("error: N out of range: ");
            eprintln(raw);
            return 2;
        }
        n = i64(parsed.value);
    }

    let max_depth = if MIN_DEPTH + 2 > n { MIN_DEPTH + 2 } else { n };
    let stretch_depth = max_depth + 1;

    var stretch_check = 0;
    arena {
        let stretch = bottom_up_tree(stretch_depth);
        stretch_check = item_check(stretch);
    }
    print("stretch tree of depth ");
    print(stretch_depth);
    print("\t check: ");
    println(stretch_check);

    let long_lived = bottom_up_tree(max_depth);

    var depth = MIN_DEPTH;
    while depth <= max_depth {
        let iterations = 1 << (max_depth - depth + MIN_DEPTH);
        var check = 0;
        for i in 0..iterations {
            arena {
                let t = bottom_up_tree(depth);
                check = check + item_check(t);
            }
        }
        print(iterations);
        print("\t trees of depth ");
        print(depth);
        print("\t check: ");
        println(check);
        depth = depth + 2;
    }

    let long_check = item_check(long_lived);
    print("long lived tree of depth ");
    print(max_depth);
    print("\t check: ");
    println(long_check);
    return 0;
}
