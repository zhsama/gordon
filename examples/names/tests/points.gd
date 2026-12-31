fn names::test_signed_x() {
    assert(metric::x(metric::Point(-1, 0)) == -1);
    assert(pixels::x(pixels::Point(0, 0)) == 0);
}
