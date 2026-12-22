"""
core/run_filter_gpkg_process.py — filtrování GPKG podle vrstev v SAMOSTATNÉM
procesu, aby geopandas/GDAL nezůstaly natrvalo v paměti hlavního procesu.

Volání: python -m app.core.run_filter_gpkg_process <src> <dst> <kód,kód,...>
Když výběr neobsahuje žádná data, <dst> nevznikne (návratový kód je i tak 0).
"""
import sys


def main():
    from .exporter import filter_gpkg
    src, dst, codes = sys.argv[1:4]
    filter_gpkg(src, dst, codes.split(","))


if __name__ == "__main__":
    main()
