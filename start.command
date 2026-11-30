#!/bin/bash
# macOS double-click launcher. No downloads, package installs or cloud calls.
set -euo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$PROJECT_DIR"

fail() {
  printf '\n%s\n' "$1" >&2
  if [ -t 0 ]; then
    printf '按回车关闭此窗口。\n' >&2
    read -r _admatrix_reply || true
  fi
  exit 1
}

if [ -n "${ADMATRIX_PYTHON:-}" ]; then
  PYTHON_BIN="$ADMATRIX_PYTHON"
elif [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
  PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  fail '未找到 Python。请安装 Python 3.10 或更新版本（建议 3.12），再运行 start.command。'
fi

[ -x "$PYTHON_BIN" ] || fail "Python 不可执行：$PYTHON_BIN"
"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' ||
  fail "当前 Python 低于 3.10：${PYTHON_BIN}。请使用 Python 3.12，或用 ADMATRIX_PYTHON 指定解释器。"

if ! "$PYTHON_BIN" -c 'import openpyxl; assert openpyxl.__version__ == "3.1.5"' >/dev/null 2>&1; then
  printf '\n缺少匹配的 Excel 依赖 openpyxl==3.1.5。启动器不会自动安装。\n'
  printf '请在本项目目录建立独立环境并安装 requirements：\n\n'
  printf '  "%s" -m venv .venv\n' "$PYTHON_BIN"
  printf '  .venv/bin/python -m pip install -r requirements.txt\n'
  printf '  ADMATRIX_PYTHON="$PWD/.venv/bin/python" ./start.command\n\n'
  fail '安装步骤需访问 Python 包源；也可直接运行 .venv/bin/python server/app.py。'
fi

[ -f "$PROJECT_DIR/web/dist/index.html" ] ||
  fail '未找到预构建前端 web/dist/index.html。请使用完整作品包，或按 README 在 web 目录构建。'

printf '\n星衡 AdMatrix · 本地单用户 POC\n'
"$PYTHON_BIN" -c 'import sys, openpyxl; print("Python " + sys.version.split()[0] + " / openpyxl " + openpyxl.__version__)'
printf '打开浏览器访问：http://127.0.0.1:%s\n' "${ADMATRIX_PORT:-8765}"
printf '按 Ctrl+C 停止；重启后文件导入和素材附件需重导，已保存的周报快照保留。\n\n'
if [ "${ADMATRIX_DEMO:-0}" = 1 ]; then
  exec "$PYTHON_BIN" "$PROJECT_DIR/scripts/start_demo.py"
fi
exec "$PYTHON_BIN" "$PROJECT_DIR/server/app.py"
