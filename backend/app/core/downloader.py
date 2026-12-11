"""
downloader.py — stahování LiDAR dlaždic z ČÚZK ATOM feedu a merge do jednoho LAZ souboru.
Přepsáno z OMapMaker_v7.py bez tkinter závislostí.
"""
import ssl
import time

# Windows obcas nema CA certifikat pro CUZK
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE
import os
import shutil
import zipfile
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
import numpy as np
import laspy
from pyproj import CRS, Transformer

from .cancellation import DownloadCancelled


CUZK_ATOM_DMR5G = "https://atom.cuzk.gov.cz/DMR5G-SJTSK/DMR5G-SJTSK.xml"
CUZK_ATOM_DMP1G = "https://atom.cuzk.gov.cz/DMP1G-SJTSK/DMP1G-SJTSK.xml"
CUZK_ATOM_DMPOK = "https://atom.cuzk.gov.cz/DMPOK-SJTSK-LAZ/DMPOK-SJTSK-LAZ.xml"

# Mezipaměť stažených souborů pro lokální testovací prostředí (docker-compose).
# V produkci proměnná není nastavená → vše se stahuje vždy znovu jako dřív.
# Ukládá ATOM feedy i ZIP dlaždice podle URL; dlaždice ČÚZK se mění jen
# výjimečně, takže pro testování je to v pořádku. Smazání = vyprázdnění cache.
CACHE_DIR = os.environ.get("OMAPMAKER_DOWNLOAD_CACHE_DIR") or None


def _cache_path(url: str) -> str | None:
    if not CACHE_DIR:
        return None
    rel = url.split("://", 1)[-1].replace("?", "_").replace(":", "_")
    return os.path.join(CACHE_DIR, *[p for p in rel.split("/") if p not in ("", ".", "..")])


def _cache_store(url: str, data: bytes) -> None:
    path = _cache_path(url)
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.part{os.getpid()}"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)  # atomicky — nedokončený soubor se v cache nikdy neobjeví
    except OSError as e:
        print(f"[downloader] Cache: nelze uložit {url}: {e}")


def _fetch(url: str, timeout: float) -> bytes:
    """_urlopen_retry s mezipamětí (je-li zapnutá)."""
    path = _cache_path(url)
    if path and os.path.exists(path):
        print(f"[downloader] Cache: {url.rsplit('/', 1)[-1]}")
        with open(path, "rb") as f:
            return f.read()
    data = _urlopen_retry(url, timeout=timeout)
    _cache_store(url, data)
    return data


def _parse_atom_feed_tiles(atom_url: str) -> list:
    """Parsuje ATOM feed a vrátí seznam (tile_id, sub_url, min_lat, min_lon, max_lat, max_lon)."""
    tiles = []
    try:
        cached = _cache_path(atom_url)
        if cached and os.path.exists(cached):
            print(f"[downloader] Cache: {atom_url.rsplit('/', 1)[-1]}")
            with open(cached, "rb") as f:
                raw = f.read()
        else:
            req = urllib.request.Request(atom_url, headers={"User-Agent": "OMapMaker/7"})
            with urllib.request.urlopen(req, timeout=300, context=_SSL_CTX) as resp:
                raw = resp.read()
            ET.fromstring(raw)  # do cache jen platné XML
            _cache_store(atom_url, raw)
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "georss": "http://www.georss.org/georss",
        }
        root_el = ET.fromstring(raw)
        for entry in root_el.findall("atom:entry", ns):
            id_el = entry.find("atom:id", ns)
            tile_id = id_el.text.strip() if id_el is not None else ""
            link_el = entry.find("atom:link[@rel='alternate']", ns)
            if link_el is None:
                link_el = entry.find("atom:link", ns)
            sub_url = link_el.get("href", "") if link_el is not None else ""
            poly_el = entry.find("georss:polygon", ns)
            bbox = None
            if poly_el is not None and poly_el.text:
                coords = list(map(float, poly_el.text.strip().split()))
                lats = coords[0::2]
                lons = coords[1::2]
                bbox = (min(lats), min(lons), max(lats), max(lons))
            else:
                box_el = entry.find("georss:box", ns)
                if box_el is not None and box_el.text:
                    p = list(map(float, box_el.text.strip().split()))
                    bbox = (p[0], p[1], p[2], p[3])
            if sub_url and bbox:
                tiles.append((tile_id, sub_url, bbox[0], bbox[1], bbox[2], bbox[3]))
    except Exception as e:
        print(f"[downloader] Chyba při parsování ATOM feedu: {e}")
    return tiles


# ČÚZK ATOM občas vrátí 502/503/504 (přetížená brána) — opakovat s rostoucí pauzou
_RETRY_PAUSES_S = (2, 5, 15)


def _urlopen_retry(url: str, timeout: float) -> bytes:
    last = None
    for i in range(len(_RETRY_PAUSES_S) + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "OMapMaker/7"})
            with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        if i < len(_RETRY_PAUSES_S):
            print(f"[downloader] {url.rsplit('/', 1)[-1]}: {last} — opakuji za {_RETRY_PAUSES_S[i]} s")
            time.sleep(_RETRY_PAUSES_S[i])
    raise last


def _get_download_url_from_subfeed(sub_feed_url: str) -> str | None:
    """Načte sub-feed dlaždice a vrátí URL ZIP souboru."""
    try:
        raw = _fetch(sub_feed_url, timeout=15)
        root_el = ET.fromstring(raw)
        for link_el in root_el.iter("{http://www.w3.org/2005/Atom}link"):
            href = link_el.get("href", "")
            if href.lower().endswith(".zip"):
                return href
    except Exception as e:
        print(f"[downloader] Chyba sub-feedu ({sub_feed_url}): {e}")
    return None


def _download_tile(tile_id: str, sub_url: str, dest_dir: str, file_list: list,
                   progress_cb=None, cancel_check=None) -> bool:
    """Stáhne jednu dlaždici (ZIP → LAZ/LAS) do dest_dir. Vrací True při úspěchu."""
    if cancel_check and cancel_check():
        raise DownloadCancelled()
    zip_url = _get_download_url_from_subfeed(sub_url)
    if not zip_url:
        print(f"[downloader] Nelze najít ZIP pro {tile_id}")
        return False
    name = tile_id.split("_")[-1] if "_" in tile_id else tile_id.replace("/", "_")
    zip_path = os.path.join(dest_dir, f"{name}.zip")
    cached_zip = _cache_path(zip_url)
    try:
        if cached_zip and os.path.exists(cached_zip):
            print(f"[downloader] Cache: {os.path.basename(cached_zip)}")
            zip_path = cached_zip  # rozbalí se přímo z cache, nekopíruje se
        else:
            data = _urlopen_retry(zip_url, timeout=120)
            with open(zip_path, "wb") as f:
                f.write(data)
            del data
        with zipfile.ZipFile(zip_path) as zf:
            for n2 in zf.namelist():
                if n2.lower().endswith((".laz", ".las")):
                    zf.extract(n2, dest_dir)
                    file_list.append(os.path.join(dest_dir, n2))
        if zip_path == cached_zip:
            pass  # už je v cache
        elif cached_zip:
            # ZIP je ověřeně v pořádku (rozbalil se) → přesunout do cache
            # (shutil.move zvládne i přesun mezi disky/volumy; přes .part, ať je atomický)
            try:
                os.makedirs(os.path.dirname(cached_zip), exist_ok=True)
                tmp = f"{cached_zip}.part{os.getpid()}"
                shutil.move(zip_path, tmp)
                os.replace(tmp, cached_zip)
            except OSError as e:
                print(f"[downloader] Cache: nelze uložit {name}: {e}")
                os.remove(zip_path)
        else:
            os.remove(zip_path)
        print(f"[downloader] OK: {name}")
        if progress_cb:
            progress_cb(f"Staženo: {name}")
        return True
    except Exception as e:
        print(f"[downloader] Chyba {name}: {e}")
        return False


def merge_laz_files(input_paths: list, output_path: str,
                    clip_bbox_wgs84: tuple | None = None,
                    cancel_check=None) -> bool:
    """
    Sloučí více LAZ/LAS souborů do jednoho streamováním po chunkách.
    Nepotřebuje načíst všechny body do RAM — konstantní spotřeba paměti.
    clip_bbox_wgs84: (min_lat, min_lon, max_lat, max_lon)
    """
    import gc

    if not input_paths:
        return False

    clip_bounds_native = None
    if clip_bbox_wgs84 is not None:
        try:
            mn_lat, mn_lon, mx_lat, mx_lon = clip_bbox_wgs84
            with laspy.open(input_paths[0]) as fh_tmp:
                try:
                    src_crs = fh_tmp.header.parse_crs()
                    if src_crs is None:
                        raise ValueError("No CRS")
                except Exception:
                    src_crs = CRS.from_epsg(5514)
            wgs84 = CRS.from_epsg(4326)
            if src_crs != wgs84:
                t = Transformer.from_crs(wgs84, src_crs, always_xy=True)
                cx, cy = t.transform(
                    [mn_lon, mx_lon, mn_lon, mx_lon],
                    [mn_lat, mn_lat, mx_lat, mx_lat],
                )
                clip_bounds_native = (min(cx), max(cx), min(cy), max(cy))
            else:
                clip_bounds_native = (mn_lon, mx_lon, mn_lat, mx_lat)
        except Exception as e:
            print(f"[downloader] Varování: clip bbox selhal ({e}), merge bez ořezu.")

    if len(input_paths) == 1 and clip_bounds_native is None:
        import shutil
        shutil.copy2(input_paths[0], output_path)
        return True

    # Streaming merge — chunk po chunku přímo do výstupního souboru
    try:
        # Načti header z prvního souboru
        with laspy.open(input_paths[0]) as fh_tmp:
            header_ref = fh_tmp.header

        out_header = laspy.LasHeader(
            point_format=header_ref.point_format,
            version=header_ref.version,
        )
        # Offsets a scales nastavíme konzervativně
        out_header.scales = np.array([0.01, 0.01, 0.01])
        # Zjisti globální min pro offset z prvního průchodu (jen min/max, ne body)
        global_min_x, global_min_y, global_min_z = np.inf, np.inf, np.inf
        for path in input_paths:
            with laspy.open(path) as fh:
                hdr = fh.header
                global_min_x = min(global_min_x, float(hdr.x_min))
                global_min_y = min(global_min_y, float(hdr.y_min))
                global_min_z = min(global_min_z, float(hdr.z_min))
        if clip_bounds_native is not None:
            bx0, bx1, by0, by1 = clip_bounds_native
            global_min_x = max(global_min_x, bx0)
            global_min_y = max(global_min_y, by0)
        out_header.offsets = np.array([global_min_x, global_min_y, global_min_z])

        total_written = 0
        CHUNK_SIZE = 200_000  # menší chunky = méně RAM

        with laspy.open(output_path, mode="w", header=out_header) as out_fh:
            for path in input_paths:
                if cancel_check and cancel_check():
                    raise DownloadCancelled()
                print(f"[downloader] Mergování: {os.path.basename(path)}")
                with laspy.open(path) as fh:
                    for chunk in fh.chunk_iterator(CHUNK_SIZE):
                        cx = np.array(chunk.x)
                        cy = np.array(chunk.y)
                        cz = np.array(chunk.z)
                        cc = np.array(chunk.classification)

                        if clip_bounds_native is not None:
                            bx0, bx1, by0, by1 = clip_bounds_native
                            m = (cx >= bx0) & (cx <= bx1) & (cy >= by0) & (cy <= by1)
                            if not np.any(m):
                                continue
                            cx, cy, cz, cc = cx[m], cy[m], cz[m], cc[m]

                        out_chunk = laspy.ScaleAwarePointRecord.zeros(
                            len(cx), header=out_header
                        )
                        out_chunk.x = cx
                        out_chunk.y = cy
                        out_chunk.z = cz
                        out_chunk.classification = cc
                        out_fh.write_points(out_chunk)
                        total_written += len(cx)

                        del cx, cy, cz, cc, out_chunk
                gc.collect()

        if total_written == 0:
            print("[downloader] Varování: po ořezu nezůstaly žádné body!")
            return False

        print(f"[downloader] Merge hotov: {total_written:,} bodů → {os.path.basename(output_path)}")
        return True

    except DownloadCancelled:
        raise
    except Exception as e:
        print(f"[downloader] Chyba při merge: {e}")
        import traceback; traceback.print_exc()
        return False


def download_cuzk(
    bbox: dict,
    dsm_type: str,
    out_dir: str,
    progress_cb=None,
    cancel_check=None,
) -> dict:
    """
    Hlavní funkce: stáhne DMR 5G + DMP (1G nebo OK) pro daný bbox.

    bbox: { min_lat, min_lon, max_lat, max_lon }  (WGS84)
    dsm_type: 'DMPOK' nebo 'DMP1G'
    out_dir: výstupní složka na serveru
    progress_cb: volitelná funkce(msg: str) pro reportování průběhu
    cancel_check: volitelná funkce() -> bool; pokud vrátí True, stahování se
                  přeruší vyvoláním DownloadCancelled (volající se postará o úklid)

    Vrací: { dmr_path, dmp_path }
    """
    os.makedirs(out_dir, exist_ok=True)
    mn_lat = bbox["min_lat"]
    mn_lon = bbox["min_lon"]
    mx_lat = bbox["max_lat"]
    mx_lon = bbox["max_lon"]

    use_dmpok = dsm_type == "DMPOK"
    dmp_atom_url = CUZK_ATOM_DMPOK if use_dmpok else CUZK_ATOM_DMP1G
    dmp_merged_name = "DMPOK_merged.laz" if use_dmpok else "DMP1G_merged.laz"

    def _cb(msg):
        print(f"[downloader] {msg}")
        if progress_cb:
            progress_cb(msg)

    _cb("Načítám ATOM feed DMR 5G...")
    dmr_tiles = _parse_atom_feed_tiles(CUZK_ATOM_DMR5G)
    _cb(f"Načítám ATOM feed {dsm_type}...")
    dmp_tiles = _parse_atom_feed_tiles(dmp_atom_url)

    def _overlap(tiles):
        return [
            (tid, su)
            for (tid, su, tla, tlo, txa, txo) in tiles
            if txa >= mn_lat and tla <= mx_lat and txo >= mn_lon and tlo <= mx_lon
        ]

    dmr_t = _overlap(dmr_tiles)
    dmp_t = _overlap(dmp_tiles)

    if not dmr_t:
        raise ValueError("Žádné DMR 5G dlaždice pro vybranou oblast. Je oblast v ČR?")

    dmr_raw_dir = os.path.join(out_dir, "dmr_tiles")
    dmp_raw_dir = os.path.join(out_dir, "dmp_tiles")
    os.makedirs(dmr_raw_dir, exist_ok=True)
    os.makedirs(dmp_raw_dir, exist_ok=True)

    dmr_files, dmp_files = [], []

    failed = []
    _cb(f"Stahuji {len(dmr_t)} DMR 5G dlaždic...")
    for i, (tid, su) in enumerate(dmr_t, 1):
        if cancel_check and cancel_check():
            raise DownloadCancelled()
        _cb(f"DMR {i}/{len(dmr_t)}: {tid}")
        if not _download_tile(tid, su, dmr_raw_dir, dmr_files, cancel_check=cancel_check):
            failed.append("DMR " + tid.rsplit("_", 1)[-1].replace(".xml", ""))

    _cb(f"Stahuji {len(dmp_t)} {dsm_type} dlaždic...")
    for i, (tid, su) in enumerate(dmp_t, 1):
        if cancel_check and cancel_check():
            raise DownloadCancelled()
        _cb(f"{dsm_type} {i}/{len(dmp_t)}: {tid}")
        if not _download_tile(tid, su, dmp_raw_dir, dmp_files, cancel_check=cancel_check):
            failed.append(f"{dsm_type} " + tid.rsplit("_", 1)[-1].replace(".xml", ""))

    if failed:
        _cb(f"Varování: nestáhly se dlaždice {', '.join(failed)} (ČÚZK neodpovídá) — "
            f"v mapě bude díra, zkus stáhnout znovu")

    _cb("Mergování DMR dlaždic...")
    dmr_merged = os.path.join(out_dir, "DMR5G_merged.laz")
    bbox_tuple = (mn_lat, mn_lon, mx_lat, mx_lon)
    ok_dmr = merge_laz_files(dmr_files, dmr_merged, clip_bbox_wgs84=bbox_tuple, cancel_check=cancel_check)
    if not ok_dmr:
        raise RuntimeError("Merge DMR selhal. Zkuste menší oblast.")

    dmp_merged = None
    if dmp_files:
        _cb(f"Mergování {dsm_type} dlaždic...")
        dmp_merged = os.path.join(out_dir, dmp_merged_name)
        merge_laz_files(dmp_files, dmp_merged, clip_bbox_wgs84=bbox_tuple, cancel_check=cancel_check)

    _cb("Hotovo!")
    return {
        "dmr_path": dmr_merged,
        "dmp_path": dmp_merged or "",
    }
