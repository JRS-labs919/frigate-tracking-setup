#!/usr/bin/env bash
# Run the camera helper inside the running Frigate container.
#   ./tools/ptz.sh presets   cam_1
#   ./tools/ptz.sh save-home cam_1
#   ./tools/ptz.sh calibrate cam_1
set -euo pipefail
cd "$(dirname "$0")/.."
exec docker compose exec -T frigate python3 - "$@" < tools/ptz_tool.py
