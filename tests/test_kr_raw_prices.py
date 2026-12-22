"""한국 일봉 수정주가 → 실제 종가(2026-12-01 사용자 승인). FDR(네이버)은 과거를 분배금 반영 수정주가로 준다."""
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portfolio_core import kr_raw_prices as kr


def days(n, start=1):
    return [f"2026-03-{d:02d}" for d in range(start, start + n)]


class SegmentFactorTests(unittest.TestCase):
    def test_step_factor_per_ex_date_segment(self):
        # 실제 종가 100 고정, 03-05 배당락 전까지 0.9로 깎인 수정주가, 그 뒤는 실제 그대로
        raw = {d: 100.0 for d in days(10)}
        db = {d: (90.0 if d < "2026-03-05" else 100.0) for d in raw}
        f = kr.segment_factors(db, raw, ["2026-03-05"])
        self.assertAlmostEqual(f["2026-03-01"], 0.9)
        self.assertAlmostEqual(f["2026-03-04"], 0.9)
        self.assertAlmostEqual(f["2026-03-05"], 1.0)   # 배당락일 당일부터 새 구간

    def test_yahoo_day_shift_is_absorbed_by_segment_median(self):
        # 야후가 하루 밀린 날이 한 번 섞여도 구간 중앙값은 흔들리지 않는다
        raw = {d: 100.0 for d in days(9)}
        raw["2026-03-03"] = 130.0
        db = {d: 80.0 for d in raw}
        f = kr.segment_factors(db, raw, [])
        self.assertTrue(all(abs(v - 0.8) < 1e-12 for v in f.values()))

    def test_thin_segment_borrows_next_segment_and_no_overlap_is_identity(self):
        db = {d: 50.0 for d in days(8)}
        yahoo = {d: 100.0 for d in days(5, start=4)}   # 03-01~03 구간엔 겹침 없음
        f = kr.segment_factors(db, yahoo, ["2026-03-04"])
        self.assertAlmostEqual(f["2026-03-01"], 0.5)
        self.assertEqual(kr.segment_factors(db, {}, []), {d: 1.0 for d in db})

    def test_latest_segment_is_raw_and_unknown_ex_dates_change_nothing(self):
        # 03-05 배당락을 알면 앞 구간만, 모르면 전 기간을 중앙값 하나로 나누지 않고 그대로 둔다(2026-12-22)
        raw = {d: 100.0 for d in days(10)}
        db = {d: (90.0 if d < "2026-03-05" else 100.0) for d in raw}
        known = kr.segment_factors(db, raw, ["2026-03-05"], latest_is_raw=True)
        self.assertAlmostEqual(known["2026-03-04"], 0.9)
        self.assertEqual(known["2026-03-10"], 1.0)
        unknown = kr.segment_factors(db, raw, [], latest_is_raw=True)
        self.assertEqual(set(unknown.values()), {1.0})
        # 배당락 이튿날 등록: 마지막 구간이 얇아도 앞 구간 배율을 빌려 오늘 값을 부풀리지 않는다
        thin = kr.segment_factors({d: (90.0 if d < "2026-03-10" else 100.0) for d in raw}, raw, ["2026-03-10"], latest_is_raw=True)
        self.assertEqual(thin["2026-03-10"], 1.0)

    def test_unadjust_rows_divides_ohlc_and_keeps_adjusted_close(self):
        rows = [{"date": "2026-03-02", "open": 9.0, "high": 9.9, "low": 8.1, "close": 9.0, "adj_close": None},
                {"date": "2026-03-03", "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "adj_close": None}]
        out = kr.unadjust_rows(rows, {"2026-03-02": 0.9, "2026-03-03": 1.0})
        self.assertAlmostEqual(out[0]["close"], 10.0)
        self.assertAlmostEqual(out[0]["high"], 11.0)
        self.assertEqual(out[0]["adj_close"], 9.0)
        self.assertIs(out[1], rows[1])   # 배율 1이면 그대로


class RepairPlanTests(unittest.TestCase):
    """이미 잘못 나눈 행과 실제 종가가 섞인 표에서도 받은 그대로의 FDR 값으로 되짚는다."""

    def setUp(self):
        import scripts.repair_kr_raw_prices as repair
        self.repair = repair
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE daily_prices (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, adj_close REAL)")
        self.conn.execute("""CREATE TABLE dividend_events (ticker TEXT, ex_date TEXT, pay_date TEXT, amount REAL,
                             currency TEXT, source TEXT, fetched_at TEXT, declaration_date TEXT, record_date TEXT)""")
        self.conn.execute("INSERT INTO dividend_events VALUES ('143850.KS', '2026-03-06', NULL, 10, 'KRW', 'kind', '', NULL, NULL)")
        self.yahoo = {"143850.KS": {d: 100.0 for d in days(20)}}
        for d in days(20):
            fdr = 90.0 if d < "2026-03-06" else 100.0
            if d < "2026-03-12":      # 전 기간 배율 하나(0.9)로 나눠 저장된 이력
                row = (fdr / 0.9,) * 4 + (fdr,)
            else:                     # 그 뒤 일배치가 넣은 실제 종가
                row = (100.0,) * 4 + (None,)
            self.conn.execute("INSERT INTO daily_prices VALUES ('143850.KS', ?, ?, ?, ?, ?, ?)", (d, *row))

    def test_mixed_rows_are_restored_and_recent_rows_untouched(self):
        result = self.repair.plan(self.conn, self.yahoo)
        rows = {u[6]: u for u in result["changes"]["143850.KS"]}
        self.assertEqual(sorted(rows), days(6, start=6))   # 03-06~03-11만 틀려 있었다
        self.assertTrue(all(abs(value - 100.0) < 1e-9 for u in rows.values() for value in u[:4]))
        self.conn.executemany(
            "UPDATE daily_prices SET open=?, high=?, low=?, close=?, adj_close=? WHERE ticker=? AND date=?",
            result["changes"]["143850.KS"])
        self.assertEqual(self.repair.plan(self.conn, self.yahoo)["changes"], {})   # 다시 돌리면 0행

    def test_months_off_counts_only_real_gaps(self):
        yahoo = self.yahoo["143850.KS"]
        self.assertEqual(self.repair.months_off({d: 100.2 for d in yahoo}, yahoo), 0)
        self.assertEqual(self.repair.months_off({d: 103.0 for d in yahoo}, yahoo), 1)


class CollectorHookTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("""CREATE TABLE dividend_events (ticker TEXT, ex_date TEXT, pay_date TEXT, amount REAL,
                             currency TEXT, source TEXT, fetched_at TEXT, declaration_date TEXT, record_date TEXT)""")
        self.conn.execute("INSERT INTO dividend_events VALUES ('475080.KS', '2026-03-04', '2026-03-06', 120, 'KRW', 'kind', '', NULL, NULL)")
        self.addCleanup(self.conn.close)

    def test_daily_window_drops_rows_before_ex_date(self):
        rows = [{"date": d, "close": 1.0} for d in days(7)]
        kept = kr.drop_rows_before_latest_ex_date(self.conn, "475080.KS", rows, "2026-03-07")
        self.assertEqual([r["date"] for r in kept], ["2026-03-04", "2026-03-05", "2026-03-06", "2026-03-07"])
        # 창 안에 배당락일이 없으면 그대로, 해외 종목은 손대지 않는다
        self.assertEqual(kr.drop_rows_before_latest_ex_date(self.conn, "475080.KS", rows[4:], "2026-03-07"), rows[4:])
        self.assertEqual(kr.drop_rows_before_latest_ex_date(self.conn, "AAPL", rows, "2026-03-07"), rows)

    def test_history_rows_fall_back_when_yahoo_missing(self):
        rows = [{"date": "2026-03-02", "close": 9.0}]
        with mock.patch.object(kr, "fetch_yahoo_kr_closes", return_value={"475080.KS": {}}):
            self.assertIs(kr.raw_kr_history_rows(self.conn, "475080.KS", rows), rows)

    def test_collectors_use_the_hooks(self):
        src = (Path(__file__).resolve().parents[1] / "portfolio_core" / "collectors.py").read_text(encoding="utf-8")
        self.assertIn("recent = _kr_recent_without_adjusted(ticker, recent, price_date)", src)
        self.assertIn("return raw_kr_history_rows(conn, ticker, rows)", src)


if __name__ == "__main__":
    unittest.main()
