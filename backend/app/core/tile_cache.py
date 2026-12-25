"""
core/tile_cache.py — cache stažených výškových dat, která na serveru skoro nic nestojí.

Dlaždice povrchu z ČÚZK má jako ZIP kolem 370 MB, aplikace z ní ale po
zprůměrování po 1 m (laz_thin.py) potřebuje jen asi 5 MB. Ukládá se proto až
tahle zmenšená podoba; originál se po zpracování hned maže.

Kde cache leží:
  - výchozí je dočasný disk kontejneru. Railway za něj neúčtuje, obsah ale
    zmizí při každém nasazení nové verze.
  - volume (OMAPMAKER_DOWNLOAD_CACHE_DIR=/data/cache) nasazení přežije a platí
    se za obsazené místo, proto má cache strop. Nejdéle nepoužité se maže.

RAM je na Railway řádově dražší než disk a stránky souborů, které si jádro
drží v paměti, se kontejneru počítají taky. Po každém čtení i zápisu se proto
uvolňují (drop_page_cache).

Env:
  OMAPMAKER_DOWNLOAD_CACHE_DIR    (default <tmp>/omapmaker_cache, "off" = vypnuto)
  OMAPMAKER_DOWNLOAD_CACHE_MAX_MB (default 2000 ≈ 1 200 km² z ČÚZK)
"""
import json
import os
import re
import tempfile
import time

_raw_dir = os.environ.get("OMAPMAKER_DOWNLOAD_CACHE_DIR", "").strip()
# Vlastní podsložka: strop i mazání platí jen pro soubory, které sem dala cache
CACHE_DIR = None if _raw_dir.lower() in ("off", "0") else os.path.join(
    _raw_dir or os.path.join(tempfile.gettempdir(), "omapmaker_cache"), "thin-v1")
MAX_BYTES = int(float(os.environ.get("OMAPMAKER_DOWNLOAD_CACHE_MAX_MB", "2000")) * 1e6)
# Čerstvě použitý soubor může právě číst jiný proces → nemazat
_IN_USE_SECONDS = 600


def drop_page_cache(path: str) -> None:
    """Uvolní soubor z paměti jádra (na disku zůstane)."""
    if not hasattr(os, "posix_fadvise"):
        return
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)   # nezapsané stránky by v paměti zůstaly
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
    except OSError:
        pass


def _path(name: str) -> str | None:
    return os.path.join(CACHE_DIR, re.sub(r"[^A-Za-z0-9._-]", "_", name)) if CACHE_DIR else None


def get(name: str) -> str | None:
    """Cesta k uloženému souboru, nebo None. Čtení posouvá stáří pro mazání."""
    path = _path(name)
    if not path:
        return None
    try:
        os.utime(path)
        return path
    except OSError:
        return None


def put(name: str, src: str) -> str:
    """Přesune hotový soubor do cache a vrátí, kde teď leží (bez cache, nebo
    když se uložit nedá, zůstane na původním místě)."""
    path = _path(name)
    if not path:
        return src
    tmp = f"{path}.part{os.getpid()}"
    try:
        import shutil
        os.makedirs(CACHE_DIR, exist_ok=True)
        shutil.copyfile(src, tmp)      # cache může být na jiném disku
        drop_page_cache(tmp)
        os.replace(tmp, path)          # nedokončený soubor se v cache neobjeví
    except OSError as e:
        print(f"[cache] Nelze uložit {name}: {e}")
        _remove(tmp)
        return src
    _remove(src)
    evict()
    return path


def owns(path: str) -> bool:
    return bool(CACHE_DIR) and os.path.dirname(os.path.abspath(path)) == os.path.abspath(CACHE_DIR)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def evict(now: float | None = None) -> None:
    """Drží cache pod stropem: maže nejdéle nepoužité soubory."""
    now = now or time.time()
    files = []
    try:
        with os.scandir(CACHE_DIR) as it:
            for e in it:
                st = e.stat()
                files.append((st.st_mtime, st.st_size, e.path))
    except OSError:
        return
    total = sum(size for _, size, _ in files)
    for mtime, size, path in sorted(files):
        if total <= MAX_BYTES:
            break
        if now - mtime < _IN_USE_SECONDS:
            break                      # zbytek je ještě novější
        _remove(path)
        total -= size


def cached_json(name: str, max_age_s: float, build):
    """JSON z cache, dokud není starší než max_age_s; jinak build() a uložit.
    Když build() selže, poslouží i starší verze."""
    path = _path(name)
    old = None
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            if time.time() - old["at"] < max_age_s:
                return old["data"]
        except (OSError, ValueError, KeyError, TypeError):
            old = None
    try:
        data = build()
    except Exception as e:
        if old is None:
            raise
        print(f"[cache] {name}: obnova selhala ({e}), používám starší verzi")
        return old["data"]
    if path:
        fd, tmp = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "data": data}, f, ensure_ascii=False)
        if put(name, tmp) == tmp:
            _remove(tmp)
    return data
