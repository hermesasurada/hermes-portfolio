"""매수 확인창의 계산상 현금(2026-12-30 사용자 지시) — 입출금 + 매매 + 세후 배당, 계좌통화."""
import sqlite3
import unittest
from datetime import date
from unittest import mock

import portfolio_core.performance_snapshots as ps

SCHEMA = """
CREATE TABLE accounts (id INTEGER PRIMARY KEY, member TEXT, name TEXT, account_type TEXT, currency TEXT, region TEXT, history_start TEXT);
CREATE TABLE holdings (id INTEGER PRIMARY KEY, account_id INTEGER, ticker TEXT, qty REAL, currency TEXT);
CREATE TABLE transactions (id INTEGER PRIMARY KEY, account_id INTEGER, trade_date TEXT, ticker TEXT, side TEXT, qty REAL, price REAL, currency TEXT);
CREATE TABLE account_cash_flows (id INTEGER PRIMARY KEY, account_id INTEGER, flow_date TEXT, amount REAL, currency TEXT);
CREATE TABLE daily_prices (date TEXT, ticker TEXT, close REAL);
CREATE TABLE dividend_events (ticker TEXT, ex_date TEXT, pay_date TEXT, amount REAL, currency TEXT, source TEXT);
INSERT INTO accounts VALUES (1, 'A', '해외', 'overseas', 'USD', 'US', '2026-03-02');
INSERT INTO holdings VALUES (1, 1, 'XYZ', 7, 'USD');
INSERT INTO transactions VALUES (1, 1, '2026-03-03', 'XYZ', 'BUY', 5, 100, 'USD');
INSERT INTO transactions VALUES (2, 1, '2026-03-04', 'XYZ', 'SELL', 1, 120, 'USD');
INSERT INTO transactions VALUES (3, 1, '2026-03-06', 'XYZ', 'BUY', 3, 110, 'USD');
INSERT INTO account_cash_flows VALUES (1, 1, '2026-03-02', 1300000, 'KRW');
INSERT INTO daily_prices VALUES ('2026-03-02', 'USDKRW', 1300), ('2026-03-04', 'USDKRW', 1400);
INSERT INTO daily_prices VALUES ('2026-03-02', 'XYZ', 100), ('2026-03-04', 'XYZ', 120);
"""


class CashBalanceTest(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        patcher = mock.patch.object(ps, "today_kst", lambda: date(2026, 3, 6))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.conn.close)

    def cash(self):
        return ps.account_cash_balance(self.conn, 1)

    def test_deposit_uses_that_days_rate_and_trade_without_a_close_counts(self):
        # 130만원은 입금일 환율 1,300으로 $1,000. 종가가 아직 없는 03-06 매수도 빠지지 않는다.
        self.assertEqual(self.cash(), {"account_id": 1, "currency": "USD", "cash": 1000 - 500 + 120 - 330})

    def test_after_tax_dividend_is_included_once_paid(self):
        self.conn.execute("INSERT INTO dividend_events VALUES ('XYZ', '2026-03-04', '2026-03-05', 2, 'USD', 'polygon')")
        self.conn.execute("INSERT INTO dividend_events VALUES ('XYZ', '2026-03-05', '2026-03-20', 9, 'USD', 'polygon')")
        # 배당락 전 5주 × $2 × (1 − 15%). 03-20 지급분은 아직 들어오지 않았다.
        self.assertAlmostEqual(self.cash()["cash"], 290 + 5 * 2 * 0.85)

    def test_withdrawal_reduces_and_shortage_goes_negative(self):
        self.conn.execute("INSERT INTO account_cash_flows VALUES (2, 1, '2026-03-05', -300, 'USD')")
        self.assertEqual(self.cash()["cash"], -10)

    def test_future_dated_deposit_is_not_cash_yet(self):
        self.conn.execute("INSERT INTO account_cash_flows VALUES (2, 1, '2026-03-07', 5000, 'USD')")
        self.assertEqual(self.cash()["cash"], 290)

    def test_unknown_without_cash_flow_records(self):
        self.conn.execute("DELETE FROM account_cash_flows")
        self.assertIsNone(self.cash()["cash"])


if __name__ == "__main__":
    unittest.main()
