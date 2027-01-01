fn test_crc32c_castagnoli() {
    assert(crc32c_str("") == 0);
    assert(crc32c_str("123456789") == 0xe3069283);
    let zero = buf(32);
    assert(crc32c_buf(zero) == 0x8a9136aa);
    for i in 0..32 {
        zero[i] = 255;
    }
    assert(crc32c_buf(zero) == 0x62a8ab43);
    for i in 0..32 {
        zero[i] = i;
    }
    assert(crc32c_buf(zero) == 0x46dd794e);
    for i in 0..32 {
        zero[i] = 31 - i;
    }
    assert(crc32c_buf(zero) == 0x113fdb5c);
}

fn _check_crc_size(n: i64, expected: i64) {
    let b = buf(n);
    for i in 0..n {
        b[i] = i * 73 + 19;
    }
    assert(crc32c_buf(b) == expected);
    assert(crc32c_str(text(b, n)) == expected);
}

fn test_crc32c_fold_tails() {
    _check_crc_size(7, 0x970d06f8);
    _check_crc_size(8, 0xda38de75);
    _check_crc_size(15, 0x81cf75ff);
    _check_crc_size(16, 0xc5463d9e);
    _check_crc_size(255, 0xc66153da);
    _check_crc_size(256, 0x42e5f56d);
    _check_crc_size(257, 0x8fdf5d8e);
    _check_crc_size(511, 0x93fda680);
    _check_crc_size(512, 0x78779b73);
    _check_crc_size(513, 0x33c3b7a8);
    _check_crc_size(3071, 0xc58829d6);
    _check_crc_size(3072, 0x0fa5d3c7);
    _check_crc_size(3073, 0x463b8036);
    _check_crc_size(6149, 0x7d98f5bf);
}
