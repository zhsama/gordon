mod linux;

use core::fmt::{self, Write};

static mut ARGV: &[linux::Arg] = &[];

fn run(argv: &'static [linux::Arg]) {
    // Single-threaded startup sets ARGV once, before main can read it.
    unsafe { ARGV = argv };
    main();
}

// Adapt only the I/O used by the unmodified numerical benchmarks.
mod std {
    pub mod env {
        pub fn args() -> impl Iterator<Item = &'static str> {
            let argv = unsafe { crate::ARGV };
            argv.iter()
                .map(|arg| core::str::from_utf8(arg.bytes()).unwrap())
        }
    }
}

struct Stdout;

impl Write for Stdout {
    fn write_str(&mut self, text: &str) -> fmt::Result {
        linux::write_all(text.as_bytes());
        Ok(())
    }
}

macro_rules! println {
    ($($arg:tt)*) => { writeln!(Stdout, $($arg)*).unwrap() };
}
