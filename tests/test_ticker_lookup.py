"""한국 종목 조회(2026-11-09): 네이버 상세 API가 404·네트워크 오류를 내도 예외를 올리지 않고 KRX 상장목록으로 넘어간다."""
import unittest
import urllib.error
from unittest import mock

from portfolio_core import ticker_lookup


class TickerRegionTests(unittest.TestCase):
    def test_asia_exchange_suffixes(self):
        """홍콩·대만·중국 접미사는 US가 아니라 각 지역(2026-11-29 사용자 지시)."""
        for ticker, region in (("0388.HK", "HK"), ("2330.TW", "TW"), ("6488.TWO", "TW"),
                               ("688981.SS", "CN"), ("300750.SZ", "CN"), ("7203.T", "JP"),
                               ("SAN.PA", "EU"), ("RR.L", "EU"), ("RACE.MI", "EU"), ("ITX.MC", "EU"),
                               ("VOLV-B.ST", "EU"), ("EQNR.OL", "EU"), ("UBSG.SW", "EU"), ("NVDA", "US")):
            self.assertEqual(ticker_lookup.ticker_region(ticker, "overseas"), region, ticker)
        self.assertEqual(ticker_lookup.ticker_region("005930.KS", "kr"), "KR")


class KoreanLookupFallbackTests(unittest.TestCase):
    def test_naver_http_error_returns_none(self):
        error = urllib.error.HTTPError("https://stock.naver.com/x", 404, "Not Found", {}, None)
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", side_effect=error):
            self.assertIsNone(ticker_lookup.lookup_korean_ticker("0183J0.KS"))

    def test_lookup_ticker_falls_back_to_krx_listing(self):
        krx = {"ticker": "0183J0.KS", "name": "TIGER 미국우주테크", "currency": "KRW", "category": "kr", "region": "KR"}
        with mock.patch.object(ticker_lookup.urllib.request, "urlopen", side_effect=OSError("down")), \
             mock.patch.object(ticker_lookup, "lookup_krx_listing", return_value=krx), \
             mock.patch.object(ticker_lookup, "connect") as connect:
            connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
            self.assertEqual(ticker_lookup.lookup_ticker("0183J0.KS")["name"], "TIGER 미국우주테크")


if __name__ == "__main__":
    unittest.main()
