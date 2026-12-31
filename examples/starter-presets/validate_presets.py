#!/usr/bin/env python3
"""Are the CamillaDSP starter presets, or your edited copies, safe to load?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied.

  python3 examples/starter-presets/validate_presets.py                       # the whole library
  python3 examples/starter-presets/validate_presets.py ../my-garage-audio    # every .yml and .yaml in a directory
  python3 examples/starter-presets/validate_presets.py my-preset.yml --json

Every preset has to pass twice:

1. garage_audio.dsp_linter, with no violation and no warning.
2. Checks of this script that read the file themselves and do not use the result of the linter: cuts only, shelf
   Q at most 0.7071, a limiter from -12.0 to -0.1 dBFS last on every output, mixer sums at most 1.0, delays from 0 to
   20 ms, a tweeter high-pass of at least 800 Hz, and for a ported sub a subsonic high-pass of at least
   max(18 Hz, 0.7 * port tuning).

Neither can see what is connected, so every preset says it in one comment line:

  # garage-preset: mode=2.1 sub=ported port_tuning_hz=28

mode is stereo, 2.1, 2.2 or biamp; sub is none, sealed or ported; port_tuning_hz is needed for ported, and only there.
The labels of the mixer name the outputs: tweeter..., woofer... and sub...; other names are full-range or main speakers.

What cannot be verified fails: an unknown filter type, a processor, a bypassed step or a second mixer.

Exit status: 0 if every preset passes; 2 if one is unsafe or cannot be read, if there is none, or for a wrong option.
A pass is not a permission to play loud: nothing here knows your drivers, amplifier, wiring or volume.
"""
import argparse
import importlib.util
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter  # noqa: E402


def _yaml_front_end():
    """The strict YAML reader of the repository, which refuses what it does not know."""
    path = ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('starter_presets_yaml', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reader = _yaml_front_end()

SCHEMA_VERSION = 1
SUFFIXES = ('.yml', '.yaml')
MODES, SUBS = ('stereo', '2.1', '2.2', 'biamp'), ('none', 'sealed', 'ported')
SUB_COUNT = {'stereo': 0, '2.1': 1, '2.2': 2}
SHELF_Q_MAX, Q_TOLERANCE = 0.7071, 1e-5             # so that 0.70711 is accepted too
LIMITER_DBFS = (-12.0, -0.1)
MIX_SUM_MAX, MIX_TOLERANCE = 1.0, 0.001             # two sources at -6.02 dB are 1.00007
DELAY_MAX_MS = 20.0
TWEETER_HPF_MIN_HZ = 800.0
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.7
SPEED_OF_SOUND_MPS = 343.0
EPSILON = 1e-9
CHECKS = ('metadata', 'structure', 'dsp_linter', 'cut_only', 'shelf_q', 'limiter', 'mono_sum', 'delay',
          'crossover_protection', 'subsonic')
SHELVES = ('Highshelf', 'Lowshelf')
HIGHPASS = ('Highpass', 'HighpassFO', 'ButterworthHighpass', 'LinkwitzRileyHighpass')
LOWPASS = ('Lowpass', 'LowpassFO', 'ButterworthLowpass', 'LinkwitzRileyLowpass')
KNOWN = {'Biquad': ('Peaking', 'Notch', 'Highshelf', 'Lowshelf', 'HighshelfFO', 'LowshelfFO',
                    'Highpass', 'Lowpass', 'HighpassFO', 'LowpassFO'),
         'BiquadCombo': ('ButterworthHighpass', 'ButterworthLowpass', 'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass'),
         'Gain': (None,), 'Delay': (None,), 'Limiter': (None,)}
DIRECTIVE = re.compile(r'^#[ \t]*garage-preset:(.*)$', re.M)


class PresetError(ValueError):
    """Input that cannot be judged at all."""


def is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


# ---- reading -------------------------------------------------------------------------------------
def read_metadata(text):
    """{'mode', 'sub', 'port_tuning_hz'} of the garage-preset line."""
    found = DIRECTIVE.findall(text)
    if len(found) != 1:
        raise PresetError(f"needs exactly one line '# garage-preset: mode=... sub=...', found {len(found)}")
    words = [word.partition('=') for word in found[0].split()]
    fields = {key: value for key, _, value in words}
    if len(fields) != len(words) or not {'mode', 'sub'} <= set(fields) <= {'mode', 'sub', 'port_tuning_hz'}:
        raise PresetError('garage-preset: needs mode and sub once each, and port_tuning_hz for a ported sub')
    mode, sub = fields['mode'], fields['sub']
    if mode not in MODES or sub not in SUBS:
        raise PresetError(f"garage-preset: mode is one of {', '.join(MODES)}; sub is one of {', '.join(SUBS)}")
    if mode != 'biamp' and (sub == 'none') != (SUB_COUNT[mode] == 0):
        raise PresetError(f'garage-preset: sub={sub} does not fit mode={mode}')
    if (sub == 'ported') != ('port_tuning_hz' in fields):
        raise PresetError('garage-preset: port_tuning_hz is needed for sub=ported, and only there')
    tuning = None
    if sub == 'ported':
        try:
            tuning = float(fields['port_tuning_hz'])
        except ValueError:
            tuning = math.nan
        low, high = dsp_linter.PORT_TUNING_HZ
        if not low <= tuning <= high:               # also refuses NaN
            raise PresetError(f'garage-preset: port_tuning_hz must be a number from {low:g} to {high:g}')
    return {'mode': mode, 'sub': sub, 'port_tuning_hz': tuning}


def load_preset(path):
    """(configuration, metadata) of one file."""
    try:
        data = reader.read_bytes(str(path))
        if len(data) > reader.MAX_INPUT_BYTES:
            raise PresetError(f'larger than {reader.MAX_INPUT_BYTES} bytes')
        text = data.decode('utf-8-sig')
        config, _ = reader.parse_config(text, '.yml')
    except OSError as error:
        raise PresetError(error.strerror or 'cannot be read') from None
    except UnicodeDecodeError:
        raise PresetError('not UTF-8 text') from None
    except reader.InputError as error:
        raise PresetError(str(error)) from None
    return config, read_metadata(text.replace('\r\n', '\n'))


# ---- independent checks --------------------------------------------------------------------------
class Graph:
    """The outputs of one configuration, read without the linter.

    It knows filter steps, and at most one mixer. Anything else raises PresetError.
    """

    def __init__(self, config):
        devices, pipeline = self.table(config, 'devices'), config.get('pipeline')
        self.filters = self.table(config, 'filters')
        if not isinstance(pipeline, list) or not pipeline:
            raise PresetError('pipeline must be a list with at least one step')
        for name in self.filters:
            self.check_filter(name)
        channels = self.count(self.table(devices, 'capture'), 'channels')
        self.before = {index: [] for index in range(channels)}
        self.chains = {index: [] for index in range(channels)}
        self.labels, self.sources, mixed = [None] * channels, {}, False
        for number, step in enumerate(pipeline):
            where = f'pipeline[{number}]'
            if not isinstance(step, dict):
                raise PresetError(f'{where} must be a mapping')
            if step.get('bypassed') not in (None, False):
                raise PresetError(f'{where} is bypassed; remove the step instead')
            if step.get('type') == 'Mixer' and not mixed:
                mixed = True
                self.mix(self.table(self.table(config, 'mixers'), step.get('name')), channels)
            elif step.get('type') == 'Filter':
                self.add_filters(step, where)
            else:
                raise PresetError(f"{where}: only filters and one mixer can be verified, not {step.get('type')!r}")
        if self.count(self.table(devices, 'playback'), 'channels') != len(self.labels):
            raise PresetError(f'playback has another number of channels than the pipeline, {len(self.labels)}')
        if not self.chains:
            raise PresetError('no output is routed')

    @staticmethod
    def table(parent, key):
        value = parent.get(key) if isinstance(key, str) else None
        if not isinstance(value, dict) or not value:
            raise PresetError(f'{key} is missing, empty or not a mapping')
        return value

    @staticmethod
    def count(parent, key):
        value = parent.get(key)
        if type(value) is not int or not 1 <= value <= dsp_linter.MAX_CHANNELS:
            raise PresetError(f'{key} must be a whole number from 1 to {dsp_linter.MAX_CHANNELS}')
        return value

    def check_filter(self, name):
        item = self.filters[name]
        parameters = item.get('parameters') if isinstance(item, dict) else None
        if not isinstance(parameters, dict):
            raise PresetError(f'filter {name} needs a type and parameters')
        kind = item.get('type')
        subtype = parameters.get('type') if kind in ('Biquad', 'BiquadCombo') else None
        if not isinstance(kind, str) or kind not in KNOWN or subtype not in KNOWN[kind]:
            raise PresetError(f'filter {name}: {kind}/{subtype} cannot be verified here')

    def add_filters(self, step, where):
        names, channels = step.get('names'), step.get('channels')
        if channels is None:
            channels = list(range(len(self.labels)))
        if (not isinstance(names, list) or not names
                or any(not isinstance(name, str) or name not in self.filters for name in names)):
            raise PresetError(f'{where}: names must be a list of filters that exist')
        if (not isinstance(channels, list) or not channels or len(set(map(str, channels))) != len(channels)
                or any(type(item) is not int or not 0 <= item < len(self.labels) for item in channels)):
            raise PresetError(f'{where}: channels must be a list of different channels that exist')
        for channel in channels:
            if channel in self.chains:              # an output without a source is silent
                self.chains[channel] += names

    def mix(self, mixer, channels):
        size = self.table(mixer, 'channels')
        if self.count(size, 'in') != channels:
            raise PresetError(f'the mixer takes another number of channels than there are, {channels}')
        out, labels, mapping = self.count(size, 'out'), mixer.get('labels'), mixer.get('mapping')
        if (not isinstance(labels, list) or len(labels) != out or len(set(map(str, labels))) != out
                or not all(isinstance(label, str) and label for label in labels)):
            raise PresetError('the mixer needs one different label for each output')
        if not isinstance(mapping, list):
            raise PresetError('the mixer needs a mapping')
        for entry in mapping:
            dest = entry.get('dest') if isinstance(entry, dict) else None
            sources = entry.get('sources') if isinstance(entry, dict) else None
            if type(dest) is not int or not 0 <= dest < out or dest in self.sources:
                raise PresetError('every dest of the mixer must be a different output that exists')
            if not isinstance(sources, list) or not sources:
                raise PresetError(f'mixer output {dest} needs a list of sources')
            for source in sources:
                channel = source.get('channel') if isinstance(source, dict) else None
                if type(channel) is not int or not 0 <= channel < channels:
                    raise PresetError(f'mixer output {dest}: every source needs a channel that exists')
            self.sources[dest] = sources
        self.before, self.labels = self.chains, labels
        self.chains = {dest: [] for dest in sorted(self.sources)}

    def kind(self, name):
        """The type of a filter, for a biquad the type in its parameters."""
        item = self.filters[name]
        return item['parameters']['type'] if item['type'] in ('Biquad', 'BiquadCombo') else item['type']

    def value(self, name, key):
        return self.filters[name]['parameters'].get(key)

    def title(self, index):
        return f'output {index}' + (f' ({self.labels[index]})' if self.labels[index] else '')

    def role(self, index):
        label = (self.labels[index] or '').lower()
        return next((role for role in ('tweeter', 'woofer', 'sub') if label.startswith(role)), 'main')

    def corner(self, index, kinds, pick):
        """The corner of the passes on an output, at least second order: a weaker one protects too little."""
        found = [self.value(name, 'freq') for name in self.chains[index] if self.kind(name) in kinds
                 and not self.kind(name).endswith('FO')
                 and (self.filters[name]['type'] == 'Biquad' or type(self.value(name, 'order')) is int
                      and self.value(name, 'order') >= 2)]
        return pick(found) if found and all(is_number(freq) for freq in found) else None


def linear_gain(value, scale):
    """The factor of a gain; None if it is not a number or the scale is not known."""
    if not is_number(value) or scale not in (None, 'dB', 'linear'):
        return None
    return abs(value) if scale == 'linear' else 10 ** (min(value, 1000.0) / 20)


def check_cut_only(graph):
    """Every filter and every source of the mixer, used or not."""
    for name in graph.filters:
        kind = graph.kind(name)
        if kind == 'Gain' or kind == 'Peaking' or 'shelf' in kind:
            scale = graph.value(name, 'scale') if kind == 'Gain' else 'dB'
            factor = linear_gain(graph.value(name, 'gain'), scale)
            if factor is None:
                yield f'{name}: the gain is missing or not a number'
            elif factor > 1 + EPSILON:
                yield f"{name}: boosts, gain {graph.value(name, 'gain'):g}; the highest allowed is 0 dB"
        elif kind in ('Highpass', 'Lowpass'):
            q = graph.value(name, 'q')
            if not is_number(q) or not 0 < q <= SHELF_Q_MAX + Q_TOLERANCE:
                yield f'{name}: a pass filter needs a q above 0 and at most {SHELF_Q_MAX}, or it boosts at its corner'
    for dest, sources in graph.sources.items():
        for source in sources:
            factor = linear_gain(source.get('gain', 0), source.get('scale'))
            if factor is None or factor > 1 + EPSILON:
                yield f'mixer to {graph.title(dest)}: a source has a gain above 0 dB, or one that is not a number'


def check_shelf_q(graph):
    for name in graph.filters:
        if graph.kind(name) in SHELVES:
            q = graph.value(name, 'q')
            if not is_number(q) or not 0 < q <= SHELF_Q_MAX + Q_TOLERANCE or graph.value(name, 'slope') is not None:
                yield f'{name}: a shelf needs a q above 0 and at most {SHELF_Q_MAX}, and no slope'


def check_limiter(graph):
    low, high = LIMITER_DBFS
    for name in graph.filters:
        if graph.kind(name) == 'Limiter':
            clip = graph.value(name, 'clip_limit')
            if not is_number(clip) or not low <= clip <= high:
                yield f'{name}: clip_limit must be a number from {low} to {high} dBFS'
    for index, chain in graph.chains.items():
        if not chain or graph.kind(chain[-1]) != 'Limiter':
            yield f'{graph.title(index)}: the last filter must be a limiter'


def check_mono_sum(graph):
    for dest, sources in graph.sources.items():
        factors = [linear_gain(source.get('gain', 0), source.get('scale')) for source in sources]
        if None in factors:
            yield f'mixer to {graph.title(dest)}: a gain is not a number'
        elif math.fsum(factors) > MIX_SUM_MAX + MIX_TOLERANCE:
            yield (f'mixer to {graph.title(dest)}: the sources add up to {math.fsum(factors):.3f}, above '
                   f'{MIX_SUM_MAX}; use -6.02 dB for each of two')


def delay_ms(graph, name):
    """The delay of one filter in ms, or None if it is not valid."""
    value, unit = graph.value(name, 'delay'), graph.value(name, 'unit') or 'ms'
    rate = graph.rate
    factor = {'ms': 1.0, 'us': 1e-3, 'mm': 1 / SPEED_OF_SOUND_MPS,
              'samples': 1000 / rate if is_number(rate) and rate > 0 else None}.get(unit)
    return value * factor if is_number(value) and factor is not None else None


def path_delays(graph):
    """{output: the longest delay on a way to it}; what is not valid is reported by check_delay."""
    def total(names):
        return math.fsum(delay_ms(graph, name) or 0.0 for name in names if graph.kind(name) == 'Delay')
    return {index: total(chain) + max((total(graph.before[source['channel']])
                                       for source in graph.sources.get(index, ())), default=0.0)
            for index, chain in graph.chains.items()}


def check_delay(graph):
    for name in graph.filters:
        if graph.kind(name) == 'Delay':
            value = delay_ms(graph, name)
            if value is None or not 0 <= value <= DELAY_MAX_MS + EPSILON:
                yield f'{name}: the delay must be from 0 to {DELAY_MAX_MS:g} ms'
    for index, value in path_delays(graph).items():
        if value > DELAY_MAX_MS + EPSILON:
            yield f'{graph.title(index)}: its delays add up to {value:g} ms, above {DELAY_MAX_MS:g} ms'


def check_crossover_protection(graph, metadata):
    """The outputs match the declared mode, and each driver only gets its own range."""
    roles = {index: graph.role(index) for index in graph.chains}
    names = list(roles.values())
    if metadata['mode'] == 'biamp':
        if 'tweeter' not in names or 'woofer' not in names or 'main' in names:
            yield 'mode=biamp: every routed output needs a label that starts with tweeter, woofer or sub'
        if ('sub' in names) != (metadata['sub'] != 'none'):
            yield f"sub={metadata['sub']} does not fit the labels of the outputs"
    else:
        if 'tweeter' in names or 'woofer' in names:
            yield f"mode={metadata['mode']}: a tweeter or woofer output needs mode=biamp"
        wanted = SUB_COUNT[metadata['mode']]
        if names.count('sub') != wanted:
            yield f"mode={metadata['mode']}: needs {wanted} outputs with a label that starts with sub"
    for index, role in roles.items():
        if role == 'tweeter':
            corner = graph.corner(index, HIGHPASS, max)
            if corner is None or corner < TWEETER_HPF_MIN_HZ:
                yield (f'{graph.title(index)}: needs its own high-pass of at least {TWEETER_HPF_MIN_HZ:g} Hz, '
                       'second order or steeper')
        elif role in ('woofer', 'sub') and graph.corner(index, LOWPASS, min) is None:
            yield f'{graph.title(index)}: needs its own low-pass, second order or steeper'


def check_subsonic(graph, metadata):
    if metadata['sub'] != 'ported':
        return
    floor = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * metadata['port_tuning_hz'])
    for index in graph.chains:
        if graph.role(index) == 'sub':
            corner = graph.corner(index, HIGHPASS, max)
            if corner is None or corner < floor - EPSILON:
                yield (f"{graph.title(index)}: a port tuned to {metadata['port_tuning_hz']:g} Hz needs a subsonic "
                       f'high-pass of at least {floor:.4g} Hz, second order or steeper')


def independent_checks(config, metadata):
    """(graph or None, {check: problems}) without using the linter."""
    try:
        graph = Graph(config)
    except PresetError as error:
        return None, {'structure': [str(error)]}
    graph.rate = config['devices'].get('samplerate')
    return graph, {'structure': [], 'cut_only': list(check_cut_only(graph)), 'shelf_q': list(check_shelf_q(graph)),
                   'limiter': list(check_limiter(graph)), 'mono_sum': list(check_mono_sum(graph)),
                   'delay': list(check_delay(graph)),
                   'crossover_protection': list(check_crossover_protection(graph, metadata)),
                   'subsonic': list(check_subsonic(graph, metadata))}


# ---- linter --------------------------------------------------------------------------------------
def run_linter(config, metadata, graph):
    """(report, problems). The verdict has to be pass, and no check that matters may be skipped."""
    options = {'speaker_mode': metadata['mode']}
    needed = {'structure', 'filters', 'delays', 'cut_only', 'limiter'}
    roles = {index: graph.role(index) for index in graph.chains} if graph else {}
    tweeters = [index for index, role in roles.items() if role == 'tweeter']
    subs = [index for index, role in roles.items() if role == 'sub']
    if metadata['mode'] == 'biamp':
        needed.add('tweeter_highpass')
        options['tweeter_channels'] = tweeters or None
    if metadata['sub'] == 'ported':
        needed.add('subsonic_highpass')
        options.update(ported_sub_channels=subs or None, port_tuning_hz=metadata['port_tuning_hz'])
    report = dsp_linter.lint_dsp_config(config, **options)
    problems = [f'violation: {text}' for text in report['violations']]
    problems += [f'warning: {text}' for text in report['warnings']]
    status = {check['name']: check['status'] for check in report['checks']}
    if not problems:
        problems += [f'{name} was not verified' for name in sorted(needed) if status.get(name) != 'pass']
        if report['verdict'] != 'pass' and not problems:
            problems.append(f"the verdict is {report['verdict']}")
    return report, problems


# ---- report --------------------------------------------------------------------------------------
def display(path):
    """Inside the repository a relative path, so that a report can be shared."""
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError):
        return str(path)


def summary(graph, report):
    """What the table shows."""
    clips = [graph.value(name, 'clip_limit') for name in graph.filters if graph.kind(name) == 'Limiter']
    tops = [corner for index in graph.chains if graph.role(index) in ('sub', 'woofer')
            for corner in [graph.corner(index, LOWPASS, min)] if corner is not None]
    peaks = [channel['peak_gain_db'] for channel in report['channels']]
    return {'outputs': len(graph.chains), 'crossover_hz': sorted(set(tops)),
            'limiter_dbfs': max(clips) if clips and all(map(is_number, clips)) else None,
            'max_delay_ms': round(max(path_delays(graph).values()), 6), 'peak_gain_db': max(peaks) if peaks else None}


def validate_preset(path):
    """The result for one file. Never raises for what is in it."""
    result = {'file': display(path), 'ok': False, 'mode': None, 'sub': None, 'port_tuning_hz': None, 'outputs': None,
              'crossover_hz': [], 'limiter_dbfs': None, 'max_delay_ms': None, 'peak_gain_db': None,
              'linter': None, 'checks': [], 'problems': []}
    found = {}
    try:
        config, metadata = load_preset(path)
        result.update(metadata)
        found['metadata'] = []
        graph, independent = independent_checks(config, metadata)
        found.update(independent)
        report, found['dsp_linter'] = run_linter(config, metadata, graph)
        result['linter'] = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
        if graph:
            result.update(summary(graph, report))
    except PresetError as error:
        found['metadata'] = [str(error)]
    except Exception as error:      # fail closed: an input nobody thought of is unsafe, not a crash
        found.setdefault('structure', []).append(f'cannot be verified ({type(error).__name__})')
    result['checks'] = [{'name': name, 'status': 'skipped' if name not in found else 'fail' if found[name] else 'pass'}
                        for name in CHECKS]
    result['problems'] = [f'{name}: {text}' for name in CHECKS for text in found.get(name, ())]
    result['ok'] = all(check['status'] == 'pass' for check in result['checks'])
    return result


def find_presets(path):
    """The files of one argument."""
    path = Path(path)
    try:
        if not path.is_dir():
            if not path.exists():
                raise PresetError(f'{path}: does not exist')
            return [path]
        files = sorted(item for item in path.iterdir() if item.suffix.lower() in SUFFIXES)
    except (OSError, ValueError) as error:
        if isinstance(error, PresetError):
            raise
        raise PresetError(f'{path}: cannot be read') from None
    if not files:
        raise PresetError(f'{path}: has no .yml or .yaml file')
    return files


def validate(paths=()):
    """The report for some files and directories, by default the library."""
    presets, error = [], None
    try:
        files = [file for path in paths or (HERE,) for file in find_presets(path)]
        presets = [validate_preset(file) for file in files]
    except PresetError as problem:
        error = str(problem)
    passed = sum(preset['ok'] for preset in presets)
    return {'schema_version': SCHEMA_VERSION, 'ok': error is None and 0 < passed == len(presets), 'applied': False,
            'checked': len(presets), 'passed': passed, 'failed': len(presets) - passed, 'error': error,
            'presets': presets}


def as_text(report):
    if report['error']:
        return f"FAIL: {report['error']}"

    def cell(value, form='{:g}'):
        return '-' if value is None else form.format(value)
    rows = [('Preset', 'Mode', 'Sub', 'Outputs', 'Crossover Hz', 'Limiter dBFS', 'Max delay ms', 'Peak dB', 'Result')]
    for item in report['presets']:
        sub = item['sub'] if item['port_tuning_hz'] is None else f"{item['sub']} {item['port_tuning_hz']:g} Hz"
        rows.append((Path(item['file']).name, item['mode'] or '-', sub or '-', cell(item['outputs']),
                     '/'.join(f'{value:g}' for value in item['crossover_hz']) or '-',
                     cell(item['limiter_dbfs'], '{:.1f}'), cell(item['max_delay_ms']),
                     cell(item['peak_gain_db'], '{:.2f}'), 'PASS' if item['ok'] else 'FAIL'))
    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = ['  '.join(text.ljust(width) for text, width in zip(row, widths)).rstrip() for row in rows]
    lines.insert(1, '  '.join('-' * width for width in widths))
    for item in report['presets']:
        lines += [f"\n{item['file']}"] * bool(item['problems']) + [f'  - {text}' for text in item['problems']]
    lines.append(f"\n{report['passed']} of {report['checked']} presets pass. Nothing was played or applied.")
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check CamillaDSP starter presets. Read-only.', allow_abbrev=False)
    parser.add_argument('paths', nargs='*', metavar='PATH', help='a preset or a directory; default: the library')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    options = parser.parse_args(argv)
    report = validate(options.paths)
    print(json.dumps(report, indent=2, allow_nan=False) if options.json else as_text(report))
    return 0 if report['ok'] else 2


if __name__ == '__main__':
    sys.exit(main())
