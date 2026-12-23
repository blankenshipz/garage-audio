"""Every relative link and anchor in the repository's Markdown resolves. Standard library only.

Reads files and nothing else; external http(s) and mailto links are not checked. Anchors follow
GitHub's heading rules. Text in fenced blocks, inline code and HTML comments is not a link.
"""
import functools
import html
import os
from pathlib import Path
import re
import unittest
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
SKIP = {'vendor', '.git', 'node_modules', 'state', 'secrets', 'venv', '.venv', 'build', 'dist'}

# Broken links in files that could not be fixed with this test: {(file, target): reason}.
# An entry that no longer matches a broken link fails the test, so remove it with the fix.
KNOWN = {}

FENCE = re.compile(r'[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)*(`{3,}(?=[^`]*$)|~{3,})(.*)$')
# A code span may cross a line break, but not into another paragraph, list item, table row or heading.
CODE = re.compile(r'(?<![`\\])(`+)(?!`)((?:(?!\n[ \t]*(?:\n|[-*+] |\d+[.)] |[#|>])).)+?)(?<!`)\1(?!`)', re.S)
COMMENT = re.compile(r'<!--.*?-->', re.S)
FRONT_MATTER = re.compile(r'\A---\n.*?\n---(?=\n|\Z)', re.S)
TITLE = r'''(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?'''
INLINE = re.compile(r'\(\s*(<[^<>\n]*>|[^\s()<]*(?:\([^\s()]*\)[^\s()]*)*)' + TITLE + r'\s*\)')
DEFINITION = re.compile(r'^[ >]*\[([^\]^][^\]]*)\]:[ \t]*\n?[ \t]*(<[^<>\n]*>|\S+)', re.M)
REFERENCE = re.compile(r'(?<!\\)\[((?:[^\[\]\\]|\\.)+)\]\[([^\[\]]*)\]')
HTML_LINK = re.compile(r'''<(?:a|img)\b[^>]*?\s(?:href|src)\s*=\s*["']([^"']*)["']''', re.I)
HTML_ID = re.compile(r'''<a\b[^>]*?\s(?:id|name)\s*=\s*["']([^"']+)["']''', re.I)
HEADING = re.compile(r'[ >]{0,3}(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$')
UNDERLINE = re.compile(r' {0,3}(?:=+|-+)[ \t]*$')
NOT_PARAGRAPH = re.compile(r'\s*$|\s*(?:[-*+] |\d+[.)] |[#|>])| {4}')


def blank(match):
    """Same length and same line breaks, so offsets and line numbers stay valid."""
    return re.sub(r'[^\n]', ' ', match.group())


def without_fences(text):
    """Blank the fenced blocks. Returns the text and the line of an unclosed fence, or None."""
    lines, fence, opened = [], None, None
    for number, line in enumerate(text.split('\n'), 1):
        match = FENCE.match(line)
        if fence is None and not match:
            lines.append(line)
            continue
        lines.append(' ' * len(line))
        if fence is None:
            fence, opened = match[1], number
        elif match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
            fence = opened = None
    return '\n'.join(lines), opened


def prose(text):
    return COMMENT.sub(blank, CODE.sub(blank, without_fences(text)[0]))


def label(text):
    return ' '.join(text.split()).casefold()


def links(text):
    """Yield (line, target); target is None where the Markdown itself is wrong."""
    plain = prose(text)

    def line(offset):
        return plain.count('\n', 0, offset) + 1
    # Start at "](" and not at "[", so an image inside a link gives both targets.
    for match in re.finditer(r'(?<!\\)\](?=\()', plain):
        target = INLINE.match(plain, match.end())
        yield line(match.start()), target[1].strip('<>') if target else None
    for match in HTML_LINK.finditer(plain):
        yield line(match.start()), match[1]
    defined = set()
    for match in DEFINITION.finditer(plain):
        defined.add(label(text[match.start(1):match.end(1)]))
        yield line(match.start(1)), match[2].strip('<>')
    for match in REFERENCE.finditer(plain):
        group = 2 if match[2] else 1
        if label(text[match.start(group):match.end(group)]) not in defined:
            yield line(match.start()), None


def slug(heading):
    """GitHub's anchor for one heading, before the suffix for repeats."""
    parts, end = [], 0

    def rendered(part):
        part = re.sub(r'!\[[^\]]*\]\([^)]*\)|<[^>]+>', '', part)
        part = re.sub(r'\[([^\]]*)\](?:\([^)]*\)|\[[^\]]*\])', r'\1', part)
        return html.unescape(re.sub(r'(?<![\w\\])(_+)(?=\S)(.+?)(?<=\S)\1(?!\w)', r'\2', part))
    for match in CODE.finditer(heading):
        parts += rendered(heading[end:match.start()]), match[2]
        end = match.end()
    text = ''.join(parts) + rendered(heading[end:])
    return re.sub(r'[^\w\- ]', '', text.strip().lower()).replace(' ', '-')


def anchors(text):
    text = FRONT_MATTER.sub(blank, text)
    plain = prose(text)
    found, repeats = set(HTML_ID.findall(plain)), {}
    raw, masked = text.split('\n'), plain.split('\n')
    for index, line in enumerate(masked):
        if HEADING.match(line):
            heading = HEADING.match(raw[index])[2] or ''
        elif index + 1 < len(masked) and UNDERLINE.match(masked[index + 1]) and not NOT_PARAGRAPH.match(line):
            heading = raw[index]
        else:
            continue
        base = name = slug(heading)
        while name in repeats:
            repeats[base] += 1
            name = f'{base}-{repeats[base]}'
        repeats[name] = 0
    return found | set(repeats)


@functools.cache
def file_anchors(path):
    return anchors(path.read_text(encoding='utf-8'))


def problem(source, target):
    """Why a link target in the file `source` is wrong, or None."""
    if target is None:
        return 'malformed link or undefined reference'
    if re.match(r'(?:https?|mailto):', target, re.I):
        return None
    if re.match(r'/home/|file:', target, re.I):
        return 'link to a local path'
    if re.match(r'//|[a-z][a-z0-9+.-]*:', target, re.I):
        return 'unsupported kind of link'
    name, _, anchor = target.partition('#')
    name, anchor = unquote(name.partition('?')[0]), unquote(anchor)
    if not name and not anchor:
        return 'empty link'
    path = source
    if name:
        path = Path(os.path.normpath(ROOT / name.lstrip('/') if name.startswith('/') else source.parent / name))
    if not path.is_relative_to(ROOT):
        return 'target is outside the repository'
    if not path.exists():
        return 'target does not exist'
    if not anchor:
        return None
    if path.suffix == '.md':
        return None if anchor in file_anchors(path) else 'no such heading or <a id>'
    lines = re.fullmatch(r'L(\d+)(?:-L(\d+))?', anchor)
    if lines and path.is_file():
        last = len(path.read_text(encoding='utf-8').splitlines())
        return None if all(1 <= int(n) <= last for n in lines.groups() if n) else 'no such line'
    return 'anchor in a file that is not Markdown'


def documents():
    for directory, names, files in os.walk(ROOT):
        names[:] = sorted(set(names) - SKIP)
        yield from (Path(directory, name) for name in sorted(files) if name.endswith('.md'))


class ParserTests(unittest.TestCase):
    def test_slugs(self):
        for heading, expected in (
                ('Two failure modes worth knowing', 'two-failure-modes-worth-knowing'),
                ('9. Measurement, room correction & more', '9-measurement-room-correction--more'),
                ('Two modes: worker (Docker) — and legacy', 'two-modes-worker-docker--and-legacy'),
                ('`GET /api/<name>` and `snake_case`', 'get-apiname-and-snake_case'),
                ('The [install](docs/x.md) *guide*, _really_', 'the-install-guide-really')):
            with self.subTest(heading):
                self.assertEqual(slug(heading), expected)

    def test_anchors(self):
        self.assertEqual(
            anchors('---\nname: x\n---\n# A\n## A ##\n### A\n```sh\n# comment\n```\nUnder\n---\n'
                    '<a id="own"></a>\n`<a id="code">`\n<!--\n# hidden\n-->\n'),
            {'a', 'a-1', 'a-2', 'under', 'own'})

    def test_links(self):
        text = ('[a](a.md) ![b](b.png "title") [![c](c.png)](c.md#x)\n[two\nlines](<d e.md>) `[no](no.md)`\n'
                '~~~\n[no](no.md)\n~~~\n<!-- [no](no.md) --> <a href="f.md">f</a> [`g`](g_(1).md)\n'
                '[h][ref] [ref][] [i][gone] [j](two words.md)\n\n[ref]: h.md#y\n')
        self.assertEqual(sorted(links(text), key=str), sorted([
            (1, 'a.md'), (1, 'b.png'), (1, 'c.png'), (1, 'c.md#x'), (3, 'd e.md'), (7, 'f.md'),
            (7, 'g_(1).md'), (8, None), (8, None), (10, 'h.md#y')], key=str))

    def test_broken_targets_are_reported(self):
        source = ROOT / 'docs/design/architecture.md'
        for target in ('no-such-file.md', '#no-such-heading', '../README.md#no-such-heading',
                       '../../../outside.md', '/home/user/x.md', 'file:///x.md', 'ftp://192.0.2.10/x', '',
                       '../../LICENSE#x', '../../LICENSE#L999999', None):
            with self.subTest(target):
                self.assertIsNotNone(problem(source, target))
        for target in ('architecture.md', '../../LICENSE', '..', '#glossary', '/README.md',
                       '../../LICENSE#L1', 'https://example.com/x#y', 'mailto:a@example.com'):
            with self.subTest(target):
                self.assertIsNone(problem(source, target))


class RepositoryTests(unittest.TestCase):
    def test_every_relative_link_and_anchor(self):
        paths = list(documents())
        self.assertIn(ROOT / 'docs/design/architecture.md', paths)
        broken, known = [], set()
        for path in paths:
            name, text = path.relative_to(ROOT).as_posix(), path.read_text(encoding='utf-8')
            unclosed = without_fences(text)[1]
            if unclosed:
                broken.append(f'{name}:{unclosed}: fenced block is never closed')
            for line, target in links(text):
                reason = problem(path, target)
                if reason and (name, target) in KNOWN:
                    known.add((name, target))
                elif reason:
                    broken.append(f'{name}:{line}: {target}: {reason}')
        self.assertEqual(broken, [], '\n' + '\n'.join(broken))
        self.assertEqual(set(KNOWN) - known, set(), 'fixed: remove from KNOWN')


class MeasurementJobsTests(unittest.TestCase):
    """docs/measurement-jobs.md describes the hardware adapter that measurement_jobs.py dispatches to."""
    STALE = ('file/null only', 'no embedded llm', 'no production hardware adapter', 'hardware is always rejected')

    @staticmethod
    def plain(text):
        return ' '.join(re.sub(r'[`*_>]', ' ', text).split()).casefold()

    def test_stale_statements_are_caught(self):
        original = self.plain('# Executable measurement jobs: file/null only\nThere is no  embedded\nLLM, paid\n'
                              'There is no production\nhardware adapter: `hardware` is always\nrejected, even')
        for stale in self.STALE:
            with self.subTest(stale):
                self.assertIn(stale, original)

    def test_page_matches_the_code(self):
        text = (ROOT / 'docs/measurement-jobs.md').read_text(encoding='utf-8')
        for stale in self.STALE:
            with self.subTest(stale):
                self.assertNotIn(stale, self.plain(text))
        code = 'hardware_prerequisites_required'
        self.assertIn(f'`{code}`', text)
        self.assertIn(f"'{code}'", (ROOT / 'garage_audio/measurement_jobs.py').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
