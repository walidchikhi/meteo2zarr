"""Optimized Zarr streaming writer and group partitioner."""

import json
import logging
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional
import numcodecs
import numpy as np
import xarray as xr

from meteo2zarr.config import ConfigLoader

logger = logging.getLogger("meteo2zarr.io.writer")

COMPRESSOR = numcodecs.Blosc(cname="zstd", clevel=3, shuffle=numcodecs.Blosc.SHUFFLE)


class ZarrGroupPartitioner:
    """Partitions unified dataset variables into structured groups defined in zarr_groups.json."""

    def __init__(self, cfg: ConfigLoader) -> None:
        self.groups_config = cfg.zarr_groups.get("groups", {})

    def partition(self, ds: xr.Dataset) -> Dict[str, xr.Dataset]:
        if not self.groups_config:
            return {"surface": ds}

        assigned: Dict[str, List[str]] = {g: [] for g in self.groups_config}
        all_vars = set(ds.data_vars)

        for gname, gcfg in self.groups_config.items():
            match = gcfg.get("match", {})
            exclude = set(match.get("exclude", []))

            ghours = None
            mg = re.search(r"(\d+)h", gname)
            if mg:
                ghours = int(mg.group(1))

            for vname in list(all_vars):
                if vname in exclude:
                    continue

                matched = False
                vhours = ds[vname].attrs.get("acc_hours")
                if ghours is not None and vhours == ghours:
                    matched = True

                if not matched and vname in match.get("parameters", []):
                    matched = True

                if not matched:
                    ltype = ds[vname].attrs.get("level_type", "")
                    if ltype in match.get("level_types", []):
                        if vhours is None or ghours is not None:
                            matched = True

                if not matched and match.get("all"):
                    matched = True

                if matched:
                    assigned[gname].append(vname)

        assigned_all = {v for vs in assigned.values() for v in vs}
        unassigned = all_vars - assigned_all

        if unassigned:
            fallback = "others" if "others" in assigned else "surface" if "surface" in assigned else next(iter(assigned), None)
            if fallback:
                assigned[fallback].extend(list(unassigned))

        result: Dict[str, xr.Dataset] = {}
        for gname, vars_ in assigned.items():
            if not vars_:
                continue
            gds = ds[vars_]
            mg = re.search(r"(\d+)h", gname)
            if mg:
                hours = int(mg.group(1))
                dts = [gds[v].attrs.get("dt_hours", 1.0) for v in gds.data_vars if "dt_hours" in gds[v].attrs]
                dt = dts[0] if dts else 1.0
                steps = round(hours / dt)
                if steps < gds.sizes["time"]:
                    gds = gds.isel(time=slice(steps, None))

            result[gname] = gds

        return result


class ZarrWriter:
    """Writes partitioned datasets to cloud-optimized Zarr stores in parallel."""

    def __init__(self, use_pyramids: bool = False, n_threads: int = 4, pyramid_min_size: int = 64) -> None:
        self.use_pyramids = use_pyramids
        self.n_threads = n_threads
        self.pyramid_min_size = pyramid_min_size

    def write_all(self, group_datasets: Dict[str, xr.Dataset], run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.perf_counter()
        total_groups = len(group_datasets)

        print(f"\n[4/4] Writing {total_groups} partitioned Zarr groups to disk...")
        
        idx = 0
        for gname, gds in group_datasets.items():
            idx += 1
            t_grp = time.perf_counter()
            print(f"   [{idx}/{total_groups}] Compressing and writing group: '{gname}' ({len(gds.data_vars)} variables)... ", end="", flush=True)
            self._write_group(gname, gds, run_dir)
            size_mb = sum(f.stat().st_size for f in (run_dir / f"{gname}.zarr").rglob("*") if f.is_file()) / 1e6
            print(f"Done in {time.perf_counter() - t_grp:.1f}s ({size_mb:.1f} MB)")

        print(f"   [OK] All Zarr stores written in {time.perf_counter() - t0:.2f}s")

    def _write_group(self, group_name: str, ds: xr.Dataset, run_dir: Path) -> None:
        output_path = run_dir / f"{group_name}.zarr"
        tmp_path = output_path.with_suffix(".zarr.tmp")
        if tmp_path.exists():
            shutil.rmtree(tmp_path)

        ny = ds.sizes.get("latitude", 256)
        nx = ds.sizes.get("longitude", 256)
        nt = ds.sizes.get("time", 1)

        ds = ds.chunk({"time": nt, "latitude": min(256, ny), "longitude": min(256, nx)})

        enc = {}
        for v in ds.data_vars:
            enc[v] = {"compressor": COMPRESSOR}

        ds.to_zarr(
            str(tmp_path),
            mode="w",
            encoding=enc,
            consolidated=True,
        )

        if output_path.exists():
            shutil.rmtree(output_path)
        tmp_path.rename(output_path)

        if self.use_pyramids:
            self._write_pyramids(group_name, ds, output_path)

    def _compute_pyramid_factors(self, ny: int, nx: int) -> list:
        """Auto-compute coarsening factors so the coarsest level >= pyramid_min_size."""
        factors = []
        f = 2
        while min(ny // f, nx // f) >= self.pyramid_min_size:
            factors.append(f)
            f *= 2
        return factors

    def _write_pyramids(self, group_name: str, ds: xr.Dataset, zarr_path: Path) -> None:
        """Generate and write a multiscale coarsened pyramid alongside the full-res store.

        The pyramid is stored as ``<group>_pyramids.zarr`` next to ``<group>.zarr``.
        Level keys follow the ndpyramid convention: '0' = factor 2, '1' = factor 4, etc.
        """
        try:
            from ndpyramid import pyramid_coarsen
        except ImportError:
            logger.warning(
                "ndpyramid is not installed — skipping pyramid generation. "
                "Install with: pip install ndpyramid"
            )
            return

        ny = ds.sizes.get("latitude", 0)
        nx = ds.sizes.get("longitude", 0)

        if ny < self.pyramid_min_size * 2 or nx < self.pyramid_min_size * 2:
            logger.info("Grid too small for pyramids (%dx%d). Skipping.", ny, nx)
            return

        factors = self._compute_pyramid_factors(ny, nx)
        if not factors:
            logger.info("No pyramid levels needed for grid %dx%d.", ny, nx)
            return

        spatial_dims = [d for d in ["latitude", "longitude"] if d in ds.dims]
        if not spatial_dims:
            logger.warning("No spatial dims found — skipping pyramids for '%s'.", group_name)
            return

        pyr_path = zarr_path.parent / f"{group_name}_pyramids.zarr"
        tmp_pyr = pyr_path.with_suffix(".zarr.tmp")
        if tmp_pyr.exists():
            shutil.rmtree(tmp_pyr)

        print(
            f"      [PYRAMIDS] Generating {len(factors)} level(s) "
            f"(factors: {factors}) for '{group_name}'... ",
            end="", flush=True,
        )
        t0 = time.perf_counter()
        try:
            pyr = pyramid_coarsen(ds, factors=factors, dims=spatial_dims, boundary="trim")
            pyr.to_zarr(str(tmp_pyr))

            if pyr_path.exists():
                shutil.rmtree(pyr_path)
            tmp_pyr.rename(pyr_path)

            size_mb = sum(f.stat().st_size for f in pyr_path.rglob("*") if f.is_file()) / 1e6
            print(f"Done in {time.perf_counter() - t0:.1f}s ({size_mb:.1f} MB)")
            logger.info(
                "Pyramids written to %s (%d levels, factors=%s)", pyr_path, len(factors), factors
            )
        except Exception as e:
            print("FAILED")
            logger.warning("Pyramid generation failed for '%s': %s", group_name, e)
            if tmp_pyr.exists():
                shutil.rmtree(tmp_pyr)
