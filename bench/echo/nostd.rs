#![no_std]
#![no_main]

#[path = "../nostd/linux.rs"]
mod linux;

fn run(argv: &[linux::Arg]) {
    linux::write_all(argv[1].bytes());
    linux::write_all(b"\n");
}
