"""Real media search across Pexels, Pixabay, Internet Archive and Wikimedia Commons."""
import hashlib
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import media
from .quota import Quota, QuotaExceeded
from .security import clean_untrusted, validate_download_url

UA = "LuminaStudio/1.0 (+https://github.com/universitywork0/Lumina-Studio)"
OK_LICENSE = re.compile(r"^(cc0|public domain|pd\b|cc[- ]by(?!-nc)|cc[- ]by-sa|pexels|pixabay)", re.I)
ARCHIVE_LICENSES = {
    "https://creativecommons.org/publicdomain/zero/1.0/": "CC0 1.0",
    "http://creativecommons.org/publicdomain/zero/1.0/": "CC0 1.0",
    "https://creativecommons.org/publicdomain/mark/1.0/": "Public Domain Mark 1.0",
    "http://creativecommons.org/publicdomain/mark/1.0/": "Public Domain Mark 1.0",
    "https://creativecommons.org/licenses/by/2.0/": "CC BY 2.0",
    "https://creativecommons.org/licenses/by/2.5/": "CC BY 2.5",
    "https://creativecommons.org/licenses/by/3.0/": "CC BY 3.0",
    "https://creativecommons.org/licenses/by/4.0/": "CC BY 4.0",
    "https://creativecommons.org/licenses/by-sa/2.0/": "CC BY-SA 2.0",
    "https://creativecommons.org/licenses/by-sa/2.5/": "CC BY-SA 2.5",
    "https://creativecommons.org/licenses/by-sa/3.0/": "CC BY-SA 3.0",
    "https://creativecommons.org/licenses/by-sa/4.0/": "CC BY-SA 4.0",
}
ARCHIVE_VIDEO_EXTENSIONS = {".mp4"}
MAX_DOWNLOAD = 250 * 1024 * 1024
WIKIMEDIA_VIDEO_EXTENSIONS = {".mp4", ".ogv", ".webm"}


class StockError(Exception):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise StockError("redirect downloads are not allowed")


def http_json(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429:
            retry_after = e.headers.get("Retry-After") if e.headers else None
            try:
                retry_after = max(5, min(float(retry_after), 900)) if retry_after else 60
            except (TypeError, ValueError):
                retry_after = 60
            raise StockError("rate limit reached", retry_after=retry_after)
        if e.code in (401, 403):
            raise StockError("API key rejected")
        raise StockError(f"HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise StockError(f"network error: {e}")


def tokens(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2]


def slug_words(url):
    m = re.search(r"/(?:video|photo)/([^/]+?)(?:-\d+)?/?$", url or "")
    return (m.group(1) if m else "").replace("-", " ")


class Stock:
    def __init__(self, cfg, db, quota: Quota):
        self.cfg, self.db, self.quota = cfg, db, quota
        self._source_paused_until = {}
        self._source_pause_reason = {}
        self._pause_lock = threading.Lock()

    def _pause_source(self, source, seconds, reason):
        with self._pause_lock:
            self._source_paused_until[source] = max(
                self._source_paused_until.get(source, 0), time.monotonic() + seconds)
            self._source_pause_reason[source] = reason

    def _resume_source(self, source):
        with self._pause_lock:
            self._source_paused_until.pop(source, None)
            self._source_pause_reason.pop(source, None)

    def _source_pause(self, source):
        with self._pause_lock:
            until = self._source_paused_until.get(source, 0)
            if until <= time.monotonic():
                self._source_paused_until.pop(source, None)
                self._source_pause_reason.pop(source, None)
                return ""
            return self._source_pause_reason.get(source, "temporarily unavailable")

    # ----------------------------------------------------------------- sources
    def sources(self):
        s = []
        if self.cfg.secret("PEXELS_API_KEY"):
            s.append("pexels")
        if self.cfg.secret("PIXABAY_API_KEY"):
            s.append("pixabay")
        if self.cfg.get("stock.internet_archive_base"):
            s.append("internet_archive")
        s.append("wikimedia")
        return s

    def has_main_source(self):
        return bool(self.cfg.secret("PEXELS_API_KEY") or self.cfg.secret("PIXABAY_API_KEY"))

    # ----------------------------------------------------------------- search
    def search(self, source, kind, query, orientation="landscape", per_page=8, status=None):
        if source == "internet_archive" and kind != "video":
            return []
        key = hashlib.sha1(f"v3|{source}|{kind}|{query}|{orientation}|{per_page}".encode()).hexdigest()
        cached = self.quota.cache_get("s:v3:" + key)
        if cached is not None:
            return cached
        paused = self._source_pause(source)
        if paused:
            raise StockError(paused)
        wait = self.quota.wait_needed(source)
        if wait > 0 and status:
            status(f"{source}: waiting about {int(wait)} seconds for the provider request limit.")
        self.quota.acquire(source if source != "wikimedia" else "wikimedia")
        fn = {"pexels": self._pexels, "pixabay": self._pixabay,
              "internet_archive": self._internet_archive, "wikimedia": self._wikimedia}[source]
        try:
            if source == "internet_archive" and status:
                out = fn(kind, query, orientation, per_page, status=status)
            else:
                out = fn(kind, query, orientation, per_page)
        except StockError as error:
            if error.retry_after is None:
                raise
            self._pause_source(source, error.retry_after, str(error))
            if status:
                status(f"{source}: rate limited; waiting {int(error.retry_after)} seconds before one retry.")
            time.sleep(error.retry_after)
            self._resume_source(source)
            if status:
                status(f"{source}: retrying the search.")
            try:
                out = fn(kind, query, orientation, per_page)
            except StockError as retry_error:
                if retry_error.retry_after is not None:
                    self._pause_source(source, retry_error.retry_after, str(retry_error))
                raise
        self.quota.cache_set("s:v3:" + key, out)
        return out

    def _pexels(self, kind, q, orient, n):
        base = self.cfg.get("stock.pexels_base").rstrip("/")
        headers = {"Authorization": self.cfg.secret("PEXELS_API_KEY")}
        o = "portrait" if orient == "portrait" else "landscape"
        qs = urllib.parse.urlencode({"query": q, "orientation": o, "per_page": n})
        out = []
        if kind == "video":
            d = http_json(f"{base}/videos/search?{qs}", headers)
            for v in d.get("videos", []):
                files = [{"w": f.get("width") or 0, "h": f.get("height") or 0, "link": f.get("link")}
                         for f in v.get("video_files", []) if f.get("link") and f.get("file_type", "video/mp4") == "video/mp4"]
                if not files:
                    continue
                out.append({"source": "pexels", "id": str(v["id"]), "kind": "video", "page_url": v.get("url", ""),
                            "author": (v.get("user") or {}).get("name", ""), "author_url": (v.get("user") or {}).get("url", ""),
                            "license": "Pexels License", "title": slug_words(v.get("url", "")), "tags": slug_words(v.get("url", "")),
                            "width": v.get("width") or 0, "height": v.get("height") or 0, "duration": float(v.get("duration") or 0),
                            "files": files, "thumb": v.get("image", "")})
        else:
            d = http_json(f"{base}/v1/search?{qs}", headers)
            for p in d.get("photos", []):
                src = p.get("src", {})
                url = src.get("large2x") or src.get("large") or src.get("original")
                if not url:
                    continue
                out.append({"source": "pexels", "id": str(p["id"]), "kind": "photo", "page_url": p.get("url", ""),
                            "author": p.get("photographer", ""), "author_url": p.get("photographer_url", ""),
                            "license": "Pexels License", "title": p.get("alt", ""), "tags": (p.get("alt") or "") + " " + slug_words(p.get("url", "")),
                            "width": p.get("width") or 0, "height": p.get("height") or 0, "duration": 0,
                            "download": url, "thumb": src.get("medium", "")})
        return out

    def _pixabay(self, kind, q, orient, n):
        base = self.cfg.get("stock.pixabay_base").rstrip("/")
        key = self.cfg.secret("PIXABAY_API_KEY")
        n = max(3, min(n, 50))
        out = []
        if kind == "video":
            qs = urllib.parse.urlencode({"key": key, "q": q, "per_page": n, "safesearch": "true"})
            d = http_json(f"{base}/videos/?{qs}")
            for v in d.get("hits", []):
                files = [{"w": f.get("width") or 0, "h": f.get("height") or 0, "link": f.get("url")}
                         for f in (v.get("videos") or {}).values() if f.get("url")]
                if not files:
                    continue
                w = max(f["w"] for f in files)
                h = max(f["h"] for f in files)
                out.append({"source": "pixabay", "id": str(v["id"]), "kind": "video", "page_url": v.get("pageURL", ""),
                            "author": v.get("user", ""), "author_url": f"https://pixabay.com/users/{v.get('user','')}-{v.get('user_id','')}/",
                            "license": "Pixabay Content License", "title": v.get("tags", ""), "tags": v.get("tags", ""),
                            "width": w, "height": h, "duration": float(v.get("duration") or 0), "files": files, "thumb": ""})
        else:
            qs = urllib.parse.urlencode({"key": key, "q": q, "per_page": n, "image_type": "photo", "safesearch": "true",
                                         "orientation": "vertical" if orient == "portrait" else "horizontal", "min_width": 1280})
            d = http_json(f"{base}/?{qs}")
            for p in d.get("hits", []):
                url = p.get("largeImageURL") or p.get("webformatURL")
                if not url:
                    continue
                out.append({"source": "pixabay", "id": str(p["id"]), "kind": "photo", "page_url": p.get("pageURL", ""),
                            "author": p.get("user", ""), "author_url": f"https://pixabay.com/users/{p.get('user','')}-{p.get('user_id','')}/",
                            "license": "Pixabay Content License", "title": p.get("tags", ""), "tags": p.get("tags", ""),
                            "width": p.get("imageWidth") or 0, "height": p.get("imageHeight") or 0, "duration": 0,
                            "download": url, "thumb": p.get("previewURL", "")})
        return out

    def _wikimedia(self, kind, q, orient, n):
        if kind not in ("photo", "video"):
            return []
        filetype = "bitmap" if kind == "photo" else "video"
        base = self.cfg.get("stock.wikimedia_base")
        qs = urllib.parse.urlencode({
            "action": "query", "generator": "search", "gsrnamespace": 6, "gsrsearch": f"{q} filetype:{filetype}",
            "gsrlimit": n, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
            "format": "json", "origin": "*"})
        if kind == "photo":
            qs += "&iiurlwidth=1920"
        d = http_json(f"{base}?{qs}")
        out = []
        for page in (d.get("query", {}).get("pages") or {}).values():
            info = (page.get("imageinfo") or [{}])[0]
            ext = info.get("extmetadata", {})
            lic = (ext.get("LicenseShortName") or {}).get("value", "")
            if not OK_LICENSE.match(lic or ""):
                continue
            mime = str(info.get("mime", "")).lower()
            if kind == "photo":
                if not info.get("thumburl") or not mime.startswith("image/") or "svg" in mime:
                    continue
                url = info["thumburl"]
                width, height = info.get("thumbwidth") or info.get("width") or 0, info.get("thumbheight") or info.get("height") or 0
                download = url
                files = None
            else:
                url = str(info.get("url") or "")
                extension = Path(urllib.parse.urlparse(url).path).suffix.lower()
                try:
                    size = int(info.get("size") or 0)
                    width, height = max(0, int(info.get("width") or 0)), max(0, int(info.get("height") or 0))
                except (TypeError, ValueError):
                    continue
                if (not url or extension not in WIKIMEDIA_VIDEO_EXTENSIONS
                        or not mime.startswith("video/") or size <= 0 or size > MAX_DOWNLOAD):
                    continue
                download = None
                files = [{"w": width, "h": height, "link": url, "size": size, "ext": extension}]
            artist = html.unescape(re.sub(r"<[^>]+>", "", (ext.get("Artist") or {}).get("value", ""))).strip()
            title = re.sub(r"^File:|\.\w+$", "", page.get("title", ""))
            description = html.unescape(re.sub(r"<[^>]+>", "", (ext.get("ImageDescription") or {}).get("value", "")))[:200]
            candidate = {"source": "wikimedia", "id": str(page.get("pageid")), "kind": kind,
                         "page_url": info.get("descriptionurl", ""), "author": artist or "Unknown", "author_url": "",
                         "license": lic, "title": title, "tags": title + " " + description,
                         "width": width, "height": height,
                         "duration": 0, "needs_credit": bool(re.search(r"by", lic, re.I))}
            if kind == "photo":
                candidate.update({"download": download, "thumb": download})
            else:
                candidate.update({"files": files, "thumb": ""})
            out.append(candidate)
        return out

    def _internet_archive(self, kind, q, orient, n, status=None):
        if kind != "video":
            return []
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", q, re.UNICODE)))[:8]
        if not terms:
            return []
        term_query = " OR ".join(
            f'(title:"{term}" OR subject:"{term}" OR description:"{term}")' for term in terms)
        license_query = " OR ".join(f'licenseurl:"{url}"' for url in ARCHIVE_LICENSES)
        query = f"mediatype:movies AND ({term_query}) AND ({license_query})"
        base = self.cfg.get("stock.internet_archive_base").rstrip("/")
        params = [
            ("q", query), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "creator"),
            ("fl[]", "licenseurl"), ("fl[]", "description"), ("rows", str(max(1, min(n, 12)))),
            ("page", "1"), ("output", "json"),
        ]
        result = http_json(f"{base}/advancedsearch.php?{urllib.parse.urlencode(params)}")
        docs = result.get("response", {}).get("docs", [])
        out = []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            identifier = str(doc.get("identifier") or "")
            if identifier in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]{1,200}", identifier):
                continue
            indexed_license = ARCHIVE_LICENSES.get(str(doc.get("licenseurl") or "").strip())
            if not indexed_license:
                continue
            if status:
                status(f"Checking Internet Archive item {identifier} for public license and downloadable video.")
            wait = self.quota.wait_needed("internet_archive")
            if wait > 0 and status:
                status(f"Internet Archive: waiting about {int(wait)} seconds for its request limit.")
            self.quota.acquire("internet_archive")
            metadata = http_json(f"{base}/metadata/{urllib.parse.quote(identifier, safe='')}")
            item = metadata.get("metadata") or {}
            if not isinstance(item, dict):
                continue
            license_url = str(item.get("licenseurl") or "").strip()
            license_name = ARCHIVE_LICENSES.get(license_url)
            if not license_name or item.get("mediatype") != "movies":
                continue
            server = str(metadata.get("server") or metadata.get("d1") or "").lower().rstrip(".")
            if not (server == "archive.org" or server.endswith(".archive.org")):
                continue
            files = []
            for archive_file in metadata.get("files", []):
                if not isinstance(archive_file, dict):
                    continue
                name = str(archive_file.get("name") or "")
                segments = name.split("/")
                if (not name or any(part in ("", ".", "..") for part in segments)
                        or Path(name).suffix.lower() not in ARCHIVE_VIDEO_EXTENSIONS):
                    continue
                try:
                    size = int(archive_file.get("size") or 0)
                except (TypeError, ValueError):
                    continue
                if size > MAX_DOWNLOAD:
                    continue
                path = "/".join(urllib.parse.quote(part, safe="") for part in segments)
                url = f"https://{server}/download/{urllib.parse.quote(identifier, safe='')}/{path}"
                try:
                    width = max(0, int(archive_file.get("width") or item.get("width") or 0))
                    height = max(0, int(archive_file.get("height") or item.get("height") or 0))
                except (TypeError, ValueError):
                    width = height = 0
                files.append({"w": width, "h": height, "link": url, "size": size})
            if not files:
                continue
            files.sort(key=lambda f: (f["h"], f["w"], f["size"]))
            title = clean_untrusted(str(item.get("title") or doc.get("title") or ""), 160)
            creator = item.get("creator") or doc.get("creator") or ""
            if isinstance(creator, list):
                creator = ", ".join(str(value) for value in creator[:3])
            creator = clean_untrusted(str(creator), 120)
            description = clean_untrusted(str(item.get("description") or doc.get("description") or ""), 600)
            license_path = urllib.parse.urlparse(license_url).path.rstrip("/")
            try:
                duration = max(0.0, float(item.get("runtime") or 0))
            except (TypeError, ValueError):
                duration = 0.0
            out.append({
                "source": "internet_archive", "id": identifier, "kind": "video",
                "page_url": f"https://archive.org/details/{urllib.parse.quote(identifier, safe='')}",
                "author": creator or "Unknown", "author_url": "",
                "license": f"{license_name} ({license_url})", "title": title or identifier,
                "tags": f"{title} {description}".strip(),
                "width": max((f["w"] for f in files), default=0),
                "height": max((f["h"] for f in files), default=0),
                "duration": duration, "files": files, "thumb": "",
                "needs_credit": "/licenses/by" in license_path,
            })
            if len(out) >= max(1, min(n, 4)):
                break
        return out

    def search_all(self, queries, orientation, prefer="video", want=8, allow_wiki=False, status=None):
        """Try queries from specific to generic until enough candidates are found. Returns (candidates, warnings)."""
        say = status or (lambda s: None)
        sources = self.sources()
        found, seen, warnings = [], set(), []
        for qi, q in enumerate(queries):
            kinds = ["video", "photo"] if prefer == "video" else ["photo", "video"]
            for kind in kinds:
                for src in sources:
                    if kind != kinds[0] and len(found) >= want and src != "wikimedia":
                        continue
                    if src == "wikimedia" and not (allow_wiki or not self.has_main_source()):
                        continue
                    paused = self._source_pause(src)
                    if paused:
                        msg = f"{src}: temporarily paused after {paused}."
                        if msg not in warnings:
                            warnings.append(msg)
                        continue
                    say(f"Searching {src.replace('_', ' ')} for {kind} matches: {q[:100]}")
                    try:
                        options = {"status": say} if status else {}
                        for c in self.search(src, kind, q, orientation, per_page=12, **options):
                            k = (c["source"], c["id"])
                            if k not in seen:
                                seen.add(k)
                                c["query_rank"] = qi
                                c["query"] = q
                                found.append(c)
                    except (StockError, QuotaExceeded) as e:
                        if isinstance(e, QuotaExceeded):
                            wait = self.quota.wait_needed(src)
                            self._pause_source(src, max(10, wait), str(e))
                        msg = f"{src}: {e}"
                        if msg not in warnings:
                            warnings.append(msg)
            if len(found) >= want:
                break
        by_source = {source: [] for source in sources}
        for candidate in found:
            by_source.setdefault(candidate["source"], []).append(candidate)
        balanced = []
        while any(by_source.values()):
            for source in sources:
                if by_source[source]:
                    balanced.append(by_source[source].pop(0))
        return balanced, warnings

    # --------------------------------------------------------------- download
    def _pick_file(self, cand, target_h):
        files = sorted(cand["files"], key=lambda f: f["h"] or 0)
        ok = [f for f in files if (f["h"] or 0) >= target_h and (f["w"] or 0) >= 0]
        return ok[0] if ok else files[-1]

    def download(self, cand, target_h=1080, status=None):
        folder = self.cfg.cache_dir / "assets"
        folder.mkdir(parents=True, exist_ok=True)
        if cand["kind"] == "video":
            f = self._pick_file(cand, target_h)
            url = f["link"]
            ext = f.get("ext") or Path(urllib.parse.urlparse(url).path).suffix.lower()
            if ext not in WIKIMEDIA_VIDEO_EXTENSIONS:
                ext = ".mp4"
        else:
            url = cand["download"]
            ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
            ext = ext if ext in (".jpg", ".jpeg", ".png", ".webp") else ".jpg"
        name = f"{cand['source']}_{cand['id']}_{cand['kind'][0]}{target_h if cand['kind']=='video' else ''}{ext}"
        dest = folder / name
        if dest.exists() and dest.stat().st_size > 1000:
            if status:
                status(f"Using cached {cand['kind']} from {cand['source']}.")
            return dest
        if status:
            status(f"Downloading {cand['kind']} from {cand['source']}.")
        validate_download_url(url, self.cfg.get("stock.download_hosts"), self.cfg.get("allow_local_sources", False))
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        part = dest.with_suffix(dest.suffix + ".part")
        try:
            opener = urllib.request.build_opener(NoRedirect())
            with opener.open(req, timeout=60) as r, open(part, "wb") as fh:
                ctype = r.headers.get("Content-Type", "")
                if ctype and not (ctype.startswith("video/") or ctype.startswith("image/") or ctype == "application/octet-stream"):
                    raise StockError(f"unexpected content type {ctype}")
                try:
                    expected = int(r.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    expected = 0
                total = 0
                download_started = time.monotonic()
                last_report = time.monotonic()
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD:
                        raise StockError("file is too large")
                    fh.write(chunk)
                    now = time.monotonic()
                    if status and (total // (8 * 1024 * 1024) > (total - len(chunk)) // (8 * 1024 * 1024)
                                   or now - last_report >= 5):
                        size = f"{total / (1024 * 1024):.1f} MB"
                        if expected:
                            size += f" of {expected / (1024 * 1024):.1f} MB"
                            size += f" ({min(100, total * 100 // expected)}%)"
                            speed = total / max(now - download_started, 0.1)
                            remaining = max(0, int((expected - total) / max(speed, 1)))
                            size += f"; about {remaining}s left"
                        status(f"Downloading {cand['source']} media: {size}.")
                        last_report = now
            if status:
                status(f"Download finished from {cand['source']}; validating media.")
            if cand["kind"] == "video":
                info = media.probe(part)
                if not info["has_video"] or info["duration"] <= 0:
                    raise StockError("downloaded video is unreadable")
            else:
                from PIL import Image
                try:
                    with Image.open(part) as im:
                        im.verify()
                except Exception:
                    raise StockError("downloaded image is unreadable")
            part.replace(dest)
        except (urllib.error.URLError, OSError, media.MediaError, ValueError) as e:
            part.unlink(missing_ok=True)
            raise StockError(f"download failed: {e}")
        except StockError:
            part.unlink(missing_ok=True)
            raise
        return dest
