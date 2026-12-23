"""docs/recipes, hardware compatibility and sound troubleshooting: examples compile, links and commands exist.

No device is touched.
"""
import contextlib
import io
import json
from pathlib import Path
import re
import unittest
from garage_audio.audio_config import (DEFAULT_PROTECTION, LAYOUTS, TWEETER_HIGHPASS_MIN_HZ, compile_graph,
                                       output_roles, routed_outputs, validate_spec)
from garage_audio.audio_device import LIMITER
from garage_audio.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT/'docs/recipes'
PAGES = {'stereo-2.0.md': '2.0', 'sub-2.1.md': '2.1', 'dual-sub-2.2.md': '2.2', 'bi-amp.md': 'bi-amp'}
SECTIONS = ['Parts', 'Before you wire anything', 'Wiring', 'Example configuration', 'Safe first power-on',
            'Identify each output', 'Starting crossover and gains', 'Checks', 'Common mistakes', 'Going back']
SOUND_GUIDE = ROOT/'docs/guides/sound-troubleshooting.md'
ALL_PAGES = [ROOT/'docs/hardware-compatibility.md', SOUND_GUIDE, *sorted(RECIPES.glob('*.md'))]
LABELS = ('**Read-only.**', '**Makes sound.**')
SYMPTOMS = ('Not installed', 'Not visible in Spotify', 'Visible but silent', 'Plays but sounds wrong',
            'Measurement failed')
# Tools and commands that play something, or can.
AUDIBLE = re.compile(r'speaker_identify|measurement_start|measure_level_check|measure_sweep|playback_play'
                     r'|systemctl (?:re)?start|recovery_run')
FENCE = re.compile(r'^```(.*?)\n(.*?)^```$', re.MULTILINE | re.DOTALL)


def read(name):
    return (RECIPES/name).read_text(encoding='utf-8')


def prose(text):
    return FENCE.sub('', text)


def sections(text):
    """[(heading, body)] of the ## sections, ignoring fenced blocks."""
    parts = re.split(r'^## (.+)$', prose(text), flags=re.MULTILINE)
    return list(zip(parts[1::2], parts[2::2]))


def examples(text):
    return [json.loads(body) for info, body in FENCE.findall(text) if info == 'json audio-config']


def anchors(path):
    """GitHub heading anchors of a page (no page linked here repeats a heading it links to)."""
    headings = re.findall(r'^#{1,6} (.+)$', prose(path.read_text(encoding='utf-8')), re.MULTILINE)
    return {re.sub(r'[^\w\- ]', '', heading.strip().lower()).replace(' ', '-') for heading in headings}


class ExampleTests(unittest.TestCase):
    def each(self):
        for name, layout in PAGES.items():
            specs = examples(read(name))
            self.assertTrue(specs, name)
            for index, spec in enumerate(specs):
                with self.subTest(page=name, example=index):
                    yield layout, spec, compile_graph(spec, '/unused', DEFAULT_PROTECTION)

    def test_validates_as_the_layout_of_its_page(self):
        for layout, spec, _ in self.each():
            # validate_spec takes both forms and returns the role-based one canonical; ours already is.
            self.assertEqual(validate_spec(spec), spec)
            self.assertEqual(spec['layout'], layout)
            self.assertEqual(tuple(output_roles(spec)), LAYOUTS[layout])

    def test_limiter_is_the_last_step_on_every_output(self):
        for _, spec, graph in self.each():
            self.assertEqual(graph['pipeline'][-1], {'type': 'Filter', 'names': [LIMITER],
                                                     'channels': [output - 1 for output in routed_outputs(spec)]})
            self.assertEqual(graph['filters'][LIMITER]['type'], 'Limiter')

    def test_nothing_adds_gain(self):
        for _, _, graph in self.each():
            gains = [item['parameters']['gain'] for item in graph['filters'].values() if 'gain' in item['parameters']]
            gains += [source['gain'] for row in graph['mixers']['route']['mapping'] for source in row['sources']]
            self.assertTrue(gains)
            self.assertLessEqual(max(gains), 0)

    def test_bi_amp_tweeters_have_a_high_pass(self):
        seen = 0
        for layout, spec, graph in self.each():
            if layout != 'bi-amp': continue
            self.assertGreaterEqual(spec['crossover']['tweeter_highpass_hz'], TWEETER_HIGHPASS_MIN_HZ)
            for role in ('high_left', 'high_right'):
                # After the mixer, the first filters on a tweeter output are its high-pass.
                step = next(step for step in graph['pipeline'][2:] if spec['outputs'][role] - 1 in step['channels'])
                for name in step['names']:
                    parameters = graph['filters'][name]['parameters']
                    self.assertEqual(parameters['type'], 'Highpass')
                    self.assertGreaterEqual(parameters['freq'], TWEETER_HIGHPASS_MIN_HZ)
                seen += 1
        self.assertGreaterEqual(seen, 2)


class PageTests(unittest.TestCase):
    def test_same_sections_in_the_same_order(self):
        for name in PAGES:
            with self.subTest(name):
                self.assertEqual([heading for heading, _ in sections(read(name))], SECTIONS)

    def test_bi_amp_protects_the_tweeters_before_wiring(self):
        text = read('bi-amp.md')
        self.assertLess(text.index('\n## Before you wire anything\n'), text.index('\n## Wiring\n'))
        first = dict(sections(text))['Before you wire anything'].lstrip()
        self.assertTrue(first.startswith('### Protect the tweeters first\n'), first[:80])
        places = [first.index(phrase) for phrase in ('**The mandatory high-pass.**', '**The root-owned floor.**',
                                                     '**A series capacitor.**', '**Amplifier turn-on noise.**',
                                                     '### Then the rest')]
        self.assertEqual(places, sorted(places))

    def test_wiring_has_a_diagram(self):
        for name in PAGES:
            with self.subTest(name):
                wiring = read(name).split('\n## Wiring\n')[1].split('\n## ')[0]
                self.assertIn('```mermaid\n', wiring)

    def test_every_recipe_states_the_fixed_limits(self):
        for name in PAGES:
            body = ' '.join(dict(sections(read(name)))['Example configuration'].split())
            for phrase in ('limiter is the last stage on every output', 'EQ and shelves only cut',
                           'never below the root-owned floor', 'at most -12 dBFS', 'at most -20 dBFS',
                           'stops after 4 hours', '`Restart=no`'):
                with self.subTest(page=name, phrase=phrase):
                    self.assertIn(phrase, body)

    def test_untested_layouts_say_so(self):
        for name, layout in PAGES.items():
            if layout != '2.0':
                with self.subTest(name):
                    self.assertIn('Not tested on real hardware by the maintainers', read(name))

    def test_index_lists_every_page_and_the_unsupported_layout(self):
        text = read('README.md')
        self.assertEqual({path.name for path in RECIPES.glob('*.md')}, {*PAGES, 'README.md'})
        for name in PAGES:
            with self.subTest(name):
                self.assertIn(f']({name})', text)
                self.assertIn('](README.md)', read(name))
        self.assertIn('**Two zones**', dict(sections(text))['Not supported'])


def links(path):
    """[(target, anchor)] of the relative links on a page."""
    return re.findall(r'\]\((?!https?:)([^)#]*)#?([^)]*)\)', prose(path.read_text(encoding='utf-8')))


def subcommands(text):
    """Words that follow the garage-audio command in inline code and fenced blocks, also after its sudo form."""
    code = [body for _, body in FENCE.findall(text)] + re.findall(r'`([^`\n]+)`', prose(text))
    return [word for part in code for word in re.findall(r'garage-audio(?:\)")? +([a-z][\w-]*)', part)]


def known(subcommand):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            build_parser().parse_args([subcommand, '--help'])
        except SystemExit as stop:
            return stop.code == 0
    return False


class AllPagesTests(unittest.TestCase):
    def test_relative_links_and_anchors_exist(self):
        for page in ALL_PAGES:
            self.assertTrue(links(page), page.name)
            for target, anchor in links(page):
                with self.subTest(page=page.name, target=target, anchor=anchor):
                    path = page.parent/target if target else page
                    self.assertTrue(path.exists())
                    if anchor: self.assertIn(anchor, anchors(path))

    def test_no_link_to_pages_that_are_not_here_yet(self):
        for page in ALL_PAGES:
            with self.subTest(page.name):
                names = {Path(target).name for target, _ in links(page)}
                self.assertFalse(names & {'everyday-operations.md', 'uninstall.md'})

    def test_every_garage_audio_subcommand_exists(self):
        found = {(page.name, word) for page in ALL_PAGES for word in subcommands(page.read_text(encoding='utf-8'))}
        self.assertLessEqual({(SOUND_GUIDE.name, word) for word in ('status', 'doctor', 'support-bundle')}, found)
        for page, word in sorted(found):
            with self.subTest(page=page, subcommand=word):
                self.assertTrue(known(word))
        # The check itself notices a command that does not exist, in both ways of writing it.
        self.assertEqual(subcommands('`garage-audio repair`, `sudo "$(command -v garage-audio)" fix`'), ['repair', 'fix'])
        self.assertFalse(known('repair'))


class SoundGuideTests(unittest.TestCase):
    def setUp(self):
        self.text = SOUND_GUIDE.read_text(encoding='utf-8')

    def steps(self):
        """Every numbered step with its indented lines."""
        return re.findall(r'^ *\d+\. .*(?:\n +\S.*)*', prose(self.text), re.MULTILINE)

    def test_every_step_starts_with_its_only_label(self):
        self.assertGreater(len(self.steps()), 20)
        for step in self.steps():
            with self.subTest(step[:70]):
                self.assertRegex(step, r'^\d+\. \*\*(?:Read-only|Makes sound)\.\*\* ')
                self.assertEqual(sum(step.count(label) for label in LABELS), 1)

    def test_every_step_says_what_to_expect_and_what_to_do_next(self):
        for step in self.steps():
            for part in ('* **Expected:**', '* **Likely cause', '* **Next step:**'):
                with self.subTest(step=step[:70], part=part):
                    self.assertEqual(step.count(part), 1)

    def test_commands_that_play_are_labelled(self):
        self.assertTrue([step for step in self.steps() if AUDIBLE.search(step)])
        for step in self.steps():
            if AUDIBLE.search(step):
                with self.subTest(step[:70]):
                    self.assertIn('**Makes sound.**', step)
        outside = prose(self.text)
        for step in self.steps(): outside = outside.replace(step, '')
        self.assertIsNone(AUDIBLE.search(outside))

    def test_each_path_starts_read_only(self):
        for part in re.split(r'^#{2,3} ', prose(self.text), flags=re.MULTILINE):
            first = re.search(r'^1\. .*', part, re.MULTILINE)
            if first:
                with self.subTest(part.split('\n')[0]):
                    self.assertIn('**Read-only.**', first[0])

    def test_decision_tree_covers_every_section(self):
        tree = self.text.split('```mermaid\n')[1].split('```')[0]
        self.assertEqual(tuple(re.findall(r'Q --> \w+\["(.+?)"\]', tree)), SYMPTOMS)
        headings = [heading for heading, _ in sections(self.text)]
        self.assertEqual([heading for heading in headings if heading in SYMPTOMS], list(SYMPTOMS))
        leaves = re.findall(r'^  \w\d? --> \w\d\["(.+?)"\]', tree, re.MULTILINE)
        self.assertEqual(leaves, re.findall(r'^### (.+)$', prose(self.text), re.MULTILINE))

    def test_operator_page_is_linked_without_an_anchor(self):
        anchors_used = {anchor for target, anchor in links(SOUND_GUIDE) if target == 'troubleshooting.md'}
        self.assertEqual(anchors_used, {''})


if __name__ == '__main__':
    unittest.main()
