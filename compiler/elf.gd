// Static PIE with no interpreter. Only debug builds include sections. The kernel supplies
// zero-filled writable pages for the runtime state and mutable globals.
const ELF_ENTRY: i64 = 232;
const GLOBAL_BASE: i64 = 128;
var fixups: vec = vec(0);
var addresses: vec = vec(0);
var worklist: vec32 = vec32(0);
var work_end: i64 = 0;
var runtime_base: i64 = 0;
var needs_runtime: bool = false;

fn elf_field(at: i64, width: i64, value: i64, big: bool) {
    var i = 0;
    while i < width {
        let index = if big { width - i - 1 } else { i };
        image[at + index] = value >> (8 * i);
        i = i + 1;
    }
}

fn load_segment(at: i64, flags: i64, addr: i64, file_size: i64, memory_size: i64, align: i64) {
    let big = image[5] == 2;
    elf_field(at, 4, 1, big);
    elf_field(at + 4, 4, flags, big);
    elf_field(at + 16, 8, addr, big);
    elf_field(at + 24, 8, addr, big);
    elf_field(at + 32, 8, file_size, big);
    elf_field(at + 40, 8, memory_size, big);
    elf_field(at + 48, 8, align, big);
}

fn elf_header(state_base: i64, arch: i64, entry: i64, flags: i64) {
    let big = arch == ASM_S390X;
    let align = if arch == ASM_X64 { 4096 } else { 65536 };
    patch32(0, 0x464c457f);
    image[4] = 2;
    image[5] = if big { 2 } else { 1 };
    image[6] = 1;
    elf_field(16, 2, 3, big);
    elf_field(18, 2, arch, big);
    elf_field(20, 4, 1, big);
    elf_field(24, 8, entry, big);
    elf_field(32, 8, 64, big);
    elf_field(48, 4, flags, big);
    elf_field(52, 2, 64, big);
    elf_field(54, 2, 56, big);
    elf_field(56, 2, 3, big);
    load_segment(64, 5, 0, offset, offset, align);
    load_segment(120, 6, state_base, 0, GLOBAL_BASE + global_count * 8, align);
    elf_field(176, 4, 0x6474e551, big);  // PT_GNU_STACK
    elf_field(180, 4, 6, big);
    elf_field(224, 8, 4096, big);
}

fn relative(label: i64) {
    let previous = fixups[label];
    fixups[label] = offset;
    emit32(previous);
}

fn runtime_ref(handler: i64) {
    needs_runtime = true;
    relative(runtime_base + handler);
}

fn schedule_function(f: i64) {
    if tag[f] == D_EXTERN {
        named_error(f, "extern fn requires --link, --backend llvm or --backend c: ", val[f]);
    }
    let name = val[f];
    if addresses[name] == 0 {
        worklist[work_end] = f;
        work_end = work_end + 1;
        addresses[name] = -1;
    }
}

fn call_fn(f: i64, result_slot: i64) {
    schedule_function(f);
    // RAX is free after argument placement. A nonrecursive entry has no
    // previous measure, represented by the largest unsigned machine word.
    let measure = measure_rule(f);
    if measure != 0 {
        let previous = previous_measure(f);
        if previous != 0 {
            read_value(previous, AX);
        } else {
            imm(AX, -1);
        }
    } else if result_slot != 0 {
        stack_values = stack_values + 1;
        memory(0x8d, AX, BP, slot_offset(result_slot));
    } else if result_destination(f) != 0 {
        imm(AX, 0);
    }
    byte(0xe8);
    relative(val[f]);
}

fn string_address(reg: i64, id: i64) {
    rex(reg, 0, 0);
    byte(0x8d);
    byte(5 | ((reg & 7) << 3));
    relative(next_name + id);
}

fn start_program(f: i64) -> i64 {
    byte(0x4c);
    byte(0x8d);
    byte(0x3d);
    let state_ref = offset;
    emit32(0);
    load(AX, SP, 0);
    store(AX, STATE, 0);
    memory(0x8d, AX, SP, 8);
    store(AX, STATE, 8);
    if sse2_only {
        append("\x41\xc6\x47\x30\x01");
    }
    var d = first_decl;
    while d != 0 {
        if tag[d] == D_GLOBAL {
            let e = left[d];
            if tag[e] == E_CALL || tag[e] == E_STR || val[e] != 0 {
                generate(e);
                save_value(d, AX);
            }
        }
        d = link[d];
    }
    call_fn(f, 0);
    if ty[f] == VOID {
        imm(DI, 0);
    } else {
        mov(DI, AX);
    }
    imm(AX, 231);  // exit_group also stops any remaining helper threads.
    byte(0x0f);
    byte(0x05);
    return state_ref;
}

fn finish_image() {
    if needs_runtime {
        link_runtime();
    }
    var id = USER_NAME;
    while id < next_name {
        let uses = fixups[next_name + id];
        if uses != 0 {
            resolve(uses, offset);
            emit_string(id, false);
        }
        id = id + 1;
    }
}

fn emit_executable(f: i64, output: str) {
    offset = ELF_ENTRY;
    if nodes > 4096 {
        image = buf(nodes * 4);
    }
    // Concrete functions have unique names. Reserve disjoint label ranges
    // for functions, string literals and runtime offsets.
    runtime_base = 2 * next_name;
    fixups = vec(runtime_base + len(RT_IMAGE));
    addresses = vec(next_name);
    worklist = vec32(next_name);
    registers = buf(nodes + 1);
    let state_ref = start_program(f);
    var i = 0;
    while i < work_end {
        let d = worklist[i];
        addresses[val[d]] = offset;
        dbg_begin(i);
        generate_fn(d);
        dbg_end(i);
        i = i + 1;
    }
    i = 0;
    while i < work_end {
        let name = val[worklist[i]];
        resolve(fixups[name], addresses[name]);
        i = i + 1;
    }
    finish_image();
    let state_base = (offset + 4095) & -4096;
    patch32(state_ref, state_base - state_ref - 4);
    elf_header(state_base, ASM_X64, ELF_ENTRY, 0);
    dbg_finish(f);
    write_exe(output, text(image, offset));
}
