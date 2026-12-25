# Estimated time of processing by hand

Question: how long does it take to process an ICP-OES session by hand in a spreadsheet? This page supports the
estimates in the article (Section 4). They are estimates from typical times for each operation, not measured
times.

## Assumptions

| Operation | Assumed time |
|---|---|
| Organize the files | 30 min per session |
| Standards, blanks and emission lines | 1 min per element |
| Sample information | 15 s per sample |
| Evaluation and reporting | 3 to 10 s per result |
| Final checks | 30 min per session |

The number of results is the number of samples multiplied by the number of elements.

## Estimates

| Operation | 86 samples, 6 elements (516 results) | 85 samples, 48 elements (4,080 results) |
|---|---:|---:|
| Organize the files | 30 min | 30 min |
| Standards, blanks and emission lines | 6 min | 48 min |
| Sample information | 21.5 min | 21.3 min |
| Evaluation and reporting, 3 s per result | 25.8 min | 204 min |
| Evaluation and reporting, 10 s per result | 86 min | 680 min |
| Final checks | 30 min | 30 min |
| **Total with 3 s per result** | **1.9 h** | **5.6 h** |
| **Total with 10 s per result** | **2.9 h** | **13.5 h** |

The first session is the example in `examples/real`.

## Which assumption matters most

The time per result decides most of the total for a large session: with 10 s per result, it is 84 % of the total for
4,080 results and 50 % for 516 results. It depends on how closely each result is inspected and on how much of the
spreadsheet is prepared in advance, so the estimates are given as a range.

| Time per result | 516 results | 4,080 results |
|---:|---:|---:|
| 3 s | 1.9 h | 5.6 h |
| 5 s | 2.2 h | 7.8 h |
| 10 s | 2.9 h | 13.5 h |

## Time of the calculation with Plasmatti

Measured with the command line, from the instrument database to all output files, on a computer with two processor
cores:

- 516 results (`examples/real`): 3.5 to 4.0 s (five runs).
- 4,080 results: 140 s (one run).

These times do not include the work of the user, who answers the questions of Plasmatti and checks the marked results.
