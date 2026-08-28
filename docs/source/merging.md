# Multi-Zarr Merging Guide

The `merge` command aggregates multiple Zarr stores with matching spatial geometries into a single consolidated Zarr store concatenated along the `time` dimension.

## Key Features

- **Geometry Validation**: Verifies that spatial grid sizes, dimensions, and coordinate arrays match across all input stores.
- **Chronological Sorting**: Automatically orders time steps across all input datasets.
- **Duplicate Deduplication**: Detects overlapping identical timestamps and keeps the latest or unique record.
- **Multi-Group Merging**: Supports merging either standalone `.zarr` stores or full run directories containing multiple partitioned groups (`surface.zarr`, `model_levels.zarr`, etc.).

## CLI Usage

### Merging Multiple Run Directories

```bash
meteo2zarr merge \
  /data/zarr/arome_2026010100 \
  /data/zarr/arome_2026010200 \
  /data/zarr/arome_2026010300 \
  --output /data/zarr/arome_january_aggregated
```

### Merging Specific Group Stores

```bash
meteo2zarr merge \
  /data/zarr/run1/surface.zarr \
  /data/zarr/run2/surface.zarr \
  --output /data/zarr/merged_surface.zarr
```

## Python API

```python
from meteo2zarr import ZarrMerger

inputs = [
    "/data/zarr/arome_2026010100",
    "/data/zarr/arome_2026010200",
]
output = "/data/zarr/arome_combined"

merger = ZarrMerger(inputs, output)
merged_path = merger.merge()
print(f"Merged store generated at: {merged_path}")
```
