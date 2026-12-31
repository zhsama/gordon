fn match_at(data: &[u8], needle: &[u8], start: usize) -> bool {
    if needle.len() > data.len().wrapping_sub(start) {
        return false;
    }
    let mut j = 0usize;
    while j < needle.len() {
        if data[start.wrapping_add(j)] != needle[j] {
            return false;
        }
        j = j.wrapping_add(1);
    }
    true
}

fn find(data: &[u8], needle: &[u8], start: usize) -> i64 {
    if needle.len() == 0 {
        return start as i64;
    }
    if needle.len() > data.len() {
        return -1;
    }
    let first = needle[0];
    let last = needle.len().wrapping_sub(1);
    let final_byte = needle[last];
    let limit = data.len().wrapping_sub(needle.len()).wrapping_add(1);
    let mut i = start;
    while i < limit {
        if data[i] == first && data[i.wrapping_add(last)] == final_byte && match_at(data, needle, i) {
            return i as i64;
        }
        i = i.wrapping_add(1);
    }
    -1
}

fn main() {
    let path = std::env::args().nth(1).unwrap();
    let data = std::fs::read(&path).unwrap();
    let queries = std::fs::read(&format!("{path}.queries")).unwrap();
    let mut p = 0usize;
    while p < queries.len() {
        let begin = p.wrapping_add(1);
        let end = begin.wrapping_add(queries[p] as usize);
        let needle = &queries[begin..end];
        let mut start = 0usize;
        while start <= data.len() {
            let hit = find(&data, needle, start);
            if hit < 0 {
                break;
            }
            println!("{hit}");
            start = (hit as usize).wrapping_add(1);
        }
        println!("-1");
        p = end;
    }
}
