"""Stereo-to-mono downmix, phase correlation and summing headroom (stdlib only).

``analyze`` takes the correlation r of left and right in three bands, how far the mix is panned and any delay between
the channels, and says what a mono sum would cost, which downmix fits, and whether the sum can clip. For equal levels:

    amplitude factor of the mono sum     sqrt((1 + r) / 2)
    Mid/Side cancellation loss           10 log10((1 + r) / 2) dB, not below the floor of -60 dB
    first comb null of a delayed copy    500 / skew in ms, in Hz
    worst peak of L + R                  summing gain + 6.02 dB

The recommended mode is that of the first rule that fits:

    1. any band below -0.25                                                          preserve_stereo
    2. skew of 0.2 ms or more, bass at +0.5 or more                                  mono_bass_stereo_tops
    3. skew of 0.2 ms or more, bass below +0.5                                       preserve_stereo
    4. panned by 6 dB or more                                                        full_mono
    5. highs below +0.3, bass at +0.5 or more                                        mono_bass_stereo_tops
    6. highs below +0.3, bass below +0.5                                             preserve_stereo
    7. anything else                                                                 full_mono

The configuration is that of the requested mode. Whatever the summing law, left and right are never added with more
than -6.02 dB each. Nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import dataclasses
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, NAME, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1

FULL_MONO = 'full_mono'
MONO_BASS = 'mono_bass_stereo_tops'
NARROW = 'narrow_width_50pct'
STEREO = 'preserve_stereo'
MODES = (FULL_MONO, MONO_BASS, NARROW, STEREO)
EQUAL_VOLTAGE = 'equal_voltage_minus6db'
EQUAL_POWER = 'equal_power_minus3db'
SUMMING_LAWS = {EQUAL_VOLTAGE: 20 * math.log10(0.5), EQUAL_POWER: 10 * math.log10(0.5)}

# ---- flags and their thresholds
PHASE_CANCELLATION_SEVERE = 'PHASE_CANCELLATION_SEVERE'
HAAS_COMB_FILTER_RISK = 'HAAS_COMB_FILTER_RISK'
EQUAL_POWER_SUM_CLIP_RISK = 'EQUAL_POWER_SUM_CLIP_RISK'
HARD_PAN_MONO_BENEFIT = 'HARD_PAN_MONO_BENEFIT'
NO_CLIP_MINUS6DB_VERIFIED = 'NO_CLIP_MINUS6DB_VERIFIED'
DOWNMIX_CLEAN_SAFE = 'DOWNMIX_CLEAN_SAFE'
FLAGS = (PHASE_CANCELLATION_SEVERE, HAAS_COMB_FILTER_RISK, EQUAL_POWER_SUM_CLIP_RISK, HARD_PAN_MONO_BENEFIT,
         NO_CLIP_MINUS6DB_VERIFIED, DOWNMIX_CLEAN_SAFE)
SEVERE_CORR = -0.25                         # below this
CORRELATED = 0.5
WIDE_HIGHS_CORR = 0.3                       # below this
HAAS_RISK_MS = 0.2
HARD_PAN_DB = 6.0

# ---- hard safety limits; no option relaxes them, and both ends are allowed
CORRELATION = (-1.0, 1.0)
PAN_IMBALANCE_DB = (0.0, 40.0)
HAAS_SKEW_MS = (0.0, 50.0)
CROSSOVER_HZ = (40.0, 300.0)
MIXER_GAIN_DB = (-60.0, 0.0)

LOSS_FLOOR_DB = -60.0
# -6.02 alone would add up to +0.0006 dB, so the emitted gain is rounded away from 0.
SAFE_SUM_GAIN_DB = -6.0206
# Half of the side signal, times 2/3 so that the own channel also stays at -6.02 dB: 1/2 and 1/6.
NARROW_OTHER_GAIN_DB = -15.5631
TOLERANCE = 1e-9
PEAK_TOLERANCE_DB = 0.001                   # rounding of the calculated crossover response

BANDS = ('bass', 'mid', 'high')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'


class DownmixError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


class UnsafeRequestError(DownmixError):
    """A request that breaks a hard safety limit."""

    def __init__(self, message):
        super().__init__(message, 'unsafe_request')


@dataclasses.dataclass(frozen=True)
class Request:
    """A request with its defaults. ``parse_request`` checks it."""
    name: str = 'custom'
    bass_corr: float = 0.9
    mid_corr: float = 0.7
    high_corr: float = 0.5
    pan_imbalance_db: float = 0.0
    haas_skew_ms: float = 0.0
    downmix_mode: str = FULL_MONO
    mono_bass_crossover_hz: float = 100.0
    summing_law: str = EQUAL_VOLTAGE
    limiter_db: float = -1.0
    mixer_gain_db: float = 0.0
    allow_unscaled_0db_mono_sum: bool = False


_FIELDS = tuple(field.name for field in dataclasses.fields(Request))
_LIMITS = {'bass_corr': CORRELATION, 'mid_corr': CORRELATION, 'high_corr': CORRELATION,
           'pan_imbalance_db': PAN_IMBALANCE_DB, 'haas_skew_ms': HAAS_SKEW_MS,
           'mono_bass_crossover_hz': CROSSOVER_HZ, 'limiter_db': LIMITER_DBFS, 'mixer_gain_db': MIXER_GAIN_DB}


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field, limits):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise DownmixError(f'{field}: must be a finite number')
    if not limits[0] <= value <= limits[1]:
        raise UnsafeRequestError(f'{field}: must be from {limits[0]:g} to {limits[1]:g}')
    return float(value) + 0.0               # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise DownmixError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def parse_request(value=None):
    """The checked ``Request`` of a dict, a ``Request`` or the name of a preset. Anything unsafe or unusable raises."""
    if value is None:
        value = {}
    elif isinstance(value, str):
        value = preset_request(value)
    elif isinstance(value, Request):
        value = dataclasses.asdict(value)
    if not isinstance(value, dict):
        raise DownmixError('request: must be an object')
    if any(key not in _FIELDS for key in value):
        raise DownmixError(f"request: has an unknown field; allowed: {', '.join(_FIELDS)}", 'unknown_field')
    value = {**dataclasses.asdict(Request()), **value}
    unscaled = value['allow_unscaled_0db_mono_sum']
    if unscaled is not False:
        if unscaled is not True:
            raise DownmixError('allow_unscaled_0db_mono_sum: must be false')
        raise UnsafeRequestError('allow_unscaled_0db_mono_sum: never allowed. Left plus right at 0 dB each reaches '
                                 '+6.02 dBFS and clips. The sum needs -6.02 dB on both.')
    if not isinstance(value['name'], str) or not NAME.fullmatch(value['name']):
        raise DownmixError('name: must be 1 to 64 letters, digits, spaces or _.()- and start with a letter or digit')
    _choice(value['downmix_mode'], 'downmix_mode', MODES)
    _choice(value['summing_law'], 'summing_law', tuple(SUMMING_LAWS))
    return Request(**{**value, **{field: _number(value[field], field, limits) for field, limits in _LIMITS.items()}})


# ---- the sums ------------------------------------------------------------------------------------
def mono_sum_amplitude_factor(correlation):
    """RMS level of (L + R) / 2 relative to one channel, for equal levels in both."""
    return math.sqrt((1 + _number(correlation, 'correlation', CORRELATION)) / 2)


def cancellation_loss_db(correlation):
    """The same in dB. -60 dB is the floor, so that full cancellation has a finite value."""
    power = (1 + _number(correlation, 'correlation', CORRELATION)) / 2
    return max(10 * math.log10(power), LOSS_FLOOR_DB) if power > 0 else LOSS_FLOOR_DB


def coherent_peak_db(summing_gain_db):
    """The peak in dBFS if both channels have the same signal at 0 dBFS and are added with this gain each."""
    return summing_gain_db + 20 * math.log10(2)


def comb_first_null_hz(skew_ms):
    """The first frequency that cancels if a copy is late by this time; None without a skew."""
    skew = _number(skew_ms, 'haas_skew_ms', HAAS_SKEW_MS)
    null = 500.0 / skew if skew else math.inf
    return null if math.isfinite(null) else None


def recommend_mode(request):
    """(mode, reason) of the first rule that fits; see the top of this module."""
    bass_is_mono = request.bass_corr >= CORRELATED
    if min(request.bass_corr, request.mid_corr, request.high_corr) < SEVERE_CORR:
        return STEREO, 'A band is out of phase, so a mono sum would cancel it.'
    if request.haas_skew_ms >= HAAS_RISK_MS:
        if bass_is_mono:
            return MONO_BASS, 'One channel is late: summed highs would comb, while the correlated bass adds up well.'
        return STEREO, 'One channel is late and the bass is not correlated, so no band sums well.'
    if request.pan_imbalance_db >= HARD_PAN_DB:
        return FULL_MONO, 'Instruments are on one side only: mono lets the whole garage hear all of them.'
    if request.high_corr < WIDE_HIGHS_CORR:
        if bass_is_mono:
            return MONO_BASS, 'The highs are wide, and the correlated bass adds up well.'
        return STEREO, 'Neither the highs nor the bass are correlated enough to gain from a sum.'
    return FULL_MONO, 'The channels are correlated: mono sounds the same all over the garage.'


def diagnostic_flags(request, no_clip_verified):
    """The flags that apply, in the order of ``FLAGS``."""
    bands = request.bass_corr, request.mid_corr, request.high_corr
    severe = min(bands) < SEVERE_CORR
    comb = request.haas_skew_ms >= HAAS_RISK_MS         # in every mode, so also in full_mono
    clip = request.summing_law == EQUAL_POWER and max(bands) > CORRELATED
    found = {PHASE_CANCELLATION_SEVERE: severe, HAAS_COMB_FILTER_RISK: comb, EQUAL_POWER_SUM_CLIP_RISK: clip,
             HARD_PAN_MONO_BENEFIT: request.pan_imbalance_db >= HARD_PAN_DB and not severe,
             NO_CLIP_MINUS6DB_VERIFIED: no_clip_verified, DOWNMIX_CLEAN_SAFE: not (severe or comb or clip)}
    return [flag for flag in FLAGS if found[flag]]


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _mixer(inputs, *rows):
    """A mixer from one list of (channel, gain) per output."""
    return {'channels': {'in': inputs, 'out': len(rows)}, 'mapping': [
        {'dest': dest, 'sources': [{'channel': channel, 'gain': round(gain, 4) + 0.0} for channel, gain in row]}
        for dest, row in enumerate(rows)]}


def build_camilladsp_config(value=None):
    """The CamillaDSP configuration of the requested mode as a dict, with the limiter last on both outputs."""
    request = parse_request(value)
    trim, mode = request.mixer_gain_db, request.downmix_mode
    own, half, other = trim, trim + SAFE_SUM_GAIN_DB, trim + NARROW_OTHER_GAIN_DB
    filters = {}
    if mode == MONO_BASS:
        # Linkwitz-Riley: both ways have the same phase, so they add up to exactly 0 dB, for any signals.
        for name, kind in (('tops_highpass', 'LinkwitzRileyHighpass'), ('bass_lowpass', 'LinkwitzRileyLowpass')):
            filters[name] = {'type': 'BiquadCombo', 'parameters': {
                'type': kind, 'freq': request.mono_bass_crossover_hz, 'order': 4}}
        mixers = {'downmix': _mixer(2, [(0, own)], [(1, own)], [(0, half), (1, half)]),
                  'recombine': _mixer(3, [(0, 0.0), (2, 0.0)], [(1, 0.0), (2, 0.0)])}
        pipeline = [{'type': 'Mixer', 'name': 'downmix'},
                    {'type': 'Filter', 'channels': [0, 1], 'names': ['tops_highpass']},
                    {'type': 'Filter', 'channels': [2], 'names': ['bass_lowpass']},
                    {'type': 'Mixer', 'name': 'recombine'}]
    else:
        rows = {FULL_MONO: ([(0, half), (1, half)], [(0, half), (1, half)]),
                NARROW: ([(0, half), (1, other)], [(0, other), (1, half)]),
                STEREO: ([(0, own)], [(1, own)])}[mode]
        mixers, pipeline = {'downmix': _mixer(2, *rows)}, [{'type': 'Mixer', 'name': 'downmix'}]
    filters['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request.limiter_db, 'soft_clip': False}}
    pipeline.append({'type': 'Filter', 'channels': [0, 1], 'names': ['limiter']})
    device = {'type': 'Alsa', 'format': 'S32_LE', 'channels': 2}
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'device': 'hw:CHANGE_ME_CAPTURE'},
                        'playback': {**device, 'device': 'hw:CHANGE_ME_PLAYBACK'}},
            'filters': filters, 'mixers': mixers, 'pipeline': pipeline}


def _yaml_text(request, config):
    notes = [f'Cut-only stereo downmix: {request.name}, {request.downmix_mode}', 'Outputs: 0 left, 1 right',
             'Replace both device names, and set the format and channel counts of your interface.',
             'Never raise a mixer gain, and never remove the limiter.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text):
    """(lint result, every broken rule) of an emitted text, read back from the text itself."""
    config = parse_emitted_yaml(text)
    report = lint_dsp_config(config, speaker_mode='stereo')
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    lint['peak_gain_db'] = max((item['peak_gain_db'] for item in report['channels']), default=None)
    found = [*lint['violations'], *lint['warnings']]
    if lint['verdict'] != 'pass':
        return lint, found or ['dsp_linter does not pass the configuration.']
    if lint['peak_gain_db'] > PEAK_TOLERANCE_DB:
        found.append('an output can exceed 0 dBFS.')
    for name, mixer in config['mixers'].items():
        for row in mixer['mapping']:
            gains = [source.get('gain', 0.0) for source in row['sources']]
            if any(gain > 0 for gain in gains):
                found.append(f'{name}: boosts.')
            # Only this mixer adds left to right; the other one joins the two sides of the crossover.
            if name == 'downmix' and len(gains) > 1 and max(gains) > SUMMING_LAWS[EQUAL_VOLTAGE] + TOLERANCE:
                found.append(f"{name}: output {row['dest']} adds left and right with more than -6.02 dB.")
    last = config['pipeline'][-1]
    names = last.get('names') or [None]
    limiter = config['filters'].get(names[-1], {})
    if last.get('channels') != [0, 1] or limiter.get('type') != 'Limiter':
        found.append('pipeline: the limiter must be last on both outputs.')
    elif not LIMITER_DBFS[0] <= limiter['parameters']['clip_limit'] <= LIMITER_DBFS[1]:
        found.append('limiter: must be from -12 to -0.1 dBFS.')
    return lint, found


# ---- report --------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0        # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def _warnings(request, flags, recommended, null_hz):
    result = []
    if PHASE_CANCELLATION_SEVERE in flags:
        result.append('PHASE_CANCELLATION_SEVERE: a band is out of phase. Check the speaker polarity and turn off any '
                      'stereo widener before you sum to mono.')
    if HAAS_COMB_FILTER_RISK in flags:
        where = f', first at {null_hz:.1f} Hz' if null_hz else ''
        result.append(f'HAAS_COMB_FILTER_RISK: one channel is {request.haas_skew_ms:g} ms late, so what is summed '
                      f'gets comb nulls{where}.')
    if EQUAL_POWER_SUM_CLIP_RISK in flags:
        result.append('EQUAL_POWER_SUM_CLIP_RISK: -3.01 dB each reaches +3.01 dBFS on correlated peaks. The '
                      'configuration uses -6.02 dB instead.')
    if recommended != request.downmix_mode:
        result.append(f'{request.downmix_mode} was requested, but {recommended} is recommended.')
    return result


def analyze(value=None):
    """The whole analysis of a dict or preset name: losses, headroom, recommendation, flags and checked YAML."""
    request = parse_request(value)
    text = _yaml_text(request, build_camilladsp_config(request))
    lint, broken = audit_yaml(text)
    if broken:
        raise DownmixError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')

    flags = diagnostic_flags(request, no_clip_verified=True)    # the audit above has verified it
    recommended, reason = recommend_mode(request)
    null_hz = comb_first_null_hz(request.haas_skew_ms)
    warnings = _warnings(request, flags, recommended, null_hz)
    law_gain, bands = SUMMING_LAWS[request.summing_law], {}
    for band in BANDS:
        corr = getattr(request, f'{band}_corr')
        loss = cancellation_loss_db(corr)
        bands[band] = {'correlation': corr, 'amplitude_factor': mono_sum_amplitude_factor(corr),
                       'cancellation_loss_db': loss, 'at_loss_floor': loss == LOSS_FLOOR_DB}
    settings = dataclasses.asdict(request)
    report = _rounded({
        'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
        'verdict': 'warn' if warnings else 'pass', 'name': settings.pop('name'), 'settings': settings,
        'bands': bands,
        'headroom': {'requested_summing_gain_db': law_gain,
                     'requested_coherent_peak_dbfs': coherent_peak_db(law_gain),
                     'safety_trim_db': min(SUMMING_LAWS[EQUAL_VOLTAGE] - law_gain, 0.0),
                     'effective_summing_gain_db': SAFE_SUM_GAIN_DB + request.mixer_gain_db,
                     'effective_coherent_peak_dbfs': coherent_peak_db(SAFE_SUM_GAIN_DB + request.mixer_gain_db),
                     'emitted_peak_gain_db': lint['peak_gain_db']},
        'comb': {'skew_ms': request.haas_skew_ms, 'first_null_hz': null_hz},
        'recommended_mode': recommended, 'recommendation_reason': reason, 'flags': flags, 'warnings': warnings,
        'lint': {key: lint[key] for key in ('verdict', 'violations', 'warnings')}, 'safety_note': SAFETY_NOTE})
    return {**report, 'yaml': text}


def emit_camilladsp_yaml(value=None):
    """The YAML text of ``analyze``, which has passed the audit and the linter."""
    return analyze(value)['yaml']


# ---- presets -------------------------------------------------------------------------------------
# name: (description, request)
PRESETS = {
    'classic_rock_hard_panned_full_mono': (
        'Guitar on the left, keys on the right: mono lets every spot hear both',
        {'bass_corr': 0.8, 'mid_corr': 0.1, 'high_corr': 0.05, 'pan_imbalance_db': 12.0, 'downmix_mode': FULL_MONO}),
    'modern_widened_highs_mono_bass_tops': (
        'Modern mix with solid bass and wide highs: mono bass, stereo tops',
        {'bass_corr': 0.95, 'mid_corr': 0.5, 'high_corr': 0.1, 'pan_imbalance_db': 1.0, 'downmix_mode': MONO_BASS}),
    'out_of_phase_widener_preserve_stereo': (
        'A stereo widener put mids and highs out of phase: do not sum',
        {'bass_corr': 0.3, 'mid_corr': -0.4, 'high_corr': -0.7, 'downmix_mode': STEREO}),
    'haas_delayed_guitar_comb_warn': (
        'Guitar doubled 12 ms late on one side, and full mono requested: comb filtering',
        {'bass_corr': 0.9, 'mid_corr': 0.4, 'high_corr': 0.1, 'pan_imbalance_db': 3.0, 'haas_skew_ms': 12.0,
         'downmix_mode': FULL_MONO}),
    'unsafe_unscaled_0db_mono_sum': (
        'REFUSED: left plus right without attenuation', {'allow_unscaled_0db_mono_sum': True}),
    'unsafe_corr_out_of_range': (
        'REFUSED: a correlation of 1.5 does not exist', {'bass_corr': 1.5}),
}


def preset_request(name):
    """A new dict of a preset for ``analyze``."""
    if not isinstance(name, str) or name not in PRESETS:
        raise DownmixError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {'name': name, **PRESETS[name][1]}


def list_presets():
    """Every preset with its recommended mode, which is None if it is refused."""
    result = []
    for name, (description, _) in PRESETS.items():
        try:
            mode = recommend_mode(parse_request(name))[0]
        except DownmixError:
            mode = None
        result.append({'name': name, 'recommended_mode': mode, 'refused': mode is None, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    head, null_hz = report['headroom'], report['comb']['first_null_hz']
    lines = [f"{report['name']}: {report['verdict']}, {report['settings']['downmix_mode']}",
             '  Band  correlation  amplitude  mono loss']
    lines += [f"  {band:<4}  {item['correlation']:>+11.2f}  {item['amplitude_factor']:>9.3f}  "
              f"{item['cancellation_loss_db']:>+6.2f} dB{' (floor)' if item['at_loss_floor'] else ''}"
              for band, item in report['bands'].items()]
    lines += [f"  Requested law   {head['requested_summing_gain_db']:+.2f} dB each, coherent peak "
              f"{head['requested_coherent_peak_dbfs']:+.2f} dBFS",
              f"  Safe L+R sum    {head['effective_summing_gain_db']:+.2f} dB each, coherent peak "
              f"{head['effective_coherent_peak_dbfs']:+.2f} dBFS",
              f"  First comb null {f'{null_hz:.1f} Hz' if null_hz else 'none'}",
              f"  Recommended     {report['recommended_mode']}: {report['recommendation_reason']}",
              f"  Flags           {', '.join(report['flags'])}",
              *(f'  WARN: {text}' for text in report['warnings']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings",
              report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.stereo_mono_downmix_engine', allow_abbrev=False,
        description='What a mono downmix costs, which one fits, and a CamillaDSP mixer that cannot clip. Read-only.',
        epilog='Input options replace the values of the preset, or the defaults. Exit status: 0 analysed, 2 unsafe or '
               'unusable input.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    source.add_argument('--list-presets', action='store_true', help='list the presets')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    values = parser.add_argument_group('input')
    for field, (low, high) in _LIMITS.items():
        values.add_argument('--' + field.replace('_', '-'), type=float, metavar='N',
                            help=f'{low:g} to {high:g}, default {getattr(Request, field):g}')
    values.add_argument('--downmix-mode', metavar='MODE', help=', '.join(MODES))
    values.add_argument('--summing-law', metavar='LAW', help=', '.join(SUMMING_LAWS))
    values.add_argument('--allow-unscaled-0db-mono-sum', action='store_true', default=None, help='always refused')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<37} {item['description']}" for item in found))
        return 0
    try:
        value = preset_request(options.preset) if options.preset is not None else {}
        given = {field: getattr(options, field) for field in _FIELDS if getattr(options, field, None) is not None}
        if value and given:
            value['name'] += ' (changed)'
        report = analyze({**value, **given})
    except DownmixError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    if options.emit_yaml:
        print(report['yaml'], end='')
    else:
        print(json.dumps(report, indent=2, allow_nan=False) if options.json else format_report(report))
    return 0


def main(argv=None):
    """Run the command line. 0 is a finished analysis, 2 unsafe or unusable input."""
    try:
        code = _run(argv)
        sys.stdout.flush()
        return code
    except BrokenPipeError:                 # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
