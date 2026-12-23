i
# CORDEX Quality Checker

## Description

`cordex_qc.py` is a Python tool designed to perform quality control (QC) of post-processed regional climate simulations following the CORDEX-CMIP6 framework.

The tool verifies the availability, integrity, temporal consistency and physical characteristics of NetCDF files generated during post-processing.

Its main features are:

- Verification of expected variables according to the CORDEX data request.
- Detection of missing, empty and duplicated NetCDF files.
- Validation of metadata and temporal consistency.
- Physical consistency checks using sampling or full data analysis.
- Generation of quality control reports in JSON format.
- Combined analysis of hourly (`1hr`) and daily (`day`) frequencies.
- Automatic generation of a CSV file containing variables that need to be reprocessed.
- Parallel processing and memory-controlled data reading.

The application does not require a database or an internet connection. Each execution independently analyses the requested files.

## Requirements

- Python >= 3.9
- NumPy
- netCDF4

Install the required Python packages:

```bash
pip install -r requirements.txt
```

Alternatively:

```bash
pip install numpy netCDF4
```

## Directory structure

The tool assumes the following CORDEX output directory structure:

```text
BASE_DIRECTORY/
├── 1hr/
│   ├── tas/
│   │   └── v20240806/
│   │       └── tas_*.nc
│   └── pr/
│       └── v20240806/
│           └── pr_*.nc
├── day/
│   ├── tas/
│   │   └── v20240806/
│   │       └── tas_*.nc
│   └── pr/
│       └── v20240806/
│           └── pr_*.nc
├── 6hr/
├── mon/
└── fx/
```

For time-dependent variables, each NetCDF file is expected to contain the results corresponding to one month.

## Configuration files

### Variables configuration

The CSV file containing the requested variables and their metadata can be specified using the `--csv` argument.

The CORDEX-CMIP6 data request (`data-request.csv` or `datasets.csv`) can be used, provided that it contains the required columns.

Mandatory columns:

- `out_name`
- `frequency`

Additional metadata, when available:

- `units`
- `cell_methods`
- `valid_min`
- `valid_max`
- `ok_min_mean_abs`
- `ok_max_mean_abs`

The default configuration file is `config/variables.csv`, relative to the script directory.

### Physical limits

The optional file `config/qc_limits.csv` defines additional physical limits for the variables.

Its structure is:

```csv
variable,units,min,max
```

An alternative file can be specified using `--limits`.

Physical range checks are disabled when the NetCDF units do not match the expected units.

## Quality control levels

| Level | Description |
|---|---|
| 0 | Verification of file availability, file size and duplicates. |
| 1 | Level 0 plus metadata and temporal consistency checks. |
| 2 | Level 1 plus physical consistency checks using sampling, with automatic escalation to full analysis when physical anomalies are detected. |
| 3 | Level 1 plus full physical analysis of all data values. |

Level 2 is recommended for large regional climate simulations because it provides a balance between quality control coverage and computational cost.

Direct comparisons of `standard_name`, `long_name`, `cell_methods` and spatial coordinates against the CSV metadata are disabled in this version. The temporal coordinate is still validated.

## Usage

### 1. Analyse a single frequency

```bash
python cordex_qc.py \
    --base /path/to/CORDEX/output \
    --csv datasets.csv \
    --frequency 1hr \
    --start 1961-01 \
    --end 1961-12 \
    --level 2
```

Supported individual frequencies:

- `1hr`
- `6hr`
- `day`
- `mon`
- `fx`

Start and end dates are inclusive and must follow the `YYYY-MM` format. They are not required for fixed fields (`fx`).

### 2. Analyse hourly and daily frequencies

```bash
python cordex_qc.py \
    --base /path/to/CORDEX/output \
    --csv datasets.csv \
    --frequency 1hr day \
    --start 1961-01 \
    --end 1961-12 \
    --level 2 \
    --report qc_report.json
```

Both frequencies are processed sequentially and their results are included in a single JSON report.

### 3. Generate a CSV file for reprocessing

```bash
python cordex_qc.py \
    --base /path/to/CORDEX/output \
    --csv datasets.csv \
    --frequency 1hr day \
    --start 1961-01 \
    --end 1961-12 \
    --level 2 \
    --report qc_report.json \
    --original-csv CORDEX_CMIP6_variables.csv \
    --reprocess-csv CORDEX_CMIP6_variables_reprocess.csv
```

This execution generates:

- A complete quality control report in JSON format.
- A filtered CSV file containing variables with at least one `ERROR` or `MISSING` status at either frequency.

The generated CSV preserves the columns, metadata and row order of the original CSV file.

Variables with only `WARNING` status are not included.

## Command-line arguments

| Argument | Description | Default |
|---|---|---|
| `--base` | CORDEX output base directory | Required |
| `--frequency` | Single frequency or `1hr day` | Required |
| `--csv` | CORDEX variables and metadata CSV | `config/variables.csv` |
| `--start` | Initial month (YYYY-MM) | - |
| `--end` | Final month (YYYY-MM) | - |
| `--level` | Quality control level (0-3) | `2` |
| `--version` | CORDEX version directory | `v20240806` |
| `--limits` | Physical limits CSV | `config/qc_limits.csv` |
| `--workers` | Number of parallel worker processes | `1` |
| `--samples` | Number of temporal samples in level 2 | Frequency-dependent |
| `--block-mb` | Target working-memory budget for data blocks (MB) | `32` |
| `--min-age` | Minimum file age in seconds | `300` |
| `--no-escalate` | Disable automatic escalation to full analysis | Disabled |
| `--report` | Output JSON report | `qc_report.json` |
| `--original-csv` | Original CSV used for reprocessing selection | Value of `--csv` |
| `--reprocess-csv` | Generate a filtered CSV (requires `1hr day`) | Disabled |

The complete list of available arguments can be displayed using:

```bash
python cordex_qc.py --help
```

## Output report

For each variable, frequency and period, the JSON report includes:

- Variable name.
- Frequency.
- Month.
- NetCDF file path.
- Quality control status.
- Detected issues.
- Calculated statistics, depending on the selected QC level.

### Quality control status

| Status | Description |
|---|---|
| `OK` | All executed checks passed. |
| `WARNING` | Potential anomalies requiring further inspection. |
| `ERROR` | Critical problems detected. |
| `MISSING` | Expected NetCDF file not found. |
| `DUPLICATE` | Multiple NetCDF files found for the same variable and period. |
| `PENDING` | Recently modified files or files modified during analysis. |

### Physical statistics

For quality control levels 2 and 3, the report may include:

- Minimum and maximum values.
- Mean and standard deviation.
- Number of valid and masked values.
- Number of NaN and infinite values.
- Percentage of missing values.
- Number of values outside the configured physical limits.
- Fraction of the dataset analysed.
- Selected temporal sample indices.
- Analysis mode (`sample` or `full`).

## Performance considerations

For large CORDEX simulations, the recommended starting configuration is:

```bash
--level 2 --workers 2 --block-mb 32
```

By default, level 2 selects:

- 8 temporal samples for hourly variables (`1hr`).
- 5 temporal samples for six-hourly variables (`6hr`).
- 3 temporal samples for daily variables (`day`).

If physical anomalies are detected during sampling, the program automatically performs a full analysis of the corresponding variable and file.

This behaviour can be disabled using:

```bash
--no-escalate
```

The program reads NetCDF data in blocks to reduce memory consumption. The number of workers should be adjusted according to the available memory, CPU resources and shared filesystem performance.

Since no database or persistent cache is used, files are analysed again during every execution.

## Exit codes

| Code | Description |
|---|---|
| 0 | Execution completed without errors, missing, duplicated or pending files. Warnings may be present. |
| 1 | Errors, missing, duplicated or pending files were detected. |
| 2 | Invalid arguments, configuration errors or report generation errors. |

## Version

Current version: **1.2.0**


