# Plasmatti

**Current version:** v1.0.0
**Program:** the package `src/plasmatti/`

Plasmatti is an open-source Python desktop application for automated post-acquisition processing of inductively coupled plasma optical emission spectrometry (ICP-OES) data.

Plasmatti is the second application in a series of open-source tools for laboratory data processing. The first, [Elementti](https://github.com/FJH92/Elementti), processes and visualizes SEM-EDS elemental maps.

## Citation

The article describing Plasmatti is in preparation. Until it is published, please cite:

Jafarihonar, F., Bezerra, L., & Vainio, E. Plasmatti: An open-source desktop application for automated processing of ICP-OES data. Manuscript in preparation, 2026. https://github.com/FJH92/Plasmatti

## Overview

An ICP-OES instrument measures blanks, standards and samples. Afterwards, the results often need more work. The blank is subtracted, the standards measured with the samples are used to correct changes of the instrument, one wavelength is chosen for each element, outlying replicates are removed, and the results are converted to the original sample. In a spreadsheet, this takes time, and mistakes are difficult to find.

Plasmatti does this work in six steps. It asks you about everything that the files do not tell, and it never guesses. It shows how each result was calculated and saves every decision.

## Main features

**Reading files**

* Agilent ICP Expert (worksheets `.esws` and exports), PerkinElmer WinLab32 (database `results.mdb` and replicate reports as CSV or PDF), Teledyne Leeman Prodigy (exports) and Thermo Qtegra (exports)
* CSV and Excel tables of other instruments. You tell Plasmatti once what the columns mean
* the autosampler file and the dissolution file, if they are in the same folder

**Calculation**

* finds the blanks, the standards and the samples by their names, and asks if something is not clear
* corrects each sample with the blanks and the standards measured before and after it
* chooses the wavelength with the smallest error for each element
* removes outlying replicates with Grubbs' test or Dixon's Q test (95 %). You can also choose the replicates by hand
* calculates results for liquid samples (for example mg/L) and solid samples (for example mg/kg), with dilution, mass, volume and moisture
* compares the results with your own limits (LOQ)
* recommends one result if a sample was measured at more than one dilution
* marks results that you should check, for example results above the highest standard
* never makes a number from an instrument error

**Results**

* a colored table, and an explanation of each result in words and numbers
* plots of the replicates, the standards, the spectra and the calibration of the instrument
* an Excel file to check the results, an Excel report, a Word document that explains the calculation, an Excel file with all numbers, and a project file that you can open again
* a second calculation of each result during the export, with separate code

Plasmatti also works from the command line and from Python, without the window.

## Repository contents

* `src/plasmatti/` – the program, as a Python package (see "Layout of the package" below)
* `src/plasmatti/data/` – the logo, the two demo sessions, and the example limits of the demos
* `tools/` – scripts that write the solid demo and the invented test files
* `docs/project_file.md` – description of the project file, field by field
* `docs/threshold_tests.md` – the thresholds of the calculation rules tested on archived instrument runs
* `docs/time_estimate.md` – the estimated time of processing a session by hand
* `docs/method_library.md` – how to use your own limit table
* `docs/public_test_files.md` – the public files used for testing
* `docs/agilent_worksheets.md` – how Agilent worksheets are read
* `examples/real/` – a real ICP-OES run (anonymized), processed by hand and with Plasmatti (see its README.txt)
* `tests/` – automatic tests
* `sample_data/` – the two demo sessions as files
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

The command line uses the same calculation as the window and does not need PySide6. To see its options:

```bash
plasmatti analyze --help
```

For example, to calculate the liquid demo and save the results and the project file:

```bash
plasmatti analyze --demo --output results --save-project
```

The other commands are `history` (list the run folders in a ZIP file or directory), `methods` (list the method tables of the library in use) and `library` (show which library is used, or make your own from a limit table with `library --make FILE`; see `docs/method_library.md`).

## Using Plasmatti from Python

You can also use Plasmatti in your own Python script. The steps are the same as in the window. This example uses the file of the liquid demo (`src/plasmatti/data/demo`):

```python
from plasmatti import core, history, identification, importers, preparation, workbooks

files = ['Water samples.csv']
details = {}
readings, notes = importers.load_files(files, details=details)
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

history.save_project(project, 'Run.plasmatti.json')
outputs = workbooks.export_analysis(project, analysis, 'results')
print(outputs['Folder'])
```

`inspect_run` lists what Plasmatti cannot decide alone (for example what a solution is). `analyze_identified` does not calculate while a question is open. Each result has its value as text (`reported`), its SD (`sd_display`), its unit, its category (`ok`, `below_limit`, `attention` or `blocked`), and the flags, marks and notes that explain it. The project file is described in `docs/project_file.md`.

## Windows executable

If you do not want to install Python, download the Windows program from the Releases page of GitHub, when it is available there.

You can also build it yourself on Windows. Click **Create Plasmatti.exe** on the first page, or run:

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
| `calibration` | correction of the instrument's calibration |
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
| `gui.widgets`, `gui.wizard`, `gui.calibration_dialog` | desktop application (PySide6) |
| `app` | start of the program |

The modules below `gui` do not need PySide6.

## Tests

Run the tests from the repository folder:

```bash
python -m unittest discover -s tests
```

The tests use the package in `src/`.

## Demo data

Plasmatti has two demo sessions. Click **Liquid demo** or **Solid demo** in Step 1. All data are invented.

* **Liquid demo:** ten water samples.
* **Solid demo:** six solid samples that were dissolved. Four of them were measured at two dilutions. A dissolution file gives the masses, the moisture and the volume.

The file `ABOUT_DEMO.txt` of each demo says what you can look at. The files are in `src/plasmatti/data` and in `sample_data`.

## The six steps

1. **Import:** add the file with the measurements of one session, and the dissolution file for solid samples.
2. **Questions:** answer the questions about solutions that Plasmatti does not know.
3. **Samples:** choose liquid or solid samples, and enter the dilutions, the masses and the volumes.
4. **Calculation rules:** add your limits, and keep the default rules or change them.
5. **Results:** check the results. Click a result to see how it was calculated.
6. **Export:** save the results in a new folder.

Each step has its own instructions in the program ("Read instructions").

## Output files

Each export makes a new folder with five files:

* `ICP results - review.xlsx` – to check the results, with colors and remarks
* `ICP results - report.xlsx` – to share the results
* `Detailed explanations.docx` – explains each rule and shows how each result was calculated
* `Detailed calculations.xlsx` – all numbers in tables
* `Project.plasmatti.json` – to open the session again; its fields are described in `docs/project_file.md`

Each file contains the citation of Plasmatti. The SD in the files is the scatter of the replicates. It is not the total uncertainty of the result.

Marks in the results:

| Mark | Meaning |
|---|---|
| ★ | the recommended dilution of a sample |
| ↑ | above the highest standard |
| † | a standard was more than 10 % wrong |
| ‡ | the sample blanks before and after the sample were different (with a correction), or the sample blank was not close to zero (without correction) |

## Calculation rules

The rules and their formulas are explained in Step 4 ("Explain these choices") and in the exported Word document. The most important details are listed here.

* **Correction.** By default, the blank, the low standard and the high standard are used together. If there are more than two standard concentrations, the lowest and the highest are used, and the others are only checked. You can also use the blank and only one standard for each result, or no correction. Blanks and standards measured before and after a sample are interpolated by the place of the sample in the session, not by the clock time.
* **Wrong calibration of the instrument.** Without a correction, a wrong calibration of the instrument can give wrong results. If a standard differs by more than 10 % from its known concentration, Plasmatti shows this in Step 4 when you choose "No correction". If the file contains the calibration, you can leave out wrong calibration standards. Plasmatti makes a proposal: as few standards as possible are left out so that every measurement of the standards measured with the samples is within 10 %, and at least three concentrations stay. A result above the highest standard that is left is marked (↑). You decide. Then the line is fitted again, and all results of the element are calculated again. The values of the instrument are kept in the project, and the reports name the standards that were left out.
* **Blanks and standards on one side.** The rules are the same for every instrument. If the blanks or the standards were measured only before or only after the samples, Plasmatti asks you if this is correct. Then these values are used for all samples, and changes of the instrument cannot be corrected. One standard concentration is enough. An element without a standard is not calculated.
* **Different sample blanks.** If the blanks before and after a sample differ by more than the limit and by more than 10 % of the result, the result is marked (‡). The calculation does not change, because the numbers do not show which blank is right.
* **More than one block of samples.** If standards were measured between the samples, each sample is corrected with the standards nearest before and after it.
* **Outlying replicates.** At most one replicate is removed from a result, and only if it has 4 to 30 replicates (Grubbs' test) or 4 to 10 (Dixon's Q test). With limits, only results at or above the limit are tested. Without limits, all results are tested. If a result is below the limit only because a replicate was removed, it needs attention.
* **Wavelength, calibration standards (default).** The calibration standards of the instrument are calculated back with its calibration line, and the wavelength with the smallest average error in % is used. The calibration blank is left out. Wavelengths are compared if they have all calibration standards of the element, usable standards measured with the samples, and a value for at least half of the samples. Wavelengths with a limit come first. This needs a file that contains the calibration.
* **Wavelength, standards measured with the samples.** If the file does not contain the calibration, Plasmatti uses the average error of the low and the high standard measured with the samples, and tells you. A wavelength without a value for more than half of the samples is not used if another one has values. If your limit table gives priorities, the preferred wavelength is kept if its error is at most 1.10 times the error of the second choice. You can change this percentage.
* **Wavelength without standards.** In a session with only a drift solution, the wavelengths cannot be compared with standards. Plasmatti uses the first one in the order of your limit table, or the first by name, among the wavelengths with a clear drift reading and a value for at least half of the samples, and tells you. Check this choice.
* **No value at the chosen wavelength.** The result is calculated at another wavelength of the element if the two wavelengths agree in the other samples. This needs at least 5 samples above the limit at both wavelengths, a median ratio between 0.90 and 1.10, and at least 75 % of the samples within 10 %. The result is marked.
* **Wrong standard blank.** If a standard blank reads at least as much as a standard, Plasmatti uses the standard blank on the other side of the samples, but only if the standards agree with that blank. The results are marked.
* **Different dilutions of one sample.** All dilutions are reported. The least diluted result that is inside the range of the standards and above the limit is compared with the next dilution. If they agree within 10 %, the less diluted result is recommended (★). If not, the comparison goes on from the more diluted one, because dilution makes matrix effects weaker. A dilution can check another one only if it reads at least 25 times the limit. If the least diluted result is below the limit, this one is recommended, because a dilution has a higher limit. If a dilution is then above its own limit, the results contradict each other: no dilution is recommended, and the result needs attention.
* **High scatter.** A result above the limit is marked if the RSD of its replicates, after the correction, is above 10 %. For comparison, at the limit of quantification (LOQ = 10 s; Eurachem 2025, §5.3; ICH Q2(R2) §3.2.3), the RSD is about 10 %. A result without a limit is also marked if it is zero or negative.
* **Replicates on both sides of the low standard.** The calibration line has another slope above the low standard. If the replicates of a sample lie on both sides of it, each replicate is corrected separately, and the mean and the SD are calculated from the corrected values.
* **Limits.** The limits depend on the instrument and the method, so Plasmatti does not know them. Add your own table in Step 4 (see `docs/method_library.md`). The limit is converted in the same way as the result. The demos use example limits that are not valid for other instruments.
* **Limits of solid samples.** Each sample has its own limit, because the masses are different. A result below the limit of its sample is shown as "<" and this limit, and the report lists the limits of all samples.
* **Changed points in a spectrum.** If you move the points of a peak, the limit is still the one of the instrument's points. Check this limit (EPA 40 CFR Part 136 Appendix B and Method 6010D ask for limits determined with the same processing as the samples).
* **Rounding.** Results have 3 decimals below 10, 2 below 100, 1 below 1000 and none above, in mg/L or mg/kg. A number that would be shown as zero has two significant digits (0.0002 is shown as 0.00020). The SD has one decimal more. The calculation uses the numbers without rounding.

## Details for different instruments

The public files used for testing are listed in `docs/public_test_files.md`.

* **PerkinElmer WinLab32.** The database (`results.mdb`) contains several sessions, and you choose one. It also contains the spectra and the calibration standards. The concentrations are read with the digits that the instrument reports, as in its replicate report. Close to the critical value of the outlier test, unrounded numbers could give another decision. The replicate report can be a CSV file or a PDF file whose text can be selected. If the file gives the concentration in the measured solution and in the sample, Plasmatti compares them, so that a dilution is not used twice.
* **Agilent ICP Expert worksheets (`.esws`).** No export is needed. The worksheet is a ZIP archive that is not encrypted, with parts in Microsoft's published format MS-NRBF; Plasmatti reads numbers and texts only and changes nothing in the file. It takes the names, types and dilutions of the solutions, the wavelengths with their view, internal standard and unit, and the unrounded concentration of every replicate in the measured solution. Replicates excluded in ICP Expert are not used, and a reading over the range of the detector (`####` in ICP Expert) is not used although the file holds a number for it. A worksheet that is incomplete or was changed after ICP Expert saved it (a part missing, added or twice, measurements not in the order of their times) is refused, because results could go to the wrong samples. The reader was compared with the exports of 30 public worksheets (`docs/agilent_worksheets.md`). When a worksheet and its export are chosen together, the worksheet is used.
* **Raw files of other instruments.** The LabBook of Thermo Qtegra is encrypted and is read only through its export. For Teledyne Leeman Prodigy the export is read.
* **Recognized layouts.** The detailed export of Agilent ICP Expert (columns `Label`, `Type`, `Element`, `Element Label`, `Unadjusted Data`, `Concentration`, `Unit` and the `Concentration Replicate` columns), the LabBook export of Thermo Qtegra (columns `ExtCal.Average`, `ExtCal.STD` and, if exported, `ExtCal.StandardConcentration` the concentration of each run, `ExtCal.Concentration` with the run number 0, 1, 2 in the row below, and `MeasuredConcentration.Average`; lines written as `Ca 317.933 (Aqueous-Axial-iFR)` are read). Qtegra's `ExtCal` values include the dilution set in Qtegra; where `MeasuredConcentration.Average` is exported and differs, the concentration in the measured solution is used, as for Agilent ICP Expert and long tables whose column names are common ones (for example `Solution Label`, `Element`, `Soln Conc`, or the Teledyne Leeman Prodigy columns `Sample ID`, `Line`, `Conc.`, `Units`) are read without questions.
* **Agilent ICP Expert.** Rows of type `STD` are the instrument's calibration solutions: their concentrations are nominal values, so they are not imported as measurements, but a solution measured later as a sample with the same name is a standard with these concentrations. Internal-standard rows (unit `Ratio`) are left out. When the same line is measured more than once in every solution (in two views that the export does not name, or with two internal standards), each is kept as a line of its own with a number, for example `Fe 239.563 unknown (line 2)`, and the import notes name them. `Concentration` includes the weight, volume and dilution set in ICP Expert, while `Unadjusted Data` is the measured solution. Where the two differ, Plasmatti uses the measured solution, like the blanks and standards, and divides the replicates by the instrument's factor. The factor must be the same for every line of the solution, within the rounding of the exported numbers; otherwise the solution is not calculated. Enter the dilution of such samples in Step 3, as for any other sample.
* **Any other layout.** Plasmatti shows the file and asks once which rows and columns hold the solution names, the wavelengths, the concentrations and, if given, the standard deviations, the single replicates, the standards' nominal concentrations, the run order and the autosampler positions. It checks the choice on the whole file and saves it as a layout (in `%APPDATA%\Plasmatti\export_profiles.json` on Windows, `~/.config/Plasmatti/export_profiles.json` elsewhere), so the next file with the same columns is read without questions.
* **Wavelengths** can be written in the usual ways: `Ca 317.933 nm`, `Ca 317.933 (Axial)`, `Be 234.861 {144} (Radial)`, `Fe 238.204 [Radial]`. A view that is not written is recorded as `unknown`.
* **Units.** Concentrations in ppm, mg/L, ppb, µg/L or ng/L are converted to mg/L. 1 ppm is read as 1 mg/L, which is right for solutions with the density of water. Amounts of substance (nM, µM, mM, M) are converted with the standard atomic weights of IUPAC CIAAW (abridged values, Prohaska et al. 2022, doi:10.1515/pac-2019-0603, with the 2024 revisions of Gd, Lu and Zr), and the import notes name the weights used. When an export gives no unit at all (as some Teledyne Leeman Prodigy exports do), Plasmatti shows some of its concentrations and asks for the unit; it never assumes one. On the command line the unit is given with `--unit`. The import notes say which unit the user gave. An export whose concentrations are all zero and without a unit is refused: the instrument software writes this for a run that was not calibrated there. Single lines without a unit are left out, and the import notes name them, separately for lines that hold only zeros and lines that hold concentrations. In a Qtegra export, an element that is commonly used as an internal standard and is given in percent, without a standard concentration and beside concentrations in the solution, is taken as an internal standard and not as a result.
* **Numbers and units.** The decimal mark is found from the concentrations only. If a number can mean two things (`1,234`) and no other number shows the decimal mark, Plasmatti asks (on the command line, give it with `--decimal`). Only the header of the concentrations or a unit column gives the unit: the `nm` of a wavelength and the unit of the SD do not. If the header and the unit of a row do not agree, the file is refused. In Excel files, a cell that shows 2 % is read as 2 %, and the results of formulas are read as they were saved, with a note.
* **What stops an import or a result.** Two columns with the same header and different values, two concentrations of one element in the same standard, a replicate number that comes twice in one measurement, a negative SD, and a mean outside its replicates are never read as if they were correct. If one run number has two names, these are two measurements. A saturated detector in a column such as `Flags` or `Status` stops the result, and other marks in this column are named in the import notes.
* **Concentrations in the solid.** Units such as `%`, `wt%`, `mg/kg` or `µg/g` mean that the instrument was calibrated with solid reference materials. In Step 3, the third choice is then selected (the file already gives the results in the solid): the results are in mg/kg (1 % = 10,000 mg/kg; ppm in such a file is mg/kg), only the dilution is applied, and no mass or volume is used.
* **Replicates in the name.** Rows named `name - 1`, `name - 2`, `name - 3` (as in Teledyne Leeman Prodigy exports) are joined into one measurement with these replicates if every solution of the file is written in this way. Otherwise, or if they have different places in the autosampler, they are different solutions. In the window for unknown files, you can choose this yourself.
* **Standards.** When the export gives the standards' nominal concentrations, those solutions are the standards, with these concentrations for each element; a later repeat with the same name gets the same values. A solution whose name only looks like a standard becomes a question.
* **Means only.** When the export gives only the mean and standard deviation of each measurement, the replicates cannot be tested, and each result says so. A Qtegra export gives the runs only if `ExtCal.Concentration` is exported; for the calibration blank it gives one run only, so its mean is used. Measurements without any value (empty or `N/A`) are not imported, and the import notes name them.
* **Drift solution.** A run without standards of an element (for example a Teledyne Leeman run calibrated in the instrument, whose export gives no standard concentrations) can be corrected with a drift solution: a solution of unknown, constant concentration measured again through the run. Solutions named `DRIFT` (also with a number, `old`, `new` or `solution`) get this role, and Plasmatti asks about other names that start with this word; you can choose this type for any solution in Step 2. The instrument's own calibration is kept; each sample and blank is multiplied by the first drift reading divided by the drift reading at its position (interpolated by position between the drift readings around it), and then the blank is subtracted (Murray, Miller & Kryc 2000, ODP Technical Note 29). A drift reading that is not clearly measured (not above zero, or RSD above 10 %) is not used. When no standard can choose between the wavelengths of an element, the preference order is used, or the first wavelength by name when there is none.
* **Dilution in the instrument software.** Most exports give only one concentration for each measurement. Then Plasmatti cannot see if a dilution or a mass was already used, and Step 3 reminds you of this. The file should contain the concentrations of the measured solutions.

### Plasmatti's own CSV format

Data can also be written directly in Plasmatti's own format: one row for each measurement and wavelength. The two demos use this format. Column names are not case sensitive.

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

Plasmatti was developed in the Laboratory of High Temperature Processes and Materials at Åbo Akademi University, Turku, Finland, and tested on ten years (2016–2026) of archived ICP-OES sessions.

## Status

Version **v1.0.0** corresponds to the version described in the article (in preparation).

## Authors

Farzad Jafarihonar, Luis Bezerra, and Emil Vainio
Åbo Akademi University
Turku, Finland

Contact: farzad.jafarihonar@abo.fi

## License

Plasmatti is distributed under the GPL-3.0 license. See `LICENSE` for details.
