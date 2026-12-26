# Your own limit table

The limit (LOQ) is the lowest concentration that can be measured well. It depends on the instrument, the wavelength, the
method and the sample preparation, so Plasmatti does not know it. This page describes how you add your own limits.

## Without limits

Plasmatti calculates all results, but it cannot show which ones are below the limit. The test for outlying replicates is
used for every result. A result is marked if its RSD after subtraction of the blank is above 10 %, or if it is zero or
negative, because such a result can be below the limit of the instrument. Each element uses the wavelength with the smallest
error of the standards.

## Add your limits in the program

In Step 4, click "Save an empty table". Plasmatti writes a CSV file with the wavelengths of the session. Fill in your limits,
and then click "Add my limit table". You can use the table only for this session or always. Later, "Change table" uses
another table, and "Remove" calculates without limits.

## Add your limits on the command line

For one session, use `--method FILE`. To use a table always:

```
plasmatti library --make "my limits.csv"
```

This writes the file `method_library.json` in the settings folder of Plasmatti: `%APPDATA%\Plasmatti\` on Windows, and
`$XDG_CONFIG_HOME/Plasmatti/` or `~/.config/Plasmatti/` on other systems. The environment variable `PLASMATTI_LIBRARY` can name
another file. `plasmatti library` shows which file is used. The command does not replace an existing file. Move it first if you
want to make a new one. The window renames the old file and does not delete it. The file stays on your computer.

## The example limits of the demos

The package contains one limit table (`src/plasmatti/data/method_library.json`). Its values are examples from one instrument and
are not valid for another instrument, method or sample preparation. Plasmatti uses them only for the demos. If an earlier
version saved a project with these limits, they are removed when the project is opened, and a message tells you.

## The limit table as CSV

One row for each wavelength and view:

| Column | Content |
|---|---|
| `channel` | element, wavelength in nm and view, e.g. `Ca 317.933 axial` |
| `preference_order` | 1 for the preferred wavelength of the element, 2 for the second choice, and so on (may be empty) |
| `dl_mg_l` | the limit in mg/L of the measured solution |
| `dl_mg_kg` | the limit in mg/kg (optional; Plasmatti calculates the limit of each solid sample from its mass, volume and dilution) |
| `limit_kind` | `LOQ`, `LOD` or `DL` |

A WinLab32 method workbook (XLS or XLSX) with a row of wavelengths, a row of element symbols, a row of preference
numbers above them and a row labeled with the limit in mg/L is also read.

## The library file (JSON)

`plasmatti library --make` writes this file; it can also be edited by hand. The keys:

| Key | Content |
|---|---|
| `schema_version` | 1 |
| `master_id` | the `id` of the table that gives the limits |
| `methods` | the tables: `id`, `label`, `table_name`, `source`, `sha256` and `channels` (the rows above, with `manual_select`, `enabled`, `limit_source` and `limit_source_sha256`) |
| `standard_groups` | optional: multi-element standards recognized by name, each with `name`, `aliases`, `elements` and `nominal_multipliers` (a factor per element whose concentration differs from the nominal one) |

Tables other than the `master_id` table are used only when the calculation rules are set to take the limits from
the run's own method table, which is recognized from the folder and file names of the run.
