use core::arch::{asm, global_asm};

// Linux x86-64 starts with argc followed by the argv pointers on the stack.
global_asm!(
    ".global _start",
    "_start:",
    "mov rdi, [rsp]",
    "lea rsi, [rsp + 8]",
    "call start",
);

#[repr(transparent)]
pub struct Arg(*const u8);

#[unsafe(no_mangle)]
unsafe extern "C" fn start(argc: usize, argv: *const Arg) -> ! {
    // The kernel supplies argc NUL-terminated arguments valid until process exit.
    crate::run(unsafe { core::slice::from_raw_parts(argv, argc) });
    exit(0)
}

impl Arg {
    pub fn bytes(&self) -> &'static [u8] {
        unsafe {
            let mut len = 0;
            // Keep the compiler from lowering the loop to a libc strlen call.
            while self.0.add(len).read_volatile() != 0 {
                len += 1;
            }
            core::slice::from_raw_parts(self.0, len)
        }
    }
}

fn exit(code: usize) -> ! {
    unsafe { asm!("syscall", in("rax") 60, in("rdi") code, options(noreturn)) }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    exit(1)
}

pub fn write_all(mut bytes: &[u8]) {
    while !bytes.is_empty() {
        let written: isize;
        unsafe {
            asm!("syscall", inlateout("rax") 1isize => written, in("rdi") 1,
                 in("rsi") bytes.as_ptr(), in("rdx") bytes.len(),
                 lateout("rcx") _, lateout("r11") _, options(nostack));
        }
        if written == -4 {
            continue; // EINTR
        }
        if written <= 0 {
            exit(1);
        }
        bytes = &bytes[written as usize..];
    }
}
