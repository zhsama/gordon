fn main() {
    let path = arg(1);
    let data = read_file(path);
    let queries = read_file(concat(path, ".queries"));
    var p = 0;
    while p < len(queries) {
        let end = p + 1 + queries[p];
        let needle = slice(queries, p + 1, end);
        var start = 0;
        while start <= len(data) {
            let hit = str_find(data, needle, start);
            if hit < 0 {
                break;
            }
            println(hit);
            start = hit + 1;
        }
        println(-1);
        p = end;
    }
}
