"""Conditional cache for public GitHub release lists; never serve stale data on failure."""
import base64
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from threading import Event
from time import time
from urllib.error import HTTPError

URL = re.compile(r"https://api\.github\.com/repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases\?per_page=(?:5|10)")


class ReleaseQuotaDeferred(Exception):
    pass


def rate_limited(error):
    if not isinstance(error, HTTPError):
        return False
    headers = error.headers or {}
    return error.code == 429 or (error.code == 403 and (
        headers.get("X-RateLimit-Remaining") == "0" or
        headers.get("Retry-After") is not None or
        "rate limit" in str(error.reason).lower()))


def validator(value):
    return value if isinstance(value, str) and 0 < len(value) <= 1024 and all(32 <= ord(c) < 127 for c in value) else None


class ReleaseCache:
    def __init__(self, root, fetch, unique_object, max_bytes):
        self.root = Path(root)
        self.fetch = fetch
        self.unique_object = unique_object
        self.max_bytes = max_bytes
        self.exhausted = Event()

    def path(self, url):
        if not URL.fullmatch(url):
            raise ValueError("unsupported release cache URL")
        return self.root / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def parse(self, body):
        if len(body) > self.max_bytes:
            raise ValueError("release JSON too large")
        data = json.loads(body, object_pairs_hook=self.unique_object)
        if not isinstance(data, list):
            raise ValueError("invalid releases response")
        return data

    def entry(self, url):
        p = self.path(url)
        try:
            if self.root.is_symlink() or p.is_symlink():
                return None
            with p.open("rb") as f:
                raw = f.read(self.max_bytes * 2 + 4097)
            if len(raw) > self.max_bytes * 2 + 4096:
                return None
            e = json.loads(raw, object_pairs_hook=self.unique_object)
            if not isinstance(e, dict) or e.get("schema") != 1 or e.get("url") != url:
                return None
            ts = e.get("checked_at")
            if type(ts) is not int or not 0 <= ts <= time() + 60:
                return None
            body = base64.b64decode(e["body"], validate=True)
            if hashlib.sha256(body).hexdigest() != e.get("sha256"):
                return None
            data = self.parse(body)
            return e, body, data
        except (OSError, ValueError, TypeError, KeyError, UnicodeError):
            return None

    def priority(self, url):
        entry = self.entry(url)
        return (entry[0]["checked_at"] if entry else 0, url)

    def save(self, url, body, headers, checked_at):
        p = self.path(url)
        tmp = None
        try:
            if self.root.is_symlink():
                return False
            self.root.mkdir(parents=True, exist_ok=True)
            e = {"schema": 1, "url": url, "checked_at": checked_at,
                 "sha256": hashlib.sha256(body).hexdigest(),
                 "etag": validator(headers.get("ETag")),
                 "last_modified": validator(headers.get("Last-Modified")),
                 "body": base64.b64encode(body).decode("ascii")}
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.root, delete=False) as f:
                tmp = Path(f.name)
                json.dump(e, f, separators=(",", ":"))
            os.replace(tmp, p)
            return True
        except OSError:
            return False
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def read(self, url):
        self.path(url)
        if self.exhausted.is_set():
            raise ReleaseQuotaDeferred("release API rate limit reached in this audit; not queried")
        entry = self.entry(url)
        headers = {}
        if entry:
            for key, field in (("If-None-Match", "etag"), ("If-Modified-Since", "last_modified")):
                if validator(entry[0].get(field)):
                    headers[key] = entry[0][field]
        try:
            with self.fetch(url, headers=headers) as r:
                if r.getcode() != 200:
                    raise ValueError("unexpected release HTTP status")
                body = r.read(self.max_bytes + 1)
                data = self.parse(body)
                checked_at = int(time())
                saved = r.geturl() == url and self.save(url, body, r.headers, checked_at)
            return data, {"http_status": 200, "checked_at": checked_at, "body_sha256": hashlib.sha256(body).hexdigest(), "cache_saved": saved}
        except HTTPError as exc:
            if rate_limited(exc):
                self.exhausted.set()
            if exc.code != 304:
                raise
            try:
                if not entry or not headers or exc.geturl() != url:
                    raise ValueError("304 without matching validated cache entry") from exc
                e, body, data = entry
                checked_at = int(time())
                saved = self.save(url, body, {"ETag": e.get("etag"), "Last-Modified": e.get("last_modified")}, checked_at)
                return data, {"http_status": 304, "checked_at": checked_at, "body_sha256": e["sha256"], "cache_saved": saved}
            finally:
                exc.close()
