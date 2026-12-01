"""성과에 세후 배당 수입 반영(2026-12-01 사용자 지시) — 공시된 지급일에 들어왔다고 가정한다."""
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portfolio_core.performance_snapshots as ps
from portfolio_core.performance_snapshots import build_account_series, twr_index

SCHEMA = """
    CREATE TABLE accounts (id INTEGER PRIMARY KEY, member TEXT, name TEXT, account_type TEXT, currency TEXT, region TEXT, history_start TEXT);
    CREATE TABLE holdings (id INTEGER PRIMARY KEY, account_id INTEGER, ticker TEXT, qty REAL, currency TEXT);
    CREATE TABLE transactions (id INTEGER PRIMARY KEY, account_id INTEGER, trade_date TEXT, ticker TEXT, side TEXT, qty REAL, price REAL, currency TEXT);
    CREATE TABLE account_cash_flows (id INTEGER PRIMARY KEY, account_id INTEGER, flow_date TEXT, amount REAL, currency TEXT);
    CREATE TABLE daily_prices (date TEXT, ticker TEXT, close REAL);
    CREATE TABLE dividend_events (ticker TEXT, ex_date TEXT, pay_date TEXT, amount REAL, currency TEXT, source TEXT,
                                  fetched_at TEXT, declaration_date TEXT, record_date TEXT);
    CREATE TABLE stock_splits (ticker TEXT, split_date TEXT, ratio REAL, source TEXT, fetched_at TEXT);
"""
DAYS = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-06", "2026-03-09", "2026-03-10"]


class DividendSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.executescript(SCHEMA)
        self.conn.executescript("""
            INSERT INTO accounts VALUES (1, 'A', '해외', 'overseas', 'USD', 'US', '2026-03-02');
            INSERT INTO accounts VALUES (2, 'A', '연금', 'pension_kr', 'KRW', 'KR', '2026-03-02');
            -- 계좌1: 지금 10주, 03-05에 4주 매수 → 기초 6주
            INSERT INTO holdings VALUES (1, 1, 'XYZ', 10, 'USD');
            INSERT INTO transactions VALUES (1, 1, '2026-03-05', 'XYZ', 'BUY', 4, 100, 'USD');
            -- 계좌2: 원화 ETF 100주, 거래 없음
            INSERT INTO holdings VALUES (2, 2, '111111.KS', 100, 'KRW');
        """)
        for day in DAYS:
            self.conn.execute("INSERT INTO daily_prices VALUES (?, 'XYZ', 100)", (day,))
            self.conn.execute("INSERT INTO daily_prices VALUES (?, '111111.KS', 10000)", (day,))
            self.conn.execute("INSERT INTO daily_prices VALUES (?, 'USDKRW', ?)", (day, 1400 if day >= "2026-03-06" else 1300))
        patcher = mock.patch.object(ps, "today_kst", lambda: date(2026, 3, 10))
        patcher.start()
        self.addCleanup(patcher.stop)

    def event(self, ticker, ex, pay, amount, currency="USD", source="polygon"):
        self.conn.execute("INSERT INTO dividend_events VALUES (?, ?, ?, ?, ?, ?, '', NULL, NULL)",
                          (ticker, ex, pay, amount, currency, source))

    def series(self, account_id=1):
        return {row["date"]: row for row in build_account_series(self.conn, account_id)}

    def test_no_events_is_zero(self):
        rows = self.series()
        self.assertTrue(all(row["dividend_krw"] == 0 and row["dividend_fixed_krw"] == 0 for row in rows.values()))

    def test_net_dividend_lands_on_pay_date_with_ex_date_quantity(self):
        self.event("XYZ", "2026-03-03", "2026-03-06", 1.0)     # 배당락일 전 보유 6주(03-05 매수분은 못 받는다)
        rows = self.series()
        self.assertEqual(rows["2026-03-05"]["dividend_krw"], 0)
        # 6주 × $1 × (1 − 15%) = $5.1, 지급일 환율 1400 / 고정환율(기준일) 1300
        self.assertAlmostEqual(rows["2026-03-06"]["dividend_krw"], 5.1 * 1400)
        self.assertAlmostEqual(rows["2026-03-06"]["dividend_fixed_krw"], 5.1 * 1300)
        self.assertAlmostEqual(rows["2026-03-10"]["dividend_krw"], 5.1 * 1400)   # 누계로 남는다
        # 거래 현금·입출금은 배당과 섞이지 않는다
        self.assertEqual(rows["2026-03-10"]["trade_cash_krw"], -4 * 100 * 1300)
        self.assertEqual(rows["2026-03-10"]["flow_krw"], 0)

    def test_quantity_after_buy_and_unpaid_or_old_events_are_excluded(self):
        self.event("XYZ", "2026-03-06", "2026-03-09", 1.0)     # 매수 뒤 → 10주
        self.event("XYZ", "2026-03-09", "2026-03-20", 9.0)     # 지급일이 아직 안 왔다
        self.event("XYZ", "2026-02-20", "2026-03-04", 9.0)     # 기준일 전에 배당락
        rows = self.series()
        self.assertAlmostEqual(rows["2026-03-10"]["dividend_krw"], 10 * 0.85 * 1400)

    def test_missing_pay_date_uses_ex_date_and_non_trading_pay_date_rolls_forward(self):
        self.event("XYZ", "2026-03-03", None, 1.0, source="yf-history")
        self.event("XYZ", "2026-03-04", "2026-03-07", 2.0)     # 토요일 지급 → 다음 거래일(03-09)
        rows = self.series()
        self.assertAlmostEqual(rows["2026-03-03"]["dividend_krw"], 6 * 0.85 * 1300)
        self.assertAlmostEqual(rows["2026-03-06"]["dividend_krw"], 6 * 0.85 * 1300)
        self.assertAlmostEqual(rows["2026-03-09"]["dividend_krw"], 6 * 0.85 * 1300 + 12 * 0.85 * 1400)

    def test_presplit_amount_from_unadjusted_source_is_scaled_to_ledger_units(self):
        # 원장·일봉은 분할 후 단위. 폴리곤은 분할 전 실제 금액($10)을 준다 → 10:1 분할 뒤 단위로 $1.
        self.conn.execute("INSERT INTO stock_splits VALUES ('XYZ', '2026-03-05', 10, 'yfinance', '')")
        self.event("XYZ", "2026-03-03", "2026-03-04", 10.0, source="polygon")
        rows = self.series()
        self.assertAlmostEqual(rows["2026-03-04"]["dividend_krw"], 6 * 1.0 * 0.85 * 1300)

    def test_duplicate_rows_from_two_sources_count_once(self):
        self.event("XYZ", "2026-03-03", "2026-03-04", 1.0, source="polygon")
        self.event("XYZ", "2026-03-04", None, 1.0, source="yf-history")   # 같은 배당의 하루 차이 사본
        rows = self.series()
        self.assertAlmostEqual(rows["2026-03-10"]["dividend_krw"], 6 * 0.85 * 1300)

    def test_pension_account_is_tax_free(self):
        self.event("111111.KS", "2026-03-03", "2026-03-05", 50, currency="KRW", source="kind")
        rows = self.series(2)
        self.assertEqual(rows["2026-03-05"]["dividend_krw"], 100 * 50)
        self.assertEqual(rows["2026-03-05"]["dividend_fixed_krw"], 100 * 50)

    def test_database_without_dividend_table_still_builds(self):
        self.conn.execute("DROP TABLE dividend_events")
        self.assertEqual(self.series()["2026-03-10"]["dividend_krw"], 0)


class DividendTwrTests(unittest.TestCase):
    def test_full_basis_dividend_offsets_ex_date_drop(self):
        # 배당락으로 100 → 99, 같은 날 배당 1 수령: 실제 자산은 그대로 → 0%.
        # 그 뒤 배당을 출금하든(외부 흐름) 다시 사든(현금→주식) 지수는 그대로다.
        withdrawn = [
            {"value": 100, "trade_cash": 0, "flow": 0, "dividend": 0},
            {"value": 99, "trade_cash": 0, "flow": 0, "dividend": 1},
            {"value": 99, "trade_cash": 0, "flow": -1, "dividend": 1},
        ]
        self.assertEqual([round(v, 9) for v in twr_index(withdrawn, "full")], [1.0, 1.0, 1.0])
        reinvested = [
            {"value": 100, "trade_cash": 0, "flow": 0, "dividend": 0},
            {"value": 99, "trade_cash": 0, "flow": 0, "dividend": 1},
            {"value": 100, "trade_cash": -1, "flow": 0, "dividend": 1},
        ]
        self.assertEqual([round(v, 9) for v in twr_index(reinvested, "full")], [1.0, 1.0, 1.0])

    def test_securities_basis_counts_dividend_as_that_days_return(self):
        points = [
            {"value": 100, "trade_cash": 0, "flow": 0, "dividend": 0},
            {"value": 99, "trade_cash": 0, "flow": 0, "dividend": 1},      # (99 + 1) / 100
            {"value": 100, "trade_cash": -1, "flow": 0, "dividend": 1},    # 재매수는 외부 유입 취급 → 0%
        ]
        self.assertEqual([round(v, 9) for v in twr_index(points, "securities")], [1.0, 1.0, 1.0])

    def test_without_dividend_key_is_price_return(self):
        points = [{"value": 100, "trade_cash": 0, "flow": 0}, {"value": 99, "trade_cash": 0, "flow": 0}]
        self.assertAlmostEqual(twr_index(points, "full")[1], 0.99)
        self.assertAlmostEqual(twr_index(points, "securities")[1], 0.99)


if __name__ == "__main__":
    unittest.main()
