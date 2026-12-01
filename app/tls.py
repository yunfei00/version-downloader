from urllib.parse import urlsplit, urljoin

import requests


def origin(url):
    p = urlsplit(url)
    return (p.scheme.lower(), p.hostname, p.port or (443 if p.scheme == "https" else 80))


class TLSClient:
    def __init__(self, base_url="", verify=True):
        self.base_url = base_url
        self.verify = verify

    def request(self, method, url, **kwargs):
        for _ in range(31):
            same = bool(self.base_url) and origin(url) == origin(self.base_url)
            if self.verify is not True and not same:
                raise requests.exceptions.SSLError("自定义 SSL 策略禁止跨服务器或协议访问")
            response = requests.request(method, url, verify=self.verify, allow_redirects=False, **kwargs)
            if not response.is_redirect:
                return response
            target = urljoin(url, response.headers["Location"])
            response.close()
            url = target
        raise requests.exceptions.TooManyRedirects("重定向次数过多")
