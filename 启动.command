#!/bin/sh
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
python3 app.py || { echo "请检查 Python 3.11+ 或参阅 README.md。回车退出"; read -r answer; }
