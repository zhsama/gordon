#ifndef GORDAN_REDUCE_H
#define GORDAN_REDUCE_H

#include <stdint.h>

// Both signed and unsigned reductions wrap modulo 2^64.
static inline uint64_t gd_merge(uint64_t op, uint64_t a, uint64_t b) {
    switch (op) {
    case '+': return a + b;
    case '*': return a * b;
    case '&': return a & b;
    case '|': return a | b;
    case '^': return a ^ b;
    default: return 0;
    }
}

static inline uint64_t gd_identity(uint64_t op) {
    if (op == '*') return 1;
    if (op == '&') return UINT64_MAX;
    return 0;
}

#endif
