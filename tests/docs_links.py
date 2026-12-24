"""Every relative link and anchor in the repository's Markdown resolves. Standard library only.

Reads files and nothing else; external http(s) and mailto links are not checked. Anchors follow
GitHub's heading rules. Text in fenced blocks, inline code and HTML comments is not a link.
"""
import argparse
import functools
import html
import importlib
import json
import math
import os
from pathlib import Path
import re
import runpy
import sys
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


class TestGarageBuildBlueprints(unittest.TestCase):
    """examples/garage-builds/*.json: complete, host-neutral, and accepted by the real advisors."""
    DIRECTORY = ROOT / 'examples/garage-builds'
    GUIDE = ROOT / 'docs/guides/garage-build-blueprints.md'
    EXPECTED = {'budget-2car-21-shop', 'high-spl-woodshop-biamp', 'detached-pole-barn-multisub',
                'suburban-neighbor-friendly', 'compact-1car-nearfield-workbench'}
    FIELDS = {'schema', 'schema_version', 'id', 'title', 'summary', 'room', 'system', 'customize', 'checks'}
    CHECK_FIELDS = {'name', 'advisor', 'function', 'cli', 'mcp_tool', 'expect_not_fail', 'payload'}
    # advisor: (its audit function, what that takes for a payload and its result)
    AUDITS = {
        'bom': ('audit_bom_plan', lambda payload, result: {'kind': result['kind'], 'inputs': payload, 'result': result}),
        'power_grounding': ('audit_power_plan', lambda payload, result: result),
        'cabling': ('audit_cabling_plan', lambda payload, result: {'inputs': payload, 'result': result}),
        'rack_thermal': ('audit_rack_thermal_plan', lambda payload, result: {'inputs': payload, 'result': result}),
        'environment': ('audit_environment_plan', lambda payload, result: result),
        'noise_floor': ('audit_noise_plan', lambda payload, result: result)}
    HOST_VALUES = {
        'IPv4 address': re.compile(r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])'),
        'home path': re.compile(r'/(?:home|Users)/', re.I),
        'MAC address': re.compile(r'(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])', re.I)}

    @classmethod
    def setUpClass(cls):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
            cls.addClassCleanup(sys.path.remove, str(ROOT))
        cls.texts = {path.stem: path.read_text(encoding='utf-8') for path in sorted(cls.DIRECTORY.glob('*.json'))}
        cls.builds = {name: json.loads(text) for name, text in cls.texts.items()}

    def checks(self):
        for name, build in self.builds.items():
            for check in build['checks']:
                with self.subTest(build=name, check=check['name']):
                    yield check

    @staticmethod
    def host_values(text):
        patterns = {**TestGarageBuildBlueprints.HOST_VALUES,
                    'value of the author': runpy.run_path(str(ROOT / 'scripts/check-no-host-values.py'))['PATTERN']}
        return [what for what, pattern in patterns.items() if pattern.search(text)]

    def test_expected_files(self):
        self.assertEqual(set(self.builds), self.EXPECTED)

    def test_metadata(self):
        for name, build in self.builds.items():
            with self.subTest(name):
                self.assertEqual(set(build), self.FIELDS)
                self.assertEqual((build['schema'], build['schema_version'], build['id']),
                                 ('garage-audio/garage-build-blueprint', 1, name))
                texts = [build['title'], build['summary'], build['room']['notes'], *build['system'].values(),
                         *build['customize']]
                self.assertTrue(build['system'] and build['customize'])
                for text in texts:
                    self.assertIsInstance(text, str)
                    self.assertTrue(text.strip())
                self.assertEqual(set(build['room']), {'length_m', 'width_m', 'height_m', 'notes'})
                for side in ('length_m', 'width_m', 'height_m'):
                    self.assertIn(type(build['room'][side]), (int, float))
                    self.assertTrue(math.isfinite(build['room'][side]) and build['room'][side] > 0, side)
                self.assertIn(len(build['checks']), (3, 4))
                self.assertEqual(len({check['name'] for check in build['checks']}), len(build['checks']))
                for check in build['checks']:
                    self.assertEqual(set(check), self.CHECK_FIELDS)
                    self.assertIn(check['advisor'], self.AUDITS)
                    self.assertIsInstance(check['payload'], dict)
                    self.assertIs(type(check['expect_not_fail']), bool)
                    self.assertTrue(check['cli'] or check['mcp_tool'], 'neither a command nor a tool')

    def test_no_host_values(self):
        for bad in ('at 192.0.2.10', '"/home/user/x"', '/' + 'Users/x', '00:00:5e:00:53:01', '00-00-5E-00-53-01'):
            with self.subTest(bad):
                self.assertTrue(self.host_values(bad))
        for name, text in self.texts.items():
            with self.subTest(name):
                self.assertEqual(self.host_values(text), [])

    def test_advisors_accept_every_payload(self):
        for check in self.checks():
            advisor, payload = check['advisor'], check['payload']
            module = importlib.import_module(f'garage_audio.{advisor}_advisor')
            function = getattr(module, check['function'])
            # The power functions take keyword arguments; all others take the payload itself.
            result = function(**payload) if advisor == 'power_grounding' else function(payload)
            self.assertIsInstance(result, dict)
            self.assertIs(result['applied'], False)
            self.assertIs(result['live_sound_changed'], False)
            status = result['status'] if 'status' in result else result['verdict']
            self.assertIn(status, ('pass', 'warn', 'fail'))
            if check['expect_not_fail']:
                self.assertNotEqual(status, 'fail', result['violations'])
            name, plan = self.AUDITS[advisor]
            report = getattr(module, name)(plan(payload, result))
            self.assertTrue(report['safe' if advisor == 'power_grounding' else 'ok'], report['violations'])

    def test_commands_exist(self):
        from garage_audio.cli import build_parser

        def choices(parser):
            return next(action.choices for action in parser._actions if isinstance(action, argparse._SubParsersAction))
        groups = choices(build_parser())
        for check in self.checks():
            if check['cli'] is not None:
                group, action = check['cli']
                self.assertIn(group, groups)
                self.assertIn(action, choices(groups[group]))

    def test_mcp_tools_exist_and_take_the_payload(self):
        from garage_audio.ops_mcp.schema import validate
        from garage_audio.ops_mcp.tools import BY_NAME
        for check in self.checks():
            if check['mcp_tool'] is not None:
                self.assertIn(check['mcp_tool'], BY_NAME)
                validate(BY_NAME[check['mcp_tool']].schema, check['payload'])

    def test_guide(self):
        text = self.GUIDE.read_text(encoding='utf-8')
        self.assertIn('contribute-your-own-garage-build-blueprint', anchors(text))
        targets = {target for _, target in links(text)}
        for name in self.EXPECTED:
            self.assertIn(f'../../examples/garage-builds/{name}.json', targets)
        for check in self.checks():
            if check['cli'] is not None:
                self.assertRegex(text, rf"garage-audio {re.escape(' '.join(check['cli']))}(?![\w-])")
            if check['mcp_tool'] is not None:
                self.assertIn(f"`{check['mcp_tool']}`", text)


if __name__ == '__main__':
    unittest.main()
