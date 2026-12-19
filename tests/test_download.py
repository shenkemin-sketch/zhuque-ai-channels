"""选择冻结、来源隔离、任务恢复与真实媒体归档；测试资料位于临时项目。"""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import research
import research_download as rd


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name).resolve()
        self.m = rd.Manager(self.project, worker=False)
        self.m.candidates["candidate"] = {
            "username": "v2_test_one@finder",
            "nickname": "同名博主",
        }
        self.aid = self.m.register({"candidate": "candidate"})["博主"]["id"]
        self.cid = "12345678901234567890"
        self.obj = {
            "id": self.cid,
            "contact": {"username": "v2_test_one@finder"},
            "createtime": 1770804001,
            "likeCount": 0,
            "favCount": 1,
            "forwardCount": 2,
            "commentCount": 3,
            "objectDesc": {
                "mediaType": 4,
                "description": "完整视频描述",
                "media": [
                    {
                        "videoPlayLen": 1,
                        "url": "https://finder.video.qq.com/private-token",
                    }
                ],
            },
        }
        self.m.service = lambda: {"微信已连接": True}

    def inventory(self, objects=None, marker="", continuing=0, token=None):
        result = {
            "contact": {"username": "v2_test_one@finder"},
            "object": objects if objects is not None else [self.obj],
            "lastBuffer": marker,
            "continueFlag": continuing,
        }
        with patch.object(rd, "upstream", return_value=result):
            return self.m.inventory(
                {"author": self.aid, **({"inventory": token} if token else {})}
            )

    def prepared(self):
        inv = self.inventory()
        self.m.create_selected = lambda jid, objects: None
        job = self.m.submit({"inventory": inv["清单ID"], "ids": [self.cid]})["任务"]
        return job, job["条目"][0]

    def test_skipped_task_is_never_adopted_or_controlled(self):
        for data in (
            {"id": 42, "skipped": True},
            {"action": "skip"},
            {"id": 42, "action": "skip"},
        ):
            with self.subTest(data=data):
                job, _ = self.prepared()
                result = {"tasks": [{"code": 0, "data": data}]}
                with patch.object(rd, "upstream", return_value=result) as api:
                    rd.Manager.create_selected(self.m, job["id"], {self.cid: self.obj})
                    row = self.m.load_job(job["id"])["条目"][0]
                    self.assertEqual(row["状态"], "已跳过")
                    self.assertIsNone(row["任务ID"])
                    self.assertIn("本次未新建", row["说明"])
                    for action in ("pause", "resume", "retry", "cancel"):
                        with self.assertRaisesRegex(ValueError, "已跳过"):
                            self.m.control(
                                {"job": job["id"], "ids": [self.cid], "action": action}
                            )
                    api.assert_called_once()

    def test_boolean_is_not_task_id(self):
        job, _ = self.prepared()
        with patch.object(
            rd, "upstream", return_value={"tasks": [{"code": 0, "data": {"id": True}}]}
        ):
            rd.Manager.create_selected(self.m, job["id"], {self.cid: self.obj})
        self.assertEqual(self.m.load_job(job["id"])["条目"][0]["状态"], "下载失败")

    def detail(self, job, item):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            self.skipTest("需要 FFmpeg 和 ffprobe")
        folder = self.m.state_dir / "下载中" / job["id"] / self.cid
        folder.mkdir(parents=True)
        media = folder / "video.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=red:s=80x120:r=10",
                "-t",
                "0.5",
                "-c:v",
                "libx264",
                "-y",
                str(media),
            ],
            check=True,
        )
        item["任务ID"] = 10
        return {
            "status": 5,
            "content_id": "wxchannels:" + self.cid,
            "content": {"accounts": [{"external_id": "v2_test_one@finder"}]},
            "files": [
                {
                    "name": "video.mp4",
                    "local_path": str(media),
                    "size": media.stat().st_size,
                    "exists": True,
                }
            ],
        }, media

    def test_same_name_authors_are_separate_and_reselection_reuses_id(self):
        self.m.candidates["two"] = {
            "username": "v2_test_two@finder",
            "nickname": "同名博主",
        }
        aid2 = self.m.register({"candidate": "two"})["博主"]["id"]
        self.assertNotEqual(self.aid, aid2)
        self.assertNotEqual(
            research.author_info(self.project, self.aid)["目录"],
            research.author_info(self.project, aid2)["目录"],
        )
        self.assertEqual(
            self.m.register({"candidate": "candidate"})["博主"]["id"], self.aid
        )
        self.assertEqual(len(research.authors(self.project)["博主"]), 2)

    def test_inventory_has_no_media_tokens_and_does_not_download(self):
        with patch.object(
            rd,
            "upstream",
            return_value={
                "contact": {"username": "v2_test_one@finder"},
                "object": [self.obj],
                "continueFlag": 0,
            },
        ) as api:
            inv = self.m.inventory({"author": self.aid})
        self.assertEqual(api.call_count, 1)
        self.assertNotIn("private-token", json.dumps(inv))
        self.assertEqual(inv["作品"][0]["id"], self.cid)
        self.assertEqual(inv["作品"][0]["指标"]["喜欢"], 0)
        self.assertIsNone(inv["作品"][0]["指标"]["收藏"])
        self.assertEqual(self.m.jobs()["任务"], [])

    def test_pagination_rejects_repeat_marker_and_wrong_author(self):
        inv = self.inventory(marker="page-2", continuing=1)
        with self.assertRaises(ValueError):
            self.inventory(marker="page-2", continuing=1, token=inv["清单ID"])
        with patch.object(
            rd,
            "upstream",
            return_value={
                "contact": {"username": "another@finder"},
                "object": [self.obj],
            },
        ):
            with self.assertRaises(ValueError):
                self.m.inventory({"author": self.aid})

    def test_frozen_selection_rejects_unknown_duplicate_or_unselected_items(self):
        inv = self.inventory()
        for ids in [[123], ["unknown"], [self.cid, self.cid]]:
            with self.assertRaises(ValueError):
                self.m.submit({"inventory": inv["清单ID"], "ids": ids})
        job, item = self.prepared()
        with self.assertRaises(ValueError):
            self.m.control({"job": job["id"], "ids": ["unknown"], "action": "cancel"})

    def test_submit_idempotent_persistent_and_cancel_pending(self):
        job, item = self.prepared()
        again = self.m.submit({"inventory": job["清单ID"], "ids": [self.cid]})
        self.assertTrue(again["复用"])
        self.assertEqual(again["任务"]["id"], job["id"])
        self.assertNotIn("private-token", self.m.job_path(job["id"]).read_text())
        self.assertEqual(
            self.m.control({"job": job["id"], "ids": [self.cid], "action": "cancel"})[
                "任务"
            ]["条目"][0]["状态"],
            "已取消",
        )

    def test_only_selected_objects_are_submitted_and_task_id_is_kept(self):
        job, item = self.prepared()
        with patch.object(
            rd, "upstream", return_value={"tasks": [{"code": 0, "data": {"id": 42}}]}
        ) as api:
            rd.Manager.create_selected(
                self.m,
                job["id"],
                {self.cid: self.obj, "not-selected": {"id": "not-selected"}},
            )
        self.assertEqual(api.call_count, 1)
        self.assertEqual(api.call_args.args[1]["objects"][0]["content"]["id"], self.cid)
        self.assertEqual(self.m.load_job(job["id"])["条目"][0]["任务ID"], 42)

    def test_real_media_archive_hash_identity_and_idempotence(self):
        job, item = self.prepared()
        detail, source = self.detail(job, item)
        self.m.archive(job, item, detail)
        self.m.archive(job, item, detail)
        corpus = research.catalog(self.project, self.aid)
        self.assertEqual(corpus["统计"]["作品"], 1)
        self.assertEqual(corpus["统计"]["视频文件"], 1)
        self.assertEqual(corpus["作品"][0]["描述"], "完整视频描述")
        self.assertEqual(corpus["作品"][0]["指标"]["喜欢"], 0)
        info = research.author_info(self.project, self.aid)
        manifest = next((self.project / info["目录"]).glob("*/入库清单.json"))
        record = json.loads(manifest.read_text())["文件"][0]
        dest = manifest.parent / record["文件"]
        self.assertEqual(source.read_bytes(), dest.read_bytes())
        self.assertEqual(
            record["SHA256"], hashlib.sha256(source.read_bytes()).hexdigest()
        )
        self.assertGreater(record["时长秒"], 0)

    def test_archive_rejects_other_author_unfinished_partial_and_outside_source(self):
        job, item = self.prepared()
        detail, source = self.detail(job, item)
        for change in [
            {"status": 2},
            {"content_id": "wxchannels:other"},
            {"content": {"accounts": [{"external_id": "wrong@finder"}]}},
            {
                "files": [
                    {
                        "name": "video.mp4.part",
                        "local_path": str(source),
                        "exists": True,
                    }
                ]
            },
            {
                "files": [
                    {
                        "name": "video.mp4",
                        "local_path": str(self.project / "outside.mp4"),
                        "exists": True,
                    }
                ]
            },
        ]:
            with self.assertRaises(ValueError):
                self.m.archive(job, item, {**detail, **change})
        self.assertEqual(research.catalog(self.project, self.aid)["作品"], [])

    def test_failed_upstream_controls_do_not_claim_success(self):
        with patch.object(
            rd,
            "upstream",
            return_value={"results": [{"success": False, "error": "cannot pause"}]},
        ):
            with self.assertRaises(ValueError):
                self.m.task_action("pause", 123)

    def test_cover_source_rejects_local_http_and_credentials(self):
        for url in [
            "http://finder.video.qq.com/a",
            "https://127.0.0.1/a",
            "https://finder.video.qq.com.evil.test/a",
            "https://user:password@finder.video.qq.com/a",
        ]:
            with self.assertRaises(ValueError):
                rd.validate_image_url(url)

    def test_restart_does_not_mark_unsubmitted_work_as_downloaded(self):
        job, item = self.prepared()
        rd.Manager(self.project, worker=False)
        restored = self.m.load_job(job["id"])["条目"][0]
        self.assertEqual(restored["状态"], "下载失败")
        self.assertIsNone(restored["任务ID"])

    def test_failed_submission_can_retry_same_frozen_selection(self):
        job, item = self.prepared()
        item.update({"状态": "下载失败", "错误": "offline"})
        rd.atomic_json(self.m.job_path(job["id"]), job)
        result = self.m.control(
            {"job": job["id"], "ids": [self.cid], "action": "retry"}
        )
        self.assertEqual(result["任务"]["条目"][0]["状态"], "待提交")
        self.m.inventories.clear()
        with self.assertRaises(ValueError):
            self.m.control({"job": job["id"], "ids": [self.cid], "action": "retry"})


if __name__ == "__main__":
    unittest.main()
