from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from threading import Lock
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from app.crawler import CrawlCancelled, DirectoryCrawler
from app.downloader import DownloadCancelled, FileDownloader
from app.models import DownloadTask
from app.tls import TLSClient
import requests


class DownloadManagerWorker(QObject):
    item_progress = Signal(int, int)
    item_status = Signal(int, str)
    item_size = Signal(int, object)
    tasks_ready = Signal(list)
    stats = Signal(object)
    log = Signal(str)
    error = Signal(str)
    finished = Signal()

    def __init__(self, base_url: str, tasks: list[DownloadTask], save_dir: str, run_mode: str, verify: bool | str = True, download_workers: int = 4) -> None:
        super().__init__()
        self.base_url = base_url
        self.tasks = tasks
        self.save_root = Path(save_dir) if save_dir else Path(".")
        self.run_mode = run_mode
        self._cancelled = False
        self.verify = verify
        self.download_workers = max(1, min(8, int(download_workers)))
        self._lock = Lock()
        self._failures = 0
        client = TLSClient(base_url, verify)
        self.crawler = DirectoryCrawler(client=client)
        self.downloader = FileDownloader(client=client)
        self._downloaded_bytes = 0
        self._start_time = 0.0
        self._last_emit = 0.0
        self._scan_counts = (0, 0, 0)
        self._scan_bytes = 0
        self._scan_unknown = 0
        self._completed_files = 0
        self._scanning = False
        self.client = client

    def cancel(self) -> None:
        self._cancelled = True

    def _should_cancel(self) -> bool:
        return self._cancelled

    def _emit_stats(self, phase: str, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_emit < 0.2:
            return
        self._last_emit = now
        total_known = sum(task.size or 0 for task in self.tasks)
        unknown_count = sum(1 for task in self.tasks if task.size is None)
        elapsed = max(0.0, now - self._start_time) if self._start_time else 0.0
        speed = (self._downloaded_bytes / elapsed) if elapsed > 0 else 0.0
        if self._scanning:
            total_known, unknown_count = self._scan_bytes, self._scan_unknown
        count = self._scan_counts[0] if self._scanning else len(self.tasks)
        known_count = count - unknown_count
        estimated_total = total_known + int(total_known / known_count * unknown_count) if known_count else None
        eta = None
        if phase == "下载中" and self._completed_files > 0:
            eta = max(1, int(elapsed / self._completed_files * (count - self._completed_files))) if count > self._completed_files else 0
        elif phase == "下载中" and speed > 0 and estimated_total is not None:
            eta = max(1, int(max(0, estimated_total - self._downloaded_bytes) / speed))
        elif phase == "已完成":
            eta = 0

        self.stats.emit(
            {
                "phase": phase,
                "file_count": self._scan_counts[0] if self._scanning else len(self.tasks),
                "scanned_dirs": self._scan_counts[1],
                "pending_dirs": self._scan_counts[2],
                "completed_files": self._completed_files,
                "scanning": self._scanning,
                "known_total_bytes": total_known,
                "unknown_files": unknown_count,
                "estimated_total_bytes": estimated_total,
                "size_estimated": self._scanning or any(not t.size_confirmed for t in self.tasks),
                "downloaded_bytes": self._downloaded_bytes,
                "speed_bps": speed,
                "elapsed_seconds": int(elapsed),
                "eta_seconds": eta,
            }
        )

    def _scan_progress(self, files, completed, pending, known_bytes, unknown):
        self._scan_counts = (files, completed, pending)
        self._scan_bytes, self._scan_unknown = known_bytes, unknown
        self._emit_stats("扫描中")

    def _on_chunk(self, chunk_len: int) -> None:
        with self._lock:
            self._downloaded_bytes += chunk_len

    @staticmethod
    def _retryable(exc):
        if isinstance(exc, requests.exceptions.HTTPError):
            code = exc.response.status_code if exc.response is not None else None
            return code in (408, 429, 500, 502, 503, 504)
        return isinstance(exc, (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                                requests.exceptions.ChunkedEncodingError))

    def _download_one(self, task):
        return self.downloader.download(
            task=task, root_dir=self.save_root,
            should_cancel=self._should_cancel,
            progress_callback=self.item_progress.emit,
            size_callback=self.item_size.emit,
            bytes_callback=self._on_chunk,
            log_callback=self.log.emit,
        )

    @Slot()
    def run(self) -> None:
        self._start_time = time.time()
        phase = "待命"
        self.log.emit("SSL: " + ("警告：本次任务跳过证书验证" if self.verify is False else "证书验证已开启"))
        try:
            if self.run_mode in ("scan_only", "scan_then_download"):
                phase = "扫描中"
                self._scanning = True
                self._emit_stats("扫描中", force=True)
                result = self.crawler.crawl(self.base_url, self._should_cancel, self.log.emit, self._scan_progress)
                self.tasks = [
                    DownloadTask(index=i + 1, relative_path=item["relative_path"], file_url=item["url"], size=item.get("size"))
                    for i, item in enumerate(result)
                ]
                self._scanning = False
                self.tasks_ready.emit(self.tasks)
                self._emit_stats("扫描中", force=True)

            if self._should_cancel():
                self.log.emit("任务已取消: 用户在扫描阶段取消")
                self._emit_stats("已取消", force=True)
                return

            if self.run_mode in ("download_only", "scan_then_download"):
                phase = "下载中"
                self._start_time = time.time()
                self._emit_stats("下载中", force=True)
                self.log.emit(f"并发下载线程数: {self.download_workers}")
                with ThreadPoolExecutor(max_workers=self.download_workers) as pool:
                    queue = deque((task, 0) for task in self.tasks)
                    pending = {}
                    delayed = []
                    succeeded = skipped = 0

                    def schedule():
                        while queue and len(pending) < self.download_workers and not self._should_cancel():
                            task, attempts = queue.popleft()
                            self.item_status.emit(task.index, "下载中" if attempts == 0 else f"重试中 ({attempts}/3)")
                            pending[pool.submit(self._download_one, task)] = (task, attempts)

                    schedule()
                    while pending or queue or delayed:
                        if self._should_cancel():
                            queue.clear()
                            delayed.clear()
                        now = time.monotonic()
                        ready = [entry for entry in delayed if entry[0] <= now]
                        delayed = [entry for entry in delayed if entry[0] > now]
                        for _, task, attempts in ready:
                            queue.append((task, attempts))
                        schedule()
                        if not pending:
                            if delayed and not self._should_cancel():
                                time.sleep(min(0.2, max(0, min(x[0] for x in delayed) - time.monotonic())))
                            continue
                        done, _ = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                        for future in done:
                            task, attempts = pending.pop(future)
                            try:
                                status, _ = future.result()
                            except DownloadCancelled:
                                status = "已取消"
                            except Exception as exc:
                                if not self._should_cancel() and attempts < 3 and self._retryable(exc):
                                    next_attempt = attempts + 1
                                    delay = 2 ** next_attempt
                                    self.log.emit(f"下载异常 {task.relative_path}: {exc}; {delay} 秒后重试 ({next_attempt}/3)")
                                    self.item_status.emit(task.index, f"等待重试 ({next_attempt}/3)")
                                    delayed.append((time.monotonic() + delay, task, next_attempt))
                                    continue
                                status = "失败"
                                self._failures += 1
                                self.log.emit(f"下载失败 {task.relative_path}: {exc}")
                            self._completed_files += 1
                            self.item_status.emit(task.index, status)
                            if status == "已完成":
                                succeeded += 1
                            elif status == "已跳过":
                                skipped += 1
                        self._emit_stats("下载中", force=bool(done))
                    self.log.emit(f"下载汇总: 成功 {succeeded}，跳过 {skipped}，失败 {self._failures}")
                    if self._should_cancel():
                        self._emit_stats("已取消", force=True)
                        return
                if self._failures:
                    self.error.emit(f"{self._failures} 个文件下载失败，请查看日志")
                    self._emit_stats("部分失败", force=True)
                    return
            self._emit_stats("扫描完成" if self.run_mode == "scan_only" else "已完成", force=True)
        except CrawlCancelled as exc:
            self.log.emit(str(exc))
            self._emit_stats("已取消", force=True)
        except DownloadCancelled as exc:
            self.log.emit(str(exc))
            self._emit_stats("已取消", force=True)
        except requests.exceptions.SSLError as exc:
            self.error.emit(f"SSL 校验失败: {exc}\n请检查服务器证书链或选择可信 CA 证书；不会自动关闭校验。")
            self._emit_stats("失败", force=True)
        except Exception as exc:  # noqa: BLE001
            self.error.emit(f"{phase}失败: {exc}")
            self._emit_stats("失败", force=True)
        finally:
            self.client.close()
            self.finished.emit()
