"""CLI interface for meteo2zarr."""

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

from meteo2zarr import __version__
from meteo2zarr.core.converter import NWPConverter
from meteo2zarr.core.geometry import parse_bounding_box
from meteo2zarr.core.store import open as open_store

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("meteo2zarr.cli")


def main() -> None:
    """Entry point for the meteo2zarr CLI."""
    parser = argparse.ArgumentParser(
        prog="meteo2zarr",
        description="Convert and analyze Numerical Weather Prediction (NWP) Zarr stores.",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Show program's version number and exit.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 1. Convert subcommand
    conv_parser = subparsers.add_parser("convert", help="Convert model run to Zarr")
    conv_parser.add_argument("--model", required=True, help="Model name (e.g. arome, aladin, arpege, gfs)")
    conv_parser.add_argument("--run", required=True,default=datetime.strftime(datetime.now(), "%Y%m%d%H"), help="Run timestamp in YYYYMMDDHH format")
    conv_parser.add_argument("--input", "-i", default=None, help="Directory containing raw model output files, or path to a single file")
    conv_parser.add_argument("--file", "-f", default=None, help="Path to a single raw model output file to convert")
    conv_parser.add_argument("--output", default="./zarr", help="Output directory for Zarr stores")
    conv_parser.add_argument("--config", default=None, help="Custom configuration directory")
    conv_parser.add_argument("--fmt", default=None, choices=["fa", "lfa", "grib", "grib1", "grib2", "netcdf"], help="Input file format")
    conv_parser.add_argument("--dt-hours", type=float, default=1.0, help="Timestep delta in hours for decumulation")
    conv_parser.add_argument("--dask-workers", type=int, default=4, help="Number of Dask workers")
    conv_parser.add_argument("--dask-threads", type=int, default=2, help="Threads per Dask worker")
    conv_parser.add_argument("--chunk-time", type=int, default=6, help="Chunk size for time dimension")
    conv_parser.add_argument("--read-threads", type=int, default=16, help="Threads/processes for reading input files")
    conv_parser.add_argument("--write-threads", type=int, default=4, help="Threads for writing Zarr store")
    conv_parser.add_argument("--dashboard-address", default="0.0.0.0:8787", help="Dask dashboard address (e.g. 0.0.0.0:8787)")
    conv_parser.add_argument("--pyramids", action="store_true", help="Generate multiscale pyramids (ndpyramid)")
    conv_parser.add_argument("--pyramid-min-size", type=int, default=64, dest="pyramid_min_size", help="Minimum tile size at the coarsest pyramid level (default: 64 pixels).")
    conv_parser.add_argument("--dry-run", action="store_true", dest="dry_run", help="Preview what would be produced without writing any Zarr files.")
    conv_parser.add_argument("--qc", action="store_true", dest="run_qc", help="Run quality control checks on ingested fields after conversion.")
    conv_parser.add_argument(
        "--crop", "--bbox", "--subdomain",
        dest="crop_bbox",
        default=None,
        help="Crop to a spatial bounding box. Format: 'latmin,latmax,lonmin,lonmax' or 'lonmin=-5, lonmax=10, latmin=30, latmax=45'.",
    )
    conv_parser.add_argument(
        "--incremental",
        action="store_true",
        default=False,
        help="Incremental mode: skip timesteps already present in existing Zarr stores and append only new timesteps.",
    )

    # 2. What (inspect) subcommand 
    what_parser = subparsers.add_parser("what", help="Ask what's inside a Zarr resource (similar to epy_what)")
    what_parser.add_argument("store", help="Name of the Zarr folder or file to be processed.")
    what_parser.add_argument("-d", "--details", default=None, help="Get some details about each field. E.g. 'grid', 'chunks', or 'compression'.")
    what_parser.add_argument("-s", "--sortfields", action="store_true", help="Sort fields with regards to their name.")
    what_parser.add_argument("-o", "--stdout", action="store_true", help="Redirects output to standard output (rather than file).")
    what_parser.add_argument("-v", "--verbose", action="store_true", help="Run verbosely.")

    # 3. Plot subcommand 
    plot_parser = subparsers.add_parser("plot", help="Simple and advanced plots of meteorological fields from Zarr (similar to epy_cartoplot)")
    plot_parser.add_argument("store", help="Name of the Zarr store directory to be processed.")
    plot_parser.add_argument("-f", "-F", "--field", default=None, help="Field identifier of the field to be plotted (e.g. '2t', 'tp_3h', 't850').")
    plot_parser.add_argument("--wU", "--Ucomponentofwind", dest="wu", default=None, help="U-component of wind to plot vector wind.")
    plot_parser.add_argument("--wV", "--Vcomponentofwind", dest="wv", default=None, help="V-component of wind to plot vector wind.")
    plot_parser.add_argument("--timestep", type=int, default=0, help="Timestep index (default: 0).")
    plot_parser.add_argument("--group", default=None, help="Specific Zarr group (optional).")
    plot_parser.add_argument("--pm", "--plot_method", dest="plot_method", default="pcolormesh", choices=["pcolormesh", "contourf", "contour"], help="Plot method.")
    plot_parser.add_argument("-c", "--colormap", default="Spectral_r", help="Matplotlib colormap to use.")
    plot_parser.add_argument("-m", "--minmax", default=None, help="Min and max values for the plot. Syntax: 'min,max'.")
    plot_parser.add_argument("-n", "--levelsnumber", type=int, default=50, help="Number of levels for contourf/contour.")
    plot_parser.add_argument("-t", "--center_cmap_on_0", action="store_true", help="Center the colormap on value 0.")
    plot_parser.add_argument("--zoom", default=None, help="Zoom region. Syntax: 'lonmin=-5, lonmax=10, latmin=30, latmax=45'.")
    plot_parser.add_argument("--vpm", "--vector_plot_method", dest="vpm", default="barbs", choices=["barbs", "quiver", "streamplot"], help="Symbol for vectors.")
    plot_parser.add_argument("-s", "--vectors_subsampling", type=int, default=15, help="Subsampling factor for plotting wind barbs/quivers.")
    plot_parser.add_argument("--title", default=None, help="Custom title for the plot.")
    plot_parser.add_argument("-O", "--outputfilename", dest="savefig", default=None, nargs="?", const=True, help="Save to specified filename or use standard default filename (zarrStore_subgroups_parameters_date_timestep.png) if flag is passed alone.")
    plot_parser.add_argument("--fd", "--figures_dpi", dest="fd", type=int, default=150, help="Resolution (DPI) of saved figure.")

    # 5. Merge subcommand
    merge_parser = subparsers.add_parser("merge", help="Merge multiple Zarr stores with identical spatial geometry into a unified Zarr store")
    merge_parser.add_argument("stores", nargs="+", help="Paths to one or more Zarr stores or run directories to merge.")
    merge_parser.add_argument("--output", "-o", required=True, help="Destination directory for the merged Zarr store.")
    merge_parser.add_argument("--dim", default="time", help="Dimension along which to concatenate datasets (default: 'time').")
    merge_parser.add_argument("--pyramids", action="store_true", help="Generate multiscale pyramids for merged groups.")
    merge_parser.add_argument("--pyramid-min-size", type=int, default=64, dest="pyramid_min_size", help="Minimum tile size at the coarsest pyramid level (default: 64).")
    merge_parser.add_argument("--write-threads", type=int, default=4, dest="write_threads", help="Number of threads for writing.")

    # 6. Explore / Serve subcommand
    explore_parser = subparsers.add_parser("explore", aliases=["serve"], help="Launch interactive visual web explorer for Zarr store on ip:port")
    explore_parser.add_argument("store", help="Path to Zarr store or run directory to explore.")
    explore_parser.add_argument("--host", default="0.0.0.0", help="Host IP address to bind (default: 0.0.0.0 for remote access).")
    explore_parser.add_argument("--port", "-p", type=int, default=8080, help="Port number (default: 8080).")
    explore_parser.add_argument("--open-browser", action="store_true", help="Open default web browser automatically.")

    # 4. QC subcommand
    qc_parser = subparsers.add_parser("qc", help="Run Quality Control checks on an existing Zarr store")
    qc_parser.add_argument("store", help="Path to the Zarr store or run directory to check.")
    qc_parser.add_argument("-g", "--group", default=None, help="Check only a specific group (e.g. 'surface').")
    qc_parser.add_argument("--nan-threshold", type=float, default=0.05, dest="nan_threshold",
                           help="NaN fraction threshold for WARN (default: 0.05 = 5%%).")

    args = parser.parse_args()

    if args.command == "convert":
        try:
            run_date = datetime.strptime(args.run, "%Y%m%d%H")
        except ValueError:
            logger.error("Invalid run date format: %s. Expected YYYYMMDDHH (e.g. 2026030100)", args.run)
            sys.exit(1)

        converter = NWPConverter(
            output_dir=args.output,
            config_dir=args.config,
            dask_workers=args.dask_workers,
            dask_threads=args.dask_threads,
            chunk_time=args.chunk_time,
            read_threads=args.read_threads,
            write_threads=args.write_threads,
            dashboard_address=args.dashboard_address,
            use_pyramids=args.pyramids,
            pyramid_min_size=args.pyramid_min_size,
            run_qc=args.run_qc,
        )

        input_target = args.file or args.input
        if not input_target:
            logger.error("Either --input or --file must be specified.")
            sys.exit(1)

        crop_bbox = None
        if args.crop_bbox:
            try:
                crop_bbox = parse_bounding_box(args.crop_bbox)
            except ValueError as err:
                logger.error("Invalid --crop/--bbox argument: %s", err)
                sys.exit(1)

        ok = converter.convert(
            input_target=input_target,
            model=args.model,
            run_date=run_date,
            fmt=args.fmt,
            dt_hours=args.dt_hours,
            dry_run=args.dry_run,
            crop_bbox=crop_bbox,
            incremental=args.incremental,
        )
        sys.exit(0 if ok else 1)

    elif args.command == "what":
        store = open_store(args.store)
        store.what(
            details=args.details,
            sortfields=args.sortfields,
            stdout=args.stdout,
            verbose=args.verbose,
        )

    elif args.command == "merge":
        from meteo2zarr.core.merger import ZarrMerger
        merger = ZarrMerger(
            use_pyramids=args.pyramids,
            pyramid_min_size=args.pyramid_min_size,
            write_threads=args.write_threads,
        )
        ok = merger.merge(
            stores=args.stores,
            output_dir=args.output,
            dim=args.dim,
        )
        sys.exit(0 if ok else 1)

    elif args.command in ("explore", "serve"):
        from meteo2zarr.web.explorer import launch_explorer
        launch_explorer(
            store_path=args.store,
            host=args.host,
            port=args.port,
            open_browser=args.open_browser,
        )

    elif args.command == "qc":
        store = open_store(args.store)
        reports = store.qc(
            group=args.group,
            nan_warn_threshold=args.nan_threshold,
            print_report=True,
        )
        overall_ok = all(r.passed for r in reports.values())
        sys.exit(0 if overall_ok else 1)

    elif args.command == "plot":
        store = open_store(args.store)
        store.plot(
            field=args.field,
            wu=args.wu,
            wv=args.wv,
            timestep=args.timestep,
            group=args.group,
            plot_method=args.plot_method,
            colormap=args.colormap,
            minmax=args.minmax,
            levelsnumber=args.levelsnumber,
            center_cmap_on_0=args.center_cmap_on_0,
            zoom=args.zoom,
            vector_plot_method=args.vpm,
            vectors_subsampling=args.vectors_subsampling,
            title=args.title,
            savefig=args.savefig,
            dpi=args.fd,
        )


if __name__ == "__main__":
    main()
