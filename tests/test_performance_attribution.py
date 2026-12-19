"""성과 손익 분해(2026-12-18 사용자 지시) — 기간 손익 = 주가 효과(시작일 환율 고정) + 환율 효과(나머지)."""
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portfolio_core.etf_holdings as eh
import portfolio_core.performance_snapshots as ps
from portfolio_core.performance_attribution import _profit, _row_at, attribution_dates
from portfolio_core.performance_snapshots import build_account_series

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
# 03-02 고점 → 03-10: 주가 100→90(−10%), 달러 1500→1350(−10%). 원화 ETF 10000→8100(주가 −10% × 환율 −10%).
DAYS = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-06", "2026-03-09", "2026-03-10"]


class AttributionSeriesTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.executescript(SCHEMA)
        self.conn.executescript("""
            INSERT INTO accounts VALUES (1, 'A', '해외', 'overseas', 'USD', 'US', '2026-01-02');
            INSERT INTO accounts VALUES (2, 'A', '연금', 'pension_kr', 'KRW', 'KR', '2026-01-02');
            INSERT INTO holdings VALUES (1, 1, 'XYZ', 10, 'USD');
            INSERT INTO holdings VALUES (2, 2, '111111.KS', 100, 'KRW');
            INSERT INTO daily_prices VALUES ('2026-01-02', 'USDKRW', 1200);
            INSERT INTO daily_prices VALUES ('2026-01-02', 'XYZ', 80);
            INSERT INTO daily_prices VALUES ('2026-01-02', '111111.KS', 8000);
        """)
        for day in DAYS:
            last = day == DAYS[-1]
            self.conn.execute("INSERT INTO daily_prices VALUES (?, 'XYZ', ?)", (day, 90 if last else 100))
            self.conn.execute("INSERT INTO daily_prices VALUES (?, 'USDKRW', ?)", (day, 1350 if last else 1500))
            self.conn.execute("INSERT INTO daily_prices VALUES (?, '111111.KS', ?)", (day, 8100 if last else 10000))
        patcher = mock.patch.object(ps, "today_kst", lambda: date(2026, 3, 10))
        patcher.start()
        self.addCleanup(patcher.stop)

    def split(self, account_id, base, exposure=None):
        rows = build_account_series(self.conn, account_id, fixed_rate_date=base, exposure=exposure)
        r0, r1 = _row_at(rows, base), _row_at(rows, DAYS[-1])
        pnl = _profit(r1) - _profit(r0)
        price = _profit(r1, True) - _profit(r0, True)
        return round(pnl), round(price), round(pnl - price)

    def test_default_fixed_rate_is_anchor(self):
        rows = {row["date"]: row for row in build_account_series(self.conn, 1)}
        self.assertEqual(rows["2026-03-10"]["holdings_value_fixed_krw"], 10 * 90 * 1200)   # 기준일(01-02) 환율

    def test_overseas_split_at_base_date_fx(self):
        # 손익 10×(90×1350 − 100×1500) = −285,000 = 주가 10×(90−100)×1500 −150,000 + 환율 10×90×(1350−1500) −135,000
        self.assertEqual(self.split(1, "2026-03-02"), (-285000, -150000, -135000))

    def test_krw_account_has_no_fx_without_exposure(self):
        self.assertEqual(self.split(2, "2026-03-02"), (-190000, -190000, 0))

    def test_etf_exposure_moves_fx_share(self):
        # 100% 달러 노출: 고정환율 값 = 8100 × 1500/1350 = 9000 → 주가 −100,000, 환율 −90,000
        self.assertEqual(self.split(2, "2026-03-02", {"111111.KS": {"USD": 1.0}}), (-190000, -100000, -90000))
        # 30% 노출이면 환율 몫도 30%만: 8100 × (1 + 0.3 × (1500/1350 − 1)) = 8370
        self.assertEqual(self.split(2, "2026-03-02", {"111111.KS": {"USD": 0.3}}), (-190000, -163000, -27000))

    def test_exposure_ignored_for_foreign_priced_holdings(self):
        self.assertEqual(self.split(1, "2026-03-02", {"XYZ": {"USD": 1.0}}), (-285000, -150000, -135000))

    def test_trades_after_base_are_valued_at_base_fx(self):
        # 03-06에 5주 추가 매수(100달러, 실제 환율 1500) — 손익에는 매수가 현금으로 상쇄된다
        self.conn.execute("UPDATE holdings SET qty = 15 WHERE account_id = 1")
        self.conn.execute("INSERT INTO transactions VALUES (1, 1, '2026-03-06', 'XYZ', 'BUY', 5, 100, 'USD')")
        pnl, price, fx = self.split(1, "2026-03-02")
        self.assertEqual(pnl, round(15 * 90 * 1350 - 15 * 100 * 1500 + 0))   # 매수 현금 −750,000이 평가액 증가를 상쇄
        self.assertEqual(price, 15 * (90 - 100) * 1500)
        self.assertEqual(fx, 15 * 90 * (1350 - 1500))


class AttributionDateTests(unittest.TestCase):
    def test_start_is_first_day_all_accounts_have_values(self):
        per = {1: {"2026-03-02": 10, "2026-03-03": 12, "2026-03-04": 8}, 2: {"2026-03-03": 5, "2026-03-04": 5}}
        self.assertEqual(attribution_dates(per, None, None, "start"), ("2026-03-03", "2026-03-04"))
        self.assertEqual(attribution_dates(per, "2026-03-04", None, "start"), ("2026-03-04", "2026-03-04"))

    def test_peak_carries_values_across_calendars(self):
        # 계좌2는 03-05에 값이 없다 — 직전 값(03-04의 50)을 이월해 더한다
        per = {1: {"2026-03-03": 10, "2026-03-04": 10, "2026-03-05": 45, "2026-03-06": 20},
               2: {"2026-03-03": 5, "2026-03-04": 50, "2026-03-06": 5}}
        self.assertEqual(attribution_dates(per, None, None, "peak"), ("2026-03-05", "2026-03-06"))

    def test_peak_ties_keep_earliest_and_empty(self):
        per = {1: {"2026-03-03": 10, "2026-03-04": 10}}
        self.assertEqual(attribution_dates(per, None, None, "peak"), ("2026-03-03", "2026-03-04"))
        self.assertEqual(attribution_dates({1: {}}, None, None, "peak"), (None, None))


class EtfExposureTests(unittest.TestCase):
    def test_symbol_currency(self):
        cases = {"AAPL": "USD", "7203.T": "JPY", "005930.KS": "KRW", "": "KRW", "005930": "KRW",
                 "SAP.DE": "EUR", "0700.HK": "HKD", "XYZ.ZZ": None}
        for symbol, currency in cases.items():
            self.assertEqual(eh.holding_symbol_currency(symbol), currency, symbol)

    def test_complete_list_keeps_rest_in_krw_and_partial_list_normalizes(self):
        cache = {
            "BOND.KS": {"complete": True, "items": [{"symbol": "TSLA", "weight": 30.0}]},          # 나머지 70%는 국내 채권
            "SPX.KS": {"complete": False, "items": [{"symbol": "AAPL", "weight": 40.0}, {"symbol": "MSFT", "weight": 40.0}]},
            "MIX.KS": {"complete": True, "items": [{"symbol": "NVDA", "weight": 50.0}, {"symbol": "7203.T", "weight": 25.0},
                                                    {"symbol": "373220.KS", "weight": 25.0}]},
            "K200.KS": {"complete": False, "items": [{"symbol": "", "name": "삼성전자", "weight": 30.0}]},
        }
        with mock.patch.object(eh, "_cache", lambda: cache):
            exposure = eh.etf_currency_exposure(["bond.ks", "SPX.KS", "MIX.KS", "K200.KS", "NONE.KS"])
        self.assertEqual(exposure, {"BOND.KS": {"USD": 0.3}, "SPX.KS": {"USD": 1.0}, "MIX.KS": {"USD": 0.5, "JPY": 0.25}})


if __name__ == "__main__":
    unittest.main()
