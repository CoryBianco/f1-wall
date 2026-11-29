"""A small client for OpenF1's free history (https://openf1.org). No key needed, except while a session is live."""
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.openf1.org/v1"


def ssl_context():
    """Mozilla's certificate list (certifi) when installed.

    OpenF1's certificate comes from Let's Encrypt's newer chain, whose root (ISRG Root X2) is missing from
    some Windows certificate stores; Python then finds only an expired path and refuses to connect.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


SSL = ssl_context()
MIN_GAP = 2.1  # seconds between requests: the free tier allows 30 a minute
FILTERS = (("__gte", ">="), ("__lte", "<="), ("__gt", ">"), ("__lt", "<"))


class Locked(Exception):
    """OpenF1 refuses every request without a paid key while a session is live."""


class OpenF1:
    def __init__(self, gap=MIN_GAP):
        self.gap = gap
        self._last = 0.0

    def url(self, endpoint, **params):
        parts = []
        for key, value in params.items():
            if value is None:
                continue
            op = "="
            for suffix, symbol in FILTERS:  # date__gte=... becomes date>=..., OpenF1's range syntax
                if key.endswith(suffix):
                    key, op = key[: -len(suffix)], symbol
                    break
            parts.append(f"{key}{op}{urllib.parse.quote(str(value), safe=':-.T')}")
        return f"{API}/{endpoint}?{'&'.join(parts)}"

    def get(self, endpoint, **params):
        url = self.url(endpoint, **params)
        for attempt in range(5):
            wait = self._last + self.gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            req = urllib.request.Request(url, headers={"User-Agent": "f1-wall"})
            try:
                with urllib.request.urlopen(req, timeout=180, context=SSL) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                body = e.read()[:300].decode(errors="replace")
                if e.code == 401:
                    raise Locked(body) from None
                if e.code == 404:  # OpenF1's answer to a query with no results
                    return []
                if e.code in (429, 500, 502, 503, 504) and attempt < 4:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"OpenF1 {endpoint}: HTTP {e.code} {body}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 4:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"OpenF1 {endpoint}: {e}") from None
        return []
