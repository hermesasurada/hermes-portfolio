"""수집기 신뢰성 개선 5건 검증(2026-11-29):
1) collector_runs 시장별 분리 및 healthcheck 시장별 중단·단계오류 감지
2) KIND 일괄공시 조회 실패 시 빈 결과 미캐싱
3) hydrate_ticker 주식분할 선반영 순서
4) yahoo_quote_batch 청킹·중복 제거
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import portfolio_core.db as db_module

_TMP = tempfile.TemporaryDirectory(prefix="portfolio-reliability-")
db_module.DB_PATH = Path(_TMP.name) / "stock_history.db"
db_module.initialize_schema()

import portfolio_healthcheck  # noqa: E402
from portfolio_core import dividend_sources, hydration, us_live_quotes  # noqa: E402
from portfolio_core.collect_common import DAILY_PRICE_SCOPE_CATEGORIES, PRICE_SCOPE_CATEGORIES, run_scopes  # noqa: E402
from portfolio_core.db import connect  # noqa: E402
from portfolio_core.price_store import update_collector_run  # noqa: E402
from portfolio_core.queries import load_collection_diagnostics  # noqa: E402


def _iso_hours_ago(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


class ScopedCollectorRunTests(unittest.TestCase):
    def setUp(self):
        with connect() as conn:
            conn.execute("DELETE FROM collector_runs")
            conn.execute("DELETE FROM tickers")
            conn.commit()

    def test_scope_mapping(self):
        self.assertEqual(run_scopes(["fx", "overseas", "index"], PRICE_SCOPE_CATEGORIES), ["overseas"])
        self.assertEqual(run_scopes(["kr"], PRICE_SCOPE_CATEGORIES), ["kr"])
        self.assertEqual(run_scopes(["crypto"], PRICE_SCOPE_CATEGORIES), ["crypto"])
        self.assertEqual(run_scopes(["fx", "crypto", "overseas", "kr", "index"], PRICE_SCOPE_CATEGORIES), ["overseas", "kr", "crypto"])
        self.assertEqual(run_scopes(["fx", "crypto", "overseas", "index"], DAILY_PRICE_SCOPE_CATEGORIES), ["overseas"])
        self.assertEqual(run_scopes(["kr"], DAILY_PRICE_SCOPE_CATEGORIES), ["kr"])

    def test_fresh_crypto_does_not_mask_stale_overseas_or_kr(self):
        with connect() as conn:
            conn.executemany(
                "INSERT INTO collector_runs (name, updated_at, item_count, meta_json) VALUES (?, ?, ?, ?)",
                [
                    ("price", _iso_hours_ago(0.1), 5, json.dumps({"categories": ["crypto"], "errors": 0})),
                    ("price:crypto", _iso_hours_ago(0.1), 5, json.dumps({"categories": ["crypto"], "errors": 0})),
                    ("price:overseas", _iso_hours_ago(60), 545, json.dumps({"categories": ["fx", "overseas", "index"], "errors": 0})),
                    ("price:kr", _iso_hours_ago(2), 129, json.dumps({"categories": ["kr"], "errors": 0})),
                    ("price-daily", _iso_hours_ago(2), 545, json.dumps({"stage_errors": []})),
                    ("price-daily:overseas", _iso_hours_ago(2), 545, json.dumps({"stage_errors": []})),
                    ("price-daily:kr", _iso_hours_ago(2), 129, json.dumps({"stage_errors": ["technicals"]})),
                ],
            )
            conn.commit()
            diag = load_collection_diagnostics(conn)
        self.assertEqual(diag["price_runs"]["crypto"]["item_count"], 5)
        self.assertEqual(diag["price_runs"]["overseas"]["item_count"], 545)
        problems = portfolio_healthcheck.check()
        self.assertTrue(any("가격 수집(해외) 중단 의심" in p for p in problems), problems)
        self.assertTrue(any("가격 일배치(한국) 단계 오류" in p for p in problems), problems)
        self.assertFalse(any("가격 수집(한국)" in p for p in problems), problems)
        self.assertFalse(any("가격 수집(코인)" in p for p in problems), problems)

    def test_legacy_only_collector_runs_still_passes_when_fresh(self):
        update_collector_run("price", 5, {"categories": ["crypto"], "errors": 0})
        update_collector_run("price-daily", 500, {"stage_errors": []})
        self.assertEqual(portfolio_healthcheck.check(), [])


class KindCacheGuardTests(unittest.TestCase):
    def setUp(self):
        dividend_sources._kind_doc_cache.clear()

    def tearDown(self):
        dividend_sources._kind_doc_cache.clear()

    def test_failed_kind_fetch_is_not_cached_and_retries(self):
        acptno = "20261129000001"
        doc_no = "20261129000002"
        html_doc = (
            "<table><tr><td>KR7069500007</td><td>KODEX 200</td>"
            "<td>2026/11/28</td><td>2026/12/02</td><td>100</td></tr></table>"
        ).encode("utf-8")

        class FakeResp:
            def __init__(self, body: bytes):
                self._body = body

            def read(self):
                return self._body

        attempts = {"count": 0}

        class FakeOpener:
            def open(self, url, timeout=15):
                if isinstance(url, str) and "method=search" in url:
                    attempts["count"] += 1
                    if attempts["count"] == 1:
                        raise OSError("temporary network drop")
                    return FakeResp(f"doc={doc_no}".encode("utf-8"))
                return FakeResp(html_doc)

        with mock.patch.object(dividend_sources, "_kind_opener", return_value=FakeOpener()), \
             mock.patch.object(dividend_sources, "_kind_form_post", return_value="setPath('a','/doc.htm')"):
            first = dividend_sources._kind_document_rows(acptno)
            self.assertEqual(first, [])
            self.assertNotIn(acptno, dividend_sources._kind_doc_cache)

            second = dividend_sources._kind_document_rows(acptno)
            self.assertEqual(len(second), 1)
            self.assertEqual(second[0]["isin"], "KR7069500007")
            self.assertIn(acptno, dividend_sources._kind_doc_cache)

            third = dividend_sources._kind_document_rows(acptno)
            self.assertEqual(third, second)
            self.assertEqual(attempts["count"], 2)


class HydrationOrderTests(unittest.TestCase):
    def test_splits_and_dividends_run_before_technicals_and_fundamentals(self):
        order: list[str] = []
        div_calls: list[tuple[list[str], bool]] = []

        def fake_splits(tickers, force=False):
            order.append("splits")
            return {tickers[0]: 1}

        def fake_dividends(tickers, *, use_feed=True):
            order.append("dividends")
            div_calls.append((list(tickers), use_feed))

        def fake_history(category, ticker, period="10y"):
            order.append("history")
            return [{"date": "2026-11-28", "close": 100.0}]

        def fake_save(ticker, rows, source):
            order.append("save_prices")
            return len(rows)

        def fake_technicals(tickers):
            order.append("technicals")
            return 1

        def fake_fundamentals(conn, tickers):
            order.append("fundamentals")
            return {}

        def fake_growth(tickers):
            order.append("dividend_growth")
            return 1

        with mock.patch.object(hydration, "refresh_stock_splits", side_effect=fake_splits), \
             mock.patch.object(hydration, "refresh_dividend_events", side_effect=fake_dividends), \
             mock.patch.object(hydration, "fetch_history_rows", side_effect=fake_history), \
             mock.patch.object(hydration, "save_daily_prices", side_effect=fake_save), \
             mock.patch.object(hydration, "refresh_technical_stats_cache", side_effect=fake_technicals), \
             mock.patch.object(hydration, "fetch_fundamentals", side_effect=fake_fundamentals), \
             mock.patch.object(hydration, "refresh_dividend_growth_cache", side_effect=fake_growth), \
             mock.patch.object(hydration, "fetch_yahoo_earnings_date", return_value=None), \
             mock.patch.object(hydration, "update_earnings_dates", return_value=1), \
             mock.patch.object(hydration, "cache_logo", return_value=None):
            res = hydration.hydrate_ticker("NVDA")

        self.assertEqual(
            order,
            ["splits", "dividends", "history", "save_prices", "technicals", "fundamentals", "dividend_growth"],
        )
        self.assertEqual(div_calls, [(["NVDA"], False)])
        self.assertTrue(res["dividends"])
        self.assertEqual(res["dividend_growth"], 1)
        self.assertEqual(res["stock_splits"], 1)
        self.assertEqual(res["history_rows"], 1)

    def test_daily_backfill_fetches_dividends_before_history(self):
        import collect_prices
        order: list[str] = []
        with mock.patch.object(collect_prices, "load_watch", return_value={"kr": ["458260.KS"]}), \
             mock.patch.object(collect_prices, "history_backfill_status", return_value={}), \
             mock.patch.object(collect_prices, "save_daily_prices", return_value=1), \
             mock.patch.object(hydration, "refresh_dividend_events", side_effect=lambda *a, **k: order.append("dividends")), \
             mock.patch.object(hydration, "fetch_history_rows",
                               side_effect=lambda *a, **k: order.append("history") or [{"date": "2026-12-14", "close": 1.0}]):
            saved, backfilled = collect_prices.backfill_new_tickers(["kr"], None)
        self.assertEqual(order, ["dividends", "history"])
        self.assertEqual((saved, backfilled), (1, ["458260.KS"]))

    def test_non_equity_categories_skip_dividend_hydration(self):
        with mock.patch.object(hydration, "refresh_stock_splits", return_value={}), \
             mock.patch.object(hydration, "refresh_dividend_events") as mock_div, \
             mock.patch.object(hydration, "refresh_dividend_growth_cache") as mock_growth, \
             mock.patch.object(hydration, "fetch_history_rows", return_value=[]), \
             mock.patch.object(hydration, "fetch_fundamentals", return_value={}), \
             mock.patch.object(hydration, "update_earnings_dates", return_value=1), \
             mock.patch.object(hydration, "cache_logo", return_value=None):
            res = hydration.hydrate_ticker("BTC")

        mock_div.assert_not_called()
        mock_growth.assert_not_called()
        self.assertFalse(res["dividends"])


class YahooQuoteBatchChunkingTests(unittest.TestCase):
    def test_splits_large_symbol_list_and_deduplicates(self):
        calls: list[list[str]] = []

        def fake_chunk(symbols, fields):
            calls.append(list(symbols))
            return {s.upper(): {"symbol": s.upper(), "regularMarketPrice": 10.0} for s in symbols}

        symbols = [f"T{i:03d}" for i in range(250)] + ["T000", "T001"]
        with mock.patch.object(us_live_quotes, "_yahoo_quote_chunk", side_effect=fake_chunk):
            result = us_live_quotes.yahoo_quote_batch(symbols)

        self.assertEqual([len(c) for c in calls], [120, 120, 10])
        self.assertEqual(len(result), 250)


if __name__ == "__main__":
    unittest.main()
