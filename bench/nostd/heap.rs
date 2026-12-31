extern crate alloc;

use alloc::vec;
use core::alloc::{GlobalAlloc, Layout};
use core::arch::asm;
use core::ptr;

struct Mmap;

#[global_allocator]
static ALLOCATOR: Mmap = Mmap;

// Each array gets its own anonymous mapping, zero-filled and page-aligned.
unsafe impl GlobalAlloc for Mmap {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        if layout.align() > 4096 {
            return ptr::null_mut();
        }
        let addr: isize;
        unsafe {
            asm!("syscall", inlateout("rax") 9isize => addr,
                 in("rdi") 0, in("rsi") layout.size(),
                 in("rdx") 3, in("r10") 0x22, // READ | WRITE, PRIVATE | ANONYMOUS
                 in("r8") -1isize, in("r9") 0,
                 lateout("rcx") _, lateout("r11") _, options(nostack));
        }
        if addr < 0 {
            ptr::null_mut()
        } else {
            addr as *mut u8
        }
    }

    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        unsafe { self.alloc(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe {
            asm!("syscall", inlateout("rax") 11isize => _, in("rdi") ptr,
                 in("rsi") layout.size(), lateout("rcx") _, lateout("r11") _,
                 options(nostack));
        }
    }
}
