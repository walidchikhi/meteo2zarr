"""Geometry, bounding box parsing, and spatial subdomain cropping utilities."""

import logging
import re
from typing import Optional, Tuple, Union
import numpy as np
import xarray as xr

logger = logging.getLogger("meteo2zarr.core.geometry")

BBoxType = Tuple[float, float, float, float]


def parse_bounding_box(val: Optional[Union[str, BBoxType, list]]) -> Optional[BBoxType]:
    """Parse a spatial bounding box into a (lat_min, lat_max, lon_min, lon_max) tuple.

    Accepted formats:
    - Key-value string: 'latmin=30, latmax=45, lonmin=-5, lonmax=10'
    - Positional comma/space string: '30,45,-5,10' or '30 45 -5 10'
    - Tuple or list of 4 floats: [30.0, 45.0, -5.0, 10.0]
    """
    if val is None:
        return None

    if isinstance(val, (tuple, list)):
        if len(val) != 4:
            raise ValueError(f"Bounding box sequence must have 4 elements, got {len(val)}: {val}")
        lat_min, lat_max, lon_min, lon_max = [float(x) for x in val]
        if lat_min > lat_max:
            lat_min, lat_max = lat_max, lat_min
        if lon_min > lon_max:
            lon_min, lon_max = lon_max, lon_min
        return lat_min, lat_max, lon_min, lon_max

    val_str = str(val).strip()

    # 1. Key-value style: 'latmin=30, latmax=45, lonmin=-5, lonmax=10'
    m = re.findall(r"([a-zA-Z_]+)\s*=\s*([-+]?\d*\.?\d+)", val_str)
    if m:
        d = {k.lower(): float(v) for k, v in m}
        lat_min = d.get("latmin", d.get("min_lat", d.get("lat_min", d.get("south"))))
        lat_max = d.get("latmax", d.get("max_lat", d.get("lat_max", d.get("north"))))
        lon_min = d.get("lonmin", d.get("min_lon", d.get("lon_min", d.get("west"))))
        lon_max = d.get("lonmax", d.get("max_lon", d.get("lon_max", d.get("east"))))
        if None not in (lat_min, lat_max, lon_min, lon_max):
            if lat_min > lat_max:
                lat_min, lat_max = lat_max, lat_min
            if lon_min > lon_max:
                lon_min, lon_max = lon_max, lon_min
            return float(lat_min), float(lat_max), float(lon_min), float(lon_max)

    # 2. Positional 4 numbers: 'latmin,latmax,lonmin,lonmax'
    parts = re.split(r"[,;\s]+", val_str.strip("[]()"))
    parts = [p.strip() for p in parts if p.strip()]
    if len(parts) == 4:
        try:
            nums = [float(p) for p in parts]
            lat_min, lat_max, lon_min, lon_max = nums
            if lat_min > lat_max:
                lat_min, lat_max = lat_max, lat_min
            if lon_min > lon_max:
                lon_min, lon_max = lon_max, lon_min
            return lat_min, lat_max, lon_min, lon_max
        except ValueError:
            pass

    raise ValueError(
        f"Invalid bounding box format: '{val}'. Expected 'latmin,latmax,lonmin,lonmax' "
        "or 'latmin=30, latmax=45, lonmin=-5, lonmax=10'"
    )


def crop_spatial_subdomain(
    ds: xr.Dataset,
    bbox: BBoxType,
) -> xr.Dataset:
    """Crop an xarray Dataset to a spatial bounding box (lat_min, lat_max, lon_min, lon_max).

    Supports:
    1) 1D regular coordinates ('latitude', 'longitude'), ascending or descending order.
    2) 2D curvilinear coordinates (e.g. Lambert projection with 'y', 'x' dims and 2D lat/lon).
    """
    lat_min, lat_max, lon_min, lon_max = bbox

    # 1. 1D regular coordinates
    if "latitude" in ds.coords and "longitude" in ds.coords:
        if ds.latitude.ndim == 1 and ds.longitude.ndim == 1:
            lat_vals = ds.latitude.values
            lon_vals = ds.longitude.values

            lat_mask = (lat_vals >= lat_min) & (lat_vals <= lat_max)

            # Handle lon in [0, 360] vs [-180, 180]
            if lon_vals.min() >= 0 and lon_min < 0:
                norm_min = lon_min % 360
                norm_max = lon_max % 360
                if norm_min > norm_max:
                    lon_mask = (lon_vals >= norm_min) | (lon_vals <= norm_max)
                else:
                    lon_mask = (lon_vals >= norm_min) & (lon_vals <= norm_max)
            else:
                lon_mask = (lon_vals >= lon_min) & (lon_vals <= lon_max)

            lat_indices = np.where(lat_mask)[0]
            lon_indices = np.where(lon_mask)[0]

            if len(lat_indices) == 0:
                raise ValueError(
                    f"Cropping latitude range [{lat_min}, {lat_max}] has no overlap with data range "
                    f"[{float(lat_vals.min()):.2f}, {float(lat_vals.max()):.2f}]"
                )
            if len(lon_indices) == 0:
                raise ValueError(
                    f"Cropping longitude range [{lon_min}, {lon_max}] has no overlap with data range "
                    f"[{float(lon_vals.min()):.2f}, {float(lon_vals.max()):.2f}]"
                )

            # Preserve slice object if contiguous for optimal chunking and Dask efficiency
            lat_slice = slice(int(lat_indices.min()), int(lat_indices.max()) + 1) if np.all(np.diff(lat_indices) == 1) else lat_indices
            lon_slice = slice(int(lon_indices.min()), int(lon_indices.max()) + 1) if np.all(np.diff(lon_indices) == 1) else lon_indices

            return ds.isel(latitude=lat_slice, longitude=lon_slice)

        elif ds.latitude.ndim == 2 and ds.longitude.ndim == 2:
            lat_vals = ds.latitude.values
            lon_vals = ds.longitude.values

            mask = (
                (lat_vals >= lat_min) & (lat_vals <= lat_max) &
                (lon_vals >= lon_min) & (lon_vals <= lon_max)
            )

            lat_dims = ds.latitude.dims
            y_dim, x_dim = lat_dims[0], lat_dims[1]

            y_any = mask.any(axis=1)
            x_any = mask.any(axis=0)

            if not y_any.any() or not x_any.any():
                raise ValueError(
                    f"Cropping bbox [{lat_min}, {lat_max}, {lon_min}, {lon_max}] has no overlap with 2D grid"
                )

            y_indices = np.where(y_any)[0]
            x_indices = np.where(x_any)[0]

            y_slice = slice(int(y_indices.min()), int(y_indices.max()) + 1)
            x_slice = slice(int(x_indices.min()), int(x_indices.max()) + 1)

            return ds.isel({y_dim: y_slice, x_dim: x_slice})

    return ds
