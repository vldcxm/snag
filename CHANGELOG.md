# Changelog

Every SNAG change ships as a new version: a new commit on top of the last,
a matching `vX.Y.Z` tag and GitHub Release, in order. Previous versions are
never rewritten or force-pushed — their code stays intact under their tag.

## v1.0.4 — 2027-01-01

- Videos are always H.264/AAC MP4 (faststart): VP9-in-MP4 files broke
  After Effects, WhatsApp sending and iOS Photos saving
- Removed the download size cap

## v1.0.3 — 2027-01-01

Full code audit fixes (design unchanged):
- Large-file downloads no longer silently drop to a lower quality
- File extension stays honest (only the .mpeg mislabel is corrected)
- Chunk proxy validates ranges; incomplete downloads now error instead
  of saving a truncated file
- Correct plain-language errors (copyright/age no longer misreported)
- Subtitles always deliver a real .srt
- Platform detection anchored to real hostnames (t.co/fb.com added)
- Carousel items get distinct filenames; one download at a time
- Bounded rate-limit/cache memory; service worker caches only good pages
- Pinned yt-dlp/gallery-dl versions

## v1.0.2 — 2027-01-01

- Fix downloads saving as ".mpeg": files are re-wrapped with the correct
  type/extension before saving, whatever the source CDN claims

## v1.0.1 — 2027-01-01

- Buy Me a Coffee support link in the footer (buymeacoffee.com/vldcxm)
- No design or functionality changes

## v1.0.0 — 2027-01-01

First public release on GitHub.

- 8 platforms: Instagram, X, YouTube, TikTok, Pinterest, Reddit, Threads,
  Facebook — floating right-to-left chips row naming all of them
- Formats: video qualities (MP4), original images + JPG conversion for
  WebP/AVIF, GIF (original, X silent-MP4 restored, first-15s from any video),
  MP3 from video, original audio, Subtitles SRT
- Share-first: Android PWA share target, iPhone 2-block Shortcut, paste fallback
- iPhone saves land in Photos via the share sheet; large files download
  direct-from-CDN first with a chunked fallback and progress
- Plain-language errors for private/deleted/blocked/unsupported links
- Free-tier hardened (Vercel Hobby): inspect caching, bounded GIF conversion,
  per-IP rate limits
- Version reported by `/api/health`

### Before v1.0.0 (pre-release, 2026-12-31 → 2027-01-01)

Built and deployed in steps, in this order:

1. Prototype: Instagram/X/YouTube/TikTok, share-first format options
2. Deployed to Vercel; Pinterest support added
3. Download-experience fix: Photos save, large files, clear errors
4. Reddit/Threads/Facebook support; JPG convert, subtitles, GIF-from-video
5. Free-plan hardening; floating platform chips
6. Code published to GitHub as `vldcxm/snag`
