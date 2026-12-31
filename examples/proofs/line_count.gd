fn line_count(data: str) -> i64
    ensures result >= 0 && result <= len(data);
    ensures result == count_if(j in 0..len(data), data[j] == '\n');
{
    var lines = 0;
    for i in 0..len(data)
        invariant lines >= 0 && lines <= i;
        invariant lines == count_if(k in 0..i, data[k] == '\n');
    {
        if data[i] == '\n' {
            lines = lines + 1;
        }
    }
    return lines;
}

fn main() {
    println(line_count(read_stdin()));
}
