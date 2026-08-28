"""Multi-store aggregation and merging engine for Zarr datasets."""

import logging
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Union

import numpy as np
import xarray as xr

from meteo2zarr.core.store import MeteoZarr
from meteo2zarr.io.writer import ZarrWriter

logger = logging.getLogger("meteo2zarr.merger")


class IncompatibleGeometryError(ValueError):
    """Raised when datasets to be merged have incompatible spatial grids or coordinates."""
    pass


class ZarrMerger:
    """Concatenates and merges multiple Zarr stores sharing identical spatial geometry."""

    def __init__(
        self,
        use_pyramids: bool = False,
        pyramid_min_size: int = 64,
        write_threads: int = 4,
    ) -> None:
        self.use_pyramids = use_pyramids
        self.pyramid_min_size = pyramid_min_size
        self.write_threads = write_threads
        self.writer = ZarrWriter(
            use_pyramids=self.use_pyramids,
            n_threads=self.write_threads,
            pyramid_min_size=self.pyramid_min_size,
        )

    def merge(
        self,
        stores: Sequence[Union[str, Path]],
        output_dir: Union[str, Path],
        dim: str = "time",
    ) -> bool:
        """Merge multiple Zarr stores or run folders along a dimension (default: time).

        Args:
            stores: List or sequence of paths to Zarr stores or run directories.
            output_dir: Destination directory for the merged store.
            dim: Dimension along which to concatenate (default: "time").

        Returns:
            True if merge succeeded, False otherwise.
        """
        store_paths = [Path(s) for s in stores]
        if len(store_paths) < 1:
            print("[ERROR] At least one input store must be provided for merge.")
            return False

        out_path = Path(output_dir)
        print("=" * 65)
        print(f"METEO2ZARR MERGE: Aggregating {len(store_paths)} store(s)")
        print(f"Destination: {out_path}")
        print("=" * 65)

        t_start = time.perf_counter()

        try:
            # 1. Open all input stores
            opened_stores: List[MeteoZarr] = []
            for p in store_paths:
                if not p.exists():
                    print(f"[ERROR] Store path does not exist: {p}")
                    return False
                opened_stores.append(MeteoZarr(p))

            # 2. Map groups across stores
            # Check if every store has exactly 1 group (e.g. standalone .zarr files)
            single_group_mode = all(len(s.groups) == 1 for s in opened_stores)
            
            merged_groups: Dict[str, xr.Dataset] = {}

            if single_group_mode and len(opened_stores) > 1:
                # Treat as a single unified group across all stores
                target_gname = list(opened_stores[0].groups.keys())[0]
                datasets_to_concat = [list(s.groups.values())[0] for s in opened_stores]
                
                print(f"\n[1/3] Merging {len(datasets_to_concat)} single-store dataset(s) into group '{target_gname}'...")
                print("\n[2/3] Validating spatial geometries and concatenating timelines...")
                self._validate_geometry(target_gname, datasets_to_concat)
                merged_ds = self._concat_datasets(datasets_to_concat, dim=dim)
                merged_groups[target_gname] = merged_ds
                n_times = len(merged_ds[dim]) if dim in merged_ds.dims else 1
                print(f"   [OK] Group '{target_gname}': {len(merged_ds.data_vars)} variable(s), {n_times} timestep(s)")

            else:
                all_groups = set()
                for s in opened_stores:
                    all_groups.update(s.groups.keys())

                if not all_groups:
                    print("[ERROR] No valid groups found across input stores.")
                    return False

                print(f"\n[1/3] Found {len(all_groups)} group(s) across {len(opened_stores)} store(s): {', '.join(sorted(all_groups))}")
                print("\n[2/3] Validating spatial geometries and concatenating timelines...")

                for gname in sorted(all_groups):
                    datasets_to_concat = []
                    for s in opened_stores:
                        if gname in s.groups:
                            datasets_to_concat.append(s.groups[gname])

                    if not datasets_to_concat:
                        continue

                    # Validate geometry across stores for this group
                    self._validate_geometry(gname, datasets_to_concat)

                    # Concatenate along dimension
                    if len(datasets_to_concat) == 1:
                        merged_ds = datasets_to_concat[0]
                    else:
                        merged_ds = self._concat_datasets(datasets_to_concat, dim=dim)

                    merged_groups[gname] = merged_ds
                    n_times = len(merged_ds[dim]) if dim in merged_ds.dims else 1
                    print(f"   [OK] Group '{gname}': {len(merged_ds.data_vars)} variable(s), {n_times} timestep(s)")

            # 4. Write merged groups to destination
            print(f"\n[3/3] Writing merged Zarr store to: {out_path}")
            self.writer.write_all(merged_groups, out_path)

            total_elapsed = time.perf_counter() - t_start
            mins, secs = divmod(int(total_elapsed), 60)
            elapsed_str = f"{mins}m {secs}s" if mins > 0 else f"{secs:.1f}s"
            print("\n" + "=" * 65)
            print(f"SUCCESS: Merged Zarr dataset generated in: {out_path}")
            print(f"Total merge time: {elapsed_str}")
            print("=" * 65 + "\n")
            return True

        except IncompatibleGeometryError as e:
            print(f"\n[ERROR] Geometry validation failed: {e}")
            return False
        except Exception as e:
            logger.exception("Merge failed: %s", e)
            print(f"\n[ERROR] Merge failed: {e}")
            return False

    def _validate_geometry(self, group_name: str, datasets: List[xr.Dataset]) -> None:
        """Validate that all datasets in a group share identical spatial dimensions and coordinates."""
        if len(datasets) <= 1:
            return

        ref_ds = datasets[0]
        spatial_dims = [d for d in ("latitude", "longitude", "lat", "lon", "y", "x") if d in ref_ds.dims]

        for i, ds in enumerate(datasets[1:], start=1):
            # Check spatial dimension lengths
            for d in spatial_dims:
                if d not in ds.dims:
                    raise IncompatibleGeometryError(
                        f"Dataset #{i} is missing spatial dimension '{d}' present in reference dataset."
                    )
                if ds.sizes[d] != ref_ds.sizes[d]:
                    raise IncompatibleGeometryError(
                        f"Dimension size mismatch for '{d}' in group '{group_name}': "
                        f"reference has {ref_ds.sizes[d]}, but dataset #{i} has {ds.sizes[d]}."
                    )

            # Check spatial coordinate values
            for c in spatial_dims:
                if c in ref_ds.coords and c in ds.coords:
                    v_ref = ref_ds.coords[c].values
                    v_cur = ds.coords[c].values
                    if not np.allclose(v_ref, v_cur, rtol=1e-5, atol=1e-5, equal_nan=True):
                        raise IncompatibleGeometryError(
                            f"Coordinate values mismatch for '{c}' in group '{group_name}' between reference and dataset #{i}."
                        )

    def _concat_datasets(self, datasets: List[xr.Dataset], dim: str = "time") -> xr.Dataset:
        """Concatenate datasets along dim, sort chronologically, and deduplicate."""
        # Check if dim exists
        has_dim = all(dim in ds.dims for ds in datasets)
        if not has_dim:
            # Fallback to merging variables
            return xr.merge(datasets, compat="override")

        # Concat along dimension
        merged = xr.concat(datasets, dim=dim, data_vars="all", coords="minimal", compat="override")

        # Sort along dim if coordinate is monotonic/orderable
        if dim in merged.coords:
            merged = merged.sortby(dim)
            # Deduplicate timestamps
            _, unique_idx = np.unique(merged[dim].values, return_index=True)
            merged = merged.isel({dim: unique_idx})

        return merged


def merge_zarr(
    stores: Sequence[Union[str, Path]],
    output_dir: Union[str, Path],
    dim: str = "time",
    use_pyramids: bool = False,
    pyramid_min_size: int = 64,
) -> bool:
    """Convenience function to merge multiple Zarr stores."""
    merger = ZarrMerger(use_pyramids=use_pyramids, pyramid_min_size=pyramid_min_size)
    return merger.merge(stores=stores, output_dir=output_dir, dim=dim)
