# Public files used for testing

Plasmatti was tested with public files of different instruments. The files are not part of this repository. Only invented
files are used in the automatic tests (`tests/files`).

A file is listed here if Plasmatti could read its concentrations. This does not mean that every file could be calculated.
For some of them, Plasmatti asks questions first, for example about the unit or about the names of the standards.

| Software of the instrument | Data | Source |
|---|---|---|
| Agilent ICP Expert, worksheets (`.esws`) and exports | IODP Expedition 369 | doi:10.5281/zenodo.8010908 |
| | IODP Expedition 374 | doi:10.5281/zenodo.6515760 |
| | IODP Expedition 395 | doi:10.5281/zenodo.15054054 |
| | IODP Expedition 397 | doi:10.5281/zenodo.12573087 |
| | IODP Expedition 402 | doi:10.5281/zenodo.15238514 and doi:10.5281/zenodo.15238598 |
| | Test of ISO 12914 | https://gitlab.com/beggiatoa/testing-iso-12914 |
| Agilent ICP Expert, worksheets | IODP Expedition 392 | doi:10.5281/zenodo.18986064 |
| Agilent ICP Expert, exports | IODP Expedition 371 | doi:10.5281/zenodo.11238388 |
| | IODP Expedition 378 | doi:10.5281/zenodo.10809943 |
| | IODP Expedition 382 | doi:10.5281/zenodo.8257108 |
| | IODP Expedition 395E | doi:10.5281/zenodo.10652143 |
| | IODP Expedition 396 | doi:10.5281/zenodo.7806178 |
| | IODP Expedition 398 | doi:10.5281/zenodo.12811925 |
| | IODP Expedition 399 | doi:10.5281/zenodo.17213218 |
| | IODP Expedition 400 | doi:10.5281/zenodo.15366867 |
| | IODP Expedition 403 | doi:10.5281/zenodo.18436019 |
| Teledyne Leeman Prodigy, exports | IODP Expedition 350 | doi:10.5281/zenodo.7502137 |
| | IODP Expedition 351 | doi:10.5281/zenodo.7072489 and doi:10.5281/zenodo.7072700 |
| | IODP Expedition 353 | doi:10.5281/zenodo.14003963 |
| | IODP Expedition 362 | doi:10.5281/zenodo.19867154 |
| | IODP Expedition 363 | doi:10.5281/zenodo.10425520 |
| Thermo Qtegra, exports | Á. Rodés, ICPOES-datared | https://github.com/angelrodes/ICPOES-datared |
| | University of Cambridge | doi:10.17863/CAM.116966 |

The PerkinElmer files of the tests are not public, except the session in `examples/real`.

How the Agilent worksheets were compared with their exports is described in `agilent_worksheets.md`.
