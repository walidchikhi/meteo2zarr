"""Core NWP to Zarr conversion orchestrator."""

import logging
import os
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
import xarray as xr

from meteo2zarr.config import ConfigLoader
from meteo2zarr.core.dask_cluster import DaskClusterManager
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
        input_dir: Optional[str | Path] = None,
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
            input_dir: Backward-compatible alias for input_target.
        """
        target = input_target if input_target is not None else input_dir
        if target is None:
            print("[ERROR] No input directory or file specified.")
            return False

        if run_date is None:
            run_date = datetime.now()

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
        print("=" * 65)

        t_total_start = time.perf_counter()
        try:
            # 1. Ingest Dataset with dedicated reader
            ds = self._ingest(files, detected_fmt)
            if ds is None or len(ds.data_vars) == 0:
                print("[ERROR] No variables were ingested.")
                return False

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
