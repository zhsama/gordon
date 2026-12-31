// Each argument is one word, including raw f64 bits. Logical register zero
// holds expression results. Native calls use the target's integer ABI.
const ASM_ELF: i64 = 0;
const ASM_MACHO: i64 = 1;
const ASM_COFF: i64 = 2;

// ELF machine numbers identify the ISA, independent of the container.
const ASM_X32: i64 = 3;
const ASM_PPC64: i64 = 21;
const ASM_S390X: i64 = 22;
const ASM_A32: i64 = 40;
const ASM_X64: i64 = 62;
const ASM_A64: i64 = 183;
const ASM_RV64: i64 = 243;

// Both RISC-V classes use EM_RISCV. Keep the class outside the ELF field.
const ASM_RV32: i64 = 0x100f3;
const ASM_LA64: i64 = 258;

var asm_format: i64 = ASM_ELF;
var asm_arch: i64 = ASM_A64;
var asm_arg_regs: i64 = 8;
var asm_strings: buf = buf(0);
var asm_next_label: i64 = 0;
var asm_saved: i64 = 0;
var asm_frame: i64 = 0;
var asm_slots: vec32 = vec32(0);

fn asm_narrow() -> bool {
    return asm_arch == ASM_X32 || asm_arch == ASM_A32 || asm_arch == ASM_RV32;
}

fn asm_label() -> i64 {
    asm_next_label = asm_next_label + 1;
    if asm_direct && machine_label_base + asm_next_label == len(fixups) {
        fixups = resize(fixups, len(fixups), len(fixups) * 2);
    }
    return asm_next_label;
}

fn asm_branch_name(label: i64) {
    if asm_format != ASM_MACHO {
        byte('.');
    }
    append("Lb");
    json_integer(label);
}

fn asm_place(label: i64) {
    if asm_direct {
        machine_bind(machine_label_base + label, offset);
        return;
    }
    asm_branch_name(label);
    append(":\n");
}

fn asm_aligned(size: i64) -> i64 {
    return (size + 15) & -16;
}

// Win64 anchors RBP at the bottom of the fixed frame. SysV AMD64,
// Darwin and Windows ARM64 index back from the saved frame pointer.
fn asm_slot(original: i64) -> i64 {
    let index = asm_slots[original] - 1;
    if asm_arch == ASM_X64 && asm_format == ASM_COFF {
        return index * 8;
    }
    if asm_arch == ASM_X64 || asm_format != ASM_ELF {
        return 16 + index * 8 - asm_frame;
    }
    if asm_arch == ASM_A32 {
        return index * 8 - asm_frame;
    }
    if asm_arch == ASM_X32 {
        // ESI and EDI sit immediately below the saved EBP.
        return index * 8 - asm_frame - 8;
    }
    let disp = 8 * (asm_saved + index);
    // Linux AArch64 anchors FP at the bottom of the frame. The other
    // Linux encoders here use the incoming stack pointer.
    if asm_arch == ASM_A64 {
        return disp + 16;
    }
    return disp - asm_frame;
}

fn asm_read(d: i64, r: i64) {
    if registers[d] != 0 {
        asm_move(r, registers[d]);
    } else if tag[d] == D_GLOBAL {
        asm_address(ASM_ADDR, 'g', d);
        asm_load(r, ASM_ADDR, 0);
    } else {
        asm_load(r, ASM_FP, asm_slot(slot[d]));
    }
}

fn asm_write(d: i64, r: i64) {
    if registers[d] != 0 {
        asm_move(registers[d], r);
    } else if tag[d] == D_GLOBAL {
        asm_address(ASM_ADDR, 'g', d);
        asm_store(r, ASM_ADDR, 0);
    } else {
        asm_store(r, ASM_FP, asm_slot(slot[d]));
    }
}

// Pick the highest total loop weight for one register at a time. A block
// local at i excludes the closed interval [i, scope_end[i]]. Parameters,
// pattern fields and quantifier state compete for the entire function.
fn asm_allocate(first: i64, end: i64) {
    asm_saved = 0;
    if asm_arch == ASM_X32 {
        // All eight XMM registers are volatile in the i386 SysV ABI.
        return;
    }
    var capacity = 10;
    if asm_arch == ASM_LA64 {
        capacity = 9;
    } else if asm_arch == ASM_A32 {
        capacity = 8;
    } else if asm_arch == ASM_S390X || asm_arch == ASM_RV32 {
        capacity = 5;
    } else if asm_arch == ASM_RV64 || asm_arch == ASM_PPC64 {
        capacity = 11;
    } else if asm_arch == ASM_X64 {
        capacity = 5 + 2 * bit(asm_format == ASM_COFF);
    }
    // A suffix can skip i or take it and resume just past its scope.
    let score = vec(end - first + 2);
    while asm_saved < capacity {
        var whole = 0;
        var i = end;
        while i >= first {
            var best = score[i + 1 - first];
            if registers[local_ids[i]] == 0 && frequency[i] != 0 {
                let last = scope_end[i];
                if last == 0 {
                    if frequency[i] > frequency[whole] {
                        whole = i;
                    }
                } else {
                    let weight = frequency[i] + score[last + 1 - first];
                    if weight > best {
                        best = weight;
                    }
                }
            }
            score[i - first] = best;
            i = i - 1;
        }
        // A single unit of weight rarely justifies a save and a restore.
        // Filling the last AArch64 pair adds neither instruction.
        let cost = bit(asm_arch != ASM_A64 || (asm_saved & 1) == 0);
        if score[0] <= cost && frequency[whole] <= cost {
            return;
        }
        let reg = ASM_LOCAL + asm_saved;
        if frequency[whole] >= score[0] {
            registers[local_ids[whole]] = reg;
        } else {
            i = first;
            while i <= end {
                if score[i - first] > score[i + 1 - first] {
                    registers[local_ids[i]] = reg;
                    i = scope_end[i] + 1;
                } else {
                    i = i + 1;
                }
            }
        }
        asm_saved = asm_saved + 1;
    }
}

// Block intervals nest or are disjoint. Reuse a spill word as soon as its
// block ends. Map original slots to one-based positions so zero can identify
// the remaining fixed slots, including contiguous fields of old(record).
fn asm_layout(f: i64, first: i64, end: i64) -> i64 {
    let size = frame_sizes[val[f]];
    asm_slots = vec32(size + 1);
    // Register zero survives the return path unless contracts or arena
    // cleanup can intervene. Explicit arenas reserve non-local slots and
    // plan_scopes counts inferred marks in slot[f].
    let count = end - first + 1;
    let plain = extra[f] == 0 && slot[f] == 0 && size == count;
    slot[f] = 0;
    let result_words = bit(ty[f] != VOID && !plain);
    asm_slots[0] = result_words;
    var words = result_words;
    let ends = vec32(count);
    var depth = 0;
    var i = first;
    while i <= end {
        let d = local_ids[i];
        if slot[d] == 0 {
            // Only formal parameters have deferred slot numbers.
            slot[d] = i - first + 1;
        }
        if registers[d] != 0 {
            // Exclude this reservation from the fixed slots below.
            asm_slots[slot[d]] = 1;
        } else if scope_end[i] != 0 {
            while depth > 0 && ends[depth - 1] < i {
                depth = depth - 1;
            }
            ends[depth] = scope_end[i];
            depth = depth + 1;
            asm_slots[slot[d]] = result_words + depth;
            if result_words + depth > words {
                words = result_words + depth;
            }
        }
        i = i + 1;
    }
    i = 1;
    while i <= size {
        if asm_slots[i] == 0 {
            words = words + 1;
            asm_slots[i] = words;
        }
        i = i + 1;
    }
    return words;
}

fn asm_incoming(d: i64, i: i64) {
    if asm_arch == ASM_X64 && i == 0 {
        asm_write(d, AMD64_ARG0);
    } else if i < asm_arg_regs {
        asm_write(d, i);
    } else {
        var disp = 8 * (i - asm_arg_regs);
        if asm_arch == ASM_X64 && asm_format == ASM_COFF {
            disp = disp + asm_frame + 32;
        } else if asm_arch == ASM_X64 || asm_format != ASM_ELF {
            disp = disp + 16;
        } else if asm_arch == ASM_PPC64 {
            disp = disp + PPC_LINKAGE;
        } else if asm_arch == ASM_S390X {
            disp = disp + Z_LINKAGE;
        } else if asm_arch == ASM_X32 {
            disp = disp + 8;
        } else if asm_arch == ASM_A64 {
            disp = disp + asm_frame;
        }
        asm_load(0, ASM_FP, disp);
        asm_write(d, 0);
    }
}

fn asm_prologue(f: i64) {
    let end = last_local[val[f]];
    var first = end;
    while local_ids[first] != 0 {
        first = first - 1;
    }
    first = first + 1;
    asm_allocate(first, end);
    let words = asm_layout(f, first, end);
    if asm_arch == ASM_A64 && asm_format != ASM_ELF {
        // Save whole register pairs so every stack update stays aligned.
        asm_saved = (asm_saved + 1) & -2;
    }
    asm_open_frame(asm_aligned(16 + 8 * (asm_saved + words)));
    var p = left[f];
    var i = 0;
    while p != 0 {
        asm_incoming(p, i);
        i = i + 1;
        p = link[p];
    }
    let measure = measure_rule(f);
    if measure != 0 {
        asm_incoming(measure, i);
    }
}

fn asm_prefix() {
    if asm_format == ASM_MACHO {
        byte('_');
    }
    append("gd_");
}

fn asm_private(kind: i64, id: i64) {
    if asm_format == ASM_ELF {
        append(".L");
    } else {
        asm_prefix();
    }
    byte(kind);
    json_integer(id);
}

fn asm_function_name(f: i64) {
    if f == 0 {
        asm_prefix();
        append("entry");
    } else {
        asm_private('f', f);
    }
}

fn asm_begin(f: i64) {
    if asm_direct {
        if f == 0 {
            machine_begin();
        } else if tag[f] == S_WHILE {
            machine_bind(machine_worker(f), offset);
        } else {
            machine_bind(val[f], offset);
        }
        return;
    }
    if f == 0 {
        append(".text\n.p2align 2\n.global ");
        asm_function_name(f);
        byte('\n');
    } else if asm_arch == ASM_X64 || asm_format != ASM_ELF {
        append(".p2align 2\n");
    }
    if asm_format == ASM_ELF {
        append(".type ");
        asm_function_name(f);
        append(", %function\n");
    } else if asm_format == ASM_COFF {
        append(".def ");
        asm_function_name(f);
        if f == 0 {
            append("\n.scl 2\n");
        } else {
            append("\n.scl 3\n");
        }
        append(".type 32\n.endef\n");
    }
    asm_function_name(f);
    append(":\n");
    if asm_format == ASM_COFF {
        append(".seh_proc ");
        asm_function_name(f);
        byte('\n');
    } else if asm_arch == ASM_X64 || asm_format == ASM_MACHO {
        append(".cfi_startproc\n");
    }
}

fn asm_entry(f: i64) {
    asm_begin(0);
    asm_saved = 0;
    asm_open_frame(16);
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            asm_eval(left[d]);
            asm_write(d, 0);
        }
        d = link[d];
    }
    asm_call_user(f, 0);
    asm_epilogue();
    if !asm_direct && asm_format == ASM_ELF {
        append(".size gd_entry, .-gd_entry\n");
    }
}

fn asm_data() {
    if asm_format != ASM_MACHO {
        append(".bss\n.p2align 3\n");
    }
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            if asm_format == ASM_MACHO {
                append(".zerofill __DATA,__bss,");
                asm_private('g', d);
                append(",8,3\n");
            } else {
                asm_private('g', d);
                append(": .zero 8\n");
            }
        }
        d = link[d];
    }
    if asm_format == ASM_MACHO {
        append(".section __TEXT,__const\n");
    } else if asm_format == ASM_COFF {
        append(".section .rdata,\"dr\"\n");
    } else {
        append(".section .rodata\n");
    }
    var id = USER_NAME;
    while id < next_name {
        if asm_strings[id] != 0 {
            append(".p2align 3\n");
            asm_private('s', id);
            append(": .quad ");
            json_integer(sizes[id]);
            var i = 0;
            while i < sizes[id] {
                if (i & 31) == 0 {
                    append("\n.byte ");
                } else {
                    byte(',');
                }
                json_integer(bytes[start_at[id] + i]);
                i = i + 1;
            }
            byte('\n');
        }
        id = id + 1;
    }
    if asm_format == ASM_ELF {
        append(".section .note.GNU-stack,\"\",%progbits\n");
    } else if asm_format == ASM_MACHO {
        append(".subsections_via_symbols\n");
    }
}

fn emit_assembly(f: i64, output: str, arch: i64, format: i64, direct: bool) {
    asm_arch = arch;
    asm_format = format;
    asm_direct = direct;
    if arch == ASM_X64 {
        asm_arg_regs = if format == ASM_COFF { 4 } else { 6 };
    } else if arch == ASM_S390X {
        asm_arg_regs = 5;
    } else if arch == ASM_RV32 {
        asm_arg_regs = 4;
    } else if arch == ASM_A32 {
        asm_arg_regs = 2;
    } else if arch == ASM_X32 {
        asm_arg_regs = 0;
    }
    addresses = vec(next_name);
    worklist = vec32(next_name);
    registers = buf(nodes + 1);
    asm_strings = buf(next_name);
    offset = 0;
    asm_entry(f);
    var i = 0;
    while i < work_end {
        dbg_begin(i);
        asm_function(worklist[i]);
        dbg_end(i);
        i = i + 1;
    }
    if asm_direct {
        machine_finish(f, output);
        return;
    }
    asm_data();
    let unit = text(image, offset);
    if parallel_loops != 0 {
        write_file(output, concat("/* gordan-parallel-v1 */\n", unit));
    } else {
        write_file(output, unit);
    }
}
