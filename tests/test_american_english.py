"""All texts of the program and its documents use American English and no words of older versions."""
import ast
import re
import unittest

from plasmatti_target import ROOT

BRITISH = re.compile(
    r'colou[r]|neighbou[r]|behaviou[r]|favou[r]|labou[r]\b|\bcentr[e]\b|\blitr[e]s?\b|\bmetr[e]s?\b|\bfibr[e]|\bgre[y]\b|analys(?:e|ed|ing)[ ,.]'
    r'|(?:recogn|normal|organ|minim|maxim|summar|optim|initial|character|standard|emphas|real|util|anonym)is(?:e|ed|es|ing|ation)\b'
    r'|label[l]ed|cancel[l]ed|model[l]ed|travel[l]ed|\blicenc[e]\b|catalogu[e]|sulph|alumini[u]m|whils[t]|\bpractis[e]|judgemen[t]|artefac[t]', re.I)
# words that the text check of the program replaced
OLD = re.compile(r'check standard|emission line|Advanced tools|advanced tools|CHNS')


def texts():
    """[(place, text)]: every string in the source code, and the documents."""
    for path in sorted((ROOT / 'src' / 'plasmatti').rglob('*.py')):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield f'{path.name}:{node.lineno}', node.value
    documents = [ROOT / n for n in ('README.md', 'CHANGELOG', 'CITATION.md')] + sorted((ROOT / 'docs').glob('*.md'))
    documents += sorted((ROOT / 'src' / 'plasmatti' / 'data').rglob('*.txt')) + sorted((ROOT / 'sample_data').rglob('*.txt'))
    documents += [ROOT / 'examples' / 'real' / 'README.txt']
    for path in documents:
        for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), start=1):
            yield f'{path.name}:{n}', line


class AmericanEnglish(unittest.TestCase):
    def test_spelling(self):
        found = [(place, m[0]) for place, text in texts() for m in BRITISH.finditer(text)]
        self.assertEqual(found, [])

    def test_old_words(self):
        found = [(place, m[0]) for place, text in texts() for m in OLD.finditer(text)]
        self.assertEqual(found, [])

    def test_no_dots_that_leave_something_out(self):
        found = [place for place, text in texts() if '...' in text or '\u2026' in text]
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
