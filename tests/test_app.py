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
        conn.request(
            method,
            path,
            b"{}" if method == "POST" else None,
            headers={**self.headers, **headers},
        )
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

    def seed(self):
        m = self.server.manager
        m.candidates["a"] = {"username": "demo", "nickname": "演示"}
        aid = m.register({"candidate": "a"})["博主"]["id"]
        cid = "12345678901234567890"
        folder = (
            m.project / app.research.author_info(m.project, aid)["目录"] / "2026-01-02"
        )
        media = folder / "原始视频" / (cid + ".mp4")
        media.parent.mkdir(parents=True)
        media.write_bytes(b"0123456789")
        cover = folder / "原始封面" / (cid + ".jpg")
        cover.parent.mkdir()
        cover.write_bytes(b"example")
        app.rd.atomic_json(
            folder / "入库清单.json",
            {
                "文件": [
                    {
                        "内容ID": cid,
                        "文件名文字": "同名作品",
                        "文件": str(media.relative_to(folder)),
                        "字节数": 10,
                        "归档时间": "2026-01-02T12:00:00+08:00",
                    }
                ]
            },
        )
        app.rd.atomic_json(
            folder / "视频封面对应清单.json",
            {"封面": [{"内容ID": cid, "文件": str(cover.relative_to(folder))}]},
        )
        app.rd.atomic_json(
            folder / "作品互动数据/作品互动数据.json",
            {
                "作品": [
                    {"内容ID": "12345678901234567891", "喜欢数": 34},
                    {
                        "内容ID": cid,
                        "喜欢数": 0,
                        "评论数": 12,
                        "发布时间戳": 1700000000,
                        "采集时间": "2026-01-02T11:00:00+08:00",
                    },
                ]
            },
        )
        self.row = app.research.catalog(m.project, aid)["作品"][0]
        self.aid, self.cid, self.folder, self.video = aid, cid, folder, media

    def test_thumbnail_and_seek(self):
        self.seed()
        self.assertEqual(self.request(self.row["封面地址"], "GET"), (200, b"example"))
        for span, result in [
            ("bytes=2-5", b"2345"),
            ("bytes=7-", b"789"),
            ("bytes=-4", b"6789"),
        ]:
            self.assertEqual(
                self.request(self.row["视频地址"], "GET", Range=span), (206, result)
            )
        self.assertEqual(
            self.request(self.row["视频地址"], "GET", Range="bytes=28-")[0], 416
        )

    def test_media_isolation(self):
        self.seed()
        url = self.row["视频地址"]
        self.assertEqual(
            self.request(url.replace(self.cid, "12345678901234567891"), "GET")[0], 404
        )
        self.assertEqual(
            self.request(url, "GET", **{"Sec-Fetch-Site": "cross-site"})[0], 403
        )
        self.video.unlink()
        self.video.symlink_to(self.folder / "入库清单.json")
        self.assertEqual(self.request(url, "GET")[0], 404)

    def test_missing_metrics_do_not_disable_preview(self):
        self.seed()
        (self.folder / "作品互动数据/作品互动数据.json").write_text("{")
        data = app.research.catalog(self.server.manager.project, self.aid)
        self.assertTrue(data["提示"])
        self.assertIsNone(data["作品"][0]["指标"]["喜欢"])
        self.assertEqual(self.request(data["作品"][0]["视频地址"], "GET")[0], 200)

    def test_legacy_snapshot_join(self):
        self.seed()
        m = self.server.manager
        jid = "download-" + "a" * 32
        job = {
            "id": jid,
            "博主ID": self.aid,
            "创建时间": "2026-01-02T10:00:00+08:00",
            "条目": [
                {
                    "id": self.cid,
                    "状态": "已归档",
                    "指标": {"喜欢": 1},
                    "采集时间": "2026-01-01T11:00:00+08:00",
                }
            ],
        }
        app.rd.atomic_json(m.job_path(jid), job)
        item = app.research.results(m)["任务"][0]["条目"][0]
        self.assertEqual(item["指标"]["喜欢"], 0)
        self.assertEqual(item["指标"]["评论"], 12)
        self.assertIsNone(item["指标"]["收藏"])
        self.assertEqual(item["字节数"], 10)
        self.assertEqual(item["提交时间"], job["创建时间"])
        self.assertIsNone(item.get("下载时间"))
        self.assertEqual(m.load_job(jid), job)
