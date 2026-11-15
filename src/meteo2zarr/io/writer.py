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
import zarr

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

        ny = ds.sizes.get("latitude", ds.sizes.get("y", 256))
        nx = ds.sizes.get("longitude", ds.sizes.get("x", 256))
        nt = ds.sizes.get("time", 1)

        spatial_chunks = {"time": nt}
        if "latitude" in ds.dims:
            spatial_chunks["latitude"] = min(256, ny)
        elif "y" in ds.dims:
            spatial_chunks["y"] = min(256, ny)

        if "longitude" in ds.dims:
            spatial_chunks["longitude"] = min(256, nx)
        elif "x" in ds.dims:
            spatial_chunks["x"] = min(256, nx)

        ds = ds.chunk(spatial_chunks)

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

    def write_step_group(self, group_name: str, ds: xr.Dataset, run_dir: Path, is_first: bool = False) -> Path:
        """Write or append a single forecast timestep to a Zarr group store."""
        output_path = run_dir / f"{group_name}.zarr"
        run_dir.mkdir(parents=True, exist_ok=True)

        ny = ds.sizes.get("latitude", ds.sizes.get("y", 256))
        nx = ds.sizes.get("longitude", ds.sizes.get("x", 256))

        spatial_chunks = {"time": 1}
        if "latitude" in ds.dims:
            spatial_chunks["latitude"] = min(256, ny)
        elif "y" in ds.dims:
            spatial_chunks["y"] = min(256, ny)

        if "longitude" in ds.dims:
            spatial_chunks["longitude"] = min(256, nx)
        elif "x" in ds.dims:
            spatial_chunks["x"] = min(256, nx)

        ds = ds.chunk(spatial_chunks)

        if is_first or not output_path.exists():
            enc = {}
            for v in ds.data_vars:
                enc[v] = {"compressor": COMPRESSOR}
            if "time" in ds.coords:
                enc["time"] = {"units": "hours since 1970-01-01 00:00:00"}
            ds.to_zarr(
                str(output_path),
                mode="w",
                encoding=enc,
                consolidated=False,
            )
        else:
            # Synchronize variables with existing store to guarantee dimension consistency
            try:
                root = zarr.open_group(str(output_path), mode="r+")
                if "time" in root:
                    t_len = root["time"].shape[0]

                    # 1. Any variable currently in ds that was not in the store:
                    # Initialize past history with NaNs so its time length matches t_len
                    for v in list(ds.data_vars):
                        if v not in root:
                            spatial_shape = ds[v].shape[1:]
                            chunks = (1,) + tuple(min(256, s) for s in spatial_shape)
                            arr = root.create_dataset(
                                v,
                                shape=(t_len,) + spatial_shape,
                                chunks=chunks,
                                dtype=str(ds[v].dtype),
                                fill_value=np.nan,
                                compressor=COMPRESSOR,
                            )
                            arr.attrs.update(ds[v].attrs)
                            arr.attrs["_ARRAY_DIMENSIONS"] = list(ds[v].dims)

                    # 2. Any variable in the store that is missing in ds for this step:
                    # Pad ds with NaN for this step so all arrays append in lockstep
                    if len(ds.data_vars) > 0:
                        ref_var = next(iter(ds.data_vars.values()))
                        ref_spatial_shape = ref_var.shape[1:]
                        for v in root.array_keys():
                            if v not in ds.data_vars and v not in ("time", "latitude", "longitude", "x", "y"):
                                nan_arr = np.full((1,) + ref_spatial_shape, np.nan, dtype=np.float32)
                                da_nan = xr.DataArray(
                                    nan_arr,
                                    dims=ref_var.dims,
                                    coords=ds.coords,
                                    attrs=dict(root[v].attrs),
                                )
                                da_nan.attrs.pop("_ARRAY_DIMENSIONS", None)
                                ds[v] = da_nan
            except Exception as e:
                logger.warning("Dimension synchronization check on %s: %s", output_path, e)

            ds.to_zarr(
                str(output_path),
                append_dim="time",
                consolidated=False,
            )
        return output_path

    @staticmethod
    def repair_dimension_consistency(zarr_path: Path) -> bool:
        """Inspect and fix any dimension length discrepancies along 'time' across all variables."""
        try:
            root = zarr.open_group(str(zarr_path), mode="r+")
            if "time" not in root:
                return True
            t_len = root["time"].shape[0]
            repaired = False
            for k in list(root.array_keys()):
                if k in ("time", "latitude", "longitude", "x", "y"):
                    continue
                arr = root[k]
                dims = arr.attrs.get("_ARRAY_DIMENSIONS", [])
                if (dims and dims[0] == "time") or (arr.ndim >= 2 and arr.shape[0] != t_len):
                    if arr.shape[0] != t_len:
                        logger.warning(
                            "Dimension mismatch in %s: variable '%s' has time length %d vs expected %d. Auto-resizing with NaNs.",
                            zarr_path.name, k, arr.shape[0], t_len,
                        )
                        new_shape = (t_len,) + arr.shape[1:]
                        arr.resize(*new_shape)
                        repaired = True
            return repaired
        except Exception as e:
            logger.error("Failed to repair dimension consistency on %s: %s", zarr_path, e)
            return False

    def finalize_groups(self, run_dir: Path, group_names: List[str]) -> None:
        """Consolidate metadata and optionally compute multi-scale pyramids for all groups."""
        for gname in group_names:
            output_path = run_dir / f"{gname}.zarr"
            if output_path.exists():
                self.repair_dimension_consistency(output_path)
                try:
                    zarr.consolidate_metadata(str(output_path))
                except Exception as e:
                    logger.warning("Could not consolidate metadata for %s: %s", gname, e)

                if self.use_pyramids:
                    try:
                        gds = xr.open_zarr(str(output_path), consolidated=True)
                        self._write_pyramids(gname, gds, output_path)
                    except Exception as e:
                        logger.warning("Pyramid generation failed for %s: %s", gname, e)

    def _compute_pyramid_factors(self, ny: int, nx: int) -> list:
        """Auto-compute coarsening factors so the coarsest level >= pyramid_min_size."""
        factors = []
        f = 2
        while min(ny // f, nx // f) >= self.pyramid_min_size:
            factors.append(f)
            f *= 2
        return factors

    def _write_pyramids(self, group_name: str, ds: xr.Dataset, zarr_path: Path) -> None:
        """Append coarser pyramid levels as sub-groups inside the existing zarr store.

        Levels are written directly into ``<group>.zarr`` as sub-groups:
          ``<group>.zarr/level_2/``   (factor x2)
          ``<group>.zarr/level_4/``   (factor x4)
          ...

        This keeps the store layout identical to the non-pyramid case — only
        extra resolution sub-groups are added inside the same file.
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

        print(
            f"      [PYRAMIDS] Generating {len(factors)} level(s) "
            f"(factors: {factors}) inside '{group_name}.zarr'... ",
            end="", flush=True,
        )
        t0 = time.perf_counter()
        try:
            pyr = pyramid_coarsen(ds, factors=factors, dims=spatial_dims, boundary="trim")
            # Write each coarser level as a sub-group INSIDE the same zarr store
            for level_idx, factor in enumerate(factors):
                level_ds = pyr[str(level_idx)].ds
                level_ds.to_zarr(
                    str(zarr_path),
                    group=f"level_{factor}",
                    mode="a",
                )
            print(f"Done in {time.perf_counter() - t0:.1f}s")
            logger.info(
                "Pyramid levels %s written into %s", factors, zarr_path
            )
        except Exception as e:
            print("FAILED")
            logger.warning("Pyramid generation failed for '%s': %s", group_name, e)
