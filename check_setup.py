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
from http.client import HTTPException
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "v1.2.0"
REVIEWED = "v261123"
REPOS = {
    "采集台": "shenkemin-sketch/zhuque-ai-channels",
    "原下载器": "ltaoo/wx_channels_download",
}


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


def native_binary():
    system = platform.system().lower()
    machine = platform.machine().lower()
    arch = {
        "aarch64": "arm64",
        "arm64": "arm64",
        "x86_64": "amd64",
        "amd64": "amd64",
    }.get(machine)
    if not arch or system not in ("darwin", "windows"):
        return None
    return "bin/zhuque-" + system + "-" + arch + (".exe" if system == "windows" else "")


def environment():
    missing = [f for f in REQUIRED if not (ROOT / f).is_file()]
    native = native_binary()
    return {
        "采集台版本": VERSION,
        "随包下载器": native
        if native and (ROOT / native).is_file()
        else "未找到适用程序，请核对正式发布包和架构",
        "上游核对版本": REVIEWED,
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


def connection(port, report=None):
    # 使用采集台相同的本机协议，只读取运行和连接状态，不请求账号与作品。
    import research_download as rd

    previous = rd.API
    try:
        rd.API = "http://127.0.0.1:" + str(port)
        status = rd.upstream("/api/status", timeout=2)
        raw = status.get("version")
        if (
            report is not None
            and isinstance(raw, str)
            and re.fullmatch(r"v?[0-9]{6}(?:[-.][a-zA-Z0-9.-]{1,48})?", raw)
        ):
            report["运行中下载器版本"] = raw
            report["下载器界面"] = (
                "朱雀 AI " + VERSION
                if raw.lstrip("v") == REVIEWED[1:] + "-zhuque-" + VERSION[1:]
                else "版本不匹配，请核对实际启动的下载器"
            )
        running = status.get("api", {}).get("listening")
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


class RejectRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("发布地址发生变化")


def latest_tag(name):
    repo = REPOS[name]
    req = Request(
        f"https://api.github.com/repos/{repo}/releases/latest",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Zhuque-release-check",
        },
    )
    with build_opener(RejectRedirect()).open(req, timeout=7) as response:
        data = json.loads(response.read(1_000_000))
    if (
        not isinstance(data, dict)
        or data.get("draft") is not False
        or data.get("prerelease") is not False
    ):
        raise ValueError("未确认正式版")
    tag = data.get("tag_name")
    pattern = (
        r"v[0-9]{6}" if name == "原下载器" else r"v[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}"
    )
    if not isinstance(tag, str) or not re.fullmatch(pattern, tag):
        raise ValueError("版本格式待核对")
    return tag


def compare_versions(current, latest):
    if current is None:
        return "未知"
    if current.lstrip("v") == REVIEWED[1:] + "-zhuque-" + VERSION[1:]:
        return (
            "朱雀内置版，上游基线一致"
            if latest == REVIEWED
            else "朱雀内置版，请核对上游变化"
        )
    if not re.fullmatch(r"v?(?:[0-9]{6}|[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5})", current):
        return "定制版，请人工核对"

    def parts(v):
        return tuple(map(int, v.lstrip("v").split(".")))

    a, b = parts(current), parts(latest)
    return "有新版" if a < b else "与正式版一致" if a == b else "高于正式版，需核对"


def release_report(running=None):
    # 本地版本不传给 GitHub。只读取固定仓库的正式版元数据。
    result = {}
    ok = True
    for name, repo in REPOS.items():
        item = {"发布页": f"https://github.com/{repo}/releases/latest"}
        result[name] = item
        try:
            latest = latest_tag(name)
        except (OSError, ValueError, HTTPException):
            ok = False
            item["结果"] = "未核实，请查看发布页"
            continue
        item["最新正式版"] = latest
        item["本机对比"] = compare_versions(
            VERSION if name == "采集台" else running, latest
        )
        if name == "原下载器":
            item["接口核对"] = (
                "已对照该版源码" if latest == REVIEWED else "需重新核对接口及说明书"
            )
    return result, ok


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
    missing_authors = 0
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
            or (
                not aid
                and not (
                    "任务编号" in row
                    and str(row["任务编号"]).isdigit()
                    and row["来源"] == "视频号"
                )
            )
            or row["来源"] not in ("视频号", "虚构示例")
        ):
            raise ValueError
        if path.suffix.lower() == ".csv" and any(v is None for v in row.values()):
            raise ValueError
        if not row["采集时间"]:
            missing_times += 1
        origins.add(row["来源"])
        if aid:
            authors.add(aid)
        else:
            missing_authors += 1
        ids.add((aid, cid))
    valid = (expected is None or len(rows) == expected) and (
        source is None or origins == {source}
    )
    return {
        "核验通过": valid,
        "来源": sorted(origins),
        "行数": len(rows),
        "博主数": len(authors),
        "缺博主编号行数": missing_authors,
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
    parser.add_argument(
        "--updates",
        action="store_true",
        help="联网查询两个项目的 GitHub 最新正式版，不安装",
    )
    args = parser.parse_args()
    if not 1 <= args.upstream_port <= 65535:
        parser.error("下载器端口无效")
    if args.verify is not None:
        if args.connection or args.media or args.updates:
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
            data["连接"] = connection(args.upstream_port, data)
            if data["连接"] != "微信已连接" and not code:
                code = 3
        if args.updates:
            data["版本检查"], ok = release_report(data.get("运行中下载器版本"))
            if not ok and not code:
                code = 5
    print(json.dumps(data, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
