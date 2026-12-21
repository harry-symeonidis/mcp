import json
from pathlib import Path

STATE = Path.home() / ".uploader-state.json"


def changed_since_last_run(folder):
    """Return the files in folder modified since the last run, oldest first."""
    last = json.loads(STATE.read_text())["last_run"] if STATE.exists() else 0
    files = [p for p in folder.iterdir() if p.is_file() and p.stat().st_mtime > last]
    return sorted(files, key=lambda p: p.stat().st_mtime)
