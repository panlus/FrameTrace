"""X post identity, numbered media and conservative post classification."""
import base64
import json
import subprocess
import unittest
from unittest.mock import patch

from frametrace.sources import SourceError, parse_video_url
from frametrace.tools import Resolver

POST = "https://x.com/Studio/status/1234"
SECOND = POST + "/video/2"
PHOTO = {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/one.jpg"}
VIDEO = {"type": "video", "media_url_https": "https://pbs.twimg.com/media/two.jpg",
         "video_info": {"duration_millis": 18500}}


class XMediaTests(unittest.TestCase):
    def test_numbered_routes_preserve_original_media_slot(self):
        for url in (SECOND, "https://twitter.com/Studio/status/1234/video/2/?s=20",
                    "https://www.x.com/Studio/status/1234/video/2#share"):
            self.assertEqual(parse_video_url(url)["url"], SECOND)
        for suffix in ("/video/0", "/video/02", "/video/1/extra", "/video/-2", "/video/a", "/photo/1"):
            with self.subTest(suffix=suffix), self.assertRaises(SourceError):
                parse_video_url(POST + suffix)

    def test_extractor_preserves_selection_and_metadata_cache(self):
        first = {"title": "First", "duration": 13, "webpage_url": POST + "/video/1"}
        second = {"title": "Second", "duration": 18, "webpage_url": SECOND}
        resolver = Resolver("mock")
        with patch.object(resolver, "_extract", return_value={"_type": "playlist", "entries": [first, second]}):
            selected = resolver.resolve(SECOND)
        self.assertEqual((selected["url"], selected["title"]), (SECOND, "Second"))
        self.assertEqual(resolver.confirmed(SECOND)["duration"], 18)
        self.assertIsNone(resolver.confirmed(POST))
        for candidate in (first, {**second, "webpage_url": POST}, {**second, "display_id": "4321"},
                          {"_type": "playlist", "entries": [{**first, "webpage_url": SECOND}, second]},
                          {**second, "webpage_url": SECOND.replace("x.com", "example.org")},
                          {"title": "Cover only", "webpage_url": SECOND, "thumbnail": PHOTO["media_url_https"]}):
            with self.subTest(candidate=candidate), patch.object(resolver, "_extract", return_value=candidate), \
                    patch("frametrace.tools._public_json", return_value={}):
                self.assertEqual(resolver.discover(SECOND, "x")["status"], "unverified")

    def test_syndication_original_order_and_type_evidence(self):
        def discover(fields, url=POST):
            data = {"id_str": "1234", "text": "A post", **fields}
            with patch("frametrace.tools._public_json", return_value=data):
                return Resolver(None).discover(url, "x")

        for url in (POST, SECOND):
            item, = discover({"mediaDetails": [PHOTO, VIDEO]}, url)["items"]
            self.assertEqual((item["url"], item["thumbnail_url"], item["duration"]),
                             (url, VIDEO["media_url_https"], 18.5))
        for fields, url, error in (
            ({"mediaDetails": [PHOTO, VIDEO]}, POST + "/video/1", "invalid_media_index"),
            ({"mediaDetails": [VIDEO]}, SECOND, "invalid_media_index"),
            ({"mediaDetails": [PHOTO]}, POST, "images_only"),
            ({"mediaDetails": [], "entities": {}}, POST, "text_only"),
            ({"entities": {}}, POST, "text_only"),
            ({"entities": {}}, POST + "/video/1", "text_only"),
            ({"mediaDetails": None, "entities": {}}, POST, "text_only"),
            ({"mediaDetails": [], "entities": {}}, SECOND, "text_only"),
            ({"entities": {}, "quoted_tweet": {"mediaDetails": [VIDEO]}}, SECOND, "quoted_video"),
            ({"mediaDetails": [PHOTO], "quoted_tweet": {"mediaDetails": [VIDEO]}}, POST, "quoted_video"),
        ):
            result = discover(fields, url)
            self.assertEqual((result["error_code"], result["items"]), (error, []))
        for fields in ({}, {"mediaDetails": []}, {"mediaDetails": [PHOTO, {}]}, {"mediaDetails": [PHOTO], "is_quote_status": True},
                       {"id_str": "4321", "mediaDetails": [VIDEO]}, {"mediaDetails": [{}]}):
            self.assertEqual(discover(fields)["status"], "unverified")
        for fields in ({}, {"entities": {"media": [VIDEO]}}, {"entities": {"urls": [{}]}},
                       {"entities": {}, "text": " "}, {"entities": {}, "truncated": True},
                       {"entities": {}, "mediaDetails": {}}, {"entities": {}, "photos": [PHOTO]},
                       {"entities": {}, "card": {"name": "player"}}, {"entities": {}, "video": VIDEO},
                       {"entities": {}, "is_quote_status": True}, {"entities": {}, "id_str": "4321"}):
            for url in (POST, SECOND):
                with self.subTest(fields=fields, url=url):
                    self.assertEqual(discover(fields, url)["status"], "unverified")

    def test_ytdlp_public_evidence_is_bound_to_requested_tweet(self):
        marker = "[twitter] Dumping request to https://x.com/i/api/graphql/sample/TweetResultByRestId?test"
        for key, media, expected in (("1234", [PHOTO], "images_only"), ("1234", None, "text_only"),
                                     ("9999", [PHOTO], "extraction_failed"), ("1234", [], "extraction_failed")):
            post = {"id_str": key, "entities": {}, "is_quote_status": False, "full_text": "Only text"}
            if media is not None:
                post["extended_entities"] = {"media": media}
            graph = {"data": {"tweetResult": {"result": {"rest_id": key, "legacy": post}}}}
            body = base64.b64encode(json.dumps(graph).encode()).decode()
            result = subprocess.CompletedProcess([], 1, f"{marker}\n{body}\nnull\n",
                                                "ERROR: [twitter] 1234: No video could be found in this tweet")
            with patch("frametrace.tools.subprocess.run", return_value=result), \
                    patch("frametrace.tools._public_json", return_value={}):
                outcome = Resolver("mock").discover(POST, "x")
                if expected == "text_only":
                    indexed = Resolver("mock").discover(POST + "/video/1", "x")
                    self.assertEqual((indexed["error_code"], indexed["items"]), ("text_only", []))
            self.assertEqual(outcome["error_code"], expected)
            self.assertNotIn(body, str(outcome))

    def test_extractor_rejects_unavailable_indices_without_first_video_retry(self):
        for diagnostic in ("Video #2 is unavailable", "Media #2 is not a video"):
            reply = subprocess.CompletedProcess([], 1, "null", "ERROR: [twitter] 1234: " + diagnostic)
            with patch("frametrace.tools.subprocess.run", return_value=reply) as run, \
                    patch("frametrace.tools._public_json") as fallback:
                outcome = Resolver("mock").discover(SECOND, "x")
            self.assertEqual(run.call_args.args[0][-1], SECOND)
            self.assertIn("--no-playlist", run.call_args.args[0])
            self.assertEqual((outcome["error_code"], outcome["items"]), ("invalid_media_index", []))
            fallback.assert_not_called()
