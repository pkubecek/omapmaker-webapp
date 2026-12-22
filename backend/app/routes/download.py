"""
routes/download.py — stahování dat z ČÚZK, GUGiK (Polsko), BEV (Rakousko), SITR (Sicílie) a automaticky podle oblasti (DE, CH, FR, NL, AT, spojení přes hranice) jako background job.
"""
import os
import uuid
import json
import shutil
import math
import subprocess
import sys
import threading
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

# Downloadery (laspy, numpy, rasterio...) se tu NEimportují — běží v podprocesu,
# ať hlavní proces zůstane malý.
from ..core.download_store import JOBS_BASE, make_status_helpers as _make_status_helpers

router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_cuzk_read, _cuzk_write = _make_status_helpers(JOBS_BASE + "/cuzk")
_pl_read,   _pl_write   = _make_status_helpers(JOBS_BASE + "/poland")
_at_read,   _at_write   = _make_status_helpers(JOBS_BASE + "/austria")
_it_read,   _it_write   = _make_status_helpers(JOBS_BASE + "/italy")
_auto_read, _auto_write = _make_status_helpers(JOBS_BASE + "/auto")

# dl_id -> threading.Event; nastavením se běžícímu downloaderu signalizuje zrušení
_cancel_events: dict[str, threading.Event] = {}


def _request_cancel(dl_id: str) -> bool:
    """Nastaví cancel event pro běžící stahování. Vrátí False, pokud dl_id neběží."""
    ev = _cancel_events.get(dl_id)
    if ev is None:
        return False
    ev.set()
    return True


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class BboxModel(BaseModel):
    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float

class CuzkRequest(BaseModel):
    bbox: BboxModel
    dsm_type: str = "DMPOK"

class PolandRequest(BaseModel):
    bbox: BboxModel
    use_lidar_point_cloud: bool = True

class AustriaRequest(BaseModel):
    bbox: BboxModel

class ItalyRequest(BaseModel):
    bbox: BboxModel

class AutoRequest(BaseModel):
    bbox: BboxModel
    dsm_type: str = "DMPOK"
    group: str | None = None   # None = všechny zdroje v oblasti, jinak např. "de"


# Limit velikosti oblasti — velký výběr (desítky dlaždic DMP) vyčerpá RAM
# celého kontejneru. Stejné přiblížení výpočtu jako ve frontendu (MapView.jsx).
MAX_BBOX_SIDE_KM = float(os.environ.get("MAX_BBOX_SIDE_KM", "7"))


def _check_bbox_size(b: "BboxModel"):
    h_km = (b.max_lat - b.min_lat) * 111
    w_km = (b.max_lon - b.min_lon) * 111 * math.cos(math.radians((b.min_lat + b.max_lat) / 2))
    if w_km > MAX_BBOX_SIDE_KM + 0.05 or h_km > MAX_BBOX_SIDE_KM + 0.05:
        raise HTTPException(
            status_code=422,
            detail=f"Vybraná oblast je příliš velká ({w_km:.1f} × {h_km:.1f} km). "
                   f"Maximum je {MAX_BBOX_SIDE_KM:g} × {MAX_BBOX_SIDE_KM:g} km.",
        )


# ---------------------------------------------------------------------------
# Generic background runner
# ---------------------------------------------------------------------------

def _run_download(dl_id, source, kwargs, read_fn, write_fn):
    """Spustí stahování v samostatném procesu (core/run_download_process.py),
    ten zapisuje průběh i výsledek. Vlákno tady jen čeká na konec procesu
    a řeší zrušení a pád."""
    cancel_event = threading.Event()
    _cancel_events[dl_id] = cancel_event
    out_dir = kwargs["out_dir"]

    def _final(status, step, error):
        write_fn(dl_id, {
            "status": status, "progress": 0, "step": step,
            "dmr_path": None, "dmp_path": None, "crs": None, "error": error,
        })

    def _run():
        proc = None
        try:
            request_path = os.path.join(out_dir, "request.json")
            with open(request_path, "w") as f:
                json.dump(kwargs, f)
            proc = subprocess.Popen([sys.executable, "-m", "app.core.run_download_process",
                                     source, dl_id, request_path])
            while proc.poll() is None:
                if cancel_event.wait(0.5):
                    proc.kill()
                    proc.wait()
            if cancel_event.is_set():
                shutil.rmtree(out_dir, ignore_errors=True)
                _final("cancelled", "Zrušeno uživatelem.", None)
            elif (read_fn(dl_id) or {}).get("status") not in ("done", "error"):
                # Proces zanikl bez výsledku (typicky nedostatek paměti)
                _final("error", f"Chyba: stahování skončilo neočekávaně (kód {proc.returncode})",
                       f"Exit code {proc.returncode}")
        except Exception as e:
            import traceback; traceback.print_exc()
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait()
            _final("error", f"Chyba: {e}", str(e))
        finally:
            _cancel_events.pop(dl_id, None)

    threading.Thread(target=_run, daemon=True).start()


def _file_response(read_fn, dl_id, field, label):
    s = read_fn(dl_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Download nenalezen.")
    if s["status"] != "done":
        raise HTTPException(status_code=425, detail="Stahování ještě neskončilo.")
    path = s.get(field)
    if not path or not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"{label} soubor nenalezen.")
    return FileResponse(path, media_type="application/octet-stream",
                        filename=os.path.basename(path))


# ---------------------------------------------------------------------------
# ČÚZK (Česká republika)
# ---------------------------------------------------------------------------

@router.post("/download/cuzk")
async def start_cuzk_download(req: CuzkRequest):
    _check_bbox_size(req.bbox)
    dl_id = str(uuid.uuid4())[:8]
    out_dir = os.path.join(JOBS_BASE, "cuzk", dl_id)
    os.makedirs(out_dir, exist_ok=True)
    _cuzk_write(dl_id, {"status": "running", "progress": 0, "step": "Spouštím stahování...",
                         "dmr_path": None, "dmp_path": None, "crs": "EPSG:5514", "error": None})
    _run_download(dl_id, "cuzk",
                  {"bbox": req.bbox.model_dump(), "dsm_type": req.dsm_type, "out_dir": out_dir},
                  _cuzk_read, _cuzk_write)
    return {"download_id": dl_id}

@router.get("/download/cuzk/{dl_id}")
async def get_cuzk_status(dl_id: str):
    s = _cuzk_read(dl_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Download nenalezen.")
    return {"download_id": dl_id, **s}

@router.get("/download/cuzk/{dl_id}/dmr")
async def get_cuzk_dmr(dl_id: str):
    return _file_response(_cuzk_read, dl_id, "dmr_path", "DMR")

@router.get("/download/cuzk/{dl_id}/dmp")
async def get_cuzk_dmp(dl_id: str):
    return _file_response(_cuzk_read, dl_id, "dmp_path", "DMP")

@router.post("/download/cuzk/{dl_id}/cancel")
async def cancel_cuzk_download(dl_id: str):
    if not _request_cancel(dl_id):
        raise HTTPException(status_code=404, detail="Stahování nenalezeno nebo už neběží.")
    return {"status": "cancelling"}


# ---------------------------------------------------------------------------
# GUGiK (Polsko)
# ---------------------------------------------------------------------------

@router.post("/download/poland")
async def start_poland_download(req: PolandRequest):
    _check_bbox_size(req.bbox)
    dl_id = str(uuid.uuid4())[:8]
    out_dir = os.path.join(JOBS_BASE, "poland", dl_id)
    os.makedirs(out_dir, exist_ok=True)
    _pl_write(dl_id, {"status": "running", "progress": 0, "step": "Spouštím stahování z GUGiK...",
                       "dmr_path": None, "dmp_path": None, "crs": "EPSG:2180", "error": None})
    _run_download(dl_id, "poland",
                  {"bbox": req.bbox.model_dump(), "use_lidar_point_cloud": req.use_lidar_point_cloud,
                   "out_dir": out_dir},
                  _pl_read, _pl_write)
    return {"download_id": dl_id}

@router.get("/download/poland/{dl_id}")
async def get_poland_status(dl_id: str):
    s = _pl_read(dl_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Download nenalezen.")
    return {"download_id": dl_id, **s}

@router.get("/download/poland/{dl_id}/dmr")
async def get_poland_dmr(dl_id: str):
    return _file_response(_pl_read, dl_id, "dmr_path", "DMR")

@router.get("/download/poland/{dl_id}/dmp")
async def get_poland_dmp(dl_id: str):
    return _file_response(_pl_read, dl_id, "dmp_path", "DMP")

@router.post("/download/poland/{dl_id}/cancel")
async def cancel_poland_download(dl_id: str):
    if not _request_cancel(dl_id):
        raise HTTPException(status_code=404, detail="Stahování nenalezeno nebo už neběží.")
    return {"status": "cancelling"}


# ---------------------------------------------------------------------------
# BEV (Rakousko)
# ---------------------------------------------------------------------------

@router.post("/download/austria")
async def start_austria_download(req: AustriaRequest):
    _check_bbox_size(req.bbox)
    dl_id = str(uuid.uuid4())[:8]
    out_dir = os.path.join(JOBS_BASE, "austria", dl_id)
    os.makedirs(out_dir, exist_ok=True)
    _at_write(dl_id, {"status": "running", "progress": 0, "step": "Spouštím stahování z BEV...",
                       "dmr_path": None, "dmp_path": None, "crs": "EPSG:3035", "error": None})
    _run_download(dl_id, "austria",
                  {"bbox": req.bbox.model_dump(), "out_dir": out_dir},
                  _at_read, _at_write)
    return {"download_id": dl_id}

@router.get("/download/austria/{dl_id}")
async def get_austria_status(dl_id: str):
    s = _at_read(dl_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Download nenalezen.")
    return {"download_id": dl_id, **s}

@router.get("/download/austria/{dl_id}/dmr")
async def get_austria_dmr(dl_id: str):
    return _file_response(_at_read, dl_id, "dmr_path", "DTM")

@router.get("/download/austria/{dl_id}/dmp")
async def get_austria_dmp(dl_id: str):
    return _file_response(_at_read, dl_id, "dmp_path", "DSM")


# ---------------------------------------------------------------------------
# SITR (Sicílie, Itálie)
# ---------------------------------------------------------------------------

@router.post("/download/italy")
async def start_italy_download(req: ItalyRequest):
    _check_bbox_size(req.bbox)
    dl_id = str(uuid.uuid4())[:8]
    out_dir = os.path.join(JOBS_BASE, "italy", dl_id)
    os.makedirs(out_dir, exist_ok=True)
    _it_write(dl_id, {"status": "running", "progress": 0, "step": "Spouštím stahování ze SITR (Sicílie)...",
                       "dmr_path": None, "dmp_path": None, "crs": "EPSG:25833", "error": None})
    _run_download(dl_id, "italy",
                  {"bbox": req.bbox.model_dump(), "out_dir": out_dir},
                  _it_read, _it_write)
    return {"download_id": dl_id}

@router.get("/download/italy/{dl_id}")
async def get_italy_status(dl_id: str):
    s = _it_read(dl_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Download nenalezen.")
    return {"download_id": dl_id, **s}

@router.get("/download/italy/{dl_id}/dmr")
async def get_italy_dmr(dl_id: str):
    return _file_response(_it_read, dl_id, "dmr_path", "DTM")

@router.post("/download/italy/{dl_id}/cancel")
async def cancel_italy_download(dl_id: str):
    if not _request_cancel(dl_id):
        raise HTTPException(status_code=404, detail="Stahování nenalezeno nebo už neběží.")
    return {"status": "cancelling"}

# Pozn.: žádný /dmp endpoint — SITR DSM nepublikuje (viz italy_downloader.py)


# ---------------------------------------------------------------------------
# Automaticky podle oblasti (i přes hranice) — DE, CH, FR, NL, AT + spojení s CZ/PL/IT
# ---------------------------------------------------------------------------

@router.get("/download/sources")
async def get_sources(min_lat: float, min_lon: float, max_lat: float, max_lon: float):
    """Které zdroje výškopisu pokrývají bbox (pro informaci v UI)."""
    from ..core.multi_source import sources_for_bbox as _sources_for_bbox
    bbox = {"min_lat": min_lat, "min_lon": min_lon, "max_lat": max_lat, "max_lon": max_lon}
    return [{"key": k, "label": lbl, "share": round(sh, 3)} for k, lbl, sh in _sources_for_bbox(bbox)]

@router.post("/download/auto")
async def start_auto_download(req: AutoRequest):
    _check_bbox_size(req.bbox)
    dl_id = str(uuid.uuid4())[:8]
    out_dir = os.path.join(JOBS_BASE, "auto", dl_id)
    os.makedirs(out_dir, exist_ok=True)
    _auto_write(dl_id, {"status": "running", "progress": 0, "step": "Hledám zdroje pro oblast...",
                         "dmr_path": None, "dmp_path": None, "crs": None, "error": None})
    _run_download(dl_id, "auto",
                  {"bbox": req.bbox.model_dump(), "out_dir": out_dir,
                   "dsm_type": req.dsm_type, "group": req.group},
                  _auto_read, _auto_write)
    return {"download_id": dl_id}

@router.get("/download/auto/{dl_id}")
async def get_auto_status(dl_id: str):
    s = _auto_read(dl_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Download nenalezen.")
    return {"download_id": dl_id, **s}

@router.get("/download/auto/{dl_id}/dmr")
async def get_auto_dmr(dl_id: str):
    return _file_response(_auto_read, dl_id, "dmr_path", "DTM")

@router.get("/download/auto/{dl_id}/dmp")
async def get_auto_dmp(dl_id: str):
    return _file_response(_auto_read, dl_id, "dmp_path", "DSM")

@router.post("/download/auto/{dl_id}/cancel")
async def cancel_auto_download(dl_id: str):
    if not _request_cancel(dl_id):
        raise HTTPException(status_code=404, detail="Stahování nenalezeno nebo už neběží.")
    return {"status": "cancelling"}
