"""Thumbnail URL/candidate selection; no HTTP requests or production data."""
import unittest

from frametrace.sources import safe_thumbnail, select_thumbnail


class ThumbnailSourceTests(unittest.TestCase):
    def test_http_approved_cdns_upgrade_with_path_query(self):
        for host in ("i0.hdslb.com", "i1.hdslb.com", "archive.biliimg.com", "i.ytimg.com", "i.vimeocdn.com"):
            with self.subTest(host=host):
                self.assertEqual(safe_thumbnail(f"http://{host}/image.jpg?size=640"), f"https://{host}/image.jpg?size=640")

    def test_http_port80_and_case_normalize(self):
        self.assertEqual(safe_thumbnail("HTTP://I0.HDSLB.COM:80/a.jpg"), "https://i0.hdslb.com/a.jpg")

    def test_https_known_cdns_preserve(self):
        for host in ("i0.hdslb.com", "biliimg.com", "i.ytimg.com", "i.vimeocdn.com", "yt3.ggpht.com"):
            url = f"https://{host}:443/image.webp?a=1"
            self.assertEqual(safe_thumbnail(url), url)

    def test_untrusted_and_malformed_urls_rejected(self):
        for value in (None, {}, "", "http://yt3.ggpht.com/a", "http://localhost/a", "https://127.0.0.1/a",
                      "https://[::1]/a", "https://10.0.0.1/a", "https://169.254.169.254/a", "https://hdslb.com.evil.test/a",
                      "https://evilhdslb.com/a", "https://user@i0.hdslb.com/a", "https://user:pw@i0.hdslb.com/a",
                      "https://i0.hdslb.com:80/a", "http://i0.hdslb.com:443/a", "https://i0.hdslb.com:444/a",
                      "https://i0.hdslb.com./a", "https://bad..hdslb.com/a", "https://-bad.hdslb.com/a",
                      "https://bad-.hdslb.com/a", "https://i0%2ehdslb.com/a", "https://i0.hdslb.com/a\n",
                      "https://i0.hdslb.com/\\evil/a", "https://i0.hdslb.com/a b", "data:image/png;base64,abc",
                      "file:///C:/cover.jpg", "//i0.hdslb.com/a", "ftp://i0.hdslb.com/a", "https://i0.hdslb.com/" + "x" * 4096):
            with self.subTest(value=str(value)[:100]):
                self.assertIsNone(safe_thumbnail(value))

    def test_primary_safe_image_preferred(self):
        self.assertEqual(select_thumbnail({"thumbnail": "http://i0.hdslb.com/main.jpg", "thumbnails": [
            {"url": "https://i1.hdslb.com/large.jpg", "width": 4096, "preference": 10}]}),
            "https://i0.hdslb.com/main.jpg")

    def test_unsafe_primary_falls_back_to_largest_safe_width(self):
        self.assertEqual(select_thumbnail({"thumbnail": "https://evil.test/main.jpg", "thumbnails": [
            {"url": "http://i0.hdslb.com/small.jpg", "width": 320},
            {"url": "https://evil.test/large.jpg", "width": 8000},
            {"url": "http://i0.hdslb.com/large.jpg", "width": 1280}]}), "https://i0.hdslb.com/large.jpg")

    def test_preference_orders_before_width(self):
        self.assertEqual(select_thumbnail({"thumbnails": [
            {"url": "https://i0.hdslb.com/first.jpg", "width": 1280, "preference": -1},
            {"url": "https://i0.hdslb.com/preferred.jpg", "width": 640, "preference": 1}]}),
            "https://i0.hdslb.com/preferred.jpg")

    def test_equal_rank_keeps_original_order(self):
        self.assertEqual(select_thumbnail({"thumbnails": [
            {"url": "https://i0.hdslb.com/first.jpg", "width": 640},
            {"url": "https://i0.hdslb.com/second.jpg", "width": 640}]}), "https://i0.hdslb.com/first.jpg")

    def test_malformed_candidates_and_dimensions_are_safe(self):
        for value in (None, [], "x", {"thumbnails": {}}, {"thumbnails": "x"}, {"thumbnails": [None, 12, "https://i0.hdslb.com/a"]}):
            self.assertIsNone(select_thumbnail(value))
        for dimension in (None, True, "999", {}, float("nan"), float("inf"), 10 ** 400):
            with self.subTest(dimension=str(dimension)[:20]):
                self.assertEqual(select_thumbnail({"thumbnails": [
                    {"url": "https://i0.hdslb.com/a", "width": dimension, "preference": dimension}]}),
                    "https://i0.hdslb.com/a")

    def test_no_safe_candidate_returns_none(self):
        self.assertIsNone(select_thumbnail({"thumbnail": "https://evil.test/a", "thumbnails": [
            {"url": "http://localhost/a", "preference": 100}, {"url": "data:image/png;base64,a"}]}))


if __name__ == "__main__":
    unittest.main()
