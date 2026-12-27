"""해외 시세 수집의 실패 처리(2026-12-13).

2026-11-29~12-10 운영 로그에서 본 모양을 그대로 재현한다.
- 야후가 HTTP 200으로 `{"quoteResponse": {"result": null, "error": ...}}`를 줌 → 예전엔
  `'NoneType' object is not iterable`로 터졌다(10회).
- 다섯 묶음 중 하나만 실패해도 받은 묶음까지 버리고 전 종목을 누락으로 돌렸다.
- 낮에는 네이버가 코스피 한 건을 받아 종료 코드가 0이라, 전 종목 누락 50회가 성공으로 기록됐다.
- 실패 뒤 대기가 60초에서 1시간까지 배로 늘어, 짧은 장애 뒤에도 복구가 최대 19분 늦었다.
"""
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import portfolio_core.db as db_module

_TMP = tempfile.TemporaryDirectory(prefix="portfolio-test-")
db_module.DB_PATH = Path(_TMP.name) / "stock_history.db"
db_module.initialize_schema()

import collect_quotes  # noqa: E402
import portfolio_healthcheck  # noqa: E402
from portfolio_core import snapshot_collector as sc  # noqa: E402
from portfolio_core import us_live_quotes  # noqa: E402
from portfolio_core.db import connect  # noqa: E402

NULL_RESULT = {"quoteResponse": {"result": None, "error": {"code": "Internal Server Error", "description": "upstream"}}}


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


class _Opener:
    """야후 세션 대역: 준비한 응답을 순서대로 돌려준다."""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = 0

    def open(self, url, timeout=None):
        self.calls += 1
        return _Response(self.payloads.pop(0))


def _ok(symbols):
    return {"quoteResponse": {"result": [{"symbol": s, "regularMarketPrice": 10.0} for s in symbols], "error": None}}


class NullResultTests(unittest.TestCase):
    def chunk(self, payloads):
        opener = _Opener(payloads)
        with mock.patch.object(us_live_quotes, "_yahoo_session", return_value=(opener, "crumb")):
            return opener, us_live_quotes._yahoo_quote_chunk(["AAPL", "MSFT"], "symbol,regularMarketPrice")

    def test_null_result_is_retried_once_and_recovers(self):
        opener, rows = self.chunk([NULL_RESULT, _ok(["AAPL", "MSFT"])])
        self.assertEqual(sorted(rows), ["AAPL", "MSFT"])
        self.assertEqual(opener.calls, 2)

    def test_repeated_null_result_raises_named_error_not_type_error(self):
        opener = _Opener([NULL_RESULT, NULL_RESULT])
        with mock.patch.object(us_live_quotes, "_yahoo_session", return_value=(opener, "crumb")):
            with self.assertRaises(us_live_quotes.YahooQuoteUnavailable) as caught:
                us_live_quotes._yahoo_quote_chunk(["AAPL"], "symbol")
        self.assertIn("Internal Server Error", str(caught.exception))
        self.assertEqual(opener.calls, 2)

    def test_empty_list_is_a_normal_answer(self):
        opener, rows = self.chunk([{"quoteResponse": {"result": [], "error": None}}])
        self.assertEqual(rows, {})
        self.assertEqual(opener.calls, 1)

    def test_other_envelope_is_unavailable(self):
        opener = _Opener([{"finance": {"result": None, "error": {"code": "Unauthorized"}}}] * 2)
        with mock.patch.object(us_live_quotes, "_yahoo_session", return_value=(opener, "crumb")):
            with self.assertRaises(us_live_quotes.YahooQuoteUnavailable) as caught:
                us_live_quotes._yahoo_quote_chunk(["AAPL"], "symbol")
        self.assertIn("Unauthorized", str(caught.exception))


class ChunkIsolationTests(unittest.TestCase):
    def setUp(self):
        with connect() as conn:
            db_module.ensure_quote_source_state_table(conn)
            db_module.ensure_quote_source_misses_table(conn)
            conn.execute("DELETE FROM quote_source_state")
            conn.execute("DELETE FROM quote_source_misses")
            conn.commit()
        sc._SOURCE_FAILURES.clear()
        self.watch = {"overseas": [f"T{i:03d}" for i in range(300)]}   # 120 + 120 + 60

    def fetch(self, batch_side_effect):
        with mock.patch.object(sc, "yahoo_quote_batch", side_effect=batch_side_effect) as batch, \
             mock.patch.object(sc, "save_live_quote_rows"), \
             mock.patch.object(sc, "previous_session_opens", return_value={}):
            fetched, missing = sc.fetch_yahoo_snapshots(self.watch)
        return batch, fetched, missing

    def state(self):
        with connect() as conn:
            row = conn.execute("SELECT * FROM quote_source_state WHERE source = 'yahoo'").fetchone()
            misses = conn.execute("SELECT COALESCE(SUM(misses), 0) FROM quote_source_misses").fetchone()[0]
        return (dict(row) if row else None), misses

    def test_one_failed_chunk_keeps_the_others(self):
        calls = []

        def batch(symbols):
            calls.append(len(symbols))
            if len(calls) == 2:
                raise us_live_quotes.YahooQuoteUnavailable("Yahoo quote result is null")
            return {s: {"symbol": s, "regularMarketPrice": 10.0, "regularMarketTime": 1765500000} for s in symbols}

        _batch, fetched, missing = self.fetch(batch)
        self.assertEqual(calls, [120, 120, 60])
        self.assertEqual(len(fetched), 180)
        self.assertEqual(len(missing), 120)
        state, misses = self.state()
        self.assertEqual(state["failure_count"], 0)      # 일부 실패는 물러나지 않는다
        self.assertIsNone(state["blocked_until"])
        self.assertEqual(misses, 1)
        self.assertEqual(len(sc.source_failures()), 1)
        self.assertIn("1/3 chunks failed", sc.source_failures()[0])

    def test_all_chunks_failing_stops_early_and_backs_off_briefly(self):
        batch, fetched, missing = self.fetch(urllib.error.URLError("nodename nor servname provided"))
        self.assertEqual(batch.call_count, sc.YAHOO_CHUNK_ABORT_AFTER)   # 세 번째 묶음은 묻지 않는다
        self.assertEqual(fetched, [])
        self.assertEqual(len(missing), 300)
        state, misses = self.state()
        self.assertEqual(state["failure_count"], 1)
        self.assertEqual(misses, 1)
        # 첫 실패는 다음 분 실행이 다시 묻게 60초 안쪽으로만 쉰다.
        with mock.patch.object(sc.time, "time", return_value=state["blocked_until"] - 1):
            self.assertFalse(sc.source_ready("yahoo")[0])
        self.assertLess(state["blocked_until"] - sc.time.time(), 60)

    def test_backoff_run_counts_as_a_miss_and_a_source_failure(self):
        self.fetch(urllib.error.URLError("down"))
        sc._SOURCE_FAILURES.clear()
        batch, fetched, missing = self.fetch(AssertionError("쉬는 중에는 야후를 부르지 않는다"))
        self.assertEqual(batch.call_count, 0)
        self.assertEqual(len(missing), 300)
        self.assertEqual(self.state()[1], 2)
        self.assertIn("backoff active", sc.source_failures()[0])


class BackoffTests(unittest.TestCase):
    def test_transient_errors_recover_within_minutes(self):
        delays = [sc.backoff_seconds(count) for count in range(1, 10)]
        self.assertEqual(delays[0], sc.TRANSIENT_BACKOFF_FIRST_SECONDS)
        self.assertLess(delays[0], 60)
        self.assertEqual(max(delays), sc.TRANSIENT_BACKOFF_MAX_SECONDS)
        self.assertLessEqual(max(delays), 5 * 60)
        self.assertEqual(delays, sorted(delays))

    def test_rate_limits_still_back_off_up_to_an_hour(self):
        delays = [sc.backoff_seconds(count, 429) for count in range(1, 10)]
        self.assertEqual(delays[0], 5 * 60)
        self.assertEqual(max(delays), 60 * 60)


class ExitCodeTests(unittest.TestCase):
    """코스피 한 건이 들어와도 야후가 통째로 실패했으면 실패로 끝난다."""

    class _Lock:
        def __enter__(self):
            return True

        def __exit__(self, *exc):
            return False

    def run_main(self, fetched, errors, failures):
        argv = ["collect_quotes.py", "--category", "fx,overseas,index", "--skip-technicals"]
        with mock.patch.object(collect_quotes, "collector_lock", return_value=self._Lock()), \
             mock.patch.object(collect_quotes, "initialize_schema"), \
             mock.patch.object(collect_quotes, "record_price_run"), \
             mock.patch.object(collect_quotes, "save_daily_prices", return_value=1), \
             mock.patch.object(collect_quotes, "collect_snapshots", return_value=(fetched, errors)), \
             mock.patch.object(collect_quotes, "source_failures", return_value=failures), \
             mock.patch.object(sys, "argv", argv):
            return collect_quotes.main()

    def kospi(self):
        return sc.CollectedPrice("KOSPI", 4100.0, "KRW", "naver-index", "2026-12-10", [("2026-12-10", 4100.0)])

    def test_source_failure_fails_the_run_even_with_other_rows(self):
        code = self.run_main([self.kospi()], [f"T{i}" for i in range(30)], ["yahoo: Yahoo quote result is null"])
        self.assertEqual(code, 1)

    def test_a_few_tickers_missing_from_a_good_response_is_success(self):
        self.assertEqual(self.run_main([self.kospi()], ["CHFKRW", "APH"], []), 0)

    def test_nothing_fetched_with_errors_still_fails(self):
        self.assertEqual(self.run_main([], ["BTC"], []), 1)


class CryptoAbortTests(unittest.TestCase):
    """코인 시세가 연달아 연결에 실패하면 남은 종목은 묻지 않는다(2026-12-27 — 12-21 장애 때 실행 하나가 5분씩 묶였다)."""

    def collect(self, tickers, answers):
        asked = []

        def fetch(ticker):
            asked.append(ticker)
            answer = answers[ticker]
            if isinstance(answer, Exception):
                raise answer
            return answer

        with mock.patch.object(sc, "load_watch", return_value={"crypto": tickers}), \
             mock.patch.object(sc, "fetch_crypto_krw", side_effect=fetch), mock.patch("builtins.print"):
            fetched, errors = sc.collect_snapshots(["crypto"])
        return asked, [item.ticker for item in fetched], errors

    def price(self, ticker):
        return sc.CollectedPrice(ticker, 1.0, "KRW", "upbit", "2026-12-21", [])

    def test_two_failures_in_a_row_skip_the_rest(self):
        down = urllib.error.URLError("timed out")
        tickers = ["BTC", "DOGE", "ETH", "SOL", "XRP"]
        asked, fetched, errors = self.collect(tickers, {ticker: down for ticker in tickers})
        self.assertEqual(asked, ["BTC", "DOGE"])                # 셋째부터는 묻지 않는다
        self.assertEqual((fetched, errors), ([], tickers))      # 묻지 않은 종목도 누락으로 남는다

    def test_errors_answered_by_the_server_are_not_connection_failures(self):
        """서버가 답한 오류(없는 종목 404, 요청 제한 429)는 그 종목만의 일이다 — 연결 장애로 세면 멀쩡한 뒤 종목까지 건너뛴다."""
        def http(code):
            return urllib.error.HTTPError("https://api.upbit.com/v1/ticker", code, "error", {}, None)

        answers = {"OLD1": http(404), "OLD2": http(404), "BTC": self.price("BTC"), "ETH": self.price("ETH")}
        asked, fetched, errors = self.collect(list(answers), answers)
        self.assertEqual(asked, ["OLD1", "OLD2", "BTC", "ETH"])
        self.assertEqual((fetched, errors), (["BTC", "ETH"], ["OLD1", "OLD2"]))
        # 답이 온 오류는 연달아 센 횟수도 지운다: 끊김 1 → 429 → 끊김 1 은 중단이 아니다
        down = urllib.error.URLError("timed out")
        answers = {"A": down, "B": http(429), "C": down, "D": self.price("D")}
        asked, fetched, errors = self.collect(list(answers), answers)
        self.assertEqual(asked, ["A", "B", "C", "D"])
        self.assertEqual((fetched, errors), (["D"], ["A", "B", "C"]))

    def test_a_success_resets_the_count(self):
        down = TimeoutError("timed out")
        answers = {"BTC": down, "DOGE": self.price("DOGE"), "ETH": down, "SOL": None, "XRP": down}
        asked, fetched, errors = self.collect(list(answers), answers)
        self.assertEqual(asked, ["BTC", "DOGE", "ETH", "SOL", "XRP"])   # 연달아 두 번이 아니면 끝까지 묻는다
        self.assertEqual((fetched, errors), (["DOGE"], ["BTC", "ETH", "SOL", "XRP"]))


class HealthcheckMissTests(unittest.TestCase):
    def setUp(self):
        with connect() as conn:
            db_module.ensure_quote_source_misses_table(conn)
            conn.execute("DELETE FROM quote_source_misses")
            conn.commit()

    def add(self, hours_ago, misses, error="Yahoo quote result is null"):
        from datetime import datetime, timedelta
        from portfolio_core.paths import KST
        hour = (datetime.now(KST) - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H")
        with connect() as conn:
            conn.execute(
                "INSERT INTO quote_source_misses (source, hour, misses, last_error) VALUES ('yahoo', ?, ?, ?)",
                (hour, misses, error),
            )
            conn.commit()

    def problems(self):
        with connect() as conn:
            return portfolio_healthcheck.quote_miss_problems(conn)

    def test_short_blips_stay_silent(self):
        self.add(3, 4)
        self.add(10, 6)
        self.assertEqual(self.problems(), [])

    def test_long_outage_is_reported_once_with_last_error(self):
        self.add(20, 25, "old error")
        self.add(2, 22, "Yahoo quote result is null")
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("47", problems[0])
        self.assertIn("Yahoo quote result is null", problems[0])

    def test_misses_older_than_a_day_are_ignored(self):
        self.add(30, 200)
        self.assertEqual(self.problems(), [])


if __name__ == "__main__":
    unittest.main()
