Real example: ICP-OES run of 17 September 2026

Data from an ICP-OES run at Åbo Akademi University, published by Farzad Jafarihonar. The names of other individuals involved and other personal details are not published to ensure the confidentiality of personal data.

Instrument: PerkinElmer Optima ICP-OES, WinLab32 software.
Elements: Ca, Na, P, Si, Sr and Zn. Sample type: liquid. 86 samples.
The run was measured by the laboratory operator.

Files from the instrument

17092026 results.mdb
    The result database of the instrument software with this run only: the readings,
    the instrument's calibration standards and the emission spectra. It was made from
    the results.mdb of the instrument, which holds many runs. The name of a person in
    the name of the run was replaced by "Data", and the serial number of the
    instrument by "removed". It is a copy of 14 tables of the
    database; no other value in them was changed.

17092026 replicates as csv.csv
    The replicate export of the run from the instrument software, as exported.
    Not changed in any way.

17092026 replicates.pdf
    The replicate report of the run from the instrument software. The pages are not
    changed; only the document information (author and subject) was added.

Autosampler file.xlsx
    The run order (autosampler positions), made by the laboratory operator.
    The project name in cell A2 was replaced by "Example project". Nothing else in
    the sheets was changed.

Processing by hand

17092026 avg (processed by hand).xlsx
    The processing of the same run by hand in a spreadsheet by the laboratory
    operator, with all its formulas. Only Ca, Na and P were processed in this
    workbook. It was saved from .xls as .xlsx; every number and every formula is
    unchanged. A sheet "About this file" and cell notes were added to explain the
    calculation.

Processing with Plasmatti (folder "Plasmatti 1.0.0 output")

method_library.json
    The library used for this run: its limit table (the same values as the example
    table in Plasmatti) and the composition of the multi-element standard of the run
    ("SS028228", the elements measured at 1 and 20 mg/L). Without it, Plasmatti asks for
    that composition once (in the desktop wizard), and the results have no reporting
    limits.

    The output was made by Plasmatti 1.0.0 from the database "17092026 results.mdb", in
    this folder:

    Windows:   set PLASMATTI_LIBRARY=method_library.json
    Others:    export PLASMATTI_LIBRARY=method_library.json

    plasmatti analyze --replicates "17092026 results.mdb" --sample-type Liquid
        --confirm-preparation --output .

    The CSV file (with the autosampler file for the sample names) and the PDF file hold
    the same readings, but not the calibration standards. With them, Plasmatti chooses
    the emission lines with the standards measured before and after the samples, and
    takes other lines for Ca (317.933 axial), Si (251.611 radial) and Sr (407.771 radial).

    ICP results - report.xlsx       the results, on one sheet
    ICP results - review.xlsx       the results with colours, flags and notes
    Detailed calculations.xlsx      every value and every step of the calculation
    Detailed explanations.docx      every rule and calculation, in words, with the
                                    second calculation
    Project.plasmati.json           the project file; open it in Plasmatti to see the
                                    run again and recalculate it

    Plasmatti names a new output folder after the method and the date; the folder
    was renamed "Plasmatti 1.0.0 output" for this example.

Comparison of the two

Comparison by hand and Plasmatti (258 results).csv
    Every Ca, Na and P result of the 86 samples, by hand and by Plasmatti, with the
    differences in percent of the result by hand. Both use the emission lines of the
    spreadsheet (Ca 315.887 radial, Na 589.592 radial, P 213.617 axial). Plasmatti
    chooses the same lines itself when it reads the database.
    "Same rule"     each result corrected with one standard, as in the spreadsheet
    "Default rule"  the calibration line through the blank and both standards
    The last columns give the part of the difference that comes from the rule and the
    number of replicates that Grubbs' test removed.
    The Ca, Na and P results in "Plasmatti 1.0.0 output" are those of the default rule.

In the file properties, the publisher (Farzad Jafarihonar) is named as author of the
published copies; the files made by Plasmatti name Plasmatti.
