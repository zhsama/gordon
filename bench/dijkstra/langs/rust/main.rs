// London road-network Dijkstra solver in Rust (idiomatic std::collections::BinaryHeap)
// Modes:
//   spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>
//   bench <graph> <src> <dst> <warmups> <runs> <warm|alloc>
//   dump  <graph> <src> <dst> <out_path>

use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::env;
use std::fs::{self, File};
use std::io::{self, Read, Write};

#[repr(C)]
struct Timespec {
    tv_sec: i64,
    tv_nsec: i64,
}

unsafe extern "C" {
    fn clock_gettime(clk_id: i32, tp: *mut Timespec) -> i32;
}

#[inline(always)]
fn mono_ns() -> i64 {
    let mut ts = Timespec { tv_sec: 0, tv_nsec: 0 };
    unsafe {
        clock_gettime(1, &mut ts);
    }
    ts.tv_sec * 1_000_000_000 + ts.tv_nsec
}

struct Graph {
    n_nodes: usize,
    n_edges: usize,
    data: Vec<u32>,
    tgt_base: usize,
    wgt_base: usize,
}

impl Graph {
    #[inline(always)]
    fn offsets(&self) -> &[u32] {
        &self.data[0..self.tgt_base]
    }
    #[inline(always)]
    fn targets(&self) -> &[u32] {
        &self.data[self.tgt_base..self.wgt_base]
    }
    #[inline(always)]
    fn weights(&self) -> &[u32] {
        &self.data[self.wgt_base..]
    }
}

fn load_graph(path: &str) -> Graph {
    let mut file = File::open(path).expect("failed to open graph");
    let mut hdr = [0u8; 16];
    file.read_exact(&mut hdr).expect("failed to read header");
    let magic = u32::from_le_bytes([hdr[0], hdr[1], hdr[2], hdr[3]]);
    assert_eq!(magic, 0x31465247);
    let n_nodes = u32::from_le_bytes([hdr[4], hdr[5], hdr[6], hdr[7]]) as usize;
    let n_edges = u32::from_le_bytes([hdr[8], hdr[9], hdr[10], hdr[11]]) as usize;

    let total_u32 = (n_nodes + 1) + n_edges * 2;
    let mut data = vec![0u32; total_u32];
    #[cfg(target_endian = "little")]
    {
        let byte_slice = unsafe {
            std::slice::from_raw_parts_mut(data.as_mut_ptr() as *mut u8, total_u32 * 4)
        };
        file.read_exact(byte_slice).expect("failed to read CSR payload");
    }
    #[cfg(target_endian = "big")]
    {
        let mut raw = vec![0u8; total_u32 * 4];
        file.read_exact(&mut raw).expect("failed to read CSR payload");
        for (slot, chunk) in data.iter_mut().zip(raw.chunks_exact(4)) {
            *slot = u32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
        }
    }
    let tgt_base = n_nodes + 1;
    let wgt_base = tgt_base + n_edges;
    Graph { n_nodes, n_edges, data, tgt_base, wgt_base }
}

fn solve_dijkstra(
    g: &Graph,
    src: usize,
    dst: usize,
    dist: &mut [u32],
    prev: &mut [u32],
    heap: &mut BinaryHeap<Reverse<u64>>,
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
        dist.fill(0);
    }
    heap.clear();

    dist[src] = 1;
    prev[src] = src as u32;
    heap.push(Reverse((1u64 << 32) | (src as u64)));

    let mut settled = 0usize;
    let mut found_dist = 0u32;
    let mut next_cp = cp_interval;

    let t_search = mono_ns();

    while let Some(Reverse(top)) = heap.pop() {
        let d = (top >> 32) as u32;
        let u = (top & 0xffff_ffff) as usize;
        if d != dist[u] {
            continue;
        }

        settled += 1;
        if cp_interval > 0 && settled == next_cp {
            cp_out.push((settled, mono_ns() - t_origin));
            next_cp += cp_interval;
        }

        if u == dst {
            found_dist = d - 1;
            break;
        }

        let e_start = offsets[u] as usize;
        let e_end = offsets[u + 1] as usize;
        for e in e_start..e_end {
            let v = targets[e] as usize;
            let nd = d + weights[e];
            let cur = dist[v];
            if cur == 0 || nd < cur {
                dist[v] = nd;
                prev[v] = u as u32;
                heap.push(Reverse(((nd as u64) << 32) | (v as u64)));
            }
        }
    }

    let mut path_len = 0usize;
    if dist[dst] != 0 {
        let mut cur = dst;
        path_len = 1;
        while cur != src {
            cur = prev[cur] as usize;
            path_len += 1;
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
    let mut heap = BinaryHeap::<Reverse<u64>>::with_capacity(4096);
    let mut settled_edges = Vec::<(u32, u32)>::with_capacity(n);

    dist[src] = 1;
    prev[src] = src as u32;
    heap.push(Reverse((1u64 << 32) | (src as u64)));

    let mut found_dist = 0u32;

    while let Some(Reverse(top)) = heap.pop() {
        let d = (top >> 32) as u32;
        let u = (top & 0xffff_ffff) as usize;
        if d != dist[u] {
            continue;
        }

        settled_edges.push((prev[u], u as u32));

        if u == dst {
            found_dist = d - 1;
            break;
        }

        let e_start = offsets[u] as usize;
        let e_end = offsets[u + 1] as usize;
        for e in e_start..e_end {
            let v = targets[e] as usize;
            let nd = d + weights[e];
            let cur = dist[v];
            if cur == 0 || nd < cur {
                dist[v] = nd;
                prev[v] = u as u32;
                heap.push(Reverse(((nd as u64) << 32) | (v as u64)));
            }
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
    for (p, u) in &settled_edges {
        out.extend_from_slice(&p.to_le_bytes());
        out.extend_from_slice(&u.to_le_bytes());
    }
    for u in &path {
        out.extend_from_slice(&u.to_le_bytes());
    }
    fs::write(out_path, &out).expect("failed to write trace");
    println!("DUMPED dist={} settled={} path_len={}", found_dist, settled, plen);
}

fn main() {
    let t_main = mono_ns();
    let args: Vec<String> = env::args().collect();
    if args.len() < 5 {
        panic!("usage: dijkstra <spawn|bench|dump> <graph> <src> <dst> [extra...]");
    }
    let mode = &args[1];
    let graph_path = &args[2];
    let src: usize = args[3].parse().unwrap();
    let dst: usize = args[4].parse().unwrap();

    let g = load_graph(graph_path);
    let t_loaded = mono_ns();

    if mode == "dump" {
        dump_trace(&g, src, dst, &args[5]);
        return;
    }

    let mut cp_out = Vec::<(usize, i64)>::with_capacity(4096);
    let mut stdout = io::BufWriter::new(io::stdout().lock());

    match mode.as_str() {
        "spawn" => {
            let cp_interval: usize = args[5].parse().unwrap();
            let t_spawn: i64 = args[6].parse().unwrap();
            let mut dist = vec![0u32; g.n_nodes];
            let mut prev = vec![0u32; g.n_nodes];
            let mut heap = BinaryHeap::<Reverse<u64>>::with_capacity(4096);
            let (dist_v, settled, plen, _t0, t_search, t_done) = solve_dijkstra(
                &g, src, dst, &mut dist, &mut prev, &mut heap, false, cp_interval, t_spawn, &mut cp_out,
            );
            writeln!(
                stdout,
                "RESULT dist={} settled={} path_len={} startup_ns={} load_ns={} setup_ns={} search_start_ns={} search_ns={} found_ns={}",
                dist_v, settled, plen,
                t_main - t_spawn,
                t_loaded - t_main,
                t_search - t_loaded,
                t_search - t_spawn,
                t_done - t_search,
                t_done - t_spawn,
            ).unwrap();
            for (c, t) in &cp_out {
                writeln!(stdout, "CP {} {}", c, t).unwrap();
            }
        }
        "bench" => {
            let warmups: usize = args[5].parse().unwrap();
            let runs: usize = args[6].parse().unwrap();
            let submode = args[7].as_str();

            if submode == "warm" {
                let mut dist = vec![0u32; g.n_nodes];
                let mut prev = vec![0u32; g.n_nodes];
                let mut heap = BinaryHeap::<Reverse<u64>>::with_capacity(4096);
                for _ in 0..warmups {
                    let _ = solve_dijkstra(&g, src, dst, &mut dist, &mut prev, &mut heap, true, 0, 0, &mut cp_out);
                }
                for r in 0..runs {
                    let (dist_v, settled, plen, t0, t_search, t_done) =
                        solve_dijkstra(&g, src, dst, &mut dist, &mut prev, &mut heap, true, 0, 0, &mut cp_out);
                    writeln!(
                        stdout,
                        "RUN {} dist={} settled={} path_len={} setup_ns={} search_ns={} total_ns={}",
                        r, dist_v, settled, plen, t_search - t0, t_done - t_search, t_done - t0
                    ).unwrap();
                }
            } else if submode == "alloc" {
                for _ in 0..warmups {
                    let mut dist = vec![0u32; g.n_nodes];
                    let mut prev = vec![0u32; g.n_nodes];
                    let mut heap = BinaryHeap::<Reverse<u64>>::with_capacity(4096);
                    let _ = solve_dijkstra(&g, src, dst, &mut dist, &mut prev, &mut heap, false, 0, 0, &mut cp_out);
                }
                for r in 0..runs {
                    let t0 = mono_ns();
                    let (dist_v, settled, plen, t_search) = {
                        let mut dist = vec![0u32; g.n_nodes];
                        let mut prev = vec![0u32; g.n_nodes];
                        let mut heap = BinaryHeap::<Reverse<u64>>::with_capacity(4096);
                        let (dv, st, pl, _ts0, ts, _td) =
                            solve_dijkstra(&g, src, dst, &mut dist, &mut prev, &mut heap, false, 0, 0, &mut cp_out);
                        (dv, st, pl, ts)
                    };
                    let t_end = mono_ns();
                    writeln!(
                        stdout,
                        "RUN {} dist={} settled={} path_len={} setup_ns={} search_ns={} total_ns={}",
                        r, dist_v, settled, plen, t_search - t0, t_end - t_search, t_end - t0
                    ).unwrap();
                }
            } else {
                panic!("unknown bench submode");
            }
        }
        _ => panic!("unknown mode"),
    }
}
