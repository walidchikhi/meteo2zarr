# Interactive Web Explorer

`meteo2zarr` provides a web-based visual explorer to inspect, navigate, and visualize Zarr stores over HTTP (`ip:port`).

## Key Features

- **Multi-Group and Parameter Browsing**: Switch between Zarr groups (`surface.zarr`, `model_levels.zarr`, `daily.zarr`, etc.) and search parameters with instant filtering.
- **Matplotlib Colormap Selector**: Dynamically apply any Matplotlib colormap (`Spectral_r`, `turbo`, `viridis`, `coolwarm`, `plasma`, `Blues`, `YlOrRd`, etc.).
- **Interactive Timeline Slider**: Scrub through forecast lead times with step buttons (⏮ / ⏭) and automated playback animation (▶ / ⏸).
- **Wind Barbs and Vector Overlay**: Toggle meteorological wind barbs, quivers, or streamlines on top of wind speed and direction fields.
- **Publication Export**: Download high-resolution PNG or vector PDF figures with one click.
- **Store Summary Tab (`what`)**: View and copy the complete structural and dimensional dataset inspection report.
- **Remote Access**: Binds to `0.0.0.0:8080` (customizable) for local and remote network access.

## CLI Usage

```bash
# Start explorer on default port 8080
meteo2zarr explore /path/to/zarr_stores/arome_2026010100

# Custom host and port for remote LAN access
meteo2zarr explore /path/to/zarr_stores/arome_2026010100 --host 0.0.0.0 --port 8085

# Automatically launch the default web browser
meteo2zarr explore /path/to/zarr_stores/arome_2026010100 --open-browser
```

## Python API

```python
from meteo2zarr.web import launch_explorer

launch_explorer(
    store_path="/path/to/zarr_stores/arome_2026010100",
    host="0.0.0.0",
    port=8080,
    open_browser=True,
)
```

## REST API Endpoints

The web server exposes REST endpoints that can be integrated into external dashboards:

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/` | `GET` | Single-page web explorer application. |
| `/api/info` | `GET` | Returns store metadata, groups, parameters, and timesteps. |
| `/api/colormaps` | `GET` | Returns the list of available Matplotlib colormaps. |
| `/api/what` | `GET` | Returns the complete structured text summary of the store. |
| `/api/render` | `GET` | Generates and returns rendered map image (`format=png` or `format=pdf`). |
