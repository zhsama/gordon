fn count_byte(data: &[u8], needle: u8) -> usize {
    let mut count = 0usize;
    let mut i = 0usize;
    while i < data.len() {
        if data[i] == needle {
            count = count.wrapping_add(1);
        }
        i = i.wrapping_add(1);
    }
    count
}

fn main() {
    let n = std::env::args().nth(1).unwrap().parse::<usize>().unwrap();
    let mut data = vec![0u8; n];
    let mut i = 0usize;
    while i < n {
        data[i] = (i.wrapping_mul(37).wrapping_add(i >> 7).wrapping_add(n) & 255) as u8;
        i = i.wrapping_add(1);
    }
    let mut checksum = 0usize;
    let mut q = 0usize;
    while q < 64 {
        let count = count_byte(&data, (n.wrapping_add(q.wrapping_mul(37)) & 255) as u8);
        checksum = checksum.wrapping_mul(31).wrapping_add(count) & 2147483647;
        q = q.wrapping_add(1);
    }
    println!("{checksum}");
}
