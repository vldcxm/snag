# SNAG

**Share. Pick. Save.**

Download media from social links in the exact format you choose — image stays
image, GIF stays GIF, video stays video, audio stays audio, plus audio
extracted from any video.

**Live:** https://snag-downloader.vercel.app · **Version:** v1.0.2
([releases](https://github.com/vldcxm/snag/releases) ·
[changelog](CHANGELOG.md))

## Why

Every downloader site makes you copy a link, open the site, paste, and wait.
SNAG is share-first: share a post straight to SNAG and the format options are
already loading.

- **Android** — install SNAG as a PWA and it appears in the system share sheet
  (Web Share Target).
- **iPhone** — a one-time 2-block Shortcut puts SNAG in the iOS share sheet
  (Safari has no Web Share Target). The site walks you through it.
- **Fallback** — paste a link, or one-tap Paste from the clipboard.

Sharing opens the format-options page, so you always pick the exact file.

## Supported platforms

Instagram · X · YouTube · TikTok · Pinterest · Reddit · Threads · Facebook

Public posts only. Private, login-only, Close Friends and DRM content cannot
be fetched, and extractors run without user cookies.

## Formats

- **Video** — best quality MP4 plus individual quality options (1080p, 720p, …)
- **Image** — original image files, carousel items individually, cover image
  for videos, and JPG conversion for WebP/AVIF images
- **GIF** — original GIFs stay GIF; silent-MP4 GIFs (X) are converted back to
  a real `.gif`; any video can also be saved as a GIF of its first 15 seconds
- **Audio** — original audio track, or MP3 extracted from a video
- **Subtitles** — SRT download when a video has captions (manual preferred,
  auto captions as fallback)

On iPhone, image/video/GIF saves go through the share sheet so they land in
**Photos**, not Files. Large files download directly from the source CDN
where possible, with a chunked fallback and progress.

## Tech stack

- **Backend** — Python standard-library HTTP server (`app.py`), no framework
- **Extraction** — [yt-dlp](https://github.com/yt-dlp/yt-dlp) for video/audio,
  [gallery-dl](https://github.com/mikf/gallery-dl) for images/carousels, with
  page-metadata fallbacks where extractors need a login
- **Media processing** — FFmpeg (MP3 extraction, GIF conversion, JPG conversion,
  subtitle conversion)
- **Frontend** — one static HTML file with inline CSS/JS, PWA manifest and
  service worker
- **Hosting** — Docker container on Vercel's free (Hobby) tier

## Free-tier notes

SNAG runs on a free plan, and the design respects it:

- A single response is capped at ~4.5 MB, so large single-file media is
  fetched by the browser directly from the source CDN, or in 4 MB chunks
  through `/api/chunk` (CDN-host allowlist) with progress.
- GIF conversion is bounded (first 15 s, capped size/fps, auto-shrink retry).
- Inspect results are cached for 10 minutes so a download does not re-extract.
- Per-IP rate limits on inspect/download.

Some platforms occasionally bot-block datacenter IPs; when that happens SNAG
says so in plain language instead of failing silently.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py        # http://127.0.0.1:8765
```

FFmpeg must be on your PATH. Behind a TLS-intercepting proxy only:
`SNAG_NO_CHECK_CERTIFICATES=1 .venv/bin/python app.py` (never in production).

## Tests

```bash
.venv/bin/python -m unittest discover -s tests
```

## API

| Endpoint | What it does |
| --- | --- |
| `POST /api/inspect` | `{url}` → title, uploader, thumbnail, format options |
| `POST /api/download` | `{url, option_id}` → file, or a direct/chunked CDN handoff for large files |
| `GET /api/chunk?u=…` | one byte-range of a large CDN file |
| `POST /api/shortcut` | shared text → SNAG open URL |
| `GET /api/health` | version + supported platforms |

## Disclaimer

Only download media you own or have permission to download. SNAG does not
bypass private accounts, logins, or DRM.
