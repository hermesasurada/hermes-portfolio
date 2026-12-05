#!/usr/bin/env python3
"""Formal Z3 SMT verification of portfolio_core.transactions ledger formulas.

Run with the dedicated verification venv:
    /Users/yhandhs/.hermes/venvs/verify/bin/python tests/verify_ledger_z3.py

Exits 0 iff every universal invariant is proved (`unsat` for its negation)
and the rounding boundary check matches the documented bound.
"""
from __future__ import annotations

import sys
from z3 import If, Or, Q, Real, Reals, Solver, unsat


def prove_unsat(name: str, solver: Solver) -> bool:
    result = solver.check()
    ok = result == unsat
    status = "PROVED (unsat)" if ok else f"FAILED ({result}: {solver.model()})"
    print(f"[Z3] {name}: {status}")
    return ok


def main() -> int:
    old_qty, old_avg, qty, price = Reals("old_qty old_avg qty price")
    old_inv = old_qty * old_avg

    # 1. BUY -> reverse(BUY) exact real conservation
    new_qty = old_qty + qty
    new_inv = old_inv + qty * price
    new_avg = new_inv / new_qty
    rev_qty = new_qty - qty
    rev_inv = new_inv - qty * price
    rev_avg = rev_inv / rev_qty

    s1 = Solver()
    s1.add(old_qty > 0, old_avg > 0, qty > 0, price > 0)
    s1.add(Or(rev_qty != old_qty, rev_inv != old_inv, rev_avg != old_avg))
    ok1 = prove_unsat("BUY -> reverse(BUY) exact real conservation", s1)

    # 2. SELL -> reverse(SELL) exact real conservation
    sell_qty = old_qty - qty
    sell_inv = sell_qty * old_avg
    rev_s_qty = sell_qty + qty
    rev_s_inv = rev_s_qty * old_avg

    s2 = Solver()
    s2.add(old_qty > 0, old_avg > 0, qty > 0, qty <= old_qty)
    s2.add(Or(rev_s_qty != old_qty, rev_s_inv != old_inv))
    ok2 = prove_unsat("SELL -> reverse(SELL) exact real conservation", s2)

    # 3. BUY weighted-average convex hull: min(old_avg, price) <= new_avg <= max(old_avg, price)
    lo = If(old_avg <= price, old_avg, price)
    hi = If(old_avg >= price, old_avg, price)
    s3 = Solver()
    s3.add(old_qty > 0, old_avg > 0, qty > 0, price > 0)
    s3.add(Or(new_avg < lo, new_avg > hi))
    ok3 = prove_unsat("BUY avg_price convex hull [min, max]", s3)

    # 4. Rounding drift bound for stored round(invested, 2): |err| <= 0.005 => |avg_err| <= 0.005 / new_qty
    err = Real("err")
    half_cent = Q(1, 200)
    rounded_avg = (new_inv + err) / new_qty
    s4 = Solver()
    s4.add(old_qty > 0, old_avg > 0, qty > 0, price > 0)
    s4.add(err >= -half_cent, err <= half_cent)
    s4.add(Or(rounded_avg - new_avg > half_cent / new_qty, new_avg - rounded_avg > half_cent / new_qty))
    ok4 = prove_unsat("round(invested, 2) avg_price shift <= 0.005 / new_qty", s4)

    # 5. Documented boundary witness: reverse(BUY) clamps rev_inv to 0 only when old_inv <= 0.005
    s5 = Solver()
    s5.add(old_qty > 0, old_avg > 0, qty > 0, price > 0, err >= -half_cent, err <= half_cent)
    s5.add(old_inv > half_cent)
    s5.add(old_inv + err <= 0)
    ok5 = prove_unsat("reverse(BUY) never clamps rev_inv to 0 when old_inv > 0.005", s5)

    return 0 if all((ok1, ok2, ok3, ok4, ok5)) else 1


if __name__ == "__main__":
    sys.exit(main())
