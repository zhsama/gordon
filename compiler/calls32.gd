// ARMv7 and i686 hold a language word in one 64-bit floating-point
// register. The call boundary always uses the integer ABI, even for f64.
// Builtins can have three arguments. User calls already staged any excess
// arguments on the stack, including a hidden recursion measure.
fn a32_call(f: i64, name: str) {
    if f == 0 {
        a32_stack(-8);
        a32_mem(false, 2, ASM_SP, 0);
    }
    a32_get(0, 0, 1);
    a32_get(1, 2, 3);
    if f == 0 {
        machine_call(name);
        a32_stack(8);
    } else {
        machine_jump(val[f]);
    }
    a32_put(0, 0, 1);
}

// i386 uses the caller's outgoing area for every argument. Only runtime
// calls and compiler-inserted numeric helpers arrive in logical registers.
fn x32_call(f: i64, name: str, prepared: bool) {
    if !prepared {
        x32_stack(-32);
        x32_mem(false, 0, ASM_SP, 0);
        x32_mem(false, 1, ASM_SP, 8);
        x32_mem(false, 2, ASM_SP, 16);
    }
    if f == 0 {
        machine_call(name);
    } else {
        machine_jump(val[f]);
    }
    if !prepared {
        x32_stack(32);
    }
    x32_put(0, 0, 2);  // EDX:EAX
}
