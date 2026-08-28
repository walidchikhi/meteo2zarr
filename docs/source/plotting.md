# Plotting and Cartography Guide

`meteo2zarr` includes a plotting engine supporting 1D and 2D curvilinear grids, Cartopy projections, automatic wind barbs/vectors overlays, and export to PNG and PDF.

## CLI Usage

```bash
meteo2zarr plot [OPTIONS] <STORE_PATH>
```

### Options Reference

| Option | Shorthand | Type | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `-f` | `--field` | String | None | Variable name to plot (e.g. `2t`, `ws10`, `ts`, `vertic_diver_s022`). |
| `--wu` | | String | None | U-wind component variable name for vector plots. |
| `--wv` | | String | None | V-wind component variable name for vector plots. |
| `-t` | `--timestep` | Integer | `0` | Forecast timestep index to plot. |
| `-g` | `--group` | String | None | Explicit group name (e.g. `surface`, `model_levels`). |
| `-m` | `--method` | String | `pcolormesh` | Plot rendering method: `pcolormesh`, `contourf`, `contour`. |
| `-c` | `--cmap` | String | `Spectral_r` | Matplotlib colormap palette name. |
| `--vector-method`| | String | `barbs` | Vector visualization method: `barbs`, `quiver`, `streamplot`. |
| `--subsampling` | | Integer | `15` | Spatial subsampling step for wind barbs/vectors. |
| `--zoom` | | String | None | Spatial bounding box: `lonmin=X,lonmax=Y,latmin=A,latmax=B`. |
| `--title` | | String | None | Custom plot title. |
| `-o` | `--output` | Path | None | Save figure to PNG or PDF file. |

## Examples

### Plotting Surface Temperature

```bash
meteo2zarr plot -f 2t /path/to/zarr_stores/arome_2026010100 \
  -c coolwarm \
  -m contourf \
  -o temperature_map.png
```

### Plotting Wind Speed with Automatic Wind Barbs Overlay

When plotting wind fields (such as `ws10`, `wdir10`, `10u`, `10v`), `meteo2zarr` automatically detects the orthogonal components and overlays wind barbs:

```bash
meteo2zarr plot -f ws10 /path/to/zarr_stores/arome_2026010100 \
  --vector-method barbs \
  --subsampling 20 \
  -o wind_barbs_map.pdf
```

### Plotting Model Level Fields

```bash
meteo2zarr plot -f vertic_diver_s022 /path/to/zarr_stores/arome_2026010100 \
  -c viridis \
  -o model_level_22.png
```

### Spatial Zooming

```bash
meteo2zarr plot -f 2t /path/to/zarr_stores/arome_2026010100 \
  --zoom "lonmin=2.0,lonmax=10.0,latmin=34.0,latmax=38.0" \
  -o zoomed_map.png
```

## Python API

```python
from meteo2zarr import MeteoZarr

store = MeteoZarr("/path/to/zarr_stores/arome_2026010100")

# Render scalar map with custom colormap
fig, ax = store.plot(
    field="2t",
    timestep=0,
    colormap="Spectral_r",
    plot_method="contourf",
    savefig="output_map.png",
    dpi=150,
)

# Render wind vector plot with barbs
fig, ax = store.plot(
    wu="10u",
    wv="10v",
    timestep=0,
    vector_plot_method="barbs",
    savefig="wind_vectors.pdf",
    dpi=200,
)
```
