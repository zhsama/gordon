// London road-network Dijkstra solver in Rattle (Rust dialect)
// Modes:
//   spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>
//   bench <graph> <src> <dst> <warmups> <runs> <warm|alloc>
//   dump  <graph> <src> <dst> <out_path>

use std::env;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::os::linux;

const CLOCK_MONOTONIC: u32 = 1;
const GRAPH_MAGIC: u32 = 0x3146_5247;

#[inline(always)]
fn mono_ns() -> i64 {
    let mut bytes = [0u8; 16];
    if linux::clock_gettime(CLOCK_MONOTONIC, &mut bytes) != 0 {
        panic!("clock_gettime failed");
    }
    let secs = i64::from_le_bytes([
        bytes[0], bytes[1], bytes[2], bytes[3],
        bytes[4], bytes[5], bytes[6], bytes[7],
    ]);
    let nanos = u32::from_le_bytes([bytes[8], bytes[9], bytes[10], bytes[11]]) as i64;
    secs.wrapping_mul(1_000_000_000).wrapping_add(nanos)
}

struct Graph {
    n_nodes: usize,
    n_edges: usize,
    data: Vec<u32>,
}

impl Graph {
    #[inline(always)]
    fn offsets(&self) -> &[u32] {
        &self.data[0..self.n_nodes.wrapping_add(1)]
    }

    #[inline(always)]
    fn targets(&self) -> &[u32] {
        let start = self.n_nodes.wrapping_add(1);
        &self.data[start..start.wrapping_add(self.n_edges)]
    }

    #[inline(always)]
    fn weights(&self) -> &[u32] {
        let start = self.n_nodes.wrapping_add(1).wrapping_add(self.n_edges);
        &self.data[start..start.wrapping_add(self.n_edges)]
    }
}

fn load_graph(path: &str) -> Graph {
    let mut file = File::open(path).expect("failed to open graph");
    let mut header = [0u8; 16];
    file.read_exact(&mut header).expect("failed to read graph header");

    let magic = u32::from_le_bytes([header[0], header[1], header[2], header[3]]);
    let n_nodes = u32::from_le_bytes([header[4], header[5], header[6], header[7]]) as usize;
    let n_edges = u32::from_le_bytes([header[8], header[9], header[10], header[11]]) as usize;
    let flags = u32::from_le_bytes([header[12], header[13], header[14], header[15]]);
    assert!(magic == GRAPH_MAGIC && flags == 0, "invalid graph header");

    let total_u32 = n_nodes
        .checked_add(1)
        .and_then(|v| v.checked_add(n_edges))
        .and_then(|v| v.checked_add(n_edges))
        .expect("graph size overflow");
    let byte_len = total_u32.checked_mul(4).expect("graph byte size overflow");

    // Rattle targets x86-64 Linux (little-endian), so the u32 CSR arrays can be
    // read directly into one aligned Vec<u32> without an intermediate copy.
    let mut data = Vec::<u32>::with_capacity(total_u32);
    unsafe {
        let buf = std::slice::from_raw_parts_mut(data.as_mut_ptr() as *mut u8, byte_len);
        file.read_exact(buf).expect("failed to read graph body");
        data.set_len(total_u32);
    }

    assert!(
        data[0] == 0 && data[n_nodes] as usize == n_edges,
        "invalid CSR offsets"
    );

    Graph {
        n_nodes,
        n_edges,
        data,
    }
}

/// Allocates heap scratch space without zero-filling unused pages.
/// Each node is settled at most once, so at most `n_edges + 1` entries are ever
/// pushed, and every slot `< hlen` is written before it is read.
#[inline(always)]
fn alloc_heap(n_edges: usize) -> Vec<u64> {
    let cap = n_edges.checked_add(16).expect("heap size overflow");
    let mut heap = Vec::<u64>::with_capacity(cap);
    unsafe {
        heap.set_len(cap);
    }
    heap
}

fn solve_dijkstra(
    g: &Graph,
    src: usize,
    dst: usize,
    dist: &mut [u32],
    prev: &mut [u32],
    heap: &mut [u64],
    clear_dist: bool,
    cp_interval: usize,
    t_origin: i64,
    cp_out: &mut Vec<(usize, i64)>,
) -> (u32, usize, usize, i64, i64, i64) {
    cp_out.clear();
    let offsets = g.offsets();
    let targets = g.targets();
    let weights = g.weights();

    let t0 = mono_ns();
    if clear_dist {
        unsafe {
            std::ptr::write_bytes(dist.as_mut_ptr(), 0, dist.len());
        }
    }

    dist[src] = 1;
    prev[src] = src as u32;
    heap[0] = (1u64 << 32) | (src as u64);
    let mut hlen = 1usize;

    let mut settled = 0usize;
    let mut found_dist = 0u32;
    let mut next_cp = cp_interval;

    let t_search = mono_ns();

    while hlen > 0 {
        let top = heap[0];
        hlen = hlen.wrapping_sub(1);
        if hlen > 0 {
            let last = heap[hlen];
            let mut idx = 0usize;
            loop {
                let mut child = (idx << 1).wrapping_add(1);
                if child >= hlen {
                    break;
                }
                let right = child.wrapping_add(1);
                let mut cval = heap[child];
                if right < hlen {
                    let rval = heap[right];
                    if rval < cval {
                        child = right;
                        cval = rval;
                    }
                }
                if last <= cval {
                    break;
                }
                heap[idx] = cval;
                idx = child;
            }
            heap[idx] = last;
        }

        let d = (top >> 32) as u32;
        let u = (top & 0xffff_ffff) as usize;
        if d != dist[u] {
            continue;
        }

        settled = settled.wrapping_add(1);
        if cp_interval > 0 && settled == next_cp {
            cp_out.push((settled, mono_ns().wrapping_sub(t_origin)));
            next_cp = next_cp.wrapping_add(cp_interval);
        }

        if u == dst {
            found_dist = d.wrapping_sub(1);
            break;
        }

        let mut e = offsets[u] as usize;
        let e_end = offsets[u.wrapping_add(1)] as usize;
        while e < e_end {
            let v = targets[e] as usize;
            let nd = d.wrapping_add(weights[e]);
            let cur = dist[v];
            if cur == 0 || nd < cur {
                dist[v] = nd;
                prev[v] = u as u32;
                let key = ((nd as u64) << 32) | (v as u64);
                let mut pos = hlen;
                hlen = hlen.wrapping_add(1);
                while pos > 0 {
                    let parent = pos.wrapping_sub(1) >> 1;
                    let pval = heap[parent];
                    if pval <= key {
                        break;
                    }
                    heap[pos] = pval;
                    pos = parent;
                }
                heap[pos] = key;
            }
            e = e.wrapping_add(1);
        }
    }

    let mut path_len = 0usize;
    if dist[dst] != 0 {
        let mut cur = dst;
        path_len = 1;
        while cur != src {
            cur = prev[cur] as usize;
            path_len = path_len.wrapping_add(1);
        }
    }

    let t_done = mono_ns();
    (found_dist, settled, path_len, t0, t_search, t_done)
}

fn dump_trace(g: &Graph, src: usize, dst: usize, out_path: &str) {
    let n = g.n_nodes;
    let offsets = g.offsets();
    let targets = g.targets();
    let weights = g.weights();

    let mut dist = vec![0u32; n];
    let mut prev = vec![0u32; n];
    let mut heap = alloc_heap(g.n_edges);
    let mut settled_edges = Vec::<(u32, u32)>::with_capacity(n);

    dist[src] = 1;
    prev[src] = src as u32;
    heap[0] = (1u64 << 32) | (src as u64);
    let mut hlen = 1usize;

    let mut found_dist = 0u32;

    while hlen > 0 {
        let top = heap[0];
        hlen = hlen.wrapping_sub(1);
        if hlen > 0 {
            let last = heap[hlen];
            let mut idx = 0usize;
            loop {
                let mut child = (idx << 1).wrapping_add(1);
                if child >= hlen {
                    break;
                }
                let right = child.wrapping_add(1);
                let mut cval = heap[child];
                if right < hlen {
                    let rval = heap[right];
                    if rval < cval {
                        child = right;
                        cval = rval;
                    }
                }
                if last <= cval {
                    break;
                }
                heap[idx] = cval;
                idx = child;
            }
            heap[idx] = last;
        }

        let d = (top >> 32) as u32;
        let u = (top & 0xffff_ffff) as usize;
        if d != dist[u] {
            continue;
        }

        settled_edges.push((prev[u], u as u32));

        if u == dst {
            found_dist = d.wrapping_sub(1);
            break;
        }

        let mut e = offsets[u] as usize;
        let e_end = offsets[u.wrapping_add(1)] as usize;
        while e < e_end {
            let v = targets[e] as usize;
            let nd = d.wrapping_add(weights[e]);
            let cur = dist[v];
            if cur == 0 || nd < cur {
                dist[v] = nd;
                prev[v] = u as u32;
                let key = ((nd as u64) << 32) | (v as u64);
                let mut pos = hlen;
                hlen = hlen.wrapping_add(1);
                while pos > 0 {
                    let parent = pos.wrapping_sub(1) >> 1;
                    let pval = heap[parent];
                    if pval <= key {
                        break;
                    }
                    heap[pos] = pval;
                    pos = parent;
                }
                heap[pos] = key;
            }
            e = e.wrapping_add(1);
        }
    }

    let mut path = Vec::<u32>::new();
    if dist[dst] != 0 {
        let mut cur = dst;
        loop {
            path.push(cur as u32);
            if cur == src {
                break;
            }
            cur = prev[cur] as usize;
        }
        path.reverse();
    }

    let settled = settled_edges.len();
    let plen = path.len();
    let mut out = Vec::<u8>::with_capacity((3 + settled * 2 + plen) * 4);
    out.extend_from_slice(&found_dist.to_le_bytes());
    out.extend_from_slice(&(settled as u32).to_le_bytes());
    out.extend_from_slice(&(plen as u32).to_le_bytes());
    let mut i = 0usize;
    while i < settled {
        let (p, u) = settled_edges[i];
        out.extend_from_slice(&p.to_le_bytes());
        out.extend_from_slice(&u.to_le_bytes());
        i = i.wrapping_add(1);
    }
    i = 0;
    while i < plen {
        out.extend_from_slice(&path[i].to_le_bytes());
        i = i.wrapping_add(1);
    }
    fs::write(out_path, &out).expect("failed to write trace");
    println!("DUMPED dist={found_dist} settled={settled} path_len={plen}");
}

fn main() {
    let t_main = mono_ns();
    let args: Vec<String> = env::args().collect();
    if args.len() < 5 {
        panic!("usage: dijkstra <spawn|bench|dump> <graph> <src> <dst> [extra...]");
    }
    let mode = args[1].as_str();
    let graph_path = args[2].as_str();
    let src: usize = args[3].parse().unwrap();
    let dst: usize = args[4].parse().unwrap();

    let g = load_graph(graph_path);
    assert!(src < g.n_nodes && dst < g.n_nodes, "node index out of bounds");
    let t_loaded = mono_ns();

    if mode == "dump" {
        if args.len() < 6 {
            panic!("usage: dijkstra dump <graph> <src> <dst> <out_path>");
        }
        dump_trace(&g, src, dst, args[5].as_str());
        return;
    }

    let mut cp_out = Vec::<(usize, i64)>::with_capacity(4096);
    let mut stdout = io::BufWriter::new(io::stdout().lock());

    if mode == "spawn" {
        if args.len() < 7 {
            panic!("usage: dijkstra spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>");
        }
        let cp_interval: usize = args[5].parse().unwrap();
        let t_spawn: i64 = args[6].parse().unwrap();
        let mut dist = vec![0u32; g.n_nodes];
        let mut prev = vec![0u32; g.n_nodes];
        let mut heap = alloc_heap(g.n_edges);
        let (dist_v, settled, plen, _t0, t_search, t_done) = solve_dijkstra(
            &g,
            src,
            dst,
            &mut dist,
            &mut prev,
            &mut heap,
            false,
            cp_interval,
            t_spawn,
            &mut cp_out,
        );
        writeln!(
            stdout,
            "RESULT dist={} settled={} path_len={} startup_ns={} load_ns={} setup_ns={} search_start_ns={} search_ns={} found_ns={}",
            dist_v,
            settled,
            plen,
            t_main.wrapping_sub(t_spawn),
            t_loaded.wrapping_sub(t_main),
            t_search.wrapping_sub(t_loaded),
            t_search.wrapping_sub(t_spawn),
            t_done.wrapping_sub(t_search),
            t_done.wrapping_sub(t_spawn),
        )
        .unwrap();
        let mut i = 0usize;
        while i < cp_out.len() {
            let (c, t) = cp_out[i];
            writeln!(stdout, "CP {} {}", c, t).unwrap();
            i = i.wrapping_add(1);
        }
        stdout.flush().unwrap();
    } else if mode == "bench" {
        if args.len() < 8 {
            panic!("usage: dijkstra bench <graph> <src> <dst> <warmups> <runs> <warm|alloc>");
        }
        let warmups: usize = args[5].parse().unwrap();
        let runs: usize = args[6].parse().unwrap();
        let submode = args[7].as_str();

        if submode == "warm" {
            let mut dist = vec![0u32; g.n_nodes];
            let mut prev = vec![0u32; g.n_nodes];
            let mut heap = alloc_heap(g.n_edges);
            let mut w = 0usize;
            while w < warmups {
                let _ = solve_dijkstra(
                    &g, src, dst, &mut dist, &mut prev, &mut heap, true, 0, 0, &mut cp_out,
                );
                w = w.wrapping_add(1);
            }
            let mut r = 0usize;
            while r < runs {
                let (dist_v, settled, plen, t0, t_search, t_done) = solve_dijkstra(
                    &g, src, dst, &mut dist, &mut prev, &mut heap, true, 0, 0, &mut cp_out,
                );
                writeln!(
                    stdout,
                    "RUN {} dist={} settled={} path_len={} setup_ns={} search_ns={} total_ns={}",
                    r,
                    dist_v,
                    settled,
                    plen,
                    t_search.wrapping_sub(t0),
                    t_done.wrapping_sub(t_search),
                    t_done.wrapping_sub(t0),
                )
                .unwrap();
                r = r.wrapping_add(1);
            }
            stdout.flush().unwrap();
        } else if submode == "alloc" {
            let mut w = 0usize;
            while w < warmups {
                let mut dist = vec![0u32; g.n_nodes];
                let mut prev = vec![0u32; g.n_nodes];
                let mut heap = alloc_heap(g.n_edges);
                let _ = solve_dijkstra(
                    &g, src, dst, &mut dist, &mut prev, &mut heap, false, 0, 0, &mut cp_out,
                );
                w = w.wrapping_add(1);
            }
            let mut r = 0usize;
            while r < runs {
                let t0 = mono_ns();
                let (dist_v, settled, plen, t_search) = {
                    let mut dist = vec![0u32; g.n_nodes];
                    let mut prev = vec![0u32; g.n_nodes];
                    let mut heap = alloc_heap(g.n_edges);
                    let (dv, st, pl, _ts0, ts, _td) = solve_dijkstra(
                        &g, src, dst, &mut dist, &mut prev, &mut heap, false, 0, 0, &mut cp_out,
                    );
                    (dv, st, pl, ts)
                };
                let t_end = mono_ns();
                writeln!(
                    stdout,
                    "RUN {} dist={} settled={} path_len={} setup_ns={} search_ns={} total_ns={}",
                    r,
                    dist_v,
                    settled,
                    plen,
                    t_search.wrapping_sub(t0),
                    t_end.wrapping_sub(t_search),
                    t_end.wrapping_sub(t0),
                )
                .unwrap();
                r = r.wrapping_add(1);
            }
            stdout.flush().unwrap();
        } else {
            panic!("unknown bench submode");
        }
    } else {
        panic!("unknown mode");
    }
}
