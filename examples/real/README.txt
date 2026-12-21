Real example: ICP-OES run of 17 September 2026

Data from an ICP-OES run at Åbo Akademi University, published by Farzad Jafarihonar. The names of other individuals involved and other personal details are not published to ensure the confidentiality of personal data.

Instrument: PerkinElmer Optima ICP-OES, WinLab32 software.
Elements: Ca, Na, P, Si, Sr and Zn. Sample type: liquid. 86 samples.
The run was measured by the laboratory operator.

Files from the instrument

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
    The library used for this run: the built-in limit table of Plasmatti and the
    composition of the multi-element standard of the run ("SS028228", the elements
    measured at 1 and 20 mg/L). Without it, Plasmatti asks for that composition once
    (in the desktop wizard).

    The output was made by Plasmatti 1.0.0 from the CSV file, with the PDF file as a
    cross-check and the autosampler file for the sample names, in this folder:

    Windows:   set PLASMATTI_LIBRARY=method_library.json
    Others:    export PLASMATTI_LIBRARY=method_library.json

    plasmatti analyze --replicates "17092026 replicates as csv.csv" "17092026 replicates.pdf"
        --autosampler "Autosampler file.xlsx" --sample-type Liquid --confirm-preparation
        --output .

    ICP results - report.xlsx       the results, on one sheet
    ICP results - review.xlsx       the results with colours, flags and notes
    Detailed calculations.xlsx      every value and every step of the calculation
    Detailed explanations.docx      every rule and calculation, in words, with the
                                    second calculation
    Project.plasmati.json           the project file; open it in Plasmatti to see the
                                    run again and recalculate it

    Plasmatti names a new output folder after the method and the date; the folder
    was renamed "Plasmatti 1.0.0 output" for this example.

In the file properties, the publisher (Farzad Jafarihonar) is named as author of the
published copies; the files made by Plasmatti name Plasmatti.
