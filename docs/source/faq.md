# Frequently Asked Questions (FAQ)

## Spatial Multiscale Pyramids Support

**Q: Does meteo2zarr support multiscale spatial pyramids for fast web map zooming?**  
**A:** Yes. When passing `--pyramids` during conversion, coarsened levels (`level_2`, `level_4`, etc.) are written as sub-groups within the same Zarr stores. You can also generate custom downsampled levels using Dask:

```python
# Downsample for web tile visualization
ds_coarse = ds.coarsen(y=2, x=2, boundary="trim").mean()
ds_coarse.to_zarr(store_path, group="surface/level_2", mode="a")
```

---

## Test Suite and Numerical Accuracy

**Q: How is the numerical accuracy of meteo2zarr validated?**  
**A:** `meteo2zarr` undergoes automated test suites on operational NWP model files (AROME and ALADIN in FA format, and GRIB formats):

- **Mathematical Zero-Difference**: Verified between raw binary fields (EPyGrAM/ecCodes) and converted Zarr stores.
- **Precipitation Decumulation Identity**: Verified that sliding-window rain formulas produce exact decumulations.
- **Automated Quality Checks**: Validates physical bounds, missing value ratios, and spectral transforms across all vertical levels.
