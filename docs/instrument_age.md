# Age of the ICP-OES instruments in recent research papers

Question: how old are the ICP-OES instrument models used in research published from 2023 to 2026? This page
is background information and is not used in the article: older instrument models remain common, so a program that
works on exported files is also useful to laboratories that use them.

## Method

- **Sampling frame.** Research articles published from 1 January 2023 to 20 December 2026 found in OpenAlex,
  PubMed (through Europe PMC) and Crossref with the terms "ICP-OES", "ICP-AES", "inductively coupled plasma
  optical emission" or "inductively coupled plasma atomic emission" in the title or abstract: 9,386 records after
  removing duplicates and records that are not journal articles. Searched on 20 December 2026.
- **Random order.** The DOIs (lower case, sorted) were shuffled once with Python `random.Random(20261220)`.
- **Screening.** Records were read in this order. A paper was eligible when its methods describe its own ICP-OES
  measurements. Reviews, meeting abstracts, ICP-MS-only work, LIBS and spark OES were excluded. Papers whose
  methods could not be read without a subscription were replaced by the next record in the order. 879 records
  were screened: 265 eligible papers, 35 excluded, 579 not readable and replaced. Three papers used two
  instruments, so there are 268 instrument records.
- **Model and age.** The manufacturer and model were taken as written in the methods. The year in which a model
  was introduced was taken only from the manufacturer's own announcement, brochure or product page
  (`instrument_age_models.csv`, with the address of each source). Model age = year of publication minus year of
  introduction.
- **Check.** The 134 model ages were recalculated from the two files. For 25 randomly chosen papers with a
  stated model, the sentence naming the instrument was found in the paper.

## Results

| | Number |
|---|---:|
| Eligible papers | 265 |
| Instrument records | 268 |
| Records with a model whose year of introduction is documented | 134 |
| of these, model introduced more than 5 years before publication | 121 (90.3 %, 95 % CI 84.1 to 94.2 %) |
| more than 10 years before publication | 84 (62.7 %, 95 % CI 54.3 to 70.4 %) |
| more than 15 years before publication | 51 (38.1 %, 95 % CI 30.3 to 46.5 %) |
| Median model age (range) | 13 years (3 to 30) |

Confidence intervals: Wilson score, 95 %, without correction for papers from the same laboratory.

## Limits

- The sample covers published research only; routine and industrial laboratories rarely publish their methods.
- Only papers that could be read without a subscription were included (579 of 879 screened records were not
  readable and were replaced), so the sample leans towards open-access journals.
- The age of a model is not the age of the individual instrument: a laboratory can have bought its instrument
  years after the model was introduced, so the age of the instrument can be lower, and the instrument software
  can have been updated.
- Half of the instrument records (134 of 268) have no documented year of introduction (model not named, or no
  manufacturer source found). Over all 268 records, at least 84 (31.3 %) are of models more than ten years old.
- Only 15 of the 265 papers name the instrument software, and 6 give its version, so the age of the software in
  use cannot be estimated from papers.

## Files

- `instrument_age_papers.csv`: one row per instrument record: DOI, year, field, manufacturer and model as
  written, model identifier, year of introduction, model age. Empty cells: not stated in the paper or not found.
- `instrument_age_models.csv`: one row per model: year of introduction and, where found, year of
  discontinuation, with the address of the manufacturer's source.
