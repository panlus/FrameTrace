import unittest

from frametrace.sources import SourceError, extract_share_url, parse_video_url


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

    def test_keyword_and_search_prefixes_are_not_video_links(self):
        for text in ("镜头 & lighting / ? #", "ytsearch8:camera", "bilisearch8:镜头"):
            with self.subTest(text=text):
                self.assertIsNone(extract_share_url(text))
                with self.assertRaises(SourceError):
                    parse_video_url(text)

    def test_share_copy_keeps_one_link_and_rejects_ambiguous_input(self):
        link = "https://v.douyin.com/36ZhxPptzIA/"
        self.assertEqual(extract_share_url(f"原创短片 {link} 复制此链接，打开抖音搜索！"), link)
        self.assertIsNone(extract_share_url(f"分享 {link} 和 https://youtu.be/dQw4w9WgXcQ"))


if __name__ == "__main__":
    unittest.main()
