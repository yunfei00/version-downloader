import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock
from app.models import DownloadTask
from app.workers import DownloadManagerWorker


class ParallelDownloadTests(unittest.TestCase):
    def test_multiple_files_run_concurrently(self):
        tasks = [DownloadTask(i, f"{i}.bin", f"https://example.com/{i}") for i in range(1, 9)]
        worker = DownloadManagerWorker("https://example.com/", tasks, tempfile.gettempdir(), "download_only", download_workers=4)
        active = [0, 0]
        from threading import Lock
        lock = Lock()
        def download(**kwargs):
            with lock:
                active[0] += 1
                active[1] = max(active[1], active[0])
            time.sleep(0.05)
            with lock:
                active[0] -= 1
            return "已完成", 1
        worker.downloader.download = Mock(side_effect=download)
        worker.run()
        self.assertEqual(worker._completed_files, 8)
        self.assertGreater(active[1], 1)
        self.assertLessEqual(active[1], 4)

    def test_invalid_concurrency_is_bounded(self):
        worker = DownloadManagerWorker("https://example.com/", [], "", "download_only", download_workers=100)
        self.assertEqual(worker.download_workers, 8)
        worker.client.close()
