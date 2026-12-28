"""Core NWP to Zarr conversion orchestrator."""

import logging
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import numpy as np
import pandas as pd
import xarray as xr

from meteo2zarr.config import ConfigLoader
from meteo2zarr.core.dask_cluster import DaskClusterManager
from meteo2zarr.core.geometry import crop_spatial_subdomain, parse_bounding_box
from meteo2zarr.io import FAReader, GRIBReader, list_and_classify_files
from meteo2zarr.io.writer import ZarrGroupPartitioner, ZarrWriter
from meteo2zarr.processing.accumulations import AccumulationProcessor
from meteo2zarr.processing.derived import apply_unit_formula, compute_vector_direction, compute_vector_magnitude
from meteo2zarr.processing.qc import QCValidator

logger = logging.getLogger("meteo2zarr.converter")


class NWPConverter:
    """High-performance NWP to Zarr Conversion Engine."""

    def __init__(
        self,
        output_dir: str | Path = "./zarr",
        config_dir: Optional[str | Path] = None,
        dask_workers: int = 4,
        dask_threads: int = 2,
        chunk_time: int = 6,
        write_threads: int = 4,
        read_threads: int = 16,
        dashboard_address: str = "0.0.0.0:8787",
        use_pyramids: bool = False,
        pyramid_min_size: int = 64,
        run_qc: bool = False,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.cfg = ConfigLoader(config_dir)
        self.dask_workers = dask_workers
        self.dask_threads = dask_threads
        self.chunk_time = chunk_time
        self.write_threads = write_threads
        self.read_threads = read_threads
        self.dashboard_address = dashboard_address
        self.use_pyramids = use_pyramids
        self.pyramid_min_size = pyramid_min_size
        self.run_qc = run_qc

        self.accum_processor = AccumulationProcessor(
            self.cfg.fa_defs.get("accumulations", {})
        )
        self.partitioner = ZarrGroupPartitioner(self.cfg)
        self.writer = ZarrWriter(
            use_pyramids=self.use_pyramids,
            n_threads=self.write_threads,
            pyramid_min_size=self.pyramid_min_size,
        )
        self.qc_validator = QCValidator()

    def convert(
        self,
        input_target: Optional[str | Path] = None,
        model: str = "",
        run_date: Optional[datetime] = None,
        fmt: Optional[str] = None,
        dt_hours: float = 1.0,
        dry_run: bool = False,
        crop_bbox: Optional[Tuple[float, float, float, float] | str] = None,
        input_dir: Optional[str | Path] = None,
        incremental: bool = False,
    ) -> bool:
        """Run complete conversion workflow for a given model run or single file.

        Args:
            input_target: Directory containing raw NWP files or path to a single file.
            model: Model name (e.g. arome, aladin, arpege, gfs).
            run_date: Run date/time of the model (optional, defaults to now).
            fmt: Optional explicit input file format override.
            dt_hours: Timestep delta in hours (used for decumulation).
            dry_run: If True, inspect and preview what would be produced
                     without writing any Zarr files to disk.
            crop_bbox: Optional spatial bounding box (lat_min, lat_max, lon_min, lon_max)
                       to crop dataset before storing into Zarr.
            input_dir: Backward-compatible alias for input_target.
        """
        target = input_target if input_target is not None else input_dir
        if target is None:
            print("[ERROR] No input directory or file specified.")
            return False

        if run_date is None:
            run_date = datetime.now()

        parsed_bbox = parse_bounding_box(crop_bbox) if crop_bbox is not None else None

        input_path = Path(target)
        if not input_path.exists():
            print(f"[ERROR] Input directory or file does not exist: {input_path}")
            return False

        detected_fmt, files = list_and_classify_files(input_path, explicit_fmt=fmt)
        if not files:
            print(f"[ERROR] No valid data files found: {input_path}")
            return False

        mode_label = "[DRY-RUN] " if dry_run else ""
        print("=" * 65)
        print(f"{mode_label}METEO2ZARR CONVERSION: {model.upper()} (Run: {run_date.strftime('%Y-%m-%d %H:00 UTC')})")
        print(f"{mode_label}Format: {detected_fmt.upper()} | Total Files: {len(files)} | Output: {self.output_dir}")
        if parsed_bbox:
            print(f"{mode_label}Crop Subdomain: Lat [{parsed_bbox[0]:.2f}, {parsed_bbox[1]:.2f}] | Lon [{parsed_bbox[2]:.2f}, {parsed_bbox[3]:.2f}]")
        print("=" * 65)

        if len(files) > 1 and detected_fmt == "grib":
            return self._convert_streaming_grib(
                files=files,
                model=model,
                run_date=run_date,
                dt_hours=dt_hours,
                dry_run=dry_run,
                crop_bbox=parsed_bbox,
                incremental=incremental,
            )

        t_total_start = time.perf_counter()
        try:
            # 1. Ingest Dataset with dedicated reader
            ds = self._ingest(files, detected_fmt)
            if ds is None or len(ds.data_vars) == 0:
                print("[ERROR] No variables were ingested.")
                return False

            # Crop subdomain if requested
            if parsed_bbox is not None:
                ds = crop_spatial_subdomain(ds, parsed_bbox)
                grid_desc = f"{len(ds.latitude)} latitudes x {len(ds.longitude)} longitudes" if "latitude" in ds.coords and ds.latitude.ndim == 1 else "subdomain"
                print(f"   [OK] Cropped dataset to subdomain -> {grid_desc}")

            # 2. Apply Meteorological Transformations (Decumulation & Sliding Windows)
            print(f"\n[3/4] Calculating precipitation decumulations and derived fields...")
            t_tr = time.perf_counter()
            ds = self._apply_transformations(ds, dt_hours)
            print(f"   [OK] Derived meteorology fields computed in {time.perf_counter() - t_tr:.2f}s")

            # 3. QC Validation
            if self.run_qc:
                print("\n[QC] Running quality control checks on ingested fields...")
                qc_report = self.qc_validator.validate(ds)
                QCValidator.print_report(qc_report)
                if not qc_report.passed:
                    logger.warning("QC detected FAILED fields. Conversion continues but please review the report.")

            # 4. Partition into Groups (needed for dry-run preview too)
            grouped = self.partitioner.partition(ds)

            # DRY-RUN: print preview and stop before writing
            if dry_run:
                self._print_dry_run_summary(ds, grouped, detected_fmt, files)
                print("\n[DRY-RUN] No files written. Remove --dry-run to execute.\n")
                return True

            # 5. Write Grouped Zarr Stores
            run_str = run_date.strftime("%Y%m%d%H")
            run_out_dir = self.output_dir / f"{model}_{run_str}"
            self.writer.write_all(grouped, run_out_dir)

            total_elapsed = time.perf_counter() - t_total_start
            mins, secs = divmod(int(total_elapsed), 60)
            elapsed_str = f"{mins}m {secs}s" if mins > 0 else f"{secs:.1f}s"
            print("\n" + "=" * 65)
            print(f"SUCCESS: All Zarr groups generated in: {run_out_dir}")
            print(f"Total conversion time: {elapsed_str}")
            print("=" * 65 + "\n")
            return True
        except Exception as e:
            logger.exception("Conversion failed: %s", e)
            print(f"\n[ERROR] Conversion failed: {e}")
            return False

    def _print_dry_run_summary(
        self,
        ds: xr.Dataset,
        grouped: Dict[str, xr.Dataset],
        fmt: str,
        files: List[Path],
    ) -> None:
        """Print a detailed dry-run preview of what would be written."""
        sep = "=" * 65
        print(f"\n[DRY-RUN] {sep}")
        print("[DRY-RUN]  PREVIEW: What would be produced")
        print(f"[DRY-RUN] {sep}")

        # Timeline summary
        if "time" in ds.dims:
            times = ds["time"].values
            import pandas as pd
            t_start = pd.Timestamp(times[0])
            t_end = pd.Timestamp(times[-1])
            n_steps = len(times)
            span_h = (t_end - t_start).total_seconds() / 3600
            print(f"[DRY-RUN]  Files   : {len(files)} ({fmt.upper()})")
            print(f"[DRY-RUN]  Timeline: {n_steps} timesteps | {t_start.strftime('%Y-%m-%d %H:%MZ')} -> {t_end.strftime('%Y-%m-%d %H:%MZ')} ({span_h:.0f}h span)")

        # Variables
        print(f"[DRY-RUN]  Variables ingested ({len(ds.data_vars)}):")
        for vname in sorted(ds.data_vars):
            da = ds[vname]
            unit = da.attrs.get("units", "?")
            desc = da.attrs.get("long_name", da.attrs.get("description", ""))
            ltype = da.attrs.get("level_type", "")
            acc = da.attrs.get("acc_hours")
            tag = f"[{acc}h accumulation]" if acc else ""
            print(f"[DRY-RUN]    - {vname:<22} | {unit:<12} | {ltype:<10} | {desc} {tag}")

        # Groups to write
        print(f"[DRY-RUN]  Zarr groups to write ({len(grouped)}):")
        for gname, gds in grouped.items():
            print(f"[DRY-RUN]    - {gname:<20} : {len(gds.data_vars)} variable(s) -> {gname}.zarr")

        print(f"[DRY-RUN] {sep}\n")

    def _ingest(self, files: List[Path], fmt: str) -> Optional[xr.Dataset]:
        """Ingests raw files based on detected/configured format."""
        if fmt in ("fa", "lfa"):
            reader = FAReader(self.cfg, chunk_time=self.chunk_time)
            return reader.read_all(files, n_threads=self.read_threads)
        elif fmt in ("grib", "grib1", "grib2"):
            reader = GRIBReader(self.cfg, chunk_time=self.chunk_time)
            return reader.read_all(files, n_threads=self.read_threads)
        elif fmt in ("netcdf", "nc"):
            try:
                if len(files) == 1:
                    return xr.open_dataset(
                        str(files[0]),
                        chunks={"time": self.chunk_time} if "time" in xr.open_dataset(str(files[0])).dims else {},
                    )
                return xr.open_mfdataset(
                    [str(f) for f in files],
                    engine="netcdf4",
                    combine="by_coords",
                    chunks={"time": self.chunk_time},
                )
            except Exception as e:
                logger.error("NetCDF opening failed: %s", e)
                return None
        else:
            logger.error("Unsupported file format: %s", fmt)
            return None

    def _apply_transformations(self, ds: xr.Dataset, dt_hours: float) -> xr.Dataset:
        """Apply accumulations and derived meteorology variables."""
        # 1. Accumulations & Instantaneous Rates via lazy shift
        ds = self.accum_processor.compute_sliding_windows(ds, dt_hours=dt_hours)

        # 2. Derived vector fields (wind speed/dir)
        derived_defs = self.cfg.fa_defs.get("derived_fields", {})
        for out_var, info in derived_defs.items():
            recipe = info.get("recipe", {})
            rtype = recipe.get("type")
            srcs = recipe.get("sources", [])

            if len(srcs) == 2 and srcs[0] in ds and srcs[1] in ds:
                u, v = ds[srcs[0]], ds[srcs[1]]
                if rtype == "vector_magnitude":
                    ds[out_var] = compute_vector_magnitude(u, v)
                    ds[out_var].attrs.update(info)
                elif rtype == "vector_direction":
                    ds[out_var] = compute_vector_direction(u, v)
                    ds[out_var].attrs.update(info)

        return ds

    def _convert_streaming_grib(
        self,
        files: List[Path],
        model: str,
        run_date: datetime,
        dt_hours: float = 1.0,
        dry_run: bool = False,
        crop_bbox: Optional[Tuple[float, float, float, float]] = None,
        incremental: bool = False,
    ) -> bool:
        """Convert a multi-file GRIB dataset using memory-bounded streaming ingestion."""
        t_total_start = time.perf_counter()
        reader = GRIBReader(cfg=self.cfg, chunk_time=self.chunk_time)
        files = sorted(files)
        total_files = len(files)

        if dry_run:
            sample_ds = reader.read_one(files[0])
            if sample_ds is None:
                print("[ERROR] Failed to read sample GRIB file for dry run.")
                return False
            if crop_bbox is not None:
                sample_ds = crop_spatial_subdomain(sample_ds, crop_bbox)

            # Anticipate derived wind and sliding accumulation groups for preview
            u100_var = "u_h100" if "u_h100" in sample_ds.data_vars else ("100u" if "100u" in sample_ds.data_vars else None)
            v100_var = "v_h100" if "v_h100" in sample_ds.data_vars else ("100v" if "100v" in sample_ds.data_vars else None)
            if u100_var and v100_var:
                ws_key = "ws_h100" if u100_var == "u_h100" else "ws100"
                wdir_key = "wdir_h100" if u100_var == "u_h100" else "wdir100"
                sample_ds[ws_key] = sample_ds[u100_var].copy()
                sample_ds[ws_key].attrs.update({"units": "m s-1", "long_name": "100m Wind Speed", "level_type": "height", "level": 100.0})
                sample_ds[wdir_key] = sample_ds[u100_var].copy()
                sample_ds[wdir_key].attrs.update({"units": "degree", "long_name": "100m Wind Direction", "level_type": "height", "level": 100.0})

            precip_sources = ["tp", "tsnowp", "twatp_con", "twatp_gec"]
            accum_windows = [3, 6, 12, 24]
            for pvar in precip_sources:
                if pvar in sample_ds.data_vars:
                    for win_h in accum_windows:
                        tgt_name = f"{pvar}_{win_h}h"
                        da_mock = xr.DataArray(
                            sample_ds[pvar].data,
                            dims=sample_ds[pvar].dims,
                            coords=sample_ds[pvar].coords,
                            name=tgt_name,
                            attrs={
                                "units": "mm",
                                "long_name": f"{win_h}h Accumulated {pvar}",
                                "shortname": pvar,
                                "level_type": "surface",
                                "level": 0.0,
                                "acc_hours": win_h,
                                "dt_hours": dt_hours,
                            },
                        )
                        sample_ds[tgt_name] = da_mock

            grouped = self.partitioner.partition(sample_ds)
            self._print_dry_run_summary(sample_ds, grouped, "grib", files)
            print("\n[DRY-RUN] No files written. Remove --dry-run to execute.\n")
            return True

        run_str = run_date.strftime("%Y%m%d%H")
        run_out_dir = self.output_dir / f"{model}_{run_str}"

        if run_out_dir.exists():
            shutil.rmtree(run_out_dir)
        run_out_dir.mkdir(parents=True, exist_ok=True)

        print(f"\n[STREAMING] Converting {total_files} GRIB files with constant RAM profile (< 1.5 GB)...")

        # Sliding accumulation buffer: {var_name: {Timestamp: np.ndarray}}
        precip_sources = ["tp", "tsnowp", "twatp_con", "twatp_gec"]
        accum_windows = [3, 6, 12, 24]
        precip_buffer: Dict[str, Dict[pd.Timestamp, np.ndarray]] = {v: {} for v in precip_sources}

        initialized_groups = set()
        t0 = time.perf_counter()

        for idx, fp in enumerate(files):
            try:
                ds_t = reader.read_one(fp)
            except Exception as err:
                logger.error("Failed to read GRIB file %s: %s. Skipping step.", fp.name, err)
                continue

            if ds_t is None or len(ds_t.data_vars) == 0:
                logger.warning("Empty or unreadable GRIB step: %s. Skipping step.", fp.name)
                continue

            # Crop subdomain immediately to minimize memory footprint
            if crop_bbox is not None:
                ds_t = crop_spatial_subdomain(ds_t, crop_bbox)

            time_vals = [pd.Timestamp(t) for t in ds_t.time.values]

            # 1. Store precip variables in buffer & prune older than 25h
            for pvar in precip_sources:
                if pvar in ds_t.data_vars:
                    p_da = ds_t[pvar]
                    for t_idx, current_time in enumerate(time_vals):
                        precip_buffer[pvar][current_time] = p_da.isel(time=t_idx).values

                    latest_time = max(time_vals)
                    cutoff = latest_time - pd.Timedelta(hours=25)
                    keys_to_del = [k for k in precip_buffer[pvar] if k < cutoff]
                    for k in keys_to_del:
                        del precip_buffer[pvar][k]

                    # 2. Compute sliding windows across all timesteps in ds_t
                    for win_h in accum_windows:
                        acc_slices = []
                        has_any = False
                        for t_idx, current_time in enumerate(time_vals):
                            prev_t = current_time - pd.Timedelta(hours=win_h)
                            if prev_t in precip_buffer[pvar]:
                                diff = precip_buffer[pvar][current_time] - precip_buffer[pvar][prev_t]
                                diff = np.where(diff < 0, 0.0, diff).astype(np.float32)
                                acc_slices.append(diff)
                                has_any = True
                            else:
                                acc_slices.append(np.full(p_da.shape[1:], np.nan, dtype=np.float32))

                        if has_any:
                            acc_arr = np.stack(acc_slices, axis=0)
                            tgt_name = f"{pvar}_{win_h}h"
                            da_tgt = xr.DataArray(
                                acc_arr,
                                dims=p_da.dims,
                                coords=p_da.coords,
                                name=tgt_name,
                                attrs={
                                    "units": "mm",
                                    "long_name": f"{win_h}h Accumulated {pvar}",
                                    "shortname": pvar,
                                    "level_type": "surface",
                                    "level": 0.0,
                                    "acc_hours": win_h,
                                    "dt_hours": dt_hours,
                                },
                            )
                            ds_t[tgt_name] = da_tgt

            # 3. Derived wind fields
            if "10u" in ds_t.data_vars and "10v" in ds_t.data_vars:
                ds_t["ws10"] = compute_vector_magnitude(ds_t["10u"], ds_t["10v"])
                ds_t["ws10"].attrs.update({
                    "units": "m s-1",
                    "long_name": "10m Wind Speed",
                    "level_type": "surface",
                    "level": 10.0,
                })
                ds_t["wdir10"] = compute_vector_direction(ds_t["10u"], ds_t["10v"])
                ds_t["wdir10"].attrs.update({
                    "units": "degree",
                    "long_name": "10m Wind Direction",
                    "level_type": "surface",
                    "level": 10.0,
                })

            if "100u" in ds_t.data_vars and "100v" in ds_t.data_vars:
                ds_t["ws100"] = compute_vector_magnitude(ds_t["100u"], ds_t["100v"])
                ds_t["ws100"].attrs.update({
                    "units": "m s-1",
                    "long_name": "100m Wind Speed",
                    "level_type": "height",
                    "level": 100.0,
                })
                ds_t["wdir100"] = compute_vector_direction(ds_t["100u"], ds_t["100v"])
                ds_t["wdir100"].attrs.update({
                    "units": "degree",
                    "long_name": "100m Wind Direction",
                    "level_type": "height",
                    "level": 100.0,
                })

            # 4. Partition by group
            grouped = self.partitioner.partition(ds_t)

            # 5. Write / Append to disk
            for gname, gds in grouped.items():
                if incremental:
                    zdir = run_out_dir / f"{gname}.zarr"
                    if gname not in initialized_groups and zdir.exists():
                        initialized_groups.add(gname)
                    if zdir.exists() and "time" in gds.dims:
                        try:
                            ds_ex = xr.open_zarr(str(zdir), consolidated=False)
                            if "time" in ds_ex.coords:
                                ex_set = {pd.Timestamp(t) for t in ds_ex["time"].values}
                                keep_mask = [pd.Timestamp(t) not in ex_set for t in gds["time"].values]
                                if not any(keep_mask):
                                    continue
                                if not all(keep_mask):
                                    gds = gds.isel(time=keep_mask)
                        except Exception:
                            pass
                is_first = gname not in initialized_groups
                self.writer.write_step_group(gname, gds, run_out_dir, is_first=is_first)
                initialized_groups.add(gname)

            # Progress bar
            step_num = idx + 1
            pct = int((step_num / total_files) * 100)
            elapsed = time.perf_counter() - t0
            rate = step_num / elapsed if elapsed > 0 else 0
            eta_s = (total_files - step_num) / rate if rate > 0 else 0
            bar_len = 30
            filled = int((step_num / total_files) * bar_len)
            bar = "#" * filled + "-" * (bar_len - filled)
            print(f"\r   [{bar}] {step_num}/{total_files} ({pct}%) | {elapsed:.1f}s (ETA: {eta_s:.0f}s) | {fp.name}", end="", flush=True)

        print("\n\n[FINALIZING] Consolidating Zarr metadata on disk...")
        self.writer.finalize_groups(run_out_dir, list(initialized_groups))

        total_elapsed = time.perf_counter() - t_total_start
        mins, secs = divmod(int(total_elapsed), 60)
        elapsed_str = f"{mins}m {secs}s" if mins > 0 else f"{secs:.1f}s"
        total_size_mb = sum(f.stat().st_size for f in run_out_dir.rglob("*") if f.is_file()) / 1e6

        print("=" * 65)
        print(f"SUCCESS: All Zarr groups generated in: {run_out_dir}")
        print(f"Total files converted: {total_files} | Output size: {total_size_mb:.1f} MB")
        print(f"Total conversion time: {elapsed_str}")
        print("=" * 65 + "\n")
        return True
