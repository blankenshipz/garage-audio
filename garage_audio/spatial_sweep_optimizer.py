"""Combine sweeps from several spots in a garage and work out a cut-only equalizer for all of them (stdlib only).

``optimize_spatial_sweeps(sweeps, **settings)`` takes ``Sweep`` objects and the fields of ``Settings`` and returns a
plain JSON report. ``audit_preset`` does the same for a synthetic preset. The steps are also there on their own:
``parse_sweeps``, ``load_files``, ``load_directory``, ``log_grid``, ``resample``, ``level_offsets``, ``power_average``,
``spatial_sigma``, ``modal_coherence``, ``target_shape_db``, ``anchor_db``, ``find_anomalies``, ``optimize_cuts``,
``biquad_coefficients``, ``transfer_function``, ``filter_response_db``, ``assert_cut_only`` and ``camilladsp_yaml``.

Every invalid value raises ``SpatialSweepError``, a ``ValueError``. An unsafe filter or limiter raises its subclass
``SpatialSweepSafetyError``. Bools, NaN, infinities and texts are no numbers.

Input, 1 to 64 sweeps, mostly 2 to 12:

* JSON: ``{'name', 'freqs_hz', 'spl_db'[, 'phase_deg']}``, or ``{'positions': [...]}`` or ``{'sweeps': [...]}`` with a
  list of them. Other keys are ignored.
* CSV: a header with ``freq_hz,spl_db[,phase_deg]`` in any order, or rows of 2 or 3 numbers without a header.
* TXT: the REW export of a frequency response. Lines that begin with ``*`` or ``#`` are skipped.

Frequencies must rise strictly within 10 to 30000 Hz. Phase is checked but not used, as levels are averaged as power.

Aggregation:

* Every sweep is interpolated linearly in dB over the logarithm of the frequency, onto a grid of 24 points per octave
  from 20 Hz to 20 kHz. Grid points that not every sweep covers are left out; nothing is extrapolated.
* Level offset of a position = mean of the medians of all positions - its own median, with medians from 300 to 2000 Hz.
  It is added to the sweep, so that the distance of the microphone does not count.
* Spatial average = 10 * log10(mean(10^(L_i / 10))). Sigma is the population standard deviation of L_i in dB.
* Modal coherence = 1 / (1 + (sigma / 3 dB)^2). It is 1 if all spots agree and 0.5 at a sigma of 3 dB. One sweep alone
  has a sigma of 0 dB, but that proves nothing, so its coherence is set to 0.5 and nothing in it counts as verified.

Target: ``target dB = shape(f) + tilt * log2(f / 1000 Hz) + anchor`` with

    anchor = median(spatial average - shape - tilt) over the optimization band - 0.5 dB

The median ignores deep, narrow dips, and with the 0.5 dB more than half of the band lies above the target. What is
above is cut down to it. What is below stays as it is: that is why no target, not even a bright one, needs a boost.

Anomalies, compared with the target:

* ``GLOBAL_ROOM_MODE``: a peak of the average of 2.5 dB or more, at most an octave wide, not above 500 Hz, with a
  coherence of 0.5 or more. It is cut first.
* ``BROAD_EXCESS``: every other such peak: wide, above 500 Hz, or not the same at all spots.
* ``LOCALIZED_SBIR_NULL``: a dip of 4 dB or more at one or more positions, at most an octave wide, with a coherence
  below 0.5. This is interference at a nearby surface. It is searched for at every position, because an average of
  several spots hides it. ``DO_NOT_BOOST``.
* ``GLOBAL_DIP_DO_NOT_BOOST``: every other such dip. ``DO_NOT_BOOST``.

Optimizer: at each step the filter is added that most reduces ``sqrt(mean(w * error^2))``, with w = coherence above the
target and w = 1 below it. So doubtful peaks count less, while cutting too deep always counts in full. A step must
gain at least 0.05 dB and must not raise the unweighted RMS error. An excess below 1 dB is left
alone. The responses are those of the exact digital biquads of the Audio EQ Cookbook. ``max_cut_db`` limits each
single filter.

The same filters apply to every spot, so they cannot change sigma, the difference between the spots. What they reduce
in the bands of the peaks is the mean square deviation of all spots from the target.

Safety, always checked: no filter above 0 dB, limiter ceiling from -12.0 to -0.1 dBFS, a stated tweeter high-pass of at
least 800 Hz, a ported box with a subsonic high-pass of at least 0.75 of its tuning, and at most 240 min of play.

Read-only: only the given files are read. Nothing here opens a device or a network connection, or applies a filter.
"""
from __future__ import annotations

import argparse
import cmath
import csv
import dataclasses
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
from typing import Optional

SCHEMA_VERSION = 1

# Input.
SWEEP_FREQ_HZ, SWEEP_SPL_DB, SWEEP_PHASE_DEG = (10.0, 30000.0), (-200.0, 250.0), (-1e7, 1e7)
MIN_POINTS, MAX_POINTS, MAX_SWEEPS, MAX_FILE_BYTES, MAX_NAME = 2, 200_000, 64, 32 * 1024 * 1024, 64
FORMATS = {'.json': 'json', '.csv': 'csv', '.txt': 'rew'}
CSV_COLUMNS = {'freq': ('freq_hz', 'frequency_hz', 'freq', 'frequency', 'hz'),
               'spl': ('spl_db', 'spl', 'level_db', 'magnitude_db', 'db'), 'phase': ('phase_deg', 'phase')}
NUMBER = re.compile(r'[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?', re.ASCII)

# Aggregation.
GRID_HZ, DEFAULT_POINTS_PER_OCTAVE = (20.0, 20000.0), 24
REFERENCE_BAND_HZ, OPTIMIZE_BAND_HZ = (300.0, 2000.0), (25.0, 16000.0)
SIGMA_REF_DB, UNVERIFIED_COHERENCE, COHERENT = 3.0, 0.5, 0.5
WIDE_BAND_HZ = (40.0, 12000.0)              # a warning if the sweeps do not cover this
MAX_GAP_OCTAVES = 0.5                       # a warning if the points of a sweep are further apart

# Anomalies.
PEAK_DB, DIP_DB, PROMINENCE_DB = 2.5, 4.0, 1.5
NARROW_OCTAVES, MODE_CEILING_HZ = 1.0, 500.0
DO_NOT_BOOST = 'DO_NOT_BOOST'

TARGETS = {'flat': 'the same level from 20 Hz to 20 kHz',
           'harman_warm': 'gentle bass shelf of about +3 dB, falling to about -2 dB in the treble',
           'workshop_bright': 'a little more presence around 3 kHz and less bass, for a noisy workshop',
           'nearfield_bench': 'tight bass, flat midrange and a gentle roll-off above 8 kHz'}
ANCHOR_HEADROOM_DB = 0.5

# Filters.
SAMPLE_RATES = (48000, 96000)
KINDS = {'Peaking': 'Peaking', 'LowShelf': 'Lowshelf', 'HighShelf': 'Highshelf'}      # as CamillaDSP calls them
FILTER_FREQ_HZ, FILTER_Q, LOWEST_GAIN_DB = (25.0, 16000.0), (0.7, 12.0), -18.0
SHELF_Q, MAX_SHELF_Q = 0.7, 0.7071          # a cutting shelf of a higher Q rises above 0 dB next to its slope
MIN_GAIN_DB = 0.5                           # a smaller cut is not worth a filter
SEARCH_Q = (0.7, 1.0, 1.5, 2.2, 3.3, 5.0, 8.0, 12.0)
SEARCH_DEPTH, SEARCH_PEAKS = (0.6, 0.8, 1.0), 3
SHELVES = {'LowShelf': (50.0, 80.0, 125.0, 200.0), 'HighShelf': (2000.0, 3500.0, 6000.0, 9000.0)}
SEARCH_EXCESS_DB = 1.0                      # a smaller excess gets no filter; the anchor alone gives 0.5 dB

# Safety.
TWEETER_FLOOR_HZ, SUBSONIC_RATIO, PLAY_CAP_MIN = 800.0, 0.75, 240.0
RESIDUAL_WARN_DB = 6.0
ENCLOSURES = ('sealed', 'ported')
SEVERITIES = ('PASS', 'WARN', 'FAIL')

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'tilt_db_per_oct': (-3.0, 2.0, 'dB/oct'), 'max_cut_db': (LOWEST_GAIN_DB, -0.5, 'dB'),
    'limiter_ceiling_dbfs': (-12.0, -0.1, 'dBFS'), 'play_cap_minutes': (0.1, 10080.0, 'min'),
    'tweeter_hpf_hz': (20.0, 20000.0, 'Hz'), 'port_fb_hz': (10.0, 200.0, 'Hz'),
    'subsonic_hpf_hz': (5.0, 200.0, 'Hz'), 'sigma_ref_db': (0.1, 20.0, 'dB'),
    'min_improvement_db': (0.001, 3.0, 'dB')}
WHOLE = {'max_bands': (1, 12), 'points_per_octave': (6, 96)}
SAFETY_NOTE = ('Read-only: nothing was changed. The result is a prediction and not a measurement. Turn the volume down '
               'before you load or remove the filters, raise it slowly, and measure again.')

# Synthetic garages. A mode is (Hz, Q, dB at each position), a null (Hz, Q, dB) of one position.
PRESETS = {
    'two-car-concrete': {
        'description': 'two-car concrete garage: modes at 52 and 104 Hz, null at 145 Hz on the workbench',
        'positions': {'workbench': (1.5, ((145.0, 5.0, -15.0),)), 'lift_bay': (-1.0, ()), 'tool_chest': (0.5, ()),
                      'center_floor': (-2.0, ())},
        'modes': ((52.0, 5.0, (10.0, 9.0, 11.0, 8.5)), (104.0, 6.0, (7.0, 8.0, 6.5, 7.5))),
        'room_gain': 3.0, 'settings': {'target': 'harman_warm', 'tweeter_hpf_hz': 2200.0, 'enclosure': 'sealed'}},
    'single-bay-drywall': {
        'description': 'single bay with drywall: axial modes at 63 and 126 Hz, corner null at 220 Hz',
        'positions': {'bench_left': (1.0, ((220.0, 5.0, -14.0),)), 'bench_right': (0.5, ()),
                      'door_center': (-2.5, ())},
        'modes': ((63.0, 5.0, (8.0, 7.0, 9.0)), (126.0, 6.0, (6.0, 7.0, 5.5))),
        'settings': {'target': 'flat', 'enclosure': 'sealed'}},
    'detached-workshop-sub': {
        'description': 'detached workshop with a ported sub tuned to 32 Hz: mode at 41 Hz, harmonic at 82 Hz',
        'positions': {'lathe': (0.0, ()), 'welding_table': (-1.5, ((118.0, 6.0, -13.0),)), 'assembly_bench': (2.0, ()),
                      'tool_wall': (1.0, ()), 'roll_up_door': (-3.0, ())},
        'modes': ((41.0, 4.5, (11.0, 10.0, 12.0, 10.5, 9.0)), (82.0, 6.0, (6.0, 7.0, 5.0, 6.5, 7.5))),
        'room_gain': 3.0,
        'settings': {'target': 'harman_warm', 'enclosure': 'ported', 'port_fb_hz': 32.0, 'subsonic_hpf_hz': 26.0}},
    'open-door-breezeway': {
        'description': 'open door: weak bass modes, slap of the concrete from 1.2 to 3.5 kHz',
        'positions': {'inner_bench': (1.0, ()), 'center_bay': (0.0, ()), 'apron_edge': (-4.0, ((95.0, 5.0, -12.0),)),
                      'tool_cart': (0.5, ())},
        'modes': ((58.0, 4.0, (4.0, 4.5, 3.0, 4.0)), (2050.0, 0.9, (6.0, 6.5, 5.0, 6.0))),
        'settings': {'target': 'workshop_bright', 'enclosure': 'sealed'}},
    'nearfield-workbench': {
        'description': 'nearfield workbench: bounce of the desktop at 180 Hz, tweeter 3 dB too loud',
        'positions': {'left_vise': (0.5, ()), 'center_mat': (1.0, ()),
                      'soldering_station': (-1.0, ((410.0, 6.0, -12.0),))},
        'modes': ((180.0, 2.5, (6.0, 5.5, 5.0)),), 'treble': (7000.0, 3.0),
        'settings': {'target': 'nearfield_bench', 'enclosure': 'sealed', 'tweeter_hpf_hz': 2500.0}},
    'large-three-bay-shop': {
        'description': 'three bays: overlapping modes at 36, 72 and 108 Hz, severe null at 160 Hz in one spot',
        'positions': {'bay1_bench': (1.0, ()), 'bay1_lift': (0.0, ()), 'bay2_center': (-1.0, ((160.0, 5.0, -20.0),)),
                      'bay2_toolbox': (0.5, ()), 'bay3_bench': (-2.0, ()), 'bay3_door': (-3.5, ())},
        'modes': ((36.0, 4.0, (9.0, 8.0, 10.0, 8.5, 9.5, 7.5)), (72.0, 5.0, (8.0, 7.0, 9.0, 7.5, 6.5, 8.0)),
                  (108.0, 6.0, (6.0, 7.0, 5.5, 6.5, 7.5, 5.0))),
        'room_gain': 3.0, 'settings': {'target': 'harman_warm', 'enclosure': 'sealed'}},
    'single-mic-warning': {
        'description': 'only one spot measured, so modes and local nulls cannot be told apart (WARN)',
        'positions': {'workbench': (0.0, ((145.0, 5.0, -13.0),))},
        'modes': ((55.0, 5.0, (9.0,)), (110.0, 6.0, (6.0,))),
        'settings': {'target': 'flat', 'enclosure': 'sealed'}},
    'unsafe-ported-fail': {
        'description': 'ported box with its subsonic high-pass too low and a tweeter crossed at 500 Hz (FAIL)',
        'positions': {'workbench': (0.5, ()), 'center_floor': (-0.5, ()), 'door_side': (-1.5, ((130.0, 5.0, -12.0),))},
        'modes': ((45.0, 5.0, (9.0, 8.0, 10.0)), (90.0, 6.0, (6.0, 6.5, 5.5))),
        'settings': {'target': 'flat', 'enclosure': 'ported', 'port_fb_hz': 32.0, 'subsonic_hpf_hz': 18.0,
                     'tweeter_hpf_hz': 500.0}}}


class SpatialSweepError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


class SpatialSweepSafetyError(SpatialSweepError):
    """A filter or a limiter that could boost, or that is outside the safe bounds."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_filter')


def error_payload(error):
    """{'code', 'message'} of a SpatialSweepError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _within(value, name, low, high, unit=''):
    if not _is_finite(value) or not low <= value <= high:
        raise SpatialSweepError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}'.rstrip())
    return float(value) + 0.0               # no -0.0


def _band(value, name, low, high):
    if type(value) not in (list, tuple) or len(value) != 2:
        raise SpatialSweepError(f'{name}: must be a pair of frequencies')
    first, last = (_within(item, name, low, high, 'Hz') for item in value)
    if last < 2 * first:
        raise SpatialSweepError(f'{name}: must be at least one octave wide')
    return first, last


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise SpatialSweepError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _tidy(value, digits=4):
    return round(value, digits) + 0.0       # no -0.0


# ---- sweeps --------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Sweep:
    """The checked frequency response at one position."""

    name: str
    freqs_hz: tuple
    spl_db: tuple
    phase_deg: Optional[tuple] = None

    def __post_init__(self):
        if type(self.name) is not str or not self.name.strip():
            raise SpatialSweepError('name: must be a text that is not empty')
        name = ''.join(char if char.isprintable() else '?' for char in self.name.strip())[:MAX_NAME]
        object.__setattr__(self, 'name', name)
        columns = {'freqs_hz': (*SWEEP_FREQ_HZ, 'Hz'), 'spl_db': (*SWEEP_SPL_DB, 'dB')}
        if self.phase_deg is not None:
            columns['phase_deg'] = (*SWEEP_PHASE_DEG, 'degrees')
        for field, (low, high, unit) in columns.items():
            values = getattr(self, field)
            if type(values) not in (list, tuple) or not MIN_POINTS <= len(values) <= MAX_POINTS:
                raise SpatialSweepError(f'{name}: {field} must be a list of {MIN_POINTS} to {MAX_POINTS} numbers')
            object.__setattr__(self, field, tuple(
                _within(value, f'{name}: {field}[{index}]', low, high, unit) for index, value in enumerate(values)))
            if len(values) != len(self.freqs_hz):
                raise SpatialSweepError(f'{name}: {field} and freqs_hz must have the same length')
        for index, (first, second) in enumerate(zip(self.freqs_hz, self.freqs_hz[1:]), 1):
            if second <= first:
                raise SpatialSweepError(f'{name}: freqs_hz[{index}] must be above the frequency before it')

    def to_dict(self):
        """The sweep as plain JSON, in the form that ``parse_sweeps`` reads."""
        found = {'name': self.name, 'freqs_hz': list(self.freqs_hz), 'spl_db': list(self.spl_db)}
        return found if self.phase_deg is None else {**found, 'phase_deg': list(self.phase_deg)}


def _numeric(text, name, line):
    text = text.strip()
    if not NUMBER.fullmatch(text) or not math.isfinite(float(text)):
        raise SpatialSweepError(f'{name}: line {line}: must hold finite numbers')
    return float(text)


def _from_rows(name, rows):
    """A Sweep from rows of 2 numbers, or of 3 with the phase."""
    if len(rows) < MIN_POINTS:
        raise SpatialSweepError(f'{name}: needs at least {MIN_POINTS} points, found {len(rows)}')
    freqs, levels, *phase = zip(*rows)
    return Sweep(name, freqs, levels, phase[0] if phase else None)


def _content_lines(text):
    # Not splitlines, which also splits at the byte 0x85: an ellipsis in a comment of an older REW export.
    for number, line in enumerate(re.split(r'\r\n|\r|\n', text), 1):
        if line.strip() and line.lstrip()[0] not in '*#':
            yield number, line


def _parse_rew(text, name):
    rows = []
    for number, line in _content_lines(text):
        cells = line.split()
        if len(cells) not in (2, 3) or rows and len(cells) != len(rows[0]):
            raise SpatialSweepError(f'{name}: line {number}: must hold freq_hz spl_db [phase_deg] in every row')
        rows.append([_numeric(cell, name, number) for cell in cells])
    return [_from_rows(name, rows)]


def _csv_columns(cells, name):
    """The places of frequency, level and, if there is one, phase in the header."""
    header, places = [cell.strip().strip('"').lower() for cell in cells], []
    for column, aliases in CSV_COLUMNS.items():
        found = [index for index, cell in enumerate(header) if cell in aliases]
        if len(found) > 1 or not found and column != 'phase':
            raise SpatialSweepError(f'{name}: the header must name one column {aliases[0]}')
        places += found
    return places


def _parse_csv(text, name):
    rows, places, width = [], None, 0
    for number, line in _content_lines(text):
        try:
            cells = next(csv.reader([line]))
        except csv.Error as error:
            raise SpatialSweepError(f'{name}: line {number}: is not valid CSV') from error
        if places is None:
            width = len(cells)
            if not NUMBER.fullmatch(cells[0].strip()):
                places = _csv_columns(cells, name)
                continue
            if width not in (2, 3):
                raise SpatialSweepError(f'{name}: line {number}: must hold freq_hz,spl_db[,phase_deg]')
            places = range(width)
        if len(cells) != width:
            raise SpatialSweepError(f'{name}: line {number}: must have {width} columns')
        rows.append([_numeric(cells[place], name, number) for place in places])
    return [_from_rows(name, rows)]


def _parse_json(text, name):
    try:
        data = json.loads(text)             # NaN and Infinity pass here and are refused by Sweep
    except (ValueError, RecursionError) as error:
        raise SpatialSweepError(f'{name}: is not valid JSON') from error
    if type(data) is not dict:
        raise SpatialSweepError(f'{name}: must be a JSON object')
    lists = [key for key in ('positions', 'sweeps') if key in data]
    if len(lists) > 1 or lists and 'freqs_hz' in data:
        raise SpatialSweepError(f'{name}: must have only one of positions, sweeps and freqs_hz')
    entries = data[lists[0]] if lists else [data]
    if type(entries) is not list or not entries:
        raise SpatialSweepError(f'{name}: {lists[0]} must be a list that is not empty')
    found = []
    for index, entry in enumerate(entries):
        place = f'{name}: {lists[0]}[{index}]' if lists else name
        if type(entry) is not dict:
            raise SpatialSweepError(f'{place}: must be an object')
        for key in ('freqs_hz', 'spl_db'):
            if key not in entry:
                raise SpatialSweepError(f'{place}: {key} is missing')
        default = f'position_{index + 1}' if lists else name
        found.append(Sweep(entry.get('name', default), entry['freqs_hz'], entry['spl_db'], entry.get('phase_deg')))
    return found


def parse_sweeps(text, kind, name='sweep'):
    """The list of sweeps in a text of the kind ``json``, ``csv`` or ``rew``. ``name`` is for those without one."""
    if type(text) is not str:
        raise SpatialSweepError(f'{name}: must be a text')
    parsers = {'json': _parse_json, 'csv': _parse_csv, 'rew': _parse_rew}
    return parsers[_choice(kind, 'kind', parsers)](text.removeprefix('\ufeff'), name)


def _unique(sweeps):
    """The sweeps with a number after every name that is there already."""
    used, found = set(), []
    for sweep in sweeps:
        name, count = sweep.name, 1
        while name in used:
            count += 1
            name = f'{sweep.name[:MAX_NAME - 4]}-{count}'
        used.add(name)
        found.append(dataclasses.replace(sweep, name=name))
    return found


def load_files(paths):
    """The sweeps of all files. The suffix .json, .csv or .txt (REW) tells the format."""
    found = []
    for path in map(Path, paths):
        kind = FORMATS.get(path.suffix.lower())
        if kind is None:
            raise SpatialSweepError(f"{path.name or path}: must be a file of type {', '.join(FORMATS)}")
        try:
            if not path.is_file():
                raise SpatialSweepError(f'{path.name}: is not a file', 'file_unreadable')
            with path.open('rb') as file:
                raw = file.read(MAX_FILE_BYTES + 1)
        except (OSError, ValueError) as error:
            if isinstance(error, SpatialSweepError):
                raise
            raise SpatialSweepError(f'{path.name}: cannot be read', 'file_unreadable') from error
        if len(raw) > MAX_FILE_BYTES:
            raise SpatialSweepError(f'{path.name}: is larger than {MAX_FILE_BYTES} bytes')
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:          # a degree sign in the comments of an older REW export
            text = raw.decode('latin-1')
        found += parse_sweeps(text, kind, path.stem)
    return _unique(found)


def load_directory(path):
    """The sweeps of all .json, .csv and .txt files directly in a directory, ordered by file name."""
    path = Path(path)
    name = path.name or path                # '.' has no name
    try:
        files = sorted(item for item in path.iterdir() if item.suffix.lower() in FORMATS and item.is_file())
    except (OSError, ValueError) as error:
        raise SpatialSweepError(f'{name}: is not a readable directory', 'file_unreadable') from error
    if not files:
        raise SpatialSweepError(f"{name}: has no files of type {', '.join(FORMATS)}")
    return load_files(files)


# ---- aggregation ---------------------------------------------------------------------------------
def log_grid(low_hz=GRID_HZ[0], high_hz=GRID_HZ[1], points_per_octave=DEFAULT_POINTS_PER_OCTAVE):
    """Frequencies from ``low_hz`` up, evenly spaced on a log scale, none above ``high_hz``."""
    low, high = _band((low_hz, high_hz), 'grid', *SWEEP_FREQ_HZ)
    step = _whole(points_per_octave, 'points_per_octave')
    count = math.floor(step * math.log2(high / low) + 1e-9) + 1
    return tuple(min(high, low * 2 ** (index / step)) for index in range(count))


def _whole(value, name):
    low, high = WHOLE[name]
    if type(value) is not int or not low <= value <= high:
        raise SpatialSweepError(f'{name}: must be an integer from {low} to {high}')
    return value


def resample(sweep, freqs_hz):
    """The levels at rising frequencies within the sweep, linear in dB over the logarithm of the frequency."""
    freqs, levels, found, place = sweep.freqs_hz, sweep.spl_db, [], 0
    for freq in freqs_hz:
        if not freqs[0] <= freq <= freqs[-1]:
            raise SpatialSweepError(f'{sweep.name}: does not cover {freq:g} Hz')
        while place < len(freqs) - 2 and freqs[place + 1] < freq:
            place += 1
        share = math.log(freq / freqs[place]) / math.log(freqs[place + 1] / freqs[place])
        found.append(levels[place] + share * (levels[place + 1] - levels[place]))
    return found


def level_offsets(rows, freqs_hz, band_hz=REFERENCE_BAND_HZ):
    """The dB to add to every row so that the medians within the band are the same: their mean."""
    bins = [index for index, freq in enumerate(freqs_hz) if band_hz[0] <= freq <= band_hz[1]]
    if not bins:
        raise SpatialSweepError('reference_band_hz: holds no measured frequency')
    medians = [statistics.median(row[index] for index in bins) for row in rows]
    common = statistics.fmean(medians)
    return [common - median for median in medians]


def power_average(levels_db):
    """10 * log10 of the mean power of some levels in dB."""
    top = max(levels_db)                    # taken out, so that nothing overflows
    return top + 10 * math.log10(statistics.fmean(10 ** ((level - top) / 10) for level in levels_db))


def spatial_sigma(levels_db):
    """The population standard deviation in dB; 0.0 for one position."""
    mean = statistics.fmean(levels_db)
    return math.sqrt(statistics.fmean((level - mean) ** 2 for level in levels_db))


def modal_coherence(sigma_db, sigma_ref_db=SIGMA_REF_DB):
    """1 / (1 + (sigma / reference)^2): 1.0 if all positions agree, 0.5 at the reference, towards 0.0 above."""
    sigma, reference = _within(sigma_db, 'sigma_db', 0.0, 1000.0, 'dB'), _setting(sigma_ref_db, 'sigma_ref_db')
    return 1 / (1 + (sigma / reference) ** 2)


# ---- target --------------------------------------------------------------------------------------
def _raw_shape(target, freq):
    if target == 'harman_warm':
        return 3 / (1 + (freq / 150) ** 1.5) - 2 / (1 + (3000 / freq) ** 1.5)
    if target == 'workshop_bright':
        return 1.5 * math.exp(-(math.log2(freq / 3000) / 1.2) ** 2) - 1 / (1 + (freq / 150) ** 2)
    if target == 'nearfield_bench':
        return -1.5 * max(0.0, math.log2(freq / 8000)) - 1 / (1 + (freq / 60) ** 2)
    return 0.0


def target_shape_db(target, freq_hz, tilt_db_per_oct=0.0):
    """The shape of a target with the tilt added, 0 dB at 1000 Hz and without the anchor."""
    _choice(target, 'target', TARGETS)
    freq = _within(freq_hz, 'freq_hz', *SWEEP_FREQ_HZ, 'Hz')
    tilt = _setting(tilt_db_per_oct, 'tilt_db_per_oct')
    return _raw_shape(target, freq) - _raw_shape(target, 1000.0) + tilt * math.log2(freq / 1000)


def anchor_db(average_db, shape_db):
    """The level of the target: the median of average - shape, less 0.5 dB, so that it is reached by cuts alone."""
    return statistics.median(a - b for a, b in zip(average_db, shape_db, strict=True)) - ANCHOR_HEADROOM_DB


# ---- anomalies -----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Anomaly:
    """A peak or dip against the target. ``positions`` are the spots that show it."""

    kind: str
    action: str
    freq_hz: float
    deviation_db: float
    bandwidth_octaves: float
    sigma_db: float
    coherence: float
    spatially_verified: bool
    positions: tuple
    message: str

    def to_dict(self):
        """The anomaly as plain JSON."""
        found = {key: _tidy(value) if type(value) is float else value for key, value in vars(self).items()}
        return {**found, 'positions': list(self.positions)}


def _walk(values, peak, step):
    """(index, lowest value) of the lowest point on one side of a peak, before a higher value; -inf at the end."""
    index, lowest = peak, peak
    while 0 <= index + step < len(values):
        index += step
        if values[index] > values[peak]:
            return lowest, values[lowest]
        if values[index] < values[lowest]:
            lowest = index
    return lowest, -math.inf


def _peaks(values, least):
    """(index, first, last) of all prominent peaks of at least ``least``, with the bins at half their height."""
    found, start = [], 0
    while start < len(values):
        end = start
        while end + 1 < len(values) and values[end + 1] == values[start]:
            end += 1
        rises = start == 0 or values[start - 1] < values[start]
        falls = end == len(values) - 1 or values[end + 1] < values[end]
        middle = (start + end) // 2
        if rises and falls and values[middle] >= least:
            edges = []
            valleys = [_walk(values, middle, step) for step in (-1, 1)]
            if values[middle] - max(level for _, level in valleys) >= PROMINENCE_DB:
                for step, (valley, _) in zip((-1, 1), valleys):
                    edge = middle
                    while edge != valley and values[edge + step] >= values[middle] / 2:
                        edge += step
                    edges.append(edge)
                found.append((middle, *edges))
        start = end + 1
    return found


def find_anomalies(freqs_hz, average_error_db, position_errors_db, sigmas_db, coherences):
    """All Anomaly objects by frequency. The errors are levels minus target; the positions are a dict by name."""
    verified, found = len(position_errors_db) > 1, []
    step = math.log2(freqs_hz[1] / freqs_hz[0])

    def add(kind, action, index, first, last, deviation, positions, message):
        doubt = '' if verified else ' Only one spot was measured, so this is not verified.'
        found.append(Anomaly(kind, action, freqs_hz[index], deviation, (last - first + 1) * step, sigmas_db[index],
                             coherences[index], verified, tuple(positions), message + doubt))

    for index, first, last in _peaks(average_error_db, PEAK_DB):
        coherent = verified and coherences[index] >= COHERENT
        positions = [name for name, errors in position_errors_db.items() if errors[index] >= PEAK_DB]
        mode = (coherent and (last - first + 1) * step <= NARROW_OCTAVES and freqs_hz[index] <= MODE_CEILING_HZ)
        add('GLOBAL_ROOM_MODE' if mode else 'BROAD_EXCESS',
            'CUT_FIRST' if mode else 'CUT' if coherent else 'CUT_WITH_CARE', index, first, last,
            average_error_db[index], positions,
            'A room mode that all spots share. Cut it.' if mode else
            'Excess that the spots share. A cut helps.' if coherent else
            'Excess that is not known to be the same everywhere. It counts less when cutting.')

    # The deepest position at every frequency: a null in one spot hardly shows in the average.
    deepest = [-min(errors) for errors in zip(*position_errors_db.values())]
    for index, first, last in _peaks(deepest, DIP_DB):
        positions = [name for name, errors in position_errors_db.items() if errors[index] <= -DIP_DB]
        local = verified and coherences[index] < COHERENT and (last - first + 1) * step <= NARROW_OCTAVES
        add('LOCALIZED_SBIR_NULL' if local else 'GLOBAL_DIP_DO_NOT_BOOST', DO_NOT_BOOST, index, first, last,
            -deepest[index], positions,
            'Interference at a surface near this spot. A boost would waste power, stress the speaker and spoil the '
            'other spots. Move the speaker or the spot instead.' if local else
            'A dip that this equalizer leaves alone. A boost would only use up headroom.')
    return sorted(found, key=lambda item: item.freq_hz)


# ---- filters -------------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class CutFilter:
    """One filter. It is checked by ``assert_cut_only`` and not here."""

    kind: str
    freq_hz: float
    q: float
    gain_db: float

    def to_dict(self):
        """The filter as plain JSON."""
        return dataclasses.asdict(self)


def assert_cut_only(filters):
    """Return the CutFilter objects, or raise SpatialSweepSafetyError if one could boost or is out of bounds."""
    if type(filters) not in (list, tuple):  # an iterator would be used up here and then look like no filters
        raise SpatialSweepSafetyError('filters: must be a list of CutFilter')
    for index, item in enumerate(filters):
        name = f'filters[{index}]'
        if not isinstance(item, CutFilter) or type(item.kind) is not str or item.kind not in KINDS:
            raise SpatialSweepSafetyError(f"{name}: must be a CutFilter of kind {', '.join(KINDS)}")
        if not _is_finite(item.gain_db) or not LOWEST_GAIN_DB <= item.gain_db <= 0:
            raise SpatialSweepSafetyError(f'{name}: gain_db must be a finite number from {LOWEST_GAIN_DB:g} to 0 dB')
        high = FILTER_Q[1] if item.kind == 'Peaking' else MAX_SHELF_Q
        if not _is_finite(item.q) or not FILTER_Q[0] <= item.q <= high:
            raise SpatialSweepSafetyError(f'{name}: q must be a finite number from {FILTER_Q[0]:g} to {high:g}')
        if not _is_finite(item.freq_hz) or not FILTER_FREQ_HZ[0] <= item.freq_hz <= FILTER_FREQ_HZ[1]:
            raise SpatialSweepSafetyError(f'{name}: freq_hz must be a finite number from {FILTER_FREQ_HZ[0]:g} to '
                                          f'{FILTER_FREQ_HZ[1]:g} Hz')
    return filters


def assert_limiter_ceiling(value):
    """Return the limiter ceiling, or raise SpatialSweepSafetyError if it is not from -12.0 to -0.1 dBFS."""
    low, high, unit = LIMITS['limiter_ceiling_dbfs']
    if not _is_finite(value) or not low <= value <= high:
        raise SpatialSweepSafetyError(f'limiter_ceiling_dbfs: must be a finite number from {low:g} to {high:g} {unit}')
    return float(value)


def biquad_coefficients(kind, freq_hz, q, gain_db, sample_rate=48000):
    """(b0, b1, b2, a1, a2) of the Audio EQ Cookbook, divided by a0. Any gain, as this is only the formula."""
    _choice(kind, 'kind', KINDS)
    a, w = 10 ** (gain_db / 40), 2 * math.pi * freq_hz / sample_rate
    cosine, alpha = math.cos(w), math.sin(w) / (2 * q)
    if kind == 'Peaking':
        above = (1 + alpha * a, -2 * cosine, 1 - alpha * a)
        below = (1 + alpha / a, -2 * cosine, 1 - alpha / a)
    else:
        side = 1 if kind == 'LowShelf' else -1                      # a high shelf is the mirrored low shelf
        cosine, root = side * cosine, 2 * math.sqrt(a) * alpha
        above = (a * (a + 1 - (a - 1) * cosine + root), side * 2 * a * (a - 1 - (a + 1) * cosine),
                 a * (a + 1 - (a - 1) * cosine - root))
        below = (a + 1 + (a - 1) * cosine + root, side * -2 * (a - 1 + (a + 1) * cosine),
                 a + 1 + (a - 1) * cosine - root)
    return tuple(value / below[0] for value in (*above, *below[1:]))


def transfer_function(coefficients, freq_hz, sample_rate=48000):
    """The complex H(e^(j w)) of one biquad at one frequency."""
    b0, b1, b2, a1, a2 = coefficients
    z = cmath.exp(-2j * math.pi * freq_hz / sample_rate)
    return (b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z)


def _unit_circle(freqs_hz, sample_rate):
    """(z, z^2) for every frequency."""
    points = [cmath.exp(-2j * math.pi * freq / sample_rate) for freq in freqs_hz]
    return [(z, z * z) for z in points]


def _response(item, circle, sample_rate):
    b0, b1, b2, a1, a2 = biquad_coefficients(item.kind, item.freq_hz, item.q, item.gain_db, sample_rate)
    log = math.log10
    return [20 * log(abs((b0 + b1 * z + b2 * zz) / (1 + a1 * z + a2 * zz))) for z, zz in circle]


def filter_response_db(filters, freqs_hz, sample_rate=48000):
    """The summed response in dB of checked filters at each frequency."""
    circle = _unit_circle(freqs_hz, sample_rate)
    rows = [_response(item, circle, sample_rate) for item in assert_cut_only(filters)]
    return [sum(row[index] for row in rows) + 0.0 for index in range(len(circle))]


# ---- optimizer -----------------------------------------------------------------------------------
def _rms(values):
    return math.sqrt(statistics.fmean(value * value for value in values))


def _costs(errors, weights):
    """(weighted, plain) RMS error. Above the target the weight counts, below it every dB counts in full."""
    weighted = plain = 0.0
    for error, weight in zip(errors, weights):
        square = error * error
        plain += square
        weighted += square * weight if error > 0 else square
    return math.sqrt(weighted / len(errors)), math.sqrt(plain / len(errors))


def _clamp(value, low, high):
    return min(high, max(low, value))


def _candidate(kind, freq, q, gain, max_cut):
    """A filter within the bounds, already rounded: what is judged is what is written out."""
    q = SHELF_Q if kind != 'Peaking' else round(_clamp(q, *FILTER_Q), 2)
    deepest = math.ceil(max_cut * 10 - 1e-9) / 10                   # -3.16 allows -3.1, and not the rounded -3.2
    return CutFilter(kind, round(_clamp(freq, *FILTER_FREQ_HZ), 1), q, round(_clamp(gain, deepest, -MIN_GAIN_DB), 1))


def _first_guesses(freqs, errors, weights, max_cut, used):
    """Peaking cuts at the highest weighted peaks, and shelves if a whole end of the band is too loud."""
    priority = [max(0.0, error) * weight for error, weight in zip(errors, weights)]
    tops = [index for index, value in enumerate(priority) if value > 0
            and errors[index] >= SEARCH_EXCESS_DB and value >= max(priority[max(0, index - 1):index + 2])]
    for index in sorted(tops, key=lambda item: (-priority[item], item))[:SEARCH_PEAKS]:
        for q in SEARCH_Q:
            for depth in SEARCH_DEPTH:
                yield _candidate('Peaking', freqs[index], q, -errors[index] * depth, max_cut)
    for kind, corners in SHELVES.items():
        for corner in () if kind in used else corners:
            beyond = [error for freq, error in zip(freqs, errors)
                      if (freq <= corner if kind == 'LowShelf' else freq >= corner)]
            excess = statistics.fmean(beyond) if beyond else 0.0
            if excess >= SEARCH_EXCESS_DB:
                for depth in SEARCH_DEPTH:
                    yield _candidate(kind, corner, SHELF_Q, -excess * depth, max_cut)


def _neighbours(item, max_cut, size):
    for factor in (2 ** (-size / 12), 2 ** (size / 12)):
        yield _candidate(item.kind, item.freq_hz * factor, item.q, item.gain_db, max_cut)
    for factor in (1 / (1 + size / 4), 1 + size / 4):
        if item.kind == 'Peaking':
            yield _candidate(item.kind, item.freq_hz, item.q * factor, item.gain_db, max_cut)
    for change in (-size, size):
        yield _candidate(item.kind, item.freq_hz, item.q, item.gain_db + change, max_cut)


def optimize_cuts(freqs_hz, errors_db, weights, max_bands=8, max_cut_db=-12.0, sample_rate=48000,
                  min_improvement_db=0.05):
    """Greedily chosen CutFilter objects that lower ``errors_db``, which are levels minus target.

    ``weights`` from 0 to 1 are the trust in every excess. Returns the filters by frequency.
    """
    _whole(max_bands, 'max_bands')
    _setting(max_cut_db, 'max_cut_db')
    _setting(min_improvement_db, 'min_improvement_db')
    _sample_rate(sample_rate)
    circle, errors, chosen = _unit_circle(freqs_hz, sample_rate), list(errors_db), []
    weighted, plain = _costs(errors, weights)

    def judge(item):
        after = [error + change for error, change in zip(errors, _response(item, circle, sample_rate))]
        cost, rms = _costs(after, weights)
        return (cost if rms < plain else math.inf), after, rms

    while len(chosen) < max_bands:
        best, best_cost = None, math.inf
        for item in _first_guesses(freqs_hz, errors, weights, max_cut_db, {entry.kind for entry in chosen}):
            cost = judge(item)[0]
            if cost < best_cost:
                best, best_cost = item, cost
        size = 1.0
        while best and size > 0.2:
            cost, item = min(((judge(entry)[0], entry) for entry in _neighbours(best, max_cut_db, size)),
                             key=lambda pair: pair[0])
            if cost < best_cost - 1e-9:
                best, best_cost = item, cost
            else:
                size /= 2
        if best is None or weighted - best_cost < min_improvement_db:
            break
        weighted, errors, plain = judge(best)
        chosen.append(best)
    return assert_cut_only(sorted(chosen, key=lambda item: (item.freq_hz, item.q)))


# ---- settings and safety -------------------------------------------------------------------------
def _setting(value, name):
    low, high, unit = LIMITS[name]
    return _within(value, name, low, high, unit)


def _sample_rate(value):
    if type(value) is not int or value not in SAMPLE_RATES:
        raise SpatialSweepError(f"sample_rate: must be one of {', '.join(map(str, SAMPLE_RATES))}")
    return value


@dataclasses.dataclass(frozen=True)
class Settings:
    """All settings. None stands for a value that is not known; what depends on it is not judged."""

    target: str = 'flat'
    tilt_db_per_oct: float = 0.0
    max_bands: int = 8
    max_cut_db: float = -12.0
    sample_rate: int = 48000
    limiter_ceiling_dbfs: float = -1.0
    play_cap_minutes: float = PLAY_CAP_MIN
    tweeter_hpf_hz: Optional[float] = None
    enclosure: Optional[str] = None
    port_fb_hz: Optional[float] = None
    subsonic_hpf_hz: Optional[float] = None
    points_per_octave: int = DEFAULT_POINTS_PER_OCTAVE
    reference_band_hz: tuple = REFERENCE_BAND_HZ
    optimize_band_hz: tuple = OPTIMIZE_BAND_HZ
    sigma_ref_db: float = SIGMA_REF_DB
    min_improvement_db: float = 0.05

    def __post_init__(self):
        _choice(self.target, 'target', TARGETS)
        _sample_rate(self.sample_rate)
        assert_limiter_ceiling(self.limiter_ceiling_dbfs)
        for name in WHOLE:
            _whole(getattr(self, name), name)
        for name in LIMITS:
            if getattr(self, name) is not None or name not in ('tweeter_hpf_hz', 'port_fb_hz', 'subsonic_hpf_hz'):
                object.__setattr__(self, name, _setting(getattr(self, name), name))
        for name, bounds in (('reference_band_hz', GRID_HZ), ('optimize_band_hz', FILTER_FREQ_HZ)):
            object.__setattr__(self, name, _band(getattr(self, name), name, *bounds))
        if self.enclosure is not None:
            _choice(self.enclosure, 'enclosure', ENCLOSURES)
        if self.port_fb_hz is not None and self.enclosure != 'ported':
            raise SpatialSweepError('port_fb_hz: needs the enclosure ported')

    def to_dict(self):
        """The settings as plain JSON."""
        return {key: list(value) if type(value) is tuple else value for key, value in vars(self).items()}


@dataclasses.dataclass(frozen=True)
class Finding:
    """One judgement."""

    code: str
    severity: str
    message: str

    def to_dict(self):
        """The finding as plain JSON."""
        return dataclasses.asdict(self)


def judge_safety(settings):
    """The findings about tweeter, port and playing time that follow from the settings alone."""
    found, corner, tuning = [], settings.subsonic_hpf_hz, settings.port_fb_hz
    if settings.tweeter_hpf_hz is not None:
        low = settings.tweeter_hpf_hz < TWEETER_FLOOR_HZ
        found.append(Finding('TWEETER_HPF_TOO_LOW' if low else 'TWEETER_HPF_OK', 'FAIL' if low else 'PASS',
                             f"The tweeter high-pass at {settings.tweeter_hpf_hz:g} Hz is "
                             f"{'below' if low else 'not below'} the floor of {TWEETER_FLOOR_HZ:g} Hz."))
    if settings.enclosure == 'ported':
        if corner is None:
            found.append(Finding('SUBSONIC_MISSING', 'FAIL', 'The ported box has no subsonic high-pass. Below its '
                                 'tuning nothing holds the cone.'))
        elif tuning is None:
            found.append(Finding('SUBSONIC_UNVERIFIED', 'WARN', f'The subsonic high-pass at {corner:g} Hz for the '
                                 'ported box cannot be verified without port_fb_hz.'))
        else:
            low = corner < SUBSONIC_RATIO * tuning - 1e-9
            found.append(Finding('SUBSONIC_TOO_LOW' if low else 'SUBSONIC_OK', 'FAIL' if low else 'PASS',
                                 f"The subsonic high-pass at {corner:g} Hz is {'below' if low else 'not below'} "
                                 f'{SUBSONIC_RATIO:g} of the port tuning of {tuning:g} Hz.'))
    over = settings.play_cap_minutes > PLAY_CAP_MIN
    found.append(Finding('PLAY_CAP_EXCEEDED' if over else 'PLAY_CAP_OK', 'FAIL' if over else 'PASS',
                         f"{settings.play_cap_minutes:g} min of play {'exceed' if over else 'are within'} the 4-hour "
                         f'cap of {PLAY_CAP_MIN:g} min.'))
    return found


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _scalar(value):
    """A number for YAML, never 1e-05, which YAML 1.1 reads as a text."""
    text = f'{value:.6f}'.rstrip('0')
    return text + '0' if text.endswith('.') else text


def camilladsp_yaml(filters, limiter_ceiling_dbfs=-1.0, sample_rate=48000, violations=(), channels=(0, 1)):
    """Checked filters and the limiter as a CamillaDSP snippet. Violations become a warning at its top."""
    assert_cut_only(filters)
    ceiling, _ = assert_limiter_ceiling(limiter_ceiling_dbfs), _sample_rate(sample_rate)
    if (type(channels) not in (list, tuple) or not channels or len(set(channels)) != len(channels)
            or any(type(item) is not int or not 0 <= item <= 63 for item in channels)):
        raise SpatialSweepError('channels: must be a list of different integers from 0 to 63')
    lines = ['# Cut-only room equalizer from several positions. Merge it into your configuration, before any',
             f'# crossover. The filters are calculated for a sample rate of {sample_rate} Hz.']
    if violations:
        lines.append(f"# FAIL: do not apply before this is solved: {', '.join(violations)}")
    lines.append('filters:')
    names = [f'spatial_eq_{index:02d}' for index in range(1, len(filters) + 1)]
    for name, item in zip(names, filters):
        lines += [f'  {name}:', '    type: Biquad', '    parameters:', f'      type: {KINDS[item.kind]}',
                  f'      freq: {_scalar(item.freq_hz)}', f'      q: {_scalar(item.q)}',
                  f'      gain: {_scalar(item.gain_db)}']
    lines += ['  spatial_limiter:', '    type: Limiter', '    parameters:', f'      clip_limit: {_scalar(ceiling)}',
              '      soft_clip: false', 'pipeline:', '  - type: Filter',
              f"    channels: [{', '.join(map(str, channels))}]", '    names:',
              *(f'      - {name}' for name in (*names, 'spatial_limiter'))]
    return '\n'.join(lines) + '\n'


# ---- report --------------------------------------------------------------------------------------
def _common_grid(sweeps, settings):
    """The grid points that every sweep covers. They must hold the reference band."""
    low, high = max(item.freqs_hz[0] for item in sweeps), min(item.freqs_hz[-1] for item in sweeps)
    grid = log_grid(points_per_octave=settings.points_per_octave)
    reference = [freq for freq in grid if settings.reference_band_hz[0] <= freq <= settings.reference_band_hz[1]]
    if low > reference[0] or high < reference[-1]:
        raise SpatialSweepError(f'sweeps: together cover {low:g} to {high:g} Hz, but all must cover the reference band '
                                f'from {settings.reference_band_hz[0]:g} to {settings.reference_band_hz[1]:g} Hz')
    freqs = tuple(freq for freq in grid if low <= freq <= high)
    band = [index for index, freq in enumerate(freqs)
            if settings.optimize_band_hz[0] <= freq <= settings.optimize_band_hz[1]]
    if len(band) < settings.points_per_octave:
        raise SpatialSweepError('optimize_band_hz: the sweeps must cover at least one octave of it')
    return freqs, band


def _judge_sweeps(sweeps, freqs):
    found = []
    if len(sweeps) == 1:
        found.append(Finding('SINGLE_POSITION', 'WARN', 'Only one spot was measured. That cannot tell global room '
                             'modes from localized SBIR nulls. Measure at least two more spots.'))
    if freqs[0] > WIDE_BAND_HZ[0] or freqs[-1] < WIDE_BAND_HZ[1]:
        found.append(Finding('BAND_LIMITED', 'WARN', f'The sweeps together cover only {freqs[0]:.0f} to '
                             f'{freqs[-1]:.0f} Hz. Nothing is known outside of it.'))
    coarse = [item.name for item in sweeps if any(
        second > first * 2 ** MAX_GAP_OCTAVES and second > freqs[0] and first < freqs[-1]
        for first, second in zip(item.freqs_hz, item.freqs_hz[1:]))]
    if coarse:
        found.append(Finding('COARSE_SWEEP', 'WARN', f'Points more than {MAX_GAP_OCTAVES:g} octaves apart can hide '
                             f"modes and nulls: {', '.join(coarse)}."))
    return found


def _judge_result(filters, anomalies, metrics, positions):
    found = []
    if filters:
        found.append(Finding('RMS_IMPROVED', 'PASS', f'The cuts, {len(filters)} in all, lower the RMS error by '
                             f"{metrics['rms_error_db']['improvement_db']:.2f} dB."))
    else:
        found.append(Finding('NO_EQ_NEEDED', 'PASS', 'No cut would lower the error enough.'))
    nulls = sum(item.kind == 'LOCALIZED_SBIR_NULL' for item in anomalies)
    if nulls:
        found.append(Finding('SBIR_NULLS_LEFT_ALONE', 'PASS', f'Localized nulls that are not boosted: {nulls}.'))
    rest = metrics['worst_peak_db']['after']
    if rest > RESIDUAL_WARN_DB:
        found.append(Finding('RESIDUAL_PEAK', 'WARN', f'A peak of {rest:.1f} dB above the target remains.'))
    worse = [item['name'] for item in positions
             if item['rms_error_after_db'] > item['rms_error_before_db'] + 0.5]
    if worse:
        found.append(Finding('POSITION_WORSE', 'WARN', f"These spots get further from the target: {', '.join(worse)}."))
    return found


def _change(before, after):
    return {'before': _tidy(before), 'after': _tidy(after), 'improvement_db': _tidy(before - after)}


def optimize_spatial_sweeps(sweeps, preset=None, **settings):
    """Combine the sweeps, choose the cuts and return the report as plain JSON. See ``Settings`` for the arguments."""
    if type(sweeps) not in (list, tuple) or not all(isinstance(item, Sweep) for item in sweeps):
        raise SpatialSweepError('sweeps: must be a list of Sweep')
    if not 1 <= len(sweeps) <= MAX_SWEEPS:
        raise SpatialSweepError(f'sweeps: must be 1 to {MAX_SWEEPS}, found {len(sweeps)}')
    unknown = set(settings) - {field.name for field in dataclasses.fields(Settings)}
    if unknown:
        raise SpatialSweepError(f'{min(unknown)}: is not a known argument')
    setup, sweeps = Settings(**settings), _unique(sweeps)

    freqs, band = _common_grid(sweeps, setup)
    rows = [resample(item, freqs) for item in sweeps]
    offsets = level_offsets(rows, freqs, setup.reference_band_hz)
    rows = [[level + offset for level in row] for row, offset in zip(rows, offsets)]
    columns = list(zip(*rows))
    average, sigmas = [power_average(item) for item in columns], [spatial_sigma(item) for item in columns]
    coherences = ([modal_coherence(item, setup.sigma_ref_db) for item in sigmas] if len(sweeps) > 1
                  else [UNVERIFIED_COHERENCE] * len(freqs))
    shape = [target_shape_db(setup.target, freq, setup.tilt_db_per_oct) for freq in freqs]
    anchor = anchor_db([average[index] for index in band], [shape[index] for index in band])
    target = [value + anchor for value in shape]

    def in_band(values):
        return [values[index] for index in band]

    def against_target(row):
        return [row[index] - target[index] for index in band]

    band_freqs, errors, weights = in_band(freqs), against_target(average), in_band(coherences)
    by_position = {item.name: against_target(row) for item, row in zip(sweeps, rows)}
    anomalies = find_anomalies(band_freqs, errors, by_position, in_band(sigmas), weights)
    filters = optimize_cuts(band_freqs, errors, weights, setup.max_bands, setup.max_cut_db, setup.sample_rate,
                            setup.min_improvement_db)
    response = filter_response_db(filters, freqs, setup.sample_rate)
    if max(response) > 1e-6:
        raise SpatialSweepSafetyError('filters: their sum must not rise above 0 dB')
    change = in_band(response)
    after = [error + cut for error, cut in zip(errors, change)]

    positions = []
    for item, offset in zip(sweeps, offsets):
        old = by_position[item.name]
        new = [error + cut for error, cut in zip(old, change)]
        positions.append({'name': item.name, 'level_offset_db': _tidy(offset),
                          'rms_error_before_db': _tidy(_rms(old)), 'rms_error_after_db': _tidy(_rms(new)),
                          'worst_peak_before_db': _tidy(max(old)), 'worst_peak_after_db': _tidy(max(new))})
    loud = [index for index, error in enumerate(errors) if error >= PEAK_DB]
    spread = [statistics.fmean((row[index] + cut[index]) ** 2 for row in by_position.values() for index in loud)
              if loud else 0.0 for cut in ([0.0] * len(band), change)]
    sigma = statistics.fmean(in_band(sigmas))
    metrics = {
        'band_hz': [_tidy(band_freqs[0]), _tidy(band_freqs[-1])],
        'rms_error_db': _change(_rms(errors), _rms(after)),
        'weighted_rms_error_db': _change(_costs(errors, weights)[0], _costs(after, weights)[0]),
        'worst_peak_db': _change(max(errors), max(after)),
        # One equalizer for all spots shifts them alike, so their sigma stays.
        'spatial': {'mean_sigma_before_db': _tidy(sigma), 'mean_sigma_after_db': _tidy(sigma),
                    'max_sigma_db': _tidy(max(in_band(sigmas))), 'mean_coherence': _tidy(statistics.fmean(weights)),
                    'peak_band_mean_square_before_db2': _tidy(spread[0]),
                    'peak_band_mean_square_after_db2': _tidy(spread[1]),
                    'peak_band_reduction_percent': _tidy(100 * (1 - spread[1] / spread[0]) if loud else 0.0, 1)}}

    findings = [*judge_safety(setup), *_judge_sweeps(sweeps, freqs),
                *_judge_result(filters, anomalies, metrics, positions)]
    codes = {level: [item.code for item in findings if item.severity == level] for level in SEVERITIES}
    verdict = max((item.severity for item in findings), key=SEVERITIES.index)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'spatial_sweep_optimizer', 'applied': False,
        'live_sound_changed': False, 'ok': verdict != 'FAIL', 'verdict': verdict, 'preset': preset,
        'reasons': [item.to_dict() for item in findings], 'warnings': codes['WARN'], 'violations': codes['FAIL'],
        'settings': setup.to_dict(),
        'target': {'name': setup.target, 'description': TARGETS[setup.target],
                   'tilt_db_per_oct': setup.tilt_db_per_oct, 'anchor_db': _tidy(anchor)},
        'position_count': len(sweeps), 'positions': positions, 'metrics': metrics,
        'anomalies': [item.to_dict() for item in anomalies], 'filters': [item.to_dict() for item in filters],
        'limiter_ceiling_dbfs': setup.limiter_ceiling_dbfs,
        'spectrum': [dict(zip(('freq_hz', 'average_db', 'sigma_db', 'coherence', 'target_db', 'eq_db', 'predicted_db'),
                              map(_tidy, (*row, row[1] + row[5]))))
                     for row in zip(freqs, average, sigmas, coherences, target, response)],
        'camilladsp_yaml': camilladsp_yaml(filters, setup.limiter_ceiling_dbfs, setup.sample_rate, codes['FAIL']),
        'safety_note': SAFETY_NOTE}


# ---- presets -------------------------------------------------------------------------------------
def _bell(freq, center, q, gain):
    return gain / (1 + (q * (freq / center - center / freq)) ** 2)


def preset_sweeps(name):
    """The synthetic sweeps of a preset: speaker, room gain, modes, nulls, level of the spot and a small ripple."""
    preset, freqs, found = PRESETS[_choice(name, 'preset', PRESETS)], log_grid(points_per_octave=48), []
    (corner, lift), gain = preset.get('treble', (1000.0, 0.0)), preset.get('room_gain', 0.0)
    for place, (position, (level, nulls)) in enumerate(preset['positions'].items()):
        levels = []
        for freq in freqs:
            value = 80 + level - 10 * math.log10(1 + (26 / freq) ** 4) + lift / (1 + (corner / freq) ** 4)
            value += gain / (1 + (freq / 150) ** 1.5)
            value += 0.4 * math.sin(2 * math.pi * 1.7 * math.log2(freq) + 1.3 * place)
            value += sum(_bell(freq, center, q, gains[place]) for center, q, gains in preset['modes'])
            value += sum(_bell(freq, center, q, depth) for center, q, depth in nulls)
            levels.append(round(value, 3))
        found.append(Sweep(position, freqs, tuple(levels)))
    return found


def audit_preset(name, **settings):
    """The report for a preset. The settings replace those of the preset."""
    sweeps = preset_sweeps(name)
    merged = dict(PRESETS[name]['settings'])
    if settings.get('enclosure') == 'sealed':
        merged.pop('port_fb_hz', None)      # it belongs to the box that is replaced
    return optimize_spatial_sweeps(sweeps, preset=name, **{**merged, **settings})


def list_presets():
    """Description, positions and settings of all presets by name."""
    return {name: {'description': item['description'], 'positions': list(item['positions']),
                   'settings': dict(item['settings'])} for name, item in PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
def _presets_text():
    return '\n'.join(['Presets:', *(f"  {name:<23} {item['description']}" for name, item in PRESETS.items())])


def render_text(report):
    """The report for people."""
    metrics, target = report['metrics'], report['target']
    rms, peak, spatial = metrics['rms_error_db'], metrics['worst_peak_db'], metrics['spatial']
    lines = [f"Spatial sweep optimizer: {report['verdict']}" + (f" ({report['preset']})" if report['preset'] else ''),
             f"  Positions          {report['position_count']}",
             f"  Target             {target['name']}, tilt {target['tilt_db_per_oct']:g} dB/oct, "
             f"anchor {target['anchor_db']:.1f} dB",
             f"  Band               {metrics['band_hz'][0]:.0f} to {metrics['band_hz'][1]:.0f} Hz",
             f"  RMS error          {rms['before']:.2f} -> {rms['after']:.2f} dB",
             f"  Worst peak         {peak['before']:.2f} -> {peak['after']:.2f} dB",
             f"  Mean sigma         {spatial['mean_sigma_before_db']:.2f} dB, not changed by an equalizer",
             f"  Peak bands         {spatial['peak_band_reduction_percent']:.0f} % less mean square deviation",
             'Positions:              offset dB   RMS before -> after   peak before -> after']
    lines += [f"  {item['name']:<20} {item['level_offset_db']:>10.2f} {item['rms_error_before_db']:>12.2f} -> "
              f"{item['rms_error_after_db']:<6.2f} {item['worst_peak_before_db']:>12.2f} -> "
              f"{item['worst_peak_after_db']:.2f}" for item in report['positions']]
    lines.append('Anomalies:' if report['anomalies'] else 'Anomalies: none')
    lines += [f"  {item['freq_hz']:>8.1f} Hz {item['deviation_db']:>+6.1f} dB  coherence {item['coherence']:.2f}  "
              f"{item['kind']} [{item['action']}]" for item in report['anomalies']]
    lines.append('Filters:' if report['filters'] else 'Filters: none')
    lines += [f"  {item['kind']:<9} {item['freq_hz']:>8.1f} Hz  Q {item['q']:<5g} {item['gain_db']:>6.1f} dB"
              for item in report['filters']]
    lines += [f"  Limiter   {report['limiter_ceiling_dbfs']:g} dBFS", 'Checks:',
              *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['reasons'])]
    return '\n'.join([*lines, report['safety_note']])


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts."""
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, sys.stdout.fileno())
        os.close(sink)


def _one_line(message):
    return ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f'error: {_one_line(message)}\n')

    def print_help(self, file=None):
        if file is None:
            _emit(self.format_help().rstrip('\n'))
        else:
            super().print_help(file)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.spatial_sweep_optimizer', allow_abbrev=False,
        description='Combine sweeps from several spots and work out a cut-only room equalizer. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)}; other options replace its settings")
    which.add_argument('--all', action='store_true', help='every preset; fails if one of them fails')
    which.add_argument('--files', nargs='+', action='extend', metavar='FILE', help='sweeps as .json, .csv or REW .txt')
    which.add_argument('--input-dir', metavar='DIR', help='all .json, .csv and .txt files in a directory')
    parser.add_argument('--target', metavar='NAME', help=f"{', '.join(TARGETS)} (default flat)")
    parser.add_argument('--max-bands', type=int, metavar='N', help='most filters, 1 to 12 (default 8)')
    parser.add_argument('--sample-rate', type=int, metavar='N', help='48000 (default) or 96000 Hz')
    parser.add_argument('--enclosure', metavar='NAME', help=' or '.join(ENCLOSURES))
    texts = {'tilt_db_per_oct': 'added to the target, positive for more treble',
             'max_cut_db': 'deepest cut of one filter (default -12)', 'limiter_ceiling_dbfs': 'default -1',
             'play_cap_minutes': 'planned playing time, fails above 240 (default 240)',
             'tweeter_hpf_hz': 'high-pass of the tweeter, fails below 800', 'port_fb_hz': 'tuning of the ported box',
             'subsonic_hpf_hz': 'subsonic high-pass, fails below 0.75 of the tuning'}
    for name, text in texts.items():
        low, high, unit = LIMITS[name]
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N',
                            help=f'{text}; {low:g} to {high:g} {unit}')
    parser.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP YAML')
    parser.add_argument('--json', action='store_true', help='print JSON, which also holds the YAML')
    return parser


def _run(options):
    """(data, text, YAML) for the parsed options."""
    name, files, folder = options.pop('preset'), options.pop('files'), options.pop('input_dir')
    every = options.pop('all')
    settings = {key: value for key, value in options.items() if value is not None}
    if every:
        reports = [audit_preset(item, **settings) for item in PRESETS]
        verdict = max((item['verdict'] for item in reports), key=SEVERITIES.index)
        return ({'schema_version': SCHEMA_VERSION, 'kind': 'spatial_sweep_optimizer_all', 'ok': verdict != 'FAIL',
                 'verdict': verdict, 'reports': reports},
                '\n\n'.join([*map(render_text, reports), f'All presets: {verdict}']),
                '---\n'.join(f"# {item['preset']}: {item['verdict']}\n{item['camilladsp_yaml']}" for item in reports))
    if name is not None:
        report = audit_preset(name, **settings)
    else:
        sweeps = load_files(files) if files is not None else load_directory(folder)
        report = optimize_spatial_sweeps(sweeps, **settings)
    return report, render_text(report), report['camilladsp_yaml']


def main(argv=None):
    """Work out the equalizer and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, as_yaml, listing = (options.pop(name) for name in ('json', 'emit_yaml', 'list_presets'))
    if listing:
        _emit(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        data, text, yaml = _run(options)
    except SpatialSweepError as error:
        if as_json:
            _emit(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {_one_line(error.message)}', file=sys.stderr)
        return 2
    _emit(json.dumps(data, indent=2, allow_nan=False) if as_json else yaml.rstrip('\n') if as_yaml else text)
    return 0 if data['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
