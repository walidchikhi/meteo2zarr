"""Tests for multiscale pyramid generation."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr
import zarr

from meteo2zarr.io.writer import ZarrWriter


def _make_spatial_ds(ny: int = 128, nx: int = 160, nt: int = 3) -> xr.Dataset:
    """Build a minimal spatial Dataset with time/lat/lon."""
    times = pd.date_range("2026-01-01", periods=nt, freq="1h")
    lat = np.linspace(40.0, 50.0, ny)
    lon = np.linspace(-5.0, 10.0, nx)
    data = np.random.rand(nt, ny, nx).astype("float32")
    return xr.Dataset(
        {"2t": (("time", "latitude", "longitude"), data)},
        coords={"time": times, "latitude": lat, "longitude": lon},
    )


# ---------------------------------------------------------------------------
# _compute_pyramid_factors (pure logic, no ndpyramid needed)
# ---------------------------------------------------------------------------

def test_factors_large_grid():
    writer = ZarrWriter(pyramid_min_size=64)
    # 512x512: 256>=64, 128>=64, 64>=64, 32<64 -> [2, 4, 8]
    assert writer._compute_pyramid_factors(512, 512) == [2, 4, 8]


def test_factors_small_grid():
    writer = ZarrWriter(pyramid_min_size=64)
    # 100x100: 100//2=50 < 64 -> no levels
    assert writer._compute_pyramid_factors(100, 100) == []


def test_factors_asymmetric_grid():
    writer = ZarrWriter(pyramid_min_size=64)
    # 300x512: limited by 300; 300//2=150, 300//4=75, 300//8=37<64 -> [2, 4]
    assert writer._compute_pyramid_factors(300, 512) == [2, 4]


def test_factors_custom_min_size():
    writer = ZarrWriter(pyramid_min_size=32)
    # 128x128: 64>=32, 32>=32, 16<32 -> [2, 4]
    assert writer._compute_pyramid_factors(128, 128) == [2, 4]


# ---------------------------------------------------------------------------
# Full write tests (subgroups inside the exact same zarr store)
# ---------------------------------------------------------------------------

def test_pyramids_written_inside_same_store(tmp_path):
    """use_pyramids=True: pyramid levels must appear as sub-groups inside surface.zarr."""
    pytest.importorskip("ndpyramid")

    ds = _make_spatial_ds(ny=128, nx=160)
    writer = ZarrWriter(use_pyramids=True, pyramid_min_size=64)
    writer._write_group("surface", ds, tmp_path)

    zarr_path = tmp_path / "surface.zarr"
    assert zarr_path.exists(), "Full-res Zarr not written"
    assert not (tmp_path / "surface_pyramids.zarr").exists(), "No separate pyramid file expected"

    z = zarr.open(str(zarr_path), "r")
    # 128//2=64>=64, 128//4=32<64 -> factor [2] -> sub-group 'level_2'
    assert "level_2" in z, f"Expected 'level_2' sub-group inside surface.zarr, got: {list(z.keys())}"


def test_pyramids_level_shape_is_coarser(tmp_path):
    """The pyramid sub-group must have smaller spatial dimensions than the full-res."""
    pytest.importorskip("ndpyramid")

    ds = _make_spatial_ds(ny=128, nx=160)
    writer = ZarrWriter(use_pyramids=True, pyramid_min_size=64)
    writer._write_group("surface", ds, tmp_path)

    z = zarr.open(str(tmp_path / "surface.zarr"), "r")
    full_shape = z["2t"].shape          # (time, lat, lon)
    coarse_shape = z["level_2"]["2t"].shape
    assert coarse_shape[-1] < full_shape[-1], "Coarser level must have smaller lon dimension"
    assert coarse_shape[-2] < full_shape[-2], "Coarser level must have smaller lat dimension"


def test_pyramids_not_written_when_disabled(tmp_path):
    """Default (use_pyramids=False): no pyramid sub-groups are added."""
    ds = _make_spatial_ds(ny=128, nx=160)
    writer = ZarrWriter(use_pyramids=False)
    writer._write_group("surface", ds, tmp_path)

    z = zarr.open(str(tmp_path / "surface.zarr"), "r")
    pyramid_keys = [k for k in z.keys() if k.startswith("level_")]
    assert len(pyramid_keys) == 0, f"No pyramid sub-groups expected, got: {pyramid_keys}"


def test_pyramids_skipped_for_small_grid(tmp_path):
    """Grid smaller than 2*min_tile_size: no pyramid sub-groups added."""
    pytest.importorskip("ndpyramid")

    ds = _make_spatial_ds(ny=60, nx=60)  # 60 < 64*2 -> skip
    writer = ZarrWriter(use_pyramids=True, pyramid_min_size=64)
    writer._write_group("surface", ds, tmp_path)

    z = zarr.open(str(tmp_path / "surface.zarr"), "r")
    pyramid_keys = [k for k in z.keys() if k.startswith("level_")]
    assert len(pyramid_keys) == 0, "Pyramid should be skipped for small grids"
