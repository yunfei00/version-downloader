from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class DownloadTask:
    index: int
    relative_path: str
    file_url: str
    size: int | None = None
    status: str = "待下载"
    progress: int = 0

    def local_path(self, root_dir: Path) -> Path:
        root = root_dir.resolve()
        relative = Path(self.relative_path)
        if relative.is_absolute() or relative.drive or any(p == ".." or ":" in p for p in relative.parts):
            raise ValueError("不安全的下载路径")
        target = (root / relative).resolve()
        if target == root or not target.is_relative_to(root):
            raise ValueError("下载路径超出目标目录")
        return target
