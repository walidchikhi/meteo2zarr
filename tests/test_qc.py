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


def test_qc_detects_conflicting_dimension_sizes(tmp_path):
    """QCValidator should detect conflicting dimension lengths in a Zarr store."""
    import zarr
    zpath = tmp_path / "corrupted.zarr"
    root = zarr.open_group(str(zpath), mode="w")
    root.create_dataset("time", data=np.arange(10, dtype=np.int64), chunks=(10,))
    root["time"].attrs["_ARRAY_DIMENSIONS"] = ["time"]
    root.create_dataset("latitude", data=np.array([10.0, 20.0]), chunks=(2,))
    root["latitude"].attrs["_ARRAY_DIMENSIONS"] = ["latitude"]
    root.create_dataset("longitude", data=np.array([0.0, 5.0]), chunks=(2,))
    root["longitude"].attrs["_ARRAY_DIMENSIONS"] = ["longitude"]

    # 10u has 10 timesteps, 10fg has only 6 timesteps
    root.create_dataset("10u", data=np.ones((10, 2, 2)), chunks=(1, 2, 2))
    root["10u"].attrs["_ARRAY_DIMENSIONS"] = ["time", "latitude", "longitude"]
    root.create_dataset("10fg", data=np.ones((6, 2, 2)), chunks=(1, 2, 2))
    root["10fg"].attrs["_ARRAY_DIMENSIONS"] = ["time", "latitude", "longitude"]

    issues = QCValidator.check_zarr_dimension_consistency(zpath)
    assert len(issues) == 1
    assert "conflicting size for dimension 'time'" in issues[0]
    assert "10fg" in issues[0]


def test_writer_auto_synchronizes_missing_and_new_variables(tmp_path):
    """ZarrWriter.write_step_group should maintain consistent dimension lengths across steps."""
    from meteo2zarr.io.writer import ZarrWriter
    writer = ZarrWriter()

    times = [pd.Timestamp("2026-11-15 00:00"), pd.Timestamp("2026-11-15 03:00"), pd.Timestamp("2026-11-15 06:00")]
    lats = [30.0, 31.0]
    lons = [0.0, 1.0]

    # Step 0: has 2t and 10u (10fg is missing at step 0)
    ds0 = xr.Dataset(
        {"2t": (["time", "latitude", "longitude"], np.ones((1, 2, 2))),
         "10u": (["time", "latitude", "longitude"], np.ones((1, 2, 2)))},
        coords={"time": [times[0]], "latitude": lats, "longitude": lons}
    )
    writer.write_step_group("surface", ds0, tmp_path, is_first=True)

    # Step 1: 10fg appears!
    ds1 = xr.Dataset(
        {"2t": (["time", "latitude", "longitude"], np.ones((1, 2, 2)) * 2),
         "10u": (["time", "latitude", "longitude"], np.ones((1, 2, 2)) * 2),
         "10fg": (["time", "latitude", "longitude"], np.ones((1, 2, 2)) * 25)},
        coords={"time": [times[1]], "latitude": lats, "longitude": lons}
    )
    writer.write_step_group("surface", ds1, tmp_path, is_first=False)

    # Step 2: 10fg is omitted/missing again!
    ds2 = xr.Dataset(
        {"2t": (["time", "latitude", "longitude"], np.ones((1, 2, 2)) * 3),
         "10u": (["time", "latitude", "longitude"], np.ones((1, 2, 2)) * 3)},
        coords={"time": [times[2]], "latitude": lats, "longitude": lons}
    )
    writer.write_step_group("surface", ds2, tmp_path, is_first=False)

    writer.finalize_groups(tmp_path, ["surface"])

    # Opening with xarray must succeed without conflicting sizes error
    zarr_out = tmp_path / "surface.zarr"
    opened = xr.open_zarr(str(zarr_out), consolidated=True)
    assert opened.sizes["time"] == 3
    assert opened["10u"].shape == (3, 2, 2)
    assert opened["10fg"].shape == (3, 2, 2)
    # 10fg: step 0 is NaN, step 1 is 25, step 2 is NaN
    assert np.isnan(opened["10fg"].values[0]).all()
    assert np.allclose(opened["10fg"].values[1], 25.0)
    assert np.isnan(opened["10fg"].values[2]).all()


def test_repair_dimension_consistency(tmp_path):
    """ZarrWriter.repair_dimension_consistency should resize mismatched arrays so xarray opens cleanly."""
    import zarr
    from meteo2zarr.io.writer import ZarrWriter

    zpath = tmp_path / "mismatch.zarr"
    root = zarr.open_group(str(zpath), mode="w")
    root.create_dataset("time", data=np.arange(5, dtype=np.int64), chunks=(5,))
    root["time"].attrs["_ARRAY_DIMENSIONS"] = ["time"]
    root.create_dataset("a", data=np.ones((5, 2)), chunks=(1, 2))
    root["a"].attrs["_ARRAY_DIMENSIONS"] = ["time", "x"]
    root.create_dataset("b", data=np.ones((3, 2)), chunks=(1, 2), fill_value=np.nan)
    root["b"].attrs["_ARRAY_DIMENSIONS"] = ["time", "x"]
    zarr.consolidate_metadata(str(zpath))

    # Before repair: fails with ValueError
    with pytest.raises(ValueError, match="conflicting sizes for dimension 'time'"):
        xr.open_zarr(str(zpath), consolidated=True)

    # Auto-repair
    repaired = ZarrWriter.repair_dimension_consistency(zpath)
    assert repaired is True
    zarr.consolidate_metadata(str(zpath))

    # After repair: opens without error
    opened = xr.open_zarr(str(zpath), consolidated=True)
    assert opened.sizes["time"] == 5
    assert opened["b"].shape == (5, 2)

