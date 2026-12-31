// Gordon port of threeway stdlib benchmark: json (original contract)
// Upstream provenance:
//   - yetone/ichor (6e22019522f99683516ba93519312d186dbfa5bf) bench/std_ichor/json.ichor (MIT)
//   - egoist/grace (abfe919327c6edf4a094bba423ef0173ed3c487c) bench/std_grace/json.grace, bench/blood/std_bench.blood (MIT)
// Classification: Pure-Gordon application port (`json_lib`, full RFC 8259 flat-tape parser;
//   Gordon `std` does not include a JSON parser).
// Shared input: /tmp/grace_std_bench/payload.json (read-only, 100,000 records, 7,827,791 B).
// Contract: Fully parse the entire RFC 8259 JSON document into a flat tape, verify validity,
//   and print the root container length (100000).
// Optional CLI: `json [PATH]` to verify small-range and malformed JSON test files.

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
    println(json::doc_len(doc));
    return 0;
}
