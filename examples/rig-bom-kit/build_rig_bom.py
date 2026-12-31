#!/usr/bin/env python3
"""What does a garage rig cost, how loud does it get, and does it fit the DAC and the breaker?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied.

  python3 examples/rig-bom-kit/build_rig_bom.py                                       # all tiers, same as --all
  python3 examples/rig-bom-kit/build_rig_bom.py --sample workshop_900_two_bay_2_1 --max-budget-usd 1000
  python3 examples/rig-bom-kit/build_rig_bom.py --sample workshop_900_two_bay_2_1 --emit-safe-yaml > my-rig.yml

All prices in sample_rigs.json are illustrative example pricing, not live quotes.

Estimates, not measurements:

* SPL: sensitivity + 10 log10(watts) - 20 log10(metres) for one speaker, and 3 dB more for a stereo pair. No room gain, no
  thermal compression, and the speaker is assumed to survive the full amplifier power.
* AC current: every amplifier channel at its full rated output, plus host and DAC, with a power factor of 1. Music draws
  much less; a cheap power supply with a poor power factor draws more. The budget is 80 % of the breaker.

A rig over the budget of --max-budget-usd, or over 80 % of its breaker, gets a note and exit status 0. An unsafe rig is refused:
too few DAC channels, a tweeter high-pass below 800 Hz, a ported sub without a high enough subsonic high-pass, a play
cap over 240 minutes, a limiter outside -12.0 to -0.1 dBFS, or a value that makes no sense.

Exit status: 0 for a report; 2 for an unsafe or unknown rig, unreadable data, a wrong option, or an option that asks to
remove a protection. --all lists the unsafe samples as refused and exits with 0.
"""
import argparse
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

RIGS_FILE = HERE / 'sample_rigs.json'
PRICE_NOTE = 'Illustrative example pricing, not live quotes.'
MODES, SUBS = ('stereo', '2.1', 'biamp', 'multizone'), ('none', 'sealed', 'ported')
TWEETER_HPF_HZ = (800.0, 10_000.0)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.75
PLAY_MINUTES = (1, 240)
LIMITER_DBFS = (-12.0, -0.1)
BREAKERS, CONTINUOUS_SHARE = (15, 20), 0.8
STEREO_GAIN_DB = 3.0
SUB_CROSSOVER_HZ, SEALED_HPF_HZ, MAIN_HPF_HZ, OUTDOOR_HPF_HZ = 80.0, 20.0, 45.0, 90.0
HALF_DB = -6.02                                     # two sources at this gain add up to 0 dB
MAX_CHANNELS = 64
# Plausible limits of the other inputs: outside them, the numbers of the report would mean nothing.
RANGES = {'spl_1m_db': (60.0, 120.0), 'amp_rms_watts': (1.0, 5000.0), 'workbench_distance_m': (0.25, 50.0),
          'ac_voltage': (100.0, 240.0), 'amp_total_rated_watts': (1.0, 20_000.0), 'amp_efficiency': (0.1, 1.0),
          'host_watts': (0.0, 1000.0), 'dac_watts': (0.0, 200.0), 'idle_watts': (0.0, 2000.0),
          'sub_extension_hz': (5.0, 200.0)}
FORBIDDEN = {'allow_positive_eq': '--allow-positive-eq: EQ is cut-only, a boost costs headroom and can destroy drivers',
             'allow_exceed_play_cap': '--allow-exceed-play-cap: the play cap is 240 minutes, without exception',
             'bypass_limiter': '--bypass-limiter: the limiter stays the last filter of every output'}


class RigError(ValueError):
    """Input that cannot be used at all."""


class RigRefused(RigError):
    """A rig that is not safe to build. ``reasons`` lists why."""

    def __init__(self, name, reasons):
        super().__init__(f"{name}: {'; '.join(reasons)}")
        self.reasons = reasons


def is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _positive(value, what):
    if not is_number(value) or value <= 0:
        raise RigError(f'{what} must be a number above 0')
    return value


# ---- data and arithmetic -------------------------------------------------------------------------
def load_rigs(path=RIGS_FILE):
    """{name: rig} of a rig file."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except OSError as error:
        raise RigError(error.strerror or 'the rig file cannot be read') from None
    except ValueError:
        raise RigError('the rig file is not valid JSON') from None
    rigs = data.get('rigs') if isinstance(data, dict) else None
    if not isinstance(rigs, dict) or not rigs or not all(isinstance(rig, dict) for rig in rigs.values()):
        raise RigError('the rig file needs a mapping "rigs" with at least one rig')
    return rigs


def bom_rollup(rig, max_budget_usd=None):
    """Totals of the parts list. Over budget is reported, not refused."""
    bom, used = rig.get('bom'), rig.get('channels_used')
    if not isinstance(bom, list) or not bom:
        raise RigError('bom must be a list with at least one line')
    if type(used) is not int or used < 1:
        raise RigError('channels_used must be a whole number of at least 1')
    lines, categories = [], {}
    for number, line in enumerate(bom):
        where = f'bom[{number}]'
        if not isinstance(line, dict):
            raise RigError(f'{where} must be a mapping')
        item, category, qty, price = (line.get(key) for key in ('item', 'category', 'qty', 'example_price_usd'))
        if not all(isinstance(text, str) and text.strip() for text in (item, category)):
            raise RigError(f'{where} needs an item and a category')
        if type(qty) is not int or qty < 1:
            raise RigError(f'{where}: qty must be a whole number of at least 1')
        if not is_number(price) or price < 0:
            raise RigError(f'{where}: example_price_usd must be a number of at least 0')
        total = round(qty * price, 2)
        lines.append({'item': item, 'category': category, 'qty': qty, 'example_price_usd': price, 'line_total_usd': total})
        categories[category] = round(categories.get(category, 0) + total, 2)
    total = round(sum(line['line_total_usd'] for line in lines), 2)
    report = {'lines': lines, 'categories_usd': categories, 'total_usd': total,
              'cost_per_channel_usd': round(total / used, 2), 'pricing_note': PRICE_NOTE}
    if max_budget_usd is not None:
        if not is_number(max_budget_usd) or max_budget_usd < 0:
            raise RigError('the budget must be a number of at least 0')
        report['budget'] = {'max_budget_usd': max_budget_usd, 'within_budget': total <= max_budget_usd,
                            'remaining_usd': round(max_budget_usd - total, 2)}
    return report


def spl_at_distance(spl_1m_db, watts, distance_m, stereo=False):
    """Clean continuous SPL in dB: inverse square law, without the room. A stereo pair adds 3 dB (incoherent)."""
    if not is_number(spl_1m_db):
        raise RigError('spl_1m_db must be a number')
    level = (spl_1m_db + 10 * math.log10(_positive(watts, 'watts'))
             - 20 * math.log10(_positive(distance_m, 'distance_m')))
    return level + (STEREO_GAIN_DB if stereo else 0.0)


def breaker_budget_amps(breaker_amps):
    """80 % of a 15 A or 20 A breaker: the NEC limit for a load of 3 hours or more."""
    if type(breaker_amps) is not int or breaker_amps not in BREAKERS:
        raise RigError('breaker_amps must be 15 or 20')
    return breaker_amps * CONTINUOUS_SHARE


def ac_current(amp_rated_watts, efficiency, host_watts, dac_watts=0.0, voltage=120.0):
    """{'watts', 'amps'} from the wall with every amplifier channel at its full rated output."""
    _positive(amp_rated_watts, 'amp_rated_watts')
    _positive(voltage, 'voltage')
    if _positive(efficiency, 'efficiency') > 1:
        raise RigError('efficiency must be at most 1')
    if not all(is_number(value) and value >= 0 for value in (host_watts, dac_watts)):
        raise RigError('host_watts and dac_watts must be numbers of at least 0')
    watts = amp_rated_watts / efficiency + host_watts + dac_watts
    return {'watts': watts, 'amps': watts / voltage}


# ---- safety --------------------------------------------------------------------------------------
def output_labels(rig):
    """The outputs that the layout of a rig needs, in the order of the DAC channels."""
    sub = [] if rig['sub'] == 'none' else ['sub']
    mains = ['main_left', 'main_right']
    return {'stereo': mains, '2.1': mains + sub,
            'biamp': ['tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right'] + sub,
            'multizone': mains + sub + ['bench_left', 'bench_right', 'patio_mono']}[rig['speaker_mode']]


def subsonic_floor_hz(fb_hz):
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * fb_hz)


def _outside(value, limits):
    return not is_number(value) or not limits[0] <= value <= limits[1]


def check_safety(rig):
    """Every reason to refuse a rig; an empty list if there is none."""
    reasons = []
    try:
        bom_rollup(rig)
    except RigError as error:
        reasons.append(str(error))
    dac, used, mode, sub = (rig.get(key) for key in ('dac_output_channels', 'channels_used', 'speaker_mode', 'sub'))
    counts = {'dac_output_channels': dac, 'channels_used': used}
    wrong = [key for key, value in counts.items() if type(value) is not int or not 1 <= value <= MAX_CHANNELS]
    reasons += [f'{key} must be a whole number from 1 to {MAX_CHANNELS}' for key in wrong]
    if not wrong and used > dac:
        reasons.append(f'channels_used {used} exceeds the {dac} output channels of the DAC')
    if mode not in MODES or sub not in SUBS:
        reasons.append(f"speaker_mode is one of {', '.join(MODES)}; sub is one of {', '.join(SUBS)}")
    elif (mode == 'stereo' and sub != 'none') or (mode == '2.1' and sub == 'none'):
        reasons.append(f'sub {sub} does not fit speaker_mode {mode}')
    elif not wrong and used != len(output_labels(rig)):
        reasons.append(f'speaker_mode {mode} with sub {sub} needs {len(output_labels(rig))} outputs, not {used}')
    if mode == 'biamp' and _outside(rig.get('tweeter_hpf_hz'), TWEETER_HPF_HZ):
        reasons.append(f"tweeter_hpf_hz {rig.get('tweeter_hpf_hz')} is not from {TWEETER_HPF_HZ[0]:g} to "
                       f'{TWEETER_HPF_HZ[1]:g} Hz: a lower high-pass destroys tweeters')
    if sub == 'ported':
        tuning, corner = rig.get('fb_hz'), rig.get('subsonic_hpf_hz')
        if _outside(tuning, dsp_linter.PORT_TUNING_HZ):
            reasons.append('fb_hz must be a number from {:g} to {:g} for a ported sub'.format(*dsp_linter.PORT_TUNING_HZ))
        elif _outside(corner, (subsonic_floor_hz(tuning), SUB_CROSSOVER_HZ)):
            reasons.append(f'subsonic_hpf_hz {corner} is not from {subsonic_floor_hz(tuning):g} Hz, the minimum for a port '
                           f'tuned to {tuning:g} Hz, to the crossover at {SUB_CROSSOVER_HZ:g} Hz')
    if type(rig.get('max_play_minutes')) is not int or _outside(rig['max_play_minutes'], PLAY_MINUTES):
        reasons.append(f"max_play_minutes {rig.get('max_play_minutes')} is not a whole number from 1 to 240, the 4-hour "
                       'play cap')
    if _outside(rig.get('limiter_dbfs'), LIMITER_DBFS):
        reasons.append(f"limiter_dbfs {rig.get('limiter_dbfs')} is not from -12.0 to -0.1 dBFS")
    if type(rig.get('breaker_amps')) is not int or rig['breaker_amps'] not in BREAKERS:
        reasons.append('breaker_amps must be 15 or 20')
    reasons += [f'{key} must be a number from {low:g} to {high:g}' for key, (low, high) in RANGES.items()
                if _outside(rig.get(key), (low, high))]
    return reasons


# ---- CamillaDSP starter configuration ------------------------------------------------------------
def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': float(freq), 'order': 4}}


def _gain(value):
    return {'type': 'Gain', 'parameters': {'gain': value, 'scale': 'dB'}}


def build_config(rig):
    """The CamillaDSP starter configuration of a safe rig: crossovers, protection, and no gain above 0 dB."""
    reasons = check_safety(rig)
    if reasons:
        raise RigRefused(rig.get('title', 'rig'), reasons)
    labels, has_sub = output_labels(rig), rig['sub'] != 'none'
    filters = {}
    if has_sub:
        corner = rig['subsonic_hpf_hz'] if rig['sub'] == 'ported' else SEALED_HPF_HZ
        filters = {'main_highpass': _combo('LinkwitzRileyHighpass', SUB_CROSSOVER_HZ),
                   'sub_subsonic': _combo('ButterworthHighpass', corner),
                   'sub_lowpass': _combo('LinkwitzRileyLowpass', SUB_CROSSOVER_HZ)}
    else:
        filters['main_highpass'] = _combo('ButterworthHighpass', MAIN_HPF_HZ)
    if rig['speaker_mode'] == 'biamp':
        filters |= {'tweeter_highpass': _combo('LinkwitzRileyHighpass', rig['tweeter_hpf_hz']),
                    'tweeter_pad': _gain(-3.0),
                    'woofer_lowpass': _combo('LinkwitzRileyLowpass', rig['tweeter_hpf_hz'])}
    if rig['speaker_mode'] == 'multizone':
        filters |= {'bench_highpass': _combo('ButterworthHighpass', SUB_CROSSOVER_HZ), 'bench_trim': _gain(-3.0),
                    'patio_highpass': _combo('ButterworthHighpass', OUTDOOR_HPF_HZ), 'patio_trim': _gain(-6.0)}
    filters['output_limiter'] = {'type': 'Limiter',
                                 'parameters': {'clip_limit': float(rig['limiter_dbfs']), 'soft_clip': True}}
    chains = {'main': ['main_highpass'], 'sub': ['sub_subsonic', 'sub_lowpass'],
              'tweeter': ['tweeter_highpass', 'tweeter_pad'], 'woofer': ['main_highpass', 'woofer_lowpass'],
              'bench': ['bench_highpass', 'bench_trim'], 'patio': ['patio_highpass', 'patio_trim']}
    mapping, pipeline = [], [{'type': 'Mixer', 'name': 'stereo_to_outputs'}]
    for index, label in enumerate(labels):
        side = {'left': [0], 'right': [1]}.get(label.rpartition('_')[2], [0, 1])
        gain = 0.0 if len(side) == 1 else HALF_DB
        mapping.append({'dest': index, 'sources': [{'channel': channel, 'gain': gain} for channel in side]})
        pipeline.append({'type': 'Filter', 'description': label, 'channels': [index],
                         'names': [*chains[label.partition('_')[0]], 'output_limiter']})

    def device(channels):
        return {'type': 'Alsa', 'channels': channels, 'device': 'hw:AudioInterface,0', 'format': 'S32_LE'}
    return {'devices': {'samplerate': 48000, 'chunksize': 1024, 'capture': device(2), 'playback': device(len(labels))},
            'filters': filters,
            'mixers': {'stereo_to_outputs': {'channels': {'in': 2, 'out': len(labels)}, 'labels': labels,
                                             'mapping': mapping}},
            'pipeline': pipeline}


def lint_options(rig):
    """What the linter cannot see in the configuration."""
    mode, labels = rig['speaker_mode'], output_labels(rig)
    options = {'speaker_mode': None if mode == 'multizone' else mode}       # the linter has no multizone mode
    if mode == 'biamp':
        options['tweeter_channels'] = [0, 1]
    if rig['sub'] == 'ported':
        options |= {'ported_sub_channels': [labels.index('sub')], 'port_tuning_hz': float(rig['fb_hz'])}
    return options


def lint(rig, config):
    return dsp_linter.lint_dsp_config(config, **lint_options(rig))


# ---- YAML ----------------------------------------------------------------------------------------
PLAIN = re.compile(r'[A-Za-z][A-Za-z0-9_]*')
RESERVED = {'true', 'false', 'yes', 'no', 'on', 'off', 'null', 'y', 'n'}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return value if PLAIN.fullmatch(value) and value.lower() not in RESERVED else json.dumps(value)
    if is_number(value):
        return repr(value)
    raise RigError(f'cannot write {type(value).__name__} as YAML')


def _yaml_lines(value, indent):
    pad = '  ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{_scalar(key)}:'
            yield from _yaml_lines(item, indent + 1)
        elif isinstance(item, list) and item and all(isinstance(entry, dict) for entry in item):
            yield f'{pad}{_scalar(key)}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 2)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        elif isinstance(item, list):
            yield f"{pad}{_scalar(key)}: [{', '.join(map(_scalar, item))}]"
        else:
            yield f'{pad}{_scalar(key)}: {_scalar(item)}'


def render_yaml(config, header=()):
    """YAML for the mappings, lists and scalars of a configuration. ``header`` lines become comments."""
    return '\n'.join([*(f'# {line}'.rstrip() for line in header), *_yaml_lines(config, 0)]) + '\n'


def yaml_header(name, rig):
    mode = '2.1' if rig['speaker_mode'] == 'multizone' else rig['speaker_mode']
    tuning = f" port_tuning_hz={rig['fb_hz']:g}" if rig['sub'] == 'ported' else ''
    return [f"{name}: {rig['title']}", '', f"garage-preset: mode={mode} sub={rig['sub']}{tuning}", '',
            f"Play cap: {rig['max_play_minutes']} minutes. CamillaDSP does not enforce it: set a stop yourself.",
            'Replace the device names, the sample format and the crossover points; nobody has measured them in your garage.',
            'If your DAC only opens with all its channels, add silent outputs that end in the limiter too.',
            'NEVER BOOST: every gain stays at 0 dB or below, and the limiter stays last on every output.']


# ---- report --------------------------------------------------------------------------------------
def evaluate(name, rig, max_budget_usd=None):
    """The full report of one rig. Raises RigRefused if it is unsafe."""
    reasons = check_safety(rig)
    if reasons:
        raise RigRefused(name, reasons)
    bom = bom_rollup(rig, max_budget_usd)
    config = build_config(rig)
    report = lint(rig, config)
    if report['violations'] or report['warnings']:
        raise RigRefused(name, [*report['violations'], *report['warnings']])
    level = [rig[key] for key in ('spl_1m_db', 'amp_rms_watts', 'workbench_distance_m')]
    draw = ac_current(rig['amp_total_rated_watts'], rig['amp_efficiency'], rig['host_watts'], rig['dac_watts'],
                      rig['ac_voltage'])
    circuits = {str(size): {'budget_amps': breaker_budget_amps(size),
                            'headroom_amps': round(breaker_budget_amps(size) - draw['amps'], 2),
                            'fits': draw['amps'] <= breaker_budget_amps(size)} for size in BREAKERS}
    return {'name': name, 'title': rig['title'], 'safe': True, 'bom': bom,
            'channels': {'dac_output_channels': rig['dac_output_channels'], 'channels_used': rig['channels_used'],
                         'spare': rig['dac_output_channels'] - rig['channels_used'], 'outputs': output_labels(rig)},
            'safety': {'limiter_dbfs': rig['limiter_dbfs'], 'max_play_minutes': rig['max_play_minutes'],
                       'tweeter_hpf_hz': rig.get('tweeter_hpf_hz'), 'subsonic_hpf_hz': rig.get('subsonic_hpf_hz')},
            'spl': {'distance_m': rig['workbench_distance_m'], 'single_db': round(spl_at_distance(*level), 1),
                    'stereo_db': round(spl_at_distance(*level, stereo=True), 1)},
            'ac': {'watts': round(draw['watts'], 1), 'amps': round(draw['amps'], 2), 'voltage': rig['ac_voltage'],
                   'idle_watts': rig['idle_watts'], 'breaker_amps': rig['breaker_amps'],
                   'fits_breaker': circuits[str(rig['breaker_amps'])]['fits'], 'circuits': circuits},
            'sub_extension_hz': rig['sub_extension_hz'], 'measurement_mic': rig['measurement_mic'],
            'linter': {key: report[key] for key in ('verdict', 'violations', 'warnings')}, 'config': config}


def refused(name, error):
    return {'name': name, 'safe': False, 'reasons': error.reasons}


def format_report(report):
    bom, channels, safety = report['bom'], report['channels'], report['safety']
    spl, ac = report['spl'], report['ac']
    yield f"== {report['name']}: {report['title']}"
    for line in bom['lines']:
        yield f"   {line['qty']} x {line['item']:<58} ${line['line_total_usd']:>8.2f}"
    yield '   By category: ' + ', '.join(f'{key} ${value:.2f}' for key, value in bom['categories_usd'].items())
    yield f"   Total: ${bom['total_usd']:.2f}, ${bom['cost_per_channel_usd']:.2f} per used channel (example pricing)"
    if 'budget' in bom:
        budget = bom['budget']
        state = 'WITHIN BUDGET' if budget['within_budget'] else 'OVER BUDGET'
        side = 'left' if budget['within_budget'] else 'too much'
        yield f"   {state}: ${abs(budget['remaining_usd']):.2f} {side} of ${budget['max_budget_usd']:.2f}"
    yield (f"   DAC: {channels['channels_used']} of {channels['dac_output_channels']} channels used, "
           f"{channels['spare']} spare")
    extra = ''.join(f', {text} {safety[key]:g} Hz' for key, text in
                    (('tweeter_hpf_hz', 'tweeter high-pass'), ('subsonic_hpf_hz', 'subsonic high-pass')) if safety[key])
    yield f"   Safety: limiter {safety['limiter_dbfs']:.1f} dBFS, play cap {safety['max_play_minutes']} min{extra}"
    yield f"   SPL at {spl['distance_m']:g} m: {spl['single_db']:.1f} dB one speaker, {spl['stereo_db']:.1f} dB stereo"
    yield (f"   AC at full rated output: {ac['amps']:.2f} A at {ac['voltage']:g} V; "
           + '; '.join(f"{size} A breaker {circuit['headroom_amps']:+.2f} A to the {circuit['budget_amps']:g} A budget"
                       for size, circuit in ac['circuits'].items()))
    if not ac['fits_breaker']:
        yield f"   OVER THE CONTINUOUS BUDGET of its {ac['breaker_amps']} A breaker: split the rig over two circuits"
    yield '   CamillaDSP starter config: 0 violations, 0 warnings'


def parser():
    result = argparse.ArgumentParser(description='Cost, SPL, AC load and a safe CamillaDSP starter for example garage rigs.',
                                     epilog=PRICE_NOTE, allow_abbrev=False)
    choice = result.add_mutually_exclusive_group()
    choice.add_argument('--sample', metavar='NAME', help='one rig of sample_rigs.json')
    choice.add_argument('--all', action='store_true', help='every rig (default); unsafe ones are listed as refused')
    choice.add_argument('--list', action='store_true', help='only the names')
    result.add_argument('--json', action='store_true', help='machine-readable output')
    result.add_argument('--emit-safe-yaml', action='store_true', help='print the CamillaDSP starter configuration')
    result.add_argument('--max-budget-usd', type=float, metavar='AMOUNT', help='report rigs above this total')
    for name in FORBIDDEN:
        result.add_argument('--' + name.replace('_', '-'), action='store_true', help='always refused')
    return result


def _run(options):
    asked = [reason for name, reason in FORBIDDEN.items() if getattr(options, name)]
    if asked:
        raise RigError('; '.join(asked))
    budget = options.max_budget_usd
    if budget is not None and (not is_number(budget) or budget < 0):
        raise RigError('--max-budget-usd must be a number of at least 0')
    rigs = load_rigs()
    if options.sample is not None and options.sample not in rigs:
        raise RigError(f"unknown sample {options.sample!r}; choose from {', '.join(rigs)}")
    if options.list:
        rows = [{'name': name, 'safe': not check_safety(rig), 'title': rig['title']} for name, rig in rigs.items()]
        print(json.dumps({'rigs': rows}, indent=2) if options.json else
              '\n'.join(f"{'safe  ' if row['safe'] else 'UNSAFE'}  {row['name']}: {row['title']}" for row in rows))
        return
    reports, refusals = [], []
    for name, rig in rigs.items():
        if options.sample not in (None, name):
            continue
        try:
            report = evaluate(name, rig, budget)
        except RigRefused as error:
            if options.sample is not None:
                raise
            refusals.append(refused(name, error))
            continue
        if options.emit_safe_yaml:
            report['camilladsp_yaml'] = render_yaml(report['config'], yaml_header(name, rig))
        reports.append(report)
    if options.json:
        print(json.dumps({'pricing_note': PRICE_NOTE, 'rigs': reports, 'refused': refusals}, indent=2))
    elif options.emit_safe_yaml:
        print('---\n'.join(report['camilladsp_yaml'] for report in reports), end='')
    else:
        print(PRICE_NOTE)
        for report in reports:
            print('\n' + '\n'.join(format_report(report)))
        if refusals:
            print('\nRefused, as they should be:')
            for item in refusals:
                print(f"   {item['name']}: {'; '.join(item['reasons'])}")


def main(argv=None):
    try:
        options = parser().parse_args(argv)
    except SystemExit as error:                     # argparse has printed the message; 0 is --help
        return error.code
    try:
        _run(options)
    except RigError as error:
        print(f'REFUSED: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
