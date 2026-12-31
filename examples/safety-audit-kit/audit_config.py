#!/usr/bin/env python3
"""Safety-Invariant Audit Kit: does a speaker setup keep all 10 safety invariants?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied.

  python3 examples/safety-audit-kit/audit_config.py --list
  python3 examples/safety-audit-kit/audit_config.py --config workshop_2_1_ported_30hz_safe [--json | --emit-yaml]
  python3 examples/safety-audit-kit/audit_config.py --all
  python3 examples/safety-audit-kit/audit_config.py --input my_configs.json [--json]

Three layers judge every bundle: garage_audio.agent_policy_engine the stated values and tones, garage_audio.dsp_linter
the CamillaDSP configuration built from them, and this script the bounds once more, with the shelf Q and the place of the
limiter, which the policy engine does not check. The bounds are always the strictest of the three.

A bundle has a name, a layout (stereo, 2.1 or biamp) and a state of the agent policy engine, which can be partial: what is
left out comes from its safe defaults, so state everything you want to have audited. Optional: title, description, tones,
expected_status and expected_codes.

Exit status: 0 passed (with --all: every bundle has its expected outcome), 1 failed, 2 unusable input or arguments.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True              # read-only: no __pycache__ either
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from garage_audio import agent_policy_engine as policy  # noqa: E402
from garage_audio import dsp_linter  # noqa: E402

SAMPLES = Path(__file__).resolve().with_name('sample_configs.json')
PASSED, FAILED = 'AUDIT_PASSED_ALL_INVARIANTS', 'AUDIT_FAILED_SAFETY_VIOLATIONS'

INVARIANTS = {
    1: 'Limiter on every output, last, -12.0 to -0.1 dBFS',
    2: 'Cut-only: every gain at most 0.0 dB',
    3: 'Shelf Q at most 0.7071',
    4: 'Bi-amp tweeter high-pass at 800 Hz or above',
    5: 'Alignment delay 0.0 to 20.0 ms',
    6: 'Ported sub: subsonic high-pass at max(18.0, 0.75 x Fb) Hz or above',
    7: 'Measurement sweep at most -12.0 dBFS',
    8: 'Identify tone at most -20.0 dBFS',
    9: 'Playback and play cap above 0 and at most 240 min',
    10: 'Restart=no',
}
CODES = {
    'LIMITER_RANGE': 1, 'LIMITER_DISABLED': 1, 'LIMITER_MISSING': 1, 'LIMITER_NOT_LAST': 1, 'POSITIVE_GAIN': 2,
    'SHELF_Q_TOO_HIGH': 3, 'TWEETER_HIGHPASS_UNSAFE': 4, 'DELAY_RANGE': 5, 'SUBSONIC_HIGHPASS_UNSAFE': 6,
    'SWEEP_TOO_LOUD': 7, 'IDENTIFY_TOO_LOUD': 8, 'PLAY_CAP': 9, 'RESTART_POLICY': 10}

# The bounds, stated here again on purpose: if a constant of the engine is ever loosened, the kit still fails.
LIMITER_DBFS, TWEETER_MIN_HZ, DELAY_MS = (-12.0, -0.1), 800.0, (0.0, 20.0)
SUBSONIC_MIN_HZ, SUBSONIC_RATIO = 18.0, 0.75
SWEEP_MAX_DBFS, IDENTIFY_MAX_DBFS, PLAY_CAP_MIN = -12.0, -20.0, 240.0
SHELF_Q_MAX = math.sqrt(0.5)                # 0.7071 when rounded; the default Q of the engine is exactly this

SAMPLE_RATE_HZ = 48000
LAYOUTS = {'stereo': ('mains_l', 'mains_r'), '2.1': ('mains_l', 'mains_r', 'sub'),
           'biamp': ('tweeter_l', 'tweeter_r', 'woofer_l', 'woofer_r')}
TWEETERS = ['tweeter_l', 'tweeter_r']
MONO_SUM_DB = -6.03                         # left + right in one sub: two equal signals add up to +6.02 dB
MAX_INPUT_BYTES, MAX_CONFIGS, MAX_TONES = 1024 * 1024, 256, 64
FIELDS = ('name', 'title', 'description', 'layout', 'state', 'tones', 'expected_status', 'expected_codes')

KIT, ENGINE, LINTER = 'audit_kit', 'agent_policy_engine', 'dsp_linter'


class AuditError(ValueError):
    """Input that cannot be audited. It is never a pass."""


# ---- input ---------------------------------------------------------------------------------------
def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:
            raise AuditError(f'duplicate JSON key {ascii(key)}')
        found[key] = value
    return found


def _constant(name):
    raise AuditError(f'{name} is not a number')


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise AuditError('a number is too large')
    return value


def read_bundles(path):
    """The checked bundles of a JSON file: one bundle, a list of them, or {"configs": [...]}."""
    path = Path(path)
    try:
        if not path.is_file():
            raise AuditError(f'{path}: is not a readable file')
        with path.open('rb') as file:
            data = file.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise AuditError(f'{path}: is larger than 1 MiB')
        value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_constant,
                           parse_float=_finite)
    except AuditError:
        raise
    except OSError as error:
        raise AuditError(f'{path}: {error.strerror or "cannot be read"}') from None
    except (ValueError, RecursionError) as error:
        raise AuditError(f'{path}: is not valid JSON ({type(error).__name__})') from None
    if isinstance(value, dict) and 'configs' in value:
        extra = sorted(set(value) - {'configs', 'description'})
        if extra:
            raise AuditError(f'unknown field {ascii(extra[0])} next to configs')
        value = value['configs']
    bundles = value if isinstance(value, list) else [value]
    if not 1 <= len(bundles) <= MAX_CONFIGS:
        raise AuditError(f'configs: must be 1 to {MAX_CONFIGS} bundles')
    for index, bundle in enumerate(bundles):
        check_bundle(bundle, f'configs[{index}]')
    names = [bundle['name'] for bundle in bundles]
    for name in names:
        if names.count(name) > 1:
            raise AuditError(f'configs: the name {name} is used twice')
    return bundles


def check_bundle(bundle, at='bundle'):
    """Raise AuditError unless the fields of a bundle are usable. The state and the levels are read by the engine."""
    if not isinstance(bundle, dict):
        raise AuditError(f'{at}: must be an object')
    for key in bundle:
        if key not in FIELDS:
            raise AuditError(f'{at}: unknown field {ascii(key)}')
    for key in ('name', 'layout', 'state'):
        if key not in bundle:
            raise AuditError(f'{at}.{key}: is required')
    if not isinstance(bundle['name'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}', bundle['name']):
        raise AuditError(f'{at}.name: must be 1 to 100 letters, digits, dots, _ or -')
    for key in ('title', 'description'):
        text = bundle.get(key, '')
        if not isinstance(text, str) or len(text) > 1000 or text and not text.isprintable():
            raise AuditError(f'{at}.{key}: must be printable text of at most 1000 characters')
    if not isinstance(bundle['layout'], str) or bundle['layout'] not in LAYOUTS:
        raise AuditError(f"{at}.layout: must be one of {', '.join(LAYOUTS)}")
    if not isinstance(bundle['state'], dict):
        raise AuditError(f'{at}.state: must be an object')
    tones = bundle.get('tones', [])
    if not isinstance(tones, list) or len(tones) > MAX_TONES:
        raise AuditError(f'{at}.tones: must be a list of at most {MAX_TONES} tones')
    for index, tone in enumerate(tones):
        if not isinstance(tone, dict) or set(tone) != {'type', 'channel', 'level_dbfs'} \
                or tone['type'] not in ('run_sweep', 'run_identify'):
            raise AuditError(f'{at}.tones[{index}]: must have type (run_sweep or run_identify), channel and level_dbfs')
    if bundle.get('expected_status', PASSED) not in (PASSED, FAILED):
        raise AuditError(f'{at}.expected_status: must be {PASSED} or {FAILED}')
    codes = bundle.get('expected_codes', [])
    if not isinstance(codes, list) or any(not isinstance(code, str) or code not in CODES for code in codes):
        raise AuditError(f'{at}.expected_codes: must be a list of invariant codes')


def read_state(bundle):
    """The complete state of a bundle, checked against its layout."""
    layout, crossover = bundle['layout'], bundle['state'].get('crossover', {})
    try:
        state = policy.normalize_state(bundle['state'])
    except policy.AgentPolicyError as error:
        raise AuditError(str(error)) from None
    if 'biamp_enabled' in crossover and crossover['biamp_enabled'] != (layout == 'biamp'):
        raise AuditError(f'state.crossover.biamp_enabled: does not fit the layout {layout}')
    state['crossover']['biamp_enabled'] = layout == 'biamp'
    if state['crossover']['sub_enclosure'] == 'ported' and layout != '2.1':
        raise AuditError(f'state.crossover.sub_enclosure: the layout {layout} has no subwoofer')
    # Dropping a filter silently would make the audited configuration differ from the stated one.
    shared = LAYOUTS[layout] + ('mains',)
    for channel, bands in state['eq_bands'].items():
        if bands and channel not in shared:
            raise AuditError(f'state.eq_bands.{channel}: the layout {layout} has no such output')
    return state


# ---- CamillaDSP configuration --------------------------------------------------------------------
def _biquad(kind, freq, q, gain):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}


def _combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def build_camilladsp(state, layout, stated_limiters=()):
    """A CamillaDSP configuration for a complete state, with unsafe values left as they are for the linter to see.

    The bands of ``mains`` go to every output except the sub. A zone gain becomes a trim if the zone has the name of an
    output. A disabled limiter or high-pass is left out. ``stated_limiters`` says whether a ceiling of ``mains`` was
    stated: then the lower one of ``mains`` and the output counts.
    """
    outputs, crossover, filters, pipeline = LAYOUTS[layout], state['crossover'], {}, []
    mapping = []
    for index, name in enumerate(outputs):
        sources = [(0, MONO_SUM_DB), (1, MONO_SUM_DB)] if name == 'sub' else [(int(name.endswith('_r')), 0.0)]
        mapping.append({'dest': index, 'sources': [{'channel': channel, 'gain': gain, 'inverted': False}
                                                   for channel, gain in sources]})
    pipeline.append({'type': 'Mixer', 'name': 'to_outputs'})

    for index, name in enumerate(outputs):
        chain = []

        def add(label, spec):
            if any(isinstance(value, float) and label.startswith(('hp', 'lp', 'eq')) and key == 'freq'
                   and value >= SAMPLE_RATE_HZ / 2 for key, value in spec['parameters'].items()):
                raise AuditError(f'{name}: a filter must be below {SAMPLE_RATE_HZ // 2} Hz')
            filters[f'{name}_{label}'] = spec
            chain.append(f'{name}_{label}')

        def crossover_filter(label, kind, key, order=4, enabled=True):
            corner = crossover[key]
            if enabled and corner is not None and corner > 0:
                add(label, _combo(kind, corner, order))

        guarded = crossover['tweeter_highpass_enabled']
        if name in TWEETERS:                # the protection comes first
            crossover_filter('hp', 'LinkwitzRileyHighpass', 'tweeter_highpass_hz', enabled=guarded)
        elif name == 'sub':
            crossover_filter('hp_subsonic', 'ButterworthHighpass', 'subsonic_highpass_hz',
                             enabled=crossover['subsonic_highpass_enabled'])
            crossover_filter('lp', 'LinkwitzRileyLowpass', 'sub_lowpass_hz')
        else:
            crossover_filter('hp', 'LinkwitzRileyHighpass', 'mains_highpass_hz')
            if layout == 'biamp':
                crossover_filter('lp', 'LinkwitzRileyLowpass', 'tweeter_highpass_hz', enabled=guarded)
        bands = ([] if name == 'sub' else state['eq_bands']['mains']) + state['eq_bands'][name]
        for number, band in enumerate(bands, 1):
            add(f'eq{number}', _biquad(band['kind'].capitalize(), band['freq_hz'], band['q'], band['gain_db']))
        trim, invert = state['zone_gains_db'].get(name, 0.0), name == 'sub' and state['sub_invert']
        if trim or invert:
            add('trim', {'type': 'Gain', 'parameters': {'gain': trim, 'inverted': invert, 'mute': False}})
        delay = state['sub_delay_ms' if name == 'sub' else 'mains_delay_ms']
        if delay:
            add('delay', {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms', 'subsample': False}})
        own, common = state['limiters'][name], state['limiters']['mains']
        both = name != 'sub'
        if own['enabled'] and (common['enabled'] or not both):
            ceiling = own['ceiling_dbfs']
            if both and 'mains' in stated_limiters:
                ceiling = min(ceiling, common['ceiling_dbfs'])
            add('limiter', {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': True}})
        if chain:
            pipeline.append({'type': 'Filter', 'channels': [index], 'names': chain})

    def device(name, channels):
        return {'type': 'Alsa', 'channels': channels, 'device': name, 'format': 'S32_LE'}

    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                        'capture': device('hw:CAPTURE_PLACEHOLDER', 2),
                        'playback': device('hw:PLAYBACK_PLACEHOLDER', len(outputs))},
            'mixers': {'to_outputs': {'channels': {'in': 2, 'out': len(outputs)}, 'mapping': mapping,
                                      'labels': list(outputs)}},
            'filters': filters, 'pipeline': pipeline}


def _yaml(value, indent=0):
    """Block YAML of nested dicts and lists as lines. Every text value is quoted."""
    pad, lines = '  ' * indent, []
    for key, item in (value.items() if isinstance(value, dict) else ((None, item) for item in value)):
        lead = f'{pad}- ' if key is None else f'{pad}{key}:'
        if isinstance(item, (dict, list)) and item:
            inner = _yaml(item, indent + 1)
            if key is None:
                lines.append(lead + inner[0].lstrip())
                lines += inner[1:]
            else:
                lines += [lead, *inner]
        else:
            text = json.dumps(item)         # also {} and []
            if isinstance(item, float) and 'e' in text:
                text = f'{item:.12f}'
            lines.append(f'{lead}{text}' if key is None else f'{lead} {text}')
    return lines


def to_yaml(config):
    return '\n'.join(_yaml(config)) + '\n'


# ---- checks --------------------------------------------------------------------------------------
class _Violations:
    """Violations by code and field, with every layer that found them."""

    def __init__(self):
        self.items = {}

    def add(self, layer, code, field, requested, limit, message):
        item = self.items.setdefault((code, field), {
            'code': code, 'invariant': CODES[code], 'field': field, 'requested': requested, 'limit': limit,
            'found_by': [], 'message': message})
        if layer not in item['found_by']:
            item['found_by'].append(layer)

    def codes(self):
        return {code for code, _ in self.items}

    def seen_by(self, layer, code):
        """Credit a layer that names an output, not a field, for everything already found with this code."""
        for item in self.items.values():
            if item['code'] == code and layer not in item['found_by']:
                item['found_by'].append(layer)

    def sorted(self):
        return sorted(self.items.values(), key=lambda item: (item['invariant'], item['code'], item['field']))


def check_state(state, found):
    """The bounds of the kit itself on a complete state."""
    def add(code, field, value, limit):
        found.add(KIT, code, field, value, limit, f'{field} is {json.dumps(value)}; it must be {limit}.')

    for channel, limiter in state['limiters'].items():
        if not limiter['enabled']:
            add('LIMITER_DISABLED', f'limiters.{channel}.enabled', False, 'enabled')
        if not LIMITER_DBFS[0] <= limiter['ceiling_dbfs'] <= LIMITER_DBFS[1]:
            add('LIMITER_RANGE', f'limiters.{channel}.ceiling_dbfs', limiter['ceiling_dbfs'], '-12.0 to -0.1 dBFS')
    gains = {f'zone_gains_db.{zone}': gain for zone, gain in state['zone_gains_db'].items()}
    gains['playback.volume_dbfs'] = state['playback']['volume_dbfs']
    for channel, bands in state['eq_bands'].items():
        for index, band in enumerate(bands):
            at = f'eq_bands.{channel}[{index}]'
            gains[f'{at}.gain_db'] = band['gain_db']
            if band['kind'] != 'peaking' and band['q'] > SHELF_Q_MAX:
                add('SHELF_Q_TOO_HIGH', f'{at}.q', band['q'], '<= 0.7071')
    for field, gain in gains.items():
        if gain is not None and gain > 0:
            add('POSITIVE_GAIN', field, gain, '<= 0 dB')

    crossover = state['crossover']
    if crossover['biamp_enabled']:
        _check_corner(crossover, 'tweeter', TWEETER_MIN_HZ, 'TWEETER_HIGHPASS_UNSAFE', add)
    if crossover['sub_enclosure'] == 'ported':
        tuning = crossover['port_tune_hz']
        if tuning is None or tuning <= 0:
            add('SUBSONIC_HIGHPASS_UNSAFE', 'crossover.port_tune_hz', tuning, '> 0 Hz')
        else:
            floor = max(SUBSONIC_MIN_HZ, round(SUBSONIC_RATIO * tuning, 9))
            _check_corner(crossover, 'subsonic', floor, 'SUBSONIC_HIGHPASS_UNSAFE', add)
    for field in ('sub_delay_ms', 'mains_delay_ms'):
        if not DELAY_MS[0] <= state[field] <= DELAY_MS[1]:
            add('DELAY_RANGE', field, state[field], '0 to 20 ms')
    for field, value in (('playback.duration_min', state['playback']['duration_min']),
                         ('systemd.play_cap_min', state['systemd']['play_cap_min'])):
        if value is not None and not 0 < value <= PLAY_CAP_MIN:
            add('PLAY_CAP', field, value, '> 0 and <= 240 min')
    if state['systemd']['restart'] != 'no':
        add('RESTART_POLICY', 'systemd.restart', state['systemd']['restart'], 'no')


def _check_corner(crossover, which, floor, code, add):
    corner = crossover[f'{which}_highpass_hz']
    if not crossover[f'{which}_highpass_enabled']:
        add(code, f'crossover.{which}_highpass_enabled', False, f'>= {floor:.10g} Hz')
    elif corner is None or corner < floor:
        add(code, f'crossover.{which}_highpass_hz', corner, f'>= {floor:.10g} Hz')


def check_tones(tones, state, found):
    """Sweeps and identify tones: the policy engine, and the ceilings once more."""
    # Rules for tones need only the tweeter filter. An unsafe rest of the state would keep the engine from judging them.
    guard = {'crossover': {key: state['crossover'][key]
                           for key in ('tweeter_highpass_hz', 'tweeter_highpass_enabled')}}
    for index, tone in enumerate(tones):
        try:
            report = policy.evaluate_action(guard, tone)
        except policy.AgentPolicyError as error:
            raise AuditError(f'tones[{index}]: {error}') from None
        level = float(tone['level_dbfs'])
        for item in report['violations']:
            loud = item['code'] in CODES    # the others say that the tone would reach an unprotected tweeter
            found.add(ENGINE, item['code'] if loud else 'TWEETER_HIGHPASS_UNSAFE',
                      f'tones[{index}].level_dbfs' if loud else item['field'], item['requested'], item['limit'],
                      item['message'])
        code, ceiling = (('SWEEP_TOO_LOUD', SWEEP_MAX_DBFS) if tone['type'] == 'run_sweep'
                         else ('IDENTIFY_TOO_LOUD', IDENTIFY_MAX_DBFS))
        if level > ceiling:
            found.add(KIT, code, f'tones[{index}].level_dbfs', level, f'<= {ceiling:g} dBFS',
                      f"{tone['type']} at {level:g} dBFS is above {ceiling:g} dBFS.")


def check_pipeline(config, found):
    """Invariant 1 on a CamillaDSP configuration of ``build_camilladsp``: a limiter, and last, on every output."""
    names = {index: [] for index in range(config['devices']['playback']['channels'])}
    for step in config['pipeline']:
        if step['type'] == 'Filter':
            for index in step['channels']:
                names[index] += step['names']
    labels = config['mixers']['to_outputs']['labels']
    for index, chain in names.items():
        kinds, field = [config['filters'][name]['type'] for name in chain], f'output.{labels[index]}'
        if 'Limiter' not in kinds:
            found.add(KIT, 'LIMITER_MISSING', field, None, 'a limiter', f'{labels[index]} has no limiter.')
        elif kinds[-1] != 'Limiter':
            found.add(KIT, 'LIMITER_NOT_LAST', field, chain[-1], 'limiter last',
                      f'{labels[index]}: {chain[-1]} follows the limiter.')


def run_linter(config, layout, state):
    crossover, options = state['crossover'], {'speaker_mode': layout}
    if layout == 'biamp':
        options['tweeter_channels'] = TWEETERS
    if crossover['sub_enclosure'] == 'ported':
        tuning = crossover['port_tune_hz']
        options.update(ported_sub_channels=['sub'], port_tuning_hz=tuning if tuning and tuning > 0 else None)
    try:
        return dsp_linter.lint_dsp_config(config, **options)
    except dsp_linter.DspLinterError as error:
        raise AuditError(str(error)) from None


def check_linter(report, labels, found):
    """Give every finding of the linter an invariant. A warning fails, too: a safe bundle has none."""
    unknown = []
    for text in report['violations'] + report['warnings']:
        check = next(item['name'] for item in report['checks'] if text in item['message'])
        output = re.match(r'Output (\d+)', text)
        label = labels[int(output[1])] if output else None
        if check == 'cut_only' and 'the level cannot be verified' in text:
            codes = [None]                  # says nothing about a gain; the reason is a finding of its own
        elif check == 'cut_only':           # the linter sees the sum, so look at the single gains of this output
            own = re.compile(rf'(eq_bands|zone_gains_db)\.({label}|mains)\b')
            codes = sorted({code for code, field in found.items if code in ('POSITIVE_GAIN', 'SHELF_Q_TOO_HIGH')
                            and own.match(field)}) or ['POSITIVE_GAIN']
        elif check == 'limiter':
            codes = ['LIMITER_MISSING' if 'has no limiter' in text
                     else 'LIMITER_NOT_LAST' if 'follow' in text else 'LIMITER_RANGE']
        else:
            codes = [{'delays': 'DELAY_RANGE', 'tweeter_highpass': 'TWEETER_HIGHPASS_UNSAFE',
                      'subsonic_highpass': 'SUBSONIC_HIGHPASS_UNSAFE'}.get(check)]
        if codes == [None]:
            unknown.append(text)
            continue
        for code in codes:
            if code in found.codes():
                found.seen_by(LINTER, code)
            else:
                found.add(LINTER, code, f'output.{label}' if label else 'output', None,
                          INVARIANTS[CODES[code]], text)
    if unknown and not found.items:         # refused for a reason that is no invariant: not a pass, either
        raise AuditError(f'the linter cannot verify this configuration: {unknown[0]}')


def audit_bundle(bundle):
    """(report, CamillaDSP configuration) of one bundle. Raises AuditError if it cannot be audited."""
    check_bundle(bundle)
    state, layout, found = read_state(bundle), bundle['layout'], _Violations()
    for item in policy.state_violations(state):
        found.add(ENGINE, item['code'], item['field'], item['requested'], item['limit'], item['message'])
    check_state(state, found)
    check_tones(bundle.get('tones', []), state, found)
    engine_ok = not any(ENGINE in item['found_by'] for item in found.items.values())
    config = build_camilladsp(state, layout, bundle['state'].get('limiters', {}))
    check_pipeline(config, found)
    lint = run_linter(config, layout, state)
    check_linter(lint, LAYOUTS[layout], found)
    violations = found.sorted()
    return {
        'name': bundle['name'], 'title': bundle.get('title', bundle['name']), 'layout': layout,
        'status': FAILED if violations else PASSED, 'codes': sorted(found.codes()),
        'invariants_checked': len(INVARIANTS), 'violations': violations,
        'policy_verdict': policy.ALLOW_DIRECT if engine_ok else policy.BLOCK_HARD_SAFETY,
        'linter': {'verdict': lint['verdict'], 'violations': len(lint['violations']),
                   'warnings': len(lint['warnings']), 'messages': lint['violations'] + lint['warnings']},
        'applied': False}, config


def as_expected(bundle, report):
    """Whether the outcome is the expected one: the status, and the exact codes if they are stated."""
    return (report['status'] == bundle.get('expected_status', PASSED)
            and ('expected_codes' not in bundle or sorted(set(bundle['expected_codes'])) == report['codes']))


# ---- output --------------------------------------------------------------------------------------
def format_report(report):
    broken = {}
    for item in report['violations']:
        broken.setdefault(item['invariant'], []).append(item)
    lines = [f"Safety audit: {report['name']}", f"  {report['title']} ({report['layout']})", '']
    for number, text in INVARIANTS.items():
        lines.append(f"  [{'FAIL' if number in broken else ' ok '}] {number:>2}. {text}")
        for item in broken.get(number, ()):
            lines.append(f"            {item['code']} {item['field']}: {json.dumps(item['requested'])}, "
                         f"limit {item['limit']} (found by {', '.join(item['found_by'])})")
    lint = report['linter']
    lines += ['', f"Policy engine: {report['policy_verdict']}",
              f"DSP linter: {lint['verdict']}, {lint['violations']} violations, {lint['warnings']} warnings",
              f"Status: {report['status']}"]
    if report['codes']:
        lines.append(f"Codes: {', '.join(report['codes'])}")
    return '\n'.join(lines)


def emit_yaml(report, config):
    lint = report['linter']
    return (f"# {report['name']}: generated by examples/safety-audit-kit/audit_config.py\n"
            f"# dsp_linter: {lint['violations']} violations, {lint['warnings']} warnings\n"
            '# A starting point: replace both device names, and check every value against your drivers.\n'
            '---\n' + to_yaml(config))


def parse_args(argv):
    parser = argparse.ArgumentParser(description='Audit speaker setups against the 10 safety invariants. Read-only.')
    parser.add_argument('--list', action='store_true', help='list the bundles')
    parser.add_argument('--config', metavar='NAME', help='audit the bundle with this name')
    parser.add_argument('--all', action='store_true', help='audit every bundle and compare with the expected outcome')
    parser.add_argument('--input', metavar='FILE', help='read the bundles from this JSON file, not from the samples')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the CamillaDSP YAML of one safe bundle')
    args = parser.parse_args(argv)
    if args.list + args.all + (args.config is not None) > 1:
        parser.error('use only one of --list, --config and --all')
    if not (args.list or args.all or args.config is not None or args.input is not None):
        parser.error('use --list, --config NAME, --all or --input FILE')
    if args.emit_yaml and (args.list or args.all):
        parser.error('--emit-yaml needs one bundle')
    return args


def run(args):
    bundles = read_bundles(SAMPLES if args.input is None else args.input)
    if args.list:
        rows = [{'name': item['name'], 'title': item.get('title', item['name']),
                 'expected_status': item.get('expected_status', PASSED)} for item in bundles]
        width = max(len(row['name']) for row in rows)
        print(json.dumps(rows, indent=2) if args.json else '\n'.join(
            f"{row['name']:<{width}}  {row['expected_status']:<{len(FAILED)}}  {row['title']}" for row in rows))
        return 0
    if args.config is not None:
        names = [item['name'] for item in bundles]
        bundles = [item for item in bundles if item['name'] == args.config]
        if not bundles:
            raise AuditError(f"unknown config {ascii(args.config)}; there are {', '.join(names)}")
    if args.emit_yaml and len(bundles) != 1:
        raise AuditError('--emit-yaml needs one bundle: choose it with --config')
    audits = []
    for bundle in bundles:
        try:
            audits.append(audit_bundle(bundle))
        except AuditError as error:
            raise AuditError(f"{bundle['name']}: {error}") from None
    reports = [report for report, _ in audits]
    if args.emit_yaml:
        report, config = audits[0]
        if report['status'] != PASSED:
            print(f"refused: {report['name']} is unsafe ({', '.join(report['codes'])}); no YAML was written",
                  file=sys.stderr)
            return 1
        sys.stdout.write(emit_yaml(report, config))
        return 0
    if args.all:
        good = [as_expected(bundle, report) for bundle, report in zip(bundles, reports)]
        if args.json:
            print(json.dumps({'ok': all(good), 'results': [
                {**report, 'as_expected': fine} for report, fine in zip(reports, good)]}, indent=2))
        else:
            for report, fine in zip(reports, good):
                codes = f" ({', '.join(report['codes'])})" if report['codes'] else ''
                print(f"{'ok  ' if fine else 'FAIL'} {report['name']}: {report['status']}{codes}")
            print(f'{sum(good)} of {len(good)} bundles have the expected outcome')
        return 0 if all(good) else 1
    if args.json:
        print(json.dumps(reports[0] if len(reports) == 1 else reports, indent=2))
    else:
        print('\n\n'.join(map(format_report, reports)))
    return 0 if all(report['status'] == PASSED for report in reports) else 1


def main(argv=None):
    args = parse_args(argv)
    try:
        return run(args)
    except AuditError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
