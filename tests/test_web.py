"""Tests for web explorer HTTP server and API endpoints."""

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from meteo2zarr.core.store import MeteoZarr
from meteo2zarr.web.explorer import ZarrExplorerHandler


@pytest.fixture
def test_zarr_store(tmp_path):
    times = pd.date_range("2026-01-01", periods=2, freq="1h")
    lat = np.linspace(40.0, 50.0, 16)
    lon = np.linspace(-5.0, 10.0, 20)
    data = np.random.rand(2, 16, 20).astype("float32")
    ds = xr.Dataset(
        {"2t": (("time", "latitude", "longitude"), data)},
        coords={"time": times, "latitude": lat, "longitude": lon},
    )
    ds["2t"].attrs = {"units": "Celsius", "long_name": "2m Temperature"}
    
    store_dir = tmp_path / "test_web.zarr"
    ds.to_zarr(str(store_dir), consolidated=True)
    return store_dir


@pytest.fixture
def running_server(test_zarr_store):
    store = MeteoZarr(test_zarr_store)
    ZarrExplorerHandler.store = store
    server = ThreadingHTTPServer(("127.0.0.1", 0), ZarrExplorerHandler)
    port = server.server_port
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


def test_web_index_page(running_server):
    """GET / should return 200 OK with HTML content."""
    req = urllib.request.urlopen(f"{running_server}/")
    assert req.status == 200
    html = req.read().decode("utf-8")
    assert "<title>Meteo2Zarr Visual Explorer</title>" in html
    assert "time-slider" in html
    assert "Download PNG" in html
    assert "Download PDF" in html


def test_web_api_colormaps(running_server):
    """GET /api/colormaps should return a list of standard matplotlib colormaps."""
    req = urllib.request.urlopen(f"{running_server}/api/colormaps")
    assert req.status == 200
    data = json.loads(req.read().decode("utf-8"))
    assert "colormaps" in data
    assert "Spectral_r" in data["colormaps"]
    assert "viridis" in data["colormaps"]


def test_web_api_info(running_server):
    """GET /api/info should return store groups and variables."""
    req = urllib.request.urlopen(f"{running_server}/api/info")
    assert req.status == 200
    data = json.loads(req.read().decode("utf-8"))
    assert "groups" in data
    group_name = list(data["groups"].keys())[0]
    vars_list = data["groups"][group_name]["variables"]
    assert len(vars_list) > 0
    assert vars_list[0]["name"] == "2t"
    assert vars_list[0]["unit"] == "Celsius"


def test_web_api_what(running_server):
    """GET /api/what should return formatted store summary."""
    req = urllib.request.urlopen(f"{running_server}/api/what")
    assert req.status == 200
    data = json.loads(req.read().decode("utf-8"))
    assert "summary" in data
    assert "METEO2ZARR INSPECTION:" in data["summary"]
    assert "2t" in data["summary"]


def test_web_api_render_png(running_server):
    """GET /api/render?format=png should return a rendered PNG image."""
    url = f"{running_server}/api/render?field=2t&timestep=0&cmap=viridis&method=pcolormesh&format=png&title=Custom+Title"
    req = urllib.request.urlopen(url)
    assert req.status == 200
    assert req.headers.get("Content-type") == "image/png"
    content = req.read()
    assert content.startswith(b"\x89PNG")


def test_web_api_render_pdf(running_server):
    """GET /api/render?format=pdf should return a rendered PDF document."""
    url = f"{running_server}/api/render?field=2t&timestep=0&cmap=coolwarm&method=contourf&format=pdf"
    req = urllib.request.urlopen(url)
    assert req.status == 200
    assert req.headers.get("Content-type") == "application/pdf"
    content = req.read()
    assert content.startswith(b"%PDF")
