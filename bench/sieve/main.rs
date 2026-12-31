fn main() {
    let n = std::env::args().nth(1).unwrap().parse::<usize>().unwrap();
    let mut composite = vec![0u8; n.wrapping_add(1)];
    let mut p = 2usize;
    while p.wrapping_mul(p) <= n {
        if composite[p] == 0 {
            let mut k = p.wrapping_mul(p);
            while k <= n {
                composite[k] = 1;
                k = k.wrapping_add(p);
            }
        }
        p = p.wrapping_add(1);
    }
    let mut count = 0usize;
    let mut sum = 0usize;
    let mut i = 2;
    while i <= n {
        if composite[i] == 0 {
            count = count.wrapping_add(1);
            sum = sum.wrapping_add(i);
        }
        i = i.wrapping_add(1);
    }
    println!("{count}");
    println!("{sum}");
}
