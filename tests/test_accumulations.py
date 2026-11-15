import pytest
import numpy as np
import pandas as pd
import xarray as xr
from meteo2zarr.processing.accumulations import AccumulationProcessor
from meteo2zarr.processing.derived import (
    compute_vector_magnitude,
    compute_vector_direction,
    apply_unit_formula,
)


@pytest.fixture
def sample_precip_dataset():
    times = pd.date_range("2026-03-01 00:00", periods=5, freq="1h")
    # Cumulative precipitation: 0, 2, 5, 5, 10 mm
    tp_data = np.array([0.0, 2.0, 5.0, 5.0, 10.0])
    
    ds = xr.Dataset(
        data_vars={"tp": (["time"], tp_data)},
        coords={"time": times},
    )
    return ds


def test_sliding_window_accumulation(sample_precip_dataset):
    rules = {"tp": ["RR3h"]}
    processor = AccumulationProcessor(rules)
    res = processor.compute_sliding_windows(sample_precip_dataset, dt_hours=1.0)

    assert "tp_3h" in res.data_vars
    assert res["tp_3h"].isel(time=3).values == 5.0
    assert res["tp_3h"].isel(time=4).values == 8.0


def test_insufficient_lead_times_skips_accumulation(capsys):
    # Dataset with only lead times: 0, 1, 2 (max span = 2h)
    times = pd.date_range("2026-03-01 00:00", periods=3, freq="1h")
    tp_data = np.array([0.0, 1.0, 3.0])
    ds = xr.Dataset(
        data_vars={"tp": (["time"], tp_data)},
        coords={"time": times},
    )

    rules = {"tp": ["RR3h", "RR6h", "RR12h", "RR24h"]}
    processor = AccumulationProcessor(rules)
    res = processor.compute_sliding_windows(ds, dt_hours=1.0)

    # None of 3h, 6h, 12h, 24h should be present in res.data_vars
    assert "tp_3h" not in res.data_vars
    assert "tp_6h" not in res.data_vars
    assert "tp_12h" not in res.data_vars
    assert "tp_24h" not in res.data_vars

    captured = capsys.readouterr()
    assert "Échéances insuffisantes" in captured.out


def test_vector_wind_calculations():
    u = xr.DataArray(np.array([3.0, 0.0, -3.0]))
    v = xr.DataArray(np.array([4.0, -5.0, 0.0]))

    ws = compute_vector_magnitude(u, v)
    np.testing.assert_allclose(ws.values, [5.0, 5.0, 3.0])

    wdir = compute_vector_direction(u, v)
    assert len(wdir) == 3


def test_unit_formulas():
    t_kelvin = xr.DataArray(np.array([273.15, 300.15]))
    t_celsius = apply_unit_formula(t_kelvin, "k2c")
    np.testing.assert_allclose(t_celsius.values, [0.0, 27.0])

    # Test m to mm conversion (multiply by 1000)
    precip_m = xr.DataArray(np.array([0.0, 0.0025, 0.012]), attrs={"units": "m"})
    precip_mm = apply_unit_formula(precip_m, "m2mm")
    np.testing.assert_allclose(precip_mm.values, [0.0, 2.5, 12.0])
    assert precip_mm.attrs.get("unit") == "mm"
    assert precip_mm.attrs.get("units") == "mm"

    # Test alias mult1000
    precip_mm2 = apply_unit_formula(precip_m, "mult1000")
    np.testing.assert_allclose(precip_mm2.values, [0.0, 2.5, 12.0])
    assert precip_mm2.attrs.get("units") == "mm"
