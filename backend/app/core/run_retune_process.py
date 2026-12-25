"""
core/run_retune_process.py — přepočet hotové mapy s jiným nastavením v
SAMOSTATNÉM procesu (stejný důvod jako run_job_process.py).

Volání: python -m app.core.run_retune_process <job_id> <job_dir>

Očekává <job_dir>/retune.json = {"params": {...}}; průběh a výsledek zapisuje do
<job_dir>/retune_status.json. job.json nezapisuje — to dělá hlavní proces, ať si
ho dva procesy nepřepisují. Nové soubory nahradí staré až po úspěšném dokončení,
takže při chybě zůstane původní mapa ke stažení.
"""
import glob
import json
import os
import shutil
import sys
import traceback

OUT_DIR = "_retune_out"
STATUS_FILE = "retune_status.json"


def write_status(job_dir: str, data: dict):
    path = os.path.join(job_dir, STATUS_FILE)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def read_status(job_dir: str) -> dict | None:
    try:
        with open(os.path.join(job_dir, STATUS_FILE)) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def main():
    job_id, job_dir = sys.argv[1], sys.argv[2]
    out_dir = os.path.join(job_dir, OUT_DIR)
    try:
        from .pipeline import retune
        with open(os.path.join(job_dir, "retune.json")) as f:
            params = json.load(f)["params"]
        shutil.rmtree(out_dir, ignore_errors=True)
        os.makedirs(out_dir)
        result = retune(job_id, job_dir, params, out_dir,
                        lambda pct, msg: write_status(job_dir, {"status": "running", "progress": pct,
                                                                "step": msg}))
        for name in os.listdir(out_dir):
            os.replace(os.path.join(out_dir, name), os.path.join(job_dir, name))
        # Výstupy odvozené z původní mapy už neplatí
        for pattern in (f"{job_id}_OOM_sel_*", f"{job_id}_OMap_custom*"):
            for path in glob.glob(os.path.join(job_dir, pattern)):
                os.remove(path)
        paths = {k: v and os.path.join(job_dir, os.path.basename(v)) for k, v in result.items()}
        write_status(job_dir, {"status": "done", "progress": 100, "step": "Hotovo!", "paths": paths})
    except Exception as e:
        traceback.print_exc()
        write_status(job_dir, {"status": "error", "progress": 0, "step": f"Chyba: {e}", "error": str(e)})
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
