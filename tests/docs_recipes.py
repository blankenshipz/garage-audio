"""docs/recipes: every example configuration compiles with its protection. No device is touched."""
import json
from pathlib import Path
import re
import unittest
from garage_audio.audio_config import (DEFAULT_PROTECTION, LAYOUTS, TWEETER_HIGHPASS_MIN_HZ, compile_graph,
                                       output_roles, routed_outputs, validate_spec)
from garage_audio.audio_device import LIMITER

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT/'docs/recipes'
PAGES = {'stereo-2.0.md': '2.0', 'sub-2.1.md': '2.1', 'dual-sub-2.2.md': '2.2', 'bi-amp.md': 'bi-amp'}
SECTIONS = ['Parts', 'Before you wire anything', 'Wiring', 'Example configuration', 'Safe first power-on',
            'Identify each output', 'Starting crossover and gains', 'Checks', 'Common mistakes', 'Going back']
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

    def test_relative_links_and_anchors_exist(self):
        for name in ('README.md', *PAGES):
            for target, anchor in re.findall(r'\]\((?!https?:)([^)#]*)#?([^)]*)\)', prose(read(name))):
                with self.subTest(page=name, target=target, anchor=anchor):
                    path = RECIPES/(target or name)
                    self.assertTrue(path.is_file())
                    if anchor: self.assertIn(anchor, anchors(path))


if __name__ == '__main__':
    unittest.main()
