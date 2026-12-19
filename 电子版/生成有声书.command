#!/bin/bash
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
  echo "========================================================"
  echo "  未检测到 Python 3，请先安装后再双击本文件"
  echo "========================================================"
  echo "安装方式：在终端执行 xcode-select --install 或前往 https://www.python.org/downloads/"
  read -r -p "按回车键退出..."
  exit 1
fi

python3 "tools/export_audio.py"
echo ""
read -r -p "按回车键关闭窗口..."
