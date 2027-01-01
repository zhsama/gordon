# External File Counting Benchmark

[bench/streams/measure.py](../bench/streams/measure.py) compares whole-process runtime for Gordon, Blood, Rattle, and Rust reading the same external file and counting lines, words, and bytes. It is reported separately from the [five fixed workloads](benchmarks.md). Whereas `scan` generates its buffer from an in-program periodic formula that admits period and histogram folding, here each program receives only a file path and word count depends on byte ordering (for example, `x x\n` and `xx \n` have identical byte histograms but 2 and 1 words respectively).

The [wordcount example](../examples/wordcount/src/main.gd) shows how a normal project triggers the same optimization: it passes input to a separate helper function using the standard library's `ascii_space` predicate, and every call passes the direct result of `read_file` or `read_stdin`, allowing both regular files and standard input to stream while counting. The benchmark itself uses the standalone harness, inputs, and source files below.

## Reproduction

On Linux x86-64, prepare Python 3.11 or newer, GNU `strip` and `readelf`, an executable temporary directory, and the [comparator toolchains](comparators.md). Run from the repository root:

```sh
# Quick local smoke check with Gordon only
python3 bench/streams/measure.py --bytes 262147 --builds 1 --warmups 0 --runs 1 \
  --output /tmp/gordon-wc-smoke.json

# Four-language release comparison using standalone local toolchains
RUSTUP_HOME=/tmp/gordan-tools/rustup CARGO_HOME=/tmp/gordan-tools/cargo \
python3 bench/streams/measure.py --comparators /tmp/gordan-comparators \
  --tools gordon gordon-scalar gordon-sse2 gordon-avx2 blood rattle rust \
  --builds 5 --warmups 2 --runs 21 \
  --output /tmp/gordon-wc.json
```

`--output` is required. When `--tools` is omitted, passing `--comparators` benchmarks all four tools; otherwise only Gordon runs. You may also use comparators on `PATH` with an explicit `--tools` list. Pass only trusted directories to `--comparators`, as the script sources `env.sh` and runs `build-rattle`.

The default input file is 16 MiB. Outside the timed region, Python seeds SHAKE256 with the UTF-8 bytes of `gordan-streams-v1` to generate the requested byte length, mapping values `128–154` to ASCII space, `155–158` to LF, and `159` to horizontal tab while leaving all other bytes unchanged. This produces varied line and word lengths while retaining NUL and invalid UTF-8 bytes. The default file has SHA-256 `e71c2df38baeeeb32ac5a65dbbbbabf985c44f6fce44a572af69cd9c90aaffe9` and expected output `328243 2122291 16777216\n`.

Use `--bytes` and `--seed` to vary size and stream content, or pass `--input PATH` to copy a regular file into the shared temporary directory for all binaries (mutually exclusive with generator flags). Retain custom files and verify their digests when re-measuring. Synthetic streams represent only this byte distribution; validate separately on real corpora.

## Computation and Validation

[Gordon](../bench/streams/main.gd) calls `read_file`, [Blood](../bench/streams/main.blood) calls `std.sys.Fs.read`, and the [shared Rattle/Rust source](../bench/streams/main.rs) calls `std::fs::read`. Every source reads the entire file, scans it once sequentially on a single thread, and uses bounds-checked indexing with 64-bit counters (signed in Gordon, unsigned in the comparators; all values stay in range).

Gordon's compiler proves that each byte is consumed once and only the total length is queried after reduction. The default build therefore [fuses reading and counting into a chunked loop](../compiler/streams.gd) reading at most 64 KiB per chunk, carrying the prior-byte whitespace state across chunk boundaries, and selecting SSE2, AVX2, or AVX-512 based on CPU capabilities. Run `bin/gordon build bench/streams/main.gd --stats -o build/wc` to check `streams=1`. Pass `--sse2` or `--avx2` to cap the ISA, or `--scalar` to disable chunking and vectorization. The scalar build and comparator programs hold the full file in memory, and the Python oracle additionally holds the split word list.

- Line count counts LF bytes only; CRLF counts as one line, and a trailing line without LF adds none.
- Whitespace is strictly bytes `9–13` and `32`. Each maximal run of non-whitespace bytes is one word, with no text decoding. Byte count equals the number of bytes read.
- Stdout prints three decimal integers—lines, words, bytes—separated by single spaces and terminated with LF.

Python independently computes expected counts via `data.count(b"\n")`, `len(data.split())`, and `len(data)`. Every build is verified on the timed input plus seven extra files covering an empty file, whitespace-only input, all 256 byte values, binary data without a trailing LF, identical byte histograms with different word orders, CRLF crossing a 4 KiB boundary, and long words. Every warmup and timed run also requires exit code 0, empty stderr, and byte-identical stdout. Inputs and tool metadata are re-checked before writing; any failure aborts publication.

## Timing and Results

Tool configurations, building, stripping, timing, and rotation order reuse [bench/run.py](../bench/run.py). Gordon uses its default build; Blood uses full LTO and a fresh cache per round; Rattle uses `-O3 --whole-program --no-fallback --unproved` without proofs; Rust uses its standard release configuration. Build timing includes compilation and linking, excluding stripping and validation. Defaults are 3 build rounds, followed by 1 extra warmup round and 11 timed rounds using the final build artifact. Tool order rotates left by one each round, running all tools on the timed file before running all tools on an empty file.

Runtime spans launching a new process through collecting all output and exit, covering file open, reads, allocation, scanning, and output. The OS page cache stays warm; cold-disk throughput and compute-only time are not measured. The empty-file pass still opens and reads the file and is reported separately without subtraction.

Because each round rotates the fixed `--tools` list left by one, every configuration except the round leader (which follows the prior round's empty-file pass or starts round 0) always runs immediately after the same predecessor (for example, in the seven-tool order `gordon gordon-scalar gordon-sse2 gordon-avx2 blood rattle rust`, `gordon` always follows whole-file `rust` in non-leading rounds, and `gordon-avx2` always follows streaming `gordon-sse2`). Different predecessor access patterns can influence adjacent readings, but interleaved whole-process timings alone do not establish a single microarchitectural cause. To keep methodology consistent and reproducible, the script retains all raw samples without outlier trimming, positional filtering, or altering the fixed rotation; published reports take the full-round raw median as authoritative, and positional breakdowns can be recomputed from `protocol.tool_order` and `samples.<tool>.run_ns` (values are generated dynamically from the raw JSON in [Measured Results](results.md)).

The JSON records `machine`, `tools`, `runner_sha256`, and `protocol`, along with `workloads.wc.sha256` and `inputs` for verifying sources, inputs, and expected outputs. `samples.<tool>` stores per-build data, `run_ns`, `zero_ns`, and medians without outlier removal. Runtime ratios divide each comparator's `median_run_ns` by Gordon's median on the same input and configuration.
