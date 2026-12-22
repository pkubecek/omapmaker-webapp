"""
core/run_download_process.py — stahování výškopisu v SAMOSTATNÉM procesu.
Stejný důvod jako run_job_process.py: laspy/numpy/rasterio se nemusí držet
v hlavním procesu (běží 24/7, platí se za jeho paměť) a po stažení se veškerá
paměť vrátí OS.

Volání: python -m app.core.run_download_process <zdroj> <dl_id> <request.json>
Průběh i výsledek zapisuje do status.json. Zrušení = hlavní proces tenhle
proces zabije a uklidí po něm (routes/download.py).
"""
import sys
import json
import os
import threading
import traceback

from .download_store import JOBS_BASE, make_status_helpers


def _download_fn(source: str):
    if source == "cuzk":
        from .downloader import download_cuzk as fn
    elif source == "poland":
        from .poland_downloader import download_poland as fn
    elif source == "austria":
        from .austria_downloader import download_austria as fn
    elif source == "italy":
        from .italy_downloader import download_italy as fn
    elif source == "auto":
        from .multi_source import download_auto as fn
    else:
        raise ValueError(f"Neznámý zdroj: {source}")
    return fn


def main():
    source, dl_id, request_path = sys.argv[1:4]
    read_fn, write_fn = make_status_helpers(os.path.join(JOBS_BASE, source))
    lock = threading.Lock()   # zprávy chodí i ze stahovacích vláken

    def cb(msg):
        with lock:
            s = read_fn(dl_id) or {}
            s["step"] = msg
            s["progress"] = min(s.get("progress", 0) + 5, 90)
            write_fn(dl_id, s)

    try:
        with open(request_path) as f:
            kwargs = json.load(f)
        result = _download_fn(source)(progress_cb=cb, cancel_check=lambda: False, **kwargs)
        write_fn(dl_id, {
            "status": "done",
            "progress": 100,
            "step": "Hotovo!",
            "dmr_path": result.get("dmr_path"),
            "dmp_path": result.get("dmp_path"),
            "crs": result.get("crs"),
            "error": None,
        })
    except Exception as e:
        traceback.print_exc()
        write_fn(dl_id, {
            "status": "error",
            "progress": 0,
            "step": f"Chyba: {e}",
            "dmr_path": None,
            "dmp_path": None,
            "crs": None,
            "error": str(e),
        })


if __name__ == "__main__":
    main()
