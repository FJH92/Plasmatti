# The Plasmatti project file (`.plasmatti.json`)

Plasmatti saves each processed run as a project file, `Project.plasmatti.json`, in the output folder. The file holds everything needed to calculate the results again: the instrument readings as they were imported, the role and preparation of every measurement, the wavelength settings, the calculation rules, and a log of the user's decisions. Opening the file in Plasmatti gives the same results without the original instrument files.

This page describes the file of Plasmatti 1.0.0 (schema `plasmati-project-2`). The test `tests/test_project_file_doc.py` checks that every field described here is the field the program writes, and the other way round.

## General rules

* The file is JSON in UTF-8. It contains data only: Plasmatti never runs code from a project file.
* Numbers are plain JSON numbers. Missing values are `null`; NaN and infinity are never written.
* Concentrations are in mg/L of the measured solution unless the field name says otherwise (`dl_mg_kg` is in mg/kg).
* Measurements are identified by their `sequence` number: the order of measurement in the run, starting at 1.
* A wavelength (channel) is written as element, wavelength in nm with three decimals, and view, for example `Ca 317.933 axial`. The view is `axial`, `radial` or `unknown`.
* Times written by Plasmatti are in UTC, ISO 8601 (`2026-12-18T04:29:12.603237+00:00`). Times copied from the instrument keep the instrument's own format.
* The file is written to a temporary file first and then moved into place, so a failed save never leaves a cut-off project.
* Fields that Plasmatti does not know are not dropped: they are kept in `extra_fields`, and a note says so.
* `source_paths` and the `source` of each reading are the full paths of the files on the computer where the run was imported. Remove or shorten them before sharing a project file if the paths are private.

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema` | text | Version of the file layout: `plasmati-project-2`. Files of the earlier layout `plasmati-project-1` are converted when opened. Earlier files are named `.plasmati.json`, and Plasmatti opens them too. |
| `app_version` | text | Version of Plasmatti that wrote the file, for example `1.0.0`. |
| `citation` | text | How to cite Plasmatti. |
| `project` | object | The project: the fields described in the next section. |

## `Project`: the run (`project`)

| Field | Type | Meaning |
|---|---|---|
| `readings` | list of objects | Every imported measurement of every wavelength: see `Reading`. |
| `assignments` | object | One entry per measurement, keyed by its sequence number as text (`"1"`, `"2"`): see `Assignment`. |
| `channels` | object | One entry per wavelength, keyed by the wavelength name: see `ChannelSetting`. |
| `settings` | object | Calculation rules and run information: see `RunSettings`. |
| `source_paths` | list of text | Full paths of the imported files. |
| `demo` | true or false | True for the built-in demonstration sessions. |
| `source_warnings` | list of text | Messages from the import: which file was read, replicate counts, autosampler matching. |
| `source_manifest` | list of objects | One entry per imported file: `path` (file name) and `sha256` (checksum of the file's bytes), so that the original files can be recognized later. |
| `method_recognition` | object | How the preference order and limits of the wavelengths were found: `status` (for example `MASTER` for the limit table), where they came from (`source`, for example `Own limit table` or `No limit table`), `label`, `source`, the evidence and the candidate method tables that were compared. |
| `standards_recognition` | object | How the standards were recognized: counts of `recognized` and `unresolved` standards, and per standard its sequence, name, elements and the evidence used. |
| `automatic_run` | object | State of the run identification: a `signature` of the inputs, the user's `overrides` and acknowledgements, `events`, `saved_standards` (the concentrations of the standards when the project was opened, so that a changed method library does not change its results), and `last_check` (whether the run was ready, its open issues, the counts of each role, and checksums of the method, the sources and the acknowledged items). |
| `method_notes` | list of text | Notes on the limit table or method table that was applied. |
| `method_element_order` | list of text | Order of the elements in the outputs. |
| `source_comparison` | object | Comparisons between sources of the same run (for example the replicate file and an AVG+STDEV workbook) and, for exports of other instruments, the recognized export layout (`export_profile`). |
| `decision_log` | list of objects | Every decision, in order. Each entry has an `action` (for example `preparation_confirmed`, `calculation_rules`, `master_table_applied`), a UTC `time`, and the values that were decided, with the reason where one was given. |
| `migration_notes` | list of text | Notes written when the file was opened from an older layout or with unknown fields. |
| `extra_fields` | object | Further information that is not part of a fixed field: `dissolution_file` (the dissolution file that gave the masses of solid samples), `spectral_windows` (wavelengths worked out again with another integration window), `calibration_readback` (per wavelength, the instrument's calibration standards without the blank as pairs of the nominal concentration and the concentration read back on the instrument's line, taken from the instrument database), `calibration_failed` (the wavelengths where the instrument has no rising calibration line; their results are not calculated), `calibration_corrections` (per element with a corrected calibration: the calibration standards that were left out, the new lines, and the values of the instrument before the change), and saved fields that this version does not know. |

## `Reading`: one measurement of one wavelength (`readings`)

| Field | Type | Meaning |
|---|---|---|
| `sequence` | whole number | Order of the measurement in the run, starting at 1. |
| `position` | whole number | Autosampler position. |
| `sample_id` | text | Name of the measurement, as used by Plasmatti. |
| `channel` | text | Wavelength, for example `Ca 317.933 axial`. |
| `replicates` | list of numbers | Concentrations of the single replicates, mg/L, as exported. Empty when the export has only the mean. |
| `instrument_mean` | number or null | Mean concentration reported by the instrument, mg/L. |
| `instrument_sd` | number or null | Standard deviation reported by the instrument, mg/L. |
| `instrument_rsd` | number or null | Relative standard deviation reported by the instrument, %. |
| `instrument_error` | text | Error or status text of the instrument for this measurement (for example saturation); empty when there is none. A reading with an error has no usable value. |
| `source` | text | Full path of the file the reading came from. |
| `acquisition_time` | text | Time of the measurement, as the instrument wrote it. |
| `replicate_times` | list of text | Time of each replicate, as the instrument wrote it. |
| `exported_replicate_count` | whole number | Number of replicates the export contains for this reading. |
| `calibration_mean` | number or null | The instrument's calibration concentration (mg/L in the measured solution) when the export gives it beside a concentration that already includes a dilution or weight factor applied by the instrument. |
| `sequence_inferred` | true or false | True when the sequence number was not in the file and was taken from the order of the records. |
| `mapped_sample_id` | text | Name of the measurement in the autosampler file, when one was used. |
| `summary_source` | text | Path of the summary file (for example an AVG+STDEV workbook) that supplied the mean and SD, when one did. |
| `import_notes` | list of text | Notes on how this reading was read or converted. |
| `instrument_sample_id` | text | The instrument's own name of the measurement, kept when the user renamed it in Plasmatti. |

## `Assignment`: role and preparation of one measurement (`assignments`)

| Field | Type | Meaning |
|---|---|---|
| `sequence` | whole number | Order of the measurement in the run. |
| `position` | whole number | Autosampler position. |
| `sample_id` | text | Name of the measurement. |
| `role` | text | `Sample`, `Standard`, `Sample blank`, `Standard blank`, `Both blanks`, `Drift solution` or `Ignore`. |
| `standard_level` | number or null | Concentration of a standard, mg/L. Null for other roles. |
| `standard_element` | text | Elements contained in a standard, for example `Ca,Cu,Fe`. `?` means not yet known; `*` means all elements. |
| `report_name` | text | Name used for the sample in the outputs; empty means `sample_id`. |
| `report` | true or false | Whether the measurement appears in the outputs. |
| `dilution` | number | Dilution factor of the measured solution (1 = undiluted). |
| `mass_g` | number or null | Weighed mass of a solid sample, g. |
| `volume_ml` | number or null | Final volume of the digested solid sample, mL. |
| `moisture_pct` | number or null | Moisture of a solid sample, %, used only for dry-basis reporting. |
| `standard_multipliers` | object | Per element, a factor for a standard whose elements are not all at `standard_level` (the element's concentration is `standard_level` × factor). Empty when all are at the same level. |
| `scope_source` | text | Where the elements of a standard came from (for example the sample name, the instrument export, or the user). |
| `standard_overrides` | object | Per element, the user's choice of the `low` or `high` standard for this sample, used only with the one-standard correction. |
| `replicate_exclusions` | object | Per wavelength, the choice of replicates that was made by hand for this sample: `replicates` (the numbers, from 1, that are not used; an empty list means that all replicates are used) and `reason`. At least three replicates remain. For that result, the outlier test (Grubbs' or Dixon's) is not used. Each change is also written to `decision_log` (`replicate_exclusion`). |
| `preparation_source` | text | Where the preparation values came from (for example a preparation table, the sample names, or the user). Empty means not yet confirmed. |

## `ChannelSetting`: one wavelength (`channels`)

| Field | Type | Meaning |
|---|---|---|
| `channel` | text | Wavelength, for example `Ca 317.933 axial`. |
| `preference_order` | whole number or null | 1 = preferred wavelength of the element, 2 = second choice; null when the limit table has no preference. |
| `dl_mg_l` | number or null | Limit of the wavelength in the measured solution, mg/L. |
| `dl_mg_kg` | number or null | Limit stored in the limit table for solids, mg/kg. Used for solids calibrated with solid standards, and to recalculate older projects saved with the stored-limit rule (`limit_policy` = `lab_stored`). |
| `manual_select` | true or false | True when the user chose this wavelength for its element. |
| `enabled` | true or false | False when the user excluded the wavelength. |
| `limit_kind` | text | Kind of limit: `LOQ` (limit of quantification) or `DL` (detection limit). |
| `limit_source` | text | Where the limit was read: table, sheet, row and column. |
| `limit_source_sha256` | text | Checksum of the file the limit was read from. |

## `RunSettings`: calculation rules and run information (`settings`)

| Field | Type | Meaning |
|---|---|---|
| `sample_type` | text | `Liquid`, `Solid` or `Solid calibrated` (a solid measured against solid standards, whose concentrations are already in mg/kg). |
| `project` | text | Name of the project or run. |
| `requester` | text | Who asked for the analysis. |
| `method` | text | Name of the limit table or method table applied. |
| `rsd_limit` | number | Not used. Kept so that project files of earlier versions still open. |
| `relative_preference_tolerance` | number | Margin for keeping the preferred wavelength when it is chosen with the standards measured with the samples, as a fraction (0.10 = 10 %): the preferred wavelength is used unless its score is worse than the best second choice by more than this. |
| `high_standard_boundary_fraction` | number | With the one-standard correction: the low standard is used when the reading is at most this fraction of the high standard's concentration (default 0.50). |
| `auto_filter` | true or false | True: outlying replicates are tested and can be removed. False: all replicates are kept. |
| `statistics_basis` | text | `instrument_when_unfiltered`: the instrument's own mean and SD are used unless a replicate was removed. `exported_replicates` is kept only to recalculate older projects. |
| `limit_policy` | text | `sample_specific`: the limit of a solid is calculated for each sample from its mass and volume. `lab_stored` is kept only to recalculate older projects. |
| `dilution_limit_policy` | text | `scale_with_dilution`: the limit is multiplied by the dilution. `as_supplied` is kept only to recalculate older projects. |
| `boundary_policy` | text | With the one-standard correction, when both standards give an acceptable result: `review` (the user chooses) or `legacy_low_first` (the low standard, as in older projects). |
| `sample_type_source` | text | Where the sample type came from (for example the run folder name or the user). Empty means not yet confirmed. |
| `reporting_basis` | text | Solids: `as_weighed` (default) or `dry` (uses the moisture of each sample). |
| `correction_model` | text | `two_point`: calibration line through the blank, the low and the high standard (default). `single_standard`: one standard, chosen by the size of the reading. `instrument`: no correction; the instrument's results are used and the blanks and standards are only checked. `candidates`: one standard, the user asked when unclear (older projects only). |
| `replicate_rule` | text | `grubbs`: Grubbs' test at 95 %, two-sided (four to thirty replicates; default); `dixon`: Dixon's Q test at 95 % (four to ten replicates). Either removes at most one outlying replicate, only for results at or above the limit. |
| `channel_score` | text | How the wavelength of each element is chosen: `calibration` (default; smallest average error in % of the calibration standards read back on the instrument's line, among the wavelengths with a value for at least half of the samples; `percent` is used when the file has none), `percent` (standards measured with the samples, average error in %) or `mg_l` (standards measured with the samples, average error in mg/L). |
| `report_unit` | text | Unit of the reported results, for example `mg/L`, `µg/L`, `mg/kg`, `mg/100 g`, `% (w/w)`. Empty means mg/L for liquids and mg/kg for solids. |
| `method_source` | text | `master`: preference order and limits from the limit table of the user, or from the built-in one for a demo (default). `method_table`: from the run's own method table. |
