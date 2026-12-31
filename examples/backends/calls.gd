// Count entries into Gordon functions before LLVM can inline them. The
// compiler-generated wrapper reports the total on normal return.
const START: str = "\nentry:\n";
const RESULT: str = "\n  ret i64 ";
const COUNTER: str = "\n@gordon.calls = internal global i64 0, align 8\n";
const HIT: str = "  %calls.old = load i64, ptr @gordon.calls\n  %calls.new = add i64 %calls.old, 1\n  store i64 %calls.new, ptr @gordon.calls\n";
const REPORT: str = "\n  %calls.total = load i64, ptr @gordon.calls\n  call i64 @gd_print_int(i64 %calls.total, i64 2, i64 1)";

fn starts(s: str, at: i64, prefix: str) -> bool {
    if len(prefix) > len(s) - at {
        return false;
    }
    for j in 0..len(prefix) {
        if s[at + j] != prefix[j] {
            return false;
        }
    }
    return true;
}

fn put(out: buf, at: i64, s: str) -> i64 {
    for i in 0..len(s) {
        out[at + i] = s[i];
    }
    return at + len(s);
}

fn instrument(module: str) -> str {
    var entries = 0;
    for i in 0..len(module) {
        if module[i] == '\n' && starts(module, i, START) {
            entries = entries + 1;
        }
    }
    if entries < 2 {
        panic("expected gd_entry and a Gordon function");
    }
    let size = len(module) + len(COUNTER) + (entries - 1) * len(HIT) + len(REPORT);
    let out = buf(size);
    var pos = 0;
    var seen = 0;
    var reports = 0;
    var insert_at = 0;
    for i in 0..len(module) {
        if module[i] == '\n' {
            if starts(module, i, START) {
                seen = seen + 1;
                if seen > 1 {
                    insert_at = i + len(START);
                }
            } else if seen == 1 && starts(module, i, RESULT) {
                pos = put(out, pos, REPORT);
                reports = reports + 1;
            }
        }
        out[pos] = module[i];
        pos = pos + 1;
        if i + 1 == insert_at {
            pos = put(out, pos, HIT);
        }
    }
    pos = put(out, pos, COUNTER);
    assert(reports == 1 && pos == size);
    return text(out, pos);
}

fn main() {
    if argc() != 8 || arg(1) != "--gordon-backend-v1" || arg(3) != "llvm" {
        panic("use this plugin with --backend llvm or --emit-llvm");
    }
    write_file(arg(7), instrument(read_file(arg(6))));
}
