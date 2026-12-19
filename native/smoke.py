"""Test the packaged native service with only synthetic, non-starting tasks."""

import argparse
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from build import VERSION


def smoke(binary):
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory).resolve()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        dest = base / "example"
        cfg = base / "config.yaml"
        cfg.write_text(
            f"""api:
  hostname: 127.0.0.1
  port: {port}
proxy:
  enabled: false
  system: false
  skipInstallRootCert: true
download:
  dir: "example"
""",
            encoding="utf-8",
        )
        env = dict(os.environ, HOME=str(base), USERPROFILE=str(base))
        opener = build_opener(ProxyHandler({}))

        def request(route, data=None):
            req = Request(
                url + route,
                data=json.dumps(data).encode() if data else None,
                headers={"Content-Type": "application/json"},
            )
            with opener.open(req, timeout=10) as response:
                payload = json.load(response)
                assert payload["code"] == 0
                return payload["data"]

        cmd = [
            str(binary.resolve()),
            "server",
            "--config",
            str(cfg),
            "--workdir",
            str(base),
        ]
        with subprocess.Popen(
            cmd, cwd=base, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT
        ) as server:
            try:
                for _ in range(100):
                    if server.poll() is not None:
                        raise RuntimeError("Test server stopped")
                    try:
                        status = request("/api/status")
                        break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise TimeoutError("Test server did not start")
                assert (
                    status["version"] == VERSION
                    and status["proxy"]["listening"] is False
                )
                assert dest.is_dir() and (base / "data.db").exists()

                def item(i):
                    return {
                        "platform": "wxchannels",
                        "auto_start": False,
                        "content": {
                            "id": str(12345678901234567890 + i),
                            "contact": {"username": "test@finder", "nickname": "小店"},
                            "createtime": 1770804001 + i,
                            "likeCount": i,
                            "favCount": 100001,
                            "forwardCount": 100 - i,
                            "commentCount": None,
                            "objectDesc": {
                                "mediaType": 4,
                                "description": f"测试作品 {i}",
                                "media": [
                                    {
                                        "videoPlayLen": 1,
                                        "url": url + "/fixture.mp4",
                                        "fileSize": 100,
                                    }
                                ],
                            },
                        },
                    }

                created = request(
                    "/api/v1/download_task/create",
                    {"objects": [item(i) for i in range(55)]},
                )
                assert len(created["ids"]) == 55
                route = "/api/v1/download_task/list?zq_sort=forwards&status=0"
                page = request(route + "&page_size=50&page=2")
                assert (
                    len(page["list"]) == 5 and page["list"][0]["zhuque"]["liked"] == 50
                )
                rows = request(route + "&zq_export=1")["list"]
                assert (
                    len(rows) == 55
                    and rows[0]["content_id"] == "wxchannels:12345678901234567890"
                )
                assert [r["zhuque"]["forwards"] for r in rows] == list(
                    range(100, 45, -1)
                )
                assert (
                    rows[0]["zhuque"]["liked"] == 0
                    and rows[0]["zhuque"]["comments"] is None
                )
                assert "test@finder" not in str(rows) and url not in str(rows)
                assert (
                    request(route + "&zq_dir=asc")["list"][0]["zhuque"]["forwards"]
                    == 46
                )
                print(
                    "PASS",
                    VERSION,
                    "custom directory, status, sorting, paging and export",
                )
            finally:
                if server.poll() is None:
                    server.terminate()
                    try:
                        server.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        server.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    smoke(parser.parse_args().binary)
