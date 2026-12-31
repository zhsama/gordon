// Each alternative carries just the data relevant to that case.
enum Event { Idle, Score(i64), Notice(str, i64) }

fn describe(event: Event) -> str {
    match event {
        Idle => {
            return "waiting";
        }
        Score(points) => {
            return concat("score ", str_int(points));
        }
        Notice(message, count) => {
            return concat(message, str_int(count));
        }
    }
}

fn main() {
    println(describe(Idle()));
    for i in 1..4 {
        arena {
            println(describe(Score(i * i)));
        }
    }
    println(describe(Notice("rounds ", 3)));
}
