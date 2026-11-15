"""Tests for geometry, bounding box parsing, and spatial subdomain cropping."""

import pytest
import numpy as np
import xarray as xr
from meteo2zarr.core.geometry import parse_bounding_box, crop_spatial_subdomain


def test_parse_bounding_box_formats():
    # Positional string
    bbox1 = parse_bounding_box("30,45,-5,10")
    assert bbox1 == (30.0, 45.0, -5.0, 10.0)

    # Inverted order auto-fixed
    bbox2 = parse_bounding_box("45,30,10,-5")
    assert bbox2 == (30.0, 45.0, -5.0, 10.0)

    # Key-value string
    bbox3 = parse_bounding_box("latmin=30, latmax=45, lonmin=-5, lonmax=10")
    assert bbox3 == (30.0, 45.0, -5.0, 10.0)

    # Compass directions
    bbox4 = parse_bounding_box("south=30, north=45, west=-5, east=10")
    assert bbox4 == (30.0, 45.0, -5.0, 10.0)

    # Sequence
    bbox5 = parse_bounding_box([30, 45, -5, 10])
    assert bbox5 == (30.0, 45.0, -5.0, 10.0)

    # None
    assert parse_bounding_box(None) is None


def test_parse_bounding_box_invalid():
    with pytest.raises(ValueError):
        parse_bounding_box("invalid_bbox")

    with pytest.raises(ValueError):
        parse_bounding_box("10,20,30")


def test_crop_1d_descending_latitude():
    """Test cropping when latitudes are in descending order (e.g. ECMWF global GRIB: 90 -> -90)."""
    lat = np.linspace(90, -90, 181)
    lon = np.linspace(-180, 180, 361)
    ds = xr.Dataset(
        {"t2": (("time", "latitude", "longitude"), np.ones((1, len(lat), len(lon))))},
        coords={"time": [0], "latitude": lat, "longitude": lon},
    )

    cropped = crop_spatial_subdomain(ds, (30.0, 45.0, -5.0, 10.0))
    assert float(cropped.latitude.min()) >= 30.0
    assert float(cropped.latitude.max()) <= 45.0
    assert float(cropped.longitude.min()) >= -5.0
    assert float(cropped.longitude.max()) <= 10.0
    assert cropped.t2.shape == (1, 16, 16)


def test_crop_1d_ascending_latitude():
    """Test cropping when latitudes are ascending (e.g. AROME FA)."""
    lat = np.linspace(20, 50, 301)
    lon = np.linspace(-10, 20, 301)
    ds = xr.Dataset(
        {"t2": (("time", "latitude", "longitude"), np.ones((1, len(lat), len(lon))))},
        coords={"time": [0], "latitude": lat, "longitude": lon},
    )

    cropped = crop_spatial_subdomain(ds, (30.0, 40.0, 0.0, 10.0))
    assert float(cropped.latitude.min()) >= 30.0
    assert float(cropped.latitude.max()) <= 40.0
    assert float(cropped.longitude.min()) >= 0.0
    assert float(cropped.longitude.max()) <= 10.0


def test_crop_2d_curvilinear_grid():
    """Test cropping on 2D projected curvilinear grid."""
    y = np.arange(50)
    x = np.arange(50)
    lats_2d, lons_2d = np.broadcast_arrays(30 + y[:, None] * 0.2, -10 + x[None, :] * 0.3)
    ds = xr.Dataset(
        {"t2": (("time", "y", "x"), np.zeros((1, 50, 50)))},
        coords={"time": [0], "latitude": (("y", "x"), lats_2d), "longitude": (("y", "x"), lons_2d)},
    )

    cropped = crop_spatial_subdomain(ds, (32.0, 38.0, -5.0, 2.0))
    assert cropped.t2.shape[1] < 50
    assert cropped.t2.shape[2] < 50
    assert float(cropped.latitude.min()) >= 30.0
    assert float(cropped.latitude.max()) <= 40.0


def test_crop_no_overlap_error():
    lat = np.linspace(10, 20, 50)
    lon = np.linspace(0, 10, 50)
    ds = xr.Dataset(
        {"t2": (("time", "latitude", "longitude"), np.ones((1, len(lat), len(lon))))},
        coords={"time": [0], "latitude": lat, "longitude": lon},
    )

    with pytest.raises(ValueError, match="no overlap"):
        crop_spatial_subdomain(ds, (40.0, 50.0, 0.0, 10.0))
