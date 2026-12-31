#!/usr/bin/env python3
"""Garage Audio showcase: six example garages, judged by the real safety engines. Standard library only.

Every persona of sample_garages.json goes through garage_audio.agent_policy_engine, garage_audio.dsp_linter and a list of
explicit limit checks. The late-night persona gets its filters from garage_audio.equal_loudness_contour_engine.

It plays no sound, writes no file, opens no device and applies nothing. The output has no times in it, so the same
input always gives the same output.

Exit status: 0 if the persona is ready (with --all: if every persona behaves as its file expects), 1 if not, and 2 for
wrong arguments or a malformed persona file.
"""
import argparse
from decimal import Decimal
import json
import math
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio import dsp_linter as linter  # noqa: E402
from garage_audio import equal_loudness_contour_engine as loudness  # noqa: E402

SAMPLES = Path(__file__).resolve().with_name('sample_garages.json')
SCHEMA = 'garage-audio/demo-showcase-kit'
READY = 'DEMO_SAFE_AND_READY'
BLOCKED = 'DEMO_BLOCKED_BY_SAFETY_GUARDRAILS'
SAMPLE_RATE_HZ = 48000
SHELF_Q_MAX = 0.7071
SHELF_Q_TOLERANCE = 1e-5                    # sqrt(0.5) is 0.70710678
LINT_OPTIONS = ('speaker_mode', 'tweeter_channels', 'ported_sub_channels', 'port_tuning_hz')
NOTE = 'Simulation only: no sound was played, no file was written and nothing was applied.'


class DemoError(ValueError):
    """A persona file or an argument that cannot be used."""


# ---- persona files -------------------------------------------------------------------------------
def _need(condition, message):
    if not condition:
        raise DemoError(message)


def _is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _check_persona(item, where):
    _need(isinstance(item, dict), f'{where}: must be an object')
    for key in ('name', 'title', 'problem'):
        _need(isinstance(item.get(key), str) and item[key].strip(), f'{where}.{key}: must be a text')
    where = item['name']
    _need(_is_number(item.get('playback_duration_min')), f'{where}.playback_duration_min: must be a number')
    delays = item.get('delays_ms')
    _need(isinstance(delays, dict) and all(map(_is_number, delays.values())), f'{where}.delays_ms: must map to numbers')
    _need(item.get('shelf_q') is None or _is_number(item['shelf_q']), f'{where}.shelf_q: must be a number or null')
    plan = item.get('policy')
    _need(isinstance(plan, dict) and isinstance(plan.get('initial_state'), dict) and isinstance(plan.get('actions'), list),
          f'{where}.policy: needs initial_state and actions')
    dsp = item.get('dsp')
    _need(isinstance(dsp, dict), f'{where}.dsp: must be an object')
    lint = dsp.get('lint')
    _need(isinstance(lint, dict) and set(lint) <= set(LINT_OPTIONS),
          f"{where}.dsp.lint: must be an object with only {', '.join(LINT_OPTIONS)}")
    if 'low_volume_2003_preset' in dsp:
        _need(set(dsp) == {'low_volume_2003_preset', 'lint'}, f'{where}.dsp: a preset brings its own filters and pipeline')
    else:
        for key in ('capture_channels', 'playback_channels'):
            _need(type(dsp.get(key)) is int, f'{where}.dsp.{key}: must be a whole number')
        filters = dsp.get('filters')
        _need(isinstance(filters, dict) and all(
            isinstance(entry, dict) and isinstance(entry.get('parameters'), dict) for entry in filters.values()),
            f'{where}.dsp.filters: must map names to filters with parameters')
        _need(isinstance(dsp.get('pipeline'), list), f'{where}.dsp.pipeline: must be a list')
        _need(isinstance(dsp.get('mixers', {}), dict), f'{where}.dsp.mixers: must be an object')
    _need(isinstance(item.get('probe_hz', []), list), f'{where}.probe_hz: must be a list')
    expected = item.get('expected')
    _need(isinstance(expected, dict) and expected.get('status') in (READY, BLOCKED)
          and isinstance(expected.get('violation_codes'), list),
          f'{where}.expected: needs a status ({READY} or {BLOCKED}) and violation_codes')


def _refuse_constant(text):
    raise ValueError(f'{text} is not a number')


def load_personas(path=SAMPLES):
    """{name: persona} in the order of the file."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'), parse_constant=_refuse_constant)
    except OSError as error:
        raise DemoError(f'cannot read the persona file ({type(error).__name__})') from None
    except (ValueError, RecursionError) as error:
        raise DemoError(f'the persona file is not valid JSON ({error})') from None
    _need(isinstance(data, dict) and data.get('schema') == SCHEMA and data.get('schema_version') == 1,
          f'the persona file needs "schema": "{SCHEMA}" and "schema_version": 1')
    items = data.get('personas')
    _need(isinstance(items, list) and items, 'personas: must be a list that is not empty')
    found = {}
    for index, item in enumerate(items):
        _check_persona(item, f'personas[{index}]')
        _need(item['name'] not in found, f"personas[{index}].name: {item['name']} is there twice")
        found[item['name']] = item
    return found


# ---- CamillaDSP configuration --------------------------------------------------------------------
def build_config(persona):
    """(CamillaDSP configuration, report of the loudness engine or None)."""
    dsp, report = persona['dsp'], None
    if 'low_volume_2003_preset' in dsp:
        report = loudness.low_volume_compensation_2003(preset=dsp['low_volume_2003_preset'])
        made = report['camilladsp_config']
        rate = made['devices']['samplerate']
        inputs, outputs = (made['devices'][side]['channels'] for side in ('capture', 'playback'))
    else:
        made, rate = dsp, SAMPLE_RATE_HZ
        inputs, outputs = dsp['capture_channels'], dsp['playback_channels']
    config = {'devices': {
        'samplerate': rate, 'chunksize': 1024, 'volume_limit': 0.0,
        'capture': {'type': 'Alsa', 'channels': inputs, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32LE'},
        'playback': {'type': 'Alsa', 'channels': outputs, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32LE'}},
        'filters': made['filters']}
    if made.get('mixers'):
        config['mixers'] = made['mixers']
    config['pipeline'] = made['pipeline']
    return config, report


def _scalar(value):
    if value is None:
        return 'null'
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # never with an exponent, which YAML 1.1 can read as a text
        text = format(Decimal(repr(value)), 'f')
        return text if '.' in text else text + '.0'
    if type(value) is int:
        return str(value)
    if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', value) and value.lower() not in (
            'true', 'false', 'null', 'yes', 'no', 'on', 'off', 'y', 'n'):
        return value
    return json.dumps(value)


def _yaml_lines(value, indent):
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            nested = isinstance(item, dict) and item or isinstance(item, list) and any(
                isinstance(entry, (dict, list)) for entry in item)
            if nested:
                lines += [f'{pad}{_scalar(key)}:', *_yaml_lines(item, indent + 2)]
            else:
                lines.append(f'{pad}{_scalar(key)}: {_inline(item)}')
    else:
        for item in value:
            if isinstance(item, dict) and item:
                first, *rest = _yaml_lines(item, indent + 2)
                lines += [f'{pad}- {first.lstrip()}', *rest]
            else:
                lines.append(f'{pad}- {_inline(item)}')
    return lines


def _inline(value):
    if isinstance(value, dict):
        return '{' + ', '.join(f'{_scalar(key)}: {_inline(item)}' for key, item in value.items()) + '}'
    if isinstance(value, list):
        return '[' + ', '.join(map(_inline, value)) + ']'
    return _scalar(value)


def to_yaml(config):
    """Block mappings, inline lists of scalars, and the same text for the same configuration."""
    return '\n'.join(_yaml_lines(config, 0)) + '\n'


# ---- checks --------------------------------------------------------------------------------------
def _policy_bands(filters):
    """The biquads of the loudness engine as bands of a set_eq_bands action."""
    return [{'kind': item['parameters']['type'].lower(), 'freq_hz': item['parameters']['freq'],
             'gain_db': item['parameters']['gain'], 'q': item['parameters']['q']}
            for item in filters.values() if item['type'] == 'Biquad']


def _requested_crossover(initial, actions):
    """What the actions ask for, also if the policy blocks them."""
    found = policy.normalize_state(initial)['crossover']
    for action in actions:
        if action['type'] in ('set_crossover', 'switch_scene'):
            found.update({key: value for key, value in action.items() if key in found})
    return found


def _gain_db(entry):
    """The gain of a filter or a mixer source in dB, or None if there is none."""
    value = entry.get('gain')
    if not _is_number(value):
        return None
    if entry.get('scale') == 'linear':
        return 20 * math.log10(abs(value)) if value else None
    return float(value)


def _mixer_sources(config):
    for mixer in config.get('mixers', {}).values():
        for row in (mixer.get('mapping') if isinstance(mixer, dict) else None) or ():
            for source in (row.get('sources') if isinstance(row, dict) else None) or ():
                if isinstance(source, dict):
                    yield source


def _limit_checks(persona, config, actions, lint):
    """The explicit limits. A value that should be there and is not fails its check."""
    checks, channels = [], lint['channels']
    options = persona['dsp']['lint']
    crossover = _requested_crossover(persona['policy']['initial_state'], actions)
    parameters = [item['parameters'] for item in config['filters'].values()]
    bands = [band for action in actions if action['type'] == 'set_eq_bands' for band in action['bands']]

    def add(name, code, good, message):
        checks.append({'name': name, 'status': 'pass' if good else 'fail', 'code': None if good else code,
                       'message': message})

    def skip(name, message):
        checks.append({'name': name, 'status': 'skipped', 'code': None, 'message': message})

    gains = [_gain_db(item) for item in [*parameters, *_mixer_sources(config)]]
    gains = [gain for gain in gains if gain is not None] + [band['gain_db'] for band in bands]
    peak = max((channel['peak_gain_db'] for channel in channels), default=math.inf)
    highest = max(gains, default=0.0)
    add('cut_only', 'POSITIVE_GAIN', highest <= policy.MAX_GAIN_DB and peak <= linter.GAIN_TOLERANCE_DB,
        f'highest single gain {highest:+.2f} dB, highest output peak {peak:+.2f} dB (limit 0 dB)')

    shelves = [item.get('q') for item in parameters if item.get('type') in ('Highshelf', 'Lowshelf')]
    shelves += [item.get(key) for item in parameters for key in ('qls', 'qhs')]
    shelves += [band.get('q') for band in bands
                if str(band.get('kind', '')).lower().replace('_', '') in ('highshelf', 'lowshelf')]
    shelves = [q for q in [*shelves, persona.get('shelf_q')] if _is_number(q)]
    if shelves:
        add('shelf_q', 'SHELF_Q_TOO_HIGH', max(shelves) <= SHELF_Q_MAX + SHELF_Q_TOLERANCE,
            f'highest shelf Q {max(shelves):g} (limit {SHELF_Q_MAX:g})')
    else:
        skip('shelf_q', 'no shelf filter')

    low, high = policy.DELAY_MS
    delays = [*persona['delays_ms'].values(), *(channel['delay_ms'] for channel in channels)]
    add('delay', 'DELAY_RANGE', bool(channels) and all(low <= value <= high for value in delays),
        f'longest delay {max(delays, default=0):g} ms (limit {low:g} to {high:g} ms)')

    minutes = [persona['playback_duration_min'],
               *(action['duration_min'] for action in actions if 'duration_min' in action)]
    add('play_cap', 'PLAY_CAP', all(0 < value <= policy.PLAY_CAP_MIN for value in minutes),
        f'playback {max(minutes):g} min (limit {policy.PLAY_CAP_MIN:g} min)')

    low, high = policy.LIMITER_DBFS
    ceilings = [channel['limiter_ceiling_db'] for channel in channels]
    known = [value for value in ceilings if value is not None]
    add('limiter', 'LIMITER_RANGE', bool(ceilings) and all(value is not None and low <= value <= high for value in ceilings),
        (f'{len(known)} of {len(ceilings)} outputs limited, ceilings {min(known):g} to {max(known):g} dBFS'
         if known else 'no output has a verified limiter') + f' (limit {low:g} to {high:g} dBFS)')

    def highpasses(role):
        return [channel['highpass_hz'] for channel in channels if channel['role'] == role]

    def highpass_text(corners):
        return ', '.join('none' if corner is None else f'{corner:g} Hz' for corner in corners) or 'none'

    if options.get('speaker_mode') == 'biamp' or options.get('tweeter_channels') or crossover['biamp_enabled']:
        corners, floor = highpasses('tweeter'), policy.TWEETER_HIGHPASS_MIN_HZ
        add('tweeter_highpass', 'TWEETER_HIGHPASS_UNSAFE',
            bool(corners) and all(corner is not None and corner >= floor for corner in corners),
            f'tweeter high-pass {highpass_text(corners)} (floor {floor:g} Hz)')
    else:
        skip('tweeter_highpass', 'no bi-amped tweeter')

    if options.get('ported_sub_channels') or crossover['sub_enclosure'] == 'ported':
        tunings = [value for value in (options.get('port_tuning_hz'), crossover['port_tune_hz'])
                   if _is_number(value) and value > 0]
        corners = highpasses('ported_sub')
        floor = policy.subsonic_floor_hz(max(tunings)) if tunings else None
        add('subsonic_highpass', 'SUBSONIC_HIGHPASS_UNSAFE',
            floor is not None and bool(corners) and all(corner is not None and corner >= floor for corner in corners),
            f'subsonic high-pass {highpass_text(corners)} '
            + (f'(floor {floor:g} Hz for a {max(tunings):g} Hz port)' if tunings else '(port tuning unknown)'))
    else:
        skip('subsonic_highpass', 'no ported subwoofer')
    return checks


def _response(config, frequencies):
    """The computed level of every output at the frequencies of the persona."""
    if not frequencies:
        return None
    try:
        found = linter.analyze_chain_response(config, frequencies_hz=frequencies)
    except linter.DspLinterError as error:
        if error.code == 'invalid_config':  # the linter already failed it
            return None
        raise
    return {'frequencies_hz': found['frequencies_hz'], 'outputs': [
        {'channel': item['channel'], 'label': item['label'],
         'magnitude_db': [round(value, 2) + 0.0 for value in item['magnitude_db']]}  # no -0.0
        for item in found['channels']]}


def _loudness_summary(report):
    values = report['inputs']
    return {'standard': report['standard'], 'preset': report['preset'],
            'listening_spl_db': values['listening_spl_db'], 'reference_spl_db': values['reference_spl_db'],
            'deepest_cut_db': round(min(point['filters_db'] for point in report['curve']), 2),
            'deepest_target_cut_db': round(report['deepest_target_cut_db'], 2),
            'perceived_bass_restoration_db': round(report['perceived_bass_restoration_db'], 2),
            'net_spl_reduction_db': round(report['net_spl_reduction_db'], 2),
            'residual_rms_db': round(report['residual_rms_db'], 2), 'flags': report['flags']}


def _evaluate(persona):
    config, engine = build_config(persona)
    actions = list(persona['policy']['actions'])
    if engine:                              # the policy judges the filters that the engine really made
        actions.append({'type': 'set_eq_bands', 'channel': 'mains', 'bands': _policy_bands(config['filters'])})
    batch = policy.simulate_action_batch(persona['policy']['initial_state'], actions,
                                         clamp_safe=persona['policy'].get('clamp_safe', False))
    lint = linter.lint_dsp_config(config, **persona['dsp']['lint'])
    checks = _limit_checks(persona, config, batch['effective_actions'] or actions, lint)

    codes = [item['code'] for item in batch['violations']]
    codes += ['LINT_' + item['name'].upper() + ('_WARNING' if item['status'] == 'warn' else '')
              for item in lint['checks'] if item['status'] in ('fail', 'warn')]
    codes += [item['code'] for item in checks if item['code']]
    codes = list(dict.fromkeys(codes))
    ready = batch['ok'] and lint['verdict'] == 'pass' and not codes
    status, expected = READY if ready else BLOCKED, persona['expected']
    return {
        'name': persona['name'], 'title': persona['title'], 'problem': persona['problem'], 'status': status,
        'ready': ready, 'violation_codes': codes,
        'as_expected': status == expected['status'] and sorted(codes) == sorted(expected['violation_codes']),
        'policy': {'verdict': batch['verdict'], 'actions': len(actions), 'clamps': batch['clamps'],
                   'violations': [{key: item[key] for key in ('step', 'code', 'field', 'requested', 'limit', 'message')}
                                  for item in batch['violations']]},
        'lint': {'verdict': lint['verdict'], 'violations': lint['violations'], 'warnings': lint['warnings']},
        'checks': checks, 'loudness': _loudness_summary(engine) if engine else None,
        'response': _response(config, persona.get('probe_hz')), 'applied': False, 'live_sound_changed': False}, config


def evaluate_persona(persona):
    """(report, CamillaDSP configuration) of one persona. Malformed input raises DemoError."""
    try:
        return _evaluate(persona)
    except (policy.AgentPolicyError, linter.DspLinterError, loudness.EqualLoudnessContourError) as error:
        raise DemoError(f"{persona['name']}: {error}") from None


# ---- output --------------------------------------------------------------------------------------
def _count(items, word):
    return f"{len(items)} {word}{'' if len(items) == 1 else 's'}"


def persona_text(report):
    marks = {'pass': 'PASS', 'fail': 'FAIL', 'skipped': 'SKIP'}
    batch, lint = report['policy'], report['lint']

    def line(mark, name, text):
        return f'  [{mark}] {name:<20} {text}'

    lines = [f"Persona: {report['name']}", f"  {report['title']}", f"  Problem: {report['problem']}", '', 'Live checks',
             line('FAIL' if batch['violations'] else 'PASS', 'agent_policy_engine',
                  f"{batch['verdict']}, {batch['actions']} actions, {_count(batch['violations'], 'violation')}"),
             line('PASS' if lint['verdict'] == 'pass' else 'FAIL', 'dsp_linter',
                  f"{lint['verdict']}, {_count(lint['violations'], 'violation')}, {_count(lint['warnings'], 'warning')}")]
    lines += [line(marks[item['status']], item['name'], item['message']) for item in report['checks']]
    if report['loudness']:
        found = report['loudness']
        lines += ['', f"Low-volume compensation, {found['standard']}",
                  f"  Listening at {found['listening_spl_db']:g} dB SPL, mixed for {found['reference_spl_db']:g} dB SPL",
                  f"  Deepest cut {found['deepest_cut_db']:.2f} dB, perceived bass restoration "
                  f"{found['perceived_bass_restoration_db']:+.2f} dB relative to the midrange",
                  f"  Midrange reduction {found['net_spl_reduction_db']:.2f} dB, fit error {found['residual_rms_db']:.2f} dB RMS",
                  f"  Flags: {', '.join(found['flags'])}"]
    if report['response']:
        found = report['response']
        lines += ['', 'Computed response in dB, before the limiter',
                  f"  {'Hz':<10}" + ''.join(f'{freq:>9g}' for freq in found['frequencies_hz'])]
        lines += [f"  {item['label'] or 'output ' + str(item['channel']):<10}"
                  + ''.join(f'{value:>9.2f}' for value in item['magnitude_db']) for item in found['outputs']]
    reasons = [f"{item['code']}: {item['message']}" for item in batch['violations']]
    reasons += [f'dsp_linter: {text}' for text in [*lint['violations'], *lint['warnings']]]
    if reasons:
        lines += ['', 'Why it is blocked', *(f'  - {text}' for text in reasons)]
    lines += ['', f"Status: {report['status']}"]
    if report['violation_codes']:
        lines.append(f"Codes:  {', '.join(report['violation_codes'])}")
    return '\n'.join([*lines, NOTE])


def summary(reports):
    return {'schema_version': 1, 'ok': all(item['as_expected'] for item in reports), 'total': len(reports),
            'ready': sum(item['ready'] for item in reports), 'blocked': sum(not item['ready'] for item in reports),
            'unexpected': [item['name'] for item in reports if not item['as_expected']], 'personas': reports}


def summary_text(found):
    lines = ['Garage Audio showcase: real engines, example garages, no hardware.', '']
    for number, item in enumerate(found['personas'], 1):
        lint = item['lint']
        lines += [f"[{number}/{found['total']}] {item['name']}", f"      {item['title']}",
                  f"      policy {item['policy']['verdict']} | linter {lint['verdict']}, "
                  f"{_count(lint['violations'], 'violation')}, {_count(lint['warnings'], 'warning')} | "
                  f"limits {sum(check['status'] == 'pass' for check in item['checks'])} passed, "
                  f"{sum(check['status'] == 'fail' for check in item['checks'])} failed",
                  f"      {item['status']}"]
        if item['violation_codes']:
            lines.append(f"      codes: {', '.join(item['violation_codes'])}")
        if not item['as_expected']:
            lines.append('      UNEXPECTED: the persona file expects something else')
        lines.append('')
    return '\n'.join([*lines, f"{found['ready']} ready, {found['blocked']} blocked, {len(found['unexpected'])} unexpected",
                      f"RESULT: {'PASS' if found['ok'] else 'FAIL'}", NOTE])


def _parser():
    parser = argparse.ArgumentParser(prog='garage_tour.py', description=__doc__.split('\n\n')[0],
                                     epilog='Exit status: 0 ready or as expected, 1 blocked or unexpected, 2 wrong arguments or file.')
    what = parser.add_mutually_exclusive_group()
    what.add_argument('--list', action='store_true', help='names and titles of the personas')
    what.add_argument('--persona', metavar='NAME', help='judge one persona in detail')
    what.add_argument('--all', action='store_true', help='judge every persona and compare with what its file expects')
    parser.add_argument('--input', metavar='JSON_FILE', help='personas from another file; alone, it means --all')
    parser.add_argument('--json', action='store_true', help='JSON instead of text')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='with --persona: only the CamillaDSP YAML, and nothing for a blocked persona')
    return parser


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    if not (args.list or args.all or args.persona is not None or args.input is not None):
        parser.error('give --list, --persona NAME, --all or --input JSON_FILE')
    if args.emit_yaml and (args.persona is None or args.json):
        parser.error('--emit-yaml needs --persona and does not go with --json')
    try:
        personas = load_personas(SAMPLES if args.input is None else args.input)
        if args.list:
            names = [{'name': name, 'title': item['title']} for name, item in personas.items()]
            width = max(map(len, personas))
            print(json.dumps(names, indent=2) if args.json
                  else '\n'.join(f"{item['name']:<{width}}  {item['title']}" for item in names))
            return 0
        if args.persona is None:
            found = summary([evaluate_persona(item)[0] for item in personas.values()])
            print(json.dumps(found, indent=2, allow_nan=False) if args.json else summary_text(found))
            return 0 if found['ok'] else 1
        if args.persona not in personas:
            raise DemoError(f"unknown persona {args.persona!r}; --list shows them")
        report, config = evaluate_persona(personas[args.persona])
    except DemoError as error:
        print(f'garage_tour.py: error: {error}', file=sys.stderr)
        return 2
    if not args.emit_yaml:
        print(json.dumps(report, indent=2, allow_nan=False) if args.json else persona_text(report))
    elif report['ready']:
        sys.stdout.write(to_yaml(config))
    else:
        print(f"No YAML for {report['name']}: {report['status']} ({', '.join(report['violation_codes'])})", file=sys.stderr)
    return 0 if report['ready'] else 1


if __name__ == '__main__':
    sys.exit(main())
