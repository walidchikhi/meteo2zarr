"""Quality Control (QC) validation for ingested NWP fields."""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import numpy as np
import xarray as xr

logger = logging.getLogger("meteo2zarr.processing.qc")

# Default config file location (same directory as the other JSON configs)
_DEFAULT_BOUNDS_FILE = Path(__file__).parent.parent / "config" / "quality_checks_bounds.json"

# ---------------------------------------------------------------------------
# Fallback hardcoded bounds (used when the JSON file is not found/readable)
# ---------------------------------------------------------------------------
_FALLBACK_PHYSICAL_BOUNDS: Dict[str, Tuple[float, float]] = {
    "2t":      (-100.0,  60.0),
    "ts":      (-100.0,  60.0),
    "ps":      (50_000.0, 110_000.0),
    "prmsl":   (85_000.0, 107_000.0),
    "tp":      (0.0, 1000.0),
    "tp_3h":   (0.0, 500.0),
    "tp_6h":   (0.0, 600.0),
    "tp_12h":  (0.0, 700.0),
    "tp_24h":  (0.0, 1000.0),
    "tsnowp":  (0.0, 500.0),
    "ws":      (0.0, 150.0),
    "ws10":    (0.0, 100.0),
    "gust_spd": (0.0, 200.0),
    "r2":      (0.0, 105.0),
    "totcc":   (0.0, 1.0),
    "hcc":     (0.0, 1.0),
    "mcc":     (0.0, 1.0),
    "lcc":     (0.0, 1.0),
    "wdir":    (0.0, 360.0),
    "wdir10":  (0.0, 360.0),
    "cape":    (0.0, 10_000.0),
    "iso_zero": (-500.0, 8_000.0),
}
_FALLBACK_FILL_SENTINELS: Set[float] = {9999.0, -9999.0, 1e20, -1e20, 999.0, -999.0}
_FALLBACK_FILL_TOLERANCE: float = 1e-3
_FALLBACK_NAN_WARN_THRESHOLD: float = 0.05


def _load_qc_config(bounds_file: Optional[Path] = None) -> Dict:
    """Load QC configuration from JSON file, returning defaults on failure."""
    path = bounds_file or _DEFAULT_BOUNDS_FILE
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            logger.debug("Loaded QC bounds from %s", path)
            return cfg
        except Exception as e:
            logger.warning("Could not parse %s: %s — using built-in defaults.", path.name, e)
    else:
        logger.debug("QC bounds file not found at %s — using built-in defaults.", path)
    return {}


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------
@dataclass
class QCFieldResult:
    """QC check result for a single variable."""
    variable: str
    status: str  # "PASS", "WARN", "FAIL"
    issues: List[str] = field(default_factory=list)
    stats: Dict[str, float] = field(default_factory=dict)


@dataclass
class QCReport:
    """Aggregated QC report for a full Dataset."""
    results: List[QCFieldResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(r.status != "FAIL" for r in self.results)

    @property
    def n_pass(self) -> int:
        return sum(1 for r in self.results if r.status == "PASS")

    @property
    def n_warn(self) -> int:
        return sum(1 for r in self.results if r.status == "WARN")

    @property
    def n_fail(self) -> int:
        return sum(1 for r in self.results if r.status == "FAIL")


# ---------------------------------------------------------------------------
# Validator
# ---------------------------------------------------------------------------
class QCValidator:
    """Runs quality control checks on an ingested xr.Dataset.

    Bounds and thresholds are loaded from
    ``src/meteo2zarr/config/quality_checks_bounds.json`` if it exists,
    otherwise built-in defaults are used.
    """

    def __init__(
        self,
        nan_warn_threshold: Optional[float] = None,
        bounds_file: Optional[Path] = None,
    ) -> None:
        cfg = _load_qc_config(bounds_file)

        # Physical bounds: JSON wins, then fallback
        raw_bounds = cfg.get("bounds", {})
        self.physical_bounds: Dict[str, Tuple[float, float]] = {
            k: (float(v[0]), float(v[1])) for k, v in raw_bounds.items()
        } if raw_bounds else _FALLBACK_PHYSICAL_BOUNDS

        # Fill sentinels
        sentinels = cfg.get("fill_sentinels", None)
        self.fill_sentinels: Set[float] = set(map(float, sentinels)) if sentinels else _FALLBACK_FILL_SENTINELS
        self.fill_tolerance: float = float(cfg.get("fill_tolerance", _FALLBACK_FILL_TOLERANCE))

        # NaN threshold: constructor arg > JSON file > fallback
        self.nan_warn_threshold: float = (
            nan_warn_threshold
            if nan_warn_threshold is not None
            else float(cfg.get("nan_warn_threshold", _FALLBACK_NAN_WARN_THRESHOLD))
        )

    def validate(self, ds: xr.Dataset) -> QCReport:
        """Run all QC checks on each variable in ds and return a QCReport."""
        report = QCReport()
        for var in ds.data_vars:
            result = self._check_variable(var, ds[var])
            report.results.append(result)
        return report

    def _check_variable(self, name: str, da: xr.DataArray) -> QCFieldResult:
        issues: List[str] = []
        status = "PASS"

        try:
            values = da.values.astype(np.float64)
        except Exception as e:
            return QCFieldResult(
                variable=name, status="WARN",
                issues=[f"Could not load data for QC: {e}"],
            )

        total = values.size
        if total == 0:
            return QCFieldResult(variable=name, status="WARN", issues=["Empty array (0 elements)."])

        nan_mask = np.isnan(values)
        n_nan = int(nan_mask.sum())
        nan_ratio = n_nan / total

        stats: Dict[str, float] = {"nan_ratio": round(nan_ratio, 4), "n_total": total}

        # Check: all NaN
        if nan_ratio == 1.0:
            issues.append("All values are NaN.")
            status = "FAIL"
        else:
            valid = values[~nan_mask]
            vmin, vmax = float(valid.min()), float(valid.max())
            vstd = float(valid.std())
            stats.update({"min": round(vmin, 4), "max": round(vmax, 4),
                          "mean": round(float(valid.mean()), 4), "std": round(vstd, 6)})

            # Check: high NaN ratio
            if nan_ratio > self.nan_warn_threshold:
                issues.append(f"High NaN ratio: {nan_ratio*100:.1f}% of values.")
                if status == "PASS":
                    status = "WARN"

            # Check: constant zero field
            if vstd == 0.0 and vmin == 0.0:
                issues.append("Field is constant zero (possible uninitialised or fill field).")
                if status == "PASS":
                    status = "WARN"

            # Check: fill/sentinel value leak
            for sentinel in self.fill_sentinels:
                n_sentinel = int(np.sum(np.abs(valid - sentinel) < self.fill_tolerance))
                if n_sentinel > 0:
                    issues.append(f"Possible fill-value leak: {n_sentinel} values approx {sentinel}.")
                    if status == "PASS":
                        status = "WARN"

            # Check: physical range
            shortname = da.attrs.get("shortname", name)
            bounds = self.physical_bounds.get(shortname) or self.physical_bounds.get(name)
            if bounds is not None:
                lo, hi = bounds
                n_out = int(np.sum((valid < lo) | (valid > hi)))
                if n_out > 0:
                    pct = 100.0 * n_out / len(valid)
                    issues.append(
                        f"Out-of-range values: {n_out} ({pct:.1f}%) outside [{lo}, {hi}]."
                    )
                    status = "FAIL" if pct > 1.0 else "WARN"

        return QCFieldResult(variable=name, status=status, issues=issues, stats=stats)

    @staticmethod
    def check_zarr_dimension_consistency(zarr_path: Path) -> List[str]:
        """Verify that all variables in a Zarr store have matching dimension lengths."""
        import zarr
        issues = []
        try:
            root = zarr.open_group(str(zarr_path), mode="r")
            if "time" in root:
                t_len = root["time"].shape[0]
                for k in root.array_keys():
                    if k in ("time", "latitude", "longitude", "x", "y"):
                        continue
                    arr = root[k]
                    dims = arr.attrs.get("_ARRAY_DIMENSIONS", [])
                    if (dims and dims[0] == "time") or (arr.ndim >= 2 and arr.shape[0] != t_len):
                        if arr.shape[0] != t_len:
                            issues.append(
                                f"Variable '{k}' has conflicting size for dimension 'time': "
                                f"length {arr.shape[0]} vs expected {t_len}."
                            )
        except Exception as e:
            issues.append(f"Could not inspect Zarr store {zarr_path}: {e}")
        return issues

    @staticmethod
    def print_report(report: QCReport) -> None:
        """Print a formatted QC report to stdout."""
        sep = "=" * 60
        print(f"\n[QC] {sep}")
        print("[QC]  Quality Control Report")
        print(f"[QC] {sep}")

        for r in report.results:
            icon = {"PASS": "OK", "WARN": "WARN", "FAIL": "FAIL"}.get(r.status, "?")
            stats_str = ""
            if "min" in r.stats and "max" in r.stats:
                stats_str = (
                    f" | range [{r.stats['min']:.3g}, {r.stats['max']:.3g}]"
                    f" | NaN: {r.stats['nan_ratio']*100:.1f}%"
                )
            elif "nan_ratio" in r.stats:
                stats_str = f" | NaN: {r.stats['nan_ratio']*100:.1f}%"

            print(f"[QC]  [{icon}] {r.variable:<20}{stats_str}")
            for issue in r.issues:
                print(f"[QC]       -> {issue}")

        print(f"[QC] {sep}")
        overall = "PASSED" if report.passed else "FAILED"
        print(
            f"[QC]  Result: {report.n_pass} PASS | {report.n_warn} WARN | {report.n_fail} FAIL  ->  {overall}"
        )
        print(f"[QC] {sep}\n")
