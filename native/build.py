"""Build the pinned native downloader in a disposable checkout. Never start it."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = "https://github.com/ltaoo/wx_channels_download.git"
BASE = "faf36a338b5d441886dd3490273e9460bc8ed3ce"
VERSION = "261123-zhuque-1.2.0"
TARGETS = ("darwin-arm64", "darwin-amd64", "windows-amd64", "windows-arm64")
TAGS = "with_gvisor,embed_inject,sqlite_only,embed_frontend_inject"
HERE = Path(__file__).resolve().parent


def build():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="新建目录，不覆盖已有程序"
    )
    parser.add_argument("--source", help="可选，本机已包含 v261123 标签的 Git 仓库路径")
    parser.add_argument("--target", choices=TARGETS, action="append")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "source"
        source = str(Path(args.source).resolve()) if args.source else SOURCE
        subprocess.run(
            [
                "git",
                "clone",
                "--no-local",
                "--branch",
                "v261123",
                "--depth",
                "1",
                source,
                str(src),
            ],
            check=True,
        )
        if (
            subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=src, text=True
            ).strip()
            != BASE
        ):
            raise SystemExit("原仓库标签与已复核提交不一致")
        if (src / "LICENSE").read_bytes() != (
            HERE.parent / "LICENSE.upstream"
        ).read_bytes():
            raise SystemExit("请核对上游许可")
        subprocess.run(
            ["git", "apply", "--check", str(HERE / "zhuque.patch")], cwd=src, check=True
        )
        subprocess.run(
            ["git", "apply", str(HERE / "zhuque.patch")], cwd=src, check=True
        )
        env = dict(os.environ, CGO_ENABLED="0", GOWORK="off")
        flags = ["-mod=readonly", "-trimpath", "-buildvcs=false", "-tags=" + TAGS]
        subprocess.run(
            [
                "go",
                "test",
                *flags,
                "./internal/services",
                "./internal/api",
                "./internal/config",
            ],
            cwd=src,
            env=env,
            check=True,
        )
        for target in args.target or TARGETS:
            system, arch = target.split("-")
            dest = out / ("zhuque-" + target + (".exe" if system == "windows" else ""))
            subprocess.run(
                [
                    "go",
                    "build",
                    *flags,
                    "-ldflags",
                    "-s -w -X main.Mode=release -X main.AppVer=" + VERSION,
                    "-o",
                    str(dest),
                    ".",
                ],
                cwd=src,
                env=dict(env, GOOS=system, GOARCH=arch),
                check=True,
            )


if __name__ == "__main__":
    build()
