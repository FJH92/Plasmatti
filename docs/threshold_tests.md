# Thresholds of Plasmatti tested on archived instrument runs

These tests support the thresholds of the calculation rules (article, Table 3 and Section 2.3). They were run on archived instrument runs, which are not part of the repository; the tables give counts and percentages only.

## Part 1. Wavelength rules

Data: archived PerkinElmer Optima runs that Plasmatti processes without questions: 27 distinct runs (24 from the archive folders, 3 found only in the instrument database). Runs found in both, or twice in the archive, are counted once. Every sample was calculated on every wavelength that has a score (Plasmatti 1.0.0, general version; the program's results were not changed for this test).

### 1. Margin for keeping the preferred wavelength when it is chosen with the standards measured with the samples (default 10 %)

274 element-runs have a preference-1 and a preference-2 wavelength with a score. The ratio score(best preference 1) / score(best preference 2) has a median of 1.00 (quartiles 0.84 to 1.21). The preferred line scores as well or better in 133 of them.

| Margin | Second choice used | Choices different from 10 % | Line pairs whose choice changes between runs |
|---|---|---|---|
| 0 % | 141 of 274 | 45 | 41 of 74 |
| 5 % | 116 of 274 | 20 | 42 of 74 |
| 10 % | 96 of 274 | 0 | 40 of 74 |
| 15 % | 85 of 274 | 11 | 39 of 74 |
| 20 % | 71 of 274 | 25 | 34 of 74 |
| 30 % | 59 of 274 | 37 | 30 of 74 |
| 50 % | 38 of 274 | 58 | 21 of 74 |
| 100 % | 24 of 274 | 72 | 12 of 74 |

(table: `docs/threshold_tests/wavelength_margin_test.csv`)

Agreement of the two wavelengths on the same samples (samples above the limit, inside the range and without high scatter on both), by score ratio:

| Score ratio | Element-runs | Samples | Difference, median | Difference, 90th percentile |
|---|---|---|---|---|
| ratio <= 1 (preferred line scores as well or better) | 133 | 795 | 2.7 % | 17.0 % |
| 1 < ratio <= 1.10 (decided by the 10 % margin) | 45 | 634 | 2.9 % | 7.9 % |
| 1.10 < ratio <= 1.50 | 58 | 540 | 2.9 % | 9.7 % |
| ratio > 1.50 | 38 | 160 | 3.1 % | 12.0 % |

In the band that the 10 % margin decides, the scores are close (median 5.75 % against 5.45 %), and the two wavelengths give results that differ by a median of 2.9 %; 95 % of these samples agree within 10 %. The data hold no true values, so they cannot show which wavelength is more accurate; they show that inside the margin the choice changes the results little.

### 2. Rules for another wavelength (at least 5 samples, median ratio 0.90 to 1.10, 75 % within 10 %)

Test: each sample with a usable value on the chosen wavelength was treated as missing, the rule was applied to the other samples of the run, and the value on the other wavelength was compared with the real one (300 element-runs with another scored wavelength, 2872 samples).

| Variant | Other wavelength used | Error, median | Error, 95th percentile | Errors over 20 % |
|---|---|---|---|---|
| current rule | 70.3 % | 3.2 % | 10.8 % | 1.3 % |
| min samples 3 | 72.2 % | 3.2 % | 11.5 % | 1.7 % |
| min samples 10 | 68.5 % | 3.2 % | 10.7 % | 1.2 % |
| tolerance 5 % | 57.3 % | 2.3 % | 6.7 % | 0.5 % |
| tolerance 15 % | 73.2 % | 3.3 % | 11.9 % | 1.3 % |
| tolerance 20 % | 76.1 % | 3.5 % | 15.3 % | 2.8 % |
| share 50 % | 74.1 % | 3.3 % | 13.3 % | 2.3 % |
| share 90 % | 64.7 % | 2.7 % | 8.7 % | 0.8 % |
| no agreement check | 100.0 % | 4.8 % | 132.4 % | 22.8 % |

(table: `docs/threshold_tests/other_wavelength_rule_test.csv`)

With the current rule, the first other wavelength was accepted for 1747 samples (median error 3.1 %, 1.2 % over 20 %) and refused for 1125 (median error 31.2 %, 56.3 % over 20 %).

Limits of this test: the samples left out are ones with a good value, inside the range; a real missing value is often a saturated reading, above the range. These runs hold only 20 samples without a value on the chosen wavelength; the current rule gave 2 of them a value. Only runs that Plasmatti processes without questions are included.


## Part 2. The two 10 % checks

Data: the same 27 distinct runs as the test of the wavelength rules (runs that Plasmatti processes without questions; runs found twice are counted once). Every sample was calculated on every wavelength with a score. There are no true values, so a result is judged by how well it agrees with the same sample on another wavelength of the same element: 13258 sample pairs, counting only results at or above the limit and inside the range.

### 3. Standard check: a standard more than 10 % from its nominal value (mark †)

On the chosen wavelengths, 1246 standard readings (before and after the samples): median deviation 2.3 %; 12.3 % are more than 10 % off.

Agreement with another wavelength whose standards are all within 5 %, by how far the standards of the first wavelength read off (the largest deviation of any of its standards in the run):

| Standards off by | Samples | Difference, median | Difference, 90th percentile | Differences over 20 % |
|---|---|---|---|---|
| 0-5 % | 2610 | 2.3 % | 11.3 % | 5.1 % |
| 5-10 % | 2048 | 3.3 % | 13.6 % | 6.2 % |
| 10-15 % | 158 | 17.7 % | 35.7 % | 29.7 % |
| 15-20 % | 43 | 6.4 % | 819.9 % | 16.3 % |
| 20-30 % | 34 | 18.4 % | 39.3 % | 47.1 % |
| over 30 % | 3 | 58.8 % | 69.6 % | 100.0 % |

(table: `docs/threshold_tests/standard_check_test.csv`)

Up to 10 % the two wavelengths agree about as well as when both read their standards well (median 2.3 % and 3.3 %). From 10 to 15 % the median difference is 17.7 %, and 29.7 % of the differences are over 20 %. Above 15 % there are only 80 samples and the results scatter (one group has a 90th percentile of 819.9 %), so the data show where the step is but say little about larger deviations.

The mark as the program sets it, per sample:

| Wavelengths marked † | Samples | Difference, median | Difference, 90th percentile | Differences over 20 % |
|---|---|---|---|---|
| 0 of 2 | 6714 | 3.2 % | 12.2 % | 5.9 % |
| 1 of 2 | 2383 | 6.6 % | 44.7 % | 21.8 % |
| 2 of 2 | 4161 | 3.0 % | 28.3 % | 13.1 % |

When both wavelengths are marked, they often agree with each other (median 3.0 %): both are then corrected with standards that read off in the same way, so agreement between them does not show that the result is right.

### 4. Precision check: RSD after the blank above 10 % (needs attention)

Of 3358 results on the chosen wavelengths at or above the limit, the check marks 314 (9.4 %). A limit of 5, 15, 20 or 30 % would mark 568, 198, 139, 70.

Agreement with another wavelength whose RSD after the blank is at most 5 %, by the RSD of the first wavelength:

| RSD after the blank | Samples | Difference, median | Difference, 90th percentile | Differences over 20 % |
|---|---|---|---|---|
| 0-2.5 % | 18499 | 2.6 % | 9.8 % | 2.4 % |
| 2.5-5 % | 2279 | 4.3 % | 19.3 % | 9.5 % |
| 5-7.5 % | 719 | 7.7 % | 38.0 % | 23.5 % |
| 7.5-10 % | 390 | 9.4 % | 43.8 % | 32.1 % |
| 10-15 % | 399 | 10.7 % | 43.3 % | 35.1 % |
| 15-20 % | 157 | 17.5 % | 44.5 % | 45.9 % |
| 20-30 % | 121 | 20.6 % | 46.3 % | 51.2 % |
| 30 % or more | 86 | 29.8 % | 86.9 % | 68.6 % |

(table: `docs/threshold_tests/precision_check_test.csv`)

The difference grows steadily with the RSD; there is no sharp step at 10 %. The limit is therefore not found in the data but follows from the reporting limit, and the data agree with that reason:

| Value / limit | Results | RSD, median | RSD, 90th percentile | RSD over 10 % |
|---|---|---|---|---|
| 1-1.5 | 162 | 13.3 % | 37.3 % | 64.2 % |
| 1.5-2 | 96 | 6.5 % | 27.1 % | 38.5 % |
| 2-3 | 156 | 5.8 % | 22.6 % | 29.5 % |
| 3-5 | 262 | 3.9 % | 15.3 % | 21.0 % |
| 5-10 | 290 | 2.5 % | 9.0 % | 8.3 % |
| 10-30 | 705 | 1.4 % | 3.4 % | 3.3 % |
| 30 or more | 1665 | 0.9 % | 2.4 % | 0.9 % |

Just above the limit (1 to 1.5 times the LOQ) the median RSD is 13.3 %, close to the 10 % expected at LOQ = 10 s; far above the limit almost no result exceeds 10 %. A result above the limit with an RSD over 10 % is as imprecise as a result at the limit, which is why it is marked.

### Limits of this test

Another wavelength is not a true value: both can be wrong in the same way (the same matrix, the same standards). The standard check uses the largest deviation of any standard of the wavelength in the whole run, not only the standards used for each sample. Only runs that Plasmatti processes without questions are included.
