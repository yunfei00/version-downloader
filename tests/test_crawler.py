import unittest
from unittest.mock import Mock
from app.crawler import DirectoryCrawler

class ScanTests(unittest.TestCase):
    def test_no_head_and_live_counts(self):
        client = Mock()
        def request(method, url, **kwargs):
            self.assertEqual(method, "GET")
            response = Mock()
            response.url = url
            response.headers = {"Content-Type": "text/html"}
            response.text = '<a href="child/">child</a><a href="a.gz">a</a>' if url.endswith("/root/") else '<a href="b.gz">b</a>'
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            return response
        client.request.side_effect = request
        counts = []
        files = DirectoryCrawler(client=client).crawl("https://example.com/root/", lambda: False, lambda x: None, lambda *x: counts.append(x))
        self.assertEqual([f["relative_path"] for f in files], ["a.gz", "child/b.gz"])
        self.assertEqual(counts[-1], (2, 2, 0))
        self.assertTrue(all(f["size"] is None for f in files))
        self.assertEqual(client.request.call_count, 2)
