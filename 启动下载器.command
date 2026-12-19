#!/bin/sh
cd "$(dirname "$0")" || exit 1
case "$(uname -m)" in
  arm64) exe=bin/zhuque-darwin-arm64 ;;
  x86_64) exe=bin/zhuque-darwin-amd64 ;;
  *) echo "不支持这台 Mac 的处理器。"; exit 1 ;;
esac
if [ ! -x "$exe" ]; then
  echo "缺少可运行的下载器。请核对 GitHub 正式发布包 zhuque-ai-channels.zip 和系统提示。"
  exit 1
fi
echo "朱雀 AI 下载器可能安装根证书和修改系统代理。请保存当前设置，先正常退出其他下载器。"
echo "启动后查看终端地址，默认 http://127.0.0.1:2022/download 。按 Ctrl+C 正常退出。"
printf "确认已了解影响并启动？输入 y 继续，其他输入退出 "
read -r answer
case "$answer" in y|Y) exec "$exe" ;; esac
