"""배치 실행 기록(collector_runs)과 단계 오류 처리. --ticker 수동 실행은 배치 상태를 덮지 않는다
(2026-12-01: 3종목 수동 일배치가 'price-daily:kr'을 0건으로 덮어 08:45 점검이 거짓 경보)."""
import contextlib
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collect_prices
import collect_quotes
from portfolio_core import collect_common


@contextlib.contextmanager
def lock(_name):
    yield True


def item(ticker):
    return SimpleNamespace(ticker=ticker, recent=[], source="t", price=1.0, currency="USD")


def run_main(module, argv, **patches):
    """main()을 돌리고 (종료 코드, {기록 이름: (건수, meta)}, 출력)을 돌려준다."""
    records: dict[str, tuple[int, dict | None]] = {}

    def record(name, count, meta=None):
        records[name] = (count, meta)

    out = io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(sys, "argv", ["x.py", *argv]))
        stack.enter_context(mock.patch.object(module, "collector_lock", lock))
        stack.enter_context(mock.patch.object(module, "initialize_schema"))
        stack.enter_context(mock.patch.object(module, "update_collector_run", record))
        stack.enter_context(mock.patch.object(collect_common, "update_collector_run", record))
        for name, value in patches.items():
            stack.enter_context(mock.patch.object(module, name, value))
        stack.enter_context(contextlib.redirect_stdout(out))
        code = module.main()
    return code, records, out.getvalue()


class QuoteTickerRunTests(unittest.TestCase):
    def run_quotes(self, argv):
        return run_main(
            collect_quotes, argv,
            collect_snapshots=lambda _c, _t: ([item("AAA"), item("BTC")], []),
            save_daily_prices=lambda *_a: 1,
            collector_run_due=lambda *_a: False,
        )[1]

    def test_batch_run_records_each_market(self):
        records = self.run_quotes(["--category", "overseas,crypto"])
        self.assertEqual({name: count for name, (count, _) in records.items()},
                         {"price": 2, "price:overseas": 1, "price:crypto": 1})

    def test_ticker_run_does_not_record(self):
        self.assertEqual(self.run_quotes(["--category", "overseas", "--ticker", "AAA"]), {})


class DailyRunTests(unittest.TestCase):
    def run_daily(self, argv, **overrides):
        patches = dict(
            collect_prices=lambda *_a: ([item("AAA"), item("BBB")], ["CCC"]),
            save_daily_prices=lambda *_a: 3,
            backfill_new_tickers=lambda *_a: (0, []),
            collect_stock_splits=lambda *_a: 0,
            refresh_technical_stats_cache=lambda _t: 2,
            collect_fundamentals=lambda *_a: 0,
            collect_earnings_dates=lambda *_a: ([], []),
            update_earnings_dates=lambda _e: 0,
            collect_dividend_events=lambda *_a: 5,
            rebuild_account_snapshots=lambda: {1: 10},
        )
        return run_main(collect_prices, argv, **{**patches, **overrides})

    def test_batch_records_and_ticker_run_does_not(self):
        code, records, _ = self.run_daily(["--category", "overseas"])
        self.assertEqual(code, 0)
        meta = {"categories": ["overseas"], "fetch_errors": 1, "stage_errors": []}
        self.assertEqual(records, {"price-daily": (2, meta), "price-daily:overseas": (2, meta)})
        self.assertEqual(self.run_daily(["--category", "overseas", "--ticker", "AAA"])[1], {})
        self.assertEqual(self.run_daily(["--dividends-only", "--ticker", "AAA"])[1], {})

    def test_failed_stage_is_recorded_and_later_stages_still_run(self):
        def save(ticker, *_a):
            if ticker == "BBB":
                raise ValueError("bad row")
            return 3

        rebuilt = []
        code, records, out = self.run_daily(
            ["--category", "overseas"],
            save_daily_prices=save,
            refresh_technical_stats_cache=mock.Mock(side_effect=RuntimeError("boom")),
            rebuild_account_snapshots=lambda: rebuilt.append(1) or {1: 10},
        )
        self.assertEqual((code, rebuilt), (1, [1]))
        self.assertEqual(records["price-daily:overseas"][0], 1)   # 저장된 종목만 센다
        self.assertEqual(records["price-daily"][1]["stage_errors"], ["save:BBB", "technicals"])
        self.assertIn("Stage failed: technicals: RuntimeError: boom", out)

    def test_dividends_only_records_elapsed_time(self):
        with mock.patch.object(collect_prices.time, "monotonic", side_effect=[100.0, 1300.4]):
            code, records, _ = self.run_daily(
                ["--dividends-only"], collect_stock_splits=mock.Mock(side_effect=OSError("down")))
        self.assertEqual(code, 1)
        self.assertEqual(records, {"dividends": (5, {
            "split_count": 0, "stage_errors": ["splits"], "elapsed_seconds": 1200})})


if __name__ == "__main__":
    unittest.main()
