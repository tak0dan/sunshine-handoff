"""Deterministic AUR RPC responses for subprocess tests; no loopback server needed."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

_real_urlopen = urllib.request.urlopen


class _Response:
    def __init__(self, body):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, size=-1):
        return self._body if size < 0 else self._body[:size]


def _urlopen(url, timeout=None, *args, **kwargs):
    target = url.full_url if isinstance(url, urllib.request.Request) else str(url)
    parsed = urllib.parse.urlsplit(target)
    if parsed.hostname != "aur.test":
        return _real_urlopen(url, timeout=timeout, *args, **kwargs)
    root = os.environ["FAKE_W"]
    if os.path.exists(os.path.join(root, "aur-offline")):
        raise urllib.error.URLError("fake AUR offline")
    if not parsed.path.startswith("/rpc/v5/"):
        raise urllib.error.URLError(f"unexpected fake AUR path: {parsed.path}")
    with open(os.path.join(root, "aur.json"), encoding="utf-8") as f:
        packages = json.load(f)
    if "/search/" in parsed.path:
        term = urllib.parse.unquote(parsed.path.rsplit("/", 1)[1])
        hits = [p for name, p in packages.items() if term in name]
    else:
        names = urllib.parse.parse_qs(parsed.query).get("arg[]", [])
        hits = [packages[name] for name in names if name in packages]
    body = json.dumps({"type": "multiinfo", "results": hits}).encode()
    return _Response(body)


urllib.request.urlopen = _urlopen
