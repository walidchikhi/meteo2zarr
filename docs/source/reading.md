# Reading and Accessing Zarr Stores

`meteo2zarr` provides the `MeteoZarr` interface to access datasets with automatic group resolution, time slicing, and metadata extraction.

## Initializing MeteoZarr

```python
from meteo2zarr import MeteoZarr

# Open a multi-group run directory or a single Zarr store
store = MeteoZarr("/path/to/zarr_stores/arome_2026010100")
```

## Listing Available Fields

```python
# List all variables across all groups
all_vars = store.listfields()
print("Variables in store:", all_vars)

# List variables in a specific group
surface_vars = store.listfields(group="surface")
print("Surface variables:", surface_vars)
```

## Extracting DataArrays (`readfield`)

The `readfield` method extracts an `xarray.DataArray` by shortname or original FA/GRIB identifier:

```python
# Read 2m temperature at timestep 0
t2m = store.readfield("2t", timestep=0)
print("Temperature shape:", t2m.shape)
print("Temperature units:", t2m.attrs.get("units"))

# Read wind components
u10 = store.readfield("10u", timestep=0)
v10 = store.readfield("10v", timestep=0)

# Read model level field with height metadata
t_model = store.readfield("t_s045", timestep=0)
print("Model level index:", t_model.attrs.get("level_index"))
print("Height above ground:", t_model.attrs.get("height_above_ground"), "m")
```

## Direct Access with Xarray

Since all groups conform to standard Zarr conventions, you can open any group directly with `xarray`:

```python
import xarray as xr

# Open surface store directly
ds_surface = xr.open_zarr("/path/to/zarr_stores/arome_2026010100/surface.zarr", consolidated=True)
print(ds_surface)

# Open model levels store
ds_model = xr.open_zarr("/path/to/zarr_stores/arome_2026010100/model_levels.zarr", consolidated=True)
print(ds_model)
```
