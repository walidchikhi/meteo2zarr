"""Quality Control (QC) validation for ingested NWP fields."""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import xarray as xr

logger = logging.getLogger("meteo2zarr.processing.qc")

# ---------------------------------------------------------------------------
# Physical plausibility bounds per shortname (unit after formula conversion)
# ---------------------------------------------------------------------------
PHYSICAL_BOUNDS: Dict[str, Tuple[float, float]] = {
    # Temperature (Celsius after k2c conversion)
    "2t":      (-100.0,  60.0),
    "ts":      (-100.0,  60.0),
    # Pressure (Pa)
    "ps":      (50_000.0, 110_000.0),
    "prmsl":   (85_000.0, 107_000.0),
    # Precipitation (kg m-2, must be >= 0)
    "tp":      (0.0, 1000.0),
    "tp_3h":   (0.0, 500.0),
    "tp_6h":   (0.0, 600.0),
    "tp_12h":  (0.0, 700.0),
    "tp_24h":  (0.0, 1000.0),
    "tsnowp":  (0.0, 500.0),
    # Wind speed (m/s)
    "ws":      (0.0, 150.0),
    "ws10":    (0.0, 100.0),
    "gust_spd": (0.0, 200.0),
    # Humidity (%)
    "r2":      (0.0, 105.0),
    # Cloud cover (0-1 fraction)
    "totcc":   (0.0, 1.0),
    "hcc":     (0.0, 1.0),
    "mcc":     (0.0, 1.0),
    "lcc":     (0.0, 1.0),
    # Wind direction (degrees)
    "wdir":    (0.0, 360.0),
    "wdir10":  (0.0, 360.0),
    # CAPE (J/kg)
    "cape":    (0.0, 10_000.0),
    # Isotherm height (m)
    "iso_zero": (-500.0, 8_000.0),
}

# Typical fill / sentinel values to detect leaks
_FILL_SENTINELS = {9999.0, -9999.0, 1e20, -1e20, 999.0, -999.0}
_FILL_TOLERANCE = 1e-3

# Threshold for NaN ratio warning (fraction 0-1)
_NAN_WARN_THRESHOLD = 0.05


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
    """Runs quality control checks on an ingested xr.Dataset."""

    def __init__(self, nan_warn_threshold: float = _NAN_WARN_THRESHOLD) -> None:
        self.nan_warn_threshold = nan_warn_threshold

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
            vmean = float(valid.mean())
            vstd = float(valid.std())
            stats.update({"min": round(vmin, 4), "max": round(vmax, 4),
                          "mean": round(vmean, 4), "std": round(vstd, 6)})

            # Check: high NaN ratio
            if nan_ratio > self.nan_warn_threshold:
                issues.append(f"High NaN ratio: {nan_ratio*100:.1f}% of values.")
                if status == "PASS":
                    status = "WARN"

            # Check: constant field (std == 0 and all zero)
            if vstd == 0.0 and vmin == 0.0:
                issues.append("Field is constant zero (possible uninitialised or fill field).")
                if status == "PASS":
                    status = "WARN"

            # Check: fill/sentinel value leak
            for sentinel in _FILL_SENTINELS:
                n_sentinel = int(np.sum(np.abs(valid - sentinel) < _FILL_TOLERANCE))
                if n_sentinel > 0:
                    issues.append(f"Possible fill-value leak: {n_sentinel} values approx {sentinel}.")
                    if status == "PASS":
                        status = "WARN"

            # Check: physical range
            shortname = da.attrs.get("shortname", name)
            bounds = PHYSICAL_BOUNDS.get(shortname) or PHYSICAL_BOUNDS.get(name)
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
