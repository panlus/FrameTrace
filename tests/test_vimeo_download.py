"""Download admission and worker contracts on an isolated loopback server."""
import io
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from frametrace.downloads import RESULT_PREFIX, download_error
from tests.helpers import video, workspace_temp
from tests.stream_fixture import StreamFixture
from tests.smoke_v09 import request, serving
from tests.test_v01010 import BILI, DummyProcess, finished


class DownloadDiagnosticTests(unittest.TestCase):
    def test_chrome_specific_causes_and_decode_context(self):
        decode = "ERROR: 'NoneType' object has no attribute 'decode'"
        warning = "WARNING: failed to decrypt cookie with DPAPI"
        for raw, expected in (
            ("ERROR: Failed to decrypt with DPAPI", "DPAPI 解密失败"),
            ("ERROR: Failed to decrypt app-bound cookie", "App-bound 解密失败"),
            ("ERROR: Could not copy Chrome cookie database", "不能确认是占用"),
            ("ERROR: Chrome cookie database is locked", "被占用或锁定"),
            ("ERROR: could not find Chrome profile", "未找到浏览器配置文件"),
            ("ERROR: could not find chrome cookies database in profile", "未找到浏览器 Cookie 数据库"),
            ("ERROR: Unable to read Chrome cookies", "无法打开或读取"),
            ("ERROR: The web client only works when logged-in", "有效登录状态"),
            (warning + "\n" + decode, "DPAPI 解密失败"),
            (decode + "\n" + warning, "已隐藏"),
            (warning, "已隐藏"), (decode, "已隐藏"),
            (warning + "\nERROR: unrelated problem\n" + decode, "已隐藏"),
            (warning + "\nERROR: Unable to extract video info", "信息提取失败"),
            (warning + "\nERROR: unable to download video data", "媒体传输失败"),
            (warning + "\nERROR: Postprocessing: failed to merge formats", "合并失败"),
            (warning + "\nERROR: Postprocessing: Conversion failed!", "后处理失败"),
            (warning + "\nERROR: HTTP Error 429: Too Many Requests", "HTTP 429"),
        ):
            with self.subTest(raw=raw):
                message = download_error(raw + " https://example.invalid/?sig=secret", "https://vimeo.com/123", None, authorized=True)
                self.assertIn(expected, message)
                self.assertNotIn("secret", message)
        self.assertNotIn("DPAPI", download_error(warning + "\n" + decode, "https://vimeo.com/123", None))

    def test_mixed_diagnostics_use_the_terminal_cause(self):
        warning = "WARNING: failed to decrypt cookie with DPAPI"
        prefix = "[Cookies] Extracting cookies from chrome"
        for terminal, expected in (
            ("HTTP Error 403: Forbidden", "HTTP 403"),
            ("unable to open for writing: [Errno 13] Permission denied", "文件访问权限"),
            ("The web client only works when logged-in", "仍要求登录"),
            ("Requested format is not available", "无可用的所请求格式"),
            ("Could not copy Chrome cookie database", "登录状态读取失败"),
            ("could not find firefox cookies database in profile", "登录状态读取失败"),
            ("Failed to decrypt with DPAPI", "登录状态读取失败"),
            ("Could not find output file", "已隐藏"),
            ("unexpected failure", "已隐藏"),
        ):
            for url in ("https://vimeo.com/123", BILI):
                with self.subTest(url=url, terminal=terminal):
                    raw = f"{prefix}\n{warning}\nERROR: earlier HTTP Error 412\nERROR: {terminal}\n{warning}"
                    message = download_error(raw, url, None, authorized=True)
                    self.assertIn(expected, message)
                    self.assertNotIn(terminal, message)

    def test_untrusted_output_and_paths_stay_private_in_all_modes(self):
        raw = "ERROR: Could not copy media\nCookie: SESSDATA=secret\nAuthorization: Bearer secret"
        for url in (BILI, "https://vimeo.com/123", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"):
            for authorized in (True, False):
                message = download_error(raw, url + "?token=secret", Path("/Users/private"), authorized=authorized)
                self.assertIn("已隐藏", message)
                for fragment in ("media", "SESSDATA", "secret", "Bearer", "token", "/Users", "https://"):
                    self.assertNotIn(fragment, message)


class VimeoDownloadTests(unittest.TestCase):
    def setUp(self):
        tmp = workspace_temp("vimeo-download-")
        self.addCleanup(tmp.cleanup)
        self.server = self.enterContext(serving(Path(tmp.name)))
        self.manager = self.server.downloads
        self.manager.executable = "fixture"

    def post(self, url, status):
        return request(self.server, "POST", "/api/downloads", {"url": url}, status)

    def test_single_video_and_existing_platform_commands(self):
        youtube = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        with patch("frametrace.downloads.subprocess.Popen", side_effect=DummyProcess) as spawn:
            for url, canonical in (("https://www.vimeo.com/123/?muted=1", "https://vimeo.com/123"),
                                   ("https://vimeo.com/121583825?fl=pl&fe=cm", "https://vimeo.com/121583825"),
                                   ("https://vimeo.com/1236621193?fl=pl&fe=sh", "https://vimeo.com/1236621193"),
                                   ("https://vimeo.com/1236621193?fe=somefuturevalue&fl=pl", "https://vimeo.com/1236621193"),
                                   (youtube, youtube), (BILI + "?p=2", BILI + "?p=2")):
                with self.subTest(url=url):
                    task = self.post(url, 202)["task"]
                    result = finished(self.manager, task)
                    self.assertEqual((result["status"], result["files"]), ("failed", []))
                    args = spawn.call_args.args[0]
                    self.assertEqual(args[-2:], ["--", canonical])
                    self.assertIn("--no-playlist", args)
                    self.assertNotIn("--cookies-from-browser", args)
                    self.assertEqual("--match-filter" in args, canonical.startswith("https://vimeo.com/"))
        self.assertEqual(self.server.store.list_downloads(), [])

    login = "ERROR: [vimeo] 123: The web client only works when logged-in. Use --cookies, --username and --password"

    def test_player_retry_gates_and_terminal_error(self):
        canonical = "https://vimeo.com/123"
        forbidden = "ERROR: HTTP Error 403: Forbidden"
        for url, mode, first, partial, expected_count in (
                (canonical, None, self.login, False, 2),
                (canonical, None, self.login, True, 1),
                (canonical, "edge", self.login, False, 1),
                (canonical, None, forbidden, False, 1),
                (canonical, None, self.login + "\n" + forbidden, False, 1),
                (canonical, None, "ERROR: password protected", False, 1),
                (canonical, None, "ERROR: private video", False, 1),
                (canonical, None, "ERROR: DRM protected", False, 1),
                (BILI, None, self.login, False, 1)):
            with self.subTest(url=url, mode=mode, first=first, partial=partial):
                commands = []
                def spawn(args, **kwargs):
                    commands.append(args)
                    proc = DummyProcess(args, **kwargs)
                    proc.stdout = io.StringIO(first if len(commands) == 1 else forbidden)
                    if partial:
                        (Path(args[args.index("--paths") + 1]) / "media.mp4.part").touch()
                    return proc
                with patch("frametrace.downloads.subprocess.Popen", side_effect=spawn):
                    task = finished(self.manager, self.manager.start(url, mode))
                self.assertEqual(len(commands), expected_count)
                self.assertEqual(task["status"], "failed")
                self.assertEqual(task["url"], url)
                if expected_count == 2:
                    self.assertEqual(task["attempts"], [
                        dict(mode="anonymous", fallback=False, exit_code=1, category="login_required"),
                        dict(mode="anonymous", fallback=True, exit_code=1, category="http_403")])
                    self.assertEqual(commands[1], [*commands[0][:-1], "https://player.vimeo.com/video/123"])
                    self.assertNotIn("--cookies-from-browser", commands[1])
                    self.assertIn("HTTP 403", task["message"])

    def test_player_login_error_is_terminal(self):
        def spawn(args, **kwargs):
            proc = DummyProcess(args, **kwargs)
            proc.stdout = io.StringIO(self.login)
            return proc
        with patch("frametrace.downloads.subprocess.Popen", side_effect=spawn) as popen:
            task = finished(self.manager, self.manager.start("https://vimeo.com/123"))
        self.assertEqual(task["status"], "failed")
        self.assertIn("Vimeo", task["message"])
        self.assertEqual(popen.call_count, 2)

    def test_chrome_diagnostic_survives_tail_and_next_task_is_anonymous(self):
        url = "https://vimeo.com/378506118?fl=pl&fe=sh"
        def spawn(args, **kwargs):
            proc = DummyProcess(args, **kwargs)
            authorized = "--cookies-from-browser" in args
            if authorized:
                self.assertEqual(args[args.index("--cookies-from-browser") + 1], "chrome")
            self.assertEqual(args[-1], "https://vimeo.com/378506118")
            proc.returncode = 7 if authorized else 0
            proc.stdout = io.StringIO("WARNING: Failed to decrypt with DPAPI /Users/private\n" + "noise\n" * 2500
                                     + "ERROR: 'NoneType' object has no attribute 'decode' ?token=secret\n")
            return proc
        with patch("frametrace.downloads.subprocess.Popen", side_effect=spawn) as mocked:
            for mode, code, category in (("chrome", 7, "cookie_dpapi"), (None, 0, "validation")):
                task = finished(self.manager, self.manager.start(url, mode))
                self.assertEqual(task["status"], "failed")
                self.assertEqual(task["attempts"], [dict(mode=mode or "anonymous", fallback=False, exit_code=code, category=category)])
                self.assertIn("DPAPI" if mode else "校验未通过", task["message"])
                for private in ("secret", "/Users", "?fl=", "NoneType"):
                    self.assertNotIn(private, str(task))
            self.assertEqual(mocked.call_count, 2)

    def test_cancel_between_attempts(self):
        entered, release = threading.Event(), threading.Event()
        def retry(url, stderr):
            entered.set()
            return release.wait(5)
        def spawn(args, **kwargs):
            proc = DummyProcess(args, **kwargs)
            proc.stdout = io.StringIO(self.login)
            return proc
        with patch("frametrace.downloads.vimeo_player_retry", side_effect=retry), patch(
                "frametrace.downloads.subprocess.Popen", side_effect=spawn) as popen:
            task = self.manager.start("https://vimeo.com/123")
            try:
                self.assertTrue(entered.wait(3))
                worker = self.manager._workers[task["id"]]
                self.manager.cancel(task["id"])
            finally:
                release.set()
            worker.join(5)
            self.assertEqual(self.manager.get(task["id"])["status"], "cancelled")
            popen.assert_called_once()

    def test_unaccepted_routes_create_no_tasks(self):
        for route in ("channels/staffpicks/123", "showcase/123", "event/123", "123/secret",
                      "123?fl=pl&h=private", "123?fe=cm&fe=cm", "123?fl=", "123?fe=sh&signature=x",
                      "123?unknown=x", "123?h=private", "123#hash", "12345/live", "１２３", "0"):
            with self.subTest(route=route):
                self.post("https://vimeo.com/" + route, 400)
        for url in ("https://player.vimeo.com/video/123", "https://foo.vimeo.com/123",
                    "https://vimeo.com.example.org/123"):
            self.post(url, 400)
        for url in ("https://v.douyin.com/example", "https://www.douyin.com/note/123",
                    "https://xhslink.com/example", "https://www.xiaohongshu.com/explore/123?xsec_token=private"):
            self.assertNotIn("private", str(self.post(url, 503)))
        self.assertEqual(self.manager.list(), [])

    def test_success_publishes_file_and_links_canonical_bookmark(self):
        url = "https://vimeo.com/123"
        item = request(self.server, "POST", "/api/library", video(url, source="vimeo"), 201)["item"]

        class SuccessfulProcess(StreamFixture):
            returncode = 0

            def __init__(self, args, **kwargs):
                self.target = Path(args[args.index("--paths") + 1])

            def output_fixture(self, timeout=None):
                path = self.target / "media.mp4"
                path.write_bytes(b"offline fixture")
                info = dict(filepath=str(path), vcodec="h264", acodec="aac", title="A/B", uploader="Author")
                return RESULT_PREFIX + json.dumps(info), ""

            def poll(self):
                return 0

        def spawn(args, **kwargs):
            if args[-1] == url:
                proc = DummyProcess(args, **kwargs)
                proc.stdout = io.StringIO(self.login)
                return proc
            return SuccessfulProcess(args, **kwargs)

        with patch("frametrace.downloads.subprocess.Popen", side_effect=spawn) as popen:
            result = finished(self.manager, self.post(url + "/?autoplay=0", 202)["task"])
            self.assertEqual([call.args[0][-1] for call in popen.call_args_list],
                             [url, "https://player.vimeo.com/video/123"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["files"], ["A_B - Author.mp4"])
        self.assertEqual((self.manager.directory / result["files"][0]).read_bytes(), b"offline fixture")
        self.assertEqual(self.server.store.list_downloads()[0]["url"], item["url"])

    def test_vimeo_cancel_before_launch(self):
        entered, release = threading.Event(), threading.Event()

        def probe():
            entered.set()
            release.wait(5)

        with patch("frametrace.downloads.find_ffmpeg", side_effect=probe), patch("frametrace.downloads.subprocess.Popen") as spawn:
            task = self.post("https://vimeo.com/123", 202)["task"]
            try:
                self.assertTrue(entered.wait(3))
                worker = self.manager._workers[task["id"]]
                request(self.server, "POST", "/api/downloads/" + task["id"] + "/cancel", {})
            finally:
                release.set()
            worker.join(5)
            self.assertEqual(self.manager.get(task["id"])["status"], "cancelled")
            spawn.assert_not_called()

    def test_login_diagnostic_and_query_redaction(self):
        error = "The web client only works when logged-in https://cdn.example/path?sig=secret\nCookie: secret"
        message = download_error(error, "https://vimeo.com/123?token=secret", None)
        authorized = download_error(error, "https://vimeo.com/123?token=secret", None, authorized=True)
        self.assertIn("本次授权下载失败", authorized)
        self.assertNotIn("secret", authorized)
        self.assertIn("匿名下载失败", message)
        self.assertIn("手动选择已登录浏览器", message)
        self.assertNotIn("手动选择", authorized)
        self.assertNotIn("secret", message)

    def test_vimeo_failure_categories(self):
        for authorized in (True, False):
            for raw, category in (("HTTP Error 403: Forbidden", "HTTP 403"),
                                  ("Requested format is not available", "无可用的所请求格式")):
                message = download_error(raw + " ?token=secret", "https://vimeo.com/123", None, authorized=authorized)
                self.assertIn(category, message)
                self.assertNotIn("secret", message)
        self.assertIn("登录状态读取失败", download_error("Could not copy Chrome cookie database",
                                                    "https://vimeo.com/123", None, authorized=True))
