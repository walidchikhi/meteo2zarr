"""meteo2zarr: High-performance NWP to Cloud-Native Zarr conversion and analysis."""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from meteo2zarr.config import ConfigLoader
from meteo2zarr.core.converter import NWPConverter
from meteo2zarr.core.merger import IncompatibleGeometryError, ZarrMerger, merge_zarr
from meteo2zarr.core.store import MeteoZarr, open, open_zarr

try:
    __version__ = version("meteo2zarr")
except PackageNotFoundError:
    # Fallback to local root VERSION file during development/uninstalled run
    _v_path = Path(__file__).resolve().parents[2] / "VERSION"
    __version__ = _v_path.read_text().strip() if _v_path.exists() else "0.0.0"

__all__ = ["NWPConverter", "ZarrMerger", "merge_zarr", "IncompatibleGeometryError", "MeteoZarr", "open", "open_zarr", "ConfigLoader", "__version__"]
