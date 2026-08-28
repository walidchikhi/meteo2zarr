import pytest
from pathlib import Path
from meteo2zarr.io.base import detect_file_format, list_and_classify_files
from meteo2zarr.io.fa import FAMetaResolver
from meteo2zarr.config import ConfigLoader


def test_format_detection_by_extension(tmp_path):
    nc_file = tmp_path / "test.nc"
    nc_file.touch()
    assert detect_file_format(nc_file) == "netcdf"

    grib_file = tmp_path / "test.grib2"
    grib_file.touch()
    assert detect_file_format(grib_file) == "grib"


def test_list_and_classify_directory(tmp_path):
    f1 = tmp_path / "file_001.nc"
    f2 = tmp_path / "file_002.nc"
    f1.touch()
    f2.touch()

    fmt, files = list_and_classify_files(tmp_path)
    assert fmt == "netcdf"
    assert len(files) == 2


def test_fa_meta_resolver():
    cfg = ConfigLoader()
    resolver = FAMetaResolver(cfg)

    # Test surface temperature field
    meta = resolver.resolve("CLSTEMPERATURE")
    assert meta is not None
    assert meta["shortname"] in ("t2", "2t")
    assert meta["formula"] == "k2c"

    # Test 10m wind field
    meta_wind = resolver.resolve("CLSVENT.ZONAL")
    assert meta_wind is not None
    assert meta_wind["shortname"] in ("u10", "10u")


def test_list_and_classify_single_file(tmp_path):
    """list_and_classify_files should support passing a single file path directly."""
    from meteo2zarr.io.base import list_and_classify_files
    test_file = tmp_path / "sample.nc"
    test_file.write_bytes(b"CDF\x01test")
    
    fmt, files = list_and_classify_files(test_file)
    assert fmt == "netcdf"
    assert len(files) == 1
    assert files[0] == test_file


def test_convert_single_fa_file(tmp_path):
    """NWPConverter should convert a single file passed as input_target."""
    import epygram
    from datetime import datetime
    from meteo2zarr.core.converter import NWPConverter
    
    arome_data = Path(__file__).parent / "data" / "arome"
    if not arome_data.exists():
        pytest.skip("AROME test data not available")
    
    single_file = arome_data / "FULLPOS_2026081900_0000"
    conv = NWPConverter(output_dir=tmp_path, dask_workers=2, chunk_time=1)
    ok = conv.convert(
        input_target=single_file,
        model="arome",
        run_date=datetime(2026, 8, 19, 0),
        fmt="fa",
    )
    assert ok is True
    zarr_out = tmp_path / "arome_2026081900"
    assert zarr_out.exists()
    assert (zarr_out / "surface.zarr").exists()
