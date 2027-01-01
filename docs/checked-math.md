# Proving Order Totals Never Overflow

The [checkout example](../examples/proofs/checked_math.gd) stores monetary amounts in integer cents: 3 items at 325 cents plus 125 cents shipping total 1100 cents. With a balance of 1000 cents, payment succeeds when a 100-cent overdraft is allowed and fails when overdrafts are forbidden. Overflow must be ruled out before arithmetic runs, or a debit could wrap a negative balance into a positive one.

## Choosing Overflow Behavior

Both operands must be `i64` or both `u64`. Signed overflow occurs when the mathematical result leaves `[-2⁶³, 2⁶³ − 1]`; unsigned overflow occurs outside `[0, 2⁶⁴ − 1]`.

| Wrapping op (same type) | Fits check (`bool`) | Checked op (same type) |
| --- | --- | --- |
| `x + y` | `add_fits(x, y)` | `checked_add(x, y)` |
| `x - y` | `sub_fits(x, y)` | `checked_sub(x, y)` |
| `x * y` | `mul_fits(x, y)` | `checked_mul(x, y)` |

For the minimum signed integer `lo = -9223372036854775808`, `lo - 1` wraps modulo 2⁶⁴ to `9223372036854775807`. `sub_fits(lo, 1)` returns `false`, letting code reject the debit. Evaluating `checked_sub(lo, 1)` prints `runtime error: signed integer overflow` and exits with status 101. Whenever the result fits, wrapping and checked operations both return the exact value.

For unsigned offsets, `0u64 - 1u64` wraps to `18446744073709551615u64`. `sub_fits(0u64, 1u64)` returns `false`, while `checked_sub(0u64, 1u64)` prints `runtime error: unsigned integer overflow` and exits with status 101. With both operands typed as `i64`, subtracting yields `-1`, which fits in range.

## Proving Each Step

- `subtotal` checks in an `if` that unit price and quantity are non-negative and `mul_fits` holds, calling `checked_mul` only on the success branch. Failure returns `-1`, distinct from a valid zero-cent order.
- `with_shipping` constrains callers with `requires add_fits(goods, shipping);`. Inside the function, this proves `checked_add` safe and proves the total equals `goods + shipping` and is at least `goods`. Call sites must also prove both amounts are non-negative, preventing a caller from passing the `-1` failure sentinel directly.
- `can_debit` guards subtraction with short-circuit evaluation: `checked_sub(balance, amount) >= minimum` runs only when `amount >= 0 && sub_fits(balance, amount)` holds. Both `can_debit` and `subtotal` are pure functions, cannot declare preconditions, and must be safe for all inputs.

Every `checked_*` call carries its own proof obligation. `add_fits(x * y, fee)` checks only the addition—the product `x * y` may already have wrapped. Prove multiplication safety first, then guard the addition against the resulting subtotal.

In the [packet header example](../examples/proofs/packet.gd), `frame_end` computes the next frame's start offset in `u64`. A valid header payload is at most 2³² − 1 bytes, so adding the 8-byte header always fits. Because `start` itself may be large, callers must also satisfy `requires add_fits(start, 8u64 + h.bytes);`. Running `bin/gordon verify examples/proofs/packet.gd --total` proves both additions safe and proves the next frame begins at a strictly larger offset.

## Verifying, Replaying, and Running

Prepare the compiler and Z3 per the [verification guide](verification.md), then run these commands from the repository root.

```sh
work=$(mktemp -d)
src=examples/proofs/checked_math.gd
bin/gordon verify "$src" --total --emit-smt "$work/trace"
bin/gordon replay "$work/trace" --source "$src"
bin/gordon run "$src"
```

All 4 functions should report `termination proved`. [Replay](replay.md) compares the typed IR generated from source. The program exits silently on success.

The native Linux x86-64 backend checks signed arithmetic using the overflow flag and unsigned addition/subtraction using carry or borrow. Unsigned multiplication checks whether the high 64 bits of the full product are zero. To remove `with_shipping`'s runtime pre- and postcondition checks, run `bin/gordon verify "$src" --erase-contracts -o "$work/order"`. The resulting binary still keeps assertions and `checked_*` overflow checks.

Removing the addition precondition on a temporary copy produces `cannot prove checked_add overflow check` with a counterexample.

```sh
sed '/requires add_fits/d' "$src" > "$work/unguarded.gd"
bin/gordon verify "$work/unguarded.gd" --total
```

Adding two non-negative amounts can still overflow—for instance, the maximum subtotal plus 1 cent—and the solver may pick any overflowing pair. Even though `main` runs a small order, the verifier covers every order satisfying the remaining preconditions.
