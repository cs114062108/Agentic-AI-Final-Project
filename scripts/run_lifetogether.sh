#!/usr/bin/env bash
set -euo pipefail

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$project_dir"
mkdir -p saves

runtime_python=${LIFE_RUNTIME_PYTHON:-}
if [[ -z "$runtime_python" && -f saves/runtime_python.txt ]]; then
    IFS= read -r runtime_python < saves/runtime_python.txt
fi
if [[ -z "$runtime_python" || ! -x "$runtime_python" ]]; then
    echo '請先將可執行環境的 Python 完整路徑存入 saves/runtime_python.txt。' >&2
    exit 1
fi

# One writer per project, including both foreground and nohup launches.
exec 9> saves/bot-runtime.lock
if ! flock -n 9; then
    echo '這個專案已有一個啟動器在執行。' >&2
    exit 1
fi
"$runtime_python" -c 'import discord, gspread, openai' || exit 1
printf '%s\n' "$$" > saves/bot-runtime.pid
exec "$runtime_python" -u mainbot.py
