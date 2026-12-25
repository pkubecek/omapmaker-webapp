"""Ladění hotové mapy: podklady pro prohlížeč a přepočet na serveru.

Spuštění (z adresáře backend/):  python -m unittest tests.test_tuning -v
"""
import json
import os
import struct
import tempfile
import unittest
import zlib
from unittest import mock

os.environ.setdefault("PNG_DPI", "100")

import geopandas as gpd
import numpy as np
from osmnx._errors import InsufficientResponseError
from pydantic import ValidationError

from app.core import pipeline, tuning
from tests.test_terrain_dsm import write_laz

NEW = {"contour_interval": 2.0, "sigma": 6.0, "slope_threshold": 25.0, "bins": [1.0, 3.0, 10.0, 20.0],
       "dep_min_diameter": 1.0, "dep_max_diameter": 8.0, "dep_min_depth": 0.2,
       "kno_min_diameter": 1.0, "kno_max_diameter": 8.0, "kno_min_height": 0.2}
NEW_JOB = {"scale": 10000, "contour_interval": 2, "sigma": 6, "slope_threshold": 25, "bins": NEW["bins"],
           "depressions": {"min_diameter": 1, "max_diameter": 8, "min_depth": 0.2},
           "knolls": {"min_diameter": 1, "max_diameter": 8, "min_height": 0.2}}


def no_osm(*_a, **_k):
    raise InsufficientResponseError("prázdno")


def run(out, params, dtm, dsm):
    with mock.patch.object(pipeline.ox, "features_from_bbox", no_osm):
        return pipeline.run_pipeline("t", params, {"dtm": dtm, "dsm": dsm}, out, lambda *_: None)


def summary(path):
    g = gpd.read_file(path)
    return {c: (len(s), round(s.length.sum(), 1), round(s.area.sum(), 1)) for c, s in g.groupby("code").geometry}


def unpack(path):
    with open(path, "rb") as f:
        head = json.loads(f.read(struct.unpack("<I", f.read(4))[0]))
        body = f.read()

    def get(b):
        raw = zlib.decompress(body[b["at"]:b["at"] + b["size"]])
        t = np.dtype(b["type"])
        if t.itemsize > 1:
            raw = np.frombuffer(raw, np.uint8).reshape(t.itemsize, -1).T.tobytes()
        return np.frombuffer(raw, t)
    return head, get


class Tuning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = cls.tmp.name
        dtm = write_laz(f"{d}/a.laz", -20.0)            # terén pod hladinou moře
        dsm = write_laz(f"{d}/b.laz", -20.0, trees=True)
        cls.dirs = {k: os.path.join(d, k) for k in ("old", "new", "re", "same")}
        for p in cls.dirs.values():
            os.makedirs(p)
        cls.first = run(cls.dirs["old"], {"scale": 10000}, dtm, dsm)
        cls.fresh = run(cls.dirs["new"], NEW_JOB, dtm, dsm)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_retune_equals_new_run(self):
        r = pipeline.retune("t", self.dirs["old"], NEW, self.dirs["re"], lambda *_: None)
        self.assertEqual(summary(r["vectors_path"]), summary(self.fresh["vectors_path"]))
        for k in ("png_path", "gpkg_path"):
            self.assertTrue(os.path.getsize(r[k]))

    def test_retune_without_change_keeps_map(self):
        head, _ = unpack(self.first["tune_path"])
        r = pipeline.retune("t", self.dirs["old"], head["params"], self.dirs["same"], lambda *_: None)
        self.assertEqual(summary(r["vectors_path"]), summary(self.first["vectors_path"]))

    def test_browser_package(self):
        head, get = unpack(self.first["tune_path"])
        self.assertEqual(set(head["params"]), set(tuning.TUNABLE))
        t = head["terrain"]
        z = get(t["data"]).reshape(t["nx"], t["ny"]).cumsum(0).cumsum(1) * t["q"] + t["base"]
        # kopec 12 m a jáma 9 m na rovině -20 m
        self.assertAlmostEqual(z.max(), -8, delta=0.2)
        self.assertAlmostEqual(z.min(), -29, delta=0.2)
        v = head["vegetation"]
        veg = get(v["data"]).reshape(v["nx"], v["ny"]) * v["q"]
        n = v["ny"] // 2
        # les 18 m na severu; v buňce je i bod terénu, průměr je tedy 9 m
        self.assertAlmostEqual(np.median(veg[:, n + 8:]), 9, delta=0.3)
        self.assertLess(np.median(veg[:, :n - 8]), 0.3)

    def test_lidar_layers_are_marked(self):
        g = gpd.read_file(self.first["vectors_path"])
        self.assertTrue(g["lidar"].astype(bool).all())     # bez OSM je z lidaru všechno


class ChangedLayers(unittest.TestCase):
    def test_only_affected(self):
        for name, layers in (("bins", {"vegetation"}), ("slope_threshold", {"rocks"}),
                             ("sigma", {"contours"}), ("kno_min_height", {"forms"}),
                             ("dep_max_diameter", {"contours", "forms"})):
            self.assertEqual(tuning.changed_layers(NEW, {**NEW, name: None}), layers, name)
        self.assertEqual(tuning.changed_layers(NEW, dict(NEW)), set())

    def test_request_validation(self):
        from app.routes.jobs import RetuneRequest
        self.assertEqual(set(RetuneRequest(**NEW).model_dump()), set(tuning.TUNABLE))
        for bad in ({"bins": [2, 1, 8, 14]}, {"contour_interval": 0}, {"bins": [1, 2, 8]},
                    {"sigma": float("nan")}):
            with self.assertRaises(ValidationError):
                RetuneRequest(**{**NEW, **bad})


if __name__ == "__main__":
    unittest.main()
