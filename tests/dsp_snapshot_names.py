"""Which snapshot names and notes the store accepts, and which names count as the same.

Standard library only; every file is in a private temporary directory.
Odd characters are written as escapes so that this file stays readable.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from garage_audio.capability_registry import CapabilityError
from garage_audio.dsp_snapshots import SnapshotStore

CONFIGURATION = {'any': 'record'}
# Never allowed, in a name or a note.
REFUSED = [0x00, 0x07, 0x09, 0x0D, 0x1B, 0x7F, 0x85, 0x9B,            # control
           0x200B, 0x2060, 0xFEFF, 0x00AD,                            # zero width, soft hyphen
           *range(0x202A, 0x202F), *range(0x2066, 0x206A),            # direction overrides and isolates
           0x200E, 0x200F, 0x061C, 0x180E, 0x2061, 0xFFF9, 0x1D173,   # other format characters
           0xE0000, 0xE0001, 0xE0002, 0xE0041, 0xE007F,               # tags, two of them unassigned
           0xD800, 0xDFFF]                                            # lone surrogates
# Allowed next to visible text, but not a name on their own.
INVISIBLE = [0x200C, 0x200D, 0x034F, 0x115F, 0x1160, 0x17B4, 0x180B, 0x2065, 0x2800, 0x3164,
             0xFE00, 0xFE0F, 0xFFA0, 0xFFF0, 0xE0100, 0xE01EF]


class Names(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        os.chmod(temporary.name, 0o700)
        self.path = Path(temporary.name) / 'dsp-snapshots.json'
        self.store = SnapshotStore(self.path, clock=lambda: 1.0)

    def save(self, name, note=''):
        return self.store.save(name, CONFIGURATION, 1, note)

    def refused(self, code, name, note=''):
        with self.assertRaises(CapabilityError) as caught:
            self.save(name, note)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def test_refused_characters_in_a_name(self):
        for point in [*REFUSED, 0x0A]:
            for name in (f'a{chr(point)}b', f'{chr(point)}ab', f'ab{chr(point)}', chr(point)):
                with self.subTest(name=ascii(name)):
                    self.assertTrue(self.refused('invalid_arguments', name).isascii())
        self.assertFalse(self.path.exists())

    def test_refused_characters_in_a_note(self):
        for point in REFUSED:
            with self.subTest(point=hex(point)):
                self.assertTrue(self.refused('invalid_arguments', 'name', f'a{chr(point)}b').isascii())
        self.assertFalse(self.path.exists())
        self.assertEqual(self.save('name', 'one\ntwo\n')['note'], 'one\ntwo\n')

    def test_a_name_needs_a_visible_character(self):
        for point in INVISIBLE:
            with self.subTest(point=hex(point)):
                self.refused('invalid_arguments', chr(point))
                self.refused('invalid_arguments', f' {chr(point)} \u200d\u00a0{chr(point)}')
                name = f'{point:x} a{chr(point)}b'
                self.assertEqual(self.save(name)['name'], name)

    def test_ordinary_names_in_many_scripts_are_kept_exactly(self):
        names = ['\U0001F468\u200D\U0001F469\u200D\U0001F467 film',         # family emoji with joiners
                 '\u0645\u06CC\u200C\u062E\u0648\u0627\u0647\u0645',         # Persian word with U+200C
                 '\u2764\uFE0F', '1\uFE0F\u20E3', 'Cafe\u0301', '\u6620\u753B', '\uC601\uD654', '-6 dB / 80 Hz']
        for name in names:
            self.save(name)
        self.assertEqual([r['name'] for r in SnapshotStore(self.path).list()], names)

    def test_length_and_blank_checks_come_first(self):
        for name, note in (('', ''), ('   ', ''), ('x' * 61, ''), ('x', 'n' * 201), ('\u200b' * 61, '')):
            with self.subTest(name=ascii(name)):
                self.assertIn('1-60 characters', self.refused('invalid_arguments', name, note))
        self.save('x' * 60, 'n' * 200)

    def test_names_that_match_after_folding_are_taken(self):
        self.save('Movie night')
        for name in (' movie NIGHT ', 'Movie  night', 'Movie \u00a0 night', 'Movie\u3000night',
                     '\uFF2D\uFF4F\uFF56\uFF49\uFF45 night'):                 # full-width letters
            with self.subTest(name=ascii(name)):
                self.refused('snapshot_name_taken', name)
        self.save('Caf\u00e9')
        self.refused('snapshot_name_taken', 'Cafe\u0301')
        self.save('Movienight')

    def test_stored_records_with_odd_names_stay_usable(self):
        self.save('good')
        data = json.loads(self.path.read_text())
        odd = ['\u200b', 'a\x1b[31mb', '\u202egood', 'good ', '\ud800']
        data['snapshots'] += [{**data['snapshots'][0], 'id': f'{i:032x}', 'name': name, 'note': '\x07'}
                              for i, name in enumerate(odd)]
        self.path.write_text(json.dumps(data))
        self.assertEqual([r['name'] for r in self.store.list()], ['good', *odd])
        self.save('another')  # the odd records do not block a new one and are written back unchanged
        for i, name in enumerate(odd):
            self.assertEqual(self.store.get(f'{i:032x}')['name'], name)
            self.assertEqual(self.store.delete(f'{i:032x}')['name'], name)
        self.assertEqual([r['name'] for r in self.store.list()], ['good', 'another'])


if __name__ == '__main__':
    unittest.main()
