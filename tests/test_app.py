"""本机入口的权限边界与异常响应。所有连接限于测试服务。"""

import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class LocalServerTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.server = app.serve(Path(folder.name), 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.manager.stopped.set)
        threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        ).start()
        self.addCleanup(self.server.shutdown)
        self.headers = {
            "X-Zhuque": "1",
            "Content-Type": "application/json",
            "Origin": "http://" + self.server.address,
        }

    def request(self, path, method="POST", **headers):
        conn = HTTPConnection(self.server.address, timeout=3)
        self.addCleanup(conn.close)
        conn.request(method, path, b"{}", headers={**self.headers, **headers})
        res = conn.getresponse()
        return res.status, res.read()

    def test_web_root_only(self):
        self.assertEqual(self.request("/", "GET")[0], 200)
        for path in ["/app.py", "/../research.py", "/.git/config", "/data.json"]:
            self.assertEqual(self.request(path, "GET")[0], 404)

    def test_other_sites_rejected(self):
        self.assertEqual(self.request("/jobs", Origin="https://example.org")[0], 403)
        self.assertEqual(self.request("/jobs", Host="example.org")[0], 403)
        self.assertEqual(self.request("/jobs", **{"X-Zhuque": ""})[0], 403)
        self.assertEqual(self.request("/jobs")[0], 200)

    def test_offline(self):
        with patch.object(app.rd, "upstream", side_effect=ConnectionRefusedError()):
            self.assertFalse(self.server.manager.service()["微信已连接"])
        with patch.object(app.shutil, "which", return_value=None):
            self.assertEqual(self.request("/submit")[0], 400)

    def test_no_unrelated_task_control(self):
        with self.assertRaises(ValueError):
            with patch.object(
                self.server.manager, "account", return_value={"用户名": "a"}
            ):
                self.server.manager.verify_source(
                    {"博主ID": "id"},
                    {"id": "1"},
                    {
                        "content_id": "wxchannels:1",
                        "content": {"accounts": [{"external_id": "b"}]},
                    },
                )
