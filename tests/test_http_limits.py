import http.client
import json
import socket
import threading
import time
import unittest
from pathlib import Path

from server import create_server
from tests.helpers import workspace_temp


class OversizedUploadTests(unittest.TestCase):
    def test_giant_incomplete_body_has_bounded_wait_and_no_library_write(self):
        with workspace_temp("http-limits-") as temporary:
            server = create_server(port=0, data_dir=Path(temporary), tool_path=None)
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                for mode in ("stalled", "aborted", "slow_drip"):
                    with self.subTest(mode=mode):
                        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)
                        stopped = threading.Event()
                        sender = None
                        try:
                            connection.putrequest("POST", "/api/library")
                            connection.putheader("Content-Type", "application/json")
                            connection.putheader("Content-Length", str(2 ** 31))
                            connection.endheaders()
                            if mode == "aborted":
                                connection.sock.shutdown(socket.SHUT_WR)
                            elif mode == "slow_drip":
                                upload_socket = connection.sock

                                def drip():
                                    until = time.monotonic() + 2.5
                                    try:
                                        while time.monotonic() < until and not stopped.is_set():
                                            upload_socket.sendall(b"x")
                                            stopped.wait(0.05)
                                    except OSError:
                                        pass

                                sender = threading.Thread(target=drip, daemon=True)
                                sender.start()
                            started = time.monotonic()
                            response = connection.getresponse()
                            payload = json.loads(response.read())
                            self.assertEqual(response.status, 413)
                            self.assertEqual(payload["error"]["code"], "body_too_large")
                            self.assertLess(time.monotonic() - started, 2.5)
                        finally:
                            stopped.set()
                            if sender is not None:
                                sender.join(timeout=1)
                            connection.close()
                self.assertEqual(server.store.list()["total"], 0)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
