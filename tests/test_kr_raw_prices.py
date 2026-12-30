"""한국 일봉 종가 = 실제 정규장 종가(2026-12-22). FDR 종가는 과거엔 수정주가, 애프터마켓 뒤 개별주는 저녁 가격이다."""
import sqlite3
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import portfolio_healthcheck as health
import scripts.repair_kr_raw_prices as repair
from portfolio_core import kr_raw_prices as kr
from portfolio_core import snapshot_collector as sc
from portfolio_core.paths import KST


def days(n, start="2026-03-02"):
    first = datetime.strptime(start, "%Y-%m-%d")
    return [(first + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n)]


class OfficialCloseTests(unittest.TestCase):
    def test_before_after_market_the_listed_close_is_official(self):
        listed = {"2026-09-10": (1000.0, 990.0), "2026-09-11": (1010.0, 1000.0)}
        self.assertEqual(kr.official_closes(listed, {"2026-09-10": 1300.0}), {"2026-09-10": 1000.0, "2026-09-11": 1010.0})

    def test_evening_close_is_replaced_by_next_day_reference(self):
        # 삼성전자 실제 값: 12-18 저녁 177,800 / 정규장 178,100, 12-21 저녁 186,200 / 정규장 185,600
        listed = {"2026-12-18": (177800.0, 179000.0), "2026-12-21": (186200.0, 178100.0), "2026-12-22": (180200.0, 185600.0)}
        out = kr.official_closes(listed, {"2026-12-18": 178100.0, "2026-12-21": 185600.0})
        self.assertEqual(out, {"2026-12-18": 178100.0, "2026-12-21": 185600.0})   # 마지막 날은 되짚을 수 없어 뺀다

    def test_etf_before_ex_date_keeps_listed_close(self):
        # 475080 분배락 전날: 다음 날 기준가는 7,900으로 깎이지만 목록 종가 7,995가 실제 종가다(야후도 같다)
        listed = {"2026-09-28": (7995.0, 8000.0), "2026-09-29": (7900.0, 7900.0)}
        self.assertEqual(kr.official_closes(listed, {"2026-09-28": 7995.0})["2026-09-28"], 7995.0)

    def test_off_tick_yahoo_does_not_override_naver(self):
        # 207940: 야후가 조정한 1,381,619.875원은 호가 단위가 아니다. 반대로 호가에 맞으면 권리락일로 보고 야후를 쓴다.
        listed = {"2026-09-22": (1392000.0, 1380000.0), "2026-09-23": (1373000.0, 1391000.0)}
        self.assertEqual(kr.official_closes(listed, {"2026-09-22": 1381619.875})["2026-09-22"], 1391000.0)
        self.assertEqual(kr.official_closes(listed, {"2026-09-22": 1400000.0})["2026-09-22"], 1400000.0)


class UnitFactorTests(unittest.TestCase):
    def test_split_boundary_and_short_yahoo_errors(self):
        ds = days(90)
        actual = {d: (500.0 if i < 40 else 100.0) for i, d in enumerate(ds)}
        yahoo = {d: 100.0 for d in ds}
        for i in (60, 61, 62, 63, 64, 65):   # 야후가 6일 내리 틀린 구간
            yahoo[ds[i]] = 99.3
        yahoo[ds[38]] = 480.0                # 경계 근처의 엉뚱한 날
        f = kr.unit_factors(actual, yahoo)
        self.assertEqual({f[d] for d in ds[:40]}, {5.0})
        self.assertEqual({f[d] for d in ds[40:]}, {1.0})

    def test_without_yahoo_prices_stay_actual(self):
        self.assertEqual(set(kr.unit_factors({d: 100.0 for d in days(5)}, {}).values()), {1.0})


class DailyRowTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{"date": d, "open": 100.0, "high": 110.0, "low": 95.0, "close": 104.0, "volume": 10.0} for d in days(7, "2026-12-15")]
        self.closes = {row["date"]: 101.0 for row in self.rows}
        patcher = mock.patch.object(kr, "fetch_session_close", side_effect=lambda code, day: self.closes.get(day))
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        pending = mock.patch.object(kr, "session_close_pending", return_value=False)
        self.pending = pending.start()
        self.addCleanup(pending.stop)
        etf = mock.patch.object(kr, "_is_etf", return_value=False)
        self.etf = etf.start()
        self.addCleanup(etf.stop)

    def test_settled_rows_are_not_overwritten(self):
        stored = {row["date"] for row in self.rows} - {self.rows[2]["date"]}
        out = kr.daily_kr_rows("005930.KS", self.rows, stored)
        self.assertEqual([r["date"] for r in out], [self.rows[2]["date"], self.rows[5]["date"], self.rows[6]["date"]])
        self.assertTrue(all(r["close"] == 101.0 for r in out))
        self.assertEqual(out[1], {"date": self.rows[5]["date"], "close": 101.0})   # 앞 거래일은 종가만 다시 확인
        self.assertEqual(out[2]["high"], 110.0)

    def test_etf_previous_day_ignores_the_distribution_adjusted_minute_bar(self):
        # 2026-12-29 분배락 저녁: 12-28 분봉은 분배금만큼 깎여 오고(101) 일별 목록은 실제 종가(103)를 준다.
        self.etf.return_value = True
        previous = self.rows[5]["date"]
        with mock.patch.object(kr, "fetch_listed_closes", return_value={previous: (103.0, 100.0)}):
            out = kr.daily_kr_rows("069500.KS", self.rows, {row["date"] for row in self.rows})
        self.assertEqual(out[0], {"date": previous, "close": 103.0})
        self.assertEqual(out[1]["close"], 101.0)   # 오늘은 그대로 분봉

    def test_missing_session_close_is_an_error_for_traded_stocks_only(self):
        stored = {row["date"] for row in self.rows}
        self.closes.clear()
        with mock.patch.object(kr, "_is_etf", return_value=False):
            with self.assertRaises(ValueError):
                kr.daily_kr_rows("005930.KS", self.rows, stored)
            self.rows[-1]["volume"] = 0.0      # 거래정지
            self.assertEqual([r["close"] for r in kr.daily_kr_rows("005930.KS", self.rows, stored)], [104.0])
        self.rows[-1]["volume"] = 10.0
        with mock.patch.object(kr, "_is_etf", return_value=True), mock.patch.object(kr, "fetch_listed_closes", return_value={}):
            self.assertEqual([r["close"] for r in kr.daily_kr_rows("475080.KS", self.rows, stored)], [104.0])

    def test_during_the_session_the_current_price_is_kept(self):
        self.pending.return_value = True
        out = kr.daily_kr_rows("005930.KS", self.rows, {row["date"] for row in self.rows})
        self.assertEqual(out[-1]["close"], 104.0)

    def test_pending_until_the_closing_auction_is_final(self):
        mock.patch.stopall()
        at = lambda h, m: datetime(2026, 12, 21, h, m, tzinfo=KST)  # noqa: E731
        self.assertTrue(kr.session_close_pending("2026-12-21", at(15, 35)))
        self.assertFalse(kr.session_close_pending("2026-12-21", at(15, 40)))
        self.assertFalse(kr.session_close_pending("2026-12-18", at(10, 0)))


class HistoryTests(unittest.TestCase):
    def test_adjusted_history_becomes_actual_prices(self):
        ds = days(20)
        rows = [{"date": d, "open": 90.0, "high": 99.0, "low": 81.0, "close": 90.0, "volume": 1.0} for d in ds]
        listed = {d: (100.0, 100.0) for d in ds[1:]}     # 첫날은 목록에 없다 → 수정주가를 섞지 않고 뺀다
        with mock.patch.object(kr, "fetch_listed_closes", return_value=listed), \
             mock.patch.object(kr, "fetch_yahoo_kr_closes", return_value={"475080.KS": {d: 100.0 for d in ds}}):
            out = kr.raw_kr_history_rows("475080.KS", rows)
        self.assertEqual([r["date"] for r in out], ds[1:])
        self.assertAlmostEqual(out[0]["close"], 100.0)
        self.assertAlmostEqual(out[0]["high"], 110.0)

    def test_foreign_rows_are_untouched(self):
        rows = [{"date": "2026-03-02", "close": 1.0}]
        self.assertIs(kr.raw_kr_history_rows("AAPL", rows), rows)


class SnapshotSessionTests(unittest.TestCase):
    def rows_at(self, *when):
        class FakeDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(*when, tzinfo=tz)
        stamp = datetime(*when, tzinfo=KST).timestamp() * 1000
        payload = {"result": {"time": stamp, "areas": [{"datas": [{"cd": "005930", "nv": 186200, "ov": 1, "hv": 1, "lv": 1, "aq": 1}]}]}}
        with mock.patch.object(sc, "datetime", FakeDatetime), mock.patch.object(sc, "naver_realtime", return_value=payload), \
             mock.patch.object(sc, "source_ready", return_value=(True, 0)), mock.patch.object(sc, "record_source_success"):
            fetched, missing = sc.fetch_naver_snapshots({"kr": ["005930.KS"]})
        self.assertEqual((len(fetched), missing), (1, []))   # 받기는 해서 실행 기록·소스 점검은 이어진다
        return fetched[0].recent

    def test_evening_and_holiday_quotes_do_not_write_daily_rows(self):
        self.assertEqual(len(self.rows_at(2026, 12, 21, 15, 59)), 1)
        self.assertEqual(self.rows_at(2026, 12, 21, 16, 0), [])
        self.assertEqual(self.rows_at(2026, 12, 25, 11, 0), [])   # 휴장일: 전날 저녁 가격이 온다


class RepairPlanTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE daily_prices (ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, adj_close REAL, volume REAL)")
        self.conn.execute("CREATE TABLE stock_splits (ticker TEXT, split_date TEXT, ratio REAL)")

    def put(self, day, close, volume=1.0, adj=None):
        self.conn.execute("INSERT INTO daily_prices VALUES ('T.KS', ?, ?, ?, ?, ?, ?, ?)", (day, close, close, close, close, adj, volume))

    def plan(self, listed, yahoo):
        return repair.plan(self.conn, "T.KS", listed, yahoo, "1900-01-01", "2026-12-22")

    def test_only_rows_where_two_sources_disagree_with_db_change(self):
        ds = days(40)
        for i, d in enumerate(ds):
            self.put(d, 103.0 if 10 <= i < 20 else 100.0, volume=0.0 if i == 12 else 1.0)
        listed, yahoo = {d: (100.0, 100.0) for d in ds}, {d: 100.0 for d in ds}
        changes, held = self.plan(listed, yahoo)
        self.assertEqual([row[5] for row in changes], [d for d in ds[10:20] if d != ds[12]])
        self.assertEqual(held, [ds[12]])           # 거래정지일
        self.assertTrue(all(abs(v - 100.0) < 1e-9 for row in changes for v in row[:4]))
        self.conn.executemany("UPDATE daily_prices SET open=?, high=?, low=?, close=? WHERE ticker=? AND date=?", changes)
        self.assertEqual(self.plan(listed, yahoo)[0], [])

    def test_adjusted_rows_before_a_rights_issue_stay(self):
        # 실제 120원을 야후·DB 모두 100원으로 조정한 구간: 실제 가격으로 바꾸면 가짜 급락이 생긴다
        ds = days(40)
        for d in ds:
            self.put(d, 100.0)
        listed = {d: ((120.0 if i < 20 else 100.0),) * 2 for i, d in enumerate(ds)}
        self.assertEqual(self.plan(listed, {d: 100.0 for d in ds}), ([], []))


class HealthTests(unittest.TestCase):
    def test_alerts_only_when_several_tickers_are_off_on_one_day(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE tickers (ticker TEXT, category TEXT)")
        conn.execute("CREATE TABLE daily_prices (ticker TEXT, date TEXT, close REAL)")
        day = (datetime.now(KST).date() - timedelta(days=1)).isoformat()
        names = [f"{i:06d}.KS" for i in range(6)]
        for name in names:
            conn.execute("INSERT INTO tickers VALUES (?, 'kr')", (name,))
            conn.execute("INSERT INTO daily_prices VALUES (?, ?, 100)", (name, day))
        yahoo = lambda off: lambda tickers, period: {t: {day: 101.0 if i < off else 100.0} for i, t in enumerate(tickers)}  # noqa: E731
        self.assertEqual(health.kr_close_problems(conn, yahoo(3)), [])
        self.assertIn("5종목", health.kr_close_problems(conn, yahoo(5))[0])
        self.assertIn("야후 응답 없음", health.kr_close_problems(conn, lambda tickers, period: {})[0])

    def test_one_ticker_off_all_month_is_reported_but_a_short_yahoo_error_is_not(self):
        import sqlite3
        import portfolio_healthcheck as health
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("CREATE TABLE tickers (ticker TEXT, category TEXT)")
        conn.execute("CREATE TABLE daily_prices (ticker TEXT, date TEXT, close REAL)")
        today = health.datetime.now(health.KST).date()
        days = [(today - health.timedelta(days=n)).isoformat() for n in range(1, 21)]
        conn.execute("INSERT INTO tickers VALUES ('458260.KS', 'kr')")
        conn.executemany("INSERT INTO daily_prices VALUES ('458260.KS', ?, 100)", [(day,) for day in days])
        yahoo = lambda off: lambda tickers, period: {"458260.KS": {day: 92.0 if i >= 20 - off else 100.0 for i, day in enumerate(days)}}  # noqa: E731
        self.assertEqual(health.kr_close_problems(conn, yahoo(health.KR_SEAM_ALERT_DAYS - 1)), [])
        self.assertIn("458260.KS", health.kr_close_problems(conn, yahoo(health.KR_SEAM_ALERT_DAYS))[0])

    def test_slow_dividend_run_is_reported(self):
        import portfolio_healthcheck as health
        run = lambda minutes: {"updated_at": "t", "meta": {"elapsed_seconds": minutes * 60}}  # noqa: E731
        self.assertEqual(health.dividend_run_problems(run(24)), [])
        self.assertIn("53분", health.dividend_run_problems(run(53))[0])
        self.assertEqual(health.dividend_run_problems({"updated_at": "t", "meta": {"split_count": 1}}), [])   # 이전 기록
        self.assertEqual(health.dividend_run_problems(None), [])


if __name__ == "__main__":
    unittest.main()
