"""--ticker 수동 실행은 배치 상태(collector_runs)를 덮지 않는다(2026-12-01: 3종목 수동 일배치가
'price-daily:kr'을 0건으로 덮어 08:45 점검이 거짓 경보)."""
import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collect_quotes

SRC = (Path(__file__).resolve().parents[1] / "collect_prices.py").read_text(encoding="utf-8")


@contextlib.contextmanager
def lock(_name):
    yield True


class QuoteTickerRunTests(unittest.TestCase):
    def run_main(self, argv):
        item = SimpleNamespace(ticker="AAA", recent=[], source="t", price=1.0, currency="USD")
        with mock.patch.object(sys, "argv", ["collect_quotes.py", *argv]), \
             mock.patch.object(collect_quotes, "collector_lock", lock), \
             mock.patch.object(collect_quotes, "initialize_schema"), \
             mock.patch.object(collect_quotes, "collect_snapshots", return_value=([item], [])), \
             mock.patch.object(collect_quotes, "save_daily_prices", return_value=1), \
             mock.patch.object(collect_quotes, "collector_run_due", return_value=False), \
             mock.patch.object(collect_quotes, "update_collector_run") as record:
            collect_quotes.main()
        return [call.args[0] for call in record.call_args_list]

    def test_batch_run_records(self):
        self.assertIn("price", self.run_main(["--category", "overseas"]))

    def test_ticker_run_does_not_record(self):
        self.assertEqual(self.run_main(["--category", "overseas", "--ticker", "AAA"]), [])


class DailyTickerRunTests(unittest.TestCase):
    def test_daily_records_guarded(self):
        self.assertIn('daily_scopes = [] if args.ticker else daily_price_run_scopes(categories)', SRC)
        self.assertIn('if not args.ticker:\n        update_collector_run("price-daily"', SRC)
        self.assertIn('if not args.ticker:   # 종목 지정 실행은', SRC)


if __name__ == "__main__":
    unittest.main()
