/// Exchange the first n entries of two independent columns, preserving both tails.
fn swap_prefix(x: vec, y: vec, n: i64)
    requires 0 <= n && n <= len(x) && n <= len(y);
    modifies x, y;
    ghost ensures forall(k in 0..n, x[k] == old(y)[k] && y[k] == old(x)[k]);
    ghost ensures forall(k in n..len(x), x[k] == old(x)[k]);
    ghost ensures forall(k in n..len(y), y[k] == old(y)[k]);
{
    for i in 0..n
        ghost invariant forall(k in 0..i, x[k] == old(y)[k] && y[k] == old(x)[k]);
        ghost invariant forall(k in i..len(x), x[k] == old(x)[k]);
        ghost invariant forall(k in i..len(y), y[k] == old(y)[k]);
    {
        let saved = x[i];
        x[i] = y[i];
        y[i] = saved;
    }
}

struct Columns { left: vec, right: vec, }

fn main() {
    let columns = Columns(vec(3), vec(4));
    columns.left[0] = 7;
    columns.left[2] = 23;
    columns.right[1] = -4;
    columns.right[3] = 42;
    swap_prefix(columns.left, columns.right, 2);
    assert(columns.left[0] == 0 && columns.left[1] == -4);
    assert(columns.right[0] == 7 && columns.right[1] == 0);
    assert(columns.left[2] == 23 && columns.right[3] == 42);
}
