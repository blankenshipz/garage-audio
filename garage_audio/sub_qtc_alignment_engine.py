"""Thiele-Small box alignment of a subwoofer: Qtc, EBP and cut-only damping of a boomy sealed box (stdlib only).

``analyze`` takes the driver, the box and the protection, and returns the alignment, its flags and a linted CamillaDSP
configuration. All formulas are small-signal and lossless:

    EBP = Fs / Qes                          below 50 favors a sealed box, above 90 a ported one, 50 to 90 either

Sealed box:

    Vb_eff = 1.15 Vb with polyfil stuffing, else Vb
    alpha  = Vas / Vb_eff                   compliance ratio
    Qtc    = Qts sqrt(1 + alpha)
    Fc     = Fs sqrt(1 + alpha)
    |H|^2  = u^4 / ((1 - u^2)^2 + u^2 / Qtc^2), u = f / Fc
    A      = 1 / Qtc^2 - 2
    F3     = Fc sqrt((A + sqrt(A^2 + 4)) / 2)
    peak   = 0 dB for Qtc <= 1 / sqrt(2), else 20 log10(Qtc^2 / sqrt(Qtc^2 - 0.25)) dB
    f_peak = Fc / sqrt(1 - 1 / (2 Qtc^2))   only for Qtc > 1 / sqrt(2)

Above a Qtc of 0.85 (a hump of 0.43 dB, growing to 1.25 dB at 1.0) the hump gets one Peaking cut of -peak dB at f_peak.
Its Q is fixed at 0.7071: the box response and this cut together then stay at or below 0 dB. A narrower cut would leave
shoulders beside f_peak. The price is a shallow dip, 0.23 dB for Qtc 1.15 and 0.64 dB for 1.5. There is never a boost,
so also no Linkwitz transform that lifts the bass.

Ported box: a subsonic high-pass at or above max(18 Hz, 0.75 Fb) is mandatory, and the ratios Vb / Vas and Fb / Fs are
compared with common ranges. No ported response is calculated.

Nothing here plays sound, opens a device or applies a setting, and the same input always gives the same result.
"""
import argparse
import json
import math
import os
import sys

from .agent_policy_engine import LIMITER_DBFS
from .dsp_linter import lint_dsp_config
from .multi_seat_eq_consensus_engine import parse_emitted_yaml, to_yaml
from .multisub_optimizer_engine import CHUNK_SIZE, SAMPLE_RATE_HZ

SCHEMA_VERSION = 1
ENCLOSURES = ('sealed', 'ported')

# ---- flags and their thresholds
SEALED_QTC_OPTIMAL = 'SEALED_QTC_OPTIMAL'
SEALED_HIGH_QTC_BOOMY_DAMPED = 'SEALED_HIGH_QTC_BOOMY_DAMPED'
SEALED_OVERDAMPED_LARGE_BOX = 'SEALED_OVERDAMPED_LARGE_BOX'
EBP_ENCLOSURE_MISMATCH_WARN = 'EBP_ENCLOSURE_MISMATCH_WARN'
PORTED_SUBSONIC_GUARD_ACTIVE = 'PORTED_SUBSONIC_GUARD_ACTIVE'
NO_POSITIVE_LINKWITZ_BOOST_VERIFIED = 'NO_POSITIVE_LINKWITZ_BOOST_VERIFIED'
OPTIMAL_QTC = (0.60, 0.80)
BOOMY_QTC = 0.85
OVERDAMPED_QTC = 0.55
EBP_SEALED_BELOW, EBP_PORTED_ABOVE = 50.0, 90.0
EBP_MISMATCH_SEALED_ABOVE, EBP_MISMATCH_PORTED_BELOW = 95.0, 45.0
BUTTERWORTH_QTC = 1 / math.sqrt(2)

# ---- hard safety limits; no option relaxes them
FS_MAX_HZ, QTS_MAX, QES_MAX, VOLUME_MAX_LITERS = 200.0, 2.5, 3.0, 2000.0     # each is above 0 and at most this
FB_ABOVE_HZ, FB_MAX_HZ = 5.0, 120.0
HPF_FLOOR_HZ, HPF_FB_SHARE, HPF_MAX_HZ = 18.0, 0.75, 120.0
DAMPING_MAX_HZ, DAMPING_MAX_DB = 500.0, 24.0        # a sealed box beyond these is no subwoofer, or a typing error

POLYFIL_FACTOR = 1.15
DAMPING_Q = 0.7071
DEFAULT_LIMITER_DB = -1.0
# Rules of thumb for a ported box; outside them there is a note, not a refusal.
VB_VAS_RANGE, FB_FS_RANGE = (0.3, 2.0), (0.7, 1.4)
QTC_TOLERANCE = 1e-9

REQUIRED = ('fs_hz', 'qts', 'qes', 'vas_liters', 'vb_liters', 'enclosure_type')
FIELDS = (*REQUIRED, 'fb_hz', 'polyfil_stuffing', 'sub_hpf_hz', 'limiter_db', 'allow_positive_linkwitz_boost')
SAFETY_NOTE = 'Read-only: no sound was played and no setting was applied.'

PRESETS = {
    'butterworth_12in_sealed_qtc_071_optimal': (
        '12 inch driver in 60 L sealed: maximally flat.',
        {'fs_hz': 25.0, 'qts': 0.5, 'qes': 0.55, 'vas_liters': 60.0, 'vb_liters': 60.0, 'enclosure_type': 'sealed'}),
    'under_bench_compact_car_sub_qtc_115_boomy': (
        'Car subwoofer in a 17.8 L sealed box under the bench: boomy, gets a cut.',
        {'fs_hz': 30.0, 'qts': 0.55, 'qes': 0.62, 'vas_liters': 60.0, 'vb_liters': 17.8, 'enclosure_type': 'sealed'}),
    'ported_15in_garage_sub_30hz_fb_guarded': (
        '15 inch driver in 170 L ported at 30 Hz, with the subsonic high-pass.',
        {'fs_hz': 29.0, 'qts': 0.31, 'qes': 0.33, 'vas_liters': 220.0, 'vb_liters': 170.0, 'enclosure_type': 'ported',
         'fb_hz': 30.0}),
    'ebp_mismatch_low_ebp_in_ported_box_warn': (
        'Driver with an EBP of 37 in a ported box: a sealed one suits it better.',
        {'fs_hz': 26.0, 'qts': 0.6, 'qes': 0.7, 'vas_liters': 80.0, 'vb_liters': 90.0, 'enclosure_type': 'ported',
         'fb_hz': 26.0}),
    'unsafe_positive_linkwitz_transform_boost': (
        'Asks for a Linkwitz transform that boosts the bass. Refused.',
        {'fs_hz': 30.0, 'qts': 0.55, 'qes': 0.62, 'vas_liters': 60.0, 'vb_liters': 17.8, 'enclosure_type': 'sealed',
         'allow_positive_linkwitz_boost': True}),
    'unsafe_qts_exceeds_qes': (
        'Qts above Qes, which no driver can have. Refused.',
        {'fs_hz': 28.0, 'qts': 0.6, 'qes': 0.45, 'vas_liters': 80.0, 'vb_liters': 60.0, 'enclosure_type': 'sealed'}),
}


class QtcAlignmentError(ValueError):
    """An input that is refused, with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- formulas ------------------------------------------------------------------------------------
def efficiency_bandwidth_product(fs_hz, qes):
    return fs_hz / qes


def ebp_recommendation(ebp):
    return 'sealed' if ebp < EBP_SEALED_BELOW else 'ported' if ebp > EBP_PORTED_ABOVE else 'either'


def effective_volume_liters(vb_liters, polyfil_stuffing=False):
    return POLYFIL_FACTOR * vb_liters if polyfil_stuffing else vb_liters


def sealed_alignment(fs_hz, qts, vas_liters, vb_eff_liters):
    """(alpha, Qtc, Fc) of a sealed box."""
    alpha = vas_liters / vb_eff_liters
    stiffening = math.sqrt(1 + alpha)
    return alpha, qts * stiffening, fs_hz * stiffening


def f3_hz(fc_hz, qtc):
    """The exact -3 dB (half power) frequency of a sealed box."""
    a = 1 / qtc ** 2 - 2
    return fc_hz * math.sqrt((a + math.sqrt(a * a + 4)) / 2)


def resonance_peak(fc_hz, qtc):
    """(peak in dB, its frequency) of a sealed box; (0.0, None) without a hump."""
    if qtc <= BUTTERWORTH_QTC + QTC_TOLERANCE:
        return 0.0, None
    return 20 * math.log10(qtc ** 2 / math.sqrt(qtc ** 2 - 0.25)), fc_hz / math.sqrt(1 - 1 / (2 * qtc ** 2))


def subsonic_floor_hz(enclosure_type, fb_hz=None):
    """The lowest high-pass corner that is accepted."""
    return max(HPF_FLOOR_HZ, HPF_FB_SHARE * fb_hz) if enclosure_type == 'ported' else HPF_FLOOR_HZ


# ---- input ---------------------------------------------------------------------------------------
def _number(value, field):
    try:
        usable = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        usable = False
    if not usable:
        raise QtcAlignmentError(f'{field}: must be a finite number')
    return float(value)


def _above(value, field, low, high, unit=''):
    value = _number(value, field)
    if not low < value <= high:
        raise QtcAlignmentError(f'{field}: must be above {low:g} and at most {high:g}{unit}', 'unsafe_request')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise QtcAlignmentError(f'{field}: must be true or false')
    return value


def parse_request(values):
    """The checked fields of a dict, with the defaults filled in. ``None`` counts as not given."""
    if not isinstance(values, dict):
        raise QtcAlignmentError('request: must be an object')
    if any(key not in FIELDS for key in values):
        raise QtcAlignmentError(f"request: has an unknown field; allowed: {', '.join(FIELDS)}", 'unknown_field')
    given = {key: value for key, value in values.items() if value is not None}
    for key in REQUIRED:
        if key not in given:
            raise QtcAlignmentError(f'{key}: is missing', 'missing_field')
    if _flag(given.get('allow_positive_linkwitz_boost', False), 'allow_positive_linkwitz_boost'):
        raise QtcAlignmentError('allow_positive_linkwitz_boost: refused; a Linkwitz transform that boosts the bass '
                                'multiplies cone excursion and amplifier power. This engine only cuts.',
                                'unsafe_request')
    enclosure = given['enclosure_type']
    if not isinstance(enclosure, str) or enclosure not in ENCLOSURES:
        raise QtcAlignmentError(f"enclosure_type: must be one of {', '.join(ENCLOSURES)}")
    checked = {
        'fs_hz': _above(given['fs_hz'], 'fs_hz', 0, FS_MAX_HZ, ' Hz'),
        'qts': _above(given['qts'], 'qts', 0, QTS_MAX),
        'qes': _above(given['qes'], 'qes', 0, QES_MAX),
        'vas_liters': _above(given['vas_liters'], 'vas_liters', 0, VOLUME_MAX_LITERS, ' L'),
        'vb_liters': _above(given['vb_liters'], 'vb_liters', 0, VOLUME_MAX_LITERS, ' L'),
        'enclosure_type': enclosure,
        'fb_hz': _above(given['fb_hz'], 'fb_hz', FB_ABOVE_HZ, FB_MAX_HZ, ' Hz') if 'fb_hz' in given else None,
        'polyfil_stuffing': _flag(given.get('polyfil_stuffing', False), 'polyfil_stuffing')}
    if checked['qts'] > checked['qes']:
        raise QtcAlignmentError(f"qts: {checked['qts']:g} is above qes {checked['qes']:g}, which is impossible, as "
                                '1/Qts = 1/Qes + 1/Qms', 'unsafe_request')
    if enclosure == 'ported' and checked['fb_hz'] is None:
        raise QtcAlignmentError('fb_hz: is missing; a ported box needs its tuning for the subsonic high-pass',
                                'missing_field')

    floor = subsonic_floor_hz(enclosure, checked['fb_hz'])
    corner = _number(given.get('sub_hpf_hz', floor), 'sub_hpf_hz')
    if corner < floor:
        reason = f' (the higher of 18 Hz and 0.75 of the tuning of {checked["fb_hz"]:g} Hz)' \
            if enclosure == 'ported' else ''
        raise QtcAlignmentError(f'sub_hpf_hz: {corner:g} Hz is refused, as it is below the floor of {floor:g} Hz'
                                f'{reason}', 'unsafe_request')
    if corner > HPF_MAX_HZ:
        raise QtcAlignmentError(f'sub_hpf_hz: must be at most {HPF_MAX_HZ:g} Hz')
    limiter = _number(given.get('limiter_db', DEFAULT_LIMITER_DB), 'limiter_db')
    if not LIMITER_DBFS[0] <= limiter <= LIMITER_DBFS[1]:
        raise QtcAlignmentError(f'limiter_db: must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS',
                                'unsafe_request')
    return {**checked, 'sub_hpf_hz': corner, 'limiter_db': limiter, 'allow_positive_linkwitz_boost': False}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_camilladsp_config(request, damping=None):
    """A checked request as a CamillaDSP configuration: one subwoofer output, with the limiter last."""
    if request['enclosure_type'] == 'ported':       # 24 dB per octave, as the cone unloads below the tuning
        table = {'subsonic_highpass': {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': request['sub_hpf_hz'], 'order': 4}}}
    else:
        table = {'subsonic_highpass': {'type': 'Biquad', 'parameters': {
            'type': 'Highpass', 'freq': request['sub_hpf_hz'], 'q': 0.7071}}}
    if damping:
        table['qtc_damping_cut'] = {'type': 'Biquad', 'parameters': {
            'type': 'Peaking', 'freq': damping['freq_hz'], 'q': damping['q'], 'gain': damping['gain_db']}}
    table['limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': request['limiter_db'], 'soft_clip': False}}
    device = {'type': 'Alsa', 'format': 'S32_LE'}
    half = -6.0206                                  # two inputs at half level cannot add up to more than 0 dB
    return {'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE, 'volume_limit': 0.0,
                        'capture': {**device, 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER'},
                        'playback': {**device, 'channels': 1, 'device': 'hw:PLAYBACK_PLACEHOLDER'}},
            'filters': table,
            'mixers': {'to_sub': {'channels': {'in': 2, 'out': 1}, 'mapping': [
                {'dest': 0, 'sources': [{'channel': 0, 'gain': half}, {'channel': 1, 'gain': half}]}]}},
            'pipeline': [{'type': 'Mixer', 'name': 'to_sub'},
                         {'type': 'Filter', 'channels': [0], 'names': list(table)}]}


def _yaml_text(name, config):
    notes = [f'Cut-only subwoofer alignment: {name}', 'Output: 0 subwoofer, from both inputs',
             'Replace both device names, and set the format and channel counts of your interface.',
             'There is no crossover low-pass here: add the one of your system.',
             'Never boost, and never remove the limiter or the subsonic high-pass.']
    return '\n'.join([*(f'# {line}' for line in notes), '---', to_yaml(config), ''])


def audit_yaml(text, fb_hz=None):
    """(lint result, every broken rule) of an emitted text, read back from the text. ``fb_hz`` is for a ported box."""
    config = parse_emitted_yaml(text)
    ported = {} if fb_hz is None else {'ported_sub_channels': [0], 'port_tuning_hz': fb_hz}
    report = lint_dsp_config(config, speaker_mode='2.1', **ported)
    lint = {key: report[key] for key in ('verdict', 'violations', 'warnings')}
    found = [*lint['violations'], *lint['warnings']]
    gains = [item['parameters'].get('gain', 0) for item in config['filters'].values()]
    gains += [source['gain'] for mixer in config['mixers'].values() for row in mixer['mapping']
              for source in row['sources']]
    if max(gains) > 0:
        found.append('gain: something boosts.')
    if config['filters'][config['pipeline'][-1]['names'][-1]]['type'] != 'Limiter':
        found.append('pipeline: the limiter must be last.')
    if lint['verdict'] != 'pass' and not found:
        found.append('dsp_linter does not pass the configuration.')
    return lint, found


# ---- analysis ------------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4) + 0.0                # no -0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    return value


def _sealed(request):
    """(numbers, damping cut or None, flags, notes) of a sealed box."""
    volume = effective_volume_liters(request['vb_liters'], request['polyfil_stuffing'])
    alpha, qtc, fc = sealed_alignment(request['fs_hz'], request['qts'], request['vas_liters'], volume)
    corner, (peak, peak_hz) = f3_hz(fc, qtc), resonance_peak(fc, qtc)
    if not all(map(math.isfinite, (alpha, qtc, fc, corner, peak))):
        raise ArithmeticError
    flags, notes, damping = [], [], None
    if OPTIMAL_QTC[0] <= qtc <= OPTIMAL_QTC[1]:
        flags.append(SEALED_QTC_OPTIMAL)
    elif qtc < OVERDAMPED_QTC:
        flags.append(SEALED_OVERDAMPED_LARGE_BOX)
        notes.append('The box is larger than the driver needs: the bass falls early, and a smaller box would do.')
    elif qtc > BOOMY_QTC:
        if peak_hz > DAMPING_MAX_HZ or peak > DAMPING_MAX_DB:
            raise QtcAlignmentError(
                f'vb_liters: the box is far too small for this driver (Qtc {qtc:.3g}, hump of {peak:.3g} dB at '
                f'{peak_hz:.4g} Hz); check the values', 'unusable_alignment')
        flags.append(SEALED_HIGH_QTC_BOOMY_DAMPED)
        damping = {'type': 'Peaking', 'freq_hz': round(peak_hz, 2), 'q': DAMPING_Q, 'gain_db': -round(peak, 2)}
        notes.append('The cut flattens the hump, but it adds no deep bass. A larger box lowers Qtc and Fc.')
    if request['fb_hz'] is not None:
        notes.append('fb_hz is ignored: a sealed box has no tuning.')
    return {'vb_eff_liters': volume, 'alpha': alpha, 'qtc': qtc, 'fc_hz': fc, 'f3_hz': corner, 'peak_db': peak,
            'peak_hz': peak_hz}, damping, flags, notes


def _ported(request):
    """(numbers, None, flags, notes) of a ported box."""
    numbers = {'fb_hz': request['fb_hz'], 'vb_vas_ratio': request['vb_liters'] / request['vas_liters'],
               'fb_fs_ratio': request['fb_hz'] / request['fs_hz'],
               'subsonic_floor_hz': subsonic_floor_hz('ported', request['fb_hz'])}
    if not all(map(math.isfinite, numbers.values())):
        raise ArithmeticError
    notes = [f'{label} is {numbers[key]:.3g}, outside the common {low:g} to {high:g}: check the box in a simulation.'
             for label, key, (low, high) in (('Vb / Vas', 'vb_vas_ratio', VB_VAS_RANGE),
                                             ('Fb / Fs', 'fb_fs_ratio', FB_FS_RANGE))
             if not low <= numbers[key] <= high]
    if request['polyfil_stuffing']:
        notes.append('polyfil_stuffing is ignored: the added volume is only counted for a sealed box.')
    return numbers, None, [PORTED_SUBSONIC_GUARD_ACTIVE], notes


def preset_request(name):
    """The fields of a preset, as a new dict."""
    if not isinstance(name, str) or name not in PRESETS:
        raise QtcAlignmentError(f"preset: unknown; use one of {', '.join(PRESETS)}", 'unknown_preset')
    return dict(PRESETS[name][1])


def analyze(value, name=None):
    """The alignment, flags and linted YAML of a dict of FIELDS or a preset name. Refusals raise QtcAlignmentError."""
    if isinstance(value, str):
        value, name = preset_request(value), value
    name = name if name in PRESETS else 'custom'
    request = parse_request(value)
    sealed = request['enclosure_type'] == 'sealed'
    try:
        ebp = efficiency_bandwidth_product(request['fs_hz'], request['qes'])
        if not math.isfinite(ebp):
            raise ArithmeticError
        numbers, damping, flags, notes = (_sealed if sealed else _ported)(request)
    except ArithmeticError:
        raise QtcAlignmentError('request: these values give no finite alignment; check the units',
                                'unusable_alignment') from None
    favors = ebp_recommendation(ebp)
    if ebp > EBP_MISMATCH_SEALED_ABOVE if sealed else ebp < EBP_MISMATCH_PORTED_BELOW:
        flags.append(EBP_ENCLOSURE_MISMATCH_WARN)
        notes.append(f"An EBP of {ebp:.3g} favors a {favors} box, not a {request['enclosure_type']} one.")

    text = _yaml_text(name, build_camilladsp_config(request, damping))
    lint, broken = audit_yaml(text, None if sealed else request['fb_hz'])
    if broken:                                      # fail closed
        raise QtcAlignmentError('emitted configuration refused: ' + ' '.join(broken), 'lint_failed')
    flags.append(NO_POSITIVE_LINKWITZ_BOOST_VERIFIED)
    return {**_rounded({
        'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'live_sound_changed': False, 'name': name,
        'verdict': 'warn' if EBP_ENCLOSURE_MISMATCH_WARN in flags else 'pass', 'inputs': request,
        'ebp': ebp, 'ebp_favors': favors, 'alignment': numbers, 'damping_filter': damping}),
        'flags': flags, 'notes': notes, 'lint': lint, 'safety_note': SAFETY_NOTE, 'yaml': text}


def emit_camilladsp_yaml(value):
    """Only the checked configuration text of ``analyze``."""
    return analyze(value)['yaml']


def list_presets():
    result = []
    for name, (description, values) in PRESETS.items():
        try:
            parse_request(values)
            refused = False
        except QtcAlignmentError:
            refused = True
        result.append({'name': name, 'refused': refused, 'description': description})
    return result


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """A report for people."""
    given, found, cut = report['inputs'], report['alignment'], report['damping_filter']
    lines = [f"{report['name']}: {report['verdict']}",
             f"  Driver     Fs {given['fs_hz']:g} Hz, Qts {given['qts']:g}, Qes {given['qes']:g}, "
             f"Vas {given['vas_liters']:g} L",
             f"  EBP        {report['ebp']:.1f}, favors: {report['ebp_favors']}"]
    if given['enclosure_type'] == 'sealed':
        stuffed = f", counts as {found['vb_eff_liters']:g} L with polyfil" if given['polyfil_stuffing'] else ''
        lines += [f"  Box        sealed, {given['vb_liters']:g} L{stuffed}, alpha {found['alpha']:.3f}",
                  f"  Alignment  Qtc {found['qtc']:.3f}, Fc {found['fc_hz']:.1f} Hz, F3 {found['f3_hz']:.1f} Hz",
                  f"  Hump       {found['peak_db']:.2f} dB" + (f" at {found['peak_hz']:.1f} Hz" if cut else ''),
                  '  Damping    ' + (f"Peaking {cut['gain_db']:.2f} dB at {cut['freq_hz']:g} Hz, Q {cut['q']:g}"
                                     if cut else 'none needed')]
    else:
        lines += [f"  Box        ported, {given['vb_liters']:g} L, Fb {found['fb_hz']:g} Hz",
                  f"  Ratios     Vb/Vas {found['vb_vas_ratio']:.2f}, Fb/Fs {found['fb_fs_ratio']:.2f}"]
    floor = found.get('subsonic_floor_hz', HPF_FLOOR_HZ)
    lines += [f"  Protection high-pass {given['sub_hpf_hz']:g} Hz (floor {floor:g} Hz), "
              f"limiter {given['limiter_db']:g} dBFS",
              *(f'  [{flag}]' for flag in report['flags']), *(f'  Note: {text}' for text in report['notes']),
              f"  dsp_linter: {report['lint']['verdict']}, {len(report['lint']['violations'])} violations, "
              f"{len(report['lint']['warnings'])} warnings", report['safety_note']]
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.sub_qtc_alignment_engine', allow_abbrev=False,
        description='Sealed Qtc alignment, EBP and cut-only damping of a subwoofer. Read-only.',
        epilog='Exit status: 0 analysed, 2 unsafe or unusable input.')
    parser.add_argument('--preset', metavar='NAME', help='an example; the options below replace its values')
    parser.add_argument('--list-presets', action='store_true', help='list the presets')
    parser.add_argument('--enclosure-type', metavar='TYPE', help=' or '.join(ENCLOSURES))
    for field, text in (('fs_hz', 'free-air resonance'), ('qts', 'total Q'), ('qes', 'electrical Q'),
                        ('vas_liters', 'compliance volume'), ('vb_liters', 'net box volume'),
                        ('fb_hz', 'port tuning, mandatory for a ported box'),
                        ('sub_hpf_hz', 'subsonic high-pass; default: the lowest that is safe'),
                        ('limiter_db', f'limiter in dBFS; default {DEFAULT_LIMITER_DB:g}')):
        parser.add_argument('--' + field.replace('_', '-'), type=float, metavar='N', help=text)
    parser.add_argument('--polyfil-stuffing', action=argparse.BooleanOptionalAction, default=None,
                        help='count 15 %% more volume for a stuffed sealed box')
    parser.add_argument('--allow-positive-linkwitz-boost', action='store_true', default=None, help='always refused')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    if options.list_presets:
        found = list_presets()
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'presets': found}, indent=2) if options.json else
              '\n'.join(f"{item['name']:<42} {item['description']}" for item in found))
        return 0
    given = {field: getattr(options, field) for field in FIELDS if getattr(options, field) is not None}
    try:
        base = preset_request(options.preset) if options.preset is not None else {}
        report = analyze({**base, **given}, None if given else options.preset)
    except QtcAlignmentError as error:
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
    except BrokenPipeError:                         # the reader left, as with ``| head``
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


if __name__ == '__main__':
    sys.exit(main())
