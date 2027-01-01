# Auditing Verification Traces with `gordon replay`

`gordon replay TRACE_DIR [--binary FILE]` regenerates proof obligations from the recorded typed IR, sends them to the local Z3 solver, and checks every result against the [verifier](verification.md)'s record. Replay requires the Gordon CLI, Python 3.11+, the Z3 shared library, and a writable temporary directory. By default, original source files, project dependencies, and the compiler are not needed.

Run the commands below from the repository root to produce a trace containing quantifiers and function calls, then replay its binary.

```sh
work=$(mktemp -d)
bin/gordon verify examples/proofs/quantified.gd -o "$work/app" --emit-smt "$work/trace"
bin/gordon replay "$work/trace" --binary "$work/app"
```

With `--binary`, replay reads the file and compares its SHA-256 without executing it. If the original verification omitted `-o`, the trace contains no artifact digest and passing `--binary` fails; omitting the flag still replays every proof. `executable SHA-256 not checked` means neither an existing binary was read nor a fresh one rebuilt from source.

To focus on one entry point, pass `--function` when generating the trace; replay covers that entry point and everything it calls directly or indirectly.

```sh
bin/gordon verify examples/proofs/verified.gd --function transfer --total --emit-smt "$work/transfer"
bin/gordon replay "$work/transfer"
```

## Checking Source and Artifact Together

When you have source files, a proof trace, and an executable, check all three together using the `work` directory from above.

```sh
bin/gordon replay "$work/trace" --source examples/proofs/quantified.gd --binary "$work/app"
bin/gordon verify examples/generics --locked --allow-io -o "$work/demo" --emit-smt "$work/generic"
bin/gordon replay "$work/generic" --source examples/generics --locked --binary "$work/demo"
```

`--source` accepts a project directory or multiple source files in their original order. Projects resolve dependencies, and `--locked` verifies that the lockfile is complete and valid. Replay uses only the inputs and dependencies given on the command line and never opens paths recorded inside the trace.

Replay runs the local compiler's type checker and compares the full typed IR, including each declaration's filename, file grouping, and source locations. Moving the directory or replaying on another machine works. Content excluded from IR—such as trailing comments and uninstantiated generic bodies—is not compared; to verify every raw source byte, check a source-archive digest separately.

Keep each trace alongside the SDK that produced it. Compiler upgrades can change details such as generic instantiation order and alter the typed IR, causing `--source` checks to fail even on identical source code. Replay older traces with the original SDK, then re-verify into a new directory with the upgraded SDK.

When the original verification used `-o`, only after the source matches the trace, all proofs succeed, and every script and report entry matches does replay have the same compiler process emit a temporary binary from that typed AST. It reuses the recorded target, backend, and contract-erasure settings, compares the rebuilt file's SHA-256, and removes the temporary directory. Changes to the compiler, runtime, target toolchain, or system libraries can change the artifact. Even without the original executable, you can pass `--source` alone to verify the rebuild; add `--binary` to also hash the supplied file. Neither binary is executed.

### Traces for Verified Tests

`gordon verify --tests` generates a version 4 trace containing the exact list of test entry points and any single-test filter. Replay re-proves that each selected `i64` entry returns zero on normal exit. Pass a project directory to `--source` so replay rediscovers tests and checks both entries and sources without executing test files.

```sh
bin/gordon verify std --tests --function test_int_queue_wrap_and_aliases --total --locked --emit-smt "$work/queue"
bin/gordon replay "$work/queue" --source std --locked
```

### Traces for Cross-Compiled Builds

`report.json` version 1 covers artifact-free proofs and direct Linux x86-64 native builds. Version 2 remains supported for older C-backend target traces. Other executable builds without an explicit worker count write version 3, recording the canonical `target` name and the actual selected `backend`. Rebuilds neither re-detect `auto` on the host nor execute arbitrary tool paths from the trace.

Passing [`--workers N`](parallel.md) explicitly with `verify -o` writes version 5, recording `target`, `backend`, and `workers`. Even when `--workers 1` was specified, rebuilds forward the recorded value. Version 4 is reserved for [test proofs](verification.md).

Plain trace replay and `--binary` checks do not require a cross-compiler. Rebuilding with `--source` requires a compatible [target toolchain](targets.md). For byte-for-byte cross-machine comparison, pin the same `GORDON_ZIG` version on both machines and unset `GORDON_CC` and `GORDON_CLANG`, which otherwise prefer system compilers.

Replay supports `-j 4` for [parallel verification](verification.md#parallel-verification). For instance, a trace proved with `-j 1` can be replayed across four cores via `gordon replay -j 4 trace --source std --locked`. Concurrency is not recorded in the trace and relaxes no checks.

## What Replay Checks

1. Verifies `report.sha256` against `report.json`, then checks `program.json`'s raw bytes against `program_sha256` in `report.json`. Copy the entire trace directory preserving filenames, encoding, and line endings. Older traces missing these fields must be regenerated.
2. Verifies each entry point in `roots` order together with its callees (`null` means every function in the IR), reusing the recorded per-query timeout and `--allow-io` assumption. When the trace requires `--total`, every relevant function must prove termination. Traces carrying an artifact digest also require `main` as the sole root, proved termination, and no mutable globals.
3. Generates fresh scripts in a temporary directory and compares every `.smt2` file byte for byte, including source locations, obligation labels, feasibility queries, quantifier queries, and solver outcomes. Only newly generated queries are sent to Z3; recorded scripts are compared, never executed. Scripts are numbered in depth-first function-entry order, and statistics follow dependency-first verification order regardless of worker completion order.
4. Compares per-function contract counts, proof obligations by category, unreachable-obligation counts, and termination status. Traces not requiring `--total` pass replay with `partial correctness only`, meaning the program may still fail to terminate.

If Z3 returns `unknown` while recording or replaying a proof, Gordon discards the partial script for that function and tries it once more with a fresh solver and the same per-query timeout. If the retry also encounters an inconclusive result, Gordon still runs the normal fallback checks to report any counterexample. The operation fails even if those checks succeed because an incomplete script cannot be replayed.

A single feasibility query can admit multiple valid models. For functions reusing candidate arrays, `models` in the report records only values actually used by subsequent queries, written as fixed-width lowercase hex in order of use. Replay regenerates all names, indices, and constraints from current types and declaration order, checks bit widths, substitutes the recorded candidates, and re-solves under exact semantics. Candidates are used only to witness feasible paths or counterexamples; an infeasible candidate still forces checking other possibilities and never proves unreachability. Functions not using candidates omit this field. Independently generated traces may choose different values.

The report records the query strategies used by each function. A flag is present and set to `true` only when the function used that strategy.

| Flag | Strategy |
| --- | --- |
| `compact_models` | Short outer-range probes |
| `sparse_folds` | Sparse fold induction or extended sparse candidates |
| `pinned_divisions` | Feasibility probes that fix dividends in division chains |
| `propagated_divisors` | Propagation of fixed remainder divisors in larger conjunctions |

Older traces without these flags use the original query order and tactics. Replay re-solves every query and compares the regenerated scripts byte for byte. Editing flags and recomputing hashes cannot skip a check.

`contracts_erased` must be boolean and may be `true` only when an artifact digest is recorded. Replay notes that the original build used `--erase-contracts`, still checks the complete contracts in the IR, and does not judge which checks were stripped from machine code.

Exit status is `0` on success, `1` for incomplete traces, extra files, digest or replay mismatches, or verification failures, and `2` for argument errors. Neither the trace directory nor the optional binary path may traverse symlinks, and trace files and binaries must be regular files with no extra hard links. Recorded source paths are used only for diagnostics and labels: terminal output such as `precondition of ...` retains the original build-host path, whereas `replay --source` checks relocatable typed IR from local sources without reading old paths. Verifier version changes, solver behavior differences, or timeouts can also cause replay to fail.

## Trust Boundary

Replay still trusts the current verifier's interpretation of typed IR and Z3's decisions. Default mode performs no source type checking. Adding `--source` confirms that the local compiler produces the same typed IR and recorded artifact from the given source, but still does not prove code generation correct. Digests detect inconsistencies, yet anyone able to replace the entire trace can recompute them; confirm provenance by checking the report digest over a trusted channel. Constrain resources when processing untrusted traces: the per-query timeout is set by the trace and does not bound total replay time or memory.
