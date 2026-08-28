"""Tests for multi-zarr merging and aggregation."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from pathlib import Path

from meteo2zarr.core.merger import IncompatibleGeometryError, ZarrMerger, merge_zarr
from meteo2zarr.core.store import MeteoZarr


def _make_spatial_ds(start_date: str, n_times: int = 3, ny: int = 32, nx: int = 40, offset: float = 0.0) -> xr.Dataset:
    """Helper to build spatial test datasets."""
    times = pd.date_range(start_date, periods=n_times, freq="1h")
    lat = np.linspace(40.0, 50.0, ny)
    lon = np.linspace(-5.0, 10.0, nx)
    data = np.full((n_times, ny, nx), fill_value=offset, dtype="float32")
    return xr.Dataset(
        {"2t": (("time", "latitude", "longitude"), data)},
        coords={"time": times, "latitude": lat, "longitude": lon},
    )


def test_merge_two_single_zarr_stores(tmp_path):
    """Merging two single Zarr stores should concatenate them along the time dimension."""
    ds1 = _make_spatial_ds("2026-03-01 00:00", n_times=3, offset=10.0)
    ds2 = _make_spatial_ds("2026-03-01 03:00", n_times=3, offset=20.0)

    store1_path = tmp_path / "store1.zarr"
    store2_path = tmp_path / "store2.zarr"
    ds1.to_zarr(str(store1_path), consolidated=True)
    ds2.to_zarr(str(store2_path), consolidated=True)

    out_merged = tmp_path / "merged_output"
    ok = merge_zarr([store1_path, store2_path], output_dir=out_merged)
    assert ok is True

    # Open merged store and verify total timesteps
    merged_store = MeteoZarr(out_merged)
    assert len(merged_store.groups) > 0
    merged_ds = next(iter(merged_store.groups.values()))
    assert len(merged_ds.time) == 6
    assert str(merged_ds.time.values[0]).startswith("2026-03-01T00")
    assert str(merged_ds.time.values[-1]).startswith("2026-03-01T05")


def test_merge_multi_group_run_directories(tmp_path):
    """Merging two multi-group run directories should merge each group independently."""
    # Run 1
    run1_dir = tmp_path / "run_2026030100"
    run1_dir.mkdir()
    ds1_surface = _make_spatial_ds("2026-03-01 00:00", n_times=2)
    ds1_surface.to_zarr(str(run1_dir / "surface.zarr"), consolidated=True)
    
    # Run 2
    run2_dir = tmp_path / "run_2026030102"
    run2_dir.mkdir()
    ds2_surface = _make_spatial_ds("2026-03-01 02:00", n_times=2)
    ds2_surface.to_zarr(str(run2_dir / "surface.zarr"), consolidated=True)

    out_merged = tmp_path / "run_merged"
    merger = ZarrMerger()
    ok = merger.merge([run1_dir, run2_dir], output_dir=out_merged)
    assert ok is True

    assert (out_merged / "surface.zarr").exists()
    merged_store = MeteoZarr(out_merged)
    assert "surface" in merged_store.groups
    assert len(merged_store.groups["surface"].time) == 4


def test_merge_overlapping_duplicate_timestamps(tmp_path):
    """Overlapping identical timestamps should be sorted and deduplicated cleanly."""
    ds1 = _make_spatial_ds("2026-03-01 00:00", n_times=3) # 00, 01, 02
    ds2 = _make_spatial_ds("2026-03-01 01:00", n_times=3) # 01, 02, 03 (overlaps 01, 02)

    store1_path = tmp_path / "store1.zarr"
    store2_path = tmp_path / "store2.zarr"
    ds1.to_zarr(str(store1_path), consolidated=True)
    ds2.to_zarr(str(store2_path), consolidated=True)

    out_merged = tmp_path / "merged_dedup"
    ok = merge_zarr([store1_path, store2_path], output_dir=out_merged)
    assert ok is True

    merged_store = MeteoZarr(out_merged)
    merged_ds = next(iter(merged_store.groups.values()))
    # Total unique times: 00, 01, 02, 03 -> 4
    assert len(merged_ds.time) == 4


def test_merge_incompatible_geometry_fails(tmp_path):
    """Merging stores with different spatial resolution/dimensions must fail validation."""
    ds1 = _make_spatial_ds("2026-03-01 00:00", ny=32, nx=40)
    ds2 = _make_spatial_ds("2026-03-01 03:00", ny=64, nx=80) # Incompatible grid size!

    store1_path = tmp_path / "store1.zarr"
    store2_path = tmp_path / "store2.zarr"
    ds1.to_zarr(str(store1_path), consolidated=True)
    ds2.to_zarr(str(store2_path), consolidated=True)

    out_merged = tmp_path / "merged_fail"
    merger = ZarrMerger()
    ok = merger.merge([store1_path, store2_path], output_dir=out_merged)
    assert ok is False


def test_merge_cli_execution(tmp_path):
    """Test invoking merge via CLI interface."""
    import subprocess
    import sys

    ds1 = _make_spatial_ds("2026-03-01 00:00", n_times=2)
    ds2 = _make_spatial_ds("2026-03-01 02:00", n_times=2)

    s1 = tmp_path / "s1.zarr"
    s2 = tmp_path / "s2.zarr"
    ds1.to_zarr(str(s1), consolidated=True)
    ds2.to_zarr(str(s2), consolidated=True)

    out_dir = tmp_path / "cli_merged"

    cmd = [
        sys.executable, "-m", "meteo2zarr.cli",
        "merge", str(s1), str(s2),
        "--output", str(out_dir),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0
    assert "SUCCESS: Merged Zarr dataset generated" in res.stdout
    assert (out_dir / "s1.zarr").exists() or len(list(out_dir.glob("*.zarr"))) > 0
