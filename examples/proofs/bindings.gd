enum Read { Item(i64, i64), End }

enum Search { Found(i64, i64), Missing }

fn read_at(data: vec, i: i64) -> Read
    requires 0 <= i && i <= len(data);
    ensures match result {
        Item(value, after) => { i < len(data) && value == data[i] && after == i + 1 },
        End => { i == len(data) }
    };
{
    if i == len(data) {
        return End();
    }
    return Item(data[i], i + 1);
}

/// Locate the first nonzero value, if one exists.
fn first_nonzero(data: vec) -> Search
    ghost ensures match result {
        Found(index, value) => {
            0 <= index && index < len(data) && value == data[index] && value != 0 && forall(
                k in 0..index,
                data[k] == 0
            )
        },
        Missing => { forall(k in 0..len(data), data[k] == 0) }
    };
{
    var i = 0;
    while let Item(value, after) = read_at(data, i)
        invariant 0 <= i && i <= len(data);
        ghost invariant forall(k in 0..i, data[k] == 0);
        decreases len(data) - i;
    {
        if value != 0 {
            return Found(i, value);
        }
        i = after;
    }
    return Missing();
}

fn position(hit: Search) -> i64
    ensures match hit {
        Found(index, _) => { result == index },
        Missing => { result == -1 }
    };
{
    let Found(index, _) = hit else {
        return -1;
    };
    return index;
}

fn main() {
    let data = vec(4);
    assert(position(first_nonzero(data)) == -1);
    data[2] = 17;
    data[3] = 5;
    let hit = first_nonzero(data);
    assert(position(hit) == 2);
    if let Found(_, value) = hit {
        assert(value == 17);
    } else {
        assert(false);
    }
}
