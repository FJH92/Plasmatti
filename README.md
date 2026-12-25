# Plasmatti

**Current version:** v1.0.0
**Program:** the package `src/plasmatti/`

Plasmatti is an open-source Python desktop application for automated post-acquisition processing of inductively coupled plasma optical emission spectrometry (ICP-OES) data.

Plasmatti is the second application in a series of open-source tools for laboratory data processing. The first, [Elementti](https://github.com/FJH92/Elementti), processes and visualizes SEM-EDS elemental maps.

## Citation

The article describing Plasmatti is in preparation. Until it is published, please cite:

Jafarihonar, F., Bezerra, L., & Vainio, E. Plasmatti: An open-source desktop application for automated processing of ICP-OES data. Manuscript in preparation, 2026. https://github.com/FJH92/Plasmatti

## Overview

In many laboratories, ICP-OES results are produced afterwards in a spreadsheet: the blank is subtracted, standards measured before and after the samples are used to correct for drift, one emission line is chosen per element, deviating replicates are removed, and the concentration is converted to the reporting basis with the dilution and, for solids, the sample mass and final volume. With many samples and elements, this is time-consuming, error-prone, and difficult to trace.

Plasmatti carries out these steps through a guided wizard that needs no programming, records every decision, and explains each result in words and formulas. Routine steps are automatic, while information that cannot be determined from the data is not guessed but asked from the user as a question.

## Main features

* read one day directly from the WinLab32 instrument database (`results.mdb`) of a PerkinElmer Optima, which is recommended because it also holds the calibration standards, or its replicate reports (CSV and text-based PDF)
* import the exports of other instruments' software: Agilent ICP Expert, Thermo Qtegra and Teledyne Leeman Prodigy are recognised, any other layout is described once in a column dialog and remembered (see below)
* find and recognize the autosampler file and the dissolution file of a session by their content
* compare calibration and sample concentrations so that no dilution or mass factor is applied twice
* never turn instrument errors, such as saturated readings, into numbers
* identify every measurement as blank, standard, sample, or rinse, and ask numbered questions in plain sentences when it cannot
* fill in dilutions, masses, and final volumes from sample names or the dissolution file, with their source
* correct for drift for each sample by interpolating the blank and the standards measured before and after the samples
* choose the emission line and view of each element with the calibration standards read back on the instrument's calibration line (default, instrument database only), or with the check standards measured before and after the samples and the preference order of the limit table; every line is shown with the numbers that decided the choice
* report the instrument's own results without correction, with the blanks and standards used only as a quality check, if this is chosen
* report every dilution of a sample and mark the recommended one for each element with a star (★)
* treat outlying replicates with Grubbs' test (default) or Dixon's Q test (both 95 %), applied once and only to results at or above the limit
* exclude replicates of a sample by hand, with a reason saved in the project (this replaces the outlier test for that result)
* calculate results on another emission line when the chosen one has no value, if the two lines agree
* report liquids in mg/L and solids in mg/kg, optionally on a dry basis
* compare each result with its reporting limit (LOQ) and mark results above the highest standard or corrected with a deviating standard
* show the results as a colored grid, with a step-by-step explanation of every result
* export a review workbook, a report workbook, a Word report with every rule and calculation, a detailed calculations workbook, and a project file
* calculate every reported result a second time during export, with a separate implementation of the formulas, and compare it with the program's result
* reopen and recalculate saved projects, for example when masses or dilutions are corrected
* use your own limit table, for one run or for every run (see `docs/method_library.md`). Without it, the concentrations are calculated without reporting limits. The built-in limit table holds example values and is used only for the demos
* run from the command line without PySide6
* create a standalone Windows executable
* load two built-in synthetic demonstration sessions (liquid and solid)

## Repository contents

* `src/plasmatti/` – the program, as a Python package (see "Layout of the package" below)
* `src/plasmatti/data/` – the built-in limit table (example values, for the demos only), the logo, and the demonstration sessions
* `tools/make_vendor_demos.py` – writes the invented demonstration exports of other instruments
* `docs/project_file.md` – description of the project file, field by field
* `docs/threshold_tests.md` – the thresholds of the calculation rules tested on archived instrument runs
* `docs/time_estimate.md` – the estimated time of processing a session by hand
* `docs/method_library.md` – how to use your own limit table, and what the built-in one is for
* `examples/real/` – a real ICP-OES run (anonymised) with its processing by hand and by Plasmatti (see its README.txt)
* `tests/` – automatic tests
* `sample_data/` – the demonstration sessions as files: liquid, solid, and in the file layouts of other instruments (the same files are in `src/plasmatti/data`)
* `pyproject.toml` – package description and required Python packages
* `CHANGELOG` – changes in each version
* `CITATION.md` – how to cite Plasmatti
* `LICENSE` – software license
* `README.md` – project description and usage instructions

## Requirements

* Python 3.10 or newer
* PySide6 ≥ 6.5 (only for the desktop application)
* openpyxl ≥ 3.1
* PyMuPDF ≥ 1.23
* xlrd ≥ 2.0.1 (optional, for some older `.xls` files)

Plasmatti runs on Windows and Linux.

## Installation

1. Install Python 3.10 or newer.
2. Clone or download this repository.
3. In the repository folder, install Plasmatti with the desktop application:

```bash
pip install ".[desktop]"
```

Without `[desktop]`, only the command line is installed (PySide6 is then not needed). Add `xls` for older `.xls` files: `pip install ".[desktop,xls]"`.

## How to run

Start the desktop application:

```bash
plasmatti
```

or

```bash
python -m plasmatti
```

To check the installation without opening a window, run the built-in demo check:

```bash
plasmatti --check-demo
```

## Command line

The command-line interface uses the same calculation engine as the desktop application and does not need PySide6. To see its options:

```bash
plasmatti analyze --help
```

For example, to process the built-in liquid demonstration session and save the outputs and the project file:

```bash
plasmatti analyze --demo --output results --save-project
```

The other commands are `history` (list the run folders in a ZIP file or directory), `methods` (list the method tables of the library in use) and `library` (show which library is used, or make your own from a limit table with `library --make FILE`; see `docs/method_library.md`).

## Using Plasmatti from Python

The calculation engine can be used from Python without the desktop application (PySide6 is not needed). The steps are the same as in the window: import the files, check the run, confirm the sample preparation, calculate, and save. This example uses the files of the liquid demonstration session (`src/plasmatti/data/demo`):

```python
from plasmatti import core, history, identification, importers, preparation, workbooks

files = ['Demo session replicates as csv.csv', 'Autosampler file.csv']
details = {}
readings, notes = importers.load_files(files, autosampler_path='Autosampler file.csv', details=details)
project = core.make_project(readings, files, warnings=notes, source_comparison=details)

report = identification.inspect_run(project)          # open questions about the run, if any
for issue in report['issues']:
    print(issue['message'])

# confirm the sample preparation: here liquid samples, with the dilutions written in the sample names
preparation.confirm_current(project, sample_type='Liquid', accept_suggestions=True,
                            source='Confirmed in my script')

analysis = identification.analyze_identified(project)
for r in analysis.results:
    print(r.report_name, r.element, r.reported, r.units, r.category)

history.save_project(project, 'Run.plasmati.json')
outputs = workbooks.export_analysis(project, analysis, 'results')
print(outputs['Folder'])
```

`inspect_run` lists what Plasmatti cannot decide alone (for example a measurement whose role is unclear); `analyze_identified` refuses to calculate while such a question is open. Each result has its value as text (`reported`), its SD (`sd_display`), its unit, its category (`ok`, `below_limit`, `attention` or `blocked`), and the flags, marks and notes that explain it. The project file is described in `docs/project_file.md`.

## Windows executable

For users who do not want to install Python, a Windows executable may be provided as a GitHub release asset. Use the GitHub Releases page to download it when available.

You can also build it yourself on Windows. Click **Create Plasmatti.exe** on the welcome page, or run:

```bash
plasmatti --make-exe
```

The program icon is made from the logo when the executable is built.

## Layout of the package

| Module | Contents |
|---|---|
| `resources` | access to the data files |
| `tables` | element and wavelength tables, the limit table |
| `recognition` | sample-name patterns |
| `core` | data model, run design, calibration, corrections, results |
| `vendor_exports` | exports of other instruments' software |
| `methods` | method tables |
| `winlab_db` | WinLab32 result databases |
| `spectra` | spectral windows and wavelength choice |
| `importers` | reading of files |
| `preparation` | masses, dilutions, and digestion data |
| `dissolution_files` | dissolution (digestion) files |
| `identification` | finding the files of a run |
| `history` | run folders in ZIP files and directories |
| `workbooks` | Excel and CSV outputs |
| `explanations` | calculation explanations |
| `word_report` | Word document of the calculation |
| `build` | Windows executable |
| `cli` | command line |
| `gui.widgets`, `gui.wizard` | desktop application (PySide6) |
| `app` | start of the program |

The modules below `gui` do not need PySide6.

## Tests

Run the tests from the repository folder:

```bash
python -m unittest discover -s tests
```

The tests use the package in `src/`.

## Demo data

Plasmatti includes two synthetic demonstration sessions, one with liquid samples and one with digested solid samples. They can be opened from the first step of the wizard with **Liquid demo** and **Solid demo**, and they are also in `src/plasmatti/data/demo` and `src/plasmatti/data/demo_solid`.

The demonstration data are invented and do not come from real samples. Each session folder contains an `ABOUT_DEMO.txt` that explains what to look for.

**Demos of other instruments** opens one invented run written in five file layouts: an Agilent ICP Expert export, an Agilent ICP Expert worksheet (`.esws`, the raw file), a Thermo Qtegra LabBook export, a Teledyne Leeman Prodigy export, and a plain table with one row per replicate. The names of the software describe the layouts only; no file comes from these programs. The run has standards before, between and after the samples and a 5 % drift, and its `ABOUT_DEMO.txt` lists the invented true values to compare with the results.

## Typical workflow

In the desktop wizard, one session (one instrument run with its blanks, standards, and samples) is processed in six steps:

1. **Import:** open the instrument database and choose the day, or choose the exported replicate report of the session; the autosampler and dissolution files in the same folder are found automatically.
2. **Questions:** check the identified role of every measurement and answer any numbered questions.
3. **Samples:** confirm liquid or solid samples, the dilutions, and, for solids, the masses and final volume.
4. **Calculation rules:** keep the recommended rules or choose the alternatives.
5. **Results:** check the results grid and the explanation of any result.
6. **Export:** save the workbooks, the Word report, and the project file to a new folder.

## Output files

Each export creates a new folder containing:

* `ICP results - review.xlsx` – a colored workbook with remarks for checking the results
* `ICP results - report.xlsx` – a black-and-white report for the researcher
* `Detailed explanations.docx` – a Word report that explains every rule with its formula and works out the results with the numbers of the session
* `Detailed calculations.xlsx` – every replicate, blank, standard, and decision
* `Project.plasmati.json` – the project file, which can be reopened and recalculated; its fields are described in `docs/project_file.md`

Every output file carries the citation of Plasmatti, including the project file and the optional results CSV (as its last row). The report for the researcher keeps the marks ★ (recommended dilution), ↑ (above the highest standard), † (corrected with a standard more than 10 % from its nominal value) and, for results without correction, ‡ (sample blank not close to zero) with a legend, says that the SD is the spread of the replicate readings and not the total uncertainty, and states when the data are a demo or the export is for review only.

Choice of the emission line and view of each element (calculation rules, "How is the wavelength chosen?"):

* **With the calibration standards (default).** The calibration standards of the instrument are calculated back with the calibration line of each emission line. The line with the smallest average error in % is used. The calibration blank is left out. Lines are compared when they have all calibration standards of the element, usable check standards (needed for the correction) and a value for at least half of the samples; lines with a limit come first. This needs a WinLab32 result database, because the other files do not contain the calibration.
* **With the check standards.** The score of a line is the average error, in %, of the low and high standards measured before and after the samples. The best first-preference line of the limit table is used unless its score is more than 1.10 times the best second-preference score (a margin of 10 %, which can be changed). The score can also be calculated in mg/L. Plasmatti uses this rule on its own when the file contains no calibration standards, and says so.
* **Without standards of an element.** In a run that is corrected only with a drift solution, no line can be compared with a standard. Of the lines with a clear drift reading and a value for at least half of the samples, Plasmatti uses the first in the preference order, or the first by name when the limit table has none, and says so. The analyst should check this choice. The same run can get another line here when it is opened from the raw file instead of an export, because the raw file holds more lines and their views.

Checks on each result:

* **Samples measured at more than one dilution.** All dilutions are reported. Of the results inside the calibration range and above the limit, the least diluted one is compared with the next dilution. If they agree within 10 %, the less diluted one is recommended (★). If not, the comparison goes on from the more diluted one, because a matrix effect becomes weaker with dilution. A dilution can check another one only when it reads at least 25 times the limit; otherwise the recommended result is listed as not checked. When the least diluted result is below the limit, that one is recommended, because a dilution has a higher limit.
* **Precision after blank subtraction.** A quantified result whose replicate RSD after the blank is subtracted is above 10 % needs attention. At the limit of quantification, LOQ = 10 s (Eurachem 2025, §5.3; ICH Q2(R2) §3.2.3), the RSD is about 10 %, so a result above the limit should not be less precise than that. A result without a limit needs attention when this RSD is above 10 % or when the result is zero or negative.
* **Replicates on both sides of the low standard.** The calibration line has another slope above the low standard. When the kept replicates of a sample, after subtraction of the blank, lie on both sides of the low standard, each replicate is converted separately. The result and its SD are then the mean and SD of these values.
* **Rounding.** Results are shown with 3 decimals below 10, 2 below 100, 1 below 1000 and none above (in mg/L or mg/kg), and the SD has one decimal more. The calculation itself uses the numbers without this rounding.
* **Limits after a spectral-window change.** When a wavelength is worked out again from the spectra with another integration window, its reporting limit is still the one determined with the instrument's window. Its results are marked for confirming the limit (EPA 40 CFR Part 136 Appendix B and Method 6010D ask for limits determined with the same processing as the samples).
* **Solid samples with a limit per sample.** The report shows one average limit per element when the samples' limits are close, but a result below its own sample's limit is always shown as "<" that limit.

## Data from other instruments

Plasmatti reads the worksheet of Agilent ICP Expert (`.esws`) directly, and the CSV, TXT, Excel or Excel 2003 XML (SpreadsheetML) export of another instrument's software as a table.

* **Agilent ICP Expert worksheets (`.esws`).** No export is needed. The worksheet is a ZIP archive that is not encrypted, with parts in Microsoft's published format MS-NRBF; Plasmatti reads numbers and texts only and changes nothing in the file. It takes the names, types and dilutions of the solutions, the emission lines with their view, internal standard and unit, and the unrounded concentration of every replicate in the measured solution. Replicates excluded in ICP Expert are not used, and a reading over the range of the detector (`####` in ICP Expert) is not used although the file holds a number for it. A worksheet that is incomplete or was changed after ICP Expert saved it (a part missing, added or twice, measurements not in the order of their times) is refused, because results could go to the wrong samples. The reader was compared with the exports of 30 public worksheets (`docs/agilent_worksheets.md`). When a worksheet and its export are chosen together, the worksheet is used.
* **Raw files of other instruments.** The LabBook of Thermo Qtegra is encrypted and is read only through its export. For Teledyne Leeman Prodigy the export is read.
* **Recognised layouts.** The detailed export of Agilent ICP Expert (columns `Label`, `Type`, `Element`, `Element Label`, `Unadjusted Data`, `Concentration`, `Unit` and the `Concentration Replicate` columns), the LabBook export of Thermo Qtegra (columns `ExtCal.Average`, `ExtCal.STD` and, if exported, `ExtCal.StandardConcentration` the concentration of each run, `ExtCal.Concentration` with the run number 0, 1, 2 in the row below, and `MeasuredConcentration.Average`; lines written as `Ca 317.933 (Aqueous-Axial-iFR)` are read). Qtegra's `ExtCal` values include the dilution set in Qtegra; where `MeasuredConcentration.Average` is exported and differs, the concentration in the measured solution is used, as for Agilent ICP Expert and long tables whose column names are common ones (for example `Solution Label`, `Element`, `Soln Conc`, or the Teledyne Leeman Prodigy columns `Sample ID`, `Line`, `Conc.`, `Units`) are read without questions.
* **Agilent ICP Expert.** Rows of type `STD` are the instrument's calibration solutions: their concentrations are nominal values, so they are not imported as measurements, but a solution measured later as a sample with the same name is a standard with these concentrations. Internal-standard rows (unit `Ratio`) are left out. When the same line is measured more than once in every solution (in two views that the export does not name, or with two internal standards), each is kept as a line of its own with a number, for example `Fe 239.563 unknown (line 2)`, and the import notes name them. `Concentration` includes the weight, volume and dilution set in ICP Expert, while `Unadjusted Data` is the measured solution. Where the two differ, Plasmatti uses the measured solution, like the blanks and standards, and divides the replicates by the instrument's factor. The factor must be the same for every line of the solution, within the rounding of the exported numbers; otherwise the solution is not calculated. Enter the dilution of such samples in step 3, as for any other sample.
* **Any other layout.** Plasmatti shows the file and asks once which rows and columns hold the solution names, the emission lines, the concentrations and, if given, the standard deviations, the single replicates, the standards' nominal concentrations, the run order and the autosampler positions. It checks the choice on the whole file and saves it as a layout (in `%APPDATA%\Plasmatti\export_profiles.json` on Windows, `~/.config/Plasmatti/export_profiles.json` elsewhere), so the next file with the same columns is read without questions.
* **Emission lines** can be written in the usual ways: `Ca 317.933 nm`, `Ca 317.933 (Axial)`, `Be 234.861 {144} (Radial)`, `Fe 238.204 [Radial]`. A view that is not written is recorded as `unknown`.
* **Units.** Concentrations in ppm, mg/L, ppb, µg/L or ng/L are converted to mg/L. Amounts of substance (nM, µM, mM, M) are converted with the standard atomic weights of IUPAC CIAAW (abridged values, Prohaska et al. 2022, doi:10.1515/pac-2019-0603, with the 2024 revisions of Gd, Lu and Zr), and the import notes name the weights used. When an export gives no unit at all (as some Teledyne Leeman Prodigy exports do), Plasmatti shows some of its concentrations and asks for the unit; it never assumes one. On the command line the unit is given with `--unit`. The import notes say which unit the user gave. An export whose concentrations are all zero and without a unit is refused: the instrument software writes this for a run that was not calibrated there. Single lines without a unit are left out, and the import notes name them, separately for lines that hold only zeros and lines that hold concentrations. In a Qtegra export, an element that is commonly used as an internal standard and is given in percent, without a standard concentration and beside concentrations in the solution, is taken as an internal standard and not as a result.
* **Concentrations in the solid.** Units such as `%`, `wt%`, `mg/kg` or `µg/g` mean that the instrument was calibrated with solid reference materials. The sample type is then *Solid, calibrated with solid standards*: the results are in mg/kg (1 % = 10,000 mg/kg; ppm in such a file is mg/kg), only the dilution is applied, and no mass or volume is used.
* **Replicates in the name.** Rows named `name - 1`, `name - 2`, `name - 3` (as in Teledyne Leeman Prodigy exports) are joined into one measurement with these replicates. The column dialog has a tick box to keep them apart.
* **Standards.** When the export gives the standards' nominal concentrations, those solutions are the standards, with these concentrations for each element; a later repeat with the same name gets the same values. A solution whose name only looks like a standard becomes a question.
* **Means only.** When the export gives only the mean and standard deviation of each measurement, the replicate rules (Dixon's or Grubbs' test) cannot be applied, and each result says so. A Qtegra export gives the runs only if `ExtCal.Concentration` is exported; for the calibration blank it gives one run only, so its mean is used. Measurements without any value (empty or `N/A`) are not imported, and the import notes name them.
* **Run design.** Standards can be measured before, between and after the samples: each sample is corrected with the standards nearest before and after it, and the samples after the last standards with those standards alone (no drift correction is then possible, and the result says so). One standard level is enough (a line through the blank and that standard), and so is one blank for the whole run (its reading is subtracted without interpolation). An element that no standard contains is not calculated, and the result says why. PerkinElmer runs keep the design checked with the laboratory's archive: standards before and after the samples.
* **Drift solution.** A run without standards of an element (for example a Teledyne Leeman run calibrated in the instrument, whose export gives no standard concentrations) can be corrected with a drift solution: a solution of unknown, constant concentration measured again through the run. Solutions named `DRIFT` get this role; any solution can be given it in the Identification window. The instrument's own calibration is kept; each sample and blank is multiplied by the first drift reading divided by the drift reading at its position (interpolated by position between the drift readings around it), and then the blank is subtracted (Murray, Miller & Kryc 2000, ODP Technical Note 29). A drift reading that is not clearly measured (not above zero, or replicate RSD above 10 %) is not used. When no standard can choose between the wavelengths of an element, the preference order is used, or the first wavelength by name when there is none.
* **No limit table.** The limits depend on the instrument and the method, so Plasmatti does not assume them. Without your own limit table, the results are calculated without reporting limits. None of them is reported as "<", each one has the status "no reporting limit", the test for outlying replicates is not applied, and each element uses its line with the best standard agreement. In step 4, "Add your limit table" uses a table for this run or for every run, and "Save an empty table" writes one with the lines of the run to fill in.
* **Dilution check.** An export usually gives one concentration per measurement, so Plasmatti cannot check that the instrument did not already apply a dilution or a weight; the import notes say so. The export should hold the concentration in the measured solution.

### Plasmatti's own CSV format

Data can also be written directly in Plasmatti's own format: one row per measurement and emission line. Column names are not case sensitive.

| Column | Required | Content |
|---|---|---|
| `sequence` | yes | Position of the measurement in the run (1, 2, 3 and so on) |
| `position` | yes | Autosampler position |
| `sample_id` | yes | Name of the solution |
| `channel` | yes | Element, wavelength in nm with three decimals, and view, for example `Ca 317.933 axial` (view: `axial`, `radial`, or `unknown`) |
| `rep1`, `rep2` to `repN` | one of these two | Concentration of each replicate in mg/L |
| `mean_mg_l`, `sd_mg_l` | one of these two | Mean and standard deviation of the replicates in mg/L |
| `rsd_pct` | no | Relative standard deviation in % |
| `replicate_count` | no | Number of replicates, if not given by the `rep` columns |
| `instrument_error` | no | Text of an instrument error; the reading is then not used as a number |

Numbers use a dot as the decimal mark. Each combination of `sequence` and `channel` may appear only once. If `sample_id` does not contain the sample names, put the autosampler file (columns `position` and `sample_id`) in the same folder.

Example:

```
sequence,position,sample_id,channel,rep1,rep2,rep3
1,1,Standard blank 1,Ca 317.933 axial,0.01325,0.01076,0.01265
2,2,Ca+Cu+Fe+K+Mg+Na+Pb+Zn 1 ppm,Ca 317.933 axial,1.058,1.061,1.069
```

## Development

Plasmatti was developed in the High-Temperature Processes and Materials Group at Åbo Akademi University, Turku, Finland, and tested on ten years (2016–2026) of archived ICP-OES sessions.

## Status

Version **v1.0.0** corresponds to the version described in the article (in preparation).

## Authors

Farzad Jafarihonar, Luis Bezerra, and Emil Vainio
Åbo Akademi University
Turku, Finland

Contact: farzad.jafarihonar@abo.fi

## License

Plasmatti is distributed under the GPL-3.0 license. See `LICENSE` for details.
