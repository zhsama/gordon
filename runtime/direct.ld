ENTRY(_start)

/* The executable writer fills two position-independent trampolines before the image. */
/* LLD adds PT_RISCV_ATTRIBUTES after PT_LOAD for RISC-V. Both ELF32
   layouts are smaller than an ELF64 header with just PT_LOAD. */
gd_entry = SIZEOF_HEADERS < 64 + 56 ? 160 : 232;
gd_state = SIZEOF_HEADERS < 64 + 56 ? 192 : 244;

PHDRS {
    image PT_LOAD FILEHDR PHDRS FLAGS(5);
}

SECTIONS {
    .text 0x100 : {
        *(.text.start)
        *(.text .text.*)
        *(.rodata .rodata.* .srodata .srodata.*)
        . = ALIGN(4);
        /* The compiler omits this suffix for ordinary serial builds. */
        g_pool_start = .;
        KEEP(*(.gd.pool))
        . = ALIGN(4);
    } :image
    /* LLD anchors the ELFv2 TOC at .got + 0x8000. Keep only its unused
       header outside the load image and reject actual GOT entries. */
    .got 0 (INFO) : { *(.got) }
    ASSERT(SIZEOF(.got) == (DEFINED(.TOC.) ? 8 : 0), "runtime requires GOT entries")
    /* i386 PIC uses the address of the empty GOTPLT as a base for GOTOFF. */
    .got.plt 0 (INFO) : { *(.got.plt) }
    ASSERT(SIZEOF(.got.plt) <= 12, "runtime requires GOTPLT entries")
    .unexpected : { *(.data* .sdata* .bss* .sbss* .toc* .got* .plt* COMMON) }
    /DISCARD/ : { *(.comment .note* .eh_frame* .ARM.exidx* .ARM.extab*) }
    ASSERT(SIZEOF(.unexpected) == 0, "runtime requires writable data or a GOT")
    ASSERT(SIZEOF(.text) < 65536, "runtime exceeds 16-bit offsets")
}
