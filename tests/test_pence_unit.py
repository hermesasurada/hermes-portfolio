"""런던 종목은 야후가 펜스(GBp)로 준다 — 파운드로 바꿔 저장한다(2026-12-27 사용자 결정, 그 전엔 100배로 보였다)."""
import datetime
import sys
import types
import unittest
from unittest import mock

from portfolio_core import collectors, dividend_sources, us_live_quotes
from portfolio_core.tickers import yahoo_price_divisor


class Frame:
    """_rows_from_frame·_fetch_yahoo_dividends가 쓰는 만큼만 흉내 낸 일봉 표."""

    empty = False

    def __init__(self, rows):
        self.rows = rows

    def __contains__(self, column):
        return column in self.rows[0]

    def tail(self, count):
        return Frame(self.rows[-count:])

    def iterrows(self):
        return ((datetime.date(2026, 12, 23 + i), row) for i, row in enumerate(self.rows))


def fake_yfinance(currency, info=None, frame=None):
    row = {"Open": 13852.0, "High": 13916.0, "Low": 13804.0, "Close": 13916.0, "Adj Close": 13916.0, "Volume": 285569}

    class Ticker:
        def __init__(self, symbol):
            self.history_metadata = {"currency": currency} if currency else {}
            self.info = info or {}

        def history(self, **_kwargs):
            return frame if info is not None else Frame([row])

    return mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(Ticker=Ticker)})


class DivisorTests(unittest.TestCase):
    def test_unit_comes_from_the_source_currency_not_the_suffix(self):
        self.assertEqual([yahoo_price_divisor("X.L", c) for c in ("GBp", "GBX", "GBP", "USD")], [100, 100, 1, 1])
        self.assertEqual(yahoo_price_divisor("NVDA", None), 1)
        with self.assertRaises(ValueError):
            yahoo_price_divisor("AZN.L", None)


class HistoryTests(unittest.TestCase):
    def test_daily_rows_are_in_pounds_and_volume_is_untouched(self):
        with fake_yfinance("GBp"):
            price = collectors.fetch_yahoo_price("AZN.L")
            history = collectors.fetch_history_rows("overseas", "AZN.L")
        self.assertAlmostEqual(price.price, 139.16)
        for row in (price.recent[-1], history[-1]):
            self.assertAlmostEqual(row["open"], 138.52)
            self.assertAlmostEqual(row["low"], 138.04)
            self.assertAlmostEqual(row["adj_close"], 139.16)
            self.assertEqual(row["volume"], 285569)

    def test_dollar_listing_in_london_keeps_its_price(self):
        with fake_yfinance("USD"):
            self.assertEqual(collectors.fetch_yahoo_price("CSPX.L").price, 13916.0)

    def test_unknown_unit_is_not_stored(self):
        with fake_yfinance(None), self.assertRaises(ValueError):
            collectors.fetch_history_rows("overseas", "AZN.L")

    def test_info_fallback_is_converted(self):
        with fake_yfinance("GBp", info={"currency": "GBp", "currentPrice": 537.0}):
            self.assertAlmostEqual(collectors.fetch_yahoo_price("TSCO.L").price, 5.37)

    def test_london_is_not_batched_because_the_batch_has_no_currency(self):
        self.assertIsNone(collectors.yahoo_batch_target("overseas", "AZN.L"))
        self.assertEqual(collectors.yahoo_batch_target("overseas", "NVDA"), ("NVDA", "NVDA", "USD"))


class LiveQuoteTests(unittest.TestCase):
    def test_quote_row_is_converted_once(self):
        row = {"symbol": "RR.L", "currency": "GBp", "regularMarketPrice": 1500.0, "regularMarketPreviousClose": 1494.4,
               "regularMarketDayLow": 1500.0, "regularMarketVolume": 10}
        out = us_live_quotes.in_major_unit("RR.L", row)
        self.assertEqual((out["regularMarketPrice"], out["regularMarketDayLow"], out["regularMarketVolume"]), (15.0, 15.0, 10))
        self.assertAlmostEqual(out["regularMarketPreviousClose"], 14.944)
        self.assertEqual(us_live_quotes.in_major_unit("RR.L", out), out)   # 이미 파운드면 다시 나누지 않는다

    def test_unknown_unit_becomes_a_missing_quote(self):
        with self.assertLogs(level="WARNING"):
            out = us_live_quotes.in_major_unit("RR.L", {"symbol": "RR.L", "regularMarketPrice": 1500.0})
        self.assertNotIn("regularMarketPrice", out)

    def test_other_rows_pass_through(self):
        row = {"symbol": "NVDA", "regularMarketPrice": 141.8}
        self.assertIs(us_live_quotes.in_major_unit("NVDA", row), row)


class DividendTests(unittest.TestCase):
    def test_dividends_are_converted(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("pandas 없음")
        frame = pd.DataFrame({"Close": [537.0, 537.0], "Dividends": [0.0, 5.05]},
                             index=pd.to_datetime(["2026-10-14", "2026-10-15"]))
        with fake_yfinance("GBp", info={}, frame=frame):
            events = dividend_sources._fetch_yahoo_dividends("TSCO.L")
        self.assertEqual([(e["ex_date"], e["currency"]) for e in events], [("2026-10-15", "GBP")])
        self.assertAlmostEqual(events[0]["amount"], 0.0505)


if __name__ == "__main__":
    unittest.main()
