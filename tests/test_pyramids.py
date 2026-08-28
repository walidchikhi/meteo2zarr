"""Tests for multiscale pyramid generation."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr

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
# Full write tests
# ---------------------------------------------------------------------------

def test_pyramids_not_written_when_disabled(tmp_path):
    """Default (use_pyramids=False): no pyramids directory is created."""
    ds = _make_spatial_ds(ny=128, nx=160)
    writer = ZarrWriter(use_pyramids=False)
    writer._write_group("surface", ds, tmp_path)

    assert (tmp_path / "surface.zarr").exists(), "Full-res Zarr not written"
    assert not (tmp_path / "surface_pyramids.zarr").exists(), "Pyramid should NOT exist"


def test_pyramids_written_to_disk(tmp_path):
    """use_pyramids=True: a *_pyramids.zarr directory must be created."""
    pytest.importorskip("ndpyramid")

    ds = _make_spatial_ds(ny=128, nx=160)
    writer = ZarrWriter(use_pyramids=True, pyramid_min_size=64)
    writer._write_group("surface", ds, tmp_path)

    assert (tmp_path / "surface.zarr").exists(), "Full-res Zarr not written"
    assert (tmp_path / "surface_pyramids.zarr").exists(), "Pyramid Zarr not written"


def test_pyramids_have_correct_level_keys(tmp_path):
    """Pyramid store must contain expected sub-group keys ('0', '1', ...)."""
    pytest.importorskip("ndpyramid")
    import zarr

    ds = _make_spatial_ds(ny=128, nx=160)
    writer = ZarrWriter(use_pyramids=True, pyramid_min_size=64)
    writer._write_group("surface", ds, tmp_path)

    pyr = zarr.open(str(tmp_path / "surface_pyramids.zarr"), "r")
    # 128//2=64>=64, 128//4=32<64 -> one level, key '0'
    assert "0" in pyr, f"Expected level '0', got: {list(pyr.keys())}"


def test_pyramids_skipped_for_small_grid(tmp_path):
    """Grid smaller than 2*min_tile_size should not produce any pyramid."""
    pytest.importorskip("ndpyramid")

    ds = _make_spatial_ds(ny=60, nx=60)  # 60 < 64*2 = 128 -> skip
    writer = ZarrWriter(use_pyramids=True, pyramid_min_size=64)
    writer._write_group("surface", ds, tmp_path)

    assert not (tmp_path / "surface_pyramids.zarr").exists(), "Pyramid should be skipped"
