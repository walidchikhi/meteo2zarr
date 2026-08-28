# Inspection and Quality Control

`meteo2zarr` provides tools to inspect dataset contents, verify dimensions, and execute physical quality checks.

## Dataset Inspection (`what`)

The `what` command prints a structured summary of a single Zarr store or a multi-group forecast run directory.

### CLI Usage

```bash
# Inspect a multi-group directory or single store
meteo2zarr what /path/to/zarr_stores/arome_2026010100

# Inspect a specific group
meteo2zarr what /path/to/zarr_stores/arome_2026010100/surface.zarr

# Display spatial grid coordinates
meteo2zarr what /path/to/zarr_stores/arome_2026010100 -d grid

# Display chunking configuration
meteo2zarr what /path/to/zarr_stores/arome_2026010100 -d chunks
```

### Python API

```python
from meteo2zarr import MeteoZarr

store = MeteoZarr("/path/to/zarr_stores/arome_2026010100")

# Print to stdout
store.what()

# Export summary string
summary = store.what(stdout=False)
print(summary)
```

## Quality Control Checks (`qc`)

The `qc` command evaluates the physical validity of the converted data against configured bounds.

### Checks Performed

- **NaN Ratio**: Flags variables where missing values exceed the warning threshold (default: 5%).
- **Physical Min/Max Bounds**: Verifies values against meteorological limits defined in `quality_checks_bounds.json` (e.g. Temperature between -90°C and +60°C, Wind Speed between 0 and 150 m/s, Pressure between 300 and 1100 hPa).
- **Constant Field Detection**: Flags fields with zero standard deviation (e.g. accidentally filled with zeros).
- **Fill Value Leaks**: Detects raw numerical fill values (e.g. `9999.0`, `-999.0`, `1e20`).

### CLI Usage

```bash
# Run QC on all groups in a run directory
meteo2zarr qc /path/to/zarr_stores/arome_2026010100

# Run QC with strict exit code (exits with code 1 on failure)
meteo2zarr qc /path/to/zarr_stores/arome_2026010100 --strict

# Custom missing-value threshold (e.g. 1%)
meteo2zarr qc /path/to/zarr_stores/arome_2026010100 --nan-threshold 0.01
```

### Python API

```python
from meteo2zarr import MeteoZarr

store = MeteoZarr("/path/to/zarr_stores/arome_2026010100")

# Run QC report
passed = store.qc(group="surface", print_report=True)
if not passed:
    print("Quality control failed.")
```
