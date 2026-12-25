#!/usr/bin/env bash
# 小米路由管家 - macOS / Linux 启动脚本
set -e
cd "$(dirname "$0")"

MI_HOST="${MI_HOST:-192.168.31.1}"
MI_PORT="${MI_PORT:-8900}"

echo "============================================================"
echo " 小米路由管家"
echo " 目标路由: $MI_HOST"
echo " 面板地址: http://127.0.0.1:$MI_PORT/"
echo "============================================================"
echo

exec python3 panel.py "$MI_HOST" "$MI_PORT"
