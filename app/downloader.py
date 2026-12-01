from __future__ import annotations

from pathlib import Path
import requests

from app.tls import TLSClient

from app.models import DownloadTask


class DownloadCancelled(Exception):
    pass


class FileDownloader:
    def __init__(self, timeout: tuple[int, int] = (8, 30), chunk_size: int = 1024 * 128, client: TLSClient | None = None) -> None:
        self.timeout = timeout
        self.client = client or TLSClient()
        self.chunk_size = chunk_size

    def download(
        self,
        task: DownloadTask,
        root_dir: Path,
        should_cancel,
        progress_callback,
        size_callback,
        bytes_callback,
        log_callback,
    ) -> tuple[str, int]:
        if should_cancel():
            raise DownloadCancelled("下载已取消")

        final_path = task.local_path(root_dir)
        final_path.parent.mkdir(parents=True, exist_ok=True)

        if final_path.exists() and not task.size_confirmed:
            try:
                with self.client.request("HEAD", task.file_url, timeout=self.timeout) as response:
                    length = response.headers.get("Content-Length")
                    if response.ok and length and length.isdigit():
                        task.size = int(length)
                        task.size_confirmed = True
                        size_callback(task.index, task.size)
            except requests.exceptions.RequestException as exc:
                log_callback(f"HEAD 大小检查失败，尝试 GET: {task.relative_path}: {exc}")
        if final_path.exists() and task.size_confirmed and task.size is not None and final_path.stat().st_size == task.size:
            progress_callback(task.index, 100)
            bytes_callback(task.size)
            log_callback(f"跳过(大小一致): {task.relative_path}")
            return "已跳过", task.size

        temp_path = final_path.with_suffix(final_path.suffix + ".part")
        if temp_path.exists():
            temp_path.unlink()

        log_callback(f"下载: {task.file_url}")
        downloaded = 0
        try:
            with self.client.request("GET", task.file_url, stream=True, timeout=self.timeout) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length", "0") or 0)
                if total > 0:
                    task.size = total
                    task.size_confirmed = True
                    size_callback(task.index, task.size)

                with temp_path.open("wb") as file_handle:
                    for chunk in response.iter_content(chunk_size=self.chunk_size):
                        if should_cancel():
                            raise DownloadCancelled("下载已取消")
                        if not chunk:
                            continue
                        file_handle.write(chunk)
                        chunk_len = len(chunk)
                        downloaded += chunk_len
                        bytes_callback(chunk_len)
                        if total > 0:
                            progress = int(downloaded * 100 / total)
                            progress_callback(task.index, min(100, progress))
        except Exception:
            if temp_path.exists():
                temp_path.unlink()
            raise

        if total > 0 and downloaded != total:
            temp_path.unlink(missing_ok=True)
            raise requests.exceptions.ChunkedEncodingError(f"文件长度不匹配: {downloaded}/{total}")
        temp_path.replace(final_path)
        task.size = downloaded
        task.size_confirmed = True
        size_callback(task.index, downloaded)
        progress_callback(task.index, 100)
        return "已完成", downloaded
