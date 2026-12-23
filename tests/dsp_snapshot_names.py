"""Which snapshot names and notes the store accepts, which names count as the same, and what a refused
or concurrent save leaves in the file.

Standard library only; every file is in a private temporary directory.
Odd characters are written as escapes so that this file stays readable.
"""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from garage_audio.capability_registry import CapabilityError
from garage_audio.dsp_snapshots import MAX_SNAPSHOTS, SnapshotStore

CONFIGURATION = {'any': 'record'}
# Never allowed, in a name or a note.
REFUSED = [0x00, 0x07, 0x09, 0x0D, 0x1B, 0x7F, 0x85, 0x9B,            # control
           0x200B, 0x2060, 0xFEFF, 0x00AD,                            # zero width, soft hyphen
           *range(0x202A, 0x202F), *range(0x2066, 0x206A),            # direction overrides and isolates
           0x200E, 0x200F, 0x061C, 0x180E, 0x2061, 0xFFF9, 0x1D173,   # other format characters
           0x2028, 0x2029,                                            # line and paragraph separators
           0xE0000, 0xE0001, 0xE0002, 0xE0041, 0xE007F,               # tags, two of them unassigned
           0xD800, 0xDFFF]                                            # lone surrogates
# Allowed next to visible text, but not a name on their own.
INVISIBLE = [0x200C, 0x200D, 0x034F, 0x115F, 0x1160, 0x17B4, 0x180B, 0x2065, 0x2800, 0x3164,
             0xFE00, 0xFE0F, 0xFFA0, 0xFFF0, 0x16FE4, 0x1D159, 0xE0100, 0xE01EF]


class StoreCase(unittest.TestCase):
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


class Names(StoreCase):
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
        self.save('\u1fe2')  # case folding takes this letter apart
        self.refused('snapshot_name_taken', '\u03a5\u0308\u0300')

    def test_invisible_characters_do_not_make_a_name_different(self):
        self.save('good')
        self.save('Caf\u00e9 one')
        for point in INVISIBLE:
            char = chr(point)
            for name in (f'good{char}', f'{char}good', f'go{char}od', f'GO{char}OD {char}',
                         f'Cafe{char}\u0301 {char} one'):
                with self.subTest(name=ascii(name)):
                    self.refused('snapshot_name_taken', name)
        name = 'go\u200cod two\ufe0f'  # the other way round; the stored name keeps its characters
        self.save(name)
        self.refused('snapshot_name_taken', 'good two')
        self.assertEqual([r['name'] for r in self.store.list()], ['good', 'Caf\u00e9 one', name])

    def test_a_name_or_note_that_is_not_text_is_refused(self):
        for name, note in ((None, ''), (7, ''), (['a'], ''), (b'a', ''), ('a', None), ('a', 7), ('a', ['b']), ('a', [])):
            with self.subTest(name=name, note=note):
                self.refused('invalid_arguments', name, note)
        self.assertFalse(self.path.exists())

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


class Robustness(StoreCase):
    def files(self):
        return sorted(p.name for p in self.path.parent.iterdir())

    def unreadable(self):
        """Every operation reports the file as unreadable."""
        for operation in (self.store.list, lambda: self.store.get('0' * 32), lambda: self.save('new'),
                          lambda: self.store.delete('0' * 32)):
            with self.assertRaises(CapabilityError) as caught:
                operation()
            self.assertEqual(caught.exception.code, 'snapshots_unreadable')

    def test_a_refused_save_writes_nothing(self):
        invalid = [('a\u200bb', ''), ('a\n', ''), ('\u2800', ''), ('', ''), ('x' * 61, ''),
                   ('name', '\x1b'), ('name', 'n' * 201)]
        for name, note in invalid:
            self.refused('invalid_arguments', name, note)
        self.assertEqual(self.files(), [])  # no file is created, not even a temporary one
        self.save('Movie night')
        before, info = self.path.read_bytes(), self.path.stat()
        for name, note in invalid:
            self.refused('invalid_arguments', name, note)
        self.refused('snapshot_name_taken', 'movie  NIGHT')
        self.assertEqual(self.path.read_bytes(), before)
        after = self.path.stat()  # a rewrite with the same bytes would replace the file
        self.assertEqual((after.st_ino, after.st_mtime_ns), (info.st_ino, info.st_mtime_ns))
        self.assertEqual(self.files(), [self.path.name])

    def test_one_of_eight_simultaneous_saves_of_a_name_succeeds(self):
        barrier, results = threading.Barrier(8), []

        def work():
            barrier.wait(10)
            try:
                results.append(self.save('same')['id'])
            except Exception as error:
                results.append(getattr(error, 'code', repr(error)))

        threads = [threading.Thread(target=work, daemon=True) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(len(results), 8)
        self.assertEqual(results.count('snapshot_name_taken'), 7, results)
        saved = [r['id'] for r in self.store.list()]
        self.assertEqual(saved, [r for r in results if r != 'snapshot_name_taken'])
        self.assertEqual(self.files(), [self.path.name])

    def test_a_full_store_refuses_and_deletes_nothing(self):
        names = [f'snapshot {i}' for i in range(MAX_SNAPSHOTS)]
        for name in names:
            self.save(name)
        before = self.path.read_bytes()
        self.refused('snapshot_limit', 'one more')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([r['name'] for r in self.store.list()], names)

    def test_a_symlink_is_not_followed(self):
        self.save('good')  # the target is a valid store file, so only the link can be the reason
        target = self.path.with_name('target.json')
        self.path.rename(target)
        self.path.symlink_to(target)
        before = target.read_bytes()
        self.unreadable()
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(self.files(), [self.path.name, target.name])

    def test_a_file_with_duplicate_ids_is_left_as_it_is(self):
        self.save('one')
        data = json.loads(self.path.read_text())
        data['snapshots'].append({**data['snapshots'][0], 'name': 'two'})
        self.path.write_text(json.dumps(data))
        before = self.path.read_bytes()
        self.unreadable()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.files(), [self.path.name])


if __name__ == '__main__':
    unittest.main()
