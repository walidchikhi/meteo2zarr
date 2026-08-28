# Configuration Reference

`meteo2zarr` configuration files are stored in `src/meteo2zarr/config/` (or a custom directory supplied to `ConfigLoader`).

## 1. Group Definitions (`zarr_groups.json`)

Defines how variables are partitioned into Zarr stores based on parameter names and vertical level types:

```json
{
    "description": "Zarr group configuration for NWP models",
    "groups": {
        "surface": {
            "description": "Surface parameters (2m, 10m, mean sea level)",
            "match": {
                "level_types": ["surface", "height", "meanSea"],
                "exclude": ["RR3h", "RR6h", "RR12h", "RR24h", "tmin", "tmax"]
            }
        },
        "model_levels": {
            "description": "Fields on model hybrid levels (S*)",
            "match": {
                "level_types": ["model_level"]
            }
        },
        "alt_pressure": {
            "description": "Isobaric pressure levels (P*)",
            "match": {
                "level_types": ["isobaric"]
            }
        },
        "alt_pv": {
            "description": "Potential vorticity levels (V*)",
            "match": {
                "level_types": ["pv"]
            }
        },
        "daily": {
            "description": "Daily aggregated diagnostics",
            "match": {
                "parameters": ["tmin", "tmax"]
            }
        }
    }
}
```

## 2. Model Levels & Height Mapping (`model_levels.json`)

Contains standard atmosphere heights (SUSTA) in meters above ground for vertical model levels (e.g. 90 levels for AROME L90):

```json
{
    "description": "SUSTA - Standard Atmosphere Heights in meters above ground for model levels (L90)",
    "levels_count": 90,
    "unit": "m",
    "heights": {
        "1": 34461.1214,
        "2": 23450.1477,
        "45": 3727.489,
        "89": 16.7609,
        "90": 5.0015
    }
}
```

## 3. FA Definitions (`fa_definitions.json`)

Defines mappings from FA field identifiers to CF-compliant variable names, formulas, and units:

```json
{
    "fields": {
        "SURFTEMPERATURE": {
            "shortname": "ts",
            "unit": "Celsius",
            "formula": "x - 273.15",
            "desc": "Surface Temperature"
        },
        "CLSTEMPERATUR": {
            "shortname": "2t",
            "unit": "Celsius",
            "formula": "x - 273.15",
            "desc": "2m Temperature"
        }
    },
    "levels": {
        "P": { "type": "isobaric", "unit": "hPa", "factor": 0.01 },
        "S": { "type": "model_level", "unit": "level_index", "factor": 1 },
        "H": { "type": "height", "unit": "m", "factor": 1 },
        "V": { "type": "pv", "unit": "PVU", "factor": 0.001 }
    }
}
```

## 4. Quality Control Bounds (`quality_checks_bounds.json`)

Defines physical bounds and missing value thresholds evaluated by `meteo2zarr qc`:

```json
{
    "bounds": {
        "2t": { "min": -90.0, "max": 60.0, "unit": "Celsius" },
        "ts": { "min": -90.0, "max": 80.0, "unit": "Celsius" },
        "ws10": { "min": 0.0, "max": 150.0, "unit": "m/s" },
        "pmsl": { "min": 850.0, "max": 1100.0, "unit": "hPa" }
    },
    "nan_warn_threshold": 0.05,
    "fail_on_all_nan": true
}
```
