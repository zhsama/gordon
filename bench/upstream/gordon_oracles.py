"""Pure-Python independent mathematical and protocol reference oracles for Gordon ports.

All functions in this module are side-effect free (no filesystem I/O or subprocesses)
and use only the Python standard library.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math

LCG_A = 1103515245
LCG_C = 12345
LCG_MASK = 2147483647
LCG_MOD = 1 << 31


# --- Track 1: threeway core codegen ---

def oracle_collatz(limit: int) -> int:
    if limit <= 50_000:
        total = 0
        for start in range(1, limit + 1):
            n, steps = start, 0
            while n != 1:
                n = (n >> 1) if (n & 1) == 0 else (n * 3 + 1)
                steps += 1
            total += steps
        return total
    memo = [0] * (limit + 1)
    total = 0
    for start in range(2, limit + 1):
        n, steps = start, 0
        path: list[int] = []
        while n != 1:
            if n <= limit and memo[n]:
                steps += memo[n]
                break
            path.append(n)
            n = (n >> 1) if (n & 1) == 0 else (n * 3 + 1)
            steps += 1
        cur = steps
        for v in path:
            if v <= limit:
                memo[v] = cur
            cur -= 1
        total += steps
    return total


def oracle_vec_sum(length: int, passes: int) -> int:
    return sum((i * 17 + 3) % 997 for i in range(length)) * passes


def oracle_sieve(limit: int) -> int:
    if limit <= 2:
        return 0
    is_comp = bytearray(limit)
    p = 2
    while p * p < limit:
        if not is_comp[p]:
            start = p * p
            is_comp[start:limit:p] = b"\x01" * (((limit - 1 - start) // p) + 1)
        p += 1
    count = total = 0
    for i in range(2, limit):
        if not is_comp[i]:
            count += 1
            total += i
    return count ^ total


def oracle_quicksort(length: int, seed: int) -> int:
    arr = [0] * length
    state = seed
    for i in range(length):
        state = (state * LCG_A + LCG_C) & LCG_MASK
        arr[i] = state
    arr.sort()
    checksum = 0
    for v in arr:
        checksum = (checksum * 31 + v) & LCG_MASK
    return checksum


def oracle_tail_lcg_pow(steps: int, seed: int) -> int:
    if steps <= 0:
        return seed
    ra, rc, ba, bc, k = 1, 0, LCG_A, LCG_C, steps
    while k > 0:
        if k & 1:
            ra, rc = (ra * ba) % LCG_MOD, (rc * ba + bc) % LCG_MOD
        ba, bc = (ba * ba) % LCG_MOD, (bc * ba + bc) % LCG_MOD
        k >>= 1
    return (ra * seed + rc) % LCG_MOD


def oracle_tail_lcg_iter(steps: int, seed: int) -> int:
    s = seed
    for _ in range(max(0, steps)):
        s = (s * LCG_A + LCG_C) & LCG_MASK
    return s


# --- Track 2: threeway stdlib / application ports ---

def _make_crc32c_table() -> list[int]:
    poly = 0x82F63B78
    tbl: list[int] = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c >> 1) ^ poly) if (c & 1) else (c >> 1)
        tbl.append(c)
    return tbl


_CRC32C_TABLE = _make_crc32c_table()


def oracle_crc32c_bytes(data: bytes) -> int:
    crc = 0xFFFFFFFF
    tbl = _CRC32C_TABLE
    for b in data:
        crc = (crc >> 8) ^ tbl[(crc ^ b) & 0xFF]
    return crc ^ 0xFFFFFFFF


def oracle_crc32c_bench(n: int) -> str:
    b = bytearray(n)
    for i in range(0, n, 4096):
        b[i] = (i * 19 + 7) & 255
    return f"{oracle_crc32c_bytes(b)}\n"


def oracle_sha256_bench(n: int) -> str:
    b = bytearray(n)
    for i in range(0, n, 4096):
        b[i] = (i * 31 + 17) & 255
    return f"{hashlib.sha256(b).hexdigest()}\n"


def oracle_base64_bench(n: int) -> str:
    b = bytearray(n)
    for i in range(0, n, 4096):
        b[i] = (i * 13 + 5) & 255
    dec = base64.b64decode(base64.b64encode(b), validate=True)
    return f"{len(dec) + sum(dec[j] for j in range(0, len(dec), 4096))}\n"


def oracle_churn_bench(n: int, rounds: int) -> str:
    return f"{sum((i * 17 + r) % 997 for r in range(rounds) for i in range(n))}\n"


def oracle_mapint_bench(n: int, del_n: int) -> str:
    m = {(i * 2654435761) & 2147483647: i * 3 + 7 for i in range(n)}
    acc = sum(m.get((i * 2654435761) & 2147483647, 0) for i in range(n))
    for i in range(del_n):
        m.pop((i * 2654435761) & 2147483647, None)
    return f"{acc + len(m)}\n"


def _lcg_sequence(n: int, seed: int = 42) -> list[int]:
    vals: list[int] = []
    st = seed
    for _ in range(n):
        st = (st * LCG_A + LCG_C) & LCG_MASK
        vals.append(st)
    return vals


def oracle_heap_bench(n: int) -> str:
    vals = _lcg_sequence(n)
    vals.sort(reverse=True)
    chk = 0
    for x in vals:
        chk = (chk * 31 + x) & LCG_MASK
    return f"{chk}\n"


def oracle_sort_bench(n: int) -> str:
    vals = _lcg_sequence(n)
    vals.sort()
    chk = 0
    for x in vals:
        chk = (chk * 31 + x) & LCG_MASK
    return f"{chk}\n"


def oracle_json_doc_len(raw: bytes) -> int:
    obj = json.loads(raw.decode("utf-8"))
    return len(obj) if isinstance(obj, (list, dict)) else 0


def oracle_json_strict_score(raw: bytes) -> int:
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, list):
        return 0
    return sum(
        v for item in obj
        if isinstance(item, dict)
        for v in (item.get("score"),)
        if isinstance(v, int) and not isinstance(v, bool)
    )


# --- blood-clbg kernels ---

def oracle_nbody(n: int) -> str:
    """Exact IEEE-754 binary64 (no-FMA) 5-body symplectic Euler CLBG oracle."""
    pi = 3.141592653589793
    solar_mass = 4.0 * pi * pi
    days_per_year = 365.24

    x = [0.0, 4.84143144246472090e+00, 8.34336671824457987e+00,
         1.28943695621391310e+01, 1.53796971148509165e+01]
    y = [0.0, -1.16032004402742839e+00, 4.12479856412430479e+00,
         -1.51111514016986312e+01, -2.59193146099879641e+01]
    z = [0.0, -1.03622044471123109e-01, -4.03523417114321381e-01,
         -2.23307578892655734e-01, 1.79258772950371181e-01]
    vx = [0.0, 1.66007664274403694e-03 * days_per_year,
          -2.76742510726862411e-03 * days_per_year,
          2.96460137564761618e-03 * days_per_year,
          2.68067772490389322e-03 * days_per_year]
    vy = [0.0, 7.69901118419740425e-03 * days_per_year,
          4.99852801234917238e-03 * days_per_year,
          2.37847173959480950e-03 * days_per_year,
          1.62824170038242295e-03 * days_per_year]
    vz = [0.0, -6.90460016972063023e-05 * days_per_year,
          2.30417297573763929e-05 * days_per_year,
          -2.96589568540237556e-05 * days_per_year,
          -9.51592254519715870e-05 * days_per_year]
    mass = [
        solar_mass,
        9.54791938424326609e-04 * solar_mass,
        2.85885980666130812e-04 * solar_mass,
        4.36624404335156298e-05 * solar_mass,
        5.15138902046611451e-05 * solar_mass,
    ]
    px = sum(vx[i] * mass[i] for i in range(5))
    py = sum(vy[i] * mass[i] for i in range(5))
    pz = sum(vz[i] * mass[i] for i in range(5))
    vx[0], vy[0], vz[0] = -px / solar_mass, -py / solar_mass, -pz / solar_mass

    def energy() -> float:
        e = 0.0
        for i in range(5):
            e += 0.5 * mass[i] * (vx[i] * vx[i] + vy[i] * vy[i] + vz[i] * vz[i])
            for j in range(i + 1, 5):
                dx, dy, dz = x[i] - x[j], y[i] - y[j], z[i] - z[j]
                e -= (mass[i] * mass[j]) / math.sqrt(dx * dx + dy * dy + dz * dz)
        return e

    e0, dt = energy(), 0.01
    for _ in range(n):
        for i in range(5):
            xi, yi, zi, mi = x[i], y[i], z[i], mass[i]
            for j in range(i + 1, 5):
                dx, dy, dz = xi - x[j], yi - y[j], zi - z[j]
                dsq = dx * dx + dy * dy + dz * dz
                mag = dt / (dsq * math.sqrt(dsq))
                mj_mag, mi_mag = mass[j] * mag, mi * mag
                vx[i] -= dx * mj_mag
                vy[i] -= dy * mj_mag
                vz[i] -= dz * mj_mag
                vx[j] += dx * mi_mag
                vy[j] += dy * mi_mag
                vz[j] += dz * mi_mag
        for i in range(5):
            x[i] += dt * vx[i]
            y[i] += dt * vy[i]
            z[i] += dt * vz[i]
    return f"{e0:.9f}\n{energy():.9f}\n"


def oracle_spectral_norm(n: int) -> str:
    def eval_a(i: int, j: int) -> float:
        s = i + j
        return 1.0 / ((s * (s + 1)) // 2 + i + 1)

    def mult_av(v: list[float]) -> list[float]:
        return [sum(eval_a(i, j) * v[j] for j in range(n)) for i in range(n)]

    def mult_atv(v: list[float]) -> list[float]:
        return [sum(eval_a(j, i) * v[j] for j in range(n)) for i in range(n)]

    u, v = [1.0] * n, [0.0] * n
    for _ in range(10):
        v = mult_atv(mult_av(u))
        u = mult_atv(mult_av(v))
    vbv = sum(u[i] * v[i] for i in range(n))
    vv = sum(v[i] * v[i] for i in range(n))
    return f"{math.sqrt(vbv / vv):.9f}\n"


def oracle_fannkuch_redux(n: int) -> str:
    if n == 0:
        return "0\nPfannkuchen(0) = 0\n"
    perm1, count = list(range(n)), [0] * n
    max_flips = checksum = perm_count = 0
    r = n
    while True:
        while r != 1:
            count[r - 1] = r
            r -= 1
        perm, flips = perm1[:], 0
        k = perm[0]
        while k != 0:
            perm[:k + 1] = perm[k::-1]
            flips += 1
            k = perm[0]
        if flips > max_flips:
            max_flips = flips
        checksum += flips if (perm_count & 1) == 0 else -flips
        while True:
            if r == n:
                return f"{checksum}\nPfannkuchen({n}) = {max_flips}\n"
            p0 = perm1[0]
            for i in range(r):
                perm1[i] = perm1[i + 1]
            perm1[r] = p0
            count[r] -= 1
            if count[r] > 0:
                break
            r += 1
        perm_count += 1


def oracle_mandelbrot(n: int) -> bytes:
    header = f"P4\n{n} {n}\n".encode("ascii")
    if n == 0:
        return header
    row_bytes = (n + 7) // 8
    out = bytearray(row_bytes * n)
    inv_n, tail_shift, pos = 2.0 / float(n), 8 - (n & 7), 0
    for y in range(n):
        ci = float(y) * inv_n - 1.0
        byte_acc = bit_num = 0
        for x in range(n):
            cr = float(x) * inv_n - 1.5
            zr = zi = tr = ti = 0.0
            i = 0
            while i < 50 and (tr + ti) <= 4.0:
                zi = 2.0 * zr * zi + ci
                zr = tr - ti + cr
                tr, ti = zr * zr, zi * zi
                i += 1
            byte_acc = (byte_acc << 1) | (1 if (tr + ti) <= 4.0 else 0)
            bit_num += 1
            if bit_num == 8:
                out[pos] = byte_acc
                pos += 1
                byte_acc = bit_num = 0
        if bit_num != 0:
            out[pos] = byte_acc << tail_shift
            pos += 1
    return header + bytes(out)


def oracle_binary_trees(n: int) -> str:
    min_depth = 4
    max_depth = max(min_depth + 2, n)
    stretch_depth = max_depth + 1
    lines = [f"stretch tree of depth {stretch_depth}\t check: {(1 << (stretch_depth + 1)) - 1}"]
    for depth in range(min_depth, max_depth + 1, 2):
        iterations = 1 << (max_depth - depth + min_depth)
        lines.append(f"{iterations}\t trees of depth {depth}\t check: {iterations * ((1 << (depth + 1)) - 1)}")
    lines.append(f"long lived tree of depth {max_depth}\t check: {(1 << (max_depth + 1)) - 1}")
    return "\n".join(lines) + "\n"
