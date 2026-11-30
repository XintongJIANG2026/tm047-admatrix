#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
export ADMATRIX_DEMO=1
exec ./start.command
