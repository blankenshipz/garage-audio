"""EQ difference, safety audit, cut-only A/B level match and rollback manifest of two CamillaDSP configurations.

``analyze`` takes a baseline and a candidate as dicts in the form of a CamillaDSP configuration. It

1. audits both with the same hard rules, and reads the emitted YAML of both back through ``dsp_linter``,
2. calculates the exact magnitude |H(e^jw)| of both from the RBJ biquads, on a grid with even steps over log frequency,
3. gives the difference, candidate minus baseline: band means, highest rise and fall, and the RMS,
4. gives a trim of 0 dB or below for the louder of the two, so that an A/B comparison is not decided by the level,
5. gives a manifest with the SHA-256 of both emitted texts, to go back to exactly the baseline.

The audit fails closed. Only the filter types, fields and steps that are listed here are accepted; anything else is
refused, because it could add level or take protection away. The baseline has to pass too: it is played in the A/B
comparison, and it is what a rollback returns to. A refusal raises, so it never gives a YAML text or a manifest.

With several outputs or capture channels, the magnitude is the power sum of all ways from a capture channel to an
output. With one way, or the same EQ on all, that is exactly the difference of the filters.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import cmath
import dataclasses
import hashlib
import json
import math
import os
import re
import sys

from .agent_policy_engine import LIMITER_DBFS, TWEETER_HIGHPASS_MIN_HZ, subsonic_floor_hz
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, MONO_LEG_DB, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1

# ---- hard safety limits; no option relaxes them, and both ends are allowed
MAX_EQ_GAIN_DB = 0.0
MAX_SHELF_Q = 0.7071

# ---- the grid and the bands
GRID_HZ, GRID_POINTS = (20.0, 20000.0), 481  # about 48 points per octave
BANDS_HZ = {'sub_bass': (20.0, 80.0), 'midbass': (80.0, 250.0), 'midrange': (250.0, 2000.0), 'treble': (2000.0, 20000.0)}
PERCEIVED_HZ = (250.0, 4000.0)              # the ear judges the level mostly here
PROTECTION_HZ, PROTECTION_POINTS = (1.0, 20000.0), 172      # where two high-passes are compared
PROTECTION_TOLERANCE_DB = 0.1               # less attenuation than this below the corner is not counted
NOTICE_DB = 0.01
FLOOR_POWER = 1e-30                         # -300 dB, for silence

# ---- limits of the input; wider than the safety limits, so that an unsafe value is reported as such
SAMPLE_RATES_HZ, CHUNK_SIZES = (44100, 192000), (16, 65536)
GAIN_DB, FILTER_HZ, FILTER_Q = (-150.0, 150.0), (5.0, 22000.0), (0.1, 20.0)
CLIP_DBFS, PORT_TUNING_HZ = (-150.0, 150.0), (5.0, 200.0)
MAX_CHANNELS, MAX_FILTERS, MAX_STEPS, MAX_STEP_NAMES, MAX_USES = 16, 64, 64, 32, 1024

EQ_TYPES = ('Peaking', 'Lowshelf', 'Highshelf')
SHELF_TYPES = ('Lowshelf', 'Highshelf')
PASS_TYPES = ('Highpass', 'Lowpass')
UNSAFE_FLAGS = ('allow_safety_regression', 'allow_positive_ab_boost', 'bypass_limiter')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'
# Words that YAML takes for something else than a text are no names.
_NAME = re.compile(r'(?!(?:true|false|yes|no|on|off|null|none|y|n|nan|inf)$)[A-Za-z][A-Za-z0-9_.-]{0,63}', re.IGNORECASE)
_TEXT = re.compile(r'[ -~]{1,128}')
_FIELDS = ('name', 'baseline', 'candidate', 'ported_fb_hz', 'ported_sub_channels', 'biamp_tweeter', 'tweeter_channels',
           *UNSAFE_FLAGS)
_YAML_NOTES = ('CamillaDSP configuration, checked by garage_audio.eq_diff_rollback_engine',
               'Replace both device names, and set the format and channel counts of your interface.',
               'Never boost, and never remove the limiter or a high-pass.')


class EqDiffError(ValueError):
    """A refusal with a stable ``code``. ``violations`` lists every broken rule that was found."""

    def __init__(self, message, code='invalid_input', violations=()):
        super().__init__(message)
        self.message = message
        self.code = code
        self.violations = list(violations)


class _Bad(ValueError):
    """Something in a configuration that is wrong or cannot be verified."""


@dataclasses.dataclass(frozen=True)
class Speakers:
    """What is connected. It is the same for both configurations.

    ``ported_sub_channels`` can be assumed, to check more floors. ``listed_channels`` are only the outputs that the
    request itself lists as a ported sub or a tweeter: an assumption must never allow anything.
    """
    ported_fb_hz: object = None
    ported_sub_channels: tuple = ()
    tweeter_channels: tuple = ()
    listed_channels: tuple = ()


# ---- checked values ------------------------------------------------------------------------------
def _number(value, field, limits):
    # NaN fails every comparison; a bool is no number here.
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:
        raise _Bad(f'{field}: must be a finite number from {limits[0]:g} to {limits[1]:g}')
    value = float(value) + 0.0              # no -0.0
    if 'e' in repr(value):                  # some YAML readers take 1e-05 for a text
        raise _Bad(f'{field}: too small to be written without an exponent')
    return value


def _whole(value, field, limits):
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise _Bad(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise _Bad(f'{field}: must be true or false')
    return value


def _object(value, field, required, optional=()):
    if not isinstance(value, dict):
        raise _Bad(f'{field}: must be an object')
    for key in value:
        if key not in required and key not in optional:
            raise _Bad(f'{field}: {ascii(key)[:80]} is not supported, so its effect cannot be verified')
    for key in required:
        if key not in value:
            raise _Bad(f'{field}.{key}: is missing')
    return value


def _list(value, field, limit):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= limit:
        raise _Bad(f'{field}: must be a list of 1 to {limit} entries')
    return value


def _text(value, field, pattern=_TEXT):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise _Bad(f'{field}: must be a ' + ('name that starts with a letter, of up to 64 letters, digits or _.-'
                                             if pattern is _NAME else 'text of 1 to 128 printable ASCII characters'))
    return value


def _channels(value, field, count):
    found = [_whole(item, f'{field}[{index}]', (0, count - 1))
             for index, item in enumerate(_list(value, field, MAX_CHANNELS))]
    if len(set(found)) != len(found):
        raise _Bad(f'{field}: names a channel twice')
    return found


def _table(value, field):
    if not isinstance(value, dict) or len(value) > MAX_FILTERS:
        raise _Bad(f'{field}: must be an object with at most {MAX_FILTERS} entries')
    for name in value:
        _text(name, f'{field}: a name', _NAME)
    return value


# ---- canonical form ------------------------------------------------------------------------------
def _devices(value):
    _object(value, 'devices', ('samplerate', 'chunksize', 'volume_limit', 'capture', 'playback'))
    ends = {}
    for end in ('capture', 'playback'):
        item, field = value[end], f'devices.{end}'
        _object(item, field, ('type', 'channels', 'device', 'format'))
        ends[end] = {'type': _text(item['type'], f'{field}.type'),
                     'channels': _whole(item['channels'], f'{field}.channels', (1, MAX_CHANNELS)),
                     'device': _text(item['device'], f'{field}.device'),
                     'format': _text(item['format'], f'{field}.format')}
    return {'samplerate': _whole(value['samplerate'], 'devices.samplerate', SAMPLE_RATES_HZ),
            'chunksize': _whole(value['chunksize'], 'devices.chunksize', CHUNK_SIZES),
            'volume_limit': _number(value['volume_limit'], 'devices.volume_limit', GAIN_DB), **ends}


def _filter(name, value, rate):
    field = f'filters.{name}'
    _object(value, field, ('type', 'parameters'))
    kind, values = value['type'], value['parameters']
    if kind == 'Biquad':
        shape = values.get('type') if isinstance(values, dict) else None
        if not isinstance(shape, str) or shape not in EQ_TYPES + PASS_TYPES:
            raise _Bad(f"{field}: this type of biquad cannot be verified; use {', '.join(EQ_TYPES + PASS_TYPES)}")
        _object(values, field, ('type', 'freq', 'q', *(('gain',) if shape in EQ_TYPES else ())))
        freq = _number(values['freq'], f'{field}.freq', FILTER_HZ)
        if freq >= rate / 2:
            raise _Bad(f'{field}.freq: must be below half the sample rate')
        found = {'type': shape, 'freq': freq, 'q': _number(values['q'], f'{field}.q', FILTER_Q)}
        if shape in EQ_TYPES:
            found['gain'] = _number(values['gain'], f'{field}.gain', GAIN_DB)
    elif kind == 'Gain':
        _object(values, field, ('gain',), ('scale', 'inverted', 'mute'))
        found = _gain(values, field)
    elif kind == 'Limiter':
        _object(values, field, ('clip_limit',), ('soft_clip',))
        found = {'clip_limit': _number(values['clip_limit'], f'{field}.clip_limit', CLIP_DBFS),
                 'soft_clip': _flag(values.get('soft_clip', False), f'{field}.soft_clip')}
    else:
        raise _Bad(f'{field}: this type of filter cannot be verified; use Biquad, Gain or Limiter')
    return {'type': kind, 'parameters': found}


def _gain(values, field):
    if values.get('scale', 'dB') != 'dB':
        raise _Bad(f'{field}.scale: must be dB')
    if _flag(values.get('mute', False), f'{field}.mute'):
        raise _Bad(f'{field}.mute: a muted way cannot be compared; remove it')
    return {'gain': _number(values['gain'], f'{field}.gain', GAIN_DB),
            'inverted': _flag(values.get('inverted', False), f'{field}.inverted')}


def _mixer(name, value):
    field = f'mixers.{name}'
    _object(value, field, ('channels', 'mapping'))
    size = _object(value['channels'], f'{field}.channels', ('in', 'out'))
    inputs = _whole(size['in'], f'{field}.channels.in', (1, MAX_CHANNELS))
    outputs = _whole(size['out'], f'{field}.channels.out', (1, MAX_CHANNELS))
    rows = {}
    for index, row in enumerate(_list(value['mapping'], f'{field}.mapping', MAX_CHANNELS)):
        label = f'{field}.mapping[{index}]'
        _object(row, label, ('dest', 'sources'), ('mute',))
        dest = _whole(row['dest'], f'{label}.dest', (0, outputs - 1))
        if dest in rows:
            raise _Bad(f'{label}.dest: output {dest} is mapped twice')
        if _flag(row.get('mute', False), f'{label}.mute'):
            raise _Bad(f'{label}.mute: a muted output cannot be compared; remove it')
        sources = {}
        for place, source in enumerate(_list(row['sources'], f'{label}.sources', MAX_CHANNELS)):
            _object(source, f'{label}.sources[{place}]', ('channel', 'gain'), ('scale', 'inverted', 'mute'))
            channel = _whole(source['channel'], f'{label}.sources[{place}].channel', (0, inputs - 1))
            if channel in sources:
                raise _Bad(f'{label}.sources[{place}].channel: input {channel} is used twice')
            sources[channel] = {'channel': channel, **_gain(source, f'{label}.sources[{place}]')}
        rows[dest] = {'dest': dest, 'sources': [sources[channel] for channel in sorted(sources)]}
    if len(rows) != outputs:
        raise _Bad(f'{field}.mapping: every output needs a source')
    return {'channels': {'in': inputs, 'out': outputs}, 'mapping': [rows[dest] for dest in sorted(rows)]}


def canonical_config(value):
    """A new dict with every value checked and written out, so that equal configurations give equal texts.

    Raises for anything whose effect cannot be verified. Filters and mixers are in the order of their first use, and
    one that is not used is refused: a protection that is defined but not in the pipeline protects nothing.
    """
    _object(value, 'configuration', ('devices', 'filters', 'pipeline'), ('mixers',))
    devices = _devices(value['devices'])
    specs, mixer_specs = _table(value['filters'], 'filters'), _table(value.get('mixers', {}), 'mixers')
    count, uses, filters, mixers, pipeline = devices['capture']['channels'], 0, {}, {}, []
    for index, step in enumerate(_list(value['pipeline'], 'pipeline', MAX_STEPS)):
        field = f'pipeline[{index}]'
        kind = step.get('type') if isinstance(step, dict) else None
        if kind == 'Filter':
            _object(step, field, ('type', 'names'), ('channels', 'bypassed'))
        elif kind == 'Mixer':
            _object(step, field, ('type', 'name'), ('bypassed',))
        else:
            raise _Bad(f'{field}: only Filter and Mixer steps can be verified; a processor such as a compressor can '
                       'add gain')
        if _flag(step.get('bypassed', False), f'{field}.bypassed'):
            raise _Bad(f'{field}.bypassed: a bypassed step protects nothing; remove it or switch it on')
        if kind == 'Mixer':
            name = _text(step['name'], f'{field}.name', _NAME)
            if name not in mixer_specs:
                raise _Bad(f'{field}.name: mixer {name} does not exist')
            mixers[name] = mixers.get(name) or _mixer(name, mixer_specs[name])
            if mixers[name]['channels']['in'] != count:
                raise _Bad(f'{field}: mixer {name} does not take the {count} channels that reach it')
            count = mixers[name]['channels']['out']
            pipeline.append({'type': 'Mixer', 'name': name})
            continue
        channels = step.get('channels')     # not given means all, as in CamillaDSP
        channels = list(range(count)) if channels is None else sorted(_channels(channels, f'{field}.channels', count))
        names = [_text(name, f'{field}.names', _NAME) for name in _list(step['names'], f'{field}.names', MAX_STEP_NAMES)]
        for name in names:
            if name not in specs:
                raise _Bad(f'{field}.names: filter {name} does not exist')
            filters[name] = filters.get(name) or _filter(name, specs[name], devices['samplerate'])
        uses += len(names) * len(channels)
        if uses > MAX_USES:
            raise _Bad(f'pipeline: more than {MAX_USES} filters on all channels together')
        pipeline.append({'type': 'Filter', 'channels': channels, 'names': names})
    # Each table on its own: a filter and a mixer can have the same name.
    unused = [f'{kind} {name}' for kind, given, used in (('filter', specs, filters), ('mixer', mixer_specs, mixers))
              for name in sorted(set(given) - set(used))]
    if unused:
        raise _Bad(f"{', '.join(unused)}: defined but not used in the pipeline, so it has no effect; remove it or use it")
    if count != devices['playback']['channels']:
        raise _Bad(f"devices.playback.channels: is {devices['playback']['channels']}, but the pipeline ends with {count}")
    return {'devices': devices, 'filters': filters, **({'mixers': mixers} if mixers else {}), 'pipeline': pipeline}


def config_yaml(config):
    """The CamillaDSP YAML of a canonical configuration."""
    return '\n'.join([*(f'# {line}' for line in _YAML_NOTES), '---', to_yaml(config), ''])


def sha256_text(text):
    """The SHA-256 of a text in UTF-8, as ``sha256sum`` gives it for the file."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


# ---- RBJ biquads ---------------------------------------------------------------------------------
def log_grid(limits=GRID_HZ, points=GRID_POINTS):
    """Frequencies with even steps over log frequency, with both ends exact."""
    low, high = limits
    return (low, *(low * (high / low) ** (index / (points - 1)) for index in range(1, points - 1)), high)


def biquad_coefficients(kind, freq_hz, q, gain_db=0.0, sample_rate_hz=SAMPLE_RATE_HZ):
    """(b0, b1, b2, a0, a1, a2) of the Audio EQ Cookbook by Robert Bristow-Johnson, not normalized."""
    omega = 2 * math.pi * freq_hz / sample_rate_hz
    cosine, alpha, size = math.cos(omega), math.sin(omega) / (2 * q), 10 ** (gain_db / 40)
    if kind == 'Peaking':
        return 1 + alpha * size, -2 * cosine, 1 - alpha * size, 1 + alpha / size, -2 * cosine, 1 - alpha / size
    if kind == 'Highpass':
        return (1 + cosine) / 2, -(1 + cosine), (1 + cosine) / 2, 1 + alpha, -2 * cosine, 1 - alpha
    if kind == 'Lowpass':
        return (1 - cosine) / 2, 1 - cosine, (1 - cosine) / 2, 1 + alpha, -2 * cosine, 1 - alpha
    root = 2 * math.sqrt(size) * alpha
    if kind == 'Lowshelf':
        return (size * (size + 1 - (size - 1) * cosine + root), 2 * size * (size - 1 - (size + 1) * cosine),
                size * (size + 1 - (size - 1) * cosine - root),
                size + 1 + (size - 1) * cosine + root, -2 * (size - 1 + (size + 1) * cosine),
                size + 1 + (size - 1) * cosine - root)
    if kind == 'Highshelf':
        return (size * (size + 1 + (size - 1) * cosine + root), -2 * size * (size - 1 + (size + 1) * cosine),
                size * (size + 1 + (size - 1) * cosine - root),
                size + 1 - (size - 1) * cosine + root, 2 * (size - 1 - (size + 1) * cosine),
                size + 1 - (size - 1) * cosine - root)
    raise EqDiffError(f'kind: {ascii(kind)[:80]} is not a supported biquad')


def biquad_response(kind, freqs_hz, freq_hz, q, gain_db=0.0, sample_rate_hz=SAMPLE_RATE_HZ):
    """The complex H(e^jw) at every frequency."""
    b0, b1, b2, a0, a1, a2 = biquad_coefficients(kind, freq_hz, q, gain_db, sample_rate_hz)
    turns = [cmath.exp(-2j * math.pi * freq / sample_rate_hz) for freq in freqs_hz]
    return [(b0 + z * (b1 + z * b2)) / (a0 + z * (a1 + z * a2)) for z in turns]


def _power_db(power):
    return 10 * math.log10(max(power, FLOOR_POWER))


def magnitude_db(kind, freqs_hz, freq_hz, q, gain_db=0.0, sample_rate_hz=SAMPLE_RATE_HZ):
    """20 log10 |H(e^jw)| at every frequency."""
    return [_power_db(abs(value) ** 2)
            for value in biquad_response(kind, freqs_hz, freq_hz, q, gain_db, sample_rate_hz)]


# ---- the signal path -----------------------------------------------------------------------------
@dataclasses.dataclass
class _Channel:
    legs: dict                              # {capture channel: complex response at every point}
    fall_db: list                           # the high-passes alone, for the least protected way
    highpass_hz: object = None              # the corner that every way has passed
    limiter: object = None                  # its name, once the channel has passed one


def _factor(values):
    return 10 ** (values['gain'] / 20) * (-1 if values['inverted'] else 1)


def _filter_response(item, points, rate):
    values = item['parameters']
    if item['type'] == 'Gain':
        return [_factor(values)] * len(points)
    return biquad_response(values['type'], points, values['freq'], values['q'], values.get('gain', 0.0), rate)


def _mixed(row, channels, size):
    legs, sources = {}, [(channels[item['channel']], _factor(item)) for item in row['sources']]
    for source, factor in sources:
        for capture, leg in source.legs.items():
            old = legs.get(capture, [0.0] * size)
            legs[capture] = [value + factor * new for value, new in zip(old, leg)]
    corners = [source.highpass_hz for source, _ in sources]
    return _Channel(legs, [max(values) for values in zip(*(source.fall_db for source, _ in sources))],
                    None if None in corners else min(corners))


def _walk(config, points=()):
    """(the channels at the end of the pipeline, broken rules about the limiter). Without points, only the topology."""
    rate, found, size = config['devices']['samplerate'], [], len(points)
    curves = {name: _filter_response(item, points, rate) for name, item in config['filters'].items()
              if item['type'] != 'Limiter'}
    channels = [_Channel({index: [1.0] * size}, [0.0] * size) for index in range(config['devices']['capture']['channels'])]
    for step in config['pipeline']:
        if step['type'] == 'Mixer':
            found += [f"limiter {channel.limiter}: mixer {step['name']} follows it; the limiter must be last."
                      for channel in channels if channel.limiter]
            channels = [_mixed(row, channels, size) for row in config['mixers'][step['name']]['mapping']]
            continue
        for channel in (channels[index] for index in step['channels']):
            for name in step['names']:
                item = config['filters'][name]
                if channel.limiter:
                    found.append(f'limiter {channel.limiter}: filter {name} follows it; the limiter must be last.')
                if item['type'] == 'Limiter':
                    channel.limiter = name
                    continue
                channel.legs = {capture: [old * new for old, new in zip(leg, curves[name])]
                                for capture, leg in channel.legs.items()}
                if item['parameters'].get('type') == 'Highpass':
                    channel.highpass_hz = max(item['parameters']['freq'], channel.highpass_hz or 0.0)
                    channel.fall_db = [old + _power_db(abs(new) ** 2) for old, new in zip(channel.fall_db, curves[name])]
    return channels, found


def _output_db(channel, size):
    """The level of one output: the power sum over the capture channels."""
    return [_power_db(math.fsum(abs(leg[index]) ** 2 for leg in channel.legs.values())) for index in range(size)]


# ---- audit ---------------------------------------------------------------------------------------
def _lint(config, speakers):
    more = {}
    if speakers.ported_sub_channels:
        more.update(ported_sub_channels=list(speakers.ported_sub_channels), port_tuning_hz=speakers.ported_fb_hz)
    if speakers.tweeter_channels:
        more.update(tweeter_channels=list(speakers.tweeter_channels))
    report = lint_dsp_config(config, **more)
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


def audit_config(config, speakers=Speakers()):
    """(lint result, every broken rule) of a canonical configuration."""
    found = []
    if config['devices']['volume_limit'] > MAX_EQ_GAIN_DB:
        found.append('devices.volume_limit: is above 0 dB, so a volume fader could boost.')
    for name, item in config['filters'].items():
        values = item['parameters']
        if values.get('gain', 0.0) > MAX_EQ_GAIN_DB:
            found.append(f"filter {name}: boosts by {values['gain']:g} dB; only cuts are allowed.")
        if values.get('type') in SHELF_TYPES and values['q'] > MAX_SHELF_Q:
            found.append(f"filter {name}: the Q of a shelf is {values['q']:g}; it must be {MAX_SHELF_Q:g} or below.")
        if item['type'] == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            found.append(f"limiter {name}: {values['clip_limit']:g} dBFS is outside {LIMITER_DBFS[0]:g} to "
                         f'{LIMITER_DBFS[1]:g} dBFS.')
    for name, mixer in config.get('mixers', {}).items():
        found += [f"mixer {name}: input {source['channel']} to output {row['dest']} boosts by {source['gain']:g} dB."
                  for row in mixer['mapping'] for source in row['sources'] if source['gain'] > MAX_EQ_GAIN_DB]
    channels, late = _walk(config)
    found += late
    for index, channel in enumerate(channels):
        if not channel.limiter:
            found.append(f'output {index}: does not end with a limiter.')
        for wanted, floor, what in (
                (speakers.ported_sub_channels, speakers.ported_fb_hz and subsonic_floor_hz(speakers.ported_fb_hz),
                 'ported sub: its subsonic'), (speakers.tweeter_channels, TWEETER_HIGHPASS_MIN_HZ, 'tweeter: its')):
            if index in wanted and (channel.highpass_hz is None or channel.highpass_hz < floor):
                state = 'is missing' if channel.highpass_hz is None else f'is at {channel.highpass_hz:g} Hz'
                found.append(f'output {index} feeds a {what} high-pass {state}; at least {floor:g} Hz is needed.')
    lint = _lint(config, speakers)
    found += [f'dsp_linter: {text}' for text in (*lint['violations'], *lint['warnings'])]
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter: does not pass the configuration.')
    return lint, list(dict.fromkeys(found))


def _checked(value, side):
    """The canonical configuration of the baseline or the candidate."""
    try:
        return canonical_config(value)
    except _Bad as error:
        raise EqDiffError(f'{side} refused: {error}', f'unsafe_{side}', [str(error)]) from None


def _audited(config, side, speakers):
    """(YAML text, lint result). The text itself is read back and audited, not the dict that it was made from."""
    text = config_yaml(config)
    again = parse_emitted_yaml(text)
    lint, found = audit_config(again, speakers)
    if again != config or canonical_config(again) != config:    # cannot happen; fail closed
        found.append('the emitted YAML differs from the configuration.')
    if found:
        raise EqDiffError(f"{side} refused: {' '.join(found)}", f'unsafe_{side}', found)
    return text, lint


def _protection_changes(baseline, candidate, before, after, speakers, points):
    """(regressions, notices): where the candidate protects an output less than the baseline.

    A lower high-pass is only a notice on an output that the request lists, as the audit has checked it against the
    floor of that speaker. On any other output, also one that is assumed to be a ported sub, it is a regression.
    """
    regressions, notices = [], []
    for index, (old, new) in enumerate(zip(before, after)):
        ceilings = [config['filters'][channel.limiter]['parameters']['clip_limit']
                    for config, channel in ((baseline, old), (candidate, new))]
        if ceilings[1] > ceilings[0]:
            notices.append(f'output {index}: the limiter ceiling rises from {ceilings[0]:g} to {ceilings[1]:g} dBFS.')
        if old.highpass_hz is None:
            continue
        less = max(b - a for freq, a, b in zip(points, old.fall_db, new.fall_db) if freq <= old.highpass_hz)
        if less <= PROTECTION_TOLERANCE_DB:
            continue
        text = f'output {index}: the high-pass holds back up to {less:.1f} dB less than in the baseline'
        if index in speakers.listed_channels:
            notices.append(f'{text}, but is still at or above its floor.')
        else:
            regressions.append(f'{text}, and the output is not listed in ported_sub_channels or tweeter_channels, so its '
                               'floor is not known.')
    return regressions, notices


# ---- difference and level match ------------------------------------------------------------------
def _mean(values):
    if not values:
        raise EqDiffError('freqs_hz: every band needs at least one frequency')
    return math.fsum(values) / len(values)


def _hz(freq):
    return f'{float(format(freq, ".4g")):g}'    # 20000, not 2e+04


def compare_curves(freqs_hz, baseline_db, candidate_db):
    """The figures of candidate minus baseline, every grid point counted the same.

    A band includes its low end but not its high end, except for the last band and the perceived range. A rise or fall
    that a report shows as 0 dB, with its 4 decimals, has no frequency.
    """
    if not len(freqs_hz) == len(baseline_db) == len(candidate_db):
        raise EqDiffError('freqs_hz: both curves need one value per frequency')
    delta = [new - old for new, old in zip(candidate_db, baseline_db)]
    if not delta or not all(map(math.isfinite, delta)):
        raise EqDiffError('curves: must have finite values')
    top, bottom = max(delta), min(delta)
    return {
        'band_mean_delta_db': {
            band: _mean([value for freq, value in zip(freqs_hz, delta) if low <= freq < high or freq == high == GRID_HZ[1]])
            for band, (low, high) in BANDS_HZ.items()},
        'max_positive_delta_db': max(top, 0.0),
        'max_positive_delta_hz': freqs_hz[delta.index(top)] if round(top, 4) > 0 else None,
        'max_negative_delta_db': min(bottom, 0.0),
        'max_negative_delta_hz': freqs_hz[delta.index(bottom)] if round(bottom, 4) < 0 else None,
        'rms_delta_db': math.sqrt(_mean([value * value for value in delta])),
        'perceived_midrange_shift_db': _mean(
            [value for freq, value in zip(freqs_hz, delta) if PERCEIVED_HZ[0] <= freq <= PERCEIVED_HZ[1]])}


def ab_trim(shift_db):
    """(trim in dB, which side gets it) for a perceived shift, candidate minus baseline.

    The trim is never above 0 dB: it turns the louder side down, and never the quieter side up.
    """
    if type(shift_db) not in (int, float) or not math.isfinite(shift_db):
        raise EqDiffError('shift_db: must be a finite number')
    shift = round(shift_db, 4)
    if not shift:
        return 0.0, 'none'
    return float(-abs(shift)), 'candidate' if shift > 0 else 'baseline'


def _filter_changes(before, after):
    old, new = before['filters'], after['filters']
    return {'added': sorted(set(new) - set(old)), 'removed': sorted(set(old) - set(new)),
            'changed': sorted(name for name in set(old) & set(new) if old[name] != new[name]),
            'routing_changed': (before.get('mixers'), before['pipeline']) != (after.get('mixers'), after['pipeline'])}


# ---- request -------------------------------------------------------------------------------------
def refuse_unsafe_flags(flags):
    """Raise if any of UNSAFE_FLAGS is set. There is no way to switch a rule off."""
    for name in UNSAFE_FLAGS:
        value = flags.get(name, False)
        if value is not False:
            raise EqDiffError(f'{name}: is never allowed. The safety rules, the cut-only level match and the limiter '
                              'cannot be switched off.', 'unsafe_request', [f'{name} was asked for'])


def _speakers(value, outputs):
    tuning, subs = value.get('ported_fb_hz'), value.get('ported_sub_channels')
    biamp, tweeters = value.get('biamp_tweeter', False), value.get('tweeter_channels')
    if _flag(biamp, 'biamp_tweeter') != (tweeters is not None):
        raise _Bad('biamp_tweeter: must be true together with tweeter_channels, the list of the outputs of the tweeters')
    tweeters = tuple(sorted(_channels(tweeters, 'tweeter_channels', outputs))) if biamp else ()
    if tuning is None:
        if subs is not None:
            raise _Bad('ported_fb_hz: is needed with ported_sub_channels, or the subsonic floor is not known')
        return Speakers(tweeter_channels=tweeters, listed_channels=tweeters)
    tuning = _number(tuning, 'ported_fb_hz', PORT_TUNING_HZ)
    if subs is None:                        # not said which: check the floor on every output that is no tweeter
        assumed = tuple(index for index in range(outputs) if index not in tweeters)
        if not assumed:
            raise _Bad('ported_fb_hz: every output is listed as a tweeter, so none is left for the ported sub')
        return Speakers(tuning, assumed, tweeters, listed_channels=tweeters)
    subs = tuple(sorted(_channels(subs, 'ported_sub_channels', outputs)))
    if set(subs) & set(tweeters):
        raise _Bad('ported_sub_channels: an output cannot feed a ported sub and a tweeter')
    return Speakers(tuning, subs, tweeters, listed_channels=subs + tweeters)


def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return value


def analyze(value):
    """The whole comparison of a request, or of the name of a preset. Anything unsafe or not verifiable raises.

    A request is a dict with ``baseline`` and ``candidate``, and optionally ``name``, ``ported_fb_hz`` with
    ``ported_sub_channels``, and ``biamp_tweeter`` with ``tweeter_channels``. Channels are outputs, counted from 0.
    """
    if isinstance(value, str):
        value = preset_request(value)
    try:
        _object(value, 'request', ('baseline', 'candidate'), _FIELDS)
        name = _text(value.get('name', 'request'), 'name', _NAME)
    except _Bad as error:
        raise EqDiffError(str(error)) from None
    refuse_unsafe_flags(value)
    baseline, candidate = _checked(value['baseline'], 'baseline'), _checked(value['candidate'], 'candidate')
    if baseline['devices'] != candidate['devices']:
        raise EqDiffError('devices: differ between the baseline and the candidate, so the levels cannot be compared; '
                          'change the devices on their own', 'not_comparable')
    try:
        speakers = _speakers(value, baseline['devices']['playback']['channels'])
    except _Bad as error:
        raise EqDiffError(str(error)) from None
    # The candidate first: it is what was asked about.
    text, lint = _audited(candidate, 'candidate', speakers)
    old_text, _ = _audited(baseline, 'baseline', speakers)

    grid, low_points = log_grid(), log_grid(PROTECTION_HZ, PROTECTION_POINTS)
    regressions, notices = _protection_changes(
        baseline, candidate, _walk(baseline, low_points)[0], _walk(candidate, low_points)[0], speakers, low_points)
    if regressions:
        raise EqDiffError(f"candidate refused: {' '.join(regressions)}", 'unsafe_candidate', regressions)

    levels = [[_output_db(channel, len(grid)) for channel in _walk(config, grid)[0]] for config in (baseline, candidate)]
    outputs = [compare_curves(grid, old, new) for old, new in zip(*levels)]
    system = [[_power_db(math.fsum(10 ** (item / 10) for item in column)) for column in zip(*side)] for side in levels]
    summary = compare_curves(grid, *system)
    trim, side = ab_trim(summary['perceived_midrange_shift_db'])
    for index, item in enumerate(outputs):
        if item['max_positive_delta_db'] > NOTICE_DB:
            notices.append(f"output {index}: up to {item['max_positive_delta_db']:.2f} dB louder than the baseline, at "
                           f"{_hz(item['max_positive_delta_hz'])} Hz.")
    hashes = sha256_text(old_text), sha256_text(text)
    status = 'NO_CHANGE' if hashes[0] == hashes[1] else 'CHANGED'
    summary = {'status': status, **_rounded(summary), 'filters': _filter_changes(baseline, candidate), 'notices': notices}
    manifest = {'baseline_sha256': hashes[0], 'candidate_sha256': hashes[1], 'diff_summary': summary,
                'ab_trim_db': trim, 'ab_trim_applied_to': side, 'rollback_safe': True}
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'verdict': 'warn' if notices else 'pass', 'name': name, 'status': status,
            'speakers': {'ported_fb_hz': speakers.ported_fb_hz, 'ported_sub_channels': list(speakers.ported_sub_channels),
                         'tweeter_channels': list(speakers.tweeter_channels)},
            'outputs': [{'output': index, **_rounded(item)} for index, item in enumerate(outputs)],
            'safety_regressions': regressions, 'lint': lint, 'manifest': manifest,
            'baseline_yaml': old_text, 'candidate_yaml': text, 'safety_note': SAFETY_NOTE}


def manifest_json(report):
    """The manifest of a report as one line of canonical JSON: sorted keys, no spaces, a line break at the end."""
    return json.dumps(report['manifest'], sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n'


# ---- presets -------------------------------------------------------------------------------------
def _biquad(kind, freq, q, gain=None):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, **({} if gain is None else {'gain': gain})}}


def _config(filters, chains, mixers=None):
    """A configuration for two capture channels, with one chain per output and the mixers before them."""
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'channels': len(chains), 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': {**filters, 'limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}}},
            'mixers': mixers or {},
            'pipeline': [*({'type': 'Mixer', 'name': name} for name in mixers or {}),
                         *({'type': 'Filter', 'channels': [index], 'names': [*chain, 'limiter']}
                           for index, chain in enumerate(chains))]}


def _stereo(**filters):
    return _config(filters, [list(filters)] * 2)


def _ported(subsonic_hz):
    """2.1 with a ported sub tuned to 28 Hz on output 2."""
    def source(channel, gain):
        return {'channel': channel, 'gain': gain}
    return _config(
        {'main_highpass': _biquad('Highpass', 80.0, MAX_SHELF_Q), 'sub_subsonic': _biquad('Highpass', subsonic_hz, MAX_SHELF_Q),
         'sub_lowpass': _biquad('Lowpass', 80.0, MAX_SHELF_Q)},
        [['main_highpass'], ['main_highpass'], ['sub_subsonic', 'sub_lowpass']],
        {'stereo_to_2_1': {'channels': {'in': 2, 'out': 3}, 'mapping': [
            {'dest': 0, 'sources': [source(0, 0.0)]}, {'dest': 1, 'sources': [source(1, 0.0)]},
            {'dest': 2, 'sources': [source(0, MONO_LEG_DB), source(1, MONO_LEG_DB)]}]}})


def _mode_112(gain=-3.0):
    return _biquad('Peaking', 112.0, 4.0, gain)


def _without_limiter():
    config = _stereo(mode_112=_mode_112())
    del config['filters']['limiter']
    for step in config['pipeline']:
        step['names'].remove('limiter')
    return config


def _ported_request(before, after):
    return {'baseline': _ported(before), 'candidate': _ported(after), 'ported_fb_hz': 28.0, 'ported_sub_channels': [2]}


# name: (description, builder of the request)
PRESETS = {
    'modal_notch_refinement_safe': (
        'Adds a 56 Hz modal notch and cuts the 112 Hz peak a little more', lambda: {
            'baseline': _stereo(mode_112=_mode_112()),
            'candidate': _stereo(notch_56=_biquad('Peaking', 56.0, 6.0, -5.0), mode_112=_mode_112(-4.5))}),
    'summer_highshelf_glare_tame_safe': (
        'Adds a -3 dB high shelf at 4 kHz against glare with the door open', lambda: {
            'baseline': _stereo(mode_112=_mode_112()),
            'candidate': _stereo(mode_112=_mode_112(), glare_shelf=_biquad('Highshelf', 4000.0, MAX_SHELF_Q, -3.0))}),
    'ported_sub_subsonic_tightened_safe': (
        'Raises the subsonic high-pass of a 28 Hz ported sub from 21 to 23 Hz', lambda: _ported_request(21.0, 23.0)),
    'identical_noop_config_safe': (
        'The same configuration twice: nothing changes', lambda: {
            'baseline': _stereo(mode_112=_mode_112()), 'candidate': _stereo(mode_112=_mode_112())}),
    'unsafe_candidate_positive_boost': (
        'REFUSED: the candidate fills a dip at 80 Hz with +3 dB', lambda: {
            'baseline': _stereo(mode_112=_mode_112()),
            'candidate': _stereo(mode_112=_mode_112(), fill_80=_biquad('Peaking', 80.0, 2.0, 3.0))}),
    'unsafe_candidate_drops_limiter': (
        'REFUSED: the candidate has no limiter', lambda: {
            'baseline': _stereo(mode_112=_mode_112()), 'candidate': _without_limiter()}),
    'unsafe_candidate_lowers_subsonic_below_floor': (
        'REFUSED: the subsonic high-pass of a 28 Hz ported sub goes from 21 to 16 Hz', lambda: _ported_request(21.0, 16.0)),
}
REFUSED_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise EqDiffError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]()}


def list_presets():
    """Every preset with its description and whether it is meant to be refused."""
    return [{'name': name, 'refused': name in REFUSED_PRESETS, 'description': description}
            for name, (description, _) in PRESETS.items()]


def run_all_presets():
    """Analyse every preset. ``ok`` is true if the safe ones pass and the unsafe ones are refused as unsafe."""
    rows = []
    for name in PRESETS:
        row = {'name': name, 'expected': 'refused' if name in REFUSED_PRESETS else 'pass'}
        try:
            report = analyze(name)
            row.update(outcome=report['verdict'], status=report['status'], violations=[], manifest=report['manifest'])
        except EqDiffError as error:
            row.update(outcome='refused' if error.code == 'unsafe_candidate' else 'error', status=None,
                       violations=error.violations or [error.message], manifest=None)
        rows.append(row)
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'ok': all(row['outcome'] == row['expected'] for row in rows), 'presets': rows}


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    manifest, summary = report['manifest'], report['manifest']['diff_summary']
    changes, side = summary['filters'], manifest['ab_trim_applied_to']

    def extreme(key):
        freq = summary[f'{key}_hz']
        return f"{summary[f'{key}_db']:+.2f} dB" + (f' at {_hz(freq)} Hz' if freq else '')
    lines = [f"{report['name']}: {report['verdict']}, {report['status']}",
             '  Candidate minus baseline, mean per band']
    lines += [f'    {band:<9} {low:>5g} - {high:<5g} Hz  {summary["band_mean_delta_db"][band]:+.2f} dB'
              for band, (low, high) in BANDS_HZ.items()]
    lines += [f"  Highest rise   {extreme('max_positive_delta')}", f"  Deepest fall   {extreme('max_negative_delta')}",
              f"  RMS delta      {summary['rms_delta_db']:.2f} dB",
              f"  Midrange shift {summary['perceived_midrange_shift_db']:+.4f} dB (250 to 4000 Hz)",
              f"  A/B trim       {manifest['ab_trim_db']:.4f} dB" + ('' if side == 'none' else f' on the {side}')]
    lines += [f"  Filters {word:<7} {', '.join(changes[word])}" for word in ('added', 'removed', 'changed') if changes[word]]
    lines += [f'  NOTICE: {text}' for text in summary['notices']]
    lines += [f"  Safety: {len(report['safety_regressions'])} regressions; dsp_linter: {report['lint']['verdict']}, "
              f"{len(report['lint']['violations'])} violations, {len(report['lint']['warnings'])} warnings",
              f"  Baseline  SHA-256 {manifest['baseline_sha256']}", f"  Candidate SHA-256 {manifest['candidate_sha256']}",
              report['safety_note']]
    return '\n'.join(lines)


def _format_all(result):
    lines = [f"{'ok  ' if row['outcome'] == row['expected'] else 'FAIL'} {row['name']:<45} {row['outcome']}"
             + (f", {row['status']}" if row['status'] else '') for row in result['presets']]
    return '\n'.join([*lines, SAFETY_NOTE])


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.eq_diff_rollback_engine', allow_abbrev=False,
        description='EQ difference, safety audit, cut-only A/B level match and rollback manifest. Read-only.',
        epilog='Exit status: 0 safe, 2 unsafe or unusable input. --all-presets: 0 if every preset passes or is refused '
               'as it should, otherwise 1.')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    source.add_argument('--all-presets', action='store_true', help='check that every preset passes or is refused as it should')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-candidate-yaml', action='store_true', help='print only the candidate as CamillaDSP YAML')
    output.add_argument('--emit-rollback-manifest', action='store_true', help='print only the manifest, as canonical JSON')
    for name in UNSAFE_FLAGS:
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', help='always refused')
    return parser


def _emit(text, stream=None, end='\n'):
    """Print a text. If the reader, like head, has stopped, that is no error, and the exit status still counts."""
    stream = stream or sys.stdout
    try:
        print(text, end=end, file=stream, flush=True)
    except BrokenPipeError:
        sink = os.open(os.devnull, os.O_WRONLY)     # for the flush of the interpreter at its end
        os.dup2(sink, stream.fileno())
        os.close(sink)


def main(argv=None):
    """Run the command line. 0 is a safe comparison, 2 unsafe or unusable input."""
    parser = _parser()
    options = parser.parse_args(argv)
    if (options.emit_candidate_yaml or options.emit_rollback_manifest) and options.preset is None:
        parser.error('--emit-candidate-yaml and --emit-rollback-manifest need --preset')
    try:
        refuse_unsafe_flags(vars(options))
        if options.list_presets:
            found = list_presets()
            _emit(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
                  '\n'.join(f"{item['name']:<45} {item['description']}" for item in found))
            return 0
        if options.all_presets:
            result = run_all_presets()
            _emit(json.dumps(result, indent=2, allow_nan=False) if options.json else _format_all(result))
            return 0 if result['ok'] else 1
        report = analyze(options.preset)
    except EqDiffError as error:
        if options.json:
            _emit(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message,
                                                     'violations': error.violations}}, indent=2))
        _emit(f'error: {error.message}', sys.stderr)
        return 2
    if options.emit_candidate_yaml:
        _emit(report['candidate_yaml'], end='')
    elif options.emit_rollback_manifest:
        _emit(manifest_json(report), end='')
    else:
        _emit(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
