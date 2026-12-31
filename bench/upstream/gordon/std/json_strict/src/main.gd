// Gordon port of strict stdlib benchmark variant: json_strict (full parse + score field sum)
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/json_strict.ichor (MIT)
//   - Shared payload schema from egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/run_stdlib.py (MIT)
// Classification: Pure-Gordon application port (`json_lib`, full RFC 8259 flat-tape parser;
//   Gordon `std` does not include a JSON parser).
// Shared input: /tmp/grace_std_bench/payload.json (read-only, 100,000 records, 7,827,791 B).
// Contract: Fully parse the entire RFC 8259 JSON document into a flat tape, verify validity,
//   extract integer field `"score"` from every element `0..doc.len()` (fallback 0), and print the sum (499950000).
// Optional CLI: `json_strict [PATH]` to verify small-range and malformed JSON test files.

fn main() -> i64 {
    if argc() > 2 {
        return 2;
    }
    let path = if argc() == 2 { arg(1) } else { "/tmp/grace_std_bench/payload.json" };
    let raw = read_file(path);
    let doc = json::parse(raw);
    if !json::is_valid(doc) {
        return 2;
    }
    let n = json::doc_len(doc);
    var sum = 0;
    for i in 0..n {
        sum = sum + json::at_get_i64(doc, i, "score", 0);
    }
    println(sum);
    return 0;
}
