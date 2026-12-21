# Post-run processing of ICP-OES data: Plasmatti and other programs

This page gives the sources for Table 2 of the article. It compares what each program does **after** the measurement, from data that already exist. "Not found" means the cited documentation does not describe the feature; it does not prove that the feature is absent. Vendor software is listed by the version whose documentation was read.

| Program | Kind, licence | Recalculation after the run | Drift correction | Outlying replicates | Wavelength choice | Record of decisions |
|---|---|---|---|---|---|---|
| **Plasmatti 1.0.0** | Open source, GPL-3.0 | Yes, from exported replicates of PerkinElmer, Agilent, Thermo Qtegra (with the concentration of each run) and Teledyne software, a WinLab32 result database, or a documented CSV format | Calibration through the blank, low and high standard, each interpolated by position between the readings before and after the samples; or a drift solution (ODP Technical Note 29) | Grubbs' test (default) or Dixon's Q test at 95 %, one test per result, only at or above the limit; or replicates excluded by hand with a reason; all removals shown | Automatic for each run, by how well each wavelength reads the standards, keeping the preferred wavelength within a set margin; another wavelength for a sample without a value, if the two agree on the other samples | Each decision with its time in the project file; a reason for answers and exclusions (required for an exclusion by hand); every rule and calculation written out in a Word report |
| PerkinElmer WinLab32 for ICP 5.0 [WG] | Vendor, proprietary | Reprocess stored result sets; recalculation from an export not found | Reslope against a standard; internal standard | Omit replicates by number; named test not found | Average of lines, or a line chosen by concentration range [WG]; further lines after acquisition only if Universal Data Acquisition was on | Audit trail in the Enhanced Security edition [WE] |
| PerkinElmer Syngistix for ICP 5.5 [S] | Vendor, proprietary | Reprocess stored data with changed method, standards or peaks; from an export not found | Reslope; internal standard referred to the first reading | Omit replicates by number; named test not found | Universal Data Acquisition allows other lines later [SU] | Enhanced Security logs events and file changes [SE] |
| Agilent ICP Expert [A2] | Vendor, proprietary; Pro feature pack [A6] | Worksheet fit and dilution can be changed after acquisition [A1, AP]; from an export not found | Internal standard relative to the first blank or standard [A4]; reslope with a subset of standards [A3]; Pro 7.8: standard bracketing, each sample between two standards, with the equations on the help page [A8] | Replicates deselected by hand; six flag rules, including high RSD (checked) | MultiCal: average, median, minimum or intensity-weighted average of selected lines (checked) | Optional audit trail; MultiCal edits logged for 21 CFR Part 11 users (checked) |
| Thermo Qtegra ISDS 2.25, iCAP PRO [Q1] | Vendor, proprietary | Change fit, forcing or weighting and recalculate the LabBook; from an export not found | Update of the calibration for later analyses, equations given [Q1, pp. 13-16–17]; internal standard | Repeats excluded by hand; named test not found | Integration areas can be shifted; next line above a set concentration (Switch Point) [Q2]; new lines after acquisition not found | Not logged when global compliance is off |
| Teledyne Leeman Prodigy7 / Salsa [L1] | Vendor, proprietary | Recalculate stored results with a changed method; from an export not found | Update of slope and intercept; internal standard ratios | Calibration replicates excluded by hand; named test not found | Lines to report are selected by hand; Full Frame can add elements [L2] | Data audit trail |
| SPECTRO Smart Analyzer Vision [V] | Vendor, proprietary | Result Control reloads, recalculates (including dilutions) and exports | Bracketing and Dynamic Measurement Correction with control samples | RSD checks per element; named test not found | Line switching by concentration range | Log-in and user actions logged |
| Analytik Jena ASpect PQ 1.4 [J] | Vendor, proprietary | Stored data reprocessed; from an export not found | Recalibration after a failed QC check | Grubbs outlier test, optional, for 3 or more repeats; excluded values marked | Not found | Optional audit module |
| ICPOES-datared v3 [R] | Open source (MATLAB/Octave), LGPL-2.1 (checked) | Yes, from Qtegra raw averages: rebuilds the calibration (checked) | Linear correction of the response against position when chosen [rprog] | Blanks and standards selected by hand; rejection test not found | Lines averaged by element, inverse-variance weighted where possible; interactive choice not found | Dated text with calibration, drift and results; edit history not found |
| easy-pues 0.1.1 [E] | Open source (Python), MIT | Reads Agilent 5800 result files and masks or flags values below LOD/LOQ (checked); no recalculation found | Not found | Not found | Automatic: each line and view scored on concentration RSD, correlation coefficient and RSE, lines with a Q flag rejected; the best line taken or agreeing lines averaged [E2] | Decisions, scores and rejection reasons as tables in Python [E2] |
| ICP-OES Auto Tool [T] | Public code (Python) | Reads WinLab .xps reports; no recalculation from replicates found | Not found | Not found | Automatic: lowest RSD after exclusion rules, with a fallback when all lines are rejected | Each line keeps the list of rules that rejected it |
| ElementaQ [Q] | Public code (Python) | Reads exported averages; no recalculation from replicates found | Correction factor interpolated by sample position between check standards | RSD flags; rejection test not found | Not found | Workbook of the calculations |
| icpms-qc 0.1.2 [I] | Open source (Python), MIT | Checks ICP Expert XLSX exports; no recalculation found | Checks internal-standard drift and standard recovery (the OES reader gives no internal-standard list, so the drift check is skipped there); correction not found | Reads the exported RSD; rejection test not found | Checks agreement between lines; automatic choice not found | Versioned rules and review reports |

## Calculation and reporting

What each program does with a measured concentration before it is reported: blank, dilution, sample mass and volume,
and detection or reporting limits. Checked on 20 December 2026 in each tool's source code or in the vendor manuals.

| Program | Calculation and reporting | Where it was found |
|---|---|---|
| **Plasmatti 1.0.0** | Dilution, sample mass and final volume read from the sample names and the dissolution file; results compared with the limit from the limit table (built-in example values or the user's own) where one is available | `preparation`, `dissolution_files`, `methods`, `core` |
| Instrument software | Dilution, sample weight and final volume can be entered for each sample | WinLab32 5.0 guide [WG], sample information (sample weights, dilutions); Syngistix Data Management [SD], "Initial Sample Weight", "Initial Volume"; Qtegra 2.10 [Q2], LabBook columns Dilution factor, Sample Weight, Final Volume |
| ICPOES-datared v3 | Calibration refitted; LOD and LOQ as 3 and 10 times the blank-equivalent concentration; dilution and sample mass not found | `ICPOESdatared_v3.m` (BEC, `lod=3*BEC`, `loq=10*BEC`) |
| easy-pues 0.1.1 | Calibration refitted (slope, intercept, R²); LOD and LOQ as 3 and 10 times the SD of the blank intensities divided by the slope; dilution and sample mass not found | `easy_pues/__init__.py` (`compute_lod_loq`) |
| ICP-OES Auto Tool | Dilution parsed from the sample ID or set for all samples; "N.D." below the lowest standard; mg/kg not computed (its own notes: needs solution volume and solid mass) | `README.md` (criterion 6, `--dilution`), `HANDOVER.md` |
| ElementaQ | Mean of the BLK blanks subtracted (not for yttrium); dilution from the sample type (for example `S_dil100`); missing, negative or "<"-marked values reported as below 10 SD of that block, multiplied by the dilution (a positive unmarked value is not tested against 10 SD); sample mass not found | `elementaq.py` (`get_dilution_factor`, step 3 and step 4) |
| icpms-qc 0.1.2 | Acceptance rules for calibration, continuing calibration verification, internal standards, duplicates and blanks (blanks against the LOQ); a cross-check refits the calibration and recalculates concentrations for comparison; final calculation not found | `paper.md`, `icpms_qc/qc/checks.py` |

"(checked)": confirmed on 18 December 2026 in the official help page or repository. The other vendor cells come from the cited manuals and were compiled on 17 December 2026; several manuals were read in third-party copies (Scribd, distributors), so the page numbers should be checked against the vendor's own copy before publication. The years of the manuals and the icpms-qc entry were checked again on 18 December 2026.

## Sources

* [WG] PerkinElmer, WinLab32 for ICP Instrument Control Software, Software Guide, release G, v5.0, November 2010, pp. 1–2, 13, 180–183, 254, 534–536.
* [WE] PerkinElmer, Bringing Performance and Productivity into Focus, Optima 7x00 Series ICP-OES Systems, p. 7.
* [S] PerkinElmer, Syngistix for ICP-OES Software User Guide, 09931145 release I, v5.5, February 2023, pp. i–ii, 2, 151, 206–208, 349–350.
* [SU] PerkinElmer, Universal Data Acquisition in Syngistix Software for Avio 550/560 Max ICP-OES, pp. 1–2.
* [SE] PerkinElmer, Syngistix for AA and ICP-OES Enhanced Security Software, Compliance with 21 CFR Part 11 Regulations FAQ, pp. 1–3.
* [A1] Agilent ICP Expert Help, Import and Export Samples and Data. https://icp-oes.help.agilent.com/en/HowTo/Software/Export.htm
* [A2] Agilent ICP Expert Help, Analysis Page. https://icp-oes.help.agilent.com/en/HowTo/Software/Analysis.htm
* [A3] Agilent ICP Expert Help, Setup the Sequence and QCs. https://icp-oes.help.agilent.com/en/HowTo/Software/Sequence.htm
* [A4] Agilent ICP Expert Help, More About Internal Standards. https://icp-oes.help.agilent.com/en/HowTo/Software/More_IntStd.htm
* [A7] R. Bradford, High Precision Analysis of Major Components in Precious Metals by ICP-OES, Agilent application note 5994-8849EN, 2025, pp. 1–2.
* [A8] Agilent ICP Expert Help, Setup and Run a Method with Standard Bracketing (equations). https://icp-oes.help.agilent.com/en/HowTo/Software/Standard_Bracketing.htm
* [A6] Agilent, ICP Expert Software Installation Instructions, G9292-90057, p. 3.
* [AP] Agilent Technologies Brasil, Guia de operação do ICP OES 5800/5900, rev. 1.2, pp. 58, 83, 87–90.
* [Q1] Thermo Scientific, iCAP PRO Series ICP-OES Software Manual (Qtegra ISDS 2.25), BRE0016950 rev. M, December 2025, pp. 2-48–49, 6-53–54, 10-46–57, 13-16–17.
* [Q2] Thermo Scientific, iCAP 7000 Plus Series ICP-OES Software Manual (Qtegra ISDS 2.10 SR3), BRE0015330 rev. C, January 2019, Table 9-9 (Switch Point) and Table 6-3 (Concentration per Run, Measured Concentration per Run); LabBook sample list columns Dilution factor, Sample Weight and Final Volume.
* [SD] PerkinElmer, Syngistix Data Management, version 1.0, release A, sample information file (Initial Sample Weight, Initial Volume).
* [L1] Teledyne Leeman Labs, Prodigy7 User Manual, 150-00371 rev. A, July 2014, pp. 1-5–6, 4-5, 5-16, 5-22–23, 7-15, 7-25–26, A-39–40.
* [L2] Teledyne Leeman Labs, Prodigy7 brochure, p. 9.
* [V] SPECTRO, What's New, Smart Analyzer Vision, history through 6.01.0951, February 2017, pp. 5, 10, 13–14, 20, 22–25.
* [R] Á. Rodés, ICPOES-datared. https://github.com/angelrodes/ICPOES-datared
* [rprog] Á. Rodés, ICPOESdatared_v3.m (source sections "Calculate and plot calibration", "export next data to text file").
* [E] C. Van Neste, easy-pues 0.1.1. https://pypi.org/project/easy-pues/
* [E2] easy-pues 0.1.1 source, `easy_pues/__init__.py` (`select_wavelengths`, `score_wavelength`), checked 20 December 2026.
* [J] Analytik Jena, Operating Manual ASpect PQ, Software for ICP-OES, version 1.4, 13-5850-012-23, edition C, April 2025, p. 45 (Grubbs outlier test) and the recalibration options of the QC actions.
* [T] Shawon559, ICP-OES Auto Tool. https://github.com/Shawon559/icp-oes-auto-tool (checked 20 December 2026)
* [Q] spectroOES, ElementaQ. https://github.com/spectroOES/ElementaQ (`interpolate_factor`, checked 20 December 2026)
* [I] L. Li, icpms-qc 0.1.2 (2026), README. https://github.com/yzoe236/icpms-qc
