/// Move units between two bins without changing their combined stock.
fn transfer(stock: vec, source: i64, target: i64, units: i64)
    requires 0 <= source && source < len(stock);
    requires 0 <= target && target < len(stock) && source != target;
    requires 0 <= units && units <= stock[source] && 0 <= stock[target];
    requires add_fits(stock[source], stock[target]);
    modifies stock;
    ghost ensures stock[source] == old(stock)[source] - units;
    ghost ensures stock[target] == old(stock)[target] + units;
    ghost ensures forall(
        k in 0..len(stock),
        k == source || k == target || stock[k] == old(stock)[k]
    );
{
    ghost let total = checked_add(stock[source], stock[target]);
    stock[source] = checked_sub(stock[source], units);
    ghost assert(stock[target] == old(stock)[target]);
    stock[target] = checked_add(stock[target], units);
    ghost assert(checked_add(stock[source], stock[target]) == total);
}

fn main() {
    let bins = vec(3);
    bins[0] = 12;
    bins[1] = 9;
    transfer(bins, 0, 2, 5);
    assert(bins[0] == 7 && bins[1] == 9 && bins[2] == 5);
}
