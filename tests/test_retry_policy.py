import unittest
import requests
from app.workers import DownloadManagerWorker


class RetryPolicyTests(unittest.TestCase):
    def test_retry_transient(self):
        self.assertTrue(DownloadManagerWorker._retryable(requests.exceptions.Timeout()))
        self.assertTrue(DownloadManagerWorker._retryable(requests.exceptions.ConnectionError()))
        self.assertTrue(DownloadManagerWorker._retryable(requests.exceptions.ChunkedEncodingError()))
        for code in (408, 429, 500, 502, 503, 504):
            response = requests.Response()
            response.status_code = code
            self.assertTrue(DownloadManagerWorker._retryable(requests.exceptions.HTTPError(response=response)))

    def test_do_not_retry_permanent_errors(self):
        for code in (400, 401, 403, 404):
            response = requests.Response()
            response.status_code = code
            self.assertFalse(DownloadManagerWorker._retryable(requests.exceptions.HTTPError(response=response)))
        self.assertFalse(DownloadManagerWorker._retryable(ValueError("bad file")))
