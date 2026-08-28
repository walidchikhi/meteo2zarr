"""Tests for QC validation and dry-run mode."""

import numpy as np
import pandas as pd
import pytest
import xarray as xr
from pathlib import Path
from datetime import datetime

from meteo2zarr.processing.qc import QCValidator, QCReport


def _make_ds(data: dict, attrs: dict = None) -> xr.Dataset:
    """Helper: build a minimal 1D time Dataset."""
    times = pd.date_range("2026-03-01", periods=5, freq="1h")
    ds = xr.Dataset(
        data_vars={k: (["time"], v) for k, v in data.items()},
        coords={"time": times},
    )
    if attrs:
        for var, a in attrs.items():
            ds[var].attrs.update(a)
    return ds


# ---------------------------------------------------------------------------
# QCValidator unit tests
# ---------------------------------------------------------------------------

def test_qc_passes_valid_temperature():
    ds = _make_ds({"2t": [15.0, 20.0, 25.0, 18.0, 22.0]},
                  attrs={"2t": {"shortname": "2t", "units": "Celsius"}})
    validator = QCValidator()
    report = validator.validate(ds)
    assert report.passed
    assert report.n_fail == 0
    result = next(r for r in report.results if r.variable == "2t")
    assert result.status == "PASS"


def test_qc_detects_all_nan():
    ds = _make_ds({"tp": [np.nan, np.nan, np.nan, np.nan, np.nan]})
    validator = QCValidator()
    report = validator.validate(ds)
    result = next(r for r in report.results if r.variable == "tp")
    assert result.status == "FAIL"
    assert any("NaN" in issue for issue in result.issues)


def test_qc_detects_high_nan_ratio():
    # 4 out of 5 values are NaN → 80% ratio, above 5% threshold
    ds = _make_ds({"tp": [1.0, np.nan, np.nan, np.nan, np.nan]})
    validator = QCValidator()
    report = validator.validate(ds)
    result = next(r for r in report.results if r.variable == "tp")
    assert result.status in ("WARN", "FAIL")
    assert any("NaN ratio" in issue for issue in result.issues)


def test_qc_detects_out_of_range_temperature():
    # 500°C is physically impossible for 2m temperature
    ds = _make_ds({"2t": [15.0, 20.0, 500.0, 18.0, 22.0]},
                  attrs={"2t": {"shortname": "2t"}})
    validator = QCValidator()
    report = validator.validate(ds)
    result = next(r for r in report.results if r.variable == "2t")
    assert result.status in ("WARN", "FAIL")
    assert any("Out-of-range" in issue for issue in result.issues)


def test_qc_detects_constant_zero_field():
    ds = _make_ds({"ws": [0.0, 0.0, 0.0, 0.0, 0.0]},
                  attrs={"ws": {"shortname": "ws"}})
    validator = QCValidator()
    report = validator.validate(ds)
    result = next(r for r in report.results if r.variable == "ws")
    assert result.status in ("WARN", "FAIL")
    assert any("constant zero" in issue.lower() for issue in result.issues)


def test_qc_detects_fill_value_leak():
    ds = _make_ds({"tp": [0.5, 9999.0, 1.0, 2.0, 0.0]})
    validator = QCValidator()
    report = validator.validate(ds)
    result = next(r for r in report.results if r.variable == "tp")
    assert result.status in ("WARN", "FAIL")
    assert any("fill-value" in issue.lower() for issue in result.issues)


def test_qc_report_prints(capsys):
    ds = _make_ds({"2t": [15.0, 20.0, 25.0, 18.0, 22.0]})
    validator = QCValidator()
    report = validator.validate(ds)
    QCValidator.print_report(report)
    captured = capsys.readouterr()
    assert "[QC]" in captured.out
    assert "Quality Control Report" in captured.out


def test_qc_multiple_variables_mixed_results():
    ds = _make_ds({
        "2t": [15.0, 20.0, 25.0, 18.0, 22.0],     # good
        "tp": [np.nan, np.nan, np.nan, np.nan, np.nan],  # all NaN -> FAIL
    }, attrs={
        "2t": {"shortname": "2t"},
        "tp": {"shortname": "tp"},
    })
    validator = QCValidator()
    report = validator.validate(ds)
    assert not report.passed
    assert report.n_fail >= 1
    assert report.n_pass >= 1


# ---------------------------------------------------------------------------
# Dry-run integration test
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not (Path(__file__).parent / "data" / "arome").exists(),
    reason="AROME test data not available"
)
def test_dry_run_produces_no_zarr_files(tmp_path):
    """Dry-run must not write any .zarr directories."""
    from meteo2zarr.core.converter import NWPConverter
    arome_data = Path(__file__).parent / "data" / "arome"

    conv = NWPConverter(output_dir=tmp_path, dask_workers=2, chunk_time=3, run_qc=True)
    ok = conv.convert(
        input_dir=arome_data,
        model="arome",
        run_date=datetime(2026, 8, 19, 0),
        fmt="fa",
        dry_run=True,
    )
    assert ok is True

    # No .zarr directories should have been created
    zarr_dirs = list(tmp_path.rglob("*.zarr"))
    assert len(zarr_dirs) == 0, f"Dry-run wrote Zarr files: {zarr_dirs}"


@pytest.mark.skipif(
    not (Path(__file__).parent / "data" / "arome").exists(),
    reason="AROME test data not available"
)
def test_dry_run_output_contains_preview(tmp_path, capsys):
    """Dry-run stdout must contain preview sections."""
    from meteo2zarr.core.converter import NWPConverter
    arome_data = Path(__file__).parent / "data" / "arome"

    conv = NWPConverter(output_dir=tmp_path, dask_workers=2, chunk_time=3, run_qc=True)
    conv.convert(
        input_dir=arome_data,
        model="arome",
        run_date=datetime(2026, 8, 19, 0),
        fmt="fa",
        dry_run=True,
    )
    captured = capsys.readouterr()
    assert "[DRY-RUN]" in captured.out
    assert "PREVIEW" in captured.out
    assert "No files written" in captured.out


# ---------------------------------------------------------------------------
# Store-level QC test (on existing Zarr)
# ---------------------------------------------------------------------------

def test_qc_on_zarr_store(tmp_path):
    """QC on a pre-written Zarr store should return reports without errors."""
    import zarr
    from meteo2zarr.core.store import MeteoZarr

    # Write a minimal Zarr store with one variable
    times = pd.date_range("2026-01-01", periods=3, freq="1h")
    ds = xr.Dataset({"2t": (["time"], [15.0, 16.0, 17.0])}, coords={"time": times})
    zarr_path = tmp_path / "surface.zarr"
    ds.to_zarr(str(zarr_path), consolidated=True)

    store = MeteoZarr(tmp_path)
    reports = store.qc(print_report=True)

    assert len(reports) > 0
    for gname, report in reports.items():
        assert isinstance(report, QCReport)
        assert report.n_pass + report.n_warn + report.n_fail == len(report.results)


def test_qc_on_zarr_store_exits_1_on_fail(tmp_path):
    """QC on a store with all-NaN field should return a non-passing report."""
    import zarr
    from meteo2zarr.core.store import MeteoZarr

    times = pd.date_range("2026-01-01", periods=3, freq="1h")
    ds = xr.Dataset({
        "2t":  (["time"], [15.0, 16.0, 17.0]),        # good
        "bad": (["time"], [np.nan, np.nan, np.nan]),   # all NaN -> FAIL
    }, coords={"time": times})
    zarr_path = tmp_path / "surface.zarr"
    ds.to_zarr(str(zarr_path), consolidated=True)

    store = MeteoZarr(tmp_path)
    reports = store.qc(print_report=False)

    overall_ok = all(r.passed for r in reports.values())
    assert overall_ok is False
