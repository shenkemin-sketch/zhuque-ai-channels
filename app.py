"""朱雀 AI 视频号采集台 · 本机入口，Python 3.11+。"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import research
import research_download as rd

WEB = Path(__file__).resolve().parent / "web"
FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}


def dispatch(m, route, body):
    if route == "/status":
        return {**m.service(), **research.authors(m.project), "目录": str(m.project)}
    if route == "/jobs":
        return research.results(m)
    if route == "/reveal":
        target = research.media_path(
            m.project, body["author"], body["day"], body["id"], "video"
        )
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(target)])
        elif sys.platform == "win32":
            subprocess.Popen(["explorer.exe", "/select,", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target.parent)])
        return {}
    if route == "/catalog":
        return research.catalog(m.project, body["author"])
    if route == "/folder":
        if sys.platform == "win32":
            os.startfile(m.project)
        else:
            subprocess.Popen(
                ["open" if sys.platform == "darwin" else "xdg-open", str(m.project)]
            )
        return {}
    if route == "/submit" and not shutil.which("ffprobe"):
        raise ValueError("视频归档需要 FFmpeg 中的 ffprobe。仍可导出互动数据。")
    actions = {
        "/search": m.search,
        "/register": m.register,
        "/inventory": m.inventory,
        "/submit": m.submit,
        "/control": m.control,
    }
    if route not in actions:
        raise ValueError("未知操作")
    return actions[route](body)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def allowed(self):
        return self.headers.get("Host") == self.server.address

    def reply(self, code, data, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def media(self, match):
        if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return self.reply(403, {})
        try:
            path = research.media_path(self.server.manager.project, *match.groups())
            size = path.stat().st_size
            stream = path.open("rb")
        except (OSError, ValueError, KeyError, TypeError):
            return self.reply(404, {})
        with stream:
            start, end = 0, size - 1
            req = self.headers.get("Range")
            if req:
                span = re.fullmatch(r"bytes=([0-9]{0,19})-([0-9]{0,19})", req)
                if span and any(span.groups()):
                    left, right = span.groups()
                    if left:
                        start = int(left)
                        if right:
                            end = min(int(right), end)
                    else:
                        start = max(0, size - int(right))
                else:
                    start = size
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            self.send_response(206 if req else 200)
            if req:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header(
                "Content-Type",
                {
                    ".mp4": "video/mp4",
                    ".jpg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                }[path.suffix],
            )
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Cache-Control", "private, no-cache")
            self.end_headers()
            stream.seek(start)
            try:
                while start <= end:
                    data = stream.read(min(262144, end - start + 1))
                    if not data:
                        break
                    self.wfile.write(data)
                    start += len(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self):
        if not self.allowed():
            return self.reply(403, {})
        match = re.fullmatch(
            r"/media/(wx-[a-f0-9]{16})/([0-9-]{10})/([0-9]{1,25})/(cover|video)",
            self.path,
        )
        if match:
            return self.media(match)
        item = FILES.get(urlsplit(self.path).path)
        if not item:
            return self.reply(404, {})
        self.reply(200, (WEB / item[0]).read_bytes(), item[1])

    def do_POST(self):
        if (
            not self.allowed()
            or self.headers.get("Origin") != "http://" + self.server.address
            or self.headers.get("Content-Type") != "application/json"
            or self.headers.get("X-Zhuque") != "1"
        ):
            return self.reply(403, {"error": "请从本机启动页操作"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                raise ValueError("请求长度无效")
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("需要 JSON 对象")
            data = dispatch(self.server.manager, self.path, body)
        except (OSError, ValueError) as exc:
            return self.reply(400, {"error": rd.safe_error(exc)})
        except (KeyError, TypeError, AttributeError, IndexError):
            return self.reply(
                400, {"error": "数据格式不匹配，请检查下载器版本和本地索引。"}
            )
        self.reply(200, data)


def serve(root, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.address = "127.0.0.1:" + str(server.server_port)
    root.mkdir(parents=True, exist_ok=True)
    server.manager = rd.Manager(root)
    return server


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("请使用 Python 3.11 或更新版本")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data", type=Path, default=Path.home() / "朱雀AI视频号资料")
    parser.add_argument("--port", type=int, default=3268)
    parser.add_argument("--upstream-port", type=int, default=2022)
    args = parser.parse_args()
    if not 1 <= args.upstream_port <= 65535:
        parser.error("下载器端口无效")
    rd.API = f"http://127.0.0.1:{args.upstream_port}"
    if sys.platform != "win32":
        os.umask(0o077)
    try:
        server = serve(args.data.expanduser().resolve(), args.port)
    except OSError as exc:
        sys.exit(f"启动失败，请检查端口是否已占用、资料目录能否写入。{exc}")
    with server:
        url = "http://" + server.address + "/"
        print(
            "朱雀 AI 视频号采集台",
            url,
            "\n资料目录",
            server.manager.project,
            "\n按 Ctrl+C 退出。下载器需单独退出。",
            flush=True,
        )
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.manager.stopped.set()
