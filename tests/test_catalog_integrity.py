"""Offline regression tests for catalog identity and conflict quarantine."""
import unittest
import io
import json
import tarfile
from scripts.audit import metadata, unique_object
from unittest.mock import patch
from scripts.audit import conflicting_versions, validate_baseline, scan_source, candidate

A = "a" * 64
B = "b" * 64

def pkg(ident="org.example.app", sha=A, ver="1.0.0"):
    return {"id": ident, "manifest": {"id": ident, "version": ver,
                                      "ipkHash": {"sha256": sha}}}

class CatalogIntegrity(unittest.TestCase):
    def test_valid_distinct_packages(self):
        validate_baseline([pkg(), pkg("org.example.other", B)])

    def test_duplicate_id(self):
        with self.assertRaisesRegex(ValueError, "baseline ID"):
            validate_baseline([pkg(), pkg(sha=B)])

    def test_divergent_id(self):
        p = pkg()
        p["manifest"]["id"] = "org.example.other"
        with self.assertRaisesRegex(ValueError, "baseline ID"):
            validate_baseline([p])

    def test_duplicate_digest(self):
        with self.assertRaisesRegex(ValueError, "baseline SHA-256"):
            validate_baseline([pkg(), pkg("org.example.other")])

    def test_invalid_version(self):
        with self.assertRaisesRegex(ValueError, "version"):
            validate_baseline([pkg(ver="1.0.0-beta")])

    def test_conflict(self):
        self.assertEqual(conflicting_versions({("1.0.0", B): {}, ("1.0.0", A): {}}),
                         {"1.0.0": [A, B]})

    def test_different_versions_not_conflict(self):
        self.assertEqual(conflicting_versions({("1.0.0", A): {}, ("1.1.0", B): {}}), {})

class DeprecatedPackages(unittest.TestCase):
    def test_legacy_chromium_excluded(self):
        p = pkg("org.nativechromium.browser")
        p["title"] = "Chromium (old)"
        p["manifest"].update(rootRequired=False, ipkUrl="https://github.com/example/repo/releases/download/v1.0.0/old.ipk")
        with self.assertRaisesRegex(ValueError, "restricted"):
            candidate(p, "https://raw.githubusercontent.com/example/repo/main/apps.json")

class FeedIsolation(unittest.TestCase):
    URL = "https://repo.webosbrew.org/apps.json"

    def test_non_object_isolated(self):
        with patch("scripts.audit.read_json", return_value=({"packages": [None, {"id": "ok"}, 3]}, self.URL)), \
             patch("scripts.audit.candidate", return_value={"id": "ok"}):
            rows, errors = scan_source(self.URL)
        self.assertEqual(rows, [{"id": "ok"}])
        self.assertEqual(len(errors), 2)

    def test_non_object_page(self):
        with patch("scripts.audit.read_json", return_value=([], self.URL)):
            rows, errors = scan_source(self.URL)
        self.assertEqual(rows, [])
        self.assertIn("packages array", errors[0]["reason"])

    def test_oversized_page(self):
        with patch("scripts.audit.read_json", return_value=({"packages": [{}] * 1001}, self.URL)):
            rows, errors = scan_source(self.URL)
        self.assertEqual(rows, [])
        self.assertIn("1000", errors[0]["reason"])

    def test_cycle_discards_partial_results(self):
        page = {"packages": [{}], "paging": {"nextUrl": self.URL}}
        with patch("scripts.audit.read_json", return_value=(page, self.URL)), \
             patch("scripts.audit.absolute", return_value=self.URL), \
             patch("scripts.audit.candidate", return_value={"id": "ok"}):
            rows, errors = scan_source(self.URL)
        self.assertEqual(rows, [])
        self.assertEqual(errors[-1]["discarded_candidates"], 1)

    def test_page_limit_discards_partial_results(self):
        def page(url):
            return {"packages": [{}], "paging": {"nextUrl": url + "x"}}, url
        with patch("scripts.audit.read_json", side_effect=page), \
             patch("scripts.audit.absolute", side_effect=lambda base, url: url), \
             patch("scripts.audit.candidate", return_value={"id": "ok"}):
            rows, errors = scan_source(self.URL)
        self.assertEqual(rows, [])
        self.assertEqual(errors[-1]["discarded_candidates"], 20)

    def test_invalid_paging_discards_partial(self):
        with patch("scripts.audit.read_json", return_value=({"packages": [{}], "paging": "bad"}, self.URL)), \
             patch("scripts.audit.candidate", return_value={"id": "ok"}):
            rows, errors = scan_source(self.URL)
        self.assertEqual(rows, [])
        self.assertIn("paging", errors[-1]["reason"])


class PackageMetadataTests(unittest.TestCase):
    ID = "org.example.app"
    VER = "1.0.0"
    CONTROL = "Package: org.example.app\nVersion: 1.0.0\nArchitecture: all\n"
    APPINFO = '{"id":"org.example.app","version":"1.0.0"}'

    @staticmethod
    def tgz(rows):
        b = io.BytesIO()
        with tarfile.open(fileobj=b, mode="w:gz") as t:
            for name, value in rows:
                raw = value.encode()
                info = tarfile.TarInfo(name)
                info.size = len(raw)
                t.addfile(info, io.BytesIO(raw))
        return b.getvalue()

    @staticmethod
    def ar(rows):
        b = io.BytesIO(b"!<arch>\n")
        b.seek(0, 2)
        for name, raw in rows:
            b.write(f"{name+'/':<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(raw):<10}\x60\n".encode())
            b.write(raw)
            if len(raw) % 2:
                b.write(b"\n")
        b.seek(0)
        return b

    def package(self, controls=None, infos=None, extra=()):
        controls = controls if controls is not None else [("./control", self.CONTROL)]
        infos = infos if infos is not None else [("./appinfo.json", self.APPINFO)]
        return self.ar([("debian-binary", b"2.0\n"), ("control.tar.gz", self.tgz(controls)),
                        ("data.tar.gz", self.tgz(infos)), *extra])

    def check(self, package):
        return metadata(package, self.ID, self.VER)

    def test_unambiguous_metadata(self):
        self.assertEqual(self.check(self.package()), "all")

    def test_duplicate_ar_member(self):
        with self.assertRaisesRegex(ValueError, "duplicate ar member"):
            self.check(self.package(extra=[("data.tar.gz", self.tgz([("appinfo.json", self.APPINFO)]))]))

    def test_duplicate_archive_kind(self):
        with self.assertRaisesRegex(ValueError, "duplicate IPK archive"):
            self.check(self.package(extra=[("data.tar", self.tgz([("appinfo.json", self.APPINFO)]))]))

    def test_duplicate_control_member(self):
        with self.assertRaisesRegex(ValueError, "duplicate internal control"):
            self.check(self.package(controls=[("control", self.CONTROL), ("./control", self.CONTROL)]))

    def test_duplicate_appinfo_member(self):
        with self.assertRaisesRegex(ValueError, "duplicate internal appinfo"):
            self.check(self.package(infos=[("appinfo.json", self.APPINFO),
                ("usr/palm/applications/org.example.app/appinfo.json", self.APPINFO)]))

    def test_duplicate_control_field(self):
        with self.assertRaisesRegex(ValueError, "duplicate control field"):
            self.check(self.package(controls=[("control", self.CONTROL + "package: org.example.app\n")]))

    def test_duplicate_appinfo_key(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.check(self.package(infos=[("appinfo.json", '{"id":"other","id":"org.example.app","version":"1.0.0"}')]))

    def test_duplicate_nested_manifest_key(self):
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            json.loads('{"manifest":{"version":"1","version":"2"}}', object_pairs_hook=unique_object)


class UpstreamCoverageTests(unittest.TestCase):
    def test_projects_and_unconfirmed_are_explicit(self):
        from scripts.audit import upstream_coverage
        src = "https://github.com/Owner/Project"
        old = {"a": {"manifest": {"version": "1.0.0", "sourceUrl": src}},
               "b": {"manifest": {"version": "1.0.0", "sourceUrl": src}},
               "c": {"manifest": {"version": "1.0.0"}}}
        lookup = unittest.mock.Mock(return_value={"status": "release_query_failed", "error": "403"})
        out = upstream_coverage(old, {"a": [{"version": "1.1.0", "sourceUrl": src}],
                                     "b": [{"version": "2.0.0", "sourceUrl": "https://github.com/other/project"}]}, lookup)
        lookup.assert_called_once_with("owner/project")
        self.assertEqual(out["catalog_ids"], 3)
        self.assertEqual(out["manifest_confirmed"], 1)
        self.assertEqual(out["rows"][0]["manifest_status"], "newer_observed")
        self.assertEqual(out["rows"][1]["manifest_status"], "not_confirmed")
        self.assertEqual(out["rows"][2]["release_status"], "no_declared_github_project")
        self.assertEqual(out["release_projects_read"], 0)

    def test_only_declared_github_origin(self):
        from scripts.audit import github_project
        self.assertIsNone(github_project("https://github.com.evil.invalid/a/b"))
        self.assertIsNone(github_project("http://github.com/a/b"))
        self.assertEqual(github_project("https://github.com/a/b/releases/download/v1/test.ipk"), "a/b")

class ReleaseAssetEvidenceTests(unittest.TestCase):
    def test_distribution_only_is_not_declared_publisher(self):
        from scripts.audit import release_identity
        m = {"ipkUrl": "https://github.com/a/b/releases/download/v1/test.ipk"}
        self.assertEqual(release_identity(m), ("a/b", "published_asset_origin"))
        m["sourceUrl"] = "https://github.com/c/d"
        self.assertEqual(release_identity(m), ("c/d", "declared_source"))

    def test_exact_digest_url_size_and_prerelease(self):
        from scripts.audit import match_published_asset
        m = {"ipkHash": {"sha256": "a"*64}, "ipkUrl": "https://github.com/a/b/releases/download/v1/test.ipk", "ipkSize": 123}
        asset = {"digest": "sha256:"+"a"*64, "url": m["ipkUrl"], "size": 123}
        def result(a):
            return {"releases": [{"tag": "v1-beta", "prerelease": True, "assets": [a]}]}
        self.assertTrue(match_published_asset(m, result(asset))["prerelease"])
        for change in ({"size": 124}, {"url": "https://github.com/c/d/test.ipk"}, {"digest": "sha256:"+"b"*64}):
            self.assertIsNone(match_published_asset(m, result({**asset, **change})))


class RetryPolicy(unittest.TestCase):
    def error(self, status, headers):
        from urllib.error import HTTPError
        return HTTPError("https://api.github.com/test", status, "test", headers, None)

    def test_retry_after_seconds_and_date(self):
        from scripts.audit import retry_delay
        self.assertEqual(retry_delay(self.error(429, {"Retry-After": "7"}), 0, now=0), 7)
        self.assertEqual(retry_delay(self.error(503, {"Retry-After": "Thu, 01 Jan 1970 00:00:10 GMT"}), 0, now=0), 10)

    def test_long_wait_is_not_shortened(self):
        from scripts.audit import retry_delay
        self.assertIsNone(retry_delay(self.error(429, {"Retry-After": "120"}), 0, now=0))
        self.assertIsNone(retry_delay(self.error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "120"}), 0, now=0))

    def test_non_transient_forbidden(self):
        from scripts.audit import retry_delay
        self.assertIsNone(retry_delay(self.error(403, {}), 0, now=0))
        self.assertEqual(retry_delay(self.error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9"}), 0, now=0), 9)

    def test_invalid_guidance_fails_closed(self):
        from scripts.audit import retry_delay
        self.assertIsNone(retry_delay(self.error(429, {"Retry-After": "NaN"}), 0, now=0))
        self.assertIsNone(retry_delay(self.error(429, {"Retry-After": "invalid"}), 0, now=0))

if __name__ == "__main__":
    unittest.main()
