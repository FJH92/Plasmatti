# The method library and your own limit table

Plasmatti takes the preference order of the emission lines and the reporting limit (LOQ) of each line from the limit
table of the laboratory. This file describes how a laboratory uses its own table.

## Without a limit table

The limits depend on the instrument, the method and the sample preparation, so Plasmatti does not assume them. A run
without a limit table is calculated in full, but its results have no reporting limit. None of them is reported as "<",
and each one has the status "no reporting limit". A result needs attention when its RSD after subtraction of the blank
is above 10 % or when it is zero or negative, because these results may be below the limit of the instrument. The test for outlying replicates is not applied, because it is used only
for results at or above the limit. Each element uses the emission line that agrees best with the standards.

## The built-in limit table

The package contains one limit table (`src/plasmatti/data/method_library.json`). Its values are **examples**: the
limits and the preference order were set for one PerkinElmer Optima ICP-OES and are not valid for another
instrument, method or sample preparation. Plasmatti uses them **only for the demos**. When a project that an earlier
version saved with these example limits is opened, they are removed and a message says so. The results of every run
name the table that was used.

## Your own limit table

There are two ways to use your own limits.

1. **For one run.** In step 4 (Calculation rules), click "Add your limit table", choose the file (XLS, XLSX or CSV)
   and then "Only this run". "Save an empty table" writes a CSV file with the emission lines of the run, in which
   you fill in your limits. On the command line: `--method FILE`.
2. **For every run.** Choose "Every run" in the same window, or make your own library file once on the command line:

   ```
   plasmatti library --make "my limits.csv"
   ```

   This writes `method_library.json` to Plasmatti's settings folder: `%APPDATA%\Plasmatti\` on Windows,
   `$XDG_CONFIG_HOME/Plasmatti/` or `~/.config/Plasmatti/` elsewhere. When this file exists, Plasmatti uses it
   for every run, and the results name it "Own limit table". The environment variable
   `PLASMATTI_LIBRARY` can name another file. `plasmatti library` shows which file is used. To stop using
   it, move or remove the file. An existing file is never replaced: move it first to make a new one.

The library file stays on your computer; it is not part of the package or the repository.

## The limit table as CSV

One row per emission line and view:

| Column | Content |
|---|---|
| `channel` | element, wavelength in nm and view, e.g. `Ca 317.933 axial` |
| `preference_order` | 1 for the preferred line of the element, 2 for the second choice, and so on (may be empty) |
| `dl_mg_l` | the limit in mg/L of the measured solution |
| `dl_mg_kg` | the limit in mg/kg (optional; Plasmatti calculates the limit of each solid sample from its mass, volume and dilution) |
| `limit_kind` | `LOQ`, `LOD` or `DL` |

A WinLab32 method workbook (XLS or XLSX) with a row of wavelengths, a row of element symbols, a row of preference
numbers above them and a row labelled with the limit in mg/L is also read.

## The library file (JSON)

`plasmatti library --make` writes this file; it can also be edited by hand. The keys:

| Key | Content |
|---|---|
| `schema_version` | 1 |
| `master_id` | the `id` of the table that gives the limits for every run |
| `methods` | the tables: `id`, `label`, `table_name` (the name shown in the results), `source`, `sha256` and `channels` (the rows above, with `manual_select`, `enabled`, `limit_source` and `limit_source_sha256`) |
| `standard_groups` | optional: multi-element standards recognised by name, each with `name`, `aliases`, `elements` and `nominal_multipliers` (a factor per element whose concentration differs from the nominal one) |

Tables other than the `master_id` table are used only when the calculation rules are set to take the limits from
the run's own method table, which is recognised from the folder and file names of the run.
