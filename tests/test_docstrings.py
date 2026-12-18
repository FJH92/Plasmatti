"""Every public function and class of the package has a docstring, and so has every public method outside the
desktop modules (reviewer point: the code is documented)."""
import ast
import unittest

from plasmatti_target import ROOT

PACKAGE = ROOT / 'src' / 'plasmatti'


class Docstrings(unittest.TestCase):
    def test_public_names_have_docstrings(self):
        missing = []
        for path in sorted(PACKAGE.rglob('*.py')):
            module = path.relative_to(PACKAGE).as_posix()
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith('_'):
                    if ast.get_docstring(node) is None:
                        missing.append(f'{module}: {node.name}')
                    if isinstance(node, ast.ClassDef) and not module.startswith('gui/'):
                        for item in node.body:
                            if (isinstance(item, ast.FunctionDef) and not item.name.startswith('_')
                                    and ast.get_docstring(item) is None):
                                missing.append(f'{module}: {node.name}.{item.name}')
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
