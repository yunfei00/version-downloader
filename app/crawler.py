from __future__ import annotations

from collections import deque
import re
from bs4 import NavigableString
from urllib.parse import parse_qs, unquote, urldefrag, urljoin, urlparse

from app.tls import TLSClient
from bs4 import BeautifulSoup


class CrawlCancelled(Exception):
    pass


class DirectoryCrawler:
    def __init__(self, timeout: tuple[int, int] = (8, 20), client: TLSClient | None = None) -> None:
        self.timeout = timeout
        self.client = client or TLSClient()

    def crawl(self, base_url, should_cancel, log_callback, progress_callback=lambda *args: None):
        from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
        normalized = base_url if base_url.endswith("/") else f"{base_url}/"
        root = urlparse(normalized)
        queue = deque([normalized])
        seen_dirs = {normalized}
        seen_files = set()
        files = []
        completed = 0

        def scan(url):
            with self.client.request("GET", url, timeout=self.timeout) as response:
                response.raise_for_status()
                if not any(t in response.headers.get("Content-Type", "") for t in ("text/html", "application/xhtml")):
                    return []
                return [(link["href"].strip(), response.url, self._listing_size(link)) for link in BeautifulSoup(response.text, "html.parser").find_all("a", href=True)]

        with ThreadPoolExecutor(max_workers=4) as pool:
            pending = {}
            while queue or pending:
                if should_cancel():
                    for future in pending:
                        future.cancel()
                    raise CrawlCancelled("扫描已取消")
                while queue and len(pending) < 4:
                    url = queue.popleft()
                    log_callback(f"扫描目录: {url}")
                    pending[pool.submit(scan, url)] = url
                done, _ = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    pending.pop(future)
                    for href, current_url, size in future.result():
                        if should_cancel():
                            raise CrawlCancelled("扫描已取消")
                        if not href or href == "#" or self._should_skip_href(href):
                            continue
                        absolute = self._normalize_url(urljoin(current_url, href))
                        parsed = urlparse(absolute)
                        if parsed.scheme != root.scheme or parsed.netloc != root.netloc or not parsed.path.startswith(root.path):
                            continue
                        rel_path = unquote(parsed.path[len(root.path):]).lstrip("/")
                        if not rel_path:
                            continue
                        if parsed.path.endswith("/"):
                            if absolute not in seen_dirs:
                                seen_dirs.add(absolute)
                                queue.append(absolute)
                        elif absolute not in seen_files:
                            seen_files.add(absolute)
                            files.append({"relative_path": rel_path, "url": absolute, "size": size})
                    completed += 1
                progress_callback(len(files), completed, len(queue) + len(pending), sum(f['size'] or 0 for f in files), sum(f['size'] is None for f in files))
        files.sort(key=lambda item: item["relative_path"])
        return files

    @staticmethod
    def _normalize_url(url: str) -> str:
        clean, _ = urldefrag(url)
        return clean

    @staticmethod
    def _should_skip_href(href: str) -> bool:
        lower = href.lower()
        if lower.startswith(("javascript:", "mailto:")):
            return True
        if href in ("../", ".."):
            return True
        if href.startswith("?"):
            query = parse_qs(href.lstrip("?"), keep_blank_values=True)
            if "c" in query and "o" in query:
                return True
        if any(token in href for token in ("?C=N", "?C=M", "?C=S", "?C=D")):
            return True
        return False


    @staticmethod
    def _listing_size(link):
        # Apache autoindex table or preformatted listing; never parse filename digits.
        row = link.find_parent("tr")
        value = ""
        if row:
            cell = row.select_one("td.indexcolsize")
            if cell is None:
                cells = row.find_all("td", recursive=False)
                if len(cells) >= 4:
                    cell = cells[3]
            if cell is not None:
                value = cell.get_text(strip=True)
        elif link.find_parent("pre"):
            tail = ""
            for sibling in link.next_siblings:
                if not isinstance(sibling, NavigableString):
                    break
                tail += str(sibling).split("\n", 1)[0]
                if "\n" in str(sibling):
                    break
            match = re.search(r"\d{2}:\d{2}\s+([\d.]+\s*[KMGTPE]?[B]?|-)\s*(?:$|\s)", tail, re.I)
            if match:
                value = match.group(1)
        match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([KMGTPE]?)B?", value, re.I)
        if not match:
            return None
        unit = match.group(2).upper()
        return int(float(match.group(1)) * 1024 ** (" KMGTPE".index(unit) if unit else 0))
