# Quickstart Guide

This guide covers the core workflow of `meteo2zarr`: converting NWP files, inspecting store metadata, running quality control, plotting maps, and launching the interactive web explorer.

## 1. Convert NWP Model Outputs to Zarr

Convert an entire directory of FA or GRIB files into partitioned Zarr stores:

```bash
meteo2zarr convert \
  --model arome \
  --run 2026010100 \
  --input /path/to/raw/files \
  --output /path/to/zarr_stores
```

You can also convert a single model file directly:

```bash
meteo2zarr convert \
  --model arome \
  --run 2026010100 \
  --file /path/to/raw/files/ICMSHAL03+0020 \
  --output /path/to/zarr_stores
```

## 2. Inspect the Zarr Store

Display the dataset structure, spatial grid dimensions, coordinates, timesteps, and variable inventory:

```bash
meteo2zarr what /path/to/zarr_stores/arome_2026010100
```

## 3. Run Quality Control Checks

Validate physical bounds, detect NaN leaks, and check for constant zero fields:

```bash
meteo2zarr qc /path/to/zarr_stores/arome_2026010100
```

## 4. Plot Meteorological Fields

Generate a map of a specific variable (e.g., surface temperature `2t` or 10m wind `ws10`):

```bash
# Plot surface temperature
meteo2zarr plot -f 2t /path/to/zarr_stores/arome_2026010100 --output temp_map.png

# Plot wind speed with automatic wind barbs overlay
meteo2zarr plot -f ws10 /path/to/zarr_stores/arome_2026010100 --output wind_map.pdf
```

## 5. Launch the Visual Web Explorer

Start the web server to explore groups, parameters, and time steps in your browser:

```bash
meteo2zarr explore /path/to/zarr_stores/arome_2026010100 --host 0.0.0.0 --port 8080
```

Access the interface at `http://<your-ip>:8080`.
