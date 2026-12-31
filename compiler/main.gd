fn usage(status: i64) {
    eprintln(
        "usage: gordonc [--check | --dump-ir | --emit-ir] [--lib] [--emit-c | --emit-extern-header | (--emit-c-lib | --emit-wasm-lib) --header PATH --export NAME ... | --emit-llvm | --emit-wasm | --emit-arm64 | --emit-riscv64 | --emit-arm64-elf | --emit-riscv64-elf | --emit-loongarch64-elf | --emit-powerpc64le-elf | --emit-s390x-elf | --emit-i686-elf | --emit-armv7-elf | --emit-riscv32-elf | --emit-arm64-pe | --emit-x86_64-pe | --emit-arm64-macho | --emit-x86_64-macho | --emit-arm64-macos | --emit-arm64-windows | --emit-x86_64 | --emit-x86_64-macos | --emit-x86_64-windows] [--debug] [--scalar | --workers N] [--sse2 | --avx2] [--stats] [--entry NAME | --test-case NAME BASENAME ...] [-o PATH] FILE.gd ..."
    );
    exit(status);
}

// The verification driver proves the serialized tree while this process
// retains it. Ordinary assertions may perform I/O and must stay executable.
fn await_proof() -> bool {
    let reply = read_stdin();
    if reply == "keep-contracts\n" {
        return true;
    }
    if reply != "erase-contracts\n" || export_count != 0 {
        return false;
    }
    var n = 1;
    while n <= nodes {
        if tag[n] == D_FN || tag[n] == S_WHILE {
            extra[n] = 0;
        }
        if len(contract_reads) != 0 && payload_uses[n] != 255 {
            payload_uses[n] = payload_uses[n] - contract_reads[n];
        }
        n = n + 1;
    }
    return true;
}

const BACKEND_ELF: i64 = 0;
const BACKEND_C: i64 = 1;
const BACKEND_LLVM: i64 = 2;
const BACKEND_ARM64: i64 = 3;
const BACKEND_RISCV64: i64 = 4;
const BACKEND_ARM64_ELF: i64 = 5;
const BACKEND_RISCV64_ELF: i64 = 6;
const BACKEND_ARM64_MACOS: i64 = 7;
const BACKEND_ARM64_WINDOWS: i64 = 8;
const BACKEND_X86_MACOS: i64 = 9;
const BACKEND_X86_WINDOWS: i64 = 10;
const BACKEND_X86_ASM: i64 = 11;
const BACKEND_WASM: i64 = 12;
const BACKEND_C_LIBRARY: i64 = 13;
const BACKEND_ARM64_PE: i64 = 14;
const BACKEND_X86_PE: i64 = 15;
const BACKEND_WASM_LIBRARY: i64 = 16;
const BACKEND_ARM64_MACHO: i64 = 17;
const BACKEND_X86_MACHO: i64 = 18;
const BACKEND_LA64_ELF: i64 = 19;
const BACKEND_PPC64_ELF: i64 = 20;
const BACKEND_S390X_ELF: i64 = 21;
const BACKEND_X32_ELF: i64 = 22;
const BACKEND_A32_ELF: i64 = 23;
const BACKEND_RV32_ELF: i64 = 24;
const BACKEND_EXTERN_HEADER: i64 = 25;

fn output_backend(option: str) -> i64 {
    if option == "--emit-extern-header" {
        return BACKEND_EXTERN_HEADER;
    }
    if option == "--emit-c-lib" {
        return BACKEND_C_LIBRARY;
    }
    if option == "--emit-wasm-lib" {
        return BACKEND_WASM_LIBRARY;
    }
    if option == "--emit-c" {
        return BACKEND_C;
    }
    if option == "--emit-llvm" {
        return BACKEND_LLVM;
    }
    if option == "--emit-wasm" {
        return BACKEND_WASM;
    }
    if option == "--emit-arm64" {
        return BACKEND_ARM64;
    }
    if option == "--emit-riscv64" {
        return BACKEND_RISCV64;
    }
    if option == "--emit-arm64-elf" {
        return BACKEND_ARM64_ELF;
    }
    if option == "--emit-riscv64-elf" {
        return BACKEND_RISCV64_ELF;
    }
    if option == "--emit-loongarch64-elf" {
        return BACKEND_LA64_ELF;
    }
    if option == "--emit-powerpc64le-elf" {
        return BACKEND_PPC64_ELF;
    }
    if option == "--emit-s390x-elf" {
        return BACKEND_S390X_ELF;
    }
    if option == "--emit-riscv32-elf" {
        return BACKEND_RV32_ELF;
    }
    if option == "--emit-i686-elf" {
        return BACKEND_X32_ELF;
    }
    if option == "--emit-armv7-elf" {
        return BACKEND_A32_ELF;
    }
    if option == "--emit-arm64-pe" {
        return BACKEND_ARM64_PE;
    }
    if option == "--emit-x86_64-pe" {
        return BACKEND_X86_PE;
    }
    if option == "--emit-arm64-macho" {
        return BACKEND_ARM64_MACHO;
    }
    if option == "--emit-x86_64-macho" {
        return BACKEND_X86_MACHO;
    }
    if option == "--emit-arm64-macos" {
        return BACKEND_ARM64_MACOS;
    }
    if option == "--emit-arm64-windows" {
        return BACKEND_ARM64_WINDOWS;
    }
    if option == "--emit-x86_64" {
        return BACKEND_X86_ASM;
    }
    if option == "--emit-x86_64-macos" {
        return BACKEND_X86_MACOS;
    }
    if option == "--emit-x86_64-windows" {
        return BACKEND_X86_WINDOWS;
    }
    return BACKEND_ELF;
}

// Every backend consumes the same checked tree that the proof engine sees.
// Native representation changes run only for the emitter that understands them.
fn codegen(backend: i64, f: i64, output: str) {
    if backend == BACKEND_EXTERN_HEADER {
        emit_extern_header(output);
        return;
    }
    optimize(backend != BACKEND_ELF);
    if backend == BACKEND_ELF {
        // Share arithmetic emitters with the other x86-64 targets. Linux
        // retains its own register allocation, call ABI and ELF writer.
        asm_arch = ASM_X64;
        asm_direct = true;
        emit_executable(f, output);
    } else if backend == BACKEND_C || backend == BACKEND_C_LIBRARY {
        emit_portable(f, output);
    } else if backend == BACKEND_LLVM {
        emit_llvm(f, output);
    } else if backend == BACKEND_WASM || backend == BACKEND_WASM_LIBRARY {
        emit_wasm(f, output);
    } else if backend == BACKEND_ARM64_ELF || backend == BACKEND_ARM64 {
        emit_assembly(f, output, ASM_A64, ASM_ELF, backend == BACKEND_ARM64_ELF);
    } else if backend == BACKEND_RISCV64_ELF || backend == BACKEND_RISCV64 {
        emit_assembly(f, output, ASM_RV64, ASM_ELF, backend == BACKEND_RISCV64_ELF);
    } else if backend == BACKEND_LA64_ELF {
        emit_assembly(f, output, ASM_LA64, ASM_ELF, true);
    } else if backend == BACKEND_PPC64_ELF {
        emit_assembly(f, output, ASM_PPC64, ASM_ELF, true);
    } else if backend == BACKEND_S390X_ELF {
        emit_assembly(f, output, ASM_S390X, ASM_ELF, true);
    } else if backend == BACKEND_RV32_ELF {
        emit_assembly(f, output, ASM_RV32, ASM_ELF, true);
    } else if backend == BACKEND_X32_ELF {
        emit_assembly(f, output, ASM_X32, ASM_ELF, true);
    } else if backend == BACKEND_A32_ELF {
        emit_assembly(f, output, ASM_A32, ASM_ELF, true);
    } else if backend == BACKEND_X86_ASM {
        emit_assembly(f, output, ASM_X64, ASM_ELF, false);
    } else if backend == BACKEND_ARM64_PE || backend == BACKEND_ARM64_WINDOWS {
        emit_assembly(f, output, ASM_A64, ASM_COFF, backend == BACKEND_ARM64_PE);
    } else if backend == BACKEND_X86_PE || backend == BACKEND_X86_WINDOWS {
        emit_assembly(f, output, ASM_X64, ASM_COFF, backend == BACKEND_X86_PE);
    } else if backend == BACKEND_ARM64_MACHO || backend == BACKEND_ARM64_MACOS {
        emit_assembly(f, output, ASM_A64, ASM_MACHO, backend == BACKEND_ARM64_MACHO);
    } else if backend == BACKEND_X86_MACHO || backend == BACKEND_X86_MACOS {
        emit_assembly(f, output, ASM_X64, ASM_MACHO, backend == BACKEND_X86_MACHO);
    } else {
        panic("internal error: unknown backend");
    }
}

var emit_code: bool = false;

fn main() -> i64 {
    init_names();
    var entry = "main";
    var entry_set = false;
    var output = "";
    var backend = BACKEND_ELF;
    var output_set = false;
    var check_only = false;
    var library = false;
    var dump = false;
    var emit_ir = false;
    var pending_proof = false;
    var stats = false;
    var workers_set = false;
    let files = vec(argc());
    var count = 0;
    var i = 1;
    while i < argc() {
        let s = arg(i);
        let emitter = output_backend(s);
        if s == "--check" {
            check_only = true;
        } else if emitter != BACKEND_ELF {
            if backend != BACKEND_ELF {
                usage(2);
            }
            backend = emitter;
        } else if s == "--scalar" {
            scalar_only = true;
        } else if s == "--workers" {
            i = i + 1;
            if workers_set || i == argc() {
                usage(2);
            }
            parallel_workers = worker_count(arg(i));
            workers_set = true;
        } else if s == "--sse2" {
            sse2_only = true;
        } else if s == "--avx2" {
            avx2_limit = true;
        } else if s == "--debug" || s == "-g" {
            debug_info = true;
        } else if s == "--stats" {
            stats = true;
        } else if s == "--lib" {
            library = true;
        } else if s == "--dump-ir" {
            dump = true;
        } else if s == "--emit-ir" {
            emit_ir = true;
        } else if s == "--await-proof" {
            pending_proof = true;
        } else if s == "--test-case" {
            if i + 2 >= argc() {
                usage(2);
            }
            add_test_case(arg(i + 1), arg(i + 2));
            i = i + 2;
        } else if s == "--export" || s == "--header" {
            i = i + 1;
            if i == argc() || len(arg(i)) == 0 {
                usage(2);
            }
            if s == "--export" {
                add_export(arg(i));
            } else if len(export_header) == 0 {
                export_header = arg(i);
            } else {
                usage(2);
            }
        } else if s == "-o" || s == "--entry" {
            i = i + 1;
            if i == argc() {
                usage(2);
            }
            if s == "-o" {
                output = arg(i);
                output_set = true;
            } else {
                entry = arg(i);
                entry_set = true;
            }
        } else if s == "--version" {
            println(
                "gordonc 0.1.0 (x86_64-linux ELF, AArch64/RV64/LoongArch64/PowerPC64LE/s390x ELF, i686/ARMv7/RV32 ELF32, x86-64/AArch64 PE32+ and Mach-O, x86-64/AArch64/RV64 assembly, WebAssembly and WASI Preview 1, LLVM IR, C11)"
            );
            return 0;
        } else if s == "--help" || s == "-h" {
            usage(0);
        } else if len(s) == 0 || s[0] == '-' {
            usage(2);
        } else {
            if i > 32767 {
                fail(0, "too many source files");
            }
            files[count] = i;
            count = count + 1;
        }
        i = i + 1;
    }
    if backend != BACKEND_ELF && (check_only || dump || library || sse2_only || avx2_limit) {
        usage(2);
    }
    if workers_set && (
        scalar_only || debug_info || check_only || dump || library || (
            backend == BACKEND_C_LIBRARY || backend == BACKEND_WASM_LIBRARY || backend == BACKEND_EXTERN_HEADER
        )
    ) {
        fail(0, "--workers requires an optimized executable build");
    }
    if debug_info && (check_only || dump || emit_ir || library || !debug_backend(backend)) {
        fail(0, "--debug requires a direct Linux ELF build");
    }
    let header = backend == BACKEND_EXTERN_HEADER;
    if header && (entry_set || suite_count != 0 || emit_ir) {
        usage(2);
    }
    let exporting = backend == BACKEND_C_LIBRARY || backend == BACKEND_WASM_LIBRARY;
    if suite_count != 0 && (
        entry_set || exporting || dump || emit_ir || pending_proof || check_only || library || debug_info
    ) {
        usage(2);
    }
    if exporting != (export_count > 0) || exporting != (len(export_header) > 0) {
        usage(2);
    }
    if exporting {
        if !output_set || entry != "main" {
            usage(2);
        }
        if output == export_header || same_file(output, export_header) {
            fail(0, "library header and implementation must use distinct output paths");
        }
    }
    if !output_set {
        output = "a.out";
        if header {
            output = "a.h";
        } else if backend == BACKEND_C {
            output = "a.c";
        } else if backend == BACKEND_LLVM {
            output = "a.ll";
        } else if backend == BACKEND_WASM {
            output = "a.wasm";
        } else if backend == BACKEND_ARM64 {
            output = "a.s";
        } else if backend == BACKEND_RISCV64 {
            output = "a.riscv64.s";
        } else if backend == BACKEND_ARM64_PE || backend == BACKEND_X86_PE {
            output = "a.exe";
        } else if backend == BACKEND_ARM64_MACOS {
            output = "a.arm64-macos.s";
        } else if backend == BACKEND_ARM64_WINDOWS {
            output = "a.arm64-windows.s";
        } else if backend == BACKEND_X86_ASM {
            output = "a.x86_64.s";
        } else if backend == BACKEND_X86_MACOS {
            output = "a.x86_64-macos.s";
        } else if backend == BACKEND_X86_WINDOWS {
            output = "a.x86_64-windows.s";
        }
    }
    if pending_proof && (!emit_ir || entry != "main") {
        usage(2);
    }
    if count == 0 || (library && !check_only && !dump) || (
        emit_ir && (dump || check_only || library)
    ) {
        usage(2);
    }
    emit_code = !check_only && !dump;
    // Checking and IR dumps need binding and region diagnostics, but no
    // register candidates or aggregate placement for a backend.
    if !emit_code {
        scalar_only = true;
    }
    i = 0;
    while i < count {
        if emit_code && same_file(output, arg(files[i])) {
            fail(0, concat("output would overwrite an input file: ", output));
        }
        if exporting && same_file(export_header, arg(files[i])) {
            fail(0, concat("header would overwrite an input file: ", export_header));
        }
        let input = read_file(arg(files[i]));
        if i == 0 && count > 1 {
            reserve_package(count, len(input));
        }
        parse_file(files[i], input);
        i = i + 1;
    }
    if emit_code && (needs_float_io || (uses_float && uses_print)) {
        load_float_io();
    }
    if emit_code && uses_uint {
        load_uint_helpers(
            backend == BACKEND_X32_ELF || backend == BACKEND_A32_ELF || backend == BACKEND_RV32_ELF
        );
    }
    var entry_id = intern(entry, 0, len(entry), 0);
    specialize_program();
    if suite_count != 0 {
        entry_id = suite_entry();
    }
    let f = check_program(entry_id, library || exporting || header || suite_count != 0);
    if exporting {
        check_exports();
    }
    if dump || emit_ir {
        dump_ir();
    }
    if pending_proof && !await_proof() {
        return 1;
    }
    if emit_code {
        if emit_ir {
            // Code and proof input share one parse, but the ELF header needs fresh zeroes.
            image = buf(4096);
        }
        if debug_info {
            dbg_init(files, count);
        }
        codegen(backend, f, output);
    }
    if stats {
        eprint("nodes=");
        eprint(nodes);
        eprint(" functions=");
        eprint(work_end);
        eprint(" parallel_loops=");
        eprint(parallel_loops);
        eprint(" parallel_reductions=");
        eprint(parallel_reductions);
        eprint(" copies=");
        eprint(copy_loops);
        eprint(" series=");
        eprint(series_loops);
        eprint(" vector_loops=");
        eprint(vector_loops);
        eprint(" lane_loops=");
        eprint(lane_loops);
        eprint(" dword_loops=");
        eprint(dword_loops);
        eprint(" float_loops=");
        eprint(float_loops);
        eprint(" madd_loops=");
        eprint(madd_loops);
        eprint(" row_loops=");
        eprint(row_loops);
        eprint(" masks=");
        eprint(mask_loops);
        eprint(" strided=");
        eprint(strided_fills);
        eprint(" flags=");
        eprint(flag_arrays);
        eprint(" streams=");
        eprint(stream_loops);
        eprint(" histograms=");
        eprint(histograms);
        eprint(" periodic=");
        eprint(periodic_histograms);
        eprint(" packed_reads=");
        eprint(packed_reads);
        eprint(" packed_writes=");
        eprint(packed_writes);
        eprint(" proven_indices=");
        eprint(proven_indices);
        eprint(" versioned_ranges=");
        eprint(versioned_ranges);
        eprint(" inlined=");
        eprint(inlined_calls);
        eprint(" rerolled=");
        eprint(rerolled);
        eprint(" compact_vec=");
        eprint(bit(compact_vec));
        eprint(" shifted_loops=");
        eprint(shifted_loops);
        eprint(" stack_values=");
        eprint(stack_values);
        eprint(" stack_arrays=");
        eprint(stack_arrays);
        eprint(" local_arenas=");
        eprint(local_arenas);
        eprint(" bytes=");
        eprintln(offset);
    }
    return 0;
}
