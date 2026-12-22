"""
core/download_store.py — stav stahování (JOBS_DIR/<zdroj>/<dl_id>/status.json).
Vytaženo z routes/download.py, aby ho mohl zapisovat i podproces
(run_download_process.py) bez importu FastAPI.
"""
import os
import json
import threading

JOBS_BASE = os.environ.get("OMAPMAKER_JOBS_DIR", "./jobs")


def make_status_helpers(base_dir: str):
    os.makedirs(base_dir, exist_ok=True)

    def status_path(dl_id):
        return os.path.join(base_dir, dl_id, "status.json")

    def read_status(dl_id):
        p = status_path(dl_id)
        if not os.path.exists(p):
            return None
        with open(p) as f:
            return json.load(f)

    def write_status(dl_id, data):
        p = status_path(dl_id)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        # Přes dočasný soubor + os.replace: souběžný read_status (polling
        # z frontendu) jinak občas trefí zkrácený prázdný soubor → HTTP 500.
        tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, p)

    return read_status, write_status
