// London road-network Dijkstra solver in Gordon (native x86-64 ELF)
// Modes:
//   spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>
//   bench <graph> <src> <dst> <warmups> <runs> <warm|alloc>
//   dump  <graph> <src> <dst> <out_path>

fn read_u32(s: str, off: i64) -> i64 {
    return s[off] | (s[off + 1] << 8) | (s[off + 2] << 16) | (s[off + 3] << 24);
}

struct Graph {
    n_nodes: i64,
    n_edges: i64,
    tgt_base: i64,
    wgt_base: i64,
    raw: str,
}

fn load_graph(path: str) -> Graph {
    let raw = read_file(path);
    assert(len(raw) >= 16);
    let magic = read_u32(raw, 0);
    assert(magic == 0x31465247);
    let n_nodes = read_u32(raw, 4);
    let n_edges = read_u32(raw, 8);
    let flags = read_u32(raw, 12);
    assert(flags == 0);
    let tgt_base = 16 + (n_nodes + 1) * 4;
    let wgt_base = tgt_base + n_edges * 4;
    let expected = wgt_base + n_edges * 4;
    assert(len(raw) >= expected);
    return Graph(n_nodes, n_edges, tgt_base, wgt_base, raw);
}

fn grow_heap(old_h: vec, n: i64) -> vec {
    let nh = vec(len(old_h) * 2);
    var i = 0;
    while i < n {
        nh[i] = old_h[i];
        i = i + 1;
    }
    return nh;
}

fn solve_dijkstra(
    g: Graph,
    src: i64,
    dst: i64,
    dist: vec32,
    prev: vec32,
    init_heap: vec,
    clear_dist: bool,
    cp_interval: i64,
    t_origin: i64,
    out_stats: vec,
    cp_counts: vec,
    cp_times: vec
) {
    let n = g.n_nodes;
    let raw = g.raw;
    let tgt_base = g.tgt_base;
    let wgt_delta = g.wgt_base - tgt_base;
    var heap = init_heap;
    var hcap = len(heap);

    let t0 = monotonic_ns();
    if clear_dist {
        var i = 0;
        while i < n {
            dist[i] = 0;
            i = i + 1;
        }
    }

    dist[src] = 1;
    prev[src] = src;
    heap[0] = (1 << 32) | src;
    var hlen = 1;

    var settled = 0;
    var found_dist = 0;
    var next_cp = cp_interval;
    var n_cp = 0;
    let cp_cap = len(cp_counts);

    let t_search = monotonic_ns();

    while hlen > 0 {
        let top = heap[0];
        hlen = hlen - 1;
        if hlen > 0 {
            let last = heap[hlen];
            var idx = 0;
            while true {
                var child = (idx << 1) + 1;
                if child >= hlen {
                    break;
                }
                let right = child + 1;
                if right < hlen && heap[right] < heap[child] {
                    child = right;
                }
                if last <= heap[child] {
                    break;
                }
                heap[idx] = heap[child];
                idx = child;
            }
            heap[idx] = last;
        }

        let d = top >> 32;
        let u = top & 0xffff_ffff;
        if d != dist[u] {
            continue;
        }

        settled = settled + 1;
        if cp_interval > 0 && settled == next_cp {
            if n_cp < cp_cap {
                cp_counts[n_cp] = settled;
                cp_times[n_cp] = monotonic_ns() - t_origin;
                n_cp = n_cp + 1;
            }
            next_cp = next_cp + cp_interval;
        }

        if u == dst {
            found_dist = d - 1;
            break;
        }

        let uo = 16 + (u << 2);
        let e_start = raw[uo] | (raw[uo + 1] << 8) | (raw[uo + 2] << 16) | (raw[uo + 3] << 24);
        let e_end = raw[uo + 4] | (raw[uo + 5] << 8) | (raw[uo + 6] << 16) | (raw[uo + 7] << 24);
        var to = tgt_base + (e_start << 2);
        let to_end = tgt_base + (e_end << 2);
        while to < to_end {
            let v = raw[to] | (raw[to + 1] << 8) | (raw[to + 2] << 16) | (raw[to + 3] << 24);
            let wo = to + wgt_delta;
            let nd = d + (raw[wo] | (raw[wo + 1] << 8) | (raw[wo + 2] << 16) | (raw[wo + 3] << 24));
            let cur = dist[v];
            if cur == 0 || nd < cur {
                dist[v] = nd;
                prev[v] = u;
                let key = (nd << 32) | v;
                if hlen == hcap {
                    heap = grow_heap(heap, hlen);
                    hcap = len(heap);
                }
                var pos = hlen;
                hlen = hlen + 1;
                while pos > 0 {
                    let parent = (pos - 1) >> 1;
                    let pval = heap[parent];
                    if pval <= key {
                        break;
                    }
                    heap[pos] = pval;
                    pos = parent;
                }
                heap[pos] = key;
            }
            to = to + 4;
        }
    }

    var path_len = 0;
    if dist[dst] != 0 {
        var cur = dst;
        path_len = 1;
        while cur != src {
            cur = prev[cur];
            path_len = path_len + 1;
        }
    }

    let t_done = monotonic_ns();

    out_stats[0] = found_dist;
    out_stats[1] = settled;
    out_stats[2] = path_len;
    out_stats[3] = t0;
    out_stats[4] = t_search;
    out_stats[5] = t_done;
    out_stats[6] = n_cp;
}

fn dump_trace(g: Graph, src: i64, dst: i64, out_path: str) {
    let n = g.n_nodes;
    let raw = g.raw;
    let tgt_base = g.tgt_base;
    let wgt_delta = g.wgt_base - tgt_base;

    let dist = vec32(n);
    let prev = vec32(n);
    var heap = vec(g.n_edges + 16);
    var hcap = len(heap);
    let settled_u = vec32(n);
    let settled_p = vec32(n);
    var hlen = 0;

    dist[src] = 1;
    prev[src] = src;
    heap[0] = (1 << 32) | src;
    hlen = 1;

    var settled = 0;
    var found_dist = 0;

    while hlen > 0 {
        let top = heap[0];
        hlen = hlen - 1;
        if hlen > 0 {
            let last = heap[hlen];
            var idx = 0;
            while true {
                var child = (idx << 1) + 1;
                if child >= hlen {
                    break;
                }
                let right = child + 1;
                if right < hlen && heap[right] < heap[child] {
                    child = right;
                }
                if last <= heap[child] {
                    break;
                }
                heap[idx] = heap[child];
                idx = child;
            }
            heap[idx] = last;
        }

        let d = top >> 32;
        let u = top & 0xffff_ffff;
        if d != dist[u] {
            continue;
        }

        settled_p[settled] = prev[u];
        settled_u[settled] = u;
        settled = settled + 1;

        if u == dst {
            found_dist = d - 1;
            break;
        }

        let uo = 16 + (u << 2);
        let e_start = raw[uo] | (raw[uo + 1] << 8) | (raw[uo + 2] << 16) | (raw[uo + 3] << 24);
        let e_end = raw[uo + 4] | (raw[uo + 5] << 8) | (raw[uo + 6] << 16) | (raw[uo + 7] << 24);
        var to = tgt_base + (e_start << 2);
        let to_end = tgt_base + (e_end << 2);
        while to < to_end {
            let v = raw[to] | (raw[to + 1] << 8) | (raw[to + 2] << 16) | (raw[to + 3] << 24);
            let wo = to + wgt_delta;
            let nd = d + (raw[wo] | (raw[wo + 1] << 8) | (raw[wo + 2] << 16) | (raw[wo + 3] << 24));
            let cur = dist[v];
            if cur == 0 || nd < cur {
                dist[v] = nd;
                prev[v] = u;
                let key = (nd << 32) | v;
                if hlen == hcap {
                    heap = grow_heap(heap, hlen);
                    hcap = len(heap);
                }
                var pos = hlen;
                hlen = hlen + 1;
                while pos > 0 {
                    let parent = (pos - 1) >> 1;
                    let pval = heap[parent];
                    if pval <= key {
                        break;
                    }
                    heap[pos] = pval;
                    pos = parent;
                }
                heap[pos] = key;
            }
            to = to + 4;
        }
    }

    let rpath = vec32(n);
    var plen = 0;
    if dist[dst] != 0 {
        var cur = dst;
        while true {
            rpath[plen] = cur;
            plen = plen + 1;
            if cur == src {
                break;
            }
            cur = prev[cur];
        }
    }

    let total_u32 = 3 + settled * 2 + plen;
    let out = buf(total_u32 * 4);
    var pos = 0;
    out[pos] = found_dist & 255; out[pos + 1] = (found_dist >> 8) & 255; out[pos + 2] = (found_dist >> 16) & 255; out[pos + 3] = (found_dist >> 24) & 255; pos = pos + 4;
    out[pos] = settled & 255; out[pos + 1] = (settled >> 8) & 255; out[pos + 2] = (settled >> 16) & 255; out[pos + 3] = (settled >> 24) & 255; pos = pos + 4;
    out[pos] = plen & 255; out[pos + 1] = (plen >> 8) & 255; out[pos + 2] = (plen >> 16) & 255; out[pos + 3] = (plen >> 24) & 255; pos = pos + 4;
    var i = 0;
    while i < settled {
        let p = settled_p[i];
        let u = settled_u[i];
        out[pos] = p & 255; out[pos + 1] = (p >> 8) & 255; out[pos + 2] = (p >> 16) & 255; out[pos + 3] = (p >> 24) & 255; pos = pos + 4;
        out[pos] = u & 255; out[pos + 1] = (u >> 8) & 255; out[pos + 2] = (u >> 16) & 255; out[pos + 3] = (u >> 24) & 255; pos = pos + 4;
        i = i + 1;
    }
    i = plen - 1;
    while i >= 0 {
        let u = rpath[i];
        out[pos] = u & 255; out[pos + 1] = (u >> 8) & 255; out[pos + 2] = (u >> 16) & 255; out[pos + 3] = (u >> 24) & 255; pos = pos + 4;
        i = i - 1;
    }
    write_file(out_path, text(out, pos));
    print("DUMPED dist=");
    print(found_dist);
    print(" settled=");
    print(settled);
    print(" path_len=");
    println(plen);
}

fn main() {
    let t_main = monotonic_ns();
    if argc() < 5 {
        panic("usage: dijkstra <spawn|bench|dump> <graph> <src> <dst> [extra...]");
    }
    let mode = arg(1);
    let graph_path = arg(2);
    let src = parse_int(arg(3));
    let dst = parse_int(arg(4));

    let g = load_graph(graph_path);
    let t_loaded = monotonic_ns();

    if mode == "dump" {
        dump_trace(g, src, dst, arg(5));
        return;
    }

    let stats = vec(8);
    let cp_counts = vec(4096);
    let cp_times = vec(4096);

    if mode == "spawn" {
        let cp_interval = parse_int(arg(5));
        let t_spawn = parse_int(arg(6));
        let dist = vec32(g.n_nodes);
        let prev = vec32(g.n_nodes);
        let heap = vec(4096);
        solve_dijkstra(g, src, dst, dist, prev, heap, false, cp_interval, t_spawn, stats, cp_counts, cp_times);
        let t_search = stats[4];
        let t_done = stats[5];
        print("RESULT dist=");
        print(stats[0]);
        print(" settled=");
        print(stats[1]);
        print(" path_len=");
        print(stats[2]);
        print(" startup_ns=");
        print(t_main - t_spawn);
        print(" load_ns=");
        print(t_loaded - t_main);
        print(" setup_ns=");
        print(t_search - t_loaded);
        print(" search_start_ns=");
        print(t_search - t_spawn);
        print(" search_ns=");
        print(t_done - t_search);
        print(" found_ns=");
        println(t_done - t_spawn);
        let n_cp = stats[6];
        var i = 0;
        while i < n_cp {
            print("CP ");
            print(cp_counts[i]);
            print(" ");
            println(cp_times[i]);
            i = i + 1;
        }
        return;
    }

    if mode == "bench" {
        let warmups = parse_int(arg(5));
        let runs = parse_int(arg(6));
        let submode = arg(7);

        if submode == "warm" {
            let dist = vec32(g.n_nodes);
            let prev = vec32(g.n_nodes);
            let heap = vec(4096);
            var r = 0;
            while r < warmups {
                solve_dijkstra(g, src, dst, dist, prev, heap, true, 0, 0, stats, cp_counts, cp_times);
                r = r + 1;
            }
            r = 0;
            while r < runs {
                solve_dijkstra(g, src, dst, dist, prev, heap, true, 0, 0, stats, cp_counts, cp_times);
                let t0 = stats[3];
                let t_search = stats[4];
                let t_done = stats[5];
                print("RUN ");
                print(r);
                print(" dist=");
                print(stats[0]);
                print(" settled=");
                print(stats[1]);
                print(" path_len=");
                print(stats[2]);
                print(" setup_ns=");
                print(t_search - t0);
                print(" search_ns=");
                print(t_done - t_search);
                print(" total_ns=");
                println(t_done - t0);
                r = r + 1;
            }
            return;
        }

        if submode == "alloc" {
            var r = 0;
            while r < warmups {
                arena {
                    let dist = vec32(g.n_nodes);
                    let prev = vec32(g.n_nodes);
                    let heap = vec(4096);
                    solve_dijkstra(g, src, dst, dist, prev, heap, false, 0, 0, stats, cp_counts, cp_times);
                }
                r = r + 1;
            }
            r = 0;
            while r < runs {
                let t0 = monotonic_ns();
                arena {
                    let dist = vec32(g.n_nodes);
                    let prev = vec32(g.n_nodes);
                    let heap = vec(4096);
                    solve_dijkstra(g, src, dst, dist, prev, heap, false, 0, 0, stats, cp_counts, cp_times);
                }
                let t_end = monotonic_ns();
                let t_search = stats[4];
                print("RUN ");
                print(r);
                print(" dist=");
                print(stats[0]);
                print(" settled=");
                print(stats[1]);
                print(" path_len=");
                print(stats[2]);
                print(" setup_ns=");
                print(t_search - t0);
                print(" search_ns=");
                print(t_end - t_search);
                print(" total_ns=");
                println(t_end - t0);
                r = r + 1;
            }
            return;
        }

        panic("unknown bench submode (expected warm or alloc)");
    }

    panic("unknown mode");
}
