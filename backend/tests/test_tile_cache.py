"""Cache stažených dlaždic a životnost stažených dat. Síť nahrazuje FakeCuzk.

Spuštění (z adresáře backend/):  python -m unittest tests.test_tile_cache -v
"""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
import zipfile
from unittest import mock

import laspy
import numpy as np
from pyproj import Transformer

from app.core import cleanup, downloader, laz_thin, tile_cache

X0, Y0 = -600_000.0, -1_100_000.0
SIZE = 60          # strana dlaždice v metrech


def raw_laz(x0, kind, seed=0):
    """Dlaždice jako z ČÚZK: DMP 9 bodů/m², DMR řídký terén, kousek šumu."""
    rng = np.random.default_rng(seed)
    n = SIZE * SIZE * 9 if kind == "dsm" else 900
    x, y = x0 + rng.uniform(0, SIZE, n), Y0 + rng.uniform(0, SIZE, n)
    header = laspy.LasHeader(point_format=6, version="1.4")
    header.scales, header.offsets = np.array([.01] * 3), np.array([x0, Y0, 0])
    las = laspy.LasData(header)
    las.x, las.y, las.z = x, y, 300 + 0.1 * (x - X0) + rng.normal(0, .1, n)
    las.classification = np.where(np.arange(n) % 50 == 0, 7, 2 if kind == "dtm" else 1).astype(np.uint8)
    if kind == "dsm":      # budova 10 × 10 m, třída 6
        roof = (x - x0 > 20) & (x - x0 < 30) & (y - Y0 > 20) & (y - Y0 < 30)
        las.classification = np.where(roof & (las.classification == 1), 6, las.classification)
    buf = io.BytesIO()
    las.write(buf, do_compress=True)
    return buf.getvalue()


class FakeCuzk:
    """Dvě sousední dlaždice AAAA01 a AAAA02 v obou feedech."""

    def __init__(self):
        self.requests, self.updated, self.broken, self.offline = [], "2026-01-01T00:00:00+02:00", False, False
        t = Transformer.from_crs(5514, 4326, always_xy=True)
        self.boxes = {}
        for i in (0, 1):
            lon, lat = t.transform([X0 + i * SIZE + 5, X0 + (i + 1) * SIZE - 5] * 2,
                                   [Y0 + 5, Y0 + 5, Y0 + SIZE - 5, Y0 + SIZE - 5])
            self.boxes[f"AAAA0{i + 1}"] = (min(lat), min(lon), max(lat), max(lon))
        b = list(self.boxes.values())
        self.bbox = dict(min_lat=min(v[0] for v in b), min_lon=b[0][1], max_lat=max(v[2] for v in b), max_lon=b[1][3])

    def fetch(self, url, timeout, dest=None):
        if self.offline:
            raise ConnectionError("bez sítě")
        self.requests.append(url)
        kind = "dtm" if "DMR5G" in url else "dsm"
        if url.endswith(".zip"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                i = int(url[-5]) - 1
                zf.writestr("tile.laz", raw_laz(X0 + i * SIZE, kind, seed=i))
            data = b"tohle neni zip" if self.broken else buf.getvalue()
        elif "/sub/" in url:
            data = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                    f'<link href="{url[:-4]}.zip"/></entry></feed>').encode()
        else:
            name = "DMR5G" if kind == "dtm" else "DMPOK"
            entries = "".join(
                f'<entry><id>https://x/sub/{name}_{n}.xml</id><updated>{self.updated}</updated>'
                f'<link rel="alternate" href="https://x/sub/{name}_{n}.xml"/>'
                f'<georss:polygon>{a} {b} {a} {d} {c} {d} {c} {b}</georss:polygon></entry>'
                for n, (a, b, c, d) in self.boxes.items())
            data = ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:georss="http://www.georss.org/georss">'
                    + entries + "</feed>").encode()
        if dest is None:
            return data
        with open(dest, "wb") as f:
            f.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cuzk = FakeCuzk()
        self.patch(downloader, "_urlopen_retry", self.cuzk.fetch)
        self.patch(tile_cache, "CACHE_DIR", os.path.join(self.tmp, "cache"))

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def download(self, name="out"):
        self.cuzk.requests.clear()
        r = downloader.download_cuzk(self.cuzk.bbox, "DMPOK", os.path.join(self.tmp, name))
        return [self.points(r[k]) for k in ("dmr_path", "dmp_path")]

    @staticmethod
    def points(path):
        las = laspy.read(path)
        p = np.column_stack([las.x, las.y, las.z, las.classification])
        return p[np.lexsort(p.T[::-1])]


class TileCache(Base):
    def test_second_download_uses_no_network(self):
        first = self.download("a")
        self.assertEqual(sum(u.endswith(".zip") for u in self.cuzk.requests), 4)
        second = self.download("b")
        self.assertEqual(self.cuzk.requests, [])
        for a, b in zip(first, second):
            np.testing.assert_array_equal(a, b)

    def test_only_small_files_stay_on_disk(self):
        self.download()
        names = os.listdir(tile_cache.CACHE_DIR)
        self.assertEqual(len(names), 6)     # 2 × DMR, 2 × DMP, 2 seznamy dlaždic
        self.assertFalse([n for n in names if ".zip" in n or ".part" in n])
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "out"))),
                         ["DMPOK_merged.laz", "DMR5G_merged.laz"])

    def test_same_result_as_without_cache(self):
        cached = self.download("a")
        tile_cache.CACHE_DIR = None
        plain = self.download("b")
        for a, b in zip(cached, plain):
            np.testing.assert_array_equal(a, b)
        dtm, dsm = cached
        self.assertGreater(len(dtm), 1200)
        # celá plocha obou dlaždic má povrch po 1 m a šum (třída 7) zmizel
        self.assertGreater(len(dsm), 2 * (SIZE - 12) ** 2)
        self.assertLess(np.abs(dsm[:, 2] - (300 + 0.1 * (dsm[:, 0] - X0))).max(), 0.5)

    def test_new_data_from_cuzk_are_downloaded(self):
        self.download("a")
        self.cuzk.updated = "2026-06-01T00:00:00+02:00"
        self.download("b")
        self.assertEqual(self.cuzk.requests, [])        # seznam se obnovuje jednou denně
        self.patch(downloader, "FEED_MAX_AGE_S", 0)
        self.download("c")
        self.assertEqual(sum(u.endswith(".zip") for u in self.cuzk.requests), 4)

    def test_works_when_cuzk_feed_is_down(self):
        self.download("a")
        self.patch(downloader, "FEED_MAX_AGE_S", 0)
        self.cuzk.offline = True
        self.assertGreater(len(self.download("b")[0]), 0)

    def test_broken_download_is_not_cached(self):
        self.cuzk.broken = True
        with self.assertRaises(RuntimeError):
            self.download("a")
        self.assertFalse([n for n in os.listdir(tile_cache.CACHE_DIR) if n.endswith(".laz")])
        self.cuzk.broken = False
        self.assertGreater(len(self.download("b")[0]), 0)

    def test_damaged_cached_tile_is_replaced(self):
        good = self.download("a")
        for n in os.listdir(tile_cache.CACHE_DIR):
            if n.startswith("DMR5G") and n.endswith(".laz"):
                with open(os.path.join(tile_cache.CACHE_DIR, n), "wb") as f:
                    f.write(b"x")
        for i in range(3):                  # každý pokus vyřadí jednu vadnou
            try:
                again = self.download(f"b{i}")
                break
            except RuntimeError:
                pass
        np.testing.assert_array_equal(good[0], again[0])

    def test_size_limit_removes_longest_unused(self):
        self.patch(tile_cache, "MAX_BYTES", 2500)
        now = time.time()
        for i, age in enumerate((9000, 7000, 8000)):
            src = os.path.join(self.tmp, "src")
            with open(src, "wb") as f:
                f.write(b"x" * 1000)
            os.utime(tile_cache.put(f"f{i}", src), (now - age, now - age))
        tile_cache.evict()
        self.assertEqual(sorted(os.listdir(tile_cache.CACHE_DIR)), ["f1", "f2"])
        self.patch(tile_cache, "MAX_BYTES", 0)
        tile_cache.get("f2")                # právě použitý soubor zůstane
        tile_cache.evict()
        self.assertEqual(os.listdir(tile_cache.CACHE_DIR), ["f2"])

    def test_thin_tile_is_cell_mean(self):
        src, out = os.path.join(self.tmp, "r.laz"), os.path.join(self.tmp, "t.laz")
        with open(src, "wb") as f:
            f.write(raw_laz(X0, "dsm"))
        laz_thin.thin_tile([src], out, "dsm")
        p = self.points(src)
        x, y, z = laz_thin.cell_mean(*p[p[:, 3] != 7][:, :3].T, 1.0)
        o = np.lexsort((np.floor(y), np.floor(x)))
        got = self.points(out)
        g = np.lexsort((np.floor(got[:, 1]), np.floor(got[:, 0])))
        self.assertEqual(len(got), len(x))
        self.assertLess(np.abs(got[g][:, :3] - np.column_stack([x, y, z])[o]).max(), 0.0051)
        roof = got[got[:, 3] == 6]
        self.assertEqual(len(roof), 100)
        self.assertTrue(((roof[:, 0] - X0 > 20) & (roof[:, 0] - X0 < 30)).all())


class DownloadedDataLifetime(Base):
    def setUp(self):
        super().setUp()
        self.patch(cleanup, "JOBS_DIR", self.tmp)
        self.dl = os.path.join(self.tmp, "cuzk", "dl1")
        self.job = os.path.join(self.tmp, "job1")
        os.makedirs(self.dl), os.makedirs(self.job)
        self.dtm = os.path.join(self.dl, "DMR5G_merged.laz")
        open(self.dtm, "w").close()
        self.write(os.path.join(self.dl, "status.json"), {"status": "done"})
        self.write(os.path.join(self.job, "job.json"), {"status": "done"})
        self.write(os.path.join(self.job, "file_paths.json"), {"dtm": self.dtm, "dsm": self.dtm})

    @staticmethod
    def write(path, data):
        with open(path, "w") as f:
            json.dump(data, f)

    def test_data_survive_job_and_release(self):
        cleanup.purge_job_inputs(self.job)
        self.assertTrue(os.path.exists(self.dtm))
        self.assertTrue(cleanup.release_job(self.job))
        self.assertTrue(os.path.exists(self.dtm))
        self.assertFalse(os.path.exists(self.job))

    def test_uploaded_data_are_removed(self):
        up = os.path.join(self.job, "moje.laz")
        open(up, "w").close()
        self.write(os.path.join(self.job, "file_paths.json"), {"dtm": up, "dsm": up})
        cleanup.purge_job_inputs(self.job)
        self.assertFalse(os.path.exists(up))

    def test_idle_data_expire_and_heartbeat_keeps_them(self):
        old = time.time() - cleanup.DOWNLOAD_TTL_SECONDS - 60
        status = os.path.join(self.dl, "status.json")
        os.utime(status, (old, old))
        cleanup.touch_job_downloads(self.job)
        cleanup.cleanup_expired()
        self.assertTrue(os.path.exists(self.dtm))
        os.utime(status, (old, old))
        cleanup.cleanup_expired()
        self.assertFalse(os.path.exists(self.dl))


if __name__ == "__main__":
    unittest.main()
