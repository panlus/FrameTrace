"""Use real urllib proxy selection and CONNECT routing, with no outbound sockets."""
from contextlib import contextmanager
import io
import json
import os
import unittest
from unittest.mock import patch

from frametrace import tools
from tests.test_social_metadata import PIN_URL, REDDIT_URL, X_URL
from tests.test_vimeo_oembed import VIMEO, public


PROXY = "http://127.0.0.1:8123"
CASES = (
    ("cdn.syndication.twimg.com", X_URL, {
        "id_str": X_URL.split("/")[-1], "text": "Test video",
        "mediaDetails": [{"type": "video", "video_info": {"duration_millis": 1000}}],
    }),
    ("www.pinterest.com", PIN_URL, {"provider_name": "Pinterest", "type": "video", "title": "Test pin"}),
    ("www.reddit.com", REDDIT_URL, {"provider_name": "reddit", "type": "video", "title": "Test post"}),
    ("vimeo.com", VIMEO, public()),
)


class Response(io.BytesIO):
    reason = "fixture"

    def __init__(self, data=b"{}", status=200, **headers):
        super().__init__(data)
        self.status = status
        self.headers = headers

    def geturl(self):
        return self.url


@contextmanager
def proxy_policy(mode, host):
    if mode in ("direct", "system"):
        # Only the platform discovery boundary is simulated.
        detected = {"https": PROXY} if mode == "system" else {}
        with (patch("urllib.request.getproxies", return_value=detected),
              patch("urllib.request.proxy_bypass", return_value=False)):
            yield
    else:
        with patch.dict(os.environ, https_proxy=PROXY, no_proxy=host if mode == "bypass" else "example.org"):
            yield


class PublicProxyTests(unittest.TestCase):
    def test_platform_routes_direct_system_environment_and_bypass(self):
        for host, url, metadata in CASES:
            for mode in ("direct", "system", "environment", "bypass"):
                with (self.subTest(host=host, mode=mode), proxy_policy(mode, host),
                      patch("http.client.HTTPSConnection") as connect):
                    conn = connect.return_value
                    conn.getresponse.return_value = Response(json.dumps(metadata).encode())
                    result = tools.Resolver(None).resolve(url)
                    self.assertTrue(result["verified"])
                    connect.assert_called_once()
                    self.assertGreater(connect.call_args.kwargs["timeout"], 0)
                    self.assertLessEqual(connect.call_args.kwargs["timeout"], 10)
                    if mode in ("direct", "bypass"):
                        self.assertEqual(connect.call_args.args[0], host)
                        conn.set_tunnel.assert_not_called()
                    else:
                        self.assertEqual(connect.call_args.args[0], "127.0.0.1:8123")
                        conn.set_tunnel.assert_called_once_with(host, headers={})
                    headers = {k.lower() for k in conn.request.call_args.args[3]}
                    self.assertFalse(headers & {"cookie", "authorization", "proxy-authorization", "referer"})

    def test_authenticated_proxy_then_bypass_does_not_leak_to_origin(self):
        # An explicit :443 on the second hop matches NO_PROXY only for that hop.
        endpoint = "https://www.reddit.com/oembed"
        env = {"https_proxy": "http://user:pass@127.0.0.1:8123", "no_proxy": "www.reddit.com:443"}
        redirect = Response(status=302, Location="https://www.reddit.com:443/oembed", **{"Set-Cookie": "test=1"})
        with patch.dict(os.environ, env), patch("http.client.HTTPSConnection") as connect:
            conn = connect.return_value
            conn.getresponse.side_effect = [redirect, Response()]
            self.assertEqual(tools._public_json(endpoint, ("www.reddit.com",)), {})
        self.assertEqual([c.args[0] for c in connect.call_args_list], ["127.0.0.1:8123", "www.reddit.com:443"])
        conn.set_tunnel.assert_called_once()
        self.assertIn("Proxy-Authorization", conn.set_tunnel.call_args.kwargs["headers"])
        self.assertEqual(len(conn.request.call_args_list), 2)
        for call in conn.request.call_args_list:
            self.assertFalse({k.lower() for k in call.args[3]} & {"authorization", "cookie", "proxy-authorization"})

    def test_reject_outside_origin_and_oversized_responses(self):
        host = "www.pinterest.com"
        endpoint = f"https://{host}/oembed.json"
        for target in ("http://" + host, "//evil.invalid", "https://user:pw@" + host,
                       "https://" + host + ":444", "https://" + host + ".evil.invalid", "/foo\\bar"):
            with (self.subTest(target=target), patch("urllib.request.getproxies", return_value={}),
                  patch("http.client.HTTPSConnection") as connect):
                redirect = Response(status=302, Location=target)
                connect.return_value.getresponse.return_value = redirect
                with self.assertRaises(ValueError):
                    tools._public_json(endpoint, (host,))
                self.assertTrue(redirect.closed)
                connect.assert_called_once()
        for body in (Response(**{"Content-Length": str(tools.OEMBED_MAX_BYTES + 1)}),
                     Response(b"x" * (tools.OEMBED_MAX_BYTES + 1))):
            with patch("urllib.request.getproxies", return_value={}), patch("http.client.HTTPSConnection") as connect:
                connect.return_value.getresponse.return_value = body
                with self.assertRaisesRegex(ValueError, "Oversized"):
                    tools._public_json(endpoint, (host,))
                self.assertTrue(body.closed)

    def test_redirects_share_a_deadline_and_stop_after_two_hops(self):
        endpoint = "https://www.reddit.com/oembed"
        for ticks, timeouts, reason in (((0, 1, 4, 8), [7, 4], TimeoutError), ((0, 1, 4, 6), [7, 4, 2], ValueError)):
            with (self.subTest(ticks=ticks), patch("urllib.request.getproxies", return_value={}),
                  patch("http.client.HTTPSConnection") as connect, patch.object(tools.time, "monotonic", side_effect=ticks)):
                connect.return_value.getresponse.side_effect = lambda: Response(status=307, Location=endpoint)
                with self.assertRaises(reason):
                    tools._public_json(endpoint, ("www.reddit.com",), timeout=8)
                self.assertEqual([c.kwargs["timeout"] for c in connect.call_args_list], timeouts)
