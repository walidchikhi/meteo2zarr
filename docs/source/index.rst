.. meteo2zarr documentation master file

meteo2zarr Documentation
========================

**meteo2zarr** is a meteorological data processing engine and CLI utility designed to convert raw Numerical Weather Prediction (NWP) model outputs (FA, LFA, GRIB1, GRIB2) into cloud-optimized, multidimensional Zarr stores. It provides parallel ingestion, automatic precipitation decumulation, multi-group spatial-temporal partitioning, interactive web exploration, and publication-ready cartographic visualization.

.. toctree::
   :maxdepth: 2
   :caption: User Guide

   installation
   quickstart
   conversion
   inspection
   merging
   reading
   plotting
   explorer
   configuration

.. toctree::
   :maxdepth: 2
   :caption: API Reference

   api

.. toctree::
   :maxdepth: 1
   :caption: Architecture & Design

   architecture
   faq
