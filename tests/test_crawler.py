import unittest
from unittest.mock import Mock, MagicMock
from bs4 import BeautifulSoup
from app.crawler import DirectoryCrawler

class ScanTests(unittest.TestCase):
    def test_no_head_and_live_counts(self):
        client = Mock()
        def request(method, url, **kwargs):
            self.assertEqual(method, "GET")
            response = MagicMock()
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
        self.assertEqual(counts[-1], (2, 2, 0, 0, 2))
        self.assertTrue(all(f["size"] is None for f in files))
        self.assertEqual(client.request.call_count, 2)

    def test_apache_sizes(self):
        for html, expected in [
            ('<pre><a href="a.gz">a.gz</a>  2026-01-01 12:30  1.5M  </pre>', 1572864),
            ('<table><tr><td><a href="a">a</a></td><td class="indexcolsize">42K</td></tr></table>', 43008),
            ('<pre><a href="a">a</a>  2026-01-01 12:30  0 </pre>', 0),
            ('<pre><a href="a">a</a>  2026-01-01 12:30  - </pre>', None),
        ]:
            with self.subTest(html=html):
                self.assertEqual(DirectoryCrawler._listing_size(BeautifulSoup(html, "html.parser").a), expected)
