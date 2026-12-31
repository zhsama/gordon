#include "gordon_extern.h"
#include <stdlib.h>
#include <string.h>

static int64_t step;

void blank(const char *text, int64_t size, uint8_t *buffer, int64_t capacity) {
    if (size || capacity || step) abort();
    step = 10;
}

int64_t sequence(void) { return ++step; }
double d0(double x) { return x; }

uint64_t observe(int64_t *v, int64_t n, uint64_t tick) {
    if (n != 2 || tick != ~UINT64_C(13) || step != 13) abort();
    v[1] = v[0];
    return ~UINT64_C(0x123456789);
}

double probe(int64_t before, double a, const char *data, int64_t size, double b,
             uint8_t *bytes, int64_t nbytes, double c, uint32_t *words, int64_t nwords,
             double d, int64_t *integers, int64_t nints, double e, double *floats,
             int64_t nfloats, double f, int64_t *alias, int64_t nalias, double g,
             int64_t after, double h, uint64_t middle, double i, int64_t tail, double j) {
    if (before != 11 || after != 12 || middle != ~UINT64_C(0x123456789) || tail != 14 ||
        nbytes != 4 || nwords != 3 || nints != 2 || nfloats != 1 || nalias != nints ||
        integers != alias || integers[1] != integers[0] || bytes[3] != 254 ||
        words[2] != UINT32_MAX - 1 || size != 5 || memcmp(data, "\0\377a\r\n", 5) ||
        a != 0.5 || b != 1.5 || c != 2.5 || d != 3.5 || e != 4.5 || f != 5.5 ||
        g != 6.5 || h != 7.5 || i != 8.5 || j != 9.5) abort();
    uint64_t bits;
    memcpy(&bits, floats, sizeof bits);
    if (bits != (UINT64_C(1) << 63)) abort();
    alias[0] = INT64_MIN;
    words[2] = UINT32_MAX;
    bytes[3] = (uint8_t)data[1];
    memcpy(floats, &integers[1], sizeof bits);
    return a + b + c + d + e + f + g + h + i + j + 0.25;
}
