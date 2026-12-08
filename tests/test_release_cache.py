import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError
from scripts.release_cache import ReleaseCache, ReleaseQuotaDeferred

URL = "https://api.github.com/repos/owner/project/releases?per_page=10"
OTHER = "https://api.github.com/repos/owner/other/releases?per_page=10"
BODY = b'[{"tag_name":"v1.0.0"}]'


def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k] = v
    return result


def response(body=BODY, url=URL):
    r = io.BytesIO(body)
    r.getcode = lambda: 200
    r.geturl = lambda: url
    r.headers = {"ETag": '"release1"', "Last-Modified": "Wed, 02 Dec 2026 00:00:00 GMT"}
    return r


def http(code, headers=None, url=URL):
    return HTTPError(url, code, "test", headers or {}, io.BytesIO())


class ReleaseCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fetch = Mock()
        self.cache = ReleaseCache(Path(self.tmp.name), self.fetch, unique, 4096)

    def seed(self):
        self.fetch.return_value = response()
        data, evidence = self.cache.read(URL)
        self.assertEqual(data, json.loads(BODY))
        self.assertEqual(evidence["http_status"], 200)
        self.assertTrue(evidence["cache_saved"])
        return evidence

    def test_conditional_roundtrip(self):
        first = self.seed()
        self.fetch.side_effect = http(304)
        data, evidence = self.cache.read(URL)
        self.assertEqual(data, json.loads(BODY))
        self.assertEqual(evidence["http_status"], 304)
        self.assertEqual(evidence["body_sha256"], first["body_sha256"])
        self.fetch.assert_called_with(URL, headers={"If-None-Match": '"release1"', "If-Modified-Since": "Wed, 02 Dec 2026 00:00:00 GMT"})

    def test_corrupt_cache_cannot_authorize_304(self):
        self.seed()
        p = self.cache.path(URL)
        record = json.loads(p.read_text())
        record["sha256"] = "0" * 64
        p.write_text(json.dumps(record))
        self.fetch.side_effect = http(304)
        with self.assertRaisesRegex(ValueError, "304 without"):
            self.cache.read(URL)
        self.fetch.assert_called_with(URL, headers={})

    def test_stale_cache_not_used_on_failure(self):
        self.seed()
        self.fetch.side_effect = http(503)
        with self.assertRaises(HTTPError):
            self.cache.read(URL)
        self.assertIsNotNone(self.cache.entry(URL))

    def test_quota_defers_remaining_projects(self):
        self.fetch.side_effect = http(403, {"X-RateLimit-Remaining": "0"})
        with self.assertRaises(HTTPError):
            self.cache.read(URL)
        with self.assertRaises(ReleaseQuotaDeferred):
            self.cache.read(OTHER)
        self.assertEqual(self.fetch.call_count, 1)

    def test_unqueried_projects_first(self):
        self.seed()
        self.assertLess(self.cache.priority(OTHER), self.cache.priority(URL))

    def test_redirect_not_cached(self):
        self.fetch.return_value = response(url=OTHER)
        _, evidence = self.cache.read(URL)
        self.assertFalse(evidence["cache_saved"])
        self.assertIsNone(self.cache.entry(URL))

    def test_redirected_304_rejected(self):
        self.seed()
        self.fetch.side_effect = http(304, url=OTHER)
        with self.assertRaisesRegex(ValueError, "304 without"):
            self.cache.read(URL)

    def test_invalid_json_not_cached(self):
        self.fetch.return_value = response(body=b'[{"a":1,"a":2}]')
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            self.cache.read(URL)
        self.assertIsNone(self.cache.entry(URL))

    def test_ordinary_forbidden_does_not_defer_other_projects(self):
        self.fetch.side_effect = [http(403), response(url=OTHER)]
        with self.assertRaises(HTTPError):
            self.cache.read(URL)
        self.assertEqual(self.cache.read(OTHER)[1]["http_status"], 200)
