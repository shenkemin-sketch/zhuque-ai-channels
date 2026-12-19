"""在临时目录检查交付包、模拟连接和导出验收，无需真实微信。"""

import csv
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_setup as check
import research_download as rd


class GuideTest(unittest.TestCase):
    def test_instructions_and_relative_links(self):
        self.assertFalse(check.environment()["缺少文件"])
        for rel in ("README.md", "AGENTS.md", "docs/CODEX.md"):
            doc = check.ROOT / rel
            for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
                if "://" not in link:
                    self.assertTrue((doc.parent / link).is_file(), link)

    def test_offline_default_does_not_contact_service(self):
        with (
            patch.object(rd, "upstream", side_effect=AssertionError),
            patch("check_setup.shutil.which", return_value=None),
        ):
            self.assertFalse(check.environment()["找到ffprobe"])
            self.assertFalse(check.probe_version())

    def test_connection_states(self):
        prior = rd.API
        for available, expected in [
            (True, "微信已连接"),
            (False, "请打开视频号"),
            (None, "下载器已响应，微信连接状态未知"),
        ]:
            with patch.object(
                rd,
                "upstream",
                side_effect=[{"api": {"listening": True}}, {"available": available}],
            ) as calls:
                self.assertEqual(check.connection(2025), expected)
                self.assertEqual(
                    [c.args[0] for c in calls.call_args_list],
                    ["/api/status", "/api/channels/status"],
                )
        with patch.object(rd, "upstream", side_effect=ConnectionRefusedError()):
            self.assertEqual(check.connection(2025), "下载器未连接或接口不兼容")
        self.assertEqual(rd.API, prior)

    def test_updates_are_opt_in(self):
        with (
            patch.object(sys, "argv", ["check_setup.py"]),
            patch("builtins.print"),
            patch.object(check, "build_opener", side_effect=AssertionError),
        ):
            self.assertEqual(check.main(), 0)
        with (
            patch.object(sys, "argv", ["check_setup.py", "--updates"]),
            patch("builtins.print"),
            patch.object(
                check, "latest_tag", side_effect=[TimeoutError(), check.REVIEWED]
            ),
        ):
            self.assertEqual(check.main(), 5)

    def test_release_tag_guard(self):
        with patch.object(check, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            data = {"draft": False, "prerelease": False, "tag_name": "v261123"}
            response.read.return_value = json.dumps(data).encode()
            self.assertEqual(check.latest_tag("原下载器"), "v261123")
            self.assertEqual(
                opener.return_value.open.call_args.args[0].full_url,
                "https://api.github.com/repos/ltaoo/wx_channels_download/releases/latest",
            )
            for change in (
                {"draft": True},
                {"prerelease": True},
                {"tag_name": "v1.2.3"},
                {"tag_name": "v261123-rc"},
            ):
                response.read.return_value = json.dumps({**data, **change}).encode()
                with self.assertRaises(ValueError):
                    check.latest_tag("原下载器")

    def test_compare_running_versions(self):
        report = {}
        version = "260907-custom-1"
        with patch.object(
            rd,
            "upstream",
            side_effect=[
                {"api": {"listening": True}, "version": version},
                {"available": False},
            ],
        ):
            self.assertEqual(check.connection(2025, report), "请打开视频号")
        self.assertEqual(report["运行中下载器版本"], version)
        with patch.object(check, "latest_tag", side_effect=[check.VERSION, "270101"]):
            result, ok = check.release_report(version)
        self.assertTrue(ok)
        self.assertEqual(result["采集台"]["本机对比"], "与正式版一致")
        self.assertIn("定制版", result["原下载器"]["本机对比"])
        self.assertIn("需重新核对", result["原下载器"]["接口核对"])
        self.assertEqual(check.compare_versions("v1.1.2", "v1.1.10"), "有新版")
        self.assertEqual(check.compare_versions("260907", "v261123"), "有新版")
        self.assertEqual(check.compare_versions(None, "v261123"), "未知")

    def test_native_identification(self):
        version = "261123-zhuque-1.2.0"
        report = {}
        for module in (check, rd):
            with patch.object(
                rd,
                "upstream",
                side_effect=[
                    {"version": version, "api": {"listening": True}},
                    {"available": False},
                ],
            ):
                if module is check:
                    check.connection(2022, report)
                    self.assertEqual(report["下载器界面"], "朱雀 AI " + check.VERSION)
                else:
                    self.assertEqual(
                        rd.Manager.service(None)["朱雀下载页"], rd.API + "/download"
                    )
        with patch.object(
            rd,
            "upstream",
            side_effect=[
                {"version": "261123", "api": {"listening": True}},
                {"available": True},
            ],
        ):
            self.assertFalse(rd.Manager.service(None)["朱雀下载页"])
        with (
            patch.object(check.platform, "system", return_value="Windows"),
            patch.object(check.platform, "machine", return_value="AMD64"),
        ):
            self.assertEqual(check.native_binary(), "bin/zhuque-windows-amd64.exe")

    def test_export(self):
        row = dict.fromkeys(check.COLUMNS, None)
        row.update(
            {
                "来源": "虚构示例",
                "博主编号": "demo",
                "作品ID": "98765432101234567890",
                "作品描述": "换行\n带,逗号",
                "喜欢": 0,
                "采集时间": "2026-01-01T00:00:00+08:00",
            }
        )
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "测试 导出.json"
            path.write_text(json.dumps([row, row]), encoding="utf-8")
            self.assertTrue(check.verify(path, 2, "虚构示例")["核验通过"])
            self.assertEqual(check.verify(path)["重复行数"], 1)
            self.assertFalse(check.verify(path, 2, "视频号")["核验通过"])
            self.assertFalse(check.verify(path, 3)["核验通过"])
            csvpath = path.with_suffix(".csv")
            with csvpath.open("w", encoding="utf-8-sig", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=check.COLUMNS)
                writer.writeheader()
                writer.writerow({**row, "作品ID": "'" + row["作品ID"]})
            self.assertTrue(check.verify(csvpath, 1, "虚构示例")["核验通过"])
            for broken in [
                [],
                [{}],
                [{**row, "作品ID": 123}],
                [{**row, "作品ID": "1.23e+19"}],
            ]:
                path.write_text(json.dumps(broken), encoding="utf-8")
                with self.assertRaises(ValueError):
                    check.verify(path)
