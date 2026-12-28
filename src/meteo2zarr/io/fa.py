from datetime import datetime, timedelta
"""FA/LFA format reader using epygram and multiprocessing."""

import json
import logging
import os
import re
import sys
import time
import warnings
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import dask.array as da
import numpy as np
import xarray as xr

from meteo2zarr.config import ConfigLoader
from meteo2zarr.io.base import BaseNWPReader
from meteo2zarr.processing.derived import apply_unit_formula

logger = logging.getLogger("meteo2zarr.io.fa")


class FAMetaResolver:
    """Resolves FA field identifiers against fa_definitions.json."""

    def __init__(self, cfg: ConfigLoader) -> None:
        self.fields = cfg.fa_defs.get("fields", {})
        self.levels = cfg.fa_defs.get("levels", {})
        self.skip_fields = set(cfg.fa_defs.get("skip_fields", []))
        self.model_levels = cfg.model_levels.get("heights", {})
        self.cfg = cfg

    def resolve(self, fa_id: str) -> Optional[Dict[str, Any]]:
        for pattern in self.skip_fields:
            if pattern in fa_id or re.search(pattern, fa_id):
                return None

        if fa_id in self.fields:
            m = self.fields[fa_id]
            return self._build(m, "surface", 0)

        level_type, level_val, suffix = self._parse_level(fa_id)
        norm = suffix.replace(".", "_")
        for fs, meta in self.fields.items():
            nfs = fs.replace(".", "_")
            if norm.endswith(nfs) or nfs == norm:
                return self._build(meta, level_type, level_val)

        # Fallback when not found in fa_definitions.json:
        # Strip the level prefix (e.g. S022, P0850) and keep only the parameter name
        param_name = suffix.strip(" ._")
        if param_name:
            clean_shortname = re.sub(r"[ .]+", "_", param_name).lower()
        else:
            clean_shortname = re.sub(r"[ .]+", "_", fa_id).lower()

        height_m = None
        if level_type == "model_level":
            lvl_key = str(int(level_val))
            if lvl_key in self.model_levels:
                height_m = float(self.model_levels[lvl_key])
        return {
            "shortname": clean_shortname,
            "unit": "unknown",
            "formula": "None",
            "description": f"Field {param_name or fa_id}",
            "level_type": level_type,
            "level_value": level_val,
            "height_m": height_m,
        }

    def _parse_level(self, fa_id: str) -> Tuple[str, float, str]:
        prefixes = sorted(self.levels.keys(), key=len, reverse=True)
        for prefix in prefixes:
            if not fa_id.startswith(prefix):
                continue
            info = self.levels[prefix]
            m = re.match(rf"{prefix}(\d+)(.*)", fa_id)
            if m:
                raw_val = int(m.group(1))
                if prefix == "P" and raw_val == 0:
                    val = 1000.0  # Convention FA: 100000 Pa (1000 hPa) is truncated to P00000 on 5 digits
                else:
                    val = raw_val * info.get("factor", 1)
                return info["type"], val, m.group(2)
            if prefix in ("CLS", "SURF"):
                suffix = fa_id[len(prefix):]
                ltype = info["type"]
                lval = 2.0 if ("TEMPERATURE" in fa_id or "HUMI" in fa_id) else (10.0 if "VENT" in fa_id else 0.0)
                return ltype, lval, suffix
        return "unknown", 0.0, fa_id

    def _build(self, meta: dict, level_type: str, level_val: float) -> dict:
        height_m = None
        if level_type == "model_level":
            lvl_key = str(int(level_val))
            if lvl_key in self.model_levels:
                height_m = float(self.model_levels[lvl_key])
        return {
            "shortname": meta["shortname"],
            "unit": meta.get("unit", "unknown"),
            "formula": meta.get("formula", "None"),
            "description": meta.get("desc", meta["shortname"]),
            "level_type": level_type,
            "level_value": level_val,
            "height_m": height_m,
        }


def _read_fa_process_job(fa_path: Path, cfg: ConfigLoader) -> Optional[xr.Dataset]:
    """Isolated task executed inside a ProcessPool worker."""
    reader = FAReader(cfg=cfg)
    return reader.read_one(fa_path)


class FAReader(BaseNWPReader):
    """High-performance reader for FA / LFA meteorological files."""

    def __init__(self, cfg: Optional[ConfigLoader] = None, chunk_time: int = 6) -> None:
        super().__init__(cfg=cfg, chunk_time=chunk_time)
        self.resolver = FAMetaResolver(self.cfg)

    def read_one(self, fa_path: Path) -> Optional[xr.Dataset]:
        """Read a single FA file timestep into an xr.Dataset."""
        try:
            import epygram
            epygram.init_env()
        except ImportError:
            raise RuntimeError("epygram is required for FA format reading. Install via conda or pip.")

        warnings.filterwarnings("ignore", category=RuntimeWarning, module="numpy.ma.core")

        try:
            res = epygram.formats.resource(str(fa_path), "r")
            field_list = res.listfields()
            if not field_list:
                res.close()
                return None

            sample = res.readfield(field_list[0])
            validity_dt = sample.validity.get()
            
            # Robust forecast step fallback if sample.validity has identical basis/term in test slices
            m_step = re.search(r'(\d{4})$', fa_path.name)
            if m_step:
                try:
                    basis = sample.validity.getbasis()
                    step_hours = int(m_step.group(1))
                    validity_dt = basis + timedelta(hours=step_hours)
                except Exception:
                    pass

            # Filter out the extension zone (E) to keep only the physical domain (C + I)
            has_ci = hasattr(sample.geometry, "dimensions") and "X_CIzone" in getattr(sample.geometry, "dimensions", {})
            subzone = "CI" if has_ci else None

            lons, lats = sample.geometry.get_lonlat_grid(subzone=subzone)

            # Determine whether the grid is a regular 1D lon/lat or a curvilinear/projected 2D grid
            if lats.ndim == 2 and lons.ndim == 2:
                is_regular_lonlat = (
                    np.allclose(lats[:, 0:1], lats, atol=1e-5) and 
                    np.allclose(lons[0:1, :], lons, atol=1e-5)
                )
            else:
                is_regular_lonlat = True

            if is_regular_lonlat:
                lat_coord = lats[:, 0] if lats.ndim == 2 else lats
                lon_coord = lons[0, :] if lons.ndim == 2 else lons
                spatial_dims = ["latitude", "longitude"]
                base_coords = {
                    "time": [validity_dt],
                    "latitude": lat_coord,
                    "longitude": lon_coord,
                }
            else:
                ny, nx = lats.shape
                spatial_dims = ["y", "x"]
                base_coords = {
                    "time": [validity_dt],
                    "y": np.arange(ny),
                    "x": np.arange(nx),
                    "latitude": (["y", "x"], lats),
                    "longitude": (["y", "x"], lons),
                }

            data_vars: Dict[str, xr.DataArray] = {}

            for f_id in field_list:
                meta = self.resolver.resolve(f_id)
                if not meta:
                    continue

                field = res.readfield(f_id)
                if getattr(field, "spectral", False):
                    field.sp2gp()
                data = field.getdata(subzone=subzone).astype(np.float32)

                var_key = meta["shortname"]
                if meta["level_type"] in ("isobaric", "height", "pv", "model_level", "hybrid"):
                    if meta["level_value"] != 0 or meta["level_type"] in ("isobaric", "model_level", "hybrid"):
                        if meta["level_type"] == "model_level":
                            var_key = f"{meta['shortname']}_s{int(meta['level_value']):03d}"
                        elif meta["level_type"] == "height":
                            lv_int = int(meta["level_value"])
                            var_key = meta["shortname"] if str(lv_int) in meta["shortname"] else f"{meta['shortname']}{lv_int}m"
                        elif meta["level_type"] == "isobaric":
                            var_key = f"{meta['shortname']}{int(meta['level_value'])}p"
                        else:
                            var_key = f"{meta['shortname']}{int(meta['level_value'])}"

                arr = da.from_array(data[np.newaxis, ...], chunks=(1, -1, -1))
                da_ = xr.DataArray(
                    arr,
                    coords=base_coords,
                    dims=["time"] + spatial_dims,
                    name=var_key,
                )
                da_ = apply_unit_formula(da_, meta["formula"])
                attrs = {
                    "units": meta["unit"],
                    "long_name": meta["description"],
                    "fa_name": f_id,
                    "level_type": meta["level_type"],
                    "level_value": meta["level_value"],
                    "shortname": meta["shortname"],
                }
                if meta["level_type"] == "model_level":
                    attrs["level_index"] = int(meta["level_value"])
                if meta.get("height_m") is not None:
                    attrs["height_above_ground"] = meta["height_m"]
                    attrs["standard_atmosphere_height"] = meta["height_m"]
                    attrs["height_units"] = "m"

                da_.attrs.update(attrs)

                data_vars[var_key] = da_

            res.close()
            return xr.Dataset(data_vars) if data_vars else None

        except Exception as e:
            logger.warning("Error reading FA file %s: %s", fa_path.name, e)
            return None

    def read_all(self, files: List[Path], n_threads: int = 16) -> Optional[xr.Dataset]:
        """Read all FA files in parallel via ProcessPoolExecutor and concatenate on time."""
        results: Dict[Path, xr.Dataset] = {}
        t0 = time.perf_counter()
        total_files = len(files)
        workers_count = min(total_files, n_threads)

        print(f"\n[1/4] Reading {total_files} FA files in parallel ({workers_count} processes)...")
        
        completed_count = 0
        with ProcessPoolExecutor(max_workers=workers_count) as pool:
            future_to_path = {pool.submit(_read_fa_process_job, fp, self.cfg): fp for fp in files}
            for future in as_completed(future_to_path):
                fp = future_to_path[future]
                completed_count += 1
                try:
                    ds = future.result()
                    if ds is not None:
                        results[fp] = ds
                except Exception as e:
                    logger.warning("Worker failure on %s: %s", fp.name, e)

                pct = int((completed_count / total_files) * 100)
                bar_len = 30
                filled = int((completed_count / total_files) * bar_len)
                bar = "#" * filled + "-" * (bar_len - filled)
                elapsed = time.perf_counter() - t0
                print(f"\r   [{bar}] {completed_count}/{total_files} files ({pct}%) - {elapsed:.1f}s | {fp.name}", end="", flush=True)

        print(f"\n   [OK] All {total_files} files read in {time.perf_counter() - t0:.2f}s")
        if not results:
            return None

        print("[2/4] Merging forecast timesteps into multi-dimensional dataset...")
        datasets = [results[fp] for fp in sorted(results.keys())]

        merged = xr.concat(datasets, dim="time", data_vars="all", compat="override", coords="minimal")
        merged = merged.sortby("time")
        _, idx = np.unique(merged.time.values, return_index=True)
        ds_final = merged.isel(time=idx)
        print(f"   [OK] Unified dataset created: {len(ds_final.time)} timesteps, {len(ds_final.data_vars)} variables")
        return ds_final
