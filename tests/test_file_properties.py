"""Plasmatti's workbooks name Plasmatti as author and as the program that wrote them."""
import tempfile
import unittest
import zipfile
from pathlib import Path

import openpyxl

from plasmatti_target import load

P, _COMMAND, _ENV = load()


class FilePropertiesTest(unittest.TestCase):
    def test_saved_workbook_names_plasmatti(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'book.xlsx'
            wb = openpyxl.Workbook()
            wb.active['A1'] = 1.5
            P.save_workbook(wb, path)
            with zipfile.ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                app = z.read('docProps/app.xml').decode('utf-8')
                core = z.read('docProps/core.xml').decode('utf-8')
            self.assertIn('<Application>Plasmatti</Application>', app)
            self.assertNotIn('penpyxl', app + core)
            back = openpyxl.load_workbook(path)
            self.assertEqual(back.properties.creator, 'Plasmatti')
            self.assertEqual(back.active['A1'].value, 1.5)
            self.assertFalse((Path(tmp) / 'book.xlsx.part').exists())


if __name__ == '__main__':
    unittest.main()
