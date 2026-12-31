"""Reference outputs, computed outside the timed region from the selected inputs."""

from math import isqrt


def echo(text):
    return text + "\n"


def mix(n):
    x = n
    for i in range(n):
        x = ((x ^ (x >> 11)) * 1103515245 + i) % (1 << 31)
    return f"{x}\n"


def sieve(n):
    prime = bytearray([1]) * (n + 1)
    prime[:2] = b"\0\0"
    for p in range(2, isqrt(n) + 1):
        if prime[p]:
            prime[p*p::p] = bytes(n // p - p + 1)
    total = sum(i for i, flag in enumerate(prime) if flag)
    return f"{sum(prime)}\n{total}\n"


def heapsort(n):
    state = n
    values = []
    for _ in range(n):
        state = (1664525 * state + 1013904223) % (1 << 31)
        values.append(state // 4096)
    checksum = 0
    for value in sorted(values):
        checksum = (checksum * 65599 + value) % (1 << 31)
    return f"{checksum}\n"


def scan(n):
    data = bytes((i * 37 + (i >> 7) + n) & 255 for i in range(n))
    checksum = 0
    for q in range(64):
        count = data.count((n + q * 37) & 255)
        checksum = (checksum * 31 + count) % (1 << 31)
    return f"{checksum}\n"


# The first input is measured. The others exercise edge cases for each build.
CASES = {
    "scan": (scan, [2_097_155, 0, 1, 15, 16, 17, 1003]),
    "echo": (echo, ["hello world", "", "你好"]),
    "mix": (mix, [24_000_000, 0, 1, 257]),
    "sieve": (sieve, [10_000_000, 0, 2, 49, 101]),
    "heapsort": (heapsort, [400_000, 0, 1, 2, 101, 4096]),
}
