from urllib.parse import urlsplit, urljoin

import requests
import threading


def origin(url):
    p = urlsplit(url)
    return (p.scheme.lower(), p.hostname, p.port or (443 if p.scheme == "https" else 80))


class TLSClient:
    def __init__(self, base_url="", verify=True):
        self.base_url = base_url
        self.verify = verify
        self._local = threading.local()
        self._sessions = []
        self._lock = threading.Lock()

    def _session(self):
        if not hasattr(self._local, 'session'):
            self._local.session = requests.Session()
            with self._lock:
                self._sessions.append(self._local.session)
        return self._local.session

    def close(self):
        for session in self._sessions:
            session.close()
        self._sessions.clear()

    def request(self, method, url, **kwargs):
        for _ in range(31):
            same = bool(self.base_url) and origin(url) == origin(self.base_url)
            if self.verify is not True and not same:
                raise requests.exceptions.SSLError("自定义 SSL 策略禁止跨服务器或协议访问")
            response = self._session().request(method, url, verify=self.verify, allow_redirects=False, **kwargs)
            if not response.is_redirect:
                return response
            target = urljoin(url, response.headers["Location"])
            response.close()
            url = target
        raise requests.exceptions.TooManyRedirects("重定向次数过多")
