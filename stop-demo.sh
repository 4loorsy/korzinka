#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
.venv/bin/python - <<'PY'
import os, signal
from backend.config import Settings
path = Settings.from_env().data_dir / "demo-state.json"
if not path.exists():
    raise SystemExit("Магазин сейчас не запущен")
import json
pid = json.loads(path.read_text())["pid"]
# Check the PID has not been reused by an unrelated process.
from pathlib import Path
if b"backend.demo" not in Path(f"/proc/{pid}/cmdline").read_bytes():
    raise SystemExit("PID уже относится к другому процессу; остановка отменена")
os.kill(pid, signal.SIGTERM)
print("Отправлена команда остановки магазина")
PY
