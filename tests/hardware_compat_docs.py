"""docs/hardware-compatibility.md: its generated table matches the profiles. No device is touched."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from garage_audio import hardware_profile as hp

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT/'docs/hardware-compatibility.md'
SPEC = importlib.util.spec_from_file_location('gen_hardware_compat', ROOT/'scripts/gen-hardware-compat.py')
gen = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gen)


def generated(text):
    return text[text.index(gen.BEGIN):text.index(gen.END) + len(gen.END)]


def rows(block):
    """Profile id -> {column: cell}."""
    table = [[cell.strip() for cell in re.split(r'(?<!\\)\|', line)[1:-1]]
             for line in block.splitlines() if line.startswith('|')]
    return {cells[1].strip('`'): dict(zip(table[0], cells, strict=True)) for cells in table[2:]}


class PageTests(unittest.TestCase):
    def setUp(self):
        self.text = PAGE.read_text(encoding='utf-8')

    def test_block_equals_generator_output(self):
        self.assertEqual(generated(self.text), gen.render(hp.list_profiles()),
                         'run python3 scripts/gen-hardware-compat.py --write')

    def test_every_profile_is_listed_as_stored(self):
        table = rows(generated(self.text))
        profiles = hp.list_profiles()
        self.assertEqual(list(table), [profile.id for profile in profiles])
        for profile in profiles:
            with self.subTest(profile.id):
                self.assertEqual(table[profile.id]['Status'], profile.status)
                self.assertEqual(table[profile.id]['Name'], profile.name)

    def test_serial_warning_and_report_form(self):
        self.assertIn('**Do not post serial numbers.**', self.text)
        self.assertIn('(../.github/ISSUE_TEMPLATE/install_report.yml)', self.text)

    def test_relative_links_exist(self):
        for target in re.findall(r'\]\(([^)#]+)[^)]*\)', self.text):
            with self.subTest(target):
                self.assertTrue((PAGE.parent/target).exists())


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.page = self.directory/'page.md'
        self.page.write_text(PAGE.read_text(encoding='utf-8'), encoding='utf-8')

    def run_main(self, *argv, extra_dirs=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = gen.main(argv, page=self.page, extra_dirs=extra_dirs)
        return status, err.getvalue()

    def add_profile(self):
        directory = self.directory/'profiles'
        directory.mkdir()
        (directory/'test-dac.json').write_text(json.dumps({
            'schema': 1, 'id': 'test-dac', 'name': 'Test | DAC', 'status': 'community',
            'match': {'vendor': 'abcd', 'product': '1234'},
            'playback': {'channels': 3, 'format': 'S32_LE', 'rate': 48000},
            'outputs': [1, 2], 'sub_outputs': [1, 2, 3], 'notes': 'Two\nlines <!-- x -->'}))
        return directory

    def test_added_profile_makes_the_page_stale_until_written(self):
        directory = self.add_profile()
        before = self.page.read_text(encoding='utf-8')
        self.assertEqual(self.run_main('--check')[0], 0)
        status, message = self.run_main('--check', extra_dirs=directory)
        self.assertEqual(status, 1)
        self.assertIn('stale', message)
        self.assertEqual(self.page.read_text(encoding='utf-8'), before)
        self.assertEqual(self.run_main('--write', extra_dirs=directory)[0], 0)
        self.assertEqual(self.run_main('--check', extra_dirs=directory)[0], 0)
        after = self.page.read_text(encoding='utf-8')
        self.assertEqual(after.replace(generated(after), ''), before.replace(generated(before), ''))
        self.assertEqual(rows(generated(after))['test-dac'], {
            'Name': 'Test \\| DAC', 'Profile id': '`test-dac`', 'Status': 'community',
            'USB id': '`abcd:1234`', 'Channels': '3', 'Format': '`S32_LE`', 'Rate (Hz)': '48000',
            'Default outputs': '1, 2', 'With subwoofer': '1, 2, 3',
            'Layouts the channel count allows': '2.0, 2.1', 'Notes': 'Two lines &lt;!-- x -->'})

    def test_missing_or_reversed_markers_fail_without_writing(self):
        for text in ('no markers\n', gen.BEGIN + '\n', f'{gen.END}\n{gen.BEGIN}\n',
                     f'{gen.BEGIN}\n{gen.END}\n' * 2):
            for mode in ('--check', '--write'):
                with self.subTest(text=text, mode=mode):
                    self.page.write_text(text, encoding='utf-8')
                    status, message = self.run_main(mode)
                    self.assertEqual(status, 1)
                    self.assertIn('BEGIN GENERATED', message)
                    self.assertEqual(self.page.read_text(encoding='utf-8'), text)

    def test_layouts_agree_with_the_device_policy(self):
        identity = {'vendor': 'abcd', 'product': '1234', 'alsa_card': 'DAC', 'pcm': 0, 'serial': 'TEST'}
        for channels in (1, 2, 3, 4, 12, 32, 33):
            accepted = []
            for count, layouts in hp.POLICY_LAYOUTS.items():
                for layout in layouts:
                    policy = {'version': 2, 'identity': identity, 'device_uid': 1002, 'device_gid': 1003,
                              'capabilities': {'channels': channels, 'format': 'S32_LE', 'samplerate': 48000},
                              'outputs': list(range(1, count + 1)), 'layout': layout}
                    with contextlib.suppress(ValueError):
                        hp.validate_policy_v2(policy)
                        accepted.append(layout)
            with self.subTest(channels):
                self.assertEqual(gen.possible_layouts(channels), tuple(accepted))


if __name__ == '__main__':
    unittest.main()
