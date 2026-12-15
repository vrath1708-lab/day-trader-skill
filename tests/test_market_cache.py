import os
import tempfile
import unittest

import market_cache


class YahooCache(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.cache.cleanup()

    def test_reuses_nonempty_chart_responses(self):
        calls = []

        def fetch():
            calls.append(1)
            return '{"chart":{"result":[{"timestamp":[1]}]}}'

        first = market_cache.cached_get("https://example.test/chart?symbol=A", fetch, self.cache.name)
        second = market_cache.cached_get("https://example.test/chart?symbol=A", fetch, self.cache.name)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)

    def test_does_not_cache_empty_or_no_data_responses(self):
        calls = []

        def empty():
            calls.append(1)
            return ""

        with self.assertRaisesRegex(market_cache.CacheError, "empty response"):
            market_cache.cached_get("https://example.test/empty", empty, self.cache.name)

        def no_data():
            calls.append(1)
            return '{"chart":{"result":null,"error":{"description":"No data found"}}}'

        for _ in range(2):
            self.assertIn("No data found", market_cache.cached_get(
                "https://example.test/no-data", no_data, self.cache.name))
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(os.listdir(self.cache.name)), 0)


if __name__ == "__main__":
    unittest.main()
