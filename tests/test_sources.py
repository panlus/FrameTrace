import unittest
from urllib.parse import parse_qs, urlsplit

from frametrace.sources import SourceError, external_search_url, parse_video_url


class SourceParsingTests(unittest.TestCase):
    def test_supported_platforms_and_short_links(self):
        examples = {
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ": "youtube",
            "https://youtu.be/dQw4w9WgXcQ": "youtube",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ": "youtube",
            "https://www.bilibili.com/video/BV1xx411c7mD": "bilibili",
            "https://b23.tv/AbCd12": "bilibili",
            "https://vimeo.com/123456789": "vimeo",
            "https://www.douyin.com/video/7345678901234567890": "douyin",
            "https://v.douyin.com/AbCdE/": "douyin",
            "https://www.xiaohongshu.com/explore/65abcdef0123456789012345": "xiaohongshu",
            "https://xhslink.com/a/abcdef": "xiaohongshu",
        }
        for url, source in examples.items():
            with self.subTest(url=url):
                parsed = parse_video_url(url)
                self.assertEqual(parsed["source"], source)
                self.assertTrue(parsed["url"].startswith(("https://", "http://")))
                self.assertFalse(parsed["verified"])
                self.assertIsNone(parsed["thumbnail_url"])

    def test_youtube_variants_have_one_canonical_url(self):
        variants = [
            "https://youtu.be/dQw4w9WgXcQ?si=tracking",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=test",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        ]
        self.assertEqual(len({parse_video_url(url)["url"] for url in variants}), 1)

    def test_unresolved_short_link_remains_a_link_not_fake_metadata(self):
        result = parse_video_url("https://b23.tv/AbCd12")
        self.assertEqual(result["url"], "https://b23.tv/AbCd12")
        self.assertFalse(result["verified"])
        self.assertIsNone(result["thumbnail_url"])
        self.assertIsNone(result["duration"])

    def test_rejects_protocol_host_credentials_and_control_characters(self):
        bad_urls = [
            "javascript:alert(1)", "file:///C:/Windows/win.ini",
            "ftp://youtube.com/video", "data:text/plain,test",
            "https://example.com/video", "https://youtube.com.evil.test/watch?v=abc",
            "https://evilyoutube.com/watch?v=abc", "https://youtube.com@evil.test/video",
            "https://user:password@youtube.com/watch?v=dQw4w9WgXcQ",
            "https://127.0.0.1/video", "https://[::1]/video",
            "https://www.youtube.com:444/watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ\r\nInjected: true",
            "", " " * 4, "--exec touch-anything",
        ]
        for url in bad_urls:
            with self.subTest(url=url), self.assertRaises((SourceError, ValueError)):
                parse_video_url(url)

    def test_external_search_is_https_and_query_encoded(self):
        query = "镜头 & lighting / ? #"
        expected_hosts = {
            "youtube": "www.youtube.com", "bilibili": "search.bilibili.com",
            "vimeo": "vimeo.com", "douyin": "www.douyin.com",
            "xiaohongshu": "www.xiaohongshu.com",
        }
        for source, host in expected_hosts.items():
            with self.subTest(source=source):
                result = external_search_url(source, query)
                parts = urlsplit(result)
                self.assertEqual(parts.scheme, "https")
                self.assertEqual(parts.hostname, host)
                self.assertEqual(parts.fragment, "")
                self.assertNotIn(" ", result)
                self.assertIn("%", result)

    def test_external_search_rejects_unknown_source(self):
        with self.assertRaises((SourceError, ValueError)):
            external_search_url("unknown", "test")


if __name__ == "__main__":
    unittest.main()
