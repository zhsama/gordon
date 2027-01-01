// London road-network Dijkstra solver in Grace (v0.5.2, zero-LLVM native ELF)
// Modes:
//   spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>
//   bench <graph> <src> <dst> <warmups> <runs> <warm|alloc>
//   dump  <graph> <src> <dst> <out_path>

use std.fs
use std.io
use std.str
use std.sys
use std.time

const GRAPH_MAGIC: i64 = 0x31465247 // "GRF1" little-endian
const NODE_MASK:   i64 = 0xFFFFFFFF

struct Graph {
    n_nodes: i64,
    n_edges: i64,
    off_offsets: i64,
    off_targets: i64,
    off_weights: i64,
    raw: Bytes,
}

fn load_graph(path: str) -> Graph with fs.Read {
    let raw = fs.read_bytes(path)
    assert raw.len() >= 16, "graph file too small"
    let magic = raw.read_u32_le(0)
    assert magic == GRAPH_MAGIC, "invalid graph magic"
    let n_nodes = raw.read_u32_le(4)
    let n_edges = raw.read_u32_le(8)
    let off_offsets: i64 = 16
    let off_targets: i64 = off_offsets + (n_nodes + 1) * 4
    let off_weights: i64 = off_targets + n_edges * 4
    let expected: i64 = off_weights + n_edges * 4
    assert raw.len() >= expected, "truncated graph file"

    Graph {
        n_nodes: n_nodes,
        n_edges: n_edges,
        off_offsets: off_offsets,
        off_targets: off_targets,
        off_weights: off_weights,
        raw: raw,
    }
}

fn solve_dijkstra(
    g: Graph,
    src: i64,
    dst: i64,
    mut dist: Bytes,
    mut prev: Vec[u32],
    mut heap: Vec[i64],
    clear_dist: bool,
    cp_interval: i64,
    t_origin: i64,
    mut out_stats: Vec[i64],
    mut cp_counts: Vec[i64],
    mut cp_times: Vec[i64]
) {
    let raw = g.raw
    let off_offsets = g.off_offsets
    let off_targets = g.off_targets
    let off_weights = g.off_weights

    cp_counts.clear()
    cp_times.clear()

    let t0 = time.now_ns()
    if clear_dist {
        dist.fill(0)
    }

    // Distance encoding: 0 = unvisited, dist[src] = 1 (actual distance = d - 1).
    dist.write_u32_le(src << 2, 1)
    prev[src] = src
    let start_key: i64 = (1 << 32) | src
    if heap.len() == 0 {
        heap.push(start_key)
    } else {
        heap[0] = start_key
    }
    var hlen: i64 = 1

    var settled: i64 = 0
    var found_dist: i64 = 0
    // settled starts at 1, so next_cp == 0 disables checkpoints without an extra branch.
    var next_cp: i64 = if cp_interval > 0 { cp_interval } else { 0 }

    let t_search = time.now_ns()

    while hlen > 0 {
        let top = heap[0]
        hlen -= 1
        if hlen > 0 {
            let last = heap[hlen]
            var idx: i64 = 0
            while true {
                var child = (idx << 1) + 1
                if child >= hlen { break }
                var cval = heap[child]
                let right = child + 1
                if right < hlen {
                    let rval = heap[right]
                    if rval < cval {
                        child = right
                        cval = rval
                    }
                }
                if last <= cval { break }
                heap[idx] = cval
                idx = child
            }
            heap[idx] = last
        }

        let d = top >> 32
        let u = top & NODE_MASK
        if d != dist.read_u32_le(u << 2) {
            continue
        }

        settled += 1
        if settled == next_cp {
            cp_counts.push(settled)
            cp_times.push(time.now_ns() - t_origin)
            next_cp += cp_interval
        }

        if u == dst {
            found_dist = d - 1
            break
        }

        var e: i64 = raw.read_u32_le(off_offsets + (u << 2))
        let e_end: i64 = raw.read_u32_le(off_offsets + ((u + 1) << 2))
        while e < e_end {
            let v: i64 = raw.read_u32_le(off_targets + (e << 2))
            let nd: i64 = d + raw.read_u32_le(off_weights + (e << 2))
            let v_off = v << 2
            let cur: i64 = dist.read_u32_le(v_off)
            if cur == 0 || nd < cur {
                dist.write_u32_le(v_off, nd)
                prev[v] = u
                let key: i64 = (nd << 32) | v
                var pos = hlen
                hlen += 1
                if hlen > heap.len() {
                    heap.push(key)
                }
                while pos > 0 {
                    let parent = (pos - 1) >> 1
                    let pval = heap[parent]
                    if pval <= key { break }
                    heap[pos] = pval
                    pos = parent
                }
                heap[pos] = key
            }
            e += 1
        }
    }

    var path_len: i64 = 0
    if dist.read_u32_le(dst << 2) != 0 {
        var cur = dst
        path_len = 1
        while cur != src {
            cur = prev[cur]
            path_len += 1
        }
    }

    let t_done = time.now_ns()

    out_stats[0] = found_dist
    out_stats[1] = settled
    out_stats[2] = path_len
    out_stats[3] = t0
    out_stats[4] = t_search
    out_stats[5] = t_done
}

fn run_alloc_once(
    g: Graph,
    src: i64,
    dst: i64,
    mut out_stats: Vec[i64],
    mut cp_counts: Vec[i64],
    mut cp_times: Vec[i64]
) {
    // Scope-owned containers are freed deterministically by RAII before returning.
    var dist = Bytes.zeroed(g.n_nodes * 4)
    var prev = Vec[u32].zeroed(g.n_nodes)
    var heap = Vec[i64].with_capacity(g.n_edges + 16)
    solve_dijkstra(g, src, dst, mut dist, mut prev, mut heap, false, 0, 0, mut out_stats, mut cp_counts, mut cp_times)
}

fn dump_trace(g: Graph, src: i64, dst: i64, out_path: str) with fs.Write {
    let n = g.n_nodes
    let raw = g.raw
    let off_offsets = g.off_offsets
    let off_targets = g.off_targets
    let off_weights = g.off_weights

    var dist = Bytes.zeroed(n * 4)
    var prev = Vec[u32].zeroed(n)
    var heap = Vec[i64].with_capacity(g.n_edges + 16)
    var settled_p = Vec[u32].with_capacity(n)
    var settled_u = Vec[u32].with_capacity(n)

    dist.write_u32_le(src << 2, 1)
    prev[src] = src
    heap.push((1 << 32) | src)
    var hlen: i64 = 1

    var found_dist: i64 = 0

    while hlen > 0 {
        let top = heap[0]
        hlen -= 1
        if hlen > 0 {
            let last = heap[hlen]
            var idx: i64 = 0
            while true {
                var child = (idx << 1) + 1
                if child >= hlen { break }
                var cval = heap[child]
                let right = child + 1
                if right < hlen {
                    let rval = heap[right]
                    if rval < cval {
                        child = right
                        cval = rval
                    }
                }
                if last <= cval { break }
                heap[idx] = cval
                idx = child
            }
            heap[idx] = last
        }

        let d = top >> 32
        let u = top & NODE_MASK
        if d != dist.read_u32_le(u << 2) {
            continue
        }

        settled_p.push(prev[u])
        settled_u.push(u)

        if u == dst {
            found_dist = d - 1
            break
        }

        var e: i64 = raw.read_u32_le(off_offsets + (u << 2))
        let e_end: i64 = raw.read_u32_le(off_offsets + ((u + 1) << 2))
        while e < e_end {
            let v: i64 = raw.read_u32_le(off_targets + (e << 2))
            let nd: i64 = d + raw.read_u32_le(off_weights + (e << 2))
            let v_off = v << 2
            let cur: i64 = dist.read_u32_le(v_off)
            if cur == 0 || nd < cur {
                dist.write_u32_le(v_off, nd)
                prev[v] = u
                let key: i64 = (nd << 32) | v
                var pos = hlen
                hlen += 1
                if hlen > heap.len() {
                    heap.push(key)
                }
                while pos > 0 {
                    let parent = (pos - 1) >> 1
                    let pval = heap[parent]
                    if pval <= key { break }
                    heap[pos] = pval
                    pos = parent
                }
                heap[pos] = key
            }
            e += 1
        }
    }

    var rpath = Vec[u32].with_capacity(256)
    if dist.read_u32_le(dst << 2) != 0 {
        var cur = dst
        while true {
            rpath.push(cur)
            if cur == src { break }
            cur = prev[cur]
        }
    }

    let settled = settled_u.len()
    let plen = rpath.len()
    var out = Bytes.with_capacity((3 + settled * 2 + plen) * 4)
    out.push_u32_le(found_dist)
    out.push_u32_le(settled)
    out.push_u32_le(plen)
    for i in 0..settled {
        out.push_u32_le(settled_p[i])
        out.push_u32_le(settled_u[i])
    }
    var pi = plen - 1
    while pi >= 0 {
        out.push_u32_le(rpath[pi])
        pi -= 1
    }

    let ok = fs.write_bytes(out_path, out)
    assert ok, "failed to write trace file"

    var sb = StringBuilder.with_capacity(96)
    sb.push_str("DUMPED dist=")
    sb.push_i64(found_dist)
    sb.push_str(" settled=")
    sb.push_i64(settled)
    sb.push_str(" path_len=")
    sb.push_i64(plen)
    io.println(sb.finish())
}

pub fn main() -> i64 with fs.Read + fs.Write {
    let t_main = time.now_ns()
    if sys.argc() < 5 {
        io.eprintln("usage: dijkstra <spawn|bench|dump> <graph> <src> <dst> [extra...]")
        return 2
    }

    let mode = sys.arg(1)
    let graph_path = sys.arg(2)
    let src = str.parse_i64_or(sys.arg(3), -1)
    let dst = str.parse_i64_or(sys.arg(4), -1)

    let g = load_graph(graph_path)
    let t_loaded = time.now_ns()

    assert src >= 0 && src < g.n_nodes, "src out of range"
    assert dst >= 0 && dst < g.n_nodes, "dst out of range"

    if str.eq(mode, "dump") {
        if sys.argc() < 6 {
            io.eprintln("usage: dijkstra dump <graph> <src> <dst> <out_path>")
            return 2
        }
        dump_trace(g, src, dst, sys.arg(5))
        return 0
    }

    var stats = Vec[i64].zeroed(8)

    if str.eq(mode, "spawn") {
        if sys.argc() < 7 {
            io.eprintln("usage: dijkstra spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>")
            return 2
        }
        let cp_interval = str.parse_i64_or(sys.arg(5), 0)
        let t_spawn = str.parse_i64_or(sys.arg(6), 0)
        let cp_cap: i64 = if cp_interval > 0 { 4096 } else { 0 }

        var cp_counts = Vec[i64].with_capacity(cp_cap)
        var cp_times = Vec[i64].with_capacity(cp_cap)
        var dist = Bytes.zeroed(g.n_nodes * 4)
        var prev = Vec[u32].zeroed(g.n_nodes)
        var heap = Vec[i64].with_capacity(g.n_edges + 16)
        solve_dijkstra(g, src, dst, mut dist, mut prev, mut heap, false, cp_interval, t_spawn, mut stats, mut cp_counts, mut cp_times)

        let t_search = stats[4]
        let t_done = stats[5]

        let n_cp = cp_counts.len()
        var sb = StringBuilder.with_capacity(256 + n_cp * 24)
        sb.push_str("RESULT dist=")
        sb.push_i64(stats[0])
        sb.push_str(" settled=")
        sb.push_i64(stats[1])
        sb.push_str(" path_len=")
        sb.push_i64(stats[2])
        sb.push_str(" startup_ns=")
        sb.push_i64(t_main - t_spawn)
        sb.push_str(" load_ns=")
        sb.push_i64(t_loaded - t_main)
        sb.push_str(" setup_ns=")
        sb.push_i64(t_search - t_loaded)
        sb.push_str(" search_start_ns=")
        sb.push_i64(t_search - t_spawn)
        sb.push_str(" search_ns=")
        sb.push_i64(t_done - t_search)
        sb.push_str(" found_ns=")
        sb.push_i64(t_done - t_spawn)
        sb.push_byte(10)

        for i in 0..n_cp {
            sb.push_str("CP ")
            sb.push_i64(cp_counts[i])
            sb.push_byte(32)
            sb.push_i64(cp_times[i])
            sb.push_byte(10)
        }
        io.print(sb.finish())
        return 0
    }

    if str.eq(mode, "bench") {
        if sys.argc() < 8 {
            io.eprintln("usage: dijkstra bench <graph> <src> <dst> <warmups> <runs> <warm|alloc>")
            return 2
        }
        let warmups = str.parse_i64_or(sys.arg(5), 0)
        let runs = str.parse_i64_or(sys.arg(6), 0)
        let submode = sys.arg(7)
        var cp_counts = Vec[i64].new()
        var cp_times = Vec[i64].new()

        if str.eq(submode, "warm") {
            var dist = Bytes.zeroed(g.n_nodes * 4)
            var prev = Vec[u32].zeroed(g.n_nodes)
            var heap = Vec[i64].with_capacity(g.n_edges + 16)
            for _ in 0..warmups {
                solve_dijkstra(g, src, dst, mut dist, mut prev, mut heap, true, 0, 0, mut stats, mut cp_counts, mut cp_times)
            }
            var sb = StringBuilder.with_capacity(runs * 112 + 64)
            for r in 0..runs {
                solve_dijkstra(g, src, dst, mut dist, mut prev, mut heap, true, 0, 0, mut stats, mut cp_counts, mut cp_times)
                let t0 = stats[3]
                let t_search = stats[4]
                let t_done = stats[5]
                sb.push_str("RUN ")
                sb.push_i64(r)
                sb.push_str(" dist=")
                sb.push_i64(stats[0])
                sb.push_str(" settled=")
                sb.push_i64(stats[1])
                sb.push_str(" path_len=")
                sb.push_i64(stats[2])
                sb.push_str(" setup_ns=")
                sb.push_i64(t_search - t0)
                sb.push_str(" search_ns=")
                sb.push_i64(t_done - t_search)
                sb.push_str(" total_ns=")
                sb.push_i64(t_done - t0)
                sb.push_byte(10)
            }
            io.print(sb.finish())
            return 0
        }

        if str.eq(submode, "alloc") {
            for _ in 0..warmups {
                run_alloc_once(g, src, dst, mut stats, mut cp_counts, mut cp_times)
            }
            var sb = StringBuilder.with_capacity(runs * 112 + 64)
            for r in 0..runs {
                let t0 = time.now_ns()
                run_alloc_once(g, src, dst, mut stats, mut cp_counts, mut cp_times)
                let t_end = time.now_ns()
                let t_search = stats[4]
                sb.push_str("RUN ")
                sb.push_i64(r)
                sb.push_str(" dist=")
                sb.push_i64(stats[0])
                sb.push_str(" settled=")
                sb.push_i64(stats[1])
                sb.push_str(" path_len=")
                sb.push_i64(stats[2])
                sb.push_str(" setup_ns=")
                sb.push_i64(t_search - t0)
                sb.push_str(" search_ns=")
                sb.push_i64(t_end - t_search)
                sb.push_str(" total_ns=")
                sb.push_i64(t_end - t0)
                sb.push_byte(10)
            }
            io.print(sb.finish())
            return 0
        }

        io.eprintln("unknown bench submode (expected warm or alloc)")
        return 2
    }

    io.eprintln("unknown mode (expected spawn, bench, or dump)")
    2
}
