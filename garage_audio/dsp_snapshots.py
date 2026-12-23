"""Named DSP configurations in one bounded private JSON file (stdlib only).

The store only keeps records. It never decides what is safe to play: a restored configuration
passes every check a new one does (``control_bridge``, then the device worker).

A file that cannot be read back exactly is reported and left alone, never overwritten. Nothing is
pruned: a full store refuses until the caller deletes a snapshot.
"""
import copy
import json
import math
import os
import re
import secrets
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from . import private_records
from .capability_registry import CapabilityError

SCHEMA = 1
MAX_SNAPSHOTS = 32
MAX_NAME, MAX_NOTE = 60, 200
MAX_BYTES = 512 * 1024
FIELDS = {'id', 'name', 'note', 'created', 'revision', 'configuration'}

# Text rule for a new name or note. A bad one is refused, never cleaned; stored records are not checked.
#  - Refused anywhere: control characters (Cc; a note may hold newlines), lone surrogates (Cs; not valid
#    UTF-8), format characters (Cf: zero-width space, soft hyphen, direction marks and overrides, ...), line and
#    paragraph separators (Zl, Zp) and the whole tag block, whose unassigned code points are not Cf.
#  - Allowed: U+200C and U+200D, which emoji and some scripts need.
#  - INVISIBLE holds characters that draw nothing but are not Cf. Next to visible text they are allowed (an
#    emoji is often followed by a variation selector); a name of only these, joiners and spaces is refused.
#  - The duplicate check ignores joiners and INVISIBLE, so names that differ only in these count as the same.
JOINERS = '\u200c\u200d'
TAGS = range(0xE0000, 0xE0080)
INVISIBLE = frozenset(map(chr, (
    0x034F,                                    # combining grapheme joiner
    0x115F, 0x1160, 0x3164, 0xFFA0,            # Hangul fillers
    0x17B4, 0x17B5,                            # Khmer inherent vowels
    *range(0x180B, 0x1810),                    # Mongolian variation selectors; U+180E is Cf, so refused anyway
    0x2065, *range(0xFFF0, 0xFFF9),            # unassigned, reserved as invisible
    0x2800,                                    # blank braille pattern
    0x16FE4,                                   # Khitan small script filler
    0x1D159,                                   # musical symbol null notehead
    *range(0xFE00, 0xFE10),                    # variation selectors
    *range(0xE0080, 0xE1000),                  # variation selectors supplement; the rest is reserved
)))


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _refused_character(text, allowed=''):
    """The first character that may not be in a new name or note, or None."""
    return next((c for c in text if c not in JOINERS and c not in allowed
                 and (unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') or ord(c) in TAGS)), None)


def _check_text(name, note):
    for field, text, allowed in (('name', name, ''), ('note', note, '\n')):
        bad = _refused_character(text, allowed)
        if bad is not None:  # only the code point: the character itself could garble the message
            raise CapabilityError('invalid_arguments', f'The {field} contains a control or invisible character '
                                  f'(U+{ord(bad):04X})', [f'Send the {field} again without this character'])
    if all(c.isspace() or c in JOINERS or c in INVISIBLE for c in name):
        raise CapabilityError('invalid_arguments', 'The name has no visible character', ['Choose another name'])


def _name_key(name):
    """Names with the same key count as the same name. The key is only compared, never stored."""
    # Drop first: an invisible character between a letter and its accent would stop NFKC from joining them.
    visible = ''.join(c for c in name if c not in JOINERS and c not in INVISIBLE)
    folded = unicodedata.normalize('NFKC', visible).casefold()  # which can undo the normal form, so repeat it
    return ' '.join(unicodedata.normalize('NFKC', folded).split())


def _usable(record):
    return (isinstance(record, dict) and set(record) == FIELDS
            and isinstance(record['id'], str) and re.fullmatch('[a-f0-9]{32}', record['id']) is not None
            and isinstance(record['name'], str) and 1 <= len(record['name']) <= MAX_NAME
            and isinstance(record['note'], str) and len(record['note']) <= MAX_NOTE
            and _number(record['created']) and type(record['revision']) is int
            and isinstance(record['configuration'], dict) and bool(record['configuration']))


class SnapshotStore:
    def __init__(self, path, clock=time.time):
        self.path, self.clock, self.lock = Path(path), clock, threading.Lock()

    @contextmanager
    def _directory(self):
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            private_records.check(os.fstat(fd), True)  # another user could replace the file in an open directory
            yield fd
        finally:
            os.close(fd)

    def _read(self):
        """Every record, oldest first. Only an absent file (or directory) counts as empty."""
        try:
            try:
                with self._directory() as fd:
                    data = private_records.read(fd, self.path.name, MAX_BYTES)  # O_NOFOLLOW; private, regular file
            except FileNotFoundError:
                return []
            records = data['snapshots']
            if (set(data) != {'schema', 'snapshots'} or data['schema'] != SCHEMA or not isinstance(records, list)
                    or len(records) > MAX_SNAPSHOTS or not all(map(_usable, records))
                    or len({r['id'] for r in records}) != len(records)):
                raise ValueError('Snapshot file invalid')
            return records
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise CapabilityError('snapshots_unreadable', 'The snapshot file cannot be read; it was left as it is',
                                  ['The owner checks dsp-snapshots.json in the dashboard state directory: a private '
                                   'file (mode 600) with valid content, in a private directory (mode 700). Move a '
                                   'damaged file away to start again']) from None

    def _write(self, data):
        try:
            with self._directory() as fd:
                private_records.write(fd, self.path.name, data)  # temporary file, fsync, rename; mode 0600
        except (OSError, ValueError):
            raise CapabilityError('snapshots_not_saved', 'The snapshot file could not be written',
                                  ['Check the free space and permissions of the dashboard state directory']) from None

    @staticmethod
    def _encode(records):
        return json.dumps({'schema': SCHEMA, 'snapshots': records}, allow_nan=False).encode()

    @staticmethod
    def _full(records):
        oldest = min(records, key=lambda r: r['created'], default=None)
        return CapabilityError('snapshot_limit', 'The snapshot store is full; nothing is deleted automatically',
                               ['Delete a snapshot that is no longer needed with dsp_snapshot_delete'],
                               maximum=MAX_SNAPSHOTS,
                               oldest=oldest and {k: oldest[k] for k in ('id', 'name', 'created')})

    @staticmethod
    def _find(records, identifier):
        record = next((r for r in records if r['id'] == identifier), None)
        if record is None:
            raise CapabilityError('snapshot_not_found', 'No such snapshot', ['Use an id from dsp_snapshot_list'])
        return record

    def list(self):
        with self.lock:
            return self._read()

    def get(self, identifier):
        with self.lock:
            return self._find(self._read(), identifier)

    def save(self, name, configuration, revision, note=''):
        if not isinstance(name, str) or not isinstance(note, str):
            raise CapabilityError('invalid_arguments', 'The name and the note must be text',
                                  ['Send the name and the note as strings'])
        given, name = name, name.strip()
        if not 1 <= len(name) <= MAX_NAME or len(note) > MAX_NOTE:
            raise CapabilityError('invalid_arguments', f'A name has 1-{MAX_NAME} characters and is not blank; a note '
                                  f'has at most {MAX_NOTE}', ['Choose another name or a shorter note'])
        _check_text(given, note)  # as given: strip() also removes some control characters, such as a newline
        with self.lock:
            records = self._read()
            if any(_name_key(r['name']) == _name_key(name) for r in records):
                raise CapabilityError('snapshot_name_taken', 'A snapshot with this name exists already',
                                      ['Choose another name, or delete the existing snapshot first'])
            if len(records) >= MAX_SNAPSHOTS:
                raise self._full(records)
            record = {'id': secrets.token_hex(16), 'name': name, 'note': note, 'created': self.clock(),
                      'revision': revision, 'configuration': copy.deepcopy(configuration)}
            if not _usable(record):  # it would make the whole file unreadable
                raise CapabilityError('snapshots_not_saved', 'The configuration could not be saved as a valid record',
                                      ['Read dsp_status; the dashboard and the audio worker may be different versions'])
            data = self._encode([*records, record])
            if len(data) > MAX_BYTES:
                raise self._full(records)
            self._write(data)
            return record

    def delete(self, identifier):
        with self.lock:
            records = self._read()
            record = self._find(records, identifier)
            self._write(self._encode([r for r in records if r is not record]))
            return record
