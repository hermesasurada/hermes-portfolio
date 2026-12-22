"""배당·분할 수집 주기(2026-12-13).

- 캐시 기준 24시간 + 매일 같은 시각 크론 → 하루 걸러 한 번만 실제 수집되던 것(12시간으로).
- 미국(Polygon) 종목: 매일 선언 피드로 전 종목을 확인하고, 종목별 수집(12초/종목)은 새 선언이 있는 종목과
  그날 차례인 종목만. 피드를 못 받으면 전 종목을 종목별로 받는다.
"""
import json
import sys
import tempfile
import unittest
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import portfolio_core.db as db_module

_TMP = tempfile.TemporaryDirectory(prefix="portfolio-test-")
db_module.DB_PATH = Path(_TMP.name) / "stock_history.db"
db_module.initialize_schema()

from portfolio_core import corporate_actions, dividend_refresh, dividend_sources  # noqa: E402
from portfolio_core.db import connect  # noqa: E402
from portfolio_core.paths import KST  # noqa: E402

TODAY = date(2026, 12, 14)
NOW_TEXT = "2026-12-14 07:19:50"
YESTERDAY_RUN = "2026-12-13 07:19:48"   # 전날 같은 시각 실행이 찍은 값


def _stamp(hours_ago: float) -> str:
    return (datetime.now(KST) - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")


def _ticker_for_slot(prefix: str, slot_today: bool) -> str:
    """오늘이 전체 재수집 차례인(또는 아닌) 가짜 미국 티커."""
    today_slot = TODAY.toordinal() % dividend_sources.POLYGON_FULL_REFRESH_DAYS
    for index in range(1000):
        ticker = f"{prefix}{index}"
        hit = zlib.crc32(ticker.encode()) % dividend_sources.POLYGON_FULL_REFRESH_DAYS == today_slot
        if hit == slot_today:
            return ticker
    raise AssertionError("no ticker found")


class CacheWindowTests(unittest.TestCase):
    def test_yesterdays_run_at_the_same_time_is_due_today(self):
        # 23시간 57분 전(전날 07:19:48 ↔ 오늘 07:17 실행) — 24시간 기준이면 '신선'으로 걸러졌다.
        self.assertTrue(dividend_sources._cache_due(_stamp(23.95)))
        self.assertTrue(corporate_actions._split_cache_due(_stamp(23.95)))

    def test_a_rerun_within_the_same_morning_is_not_due(self):
        self.assertFalse(dividend_sources._cache_due(_stamp(2)))
        self.assertFalse(corporate_actions._split_cache_due(_stamp(2)))


class FeedScheduleTests(unittest.TestCase):
    def setUp(self):
        self.unchanged = _ticker_for_slot("AA", slot_today=False)
        self.declared = _ticker_for_slot("BB", slot_today=False)
        self.corrected = _ticker_for_slot("CC", slot_today=False)
        self.provisional = _ticker_for_slot("DD", slot_today=False)
        self.slot = _ticker_for_slot("EE", slot_today=True)
        self.overdue = _ticker_for_slot("FF", slot_today=False)
        self.japan = "7203.T"
        self.us = [self.unchanged, self.declared, self.corrected, self.provisional, self.slot, self.overdue]
        with connect() as conn:
            conn.execute("DELETE FROM tickers")
            conn.execute("DELETE FROM dividend_events")
            conn.execute("DELETE FROM ticker_dividend_cache")
            for ticker in [*self.us, self.japan]:
                conn.execute(
                    "INSERT INTO tickers (ticker, name, region, currency, added_date, category) "
                    "VALUES (?, ?, 'US', ?, '2026-01-01', 'overseas')",
                    (ticker, ticker, "JPY" if ticker == self.japan else "USD"),
                )
                status = "yahoo+sa_paydate" if ticker == self.japan else "yahoo+stockanalysis+polygon"
                full = "2026-12-01 07:19:48" if ticker == self.overdue else YESTERDAY_RUN
                conn.execute(
                    "INSERT INTO ticker_dividend_cache (ticker, fetched_at, status, full_fetched_at) VALUES (?, ?, ?, ?)",
                    (ticker, YESTERDAY_RUN, status, full),
                )
            rows = [
                (self.unchanged, "2026-12-24", "2027-01-20", 1.6, "polygon", "2026-12-24"),
                (self.corrected, "2026-12-31", "2027-01-15", 2.0, "polygon", "2026-12-31"),
                (self.provisional, "2027-01-08", "2027-01-28", 0.06, "sa", None),
            ]
            for ticker, ex_date, pay_date, amount, source, record_date in rows:
                conn.execute(
                    "INSERT INTO dividend_events (ticker, ex_date, pay_date, amount, currency, source, fetched_at, record_date) "
                    "VALUES (?, ?, ?, ?, 'USD', ?, 'old', ?)",
                    (ticker, ex_date, pay_date, amount, source, record_date),
                )
            conn.commit()
        self.feed = {
            self.unchanged: [self.event(self.unchanged, "2026-12-24", "2027-01-20", 1.6, "2026-12-24")],
            self.declared: [self.event(self.declared, "2027-01-22", "2027-03-05", 0.43, "2027-01-22")],
            self.corrected: [self.event(self.corrected, "2026-12-31", "2027-01-15", 2.1, "2026-12-31")],
            self.provisional: [self.event(self.provisional, "2027-01-08", "2027-01-28", 0.06, "2027-01-08")],
            "ZZZZ": [self.event("ZZZZ", "2027-01-05", "2027-01-20", 9.9, "2027-01-05")],   # 추적하지 않는 종목
        }

    @staticmethod
    def event(ticker, ex_date, pay_date, amount, record_date):
        return {"ticker": ticker, "ex_date": ex_date, "pay_date": pay_date, "amount": amount, "currency": "USD",
                "declaration_date": "2026-12-10", "record_date": record_date, "source": "polygon"}

    def run_refresh(self, feed):
        fetched: list[str] = []

        def fake_fetch(ticker, _name):
            fetched.append(ticker)
            return [], "yahoo+stockanalysis+polygon" if ticker != self.japan else "yahoo+sa_paydate"

        feed_mock = mock.Mock(side_effect=feed) if isinstance(feed, Exception) else mock.Mock(return_value=feed)
        with mock.patch.object(dividend_refresh, "_polygon_api_key", return_value="key"), \
             mock.patch.object(dividend_sources, "_polygon_api_key", return_value="key"), \
             mock.patch.object(dividend_refresh, "fetch_polygon_recent_declarations", feed_mock), \
             mock.patch.object(dividend_refresh, "_fetch_dividends", side_effect=fake_fetch), \
             mock.patch.object(dividend_refresh, "ensure_listing_dates", return_value={}), \
             mock.patch.object(dividend_refresh, "today_kst", return_value=TODAY), \
             mock.patch.object(dividend_refresh, "_now_text", return_value=NOW_TEXT), \
             mock.patch.object(dividend_refresh, "_cache_due", side_effect=lambda value: not value or value < "2026-12-13 19:19:50"):
            dividend_refresh.refresh_dividend_events([*self.us, self.japan])
        return fetched

    def cache(self):
        with connect() as conn:
            return {row["ticker"]: dict(row) for row in conn.execute("SELECT * FROM ticker_dividend_cache")}

    def test_only_changed_slot_and_overdue_us_tickers_are_fetched(self):
        fetched = self.run_refresh(self.feed)
        self.assertEqual(
            sorted(fetched),
            sorted([self.declared, self.corrected, self.provisional, self.slot, self.overdue, self.japan]),
        )
        cache = self.cache()
        # 피드로 확인만 한 종목: 확인 시각은 오늘, 전체 수집 시각은 그대로.
        self.assertEqual(cache[self.unchanged]["fetched_at"], NOW_TEXT)
        self.assertEqual(cache[self.unchanged]["full_fetched_at"], YESTERDAY_RUN)
        for ticker in fetched:
            self.assertEqual(cache[ticker]["fetched_at"], NOW_TEXT, ticker)
            self.assertEqual(cache[ticker]["full_fetched_at"], NOW_TEXT, ticker)

    def test_feed_failure_falls_back_to_every_ticker(self):
        fetched = self.run_refresh(RuntimeError("polygon feed: more than 6 pages"))
        self.assertEqual(sorted(fetched), sorted([*self.us, self.japan]))

    def test_source_errors_are_retried_regardless_of_feed(self):
        with connect() as conn:
            conn.execute(
                "UPDATE ticker_dividend_cache SET status = 'yahoo+stockanalysis+polygon_error(HTTPError)' WHERE ticker = ?",
                (self.unchanged,),
            )
            conn.commit()
        self.assertIn(self.unchanged, self.run_refresh(self.feed))

    def test_supplementary_source_error_waits_for_the_weekly_slot(self):
        # 피드가 확인해 주는 종목은 StockAnalysis 실패만으로 매일 다시 받지 않는다(2026-12-22 나스닥 누적 사고)
        with connect() as conn:
            conn.execute(
                "UPDATE ticker_dividend_cache SET status = 'yahoo+stockanalysis_error(TimeoutError)+polygon' WHERE ticker = ?",
                (self.unchanged,),
            )
            conn.commit()
        self.assertNotIn(self.unchanged, self.run_refresh(self.feed))
        # 피드를 못 받은 날은 예전처럼 다시 받는다
        self.assertIn(self.unchanged, self.run_refresh(RuntimeError("feed down")))

    def test_source_is_skipped_after_consecutive_timeouts(self):
        calls: list[str] = []

        def slow(ticker):
            calls.append(ticker)
            raise TimeoutError("The read operation timed out")

        def source(label, fetch):
            return dividend_sources.DividendSource(
                label, lambda _t: True, lambda t, _n: fetch(t), dividend_sources._merge_overwrite)

        dividend_sources.reset_source_timeouts()
        self.addCleanup(dividend_sources.reset_source_timeouts)
        limit = dividend_sources.SOURCE_TIMEOUT_LIMIT
        statuses: list[str] = []
        for index in range(limit + 3):
            dividend_sources._collect_source(source("stockanalysis", slow), f"T{index}", None, {}, statuses)
        self.assertEqual(len(calls), limit)
        self.assertEqual(statuses[-1], "stockanalysis_error(SourceSkipped)")   # 실패로 남아 다음 차례에 다시 묻는다
        dividend_sources._collect_source(source("polygon", lambda _t: []), "T", None, {}, statuses)   # 다른 소스는 그대로
        self.assertEqual(statuses[-1], "polygon0")

    def test_answer_or_other_error_resets_the_timeout_streak(self):
        import urllib.error
        dividend_sources.reset_source_timeouts()
        self.addCleanup(dividend_sources.reset_source_timeouts)
        ask = dividend_sources._ask_source

        def fail(exc):
            def inner():
                raise exc
            return inner

        for _ in range(3):
            for _ in range(dividend_sources.SOURCE_TIMEOUT_LIMIT - 1):
                with self.assertRaises(urllib.error.URLError):
                    ask("kind", fail(urllib.error.URLError(TimeoutError("timed out"))))
            self.assertEqual(ask("kind", lambda: "ok"), "ok")
        with self.assertRaises(ValueError):
            ask("kind", fail(ValueError("bad page")))
        self.assertEqual(dividend_sources._source_timeouts["kind"], 0)

    def test_slots_spread_tickers_over_the_week(self):
        tickers = [f"T{index}" for index in range(700)]
        days = [TODAY + timedelta(days=offset) for offset in range(7)]
        per_day = [
            sum(dividend_refresh._polygon_full_refresh_due(ticker, "2026-12-10 07:19:48", day) for ticker in tickers)
            for day in days
        ]
        # 9일 상한 전(12-14~12-19)에는 하루 약 1/7씩만 돈다 — 한꺼번에 몰리지 않는다.
        for count in per_day[:6]:
            self.assertGreater(count, 60)
            self.assertLess(count, 140)
        # 제 요일을 놓쳐 9일을 넘기면 요일과 무관하게 받는다.
        self.assertTrue(all(
            dividend_refresh._polygon_full_refresh_due(ticker, "2026-12-01 07:19:48", TODAY) for ticker in tickers
        ))


class FeedFetchTests(unittest.TestCase):
    class _Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps(self.payload).encode("utf-8")

    def row(self, ticker, ex_date):
        return {"ticker": ticker, "ex_dividend_date": ex_date, "pay_date": "2027-01-20", "record_date": ex_date,
                "declaration_date": "2026-12-10", "cash_amount": 1.6, "currency": "USD"}

    def fetch(self, pages):
        urls: list[str] = []

        def fake_urlopen(request, timeout=None):
            urls.append(request.full_url)
            return self._Response(pages[len(urls) - 1])

        with mock.patch.object(dividend_sources, "_polygon_api_key", return_value="KEY"), \
             mock.patch.object(dividend_sources, "_polygon_throttle"), \
             mock.patch.object(dividend_sources.urllib.request, "urlopen", side_effect=fake_urlopen):
            return urls, dividend_sources.fetch_polygon_recent_declarations()

    def test_follows_next_url_and_groups_by_ticker(self):
        pages = [
            {"status": "OK", "results": [self.row("PM", "2026-12-24"), self.row("pfe", "2027-01-22")],
             "next_url": "https://api.polygon.io/v3/reference/dividends?cursor=abc"},
            {"status": "OK", "results": [self.row("PM", "2027-03-20"), {"ticker": "X"}]},
        ]
        urls, feed = self.fetch(pages)
        self.assertEqual(len(urls), 2)
        self.assertIn("declaration_date.gte=", urls[0])
        self.assertNotIn("ticker=", urls[0])
        self.assertTrue(urls[1].endswith("cursor=abc&apiKey=KEY"))
        self.assertEqual(sorted(feed), ["PFE", "PM"])
        self.assertEqual([event["ex_date"] for event in feed["PM"]], ["2026-12-24", "2027-03-20"])
        self.assertEqual(feed["PM"][0]["source"], "polygon")

    def test_too_many_pages_or_bad_payload_raises(self):
        endless = [{"status": "OK", "results": [], "next_url": "https://api.polygon.io/v3/reference/dividends?cursor=x"}] * 20
        with self.assertRaises(RuntimeError):
            self.fetch(endless)
        with self.assertRaises(RuntimeError):
            self.fetch([{"status": "ERROR", "error": "nope"}])


if __name__ == "__main__":
    unittest.main()
