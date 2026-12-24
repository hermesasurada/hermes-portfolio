"""Property-based tests for hermes-portfolio core invariants.

Covers:
1. parse_iso_date exact equivalence to datetime.strptime across arbitrary strings/dates.
2. apply_holding_trade / reverse_holding_trade conservation & avg_price convex hull.
3. Fast O(1)-amortized Ichimoku (_chart_overlay_series & _chart_interval_ichimoku_series)
   exact floating-point parity against naive _ichimoku_values.
4. round_price relative error bound (<= 5e-6 for >= 1e-4, preserving sign/0/non-finite)
   and idempotency of compact_chart_payload.
5. dedupe_dividend_event_rows idempotency.
"""
from __future__ import annotations

import sqlite3
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from hypothesis import given, settings, strategies as st
    HAS_HYPOTHESIS = True
except ImportError:
    HAS_HYPOTHESIS = False
    def given(*a, **kw): return lambda fn: fn
    def settings(*a, **kw): return lambda fn: fn
    class _St:
        def __getattr__(self, _): return lambda *a, **kw: self
    st = _St()

from portfolio_core.charts import (
    _chart_interval_ichimoku_series,
    _chart_overlay_series,
)
from portfolio_core.corporate_actions import dedupe_dividend_event_rows
from portfolio_core.dates import parse_iso_date
from portfolio_core.payload_compact import compact_chart_payload, round_price
from portfolio_core.transactions import apply_holding_trade, reverse_holding_trade


# 빠른 계산(슬라이딩 창)을 대조하는 기준 — 정의 그대로 매번 구간을 훑는다.
def _ichimoku_values(highs, lows, raw_spans) -> dict[str, float]:
    """9/26/52 bars, with leading spans displaced by 26 bars."""
    item = {}
    tenkan = (max(highs[-9:]) + min(lows[-9:])) / 2 if len(highs) >= 9 else None
    kijun = (max(highs[-26:]) + min(lows[-26:])) / 2 if len(highs) >= 26 else None
    if tenkan is not None:
        item["ichi_tenkan"] = tenkan
    if kijun is not None:
        item["ichi_kijun"] = kijun
    spans = (
        (tenkan + kijun) / 2 if tenkan is not None and kijun is not None else None,
        (max(highs[-52:]) + min(lows[-52:])) / 2 if len(highs) >= 52 else None,
    )
    if len(raw_spans) < len(highs):
        raw_spans.append(spans)
    else:
        raw_spans[-1] = spans  # Current weekly/monthly bar is still forming.
    if len(highs) > 26:
        for key, value in zip(("ichi_span_a", "ichi_span_b"), raw_spans[-27]):
            if value is not None:
                item[key] = value
    return item


def _reference_parse_iso_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _reference_interval_ichimoku(points, interval: str):
    highs, lows, raw_spans = [], [], []
    overlay = {}
    previous_key = None
    for point in points:
        day = date.fromisoformat(point["date"])
        key = (
            (day.year, day.month) if interval == "month"
            else day.toordinal() - day.weekday() if interval == "week"
            else day.toordinal()
        )
        high = float(point["high"] if point.get("high") is not None else point["close"])
        low = float(point["low"] if point.get("low") is not None else point["close"])
        if key != previous_key:
            highs.append(high)
            lows.append(low)
        else:
            highs[-1] = max(highs[-1], high)
            lows[-1] = min(lows[-1], low)
        previous_key = key
        overlay[point["date"]] = {
            k.replace("ichi_", f"ichi_{interval}_", 1): v
            for k, v in _ichimoku_values(highs, lows, raw_spans).items()
        }
    return overlay


@unittest.skipUnless(HAS_HYPOTHESIS, "hypothesis not installed in this interpreter")
class PortfolioPropertyTests(unittest.TestCase):
    @settings(max_examples=200, deadline=None)
    @given(
        st.one_of(
            st.none(),
            st.text(max_size=25),
            st.dates(min_value=date(1970, 1, 1), max_value=date(2099, 12, 31)),
            st.dates(min_value=date(1970, 1, 1), max_value=date(2099, 12, 31)).map(lambda d: d.isoformat()),
            st.dates(min_value=date(1970, 1, 1), max_value=date(2099, 12, 31)).map(lambda d: f"{d.isoformat()}T12:34:56+09:00"),
        )
    )
    def test_parse_iso_date_matches_strptime_exactly(self, value):
        self.assertEqual(parse_iso_date(value), _reference_parse_iso_date(value))

    @settings(max_examples=80, deadline=None)
    @given(
        old_qty=st.floats(min_value=1.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
        old_avg=st.floats(min_value=1.0, max_value=10000.0, allow_nan=False, allow_infinity=False),
        buy_qty=st.floats(min_value=1.0, max_value=1000.0, allow_nan=False, allow_infinity=False),
        buy_price=st.floats(min_value=1.0, max_value=10000.0, allow_nan=False, allow_infinity=False),
    )
    def test_buy_convex_hull_and_reverse_conservation(self, old_qty, old_avg, buy_qty, buy_price):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.executescript(
                """
                CREATE TABLE accounts (
                    id INTEGER PRIMARY KEY,
                    member TEXT,
                    account_type TEXT,
                    name TEXT
                );
                CREATE TABLE holdings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    member TEXT,
                    account_id INTEGER,
                    ticker TEXT,
                    name TEXT,
                    qty REAL,
                    avg_price REAL,
                    currency TEXT,
                    invested REAL,
                    notes TEXT,
                    updated_at TEXT
                );
                INSERT INTO accounts (id, member, account_type, name) VALUES (1, 'M', 'overseas', 'Acc');
                """
            )
            account = conn.execute("SELECT * FROM accounts WHERE id = 1").fetchone()
            apply_holding_trade(conn, account, "AAPL", "BUY", old_qty, old_avg, "Apple", "USD", "")
            before = dict(conn.execute("SELECT qty, avg_price, invested FROM holdings WHERE ticker='AAPL'").fetchone())

            apply_holding_trade(conn, account, "AAPL", "BUY", buy_qty, buy_price, "Apple", "USD", "")
            mid = dict(conn.execute("SELECT qty, avg_price, invested FROM holdings WHERE ticker='AAPL'").fetchone())
            lo, hi = min(before["avg_price"], buy_price), max(before["avg_price"], buy_price)
            # Stored invested is rounded to 2 decimal places (|err| <= 0.005), shifting avg_price by <= 0.005 / qty.
            tol = 0.005 / mid["qty"] + 2e-4
            self.assertGreaterEqual(mid["avg_price"], lo - tol)
            self.assertLessEqual(mid["avg_price"], hi + tol)
            self.assertAlmostEqual(mid["qty"], before["qty"] + buy_qty, places=6)

            reverse_holding_trade(conn, account, "AAPL", "BUY", buy_qty, buy_price)
            after = dict(conn.execute("SELECT qty, avg_price, invested FROM holdings WHERE ticker='AAPL'").fetchone())
            self.assertAlmostEqual(after["qty"], before["qty"], places=6)
            self.assertAlmostEqual(after["invested"], before["invested"], delta=0.02)
            self.assertAlmostEqual(after["avg_price"], before["avg_price"], delta=0.01 / before["qty"] + 2e-4)
        finally:
            conn.close()

    @settings(max_examples=40, deadline=None)
    @given(
        closes=st.lists(
            st.floats(min_value=1.0, max_value=5000.0, allow_nan=False, allow_infinity=False),
            min_size=1,
            max_size=140,
        ),
        interval=st.sampled_from(["day", "week", "month"]),
    )
    def test_fast_ichimoku_matches_naive_exactly(self, closes, interval):
        start = date(2024, 1, 1)
        points = []
        rows = []
        for idx, c in enumerate(closes):
            d = (start + timedelta(days=idx)).isoformat()
            h = c * 1.02
            l = c * 0.98
            p = {"date": d, "close": c, "high": h, "low": l}
            points.append(p)
            rows.append(p)

        # Compare interval overlay
        fast_overlay = _chart_interval_ichimoku_series(points, interval)
        ref_overlay = _reference_interval_ichimoku(points, interval)
        self.assertEqual(fast_overlay, ref_overlay)

        # Compare day projection_only vs full day projection
        if interval == "day":
            proj_full, proj_fast = [], []
            _chart_interval_ichimoku_series(points, "day", proj_full, projection_only=False)
            _chart_interval_ichimoku_series(points, "day", proj_fast, projection_only=True)
            self.assertEqual(proj_fast, proj_full)

            # Compare _chart_overlay_series ichimoku keys against naive _ichimoku_values
            daily_fast = _chart_overlay_series(rows)
            highs, lows, raw_spans = [], [], []
            for p in points:
                highs.append(float(p["high"]))
                lows.append(float(p["low"]))
                expected = _ichimoku_values(highs, lows, raw_spans)
                actual = {k: v for k, v in daily_fast[p["date"]].items() if k.startswith("ichi_")}
                self.assertEqual(actual, expected)

    @settings(max_examples=120, deadline=None)
    @given(
        v=st.floats(min_value=-1e9, max_value=1e9, allow_nan=False, allow_infinity=False),
    )
    def test_round_price_precision_and_idempotency(self, v):
        r1 = round_price(v)
        r2 = round_price(r1)
        self.assertEqual(r1, r2)
        if abs(v) >= 1e-4:
            rel_err = abs(r1 - v) / abs(v)
            self.assertLessEqual(rel_err, 5.1e-6)
        payload = {"points": [{"date": "2026-01-01", "close": v, "volume": 100.0, "rsi": 55.12345}]}
        c1 = compact_chart_payload(payload)
        c2 = compact_chart_payload(c1)
        self.assertEqual(c1, c2)

    @settings(max_examples=60, deadline=None)
    @given(
        events=st.lists(
            st.fixed_dictionaries({
                "ex_date": st.dates(min_value=date(2024, 1, 1), max_value=date(2026, 12, 31)).map(lambda d: d.isoformat()),
                "record_date": st.none(),
                "pay_date": st.none(),
                "declaration_date": st.none(),
                "amount": st.floats(min_value=0.05, max_value=50.0, allow_nan=False, allow_infinity=False),
                "source": st.sampled_from(["polygon", "yfinance", "nasdaq", "sa", "wm"]),
                "currency": st.just("USD"),
            }),
            max_size=15,
            unique_by=lambda event: event["ex_date"],   # dividend_events의 기본키가 (종목, 배당락일)
        )
    )
    def test_dedupe_dividend_event_rows_is_idempotent(self, events):
        once = dedupe_dividend_event_rows(events, [])
        twice = dedupe_dividend_event_rows(once, [])
        self.assertEqual(once, twice)
        self.assertLessEqual(len(once), len(events))


if __name__ == "__main__":
    unittest.main()
