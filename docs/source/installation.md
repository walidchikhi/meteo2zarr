# Installation

`meteo2zarr` supports Python 3.10 and later on Linux and macOS environments.

## Base Installation

To install the core package:

```bash
pip install meteo2zarr
```

## Optional Installation Extras

`meteo2zarr` provides modular installation profiles to keep the core package lightweight:

### Web Explorer Extra

Includes dependencies required for the interactive visual web interface:

```bash
pip install "meteo2zarr[web]"
```

### Full Installation

Includes all core, web explorer, and multiscale pyramid features:

```bash
pip install "meteo2zarr[full]"
```

### Development & Testing

Includes test harnesses, coverage tools, and Sphinx documentation builders:

```bash
pip install "meteo2zarr[dev]"
```

## Development from Source

To install from source in editable mode:

```bash
git clone https://github.com/walidchikhi/meteo2zarr.git
cd meteo2zarr/meteo2zarr_pkg
pip install -e ".[full,dev]"
```

## System Requirements

- **ecCodes**: Required for GRIB decoding (`libeccodes-dev` or conda `eccodes`).
- **EPyGrAM**: Required for FA/LFA meteorological format decoding.
- **Cartopy**: Required for map projections and GIS coastlines/borders.
