"""给 Codex 的只读检查。默认不联网，不创建资料库，不启动或修改系统服务。"""

import argparse
import csv
import io
import json
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUIRED = (
    "AGENTS.md",
    "docs/CODEX.md",
    "app.py",
    "research.py",
    "research_download.py",
    "web/index.html",
    "web/app.js",
    "web/style.css",
)
COLUMNS = (
    "来源",
    "博主编号",
    "作品ID",
    "作品描述",
    "发布时间_北京",
    "喜欢",
    "点赞／推荐",
    "评论",
    "转发",
    "采集时间",
)


def environment():
    missing = [f for f in REQUIRED if not (ROOT / f).is_file()]
    return {
        "系统": platform.system(),
        "处理器": platform.machine(),
        "Python": platform.python_version(),
        "Python可用": sys.version_info >= (3, 11),
        "缺少文件": missing,
        "找到ffprobe": bool(shutil.which("ffprobe")),
    }


def probe_version():
    program = shutil.which("ffprobe")
    if not program:
        return False
    try:
        result = subprocess.run(
            [program, "-version"],
            capture_output=True,
            timeout=6,
            stdin=subprocess.DEVNULL,
        )
        return result.returncode == 0 and result.stdout.startswith(b"ffprobe version")
    except (OSError, subprocess.SubprocessError):
        return False


def connection(port):
    # 使用采集台相同的本机协议，只读取运行和连接状态，不请求账号与作品。
    import research_download as rd

    previous = rd.API
    try:
        rd.API = "http://127.0.0.1:" + str(port)
        running = rd.upstream("/api/status", timeout=2).get("api", {}).get("listening")
        if running is not True:
            return "下载器未就绪或响应不匹配"
        available = rd.upstream("/api/channels/status", timeout=2).get("available")
        if available is True:
            return "微信已连接"
        if available is False:
            return "请打开视频号"
        return "下载器已响应，微信连接状态未知"
    except (OSError, ValueError, AttributeError, TypeError):
        return "下载器未连接或接口不兼容"
    finally:
        rd.API = previous


def verify(path, expected=None, source=None):
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".csv":
        rows = list(csv.DictReader(io.StringIO(text, newline=""), strict=True))
    elif path.suffix.lower() == ".json":
        rows = json.loads(text)
    else:
        raise ValueError
    if not isinstance(rows, list) or not rows:
        raise ValueError
    missing_times = 0
    ids = set()
    origins = set()
    authors = set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or None in row
            or not all(k in row for k in COLUMNS)
        ):
            raise ValueError
        cid = row["作品ID"]
        if not isinstance(cid, str):
            raise ValueError
        if path.suffix.lower() == ".csv" and cid.startswith("'"):
            cid = cid[1:]
        if not re.fullmatch(r"[0-9]{1,25}", cid):
            raise ValueError
        aid = row["博主编号"]
        if (
            not isinstance(aid, str)
            or not aid
            or row["来源"] not in ("视频号", "虚构示例")
        ):
            raise ValueError
        if path.suffix.lower() == ".csv" and any(v is None for v in row.values()):
            raise ValueError
        if not row["采集时间"]:
            missing_times += 1
        origins.add(row["来源"])
        authors.add(aid)
        ids.add((aid, cid))
    valid = (expected is None or len(rows) == expected) and (
        source is None or origins == {source}
    )
    return {
        "核验通过": valid,
        "来源": sorted(origins),
        "行数": len(rows),
        "博主数": len(authors),
        "缺采集时间行数": missing_times,
        "不同作品数": len(ids),
        "重复行数": len(rows) - len(ids),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--media",
        action="store_true",
        help="实际执行 ffprobe -version，仅下载归档时需要",
    )
    parser.add_argument(
        "--connection", action="store_true", help="检查已确认的本机下载器与微信连接"
    )
    parser.add_argument(
        "--upstream-port", type=int, default=2022, help="本机下载器端口"
    )
    parser.add_argument("--verify", type=Path, help="仅读取指定的 CSV 或 JSON 导出文件")
    parser.add_argument("--expect", type=int, help="应有行数，配合 --verify")
    parser.add_argument(
        "--source", choices=["视频号", "虚构示例"], help="预期来源，配合 --verify"
    )
    args = parser.parse_args()
    if not 1 <= args.upstream_port <= 65535:
        parser.error("下载器端口无效")
    if args.verify is not None:
        if args.connection or args.media:
            parser.error("请单独执行导出检查")
        try:
            data = verify(args.verify, args.expect, args.source)
        except (OSError, ValueError, TypeError, csv.Error):
            data = {
                "核验通过": False,
                "问题": "未能读取完整导出。检查文件路径、UTF-8、列名、来源和作品编号。",
            }
        code = 0 if data["核验通过"] else 4
    else:
        if args.expect is not None or args.source:
            parser.error("需同时指定 --verify")
        data = environment()
        code = 0 if data["Python可用"] and not data["缺少文件"] else 2
        if not code and args.media:
            data["ffprobe可执行"] = probe_version()
            if not data["ffprobe可执行"]:
                code = 2
        if args.connection and data["Python可用"] and not data["缺少文件"]:
            data["连接"] = connection(args.upstream_port)
            if data["连接"] != "微信已连接" and not code:
                code = 3
    print(json.dumps(data, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
