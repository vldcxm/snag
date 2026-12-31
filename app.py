#!/usr/bin/env python3
"""Share-first media downloader for Instagram, X, YouTube and TikTok.

Public media only. No private/login bypass: extractors run without cookies.
Users should only download media they own or have permission to download.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.0.4"

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024 * 1024  # no practical cap
# Vercel Functions cap response bodies at 4.5 MB; larger files fall back to a
# direct source-CDN link instead of a broken/truncated download.
RESPONSE_LIMIT_BYTES = int(float(os.environ.get(
    "SNAG_RESPONSE_LIMIT_MB", "4.4" if os.environ.get("VERCEL") else "500")) * 1024 * 1024)
USER_AGENT = "Mozilla/5.0 (compatible; SharePickSave/0.1)"

import threading
import time
_RATE = {}
_RATE_LOCK = threading.Lock()


def rate_limited(ip, bucket, limit, window=600):
    now = time.time()
    with _RATE_LOCK:
        hits = [t for t in _RATE.get((ip, bucket), []) if now - t < window]
        hits.append(now)
        _RATE[(ip, bucket)] = hits
        if len(_RATE) > 5000:  # prune expired buckets, keep memory bounded
            for k in [k for k, v in _RATE.items() if not v or now - v[-1] >= window]:
                del _RATE[k]
        return len(hits) > limit

PLATFORMS = {
    "instagram": ("Instagram", ("instagram.com", "instagr.am")),
    "x": ("X", ("x.com", "twitter.com", "t.co")),
    "youtube": ("YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com")),
    "tiktok": ("TikTok", ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com")),
    # Named in the floating chips row per Amrit, 2027-01-01.
    "pinterest": ("Pinterest", ("pinterest.com", "pin.it", "pinterest.co.uk", "pinterest.ca",
                        "pinterest.com.au", "pinterest.de", "pinterest.fr",
                        "pinterest.es", "pinterest.it", "pinterest.jp",
                        "pinterest.nz", "pinterest.ie", "pinterest.ch",
                        "pinterest.at", "pinterest.be", "pinterest.nl",
                        "pinterest.se", "pinterest.dk", "pinterest.no",
                        "pinterest.fi", "pinterest.pt", "pinterest.pl",
                        "pinterest.mx", "pinterest.cl", "pinterest.co",
                        "pinterest.kr", "pinterest.ph", "pinterest.id",
                        "pinterest.th", "pinterest.vn", "pinterest.tw",
                        "pinterest.hk", "pinterest.sg", "pinterest.my")),
    
    "reddit": ("Reddit", ("reddit.com", "redd.it")),
    "threads": ("Threads", ("threads.net", "threads.com")),
    "facebook": ("Facebook", ("facebook.com", "fb.watch", "fb.com")),
}
IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "avif"}
AUDIO_EXTS = {"mp3", "m4a", "aac", "ogg", "opus", "wav", "flac"}
# Keep in sync with the MIME map in static/index.html.
MIME_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "avif": "image/avif", "gif": "image/gif",
    "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac",
    "ogg": "audio/ogg", "opus": "audio/opus", "wav": "audio/wav",
    "flac": "audio/flac", "srt": "application/x-subrip",
}
# Hosts the chunked large-file proxy may fetch from: the CDNs behind the
# supported platforms only, never arbitrary URLs.
CHUNK_HOSTS = ("googlevideo.com", "pinimg.com", "cdninstagram.com", "fbcdn.net",
               "twimg.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokv.com",
               "ytimg.com", "ggpht.com", "redd.it", "redditmedia.com")
URL_RE = re.compile(r"https?://[^\s<>\"']+")


def detect_platform(url):
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except ValueError:
        return None
    for key, (_label, domains) in PLATFORMS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return key
    return None


def extract_supported_url(text):
    """Pull the first supported URL out of shared text (captions included)."""
    if not text:
        return None, None
    for match in URL_RE.finditer(str(text)):
        url = match.group(0).rstrip(").,!?;:]}'\"")
        platform = detect_platform(url)
        if platform:
            return url, platform
    return None, None


def friendly_error(raw):
    """Plain-language reason for an extractor failure; never dump raw errors."""
    text = (raw or "").lower()
    if any(s in text for s in ("not a bot", "confirm you are not", "captcha", "unusual traffic")):
        return "The platform is blocking the server right now. Wait a few minutes and try the same link again."
    if any(s in text for s in ("confirm your age", "age-restricted", "age restricted",
                               "inappropriate for some users")):
        return "This post is age-restricted, so it can't be fetched without an account."
    if any(s in text for s in ("copyright", "not available in your country",
                               "blocked in your country", "geo")):
        return "This media is blocked in the server's region or by copyright, so it can't be fetched."
    if any(s in text for s in ("private", "login", "log in", "sign in",
                               "members only", "join this channel", "close friends")):
        return "This post is private or login-only, so it can't be downloaded. Only public posts work."
    if any(s in text for s in ("404", "not found", "removed", "deleted",
                               "does not exist", "no longer available", "unavailable")):
        return "This post looks deleted or removed — the link doesn't lead to media anymore."
    if "live" in text and ("upcoming" in text or "not started" in text or "premiere" in text):
        return "That stream hasn't started yet. Try again after it airs."
    if any(s in text for s in ("429", "rate", "too many requests", "403", "forbidden", "blocked")):
        return "The platform is blocking the server right now. Wait a few minutes and try the same link again."
    if any(s in text for s in ("timed out", "timeout", "connection", "network", "eof occurred")):
        return "The connection to the platform timed out. Check the link and try again."
    if any(s in text for s in ("unsupported url", "no video formats", "no media", "no formats")):
        return "No downloadable media was found at that link. Share the post itself, not a profile or board page."
    return "Couldn't read that post. It may be private, deleted, or the platform is blocking the server right now."


def human_size(n):
    if not n:
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


def _option(kind, label, ext, action, item_index, seed_extra="", **internal):
    # Signed CDN URLs and approximate sizes change between extractions, so
    # neither may seed the ID: download re-inspects and matches by this ID.
    seed = f"{item_index}|{kind}|{ext}|{action}|{internal.get('format_id','')}|{seed_extra}"
    opt = {
        "id": hashlib.sha1(seed.encode()).hexdigest()[:16],
        "kind": kind,
        "label": label,
        "ext": ext,
        "action": action,
        "_item_index": item_index,
    }
    opt.update(internal)
    return opt


def _is_video(fmt):
    return fmt.get("vcodec") not in (None, "none")


def _is_audio(fmt):
    return fmt.get("acodec") not in (None, "none")


def _subtitle_options(item, info, prefix, idx):
    """One SRT option: manual captions preferred, auto captions as fallback."""
    for source, key in (("manual", "subtitles"), ("auto", "automatic_captions")):
        subs = item.get(key) or info.get(key) or {}
        if not subs:
            continue
        langs = [l for l in subs if not l.endswith("-orig")]
        pick = next((l for l in ("en", "en-US", "en-GB", "hi", "hi-IN") if l in langs),
                    langs[0] if langs else None)
        if pick:
            label = prefix + f"Subtitles SRT ({pick.upper()}" + \
                (", auto)" if source == "auto" else ")")
            return [_option("subtitle", label, "srt", "subtitle", idx,
                            seed_extra=f"{source}:{pick}",
                            _sub_lang=pick, _sub_source=source)]
    return []


def build_options(info, platform):
    """Turn extractor info into grouped download options (internal fields kept)."""
    entries = [e for e in (info.get("entries") or []) if e] or [info]
    multi = len(entries) > 1
    options = []
    for idx, item in enumerate(entries[:20]):
        prefix = f"Item {idx + 1} · " if multi else ""
        formats = [f for f in (item.get("formats") or []) if f]
        item_ext = (item.get("ext") or "").lower()
        duration = item.get("duration") or info.get("duration")
        video_fmts = [f for f in formats if _is_video(f)]
        audio_fmts = [f for f in formats if _is_audio(f) and not _is_video(f)]
        gif_fmts = [f for f in formats if (f.get("ext") or "").lower() == "gif"]
        image_fmts = [f for f in formats if (f.get("ext") or "").lower() in IMAGE_EXTS]

        # True GIF source stays a GIF.
        if item_ext == "gif" or gif_fmts:
            fmt = gif_fmts[0] if gif_fmts else {}
            options.append(_option("gif", prefix + "GIF (original)", "gif", "yt", idx,
                                   format_id=fmt.get("format_id") or "best"))
        # X stores GIFs as silent MP4s; give back a real .gif for gif-like media.
        gif_like = platform == "x" and video_fmts and not audio_fmts and (not duration or duration <= 60)
        if gif_like and item_ext != "gif":
            options.append(_option("gif", prefix + "GIF", "gif", "gif_convert", idx,
                                   format_id="best"))
        elif video_fmts and item_ext != "gif":
            # GIF made from the video clip (first 30 seconds).
            options.append(_option("gif", prefix + "GIF (first 15s)", "gif",
                                   "gif_convert", idx,
                                   format_id="best[height<=480]/best"))

        if video_fmts:
            heights = sorted({f["height"] for f in video_fmts if f.get("height")}, reverse=True)
            progressive = [f for f in video_fmts if _is_audio(f) and f.get("url")
                           and str(f.get("vcodec") or "").startswith("avc1")]
            best_prog = max(progressive, key=lambda f: f.get("height") or 0, default=None)
            max_h = max(heights) if heights else None
            options.append(_option("video", prefix + "Best quality MP4", "mp4", "yt", idx,
                                   format_id="bv*[vcodec^=avc1]+ba[ext=m4a]/bv*[vcodec^=avc1]+ba/bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b",
                                   # Only shortcut to the CDN when it truly is
                                   # the best quality — never silently drop.
                                   direct_url=(best_prog or {}).get("url")
                                   if best_prog and best_prog.get("height") == max_h else None,
                                   _approx_size=(best_prog or {}).get("filesize")
                                   or (best_prog or {}).get("filesize_approx")))
            for h in heights[:6]:
                approx = max((f.get("filesize") or f.get("filesize_approx") or 0)
                             for f in video_fmts if f.get("height") == h)
                prog = max((f for f in progressive if (f.get("height") or 0) == h),
                           key=lambda f: f.get("height") or 0, default=None)
                label = prefix + f"{h}p MP4" + (f" · ~{human_size(approx)}" if approx else "")
                options.append(_option(
                    "video", label, "mp4", "yt", idx,
                    format_id=f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}][vcodec^=avc1]+ba/bv*[height<={h}][ext=mp4]+ba[ext=m4a]/bv*[height<={h}]+ba/b[height<={h}]",
                    direct_url=(prog or {}).get("url"), _approx_size=approx or None))

        # Direct image media (photo posts / carousel items).
        direct_images = []
        if item_ext in IMAGE_EXTS and item.get("url"):
            direct_images.append((item["url"], item_ext))
        for f in image_fmts:
            if f.get("url"):
                direct_images.append((f["url"], (f.get("ext") or "jpg").lower()))
        seen = set()
        for n, (url, ext) in enumerate(direct_images):
            if url in seen:
                continue
            seen.add(url)
            options.append(_option("image", prefix + f"Image {ext.upper()}", ext, "direct", idx,
                                   seed_extra=str(n), direct_url=url))
            if ext in ("webp", "avif"):
                options.append(_option("image", prefix + "Image JPG (converted)", "jpg",
                                       "jpg_convert", idx, seed_extra=f"{n}jpg",
                                       direct_url=url))

        # Cover/thumbnail image for video posts.
        thumbs = [t for t in (item.get("thumbnails") or []) if t.get("url")]
        if thumbs and video_fmts:
            best_thumb = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
            ext = Path(urllib.parse.urlparse(best_thumb["url"]).path).suffix.lstrip(".").lower()
            ext = ext if ext in IMAGE_EXTS else "jpg"
            options.append(_option("image", prefix + "Cover image", ext, "direct", idx,
                                   direct_url=best_thumb["url"]))

        if audio_fmts or any(_is_audio(f) for f in formats):
            options.append(_option("audio", prefix + "Audio MP3 (from video)" if video_fmts
                                   else prefix + "Audio MP3", "mp3", "audio_mp3", idx,
                                   format_id="ba/b"))
            if audio_fmts:
                best_audio = max(audio_fmts, key=lambda f: f.get("abr") or f.get("tbr") or 0)
                ext = (best_audio.get("ext") or "m4a").lower()
                options.append(_option("audio", prefix + f"Original audio {ext.upper()}", ext,
                                       "yt", idx, format_id=best_audio.get("format_id") or "ba",
                                       direct_url=best_audio.get("url"),
                                       _approx_size=best_audio.get("filesize") or best_audio.get("filesize_approx")))
        elif item_ext in AUDIO_EXTS and item.get("url"):
            options.append(_option("audio", prefix + f"Audio {item_ext.upper()}", item_ext,
                                   "direct", idx, direct_url=item["url"]))

        if video_fmts:
            options.extend(_subtitle_options(item, info, prefix, idx))
    return options


def _yt_opts(base):
    # Local-dev escape hatch for TLS-intercepting proxies whose CA yt-dlp's
    # bundled certifi store does not know. Never set this in production.
    if os.environ.get("SNAG_NO_CHECK_CERTIFICATES") == "1":
        base["nocheckcertificate"] = True
    return base


def _gallery_dl_media(url):
    exe = shutil.which("gallery-dl") or str(ROOT / ".venv" / "bin" / "gallery-dl")
    if not Path(exe).exists() and not shutil.which("gallery-dl"):
        return []
    env = dict(os.environ)
    if env.get("SSL_CERT_FILE"):
        env.setdefault("REQUESTS_CA_BUNDLE", env["SSL_CERT_FILE"])
    try:
        proc = subprocess.run([exe, "-j", url], capture_output=True, text=True, timeout=40, env=env)
        data = json.loads(proc.stdout or "[]")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return []
    found, seen = [], set()

    def walk(node):
        if isinstance(node, str) and node.startswith("http"):
            ext = Path(urllib.parse.urlparse(node).path).suffix.lstrip(".").lower()
            if ext in IMAGE_EXTS | AUDIO_EXTS | {"mp4", "webm", "gif"} and node not in seen:
                seen.add(node)
                found.append((node, ext))
        elif isinstance(node, (list, tuple)):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for key in ("url", "image", "video"):
                if key in node:
                    walk(node[key])

    walk(data)
    return found


def _fetch_page(url):
    """Fetch a post page's HTML for the og-tag fallbacks (shared helper)."""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
                      "Mobile/15E148 Safari/604.1",
        "Accept-Language": "en-US,en;q=0.9",
    })
    ctx = None
    if os.environ.get("SNAG_NO_CHECK_CERTIFICATES") == "1":
        import ssl
        ctx = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=25, context=ctx) as resp:
            return resp.read(3_000_000).decode("utf-8", "ignore").replace("\\/", "/")
    except Exception:
        return ""


def _pin_page_image(url):
    """Photo-pin fallback: read the pin page's own image tags.

    yt-dlp only handles video pins and gallery-dl sometimes gets blocked,
    so for photo pins pull the original image URL from the page HTML
    (embedded JSON "orig" entry first, then og:image, upgraded to the
    /originals/ copy when the tag only carries a resized one).
    """
    html = _fetch_page(url)
    if not html:
        return []
    candidates = re.findall(
        r'"orig"\s*:\s*\{[^}]*?"url"\s*:\s*"(https://i\.pinimg\.com/[^"]+)"', html)
    candidates += re.findall(
        r'property="og:image"[^>]*content="(https://i\.pinimg\.com/[^"]+)"', html)
    candidates += re.findall(
        r'content="(https://i\.pinimg\.com/[^"]+)"[^>]*property="og:image"', html)
    for cand in candidates:
        cand = cand.split("?")[0]
        cand = re.sub(r"/\d+x\d*/", "/originals/", cand)
        cand = re.sub(r"/\d+x/", "/originals/", cand)
        ext = Path(urllib.parse.urlparse(cand).path).suffix.lstrip(".").lower()
        if ext in IMAGE_EXTS | {"gif"}:
            return [(cand, ext)]
    return []


def _og_page_media(url):
    """Fallback for silent platforms whose extractors need login: the post
    page's own og:video / og:image tags."""
    html = _fetch_page(url)
    if not html:
        return [].replace("&amp;", "&")
    for prop, exts in (("og:video", {"mp4", "mov", "webm"}),
                       ("og:image", IMAGE_EXTS | {"gif"})):
        found = re.findall(
            rf'property="{prop}"[^>]*content="(https://[^"]+)"', html)
        found += re.findall(
            rf'content="(https://[^"]+)"[^>]*property="{prop}"', html)
        for cand in found:
            ext = Path(urllib.parse.urlparse(cand).path).suffix.lstrip(".").lower()
            if ext in exts:
                return [(cand, ext)]
            if prop == "og:video":
                return [(cand, "mp4")]
    return []


_INSPECT_CACHE = {}
_INSPECT_CACHE_TTL = 600  # seconds; signed CDN URLs stay valid this long


def inspect_url(url):
    """Return (public_payload, internal_options, info). Raises ValueError with a user message."""
    url, platform = extract_supported_url(url)
    if url:
        hit = _INSPECT_CACHE.get(url)
        if hit and time.time() - hit[0] < _INSPECT_CACHE_TTL:
            return hit[1]
    if not url:
        raise ValueError("That link isn't supported. Share a post link from Instagram, X, YouTube, TikTok, Pinterest, Reddit, Threads or Facebook.")
    info, yt_error = None, None
    try:
        import yt_dlp
        opts = _yt_opts({"quiet": True, "no_warnings": True, "skip_download": True,
                         "socket_timeout": 25, "noplaylist": False, "playlistend": 20})
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # extractor errors vary by platform
        yt_error = str(exc)

    options = build_options(info, platform) if info else []
    if not options:
        media = _gallery_dl_media(url)
        if not media and platform == "pinterest":
            media = _pin_page_image(url)
        if not media and platform in ("threads", "facebook", "reddit"):
            media = _og_page_media(url)
        if media:
            entries = [{"url": u, "ext": ext, "formats": []} for u, ext in media[:20]]
            info = {"title": f"{PLATFORMS[platform][0] or 'Shared'} media", "entries": entries}
            options = []
            for idx, (u, ext) in enumerate(media[:20]):
                kind = "image" if ext in IMAGE_EXTS else "audio" if ext in AUDIO_EXTS else \
                    "gif" if ext == "gif" else "video"
                label = (f"Item {idx + 1} · " if len(media) > 1 else "") + \
                    f"{kind.capitalize()} {ext.upper()}"
                options.append(_option(kind, label, ext, "direct", idx, direct_url=u))
    if not options:
        raise ValueError(friendly_error(yt_error))

    entries = [e for e in (info.get("entries") or []) if e] or [info]
    first = entries[0]
    public_options = [{k: v for k, v in o.items() if not k.startswith("_") and k != "direct_url"
                       and k != "format_id"} for o in options]
    payload = {
        "platform": platform,
        "platform_label": PLATFORMS[platform][0],
        "url": url,
        "title": info.get("title") or first.get("title") or "Shared media",
        "uploader": info.get("uploader") or first.get("uploader") or info.get("channel"),
        "thumbnail": info.get("thumbnail") or first.get("thumbnail"),
        "duration": info.get("duration") or first.get("duration"),
        "item_count": len(entries),
        "options": public_options,
    }
    result = (payload, options, info)
    while len(_INSPECT_CACHE) > 200:
        _INSPECT_CACHE.pop(next(iter(_INSPECT_CACHE)))
    _INSPECT_CACHE[url] = (time.time(), result)
    return result


def _safe_name(title):
    name = re.sub(r"[^\w\- ]+", "", title or "media", flags=re.UNICODE).strip()
    return (name[:80] or "media").replace(" ", "_")


def prepare_download(url, option_id, payload=None, option=None):
    """Download the chosen option to a temp dir. Returns (path, filename, tmpdir)."""
    if payload is None or option is None:
        payload, options, _info = inspect_url(url)
        option = next((o for o in options if o["id"] == option_id), None)
    if not option:
        raise ValueError("That format is no longer available. Share the link again and retry.")
    tmpdir = tempfile.mkdtemp(prefix="sharepick-")
    base = _safe_name(payload["title"])
    if (payload.get("item_count") or 1) > 1:
        base = f"{base}-{option['_item_index'] + 1}"
    try:
        if option["action"] in ("direct", "jpg_convert"):
            req = urllib.request.Request(option["direct_url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read(MAX_DOWNLOAD_BYTES + 1)
            if len(data) > MAX_DOWNLOAD_BYTES:
                raise ValueError("That file is too large to fetch.")
            if option["action"] == "jpg_convert":
                src = Path(tmpdir) / "source.img"
                src.write_bytes(data)
                jpg = Path(tmpdir) / f"{base}.jpg"
                proc = subprocess.run(
                    ["ffmpeg", "-y", "-i", str(src), "-q:v", "2", str(jpg)],
                    capture_output=True, text=True, timeout=120)
                if proc.returncode != 0 or not jpg.exists():
                    raise ValueError("Could not convert that image to JPG. Try the original format.")
                return jpg, jpg.name, tmpdir
            path = Path(tmpdir) / f"{base}.{option['ext']}"
            path.write_bytes(data)
            return path, path.name, tmpdir

        import yt_dlp
        opts = _yt_opts({
            "quiet": True, "no_warnings": True, "socket_timeout": 30,
            "retries": 2, "fragment_retries": 2,
            "outtmpl": str(Path(tmpdir) / "media.%(ext)s"),
            "format": option.get("format_id") or "best",
            "playlist_items": str(option["_item_index"] + 1),
        })
        if option["action"] == "subtitle":
            opts.update({
                "skip_download": True,
                "ignore_no_formats_error": True,
                "writesubtitles": option.get("_sub_source") == "manual",
                "writeautomaticsub": option.get("_sub_source") == "auto",
                "subtitleslangs": [option.get("_sub_lang") or "en"],
                "subtitlesformat": "srt/vtt/best",
                "postprocessors": [{"key": "FFmpegSubtitlesConvertor", "format": "srt"}],
            })
        if option["action"] == "gif_convert":
            # Video-only is fine for a GIF; "best" alone fails when a post
            # has no combined audio+video format.
            opts["format"] = "bv*[height<=480][ext=mp4]/bv*[height<=480]/bv*/best"
        if option["kind"] == "video":
            opts["merge_output_format"] = "mp4"
        if option["action"] == "audio_mp3":
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio",
                                       "preferredcodec": "mp3", "preferredquality": "192"}]
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([payload["url"]])
        files = [p for p in Path(tmpdir).iterdir() if p.is_file()]
        if not files:
            raise ValueError("Download finished but no file was produced. Try another format.")
        if option["action"] == "subtitle":
            srt = [p for p in files if p.suffix.lower() == ".srt"]
            if not srt:  # convert whatever caption file arrived to real SRT
                other = max(files, key=lambda p: p.stat().st_size)
                conv = Path(tmpdir) / "subs.srt"
                proc = subprocess.run(["ffmpeg", "-y", "-i", str(other), str(conv)],
                                      capture_output=True, text=True, timeout=60)
                if proc.returncode != 0 or not conv.exists():
                    raise ValueError("Could not make subtitles for that video.")
                srt = [conv]
            src = srt[0]
        else:
            src = max(files, key=lambda p: p.stat().st_size)
        if option["action"] == "gif_convert":
            gif = Path(tmpdir) / f"{base}.gif"
            # Bounded for the free plan: short clip, capped size/fps, and a
            # smaller second pass if the first is still over the send limit.
            for seconds, fps, width in ((15, 10, 320), (10, 8, 240)):
                proc = subprocess.run(
                    ["ffmpeg", "-y", "-i", str(src), "-t", str(seconds),
                     "-vf", f"fps={fps},scale='min({width},iw)':-2:flags=lanczos",
                     str(gif)],
                    capture_output=True, text=True, timeout=120)
                if proc.returncode != 0 or not gif.exists():
                    raise ValueError("Could not convert that GIF. Try the MP4 option instead.")
                if gif.stat().st_size <= RESPONSE_LIMIT_BYTES:
                    return gif, gif.name, tmpdir
            raise ValueError("That clip makes a GIF too large to send here. "
                             "Try the MP4 option instead.")
        if option["kind"] == "video":
            final = Path(tmpdir) / f"{base}.mp4"
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name,pix_fmt",
                 "-of", "csv=p=0", str(src)],
                capture_output=True, text=True, timeout=60)
            codec = probe.stdout.strip()
            if codec.startswith("h264") and "yuv420p" in codec:
                cmd = ["ffmpeg", "-y", "-i", str(src), "-c", "copy",
                       "-movflags", "+faststart", str(final)]
            else:
                # VP9/HEVC/etc. in an MP4 breaks After Effects, WhatsApp
                # and iOS Photos — recode to H.264/AAC.
                cmd = ["ffmpeg", "-y", "-i", str(src),
                       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast",
                       "-crf", "20", "-c:a", "aac", "-movflags", "+faststart",
                       str(final)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
            if proc.returncode != 0 or not final.exists():
                raise ValueError("Could not convert that video to a compatible MP4.")
            return final, final.name, tmpdir
        final = Path(tmpdir) / f"{base}.{src.suffix.lstrip('.')}"
        src.rename(final)
        return final, final.name, tmpdir
    except ValueError:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise ValueError(friendly_error(str(exc)))


def _chunkable(direct_url):
    host = (urllib.parse.urlparse(direct_url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in CHUNK_HOSTS)


def resolve_download(url, option_id):
    """Return ('file', path, filename, tmpdir), ('chunked', cdn_url, filename, None)
    or ('direct', cdn_url, filename, None).

    Files too large for one hosting response are fetched by the browser in
    chunks through /api/chunk when a single-file CDN URL exists, instead of
    failing, truncating, or opening a raw CDN page.
    """
    payload, options, _info = inspect_url(url)
    option = next((o for o in options if o["id"] == option_id), None)
    if not option:
        raise ValueError("That format is no longer available. Share the link again and retry.")
    _base = _safe_name(payload["title"])
    if (payload.get("item_count") or 1) > 1:
        _base = f"{_base}-{option['_item_index'] + 1}"
    filename = f"{_base}.{option['ext']}"
    approx = option.get("_approx_size")
    if option.get("direct_url") and approx and approx > RESPONSE_LIMIT_BYTES:
        kind = "chunked" if _chunkable(option["direct_url"]) else "direct"
        return kind, option["direct_url"], filename, None
    path, filename, tmpdir = prepare_download(url, option_id, payload, option)
    if path.stat().st_size > RESPONSE_LIMIT_BYTES:
        if option.get("direct_url"):
            shutil.rmtree(tmpdir, ignore_errors=True)
            kind = "chunked" if _chunkable(option["direct_url"]) else "direct"
            return kind, option["direct_url"], filename, None
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise ValueError(
            "That quality is too large to send in one piece here. "
            "Pick a lower quality (like 720p or 480p) or the MP3 option.")
    return "file", path, filename, tmpdir


class Handler(BaseHTTPRequestHandler):
    server_version = f"SNAG/{VERSION}"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 65536:
            raise ValueError("Request too large.")
        return json.loads(self.rfile.read(length) or b"{}")

    def _static(self, name, content_type):
        path = (STATIC / name).resolve()
        if STATIC.resolve() not in path.parents or not path.is_file():
            return self._json({"error": "Not found"}, 404)
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        # Free-plan bandwidth: cache icons/manifest hard, never the page/SW.
        cache = ("public, max-age=604800, immutable"
                 if name.startswith("icon") or name == "manifest.webmanifest"
                 else "no-cache")
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _chunk(self):
        """Proxy one byte-range of a large CDN file (each response < host cap)."""
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        target = (qs.get("u") or [""])[0]
        if not _chunkable(target):
            return self._json({"error": "That file can't be fetched in pieces."}, 400)
        range_hdr = self.headers.get("Range") or "bytes=0-3999999"
        m = re.match(r"bytes=(\d+)-(\d*)", range_hdr)
        start = int(m.group(1)) if m else 0
        end = int(m.group(2)) if m and m.group(2) else start + 3_999_999
        if end < start:
            return self._json({"error": "Bad range."}, 400)
        end = min(end, start + 3_999_999)
        req = urllib.request.Request(target, headers={
            "User-Agent": USER_AGENT, "Range": f"bytes={start}-{end}"})
        ctx = None
        if os.environ.get("SNAG_NO_CHECK_CERTIFICATES") == "1":
            import ssl
            ctx = ssl._create_unverified_context()
        try:
            with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
                total = None
                crange = resp.headers.get("Content-Range") or ""
                tm = re.search(r"/(\d+)\s*$", crange)
                if tm:
                    total = int(tm.group(1))
                elif resp.headers.get("Content-Length"):
                    total = int(resp.headers["Content-Length"])
                if resp.status == 200 and start:
                    # Upstream ignored Range: skip to the offset ourselves.
                    remaining = start
                    while remaining > 0:
                        skipped = resp.read(min(262144, remaining))
                        if not skipped:
                            break
                        remaining -= len(skipped)
                body = resp.read(end - start + 1)
                ctype = resp.headers.get("Content-Type") or "application/octet-stream"
        except Exception as exc:
            return self._json({"error": friendly_error(str(exc))}, 502)
        if total and start >= total:
            return self._json({"error": "That part is beyond the file."}, 416)
        self.send_response(206 if total else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        if total:
            self.send_header("Content-Range",
                             f"bytes {start}-{start + len(body) - 1}/{total}")
            self.send_header("X-Total-Size", str(total))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urllib.parse.urlparse(self.path).path
        if route in ("/", "/share"):
            return self._static("index.html", "text/html; charset=utf-8")
        if route == "/manifest.webmanifest":
            return self._static("manifest.webmanifest", "application/manifest+json")
        if route == "/sw.js":
            return self._static("sw.js", "text/javascript")
        if route.startswith("/static/"):
            name = route[len("/static/"):]
            types = {".png": "image/png", ".svg": "image/svg+xml", ".css": "text/css",
                     ".js": "text/javascript", ".html": "text/html; charset=utf-8"}
            return self._static(name, types.get(Path(name).suffix, "application/octet-stream"))
        if route == "/api/chunk":
            return self._chunk()
        if route == "/api/health":
            try:
                import yt_dlp
                yt_version = yt_dlp.version.__version__
            except Exception:
                yt_version = None
            return self._json({"ok": True, "version": VERSION, "yt_dlp": yt_version,
                               "ffmpeg": bool(shutil.which("ffmpeg")),
                               "platforms": [v[0] for v in PLATFORMS.values() if v[0]]})
        return self._json({"error": "Not found"}, 404)

    def do_POST(self):
        route = urllib.parse.urlparse(self.path).path
        try:
            data = self._body_json()
            ip = (self.headers.get("X-Forwarded-For") or self.client_address[0]).split(",")[0].strip()
            if route == "/api/inspect":
                if rate_limited(ip, "inspect", 60):
                    return self._json({"error": "Too many requests. Wait a few minutes."}, 429)
                payload, _opts, _info = inspect_url(data.get("url") or data.get("text") or "")
                return self._json(payload)
            if route == "/api/shortcut":
                url, _platform = extract_supported_url(data.get("url") or data.get("text") or "")
                if not url:
                    raise ValueError("No supported link found in the shared text.")
                proto = self.headers.get("X-Forwarded-Proto", "http")
                host = self.headers.get("Host", "localhost")
                open_url = f"{proto}://{host}/?url={urllib.parse.quote(url, safe='')}"
                return self._json({"open_url": open_url})
            if route == "/api/download":
                if rate_limited(ip, "download", 40):
                    return self._json({"error": "Too many downloads. Wait a few minutes."}, 429)
                kind, path, filename, tmpdir = resolve_download(
                    data.get("url", ""), data.get("option_id", ""))
                ext = Path(filename).suffix.lstrip(".").lower()
                if kind in ("direct", "chunked"):
                    return self._json({"direct_url": path, "filename": filename,
                                       "chunked": kind == "chunked", "ext": ext,
                                       "mime": MIME_TYPES.get(ext, "application/octet-stream")})
                try:
                    body = path.read_bytes()
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
                self.send_response(200)
                self.send_header("Content-Type",
                                 MIME_TYPES.get(ext, "application/octet-stream"))
                self.send_header("Content-Disposition",
                                 f"attachment; filename*=UTF-8''{urllib.parse.quote(filename)}")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            return self._json({"error": "Not found"}, 404)
        except ValueError as exc:
            return self._json({"error": str(exc)}, 400)
        except Exception as exc:
            return self._json({"error": f"Something failed: {str(exc)[:200]}"}, 500)


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))
    print(f"SharePickSave on http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()
