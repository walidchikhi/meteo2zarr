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

    # Test P00000 (1000 hPa isobaric level)
    meta_p1000 = resolver.resolve("P00000TEMPERATUR")
    assert meta_p1000 is not None
    assert meta_p1000["level_type"] == "isobaric"
    assert meta_p1000["level_value"] == 1000.0
    assert meta_p1000["shortname"] == "t"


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


def test_convert_curvilinear_2d_grid_file(tmp_path):
    """NWPConverter should support 2D curvilinear (e.g. Lambert) grids."""
    from datetime import datetime
    from meteo2zarr.core.converter import NWPConverter
    
    arome_90lev = Path("/home/chikhi/tmp/AROME/AROME_90lev/ICMSHAL03+0020")
    if not arome_90lev.exists():
        pytest.skip("AROME 90lev test file not available")
        
    conv = NWPConverter(output_dir=tmp_path, dask_workers=2, chunk_time=1)
    ok = conv.convert(
        input_target=arome_90lev,
        model="arome_lambert",
        run_date=datetime(2026, 8, 19, 0),
        fmt="fa",
        dry_run=True,
    )
    assert ok is True


def test_fa_meta_resolver_model_level_fallback():
    """Fallback resolution should strip level prefix (e.g. S022) and keep only parameter name."""
    from meteo2zarr.config import ConfigLoader
    from meteo2zarr.io.fa import FAMetaResolver

    cfg = ConfigLoader()
    resolver = FAMetaResolver(cfg)

    meta1 = resolver.resolve("S022PRESS.DEPART")
    assert meta1 is not None
    assert meta1["shortname"] == "press_depart"
    assert meta1["level_type"] == "model_level"
    assert meta1["level_value"] == 22

    meta2 = resolver.resolve("S030VERTIC.DIVER")
    assert meta2 is not None
    assert meta2["shortname"] == "vertic_diver"
    assert meta2["level_type"] == "model_level"
    assert meta2["level_value"] == 30

    meta3 = resolver.resolve("S041RAYT SOL CL")
    assert meta3 is not None
    assert meta3["shortname"] == "rayt_sol_cl"
    assert meta3["level_type"] == "model_level"
    assert meta3["level_value"] == 41


def test_grib_reader_handles_truncated_file(tmp_path):
    """GRIBReader should not crash on a truncated GRIB file and should return what it could read or None."""
    from meteo2zarr.io.grib import GRIBReader

    # Create a corrupted/truncated file
    corrupt_file = tmp_path / "corrupt.grib2"
    corrupt_file.write_bytes(b"GRIB\x00\x00\x00\x02" + b"\x00" * 100)

    reader = GRIBReader()
    # Must not raise PrematureEndOfFileError or unhandled exception
    res = reader.read_one(corrupt_file)
    assert res is None or len(res.data_vars) == 0
