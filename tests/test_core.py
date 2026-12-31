import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app


class ShareParsing(unittest.TestCase):
    def test_extracts_url_from_shared_caption_text(self):
        text = "Check this out https://www.tiktok.com/@a/video/123?_t=xyz&_r=1 wow"
        url, platform = app.extract_supported_url(text)
        self.assertEqual(platform, "tiktok")
        self.assertTrue(url.startswith("https://www.tiktok.com/@a/video/123"))

    def test_supported_platforms(self):
        for url, expected in [
            ("https://www.instagram.com/reel/abc/", "instagram"),
            ("https://x.com/user/status/123", "x"),
            ("https://youtu.be/abc123", "youtube"),
            ("https://vm.tiktok.com/abc/", "tiktok"),
            ("https://in.pinterest.com/pin/123456789/", "pinterest"),
            ("https://www.pinterest.co.uk/pin/123456789/", "pinterest"),
            ("https://pin.it/abc123", "pinterest"),
            ("https://www.reddit.com/r/pics/comments/abc/title/", "reddit"),
            ("https://www.threads.net/@user/post/abc", "threads"),
            ("https://www.facebook.com/watch?v=123", "facebook"),
            ("https://fb.watch/abc123/", "facebook"),
        ]:
            self.assertEqual(app.extract_supported_url(url)[1], expected)
        self.assertEqual(app.extract_supported_url("https://www.snapchat.com/add/x"), (None, None))
        self.assertEqual(app.extract_supported_url("https://evil-youtube.com.evil.com/x"), (None, None))


class FriendlyErrors(unittest.TestCase):
    def test_plain_language_reasons(self):
        self.assertIn("private", app.friendly_error("ERROR: [Instagram] login required"))
        self.assertIn("deleted", app.friendly_error("HTTP Error 404: Not Found"))
        self.assertIn("blocking", app.friendly_error("HTTP Error 403: Forbidden"))
        self.assertIn("No downloadable media", app.friendly_error("Unsupported URL"))
        self.assertNotIn("ERROR", app.friendly_error("something weird happened"))

    def test_chunk_hosts_allowlist(self):
        self.assertTrue(app._chunkable("https://i.pinimg.com/originals/a/b.jpg"))
        self.assertTrue(app._chunkable("https://rr1---sn.googlevideo.com/videoplayback"))
        self.assertFalse(app._chunkable("https://evil.example.com/file.mp4"))
        self.assertFalse(app._chunkable("https://googlevideo.com.evil.com/x"))


class FormatOptions(unittest.TestCase):
    def test_video_offers_qualities_cover_and_mp3(self):
        info = {
            "title": "Clip", "duration": 60,
            "thumbnails": [{"url": "https://img.example/cover.jpg", "width": 1280, "height": 720}],
            "formats": [
                {"format_id": "137", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 1080},
                {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "height": 360},
                {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128},
            ],
        }
        kinds = {(o["kind"], o["ext"]) for o in app.build_options(info, "youtube")}
        self.assertIn(("video", "mp4"), kinds)
        self.assertIn(("image", "jpg"), kinds)   # cover image
        self.assertIn(("audio", "mp3"), kinds)   # audio from video
        self.assertIn(("audio", "m4a"), kinds)   # original audio

    def test_image_post_stays_image(self):
        info = {"entries": [{"url": "https://img.example/a.jpg", "ext": "jpg", "formats": []},
                            {"url": "https://img.example/b.png", "ext": "png", "formats": []}]}
        opts = app.build_options(info, "instagram")
        self.assertEqual([o["kind"] for o in opts], ["image", "image"])
        self.assertTrue(opts[0]["label"].startswith("Item 1"))

    def test_x_silent_mp4_becomes_gif_option(self):
        info = {"duration": 4, "formats": [
            {"format_id": "gif", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 480}]}
        opts = app.build_options(info, "x")
        self.assertIn("gif", [o["kind"] for o in opts])

    def test_video_offers_gif_and_subtitles(self):
        info = {"duration": 60,
                "subtitles": {"hi": [{"ext": "vtt"}], "en": [{"ext": "vtt"}]},
                "formats": [{"format_id": "18", "ext": "mp4", "vcodec": "avc1",
                             "acodec": "mp4a", "height": 360}]}
        opts = app.build_options(info, "youtube")
        self.assertIn("GIF (first 15s)", [o["label"] for o in opts])
        subs = [o for o in opts if o["kind"] == "subtitle"]
        self.assertEqual(len(subs), 1)
        self.assertIn("(EN)", subs[0]["label"])

    def test_webp_offers_jpg_conversion(self):
        info = {"entries": [{"url": "https://img.example/a.webp", "ext": "webp",
                             "formats": []}]}
        opts = app.build_options(info, "reddit")
        self.assertEqual([(o["ext"], o["action"]) for o in opts],
                         [("webp", "direct"), ("jpg", "jpg_convert")])

    def test_option_id_stable_when_signed_url_rotates(self):
        def info(url):
            return {"duration": 30, "formats": [
                {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a",
                 "height": 360, "url": url}]}
        a = app.build_options(info("https://cdn.example/v?sig=1"), "youtube")
        b = app.build_options(info("https://cdn.example/v?sig=2"), "youtube")
        self.assertEqual([o["id"] for o in a], [o["id"] for o in b])

    def test_true_gif_and_audio(self):
        gif = app.build_options({"ext": "gif", "formats": []}, "x")
        self.assertEqual(gif[0]["kind"], "gif")
        audio = app.build_options({"ext": "mp3", "url": "https://a.example/s.mp3", "formats": []}, "tiktok")
        self.assertEqual(audio[0]["kind"], "audio")


if __name__ == "__main__":
    unittest.main()
