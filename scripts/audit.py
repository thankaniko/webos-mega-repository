#!/usr/bin/env python3
"""Audit upstream feeds without executing packages or modifying apps.json."""
import hashlib
import io
import json
import re
import tarfile
import tempfile
import socket
import ipaddress
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit, unquote
from concurrent.futures import ThreadPoolExecutor

if __package__:
    from .release_cache import ReleaseCache, ReleaseQuotaDeferred, rate_limited
else:
    from release_cache import ReleaseCache, ReleaseQuotaDeferred, rate_limited

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "audit-output"
MAX_JSON = 4 * 1024 * 1024
MAX_IPK = 160 * 1024 * 1024
EXPERIMENTAL = re.compile(r"(^|[^a-z])(alpha|beta|nightly|testing|experimental|prerelease|preview|rc\d*)([^a-z]|$)", re.I)
PARTIAL = re.compile(r"\b(slopium|cleanframe|hearth|apl launcher|custom launcher|nxe|aurora|ihsplay|bolli)\b", re.I)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
HASH = re.compile(r"[a-fA-F0-9]{64}")
BLOCK_IDS = {"org.webosbrew.hbchannel", "com.open.hidden.menu", "com.m12c.telnet", "com.aurora.gamestream", "org.mariotaku.ihsplay", "ui30", "org.csweb.tv.legacy", "org.nativechromium.browser"}
ALLOWED = {"github.com", "api.github.com", "repo.webosbrew.org", "freemytv.io", "drive.usercontent.google.com", "webosbrew.org", "mirrors.kodi.tv"}
SUFFIXES = (".github.io", ".githubusercontent.com")

def safe(url):
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.password or u.port not in (None, 443):
        raise ValueError("HTTPS required")
    if host not in ALLOWED and not host.endswith(SUFFIXES):
        raise ValueError("host outside allowlist")
    if not all(ipaddress.ip_address(a[4][0]).is_global for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)):
        raise ValueError("non-public address")
    return url

class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

OPENER = urllib.request.build_opener(Redirect())

def retry_delay(error, attempt, now=None):
    """Return bounded retry delay, or None when retry would violate server guidance."""
    from datetime import timezone
    from email.utils import parsedate_to_datetime
    from math import ceil, isfinite
    from time import time
    now = time() if now is None else now
    headers = error.headers or {}
    retry_after = headers.get("Retry-After")
    reset = headers.get("X-RateLimit-Reset")
    limited = error.code == 429 or (error.code == 403 and
              (headers.get("X-RateLimit-Remaining") == "0" or retry_after is not None))
    if error.code == 403 and not limited:
        return None
    if error.code not in (403, 408, 429, 500, 502, 503, 504, 618):
        return None
    delay = 1 + attempt
    try:
        if retry_after is not None:
            try:
                seconds = float(retry_after)
            except ValueError:
                date = parsedate_to_datetime(retry_after)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                seconds = date.timestamp() - now
            if not isfinite(seconds):
                return None
            delay = max(delay, ceil(seconds))
        if limited and reset is not None and headers.get("X-RateLimit-Remaining") == "0":
            seconds = float(reset) - now
            if not isfinite(seconds):
                return None
            delay = max(delay, ceil(seconds))
    except (ValueError, TypeError, OverflowError):
        return None
    # Do not retry early when the requested wait exceeds our budget.
    return delay if delay <= 15 else None

def fetch(url, headers=None):
    # Retry from the ORIGINAL release URL, never from an expired signed redirect.
    from urllib.error import HTTPError, URLError
    from urllib.parse import urlunsplit
    from uuid import uuid4
    from time import sleep
    original = safe(url)
    u = urlsplit(original)
    release = u.hostname == "github.com" and "/releases/" in u.path
    for attempt in range(3):
        target = original
        if release and attempt:
            query = "&".join(filter(None, (u.query, "_audit=" + uuid4().hex)))
            target = urlunsplit((u.scheme, u.netloc, u.path, query, ""))
        try:
            request = urllib.request.Request(safe(target), headers={
                "User-Agent": "webOS-Mega-Repository-audit/3.1", "Accept": "*/*",
                "Cache-Control": "no-cache", "Pragma": "no-cache"
            })
            # Validators belong only to the original URL, never a redirect target.
            for key, value in (headers or {}).items():
                request.add_unredirected_header(key, value)
            return OPENER.open(request, timeout=25)
        except HTTPError as e:
            delay = retry_delay(e, attempt)
            if attempt == 2 or delay is None:
                raise
            e.close()
            sleep(delay)
            continue
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
        sleep(1 + attempt)
    raise RuntimeError("download retry exhausted")

def unique_object(pairs):
    """Reject duplicate keys instead of silently trusting the last value."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key: " + key)
        result[key] = value
    return result

RELEASE_CACHE = ReleaseCache(BASE / ".audit-cache", lambda url, headers: fetch(url, headers=headers), unique_object, MAX_JSON)


def release_url(project, per_page=10):
    return "https://api.github.com/repos/" + project + "/releases?per_page=" + str(per_page)


def read_json(url):
    with fetch(url) as r:
        b = r.read(MAX_JSON + 1)
        if len(b) > MAX_JSON:
            raise ValueError("JSON too large")
        return json.loads(b, object_pairs_hook=unique_object), r.geturl()

def absolute(base, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("missing URL")
    return safe(urljoin(base, value))

def digest(m):
    h = (m.get("ipkHash") or {}).get("sha256")
    if not isinstance(h, str) or not HASH.fullmatch(h):
        raise ValueError("missing SHA-256")
    return h.lower()

def version(v):
    if not isinstance(v, str) or not VERSION.fullmatch(v):
        raise ValueError("invalid or experimental version")
    return tuple(map(int, v.split(".")))

def candidate(item, base):
    m = item.get("manifest")
    mb = base
    if item.get("manifestUrl"):
        manifest_url = absolute(base, item["manifestUrl"])
        ext, mb = read_json(manifest_url)
        # A relative sibling asset belongs to the permanent release URL,
        # not to the temporary signed CDN address used to serve its JSON.
        if urlsplit(manifest_url).hostname == "github.com" and "/releases/download/" in urlsplit(manifest_url).path:
            mb = manifest_url
        if m:
            for k in ("id", "version", "rootRequired"):
                if m.get(k) != ext.get(k):
                    raise ValueError("manifest disagreement: " + k)
            if digest(m) != digest(ext):
                raise ValueError("manifest hash disagreement")
            # Equivalent IPK URLs may differ; the selected bytes must match the common digest.
        m = ext
    if not isinstance(m, dict):
        raise ValueError("missing manifest")
    m = dict(m)
    ident = m.get("id", "")
    title = m.get("title") or item.get("title") or ""
    if not isinstance(ident, str) or not ID.fullmatch(ident) or item.get("id", ident) != ident:
        raise ValueError("invalid or divergent ID")
    version(m.get("version"))
    if m.get("rootRequired") is True:
        raise ValueError("root explicitly required")
    if m.get("rootRequired") is not False:
        # Narrow exceptions backed by the official project's no-root documentation.
        # Only these reviewed versions, publishers and digests may fill an absent flag.
        reviewed = {
            ("com.retroarch.webos", "1.22.2", "0b8ead78b49f02097986a14776d1d90ce856184a11290e8c3640f1001b02d4e3"): (
                "https://github.com/webosbrew/RetroArch",
                "https://repo.webosbrew.org/apps/com.retroarch.webos/"),
            ("org.scummvm.scummvm", "1.3.0", "7160edef1667a1f76fb0573cd7a44d714a423e9b3c8ef4d664822287a3601326"): (
                "https://github.com/RF1705/scummvm-webos",
                "https://repo.webosbrew.org/apps/org.scummvm.scummvm/"),
        }
        evidence = reviewed.get((ident, m["version"], digest(m)))
        if m.get("rootRequired") is not None or not evidence or m.get("sourceUrl", "").rstrip("/") != evidence[0]:
            raise ValueError("root requirement unspecified; manual upstream review needed")
        m["rootRequired"] = False
    if ident in BLOCK_IDS or PARTIAL.search(title) or re.search(r"\b(xbox cloud gaming|better xcloud|better-xcloud)\b", title, re.I):
        raise ValueError("restricted functionality or Xbox client pending dedicated upstream review")
    if re.search(r"technical demo|\bexperimental\b|\bearly beta\b", str(m.get("appDescription", "")), re.I):
        raise ValueError("technical demonstration") 
    if ident in {"com.github.k4zmu2a.space-cadet-pinball"}:
        raise ValueError("restricted functionality or privileged tool")
    ipk = absolute(mb, m.get("ipkUrl"))
    if EXPERIMENTAL.search(" ".join([title, str(item.get("pool", "")), unquote(ipk)])):
        raise ValueError("experimental channel or release")
    if ident == "org.litefin.app" and "legacy" in unquote(ipk).lower():
        raise ValueError("legacy build excluded; prefer Modern for webOS 25")
    digest(m)
    m["ipkUrl"] = ipk
    for k in ("iconUri", "sourceUrl"):
        if m.get(k):
            m[k] = urljoin(mb, m[k])
    p = {"id": ident, "title": title, "manifest": m}
    for k in ("pool", "category", "shortDescription", "requirements", "iconUri", "detailIconUri", "fullDescriptionUrl"):
        if k in item:
            p[k] = urljoin(base, item[k]) if k.endswith(("Uri", "Url")) and isinstance(item[k], str) else item[k]
    return p

def scan_source(url):
    results, errors = [], []
    seen = set()
    try:
        for _ in range(20):
            if url in seen:
                raise ValueError("pagination cycle")
            seen.add(url)
            d, base = read_json(url)
            if not isinstance(d, dict) or not isinstance(d.get("packages"), list):
                raise ValueError("missing packages array")
            if len(d["packages"]) > 1000:
                raise ValueError("page exceeds 1000 packages")
            for item in d["packages"]:
                try:
                    if not isinstance(item, dict):
                        raise ValueError("package must be an object")
                    results.append(candidate(item, base))
                except Exception as e:
                    label = item.get("title", item.get("id", "?")) if isinstance(item, dict) else "?"
                    errors.append({"source": url, "app": str(label)[:200], "reason": str(e)})
            paging = d.get("paging")
            if paging is None:
                paging = {}
            if not isinstance(paging, dict):
                raise ValueError("invalid paging object")
            nxt = paging.get("nextUrl")
            if not nxt:
                return results, errors
            if not isinstance(nxt, str):
                raise ValueError("invalid nextUrl")
            url = absolute(base, nxt)
        raise ValueError("pagination exceeds 20 pages")
    except Exception as e:
        errors.append({"source": url, "reason": str(e), "discarded_candidates": len(results)})
        # Never propose changes from an incompletely retrieved source.
        return [], errors

def ar_members(f):
    if f.read(8) != b"!<arch>\n":
        raise ValueError("not an ar-format IPK")
    end = f.seek(0, 2)
    f.seek(8)
    seen = set()
    while f.tell() < end:
        hdr = f.read(60)
        if len(hdr) != 60 or hdr[58:] != b"\x60\n":
            raise ValueError("invalid ar header")
        name = hdr[:16].decode("ascii").strip().rstrip("/")
        if name in seen:
            raise ValueError("duplicate ar member: " + name)
        seen.add(name)
        size = int(hdr[48:58])
        pos = f.tell()
        if size < 0 or pos + size > end:
            raise ValueError("invalid ar member size")
        yield name, pos, size
        f.seek(pos + size + (size % 2))

def metadata(f, ident, ver):
    control = appinfo = None
    archives = set()
    total = 0
    count = 0
    for name, pos, size in ar_members(f):
        if not name.startswith(("control.tar", "data.tar")):
            continue
        kind = name.split(".", 1)[0]
        if kind in archives:
            raise ValueError("duplicate IPK archive: " + kind)
        archives.add(kind)
        f.seek(pos)
        blob = f.read(size)
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r|*") as t:
            for member in t:
                count += 1
                total += max(0, member.size)
                if count > 20000 or total > 600 * 1024 * 1024:
                    raise ValueError("archive expansion limit")
                path = member.name.lstrip("./")
                is_control = kind == "control" and path == "control"
                is_appinfo = kind == "data" and (path == "appinfo.json" or path.endswith("/" + ident + "/appinfo.json"))
                if not (is_control or is_appinfo):
                    continue
                if not member.isfile() or member.size > 1024 * 1024:
                    raise ValueError("invalid internal metadata member")
                if is_control:
                    if control is not None:
                        raise ValueError("duplicate internal control")
                    control = t.extractfile(member).read().decode("utf-8")
                if is_appinfo:
                    if appinfo is not None:
                        raise ValueError("duplicate internal appinfo.json")
                    appinfo = json.load(t.extractfile(member), object_pairs_hook=unique_object)
    if not control or not isinstance(appinfo, dict):
        raise ValueError("internal control or appinfo.json not found")
    fields = {}
    seen_fields = set()
    for line in control.splitlines():
        if not line or line[0].isspace():
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError("invalid control field")
        canonical = key.strip().lower()
        if canonical in seen_fields:
            raise ValueError("duplicate control field: " + key)
        seen_fields.add(canonical)
        fields[key] = value.strip()
    if fields.get("Package") != ident or appinfo.get("id") != ident:
        raise ValueError("internal package ID mismatch")
    if fields.get("Version") != ver or appinfo.get("version") != ver:
        raise ValueError("internal version mismatch")
    arch = fields.get("Architecture", "").lower()
    if arch not in {"all", "arm", "armv7", "armv7l", "armhf", "armv7a", "noarch"}:
        raise ValueError("unsupported or unknown package architecture: " + arch)
    return arch

def permanent_release_url(m):
    """Resolve a temporary GitHub asset through public release metadata."""
    url = m["ipkUrl"]
    u = urlsplit(url)
    if u.hostname not in {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}:
        return url
    match = re.fullmatch(r"/github-production-release-asset/(\d+)/([^/]+)", u.path)
    if not match:
        raise ValueError("temporary release URL has no recoverable repository/filename")
    repo_id, filename = match.group(1), unquote(match.group(2))
    expected = "sha256:" + digest(m)
    found = set()
    fallback = set()
    # Public REST endpoint. Never send credentials to upstream download hosts.
    for page in range(1, 4):
        releases, _ = read_json("https://api.github.com/repositories/" + repo_id + "/releases?per_page=100&page=" + str(page))
        if not isinstance(releases, list):
            raise ValueError("invalid GitHub releases API response")
        for release in releases:
            if release.get("draft") or release.get("prerelease"):
                continue
            tag = release.get("tag_name", "")
            for asset in release.get("assets", []):
                if asset.get("name") != filename:
                    continue
                stable = asset.get("browser_download_url", "")
                if urlsplit(stable).hostname != "github.com" or "/releases/download/" not in urlsplit(stable).path:
                    continue
                if EXPERIMENTAL.search(unquote(stable)):
                    continue
                safe(stable)
                sha = asset.get("digest")
                if sha:
                    if sha.lower() == expected:
                        found.add(stable)
                elif tag.lstrip("vV") == m["version"]:
                    fallback.add(stable)
        if found or len(releases) < 100:
            break
    choices = found or fallback
    if len(choices) != 1:
        raise ValueError("permanent release URL not uniquely matched to manifest")
    return choices.pop()

def verify(p):
    m = p["manifest"]
    m["ipkUrl"] = permanent_release_url(m)
    h = hashlib.sha256()
    n = 0
    with tempfile.TemporaryFile() as f, fetch(m["ipkUrl"]) as r:
        while True:
            block = r.read(65536)
            if not block:
                break
            n += len(block)
            if n > MAX_IPK:
                raise ValueError("package exceeds download limit")
            h.update(block)
            f.write(block)
        if h.hexdigest() != digest(m):
            raise ValueError("SHA-256 mismatch")
        if m.get("ipkSize") is not None and m["ipkSize"] != n:
            raise ValueError("declared size mismatch")
        f.seek(0)
        arch = metadata(f, m["id"], m["version"])
    return {"bytes": n, "architecture": arch, "sha256": h.hexdigest()}

def catalog(packages):
    n = len(packages)
    return {"paging": {"page": 1, "count": n, "maxPage": 1, "itemsTotal": n, "prevUrl": None, "nextUrl": None}, "packages": sorted(packages, key=lambda p: p["title"].casefold())}

def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def reviewed_candidates():
    """Explicit upstream choices, still subject to full package verification."""
    errors = []
    kodi_icon = "https://repo.webosbrew.org/apps/icons/org.xbmc.kodi.png"
    kodi = {"id": "org.xbmc.kodi", "title": "Kodi", "iconUri": kodi_icon,
            "requirements": {"webosRelease": ">=5.0", "deviceSoC": ["!k5lp"]},
            "manifest": {"id": "org.xbmc.kodi", "title": "Kodi", "version": "21.0.0",
                "type": "native", "appDescription": "Kodi 21 Omega stable media center",
                "rootRequired": False, "iconUri": kodi_icon, "sourceUrl": "https://github.com/xbmc/xbmc",
                "ipkUrl": "https://mirrors.kodi.tv/releases/webos/org.xbmc.kodi-webos_21.0.ipk",
                "ipkHash": {"sha256": "b8ac326df8ad7cf0b52e4f816ab7c39c95410254b1bc3b9b3d024035ecec58ff"},
                "ipkSize": 92633392, "installedSize": 233989054}}
    # Hash from historical Homebrew index; installation without root documented by Kodi.
    results = [kodi]
    try:
        release, _ = read_json("https://api.github.com/repos/MoazSalem/litefin/releases/tags/v2.10.0")
        if release.get("draft") or release.get("prerelease") or release.get("tag_name") != "v2.10.0":
            raise ValueError("Litefin release not stable")
        assets = [a for a in release["assets"] if re.fullmatch(r"Litefin-2\.10\.0-webOS-Modern\.ipk", a.get("name", ""), re.I)]
        if len(assets) != 1:
            raise ValueError("Modern IPK not uniquely identified")
        a = assets[0]
        h = a.get("digest") or ""
        if not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", h):
            raise ValueError("Modern asset has no upstream SHA-256")
        icon = "https://repo.webosbrew.org/apps/icons/org.litefin.app.png"
        url = absolute("https://github.com/", a["browser_download_url"])
        if not url.startswith("https://github.com/MoazSalem/litefin/releases/download/v2.10.0/"):
            raise ValueError("unexpected Litefin asset origin")
        results.append({"id": "org.litefin.app", "title": "Litefin",
            "iconUri": icon, "requirements": {"webosRelease": ">=6.0"},
            "manifest": {"id": "org.litefin.app", "title": "Litefin", "version": "2.10.0",
                "type": "web", "appDescription": "Jellyfin client — Modern build",
                "rootRequired": False, "iconUri": icon, "sourceUrl": "https://github.com/MoazSalem/litefin",
                "ipkUrl": url, "ipkHash": {"sha256": h.split(":", 1)[1]}, "ipkSize": a["size"]}})
    except Exception as e:
        errors.append({"source": "Litefin upstream release", "reason": str(e)})
    return results, errors

def validate_baseline(packages):
    """Never silently collapse duplicate IDs or hashes in the published catalog."""
    ids, hashes = set(), {}
    for p in packages:
        ident, m = p["id"], p["manifest"]
        if ident != m.get("id") or ident in ids:
            raise ValueError("duplicate or divergent baseline ID: " + ident)
        version(m["version"])
        h = digest(m)
        if h in hashes:
            raise ValueError("duplicate baseline SHA-256: " + ident + " / " + hashes[h])
        ids.add(ident)
        hashes[h] = ident

def conflicting_versions(group):
    """An ID/version with multiple advertised digests requires human review."""
    by_version = {}
    for ver, sha in group:
        by_version.setdefault(ver, set()).add(sha)
    return {ver: sorted(hashes) for ver, hashes in by_version.items() if len(hashes) > 1}

def github_project(url):
    """Return only a declared GitHub project identity, never an inferred publisher."""
    u = urlsplit(url or "")
    if u.scheme != "https" or u.netloc.lower() != "github.com":
        return None
    parts = u.path.strip("/").split("/")
    if len(parts) < 2 or not all(re.fullmatch(r"[A-Za-z0-9_.-]+", x) and x not in (".", "..") for x in parts[:2]):
        return None
    return "/".join(parts[:2]).lower()


def release_observations(project):
    """Recent official-project releases are discovery evidence, not an IPK identity check."""
    try:
        data, evidence = RELEASE_CACHE.read(release_url(project))
        if not isinstance(data, list):
            raise ValueError("invalid releases response")
        releases = []
        for release in data:
            if release.get("draft"):
                continue
            assets = [{"name": a.get("name"), "url": a.get("browser_download_url"),
                       "digest": a.get("digest"), "size": a.get("size")}
                      for a in release.get("assets", [])
                      if str(a.get("name", "")).lower().endswith(".ipk")]
            releases.append({"tag": release.get("tag_name"), "prerelease": bool(release.get("prerelease")), "assets": assets})
        return {"status": "recent_releases_read", "releases": releases, "http_evidence": evidence}
    except ReleaseQuotaDeferred as exc:
        return {"status": "release_quota_deferred", "error": str(exc)}
    except Exception as exc:
        return {"status": "release_rate_limited" if rate_limited(exc) else "release_query_failed", "error": str(exc)}


def release_identity(m):
    """Keep declared publisher and distribution-only evidence separate."""
    declared = github_project(m.get("sourceUrl"))
    if declared:
        return declared, "declared_source"
    u = urlsplit(m.get("ipkUrl") or "")
    if u.hostname == "github.com" and "/releases/download/" in u.path:
        project = github_project(m.get("ipkUrl"))
        if project:
            return project, "published_asset_origin"
    return None, "unconfirmed"


def match_published_asset(m, release_result):
    """Match the exact published digest; release metadata never authorizes a new IPK."""
    expected = "sha256:" + digest(m)
    for release in release_result.get("releases", []):
        for asset in release.get("assets", []):
            if (asset.get("digest") or "").lower() != expected:
                continue
            if asset.get("url") != m.get("ipkUrl"):
                continue
            if m.get("ipkSize") is not None and asset.get("size") != m["ipkSize"]:
                continue
            return {"tag": release.get("tag"), "prerelease": bool(release.get("prerelease")),
                    "size": asset.get("size"), "sha256": expected[7:]}
    return None


def upstream_coverage(old, observations, release_lookup=release_observations):
    projects = {release_identity(p["manifest"])[0] for p in old.values()}
    projects.discard(None)
    with ThreadPoolExecutor(max_workers=3) as pool:
        ordered = sorted(projects, key=lambda project: RELEASE_CACHE.priority(release_url(project)))
        releases = dict(zip(ordered, pool.map(release_lookup, ordered)))
    rows = []
    for ident, p in sorted(old.items()):
        m = p["manifest"]
        matches = observations.get(ident, [])
        trusted = [x for x in matches if m.get("sourceUrl") and
                   (x.get("sourceUrl") or "").rstrip("/") == m["sourceUrl"].rstrip("/")]
        versions = sorted({x["version"] for x in trusted}, key=version)
        project, origin_kind = release_identity(m)
        asset_match = match_published_asset(m, releases[project]) if project and releases[project].get("releases") else None
        rows.append({"id": ident, "published": m["version"], "source": m.get("sourceUrl"),
                     "manifest_observations": matches, "matching_source_versions": versions,
                     "manifest_status": ("newer_observed" if versions and version(versions[-1]) > version(m["version"])
                         else "no_newer_observed" if versions else "not_confirmed"),
                     "release_project": project, "release_origin_kind": origin_kind,
                     "published_asset_match": asset_match,
                     "release_status": releases[project]["status"] if project else "no_declared_github_project"})
    return {"scope": "configured feeds and first 10 releases per declared GitHub project; not proof of latest or compatibility",
            "catalog_ids": len(rows), "manifest_confirmed": sum(bool(r["matching_source_versions"]) for r in rows),
            "release_projects": len(projects), "published_assets_matched": sum(r["published_asset_match"] is not None for r in rows),
            "release_projects_read": sum(r["status"] == "recent_releases_read" for r in releases.values()),
            "release_http_200": sum(r.get("http_evidence", {}).get("http_status") == 200 for r in releases.values()),
            "release_http_304": sum(r.get("http_evidence", {}).get("http_status") == 304 for r in releases.values()),
            "release_pending": sorted(p for p, r in releases.items() if r["status"] != "recent_releases_read"),
            "rows": rows, "release_details": releases}


def main():
    base = json.loads((BASE / "apps.json").read_text(), object_pairs_hook=unique_object)
    sources = json.loads((BASE / "sources.json").read_text(), object_pairs_hook=unique_object)
    validate_baseline(base["packages"])
    old = {p["id"]: p for p in base["packages"]}
    hashes = {digest(p["manifest"]): p["id"] for p in old.values()}
    report = {"existing": len(old), "sources": len(sources), "feed_errors": [], "verified": [], "rejected": [], "existing_flags": []}
    for p in old.values():
        if EXPERIMENTAL.search(unquote(p["manifest"]["ipkUrl"])) or p["id"] in BLOCK_IDS:
            report["existing_flags"].append({"id": p["id"], "title": p["title"], "reason": "existing experimental or restricted entry; retained pending review"})
    proposals = {}
    observations = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for found, errors in pool.map(scan_source, sources):
            report["feed_errors"].extend(errors)
            for p in found:
                m = p["manifest"]
                ident = p["id"]
                if ident in old:
                    observations.setdefault(ident, []).append({"version": m["version"], "sourceUrl": m.get("sourceUrl"), "sha256": digest(m)})
                    previous = old[ident]["manifest"]
                    if version(m["version"]) == version(previous["version"]):
                        if digest(m) != digest(previous):
                            report["existing_flags"].append({"id": ident, "version": m["version"],
                                "reason": "same-version digest drift; production retained",
                                "published_sha256": digest(previous), "upstream_sha256": digest(m)})
                        continue
                    if version(m["version"]) < version(previous["version"]):
                        continue
                    if not previous.get("sourceUrl") or m.get("sourceUrl", "").rstrip("/") != previous["sourceUrl"].rstrip("/"):
                        report["rejected"].append({"id": ident, "reason": "update source changed"})
                        continue
                if digest(m) in hashes and hashes[digest(m)] != ident:
                    continue
                group = proposals.setdefault(ident, {})
                group[(m["version"], digest(m))] = p
    reviewed, errors = reviewed_candidates()
    report["feed_errors"].extend(errors)
    for p in reviewed:
        m = p["manifest"]
        ident = p["id"]
        if ident in old:
            previous = old[ident]["manifest"]
            if version(m["version"]) <= version(previous["version"]) or m.get("sourceUrl") != previous.get("sourceUrl"):
                continue
        proposals.setdefault(ident, {})[(m["version"], digest(m))] = p
    verified = []
    def one(entry):
        ident, group = entry
        errors = []
        conflicts = conflicting_versions(group)
        if conflicts:
            return None, None, [{"id": ident, "reason": "conflicting digests for identical version; manual review required",
                                "conflicts": conflicts}]
        for p in sorted(group.values(), key=lambda p: version(p["manifest"]["version"]), reverse=True):
            try:
                return p, verify(p), errors
            except Exception as e:
                errors.append({"id": ident, "version": p["manifest"]["version"], "reason": str(e)})
        return None, None, errors
    with ThreadPoolExecutor(max_workers=3) as pool:
        for p, details, errors in pool.map(one, proposals.items()):
            report["rejected"].extend(errors)
            if p:
                h = details["sha256"]
                if h in hashes and hashes[h] != p["id"]:
                    continue
                hashes[h] = p["id"]
                verified.append(p)
                report["verified"].append({"id": p["id"], "title": p["title"], "version": p["manifest"]["version"], "kind": "update" if p["id"] in old else "new", **details})
    merged = dict(old)
    merged.update({p["id"]: p for p in verified})
    OUT.mkdir(exist_ok=True)
    coverage = upstream_coverage(old, observations)
    write(OUT / "upstream-coverage.json", coverage)
    print("Coverage:", coverage["catalog_ids"], "IDs | matching manifests:", coverage["manifest_confirmed"], "| GitHub projects read:", coverage["release_projects_read"], "/", coverage["release_projects"], "| exact published asset matches:", coverage["published_assets_matched"])
    # Discover new Xbox-specific releases without publishing an unreviewed login client.
    xbox = {"official": "https://www.xbox.com/pt-BR/xbox-on-tvs/",
            "upstream_warning": "https://github.com/redphx/better-xcloud-tv/issues/10",
            "status": "MANUAL_REVIEW_REQUIRED", "releases": [], "errors": []}
    for upstream in ("redphx/better-xcloud-webos", "redphx/better-xcloud-tv"):
        try:
            data, evidence = RELEASE_CACHE.read(release_url(upstream, 5))
            xbox.setdefault("http_evidence", {})[upstream] = evidence
            for release in data:
                if release.get("draft") or release.get("prerelease"):
                    continue
                assets = [{"name": a.get("name"), "url": a.get("browser_download_url"),
                           "digest": a.get("digest"), "size": a.get("size")}
                          for a in release.get("assets", [])
                          if str(a.get("name", "")).lower().endswith((".ipk", ".ipk.zip"))]
                if assets:
                    xbox["releases"].append({"repository": upstream, "tag": release.get("tag_name"),
                        "published": release.get("published_at"), "assets": assets})
        except Exception as e:
            xbox["errors"].append({"repository": upstream, "reason": str(e)})
    write(OUT / "xbox-review.json", xbox)
    write(OUT / "report.json", report)
    write(OUT / "candidates.json", catalog(verified))
    write(OUT / "proposed-apps.json", catalog(merged.values()))
    pending = [p for ident, group in proposals.items()
               if not any(v["id"] == ident for v in verified)
               for p in group.values()]
    write(OUT / "pending-downloads.json", {"status": "UNVERIFIED_DO_NOT_PUBLISH",
          "packages": pending})
    print("Unverified candidate versions:", len(pending))
    print("Existing:", len(old), "| Sources:", len(sources), "| Verified proposals:", len(verified), "| Proposed total:", len(merged))
    print("Runtime on TV not tested. Production apps.json unchanged.")
if __name__ == "__main__":
    main()
