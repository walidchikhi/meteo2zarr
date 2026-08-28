# NWP Conversion Guide

`meteo2zarr` converts raw Numerical Weather Prediction files into multidimensional, partitioned Zarr stores optimized for high-performance reading and cloud streaming.

## Command Line Usage

```bash
meteo2zarr convert [OPTIONS]
```

### Options Reference

| Option | Shorthand | Type | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `--model` | `-m` | String | *Required* | Model name (e.g. `arome`, `aladin`, `arpege`, `ecmwf`). |
| `--run` | `-r` | String | *Required* | Forecast run date (`YYYYMMDDHH`). |
| `--input` | `-i` | Path | None | Input directory containing forecast files (or single file). |
| `--file` | `-f` | Path | None | Explicit single file conversion. |
| `--output` | `-o` | Path | `.` | Target output directory for Zarr stores. |
| `--format` | | String | `auto` | Force format: `auto`, `fa`, `grib1`, `grib2`. |
| `--dry-run` | | Flag | `False` | Preview ingested variables, groups, and timeline without writing to disk. |
| `--qc` | | Flag | `False` | Execute automated quality control checks during conversion. |
| `--pyramids` | | Flag | `False` | Generate multiscale pyramids embedded inside stores. |
| `--pyramid-min-size` | | Integer | `64` | Minimum spatial dimension to stop pyramid downsampling. |
| `--threads` | `-t` | Integer | `16` | Number of parallel worker processes. |

## Single File vs. Directory Conversion

### Converting a Full Forecast Run Directory

Ingests all timesteps in parallel, stitches them along the `time` dimension, and computes sliding-window precipitation accumulations (e.g. `RR3h`, `RR6h`, `RR12h`, `RR24h`):

```bash
meteo2zarr convert \
  --model arome \
  --run 2026010100 \
  --input /data/arome/forecasts/2026010100 \
  --output /data/zarr_stores
```

### Converting a Single File

Converts an individual timestep file without requiring an entire folder:

```bash
meteo2zarr convert \
  --model arome \
  --run 2026010100 \
  --file /data/arome/ICMSHAL03+0020 \
  --output /data/zarr_stores
```

## Supported Grids and Geometries

### Regular 1D Lon/Lat Grids
Datasets on regular rectangular latitude/longitude grids are stored with 1D coordinate vectors `latitude(latitude)` and `longitude(longitude)`.

### 2D Curvilinear / Lambert Conformal Conic Grids
Limited Area Models (such as AROME and ALADIN) defined on Lambert conformal conic or rotated grids are automatically detected. They are preserved with 2D coordinate matrices `latitude(y, x)` and `longitude(y, x)` along spatial dimensions `y` and `x`.

### Spectral Fields Transformation
Spectral fields in FA files (e.g. vorticity, divergence, temperature on hybrid levels) are automatically transformed to physical grid points via spherical/Fourier transforms (`sp2gp`) prior to extraction.

### Physical Domain Subzone Filtering (C + I Zone)
In Limited Area Models (LAM), the domain consists of:
- **C zone**: Central physical computation domain.
- **I zone**: Intermediate relaxation / coupling zone.
- **E zone**: Extension zone used only for bi-periodicization in spectral transforms.

`meteo2zarr` automatically filters out the fictitious extension zone `E` and stores only the physical domain **C + I** (`subzone='CI'`).

## Store Partitioning and Groups

Converted variables are partitioned into dedicated Zarr stores according to [`zarr_groups.json`](configuration.md):

- **`surface.zarr`**: Surface parameters (2m temperature, 10m wind, pressure, humidity).
- **`model_levels.zarr`**: 3D fields defined on model vertical levels (`S*`).
- **`alt_pressure.zarr`**: Fields on isobaric pressure levels (`P*`).
- **`alt_pv.zarr`**: Fields on potential vorticity levels (`V*`).
- **`daily.zarr`**: Daily aggregated diagnostics (e.g. minimum and maximum temperatures).
- **`surface_3h.zarr`, `surface_6h.zarr`, `surface_12h.zarr`, `surface_24h.zarr`**: Sliding-window precipitation decumulations.

## Model Vertical Levels and Height Metadata

When model level fields (`S*`) are converted:
1. Level prefixes (e.g. `S022`, `S090`) are removed from variable names (e.g. `press_depart_s022`, `t_s090`).
2. Exact standard atmosphere heights in meters (SUSTA) are retrieved from `model_levels.json` and attached to each variable's metadata:
   - `level_index`: Integer level index (e.g. `90`, `89`, ..., `1`).
   - `height_above_ground`: Approximate height in meters (e.g. `5.0015` m for level 90).
   - `standard_atmosphere_height`: Standard atmosphere height in meters.
   - `height_units`: `"m"`.

## Multiscale Pyramids

When `--pyramids` is enabled, coarsened multiscale levels (`level_2`, `level_4`, etc.) are written as sub-groups within the **same** group Zarr store (e.g. `surface.zarr/level_2/`):

```bash
meteo2zarr convert \
  --model arome \
  --run 2026010100 \
  --input /data/arome/run \
  --output /data/zarr_stores \
  --pyramids \
  --pyramid-min-size 100
```

## Dry-Run Mode

Preview the variables that will be ingested, group assignments, timeline resolution, and derived calculations without writing any files to disk:

```bash
meteo2zarr convert \
  --model arome \
  --run 2026010100 \
  --file /data/arome/ICMSHAL03+0020 \
  --dry-run
```
