# Reading Agilent ICP Expert worksheets (.esws)

A worksheet is a ZIP archive that is not encrypted. Its parts are stored in the .NET binary format, which Microsoft
publishes as [MS-NRBF]. `src/plasmatti/nrbf.py` reads this format into plain numbers and texts and never loads or runs
anything named in the file. `src/plasmatti/icp_expert.py` takes the results from it.

Agilent does not publish the meaning of the parts. The rules below were found by comparing worksheets with their own exports.

| In the worksheet | Used as |
|---|---|
| `ResultsNew/WithoutRecalc/Solutions` | The measurements, in the order of the run |
| Solution type 3 | Calibration standard: its concentrations are nominal values, not measurements |
| Viewing mode 0 and 1 | Axial and radial. One worksheet names 60 lines "axial" and 60 lines "radial" in their labels, and all 120 fit. With any other code the view is recorded as unknown |
| `ConcentrationPreWeightVolumeDilution` | The concentration in the measured solution, before the dilution set in ICP Expert |
| Range code of a replicate other than 100 | Over the range of the detector (`####` in ICP Expert). The number is not used |
| Order of the replicates | The same as the numbered replicate columns of an export |
| Replicate not included | Excluded in ICP Expert. It is not used |
| Internal standard lines | Not results. They are named where one emission line is measured with two of them |

## Comparison with the exports

The 30 worksheets and their exports are public. They come from IODP Expeditions 369 (doi:10.5281/zenodo.8010908), 374
(doi:10.5281/zenodo.6515760), 395 (doi:10.5281/zenodo.15054054) and 402 (doi:10.5281/zenodo.15238514 and
doi:10.5281/zenodo.15238598), whose methods name an Agilent 5110, and from a study of ISO 12914
(https://gitlab.com/beggiatoa/testing-iso-12914, ICP Expert 7.4.1). They are not part of this repository. The exports were read by a separate program, and a difference within the rounding of the
printed number counts as equal.

| Compared | Equal | Different |
|---|---:|---:|
| Number, order and names of the solutions | 30 worksheets | 0 |
| Mean concentrations (without calibration standards and internal standards) | 24,108 | 1,653 |
| Concentrations of single replicates | 72,249 | 353 |
| Groups of the same line in one solution with equally many missing or over-range values | 19,968 | 11 |

Where the differences are:

* 1,620 means are in one worksheet (Expedition 369, U1512). Its intensities also differ from the export, so the two files
  probably come from different states of the processing. The cause is not known.
* 17 means are of one line in one worksheet (Expedition 402, U1612, Si 288.158 nm). The cause is not known.
* 16 means are of a calibration blank whose replicates were excluded in ICP Expert (Expedition 374, U1525A run 1). The
  export gives 0 and Plasmatti gives no value. The 11 groups belong to the same blank.
* 335 replicates are in the last two solutions of the same run, where the worksheet has a dilution of 10 and the export 1.
* 18 replicates (Expedition 369, U1516AC) differ in the last printed digit.

## Damaged or changed worksheets

A worksheet holds a list of its own parts, and in all 30 worksheets this list fits the parts exactly. Plasmatti refuses a
worksheet when a part is missing, added or there twice, when the measurements are not numbered without a gap, when their
times do not increase, or when they do not all have the same emission lines. This was tried on four of the worksheets
with measurements removed, repeated, exchanged and renamed, with files that were cut, and with single bytes changed. No
trial gave another number than the intact file, with one exception. When the last measurement and its entry in the list
are both removed, the file looks complete, and Plasmatti cannot see that something is missing. This does not happen
when a file is damaged in copying.

## Not tested

Worksheets with a weight or volume other than 1, worksheets that ICP Expert recalculated later, and the database version of
ICP Expert. A worksheet in which an expected part is missing is refused with a message that asks for an export.
