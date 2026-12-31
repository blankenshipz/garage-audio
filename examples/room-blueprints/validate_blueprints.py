#!/usr/bin/env python3
"""Validate the room blueprints: the project's DSP linter, plus the safety invariants read directly from each file.

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied.

  python3 examples/room-blueprints/validate_blueprints.py
  python3 examples/room-blueprints/validate_blueprints.py --json
  python3 examples/room-blueprints/validate_blueprints.py --blueprint 02-detached-2car-woodshop

Every *.yml next to this script is checked. A new blueprint needs an entry in MANIFEST, which tells the linter what is
connected to the outputs: it cannot see that in the file.

Exit status: 0 if every selected blueprint passes without violations, warnings or invariant failures; 1 if one does not;
2 for an unknown blueprint, an invalid option or a file that cannot be read or parsed. A pass is not a permission to play
loud: nothing here knows your drivers, your amplifier or the volume.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter  # noqa: E402

SCHEMA_VERSION = 1
LIMITER_RANGE_DBFS = (-12.0, -0.1)
MAX_SHELF_Q = 0.7071
MAX_DELAY_MS = 20.0
TWEETER_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ, SUBSONIC_RATIO = 18.0, 0.7
DELAY_UNIT_MS = {'ms': 1.0, 'us': 0.001, 'mm': 1.0 / dsp_linter.SPEED_OF_SOUND_MPS}

# What is connected to the outputs. "lint" goes to lint_dsp_config; tweeters and ported subs are also checked here.
MANIFEST = {
    '01-townhouse-1car-workshop.yml': {
        'title': 'Townhouse 1-car workshop', 'outputs': 3, 'lint': {'speaker_mode': '2.1'}},
    '02-detached-2car-woodshop.yml': {
        'title': 'Detached 2-car woodshop', 'outputs': 3,
        'lint': {'speaker_mode': '2.1', 'ported_sub_channels': [2], 'port_tuning_hz': 30.0}},
    '03-3car-bay-patio-multizone.yml': {
        'title': '3-car bay and patio', 'outputs': 5, 'lint': {'speaker_mode': '2.1'}},
    '04-biamp-active-2way-studio.yml': {
        'title': 'Active 2-way studio', 'outputs': 4,
        'lint': {'speaker_mode': 'biamp', 'tweeter_channels': [1, 3], 'tweeter_hpf_floor_hz': TWEETER_FLOOR_HZ}},
    '05-weekend-350-retrofit.yml': {
        'title': '$350 weekend retrofit', 'outputs': 2, 'lint': {'speaker_mode': 'stereo'}},
}


class BlueprintError(ValueError):
    """An unknown blueprint, or a file that cannot be used."""


def load_reader():
    """The DSP linter example, for its YAML reader: PyYAML is not a dependency of this script."""
    path = ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('room_blueprints_yaml_reader', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


READER = load_reader()


def blueprint_files(directory=HERE):
    return sorted(Path(directory).glob('*.yml'))


def load_blueprint(path):
    try:
        return READER.load_config(str(path))[0]
    except READER.InputError as error:
        raise BlueprintError(str(error)) from None


def output_chains(config):
    """{output: [(filter name, filter), ...]}, in the order of the pipeline."""
    filters = config.get('filters') or {}
    chains = {index: [] for index in range(config['devices']['playback']['channels'])}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            for channel in step['channels']:
                chains.setdefault(channel, []).extend((name, filters[name]) for name in step['names'])
    return chains


def subsonic_floor_hz(port_tuning_hz):
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_RATIO * port_tuning_hz)


def highpass_hz(chain):
    """The highest corner of a high-pass in the chain, or None."""
    corners = [item['parameters']['freq'] for _, item in chain
               if str(item['parameters'].get('type', '')).endswith('Highpass')]
    return max(corners, default=None)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _filter_failures(name, item):
    kind, values = item['type'], item['parameters']
    shape = values.get('type', '')
    if 'gain' in values:
        gain = values['gain']
        if not _number(gain) or gain > 0:
            yield f'filter {name}: gain {gain} is above 0 dB; blueprints only cut'
        if kind == 'Gain' and values.get('scale', 'dB') != 'dB':
            yield f'filter {name}: the gain must be in dB'
    if shape in ('Lowshelf', 'Highshelf'):
        q = values.get('q')
        if not _number(q) or not 0 < q <= MAX_SHELF_Q:
            yield f'filter {name}: shelf Q {q} is not above 0 and at most {MAX_SHELF_Q}'
    if kind == 'Delay':
        delay, unit = values.get('delay'), DELAY_UNIT_MS.get(values.get('unit', 'ms'))
        if not _number(delay) or unit is None or not 0 <= delay * unit <= MAX_DELAY_MS:
            yield f"filter {name}: delay {delay} {values.get('unit', 'ms')} is not within 0 to {MAX_DELAY_MS:g} ms"
    if kind == 'Limiter':
        clip, (low, high) = values.get('clip_limit'), LIMITER_RANGE_DBFS
        if not _number(clip) or not low <= clip <= high:
            yield f'filter {name}: clip_limit {clip} is not within {low} to {high} dBFS'


def check_invariants(config, entry):
    """The failures of the safety invariants, as a list of texts. Independent of the linter's own rules."""
    try:
        return list(_invariant_failures(config, entry))
    except (AttributeError, IndexError, KeyError, TypeError) as error:
        return [f'the configuration does not have the structure of a blueprint ({type(error).__name__}: {error})']


def _invariant_failures(config, entry):
    for name, item in (config.get('filters') or {}).items():
        yield from _filter_failures(name, item)
    for name, mixer in (config.get('mixers') or {}).items():
        for row in mixer['mapping']:
            for source in row['sources']:
                gain = source.get('gain', 0)
                if not _number(gain) or gain > 0 or source.get('scale', 'dB') != 'dB':
                    yield f"mixer {name}, output {row['dest']}: a source gain is not a cut in dB"
    chains, lint = output_chains(config), entry['lint']
    if len(chains) != entry['outputs']:
        yield f"{len(chains)} playback channels, but the manifest declares {entry['outputs']}"
    delays = {}
    for index, chain in chains.items():
        kinds = [item['type'] for _, item in chain]
        if not kinds or kinds[-1] != 'Limiter' or kinds.count('Limiter') != 1:
            yield f'output {index}: needs exactly one limiter, as its last filter'
        delays[index] = sum(item['parameters']['delay'] * DELAY_UNIT_MS[item['parameters'].get('unit', 'ms')]
                            for _, item in chain if item['type'] == 'Delay')
        if delays[index] > MAX_DELAY_MS:
            yield f'output {index}: its delays add up to more than {MAX_DELAY_MS:g} ms'
    needed = [(index, 'tweeter', TWEETER_FLOOR_HZ) for index in lint.get('tweeter_channels', ())]
    needed += [(index, 'ported sub', subsonic_floor_hz(lint['port_tuning_hz']))
               for index in lint.get('ported_sub_channels', ())]
    for index, what, floor in needed:
        corner = highpass_hz(chains[index])
        if corner is None or corner < floor:
            yield f"output {index} ({what}): high-pass {corner or 'missing'}, needs at least {floor:g} Hz"


def validate(path):
    """The result for one blueprint file."""
    path = Path(path)
    entry = MANIFEST.get(path.name)
    if entry is None:
        raise BlueprintError(f'{path.name}: not in MANIFEST; declare its outputs there')
    config = load_blueprint(path)
    report = dsp_linter.lint_dsp_config(config, **entry['lint'])
    failures = check_invariants(config, entry)
    keys = ('channel', 'label', 'highpass_hz', 'delay_ms', 'peak_gain_db', 'limiter_ceiling_db')
    return {'blueprint': path.name, 'title': entry['title'], 'verdict': report['verdict'],
            'ok': report['verdict'] == 'pass' and not (report['violations'] or report['warnings'] or failures),
            'violations': report['violations'], 'warnings': report['warnings'], 'invariant_failures': failures,
            'lint_options': entry['lint'],
            'channels': [{key: channel.get(key) for key in keys} for channel in report['channels']]}


def select(name, directory=HERE):
    files = blueprint_files(directory)
    if name is None:
        missing = sorted(set(MANIFEST) - {path.name for path in files})
        if missing:
            raise BlueprintError(f"missing: {', '.join(missing)}")
        return files
    found = [path for path in files if name in (path.name, path.stem)]
    if not found:
        raise BlueprintError(f"unknown blueprint {name!r}; choose from: {', '.join(path.stem for path in files)}")
    return found


def finding_text(finding):
    return finding if isinstance(finding, str) else str(finding.get('message') or finding)


def as_text(results):
    lines = []
    for result in results:
        lines.append(f"{'PASS' if result['ok'] else 'FAIL'}  {result['blueprint']}  ({len(result['channels'])} outputs, "
                     f"{len(result['violations'])} violations, {len(result['warnings'])} warnings, "
                     f"{len(result['invariant_failures'])} invariant failures)")
        for key, title in (('violations', 'violation'), ('warnings', 'warning'), ('invariant_failures', 'invariant')):
            lines += [f'      {title}: {finding_text(finding)}' for finding in result[key]]
    passed = sum(result['ok'] for result in results)
    lines.append(f"{'PASS' if passed == len(results) else 'FAIL'}: {passed} of {len(results)} blueprints")
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate the room blueprints. Read-only; plays and applies nothing.')
    parser.add_argument('--json', action='store_true', help='print a machine-readable result')
    parser.add_argument('--blueprint', metavar='NAME', help='check only this one: file name, with or without .yml')
    args = parser.parse_args(argv)
    try:
        results = [validate(path) for path in select(args.blueprint)]
    except BlueprintError as error:
        print(f'validate_blueprints.py: {error}', file=sys.stderr)
        return 2
    ok = all(result['ok'] for result in results)
    if args.json:
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'applied': False, 'ok': ok, 'count': len(results),
                          'blueprints': results}, indent=2))
    else:
        print(as_text(results))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
