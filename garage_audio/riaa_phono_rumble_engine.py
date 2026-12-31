"""Vinyl phono headroom, cut-only RIAA de-emphasis and subsonic rumble-filter engine (stdlib only).

``analyze(preset=None, **values)`` returns the report of one phono chain as plain JSON types, and ``emit_yaml`` its
CamillaDSP configuration as text. The fields are those of DEFAULTS and REQUIRED. Every invalid or unsafe value raises
``RiaaPhonoRumbleError``, a ``ValueError`` whose message starts with the name of the field.

Level at the ADC, for the rated cartridge output at a groove velocity of 5 cm/s (1 kHz):

* Vrms = cartridge_output_mv / 1000 * 10^(preamp_gain_db / 20)
* nominal dBFS = 20 log10(Vrms / adc_max_vrms), so 0 dBFS is a sine at the full scale of the input.
* click peak dBFS = nominal + pop_transient_headroom_db
* ADC clip margin = 0 - click peak. The margin to the warning threshold is -1 - click peak. Both are reported.
* Recommended gain, if the click peak is above -1 dBFS or the nominal level below -36 dBFS:
  gain + (target - click peak), held within 0 to 80 dB, with the target click peak at -3 dBFS. A click headroom H above
  33 dB raises the target to H - 36, but never above -1 dBFS. Otherwise the present gain is the recommended one.

RIAA de-emphasis, with T1 = 3180 us (50.05 Hz), T2 = 318 us (500.5 Hz), T3 = 75 us (2122.1 Hz) and w = 2 pi f:

* H(f) = (1 + j w T2) / ((1 + j w T1) (1 + j w T3))
* dB(f) = 10 log10(1 + (w T2)^2) - 10 log10(1 + (w T1)^2) - 10 log10(1 + (w T3)^2)
* Cut-only curve = dB(f) - dB(20 Hz): 0 dB at 20 Hz, about -19.27 dB at 1 kHz and -38.89 dB at 20 kHz.

Digital RIAA is a cascade of three cuts, never a bass boost:

* HighshelfFO of -20 dB at 1 / (2 pi sqrt(T1 T2)) = 158.3 Hz. With A = 10^(gain / 40), a first-order high shelf is
  A (A s + w0) / (s + A w0): its pole is at 50.05 Hz and its zero at 500.5 Hz, which are exactly T1 and T2.
* HighshelfFO near 6 kHz plus a small Highshelf trim with Q = shelf_q, for T3. A plain first-order low-pass at 2122 Hz
  would fall too much near half the sample rate. Corners and gains are fitted by least squares; the greatest error
  from 20 Hz to 20 kHz is reported, and one above 0.5 dB is refused.
* Its gain is 0 dB at DC, so it lies dB(20 Hz) = -0.64 dB below the cut-only curve, everywhere below 0 dB.

Rumble high-pass (Linkwitz-Riley, 4th order: two Butterworth sections of 2nd order, -6.02 dB at the corner):

* |H| = r^4 / (1 + r^4), with r = f / corner.
* Floor = 18 Hz for a sealed subwoofer and max(18, 0.75 Fb) for a ported one. The default is max(20, floor).
* A lower corner is refused. There is no way to switch the filter off.

Warps move the stylus vertically, which is the difference L - R of the two channels. Summing the bass to mono below
100 Hz cancels it, so this is always recommended. The emitted configuration does not contain it.

Flags: ADC_CLICK_CLIP_RISK (click peak > -1 dBFS), ADC_UNDERDRIVEN_NOISE_FLOOR_WARN (nominal < -36 dBFS),
PORTED_SUB_RUMBLE_GUARD_ACTIVE (ported, floor enforced), DIGITAL_RIAA_CUT_ONLY_ACTIVE, MONO_BASS_WARP_CANCEL_RECOMMENDED
(always), and PHONO_CHAIN_OPTIMAL (neither of the first two; the rumble floor holds for every report).

The configuration is read back, checked by ``dsp_linter`` and only returned without violations and warnings.
Read-only: nothing here opens a device or a network connection, plays or applies a setting.
"""
import argparse
import json
import math
import re
import sys

from .dsp_linter import lint_dsp_config
from .subwoofer_excursion_protection_engine import parse_yaml

SCHEMA_VERSION = 1
SAMPLE_RATE_HZ = 48000

RIAA_T1_S, RIAA_T2_S, RIAA_T3_S = 3180e-6, 318e-6, 75e-6
THIRD_OCTAVES_HZ = (20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600,
                    2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000)
MAX_RIAA_ERROR_DB = 0.5

CLICK_CLIP_DBFS, UNDERDRIVEN_DBFS, TARGET_CLICK_PEAK_DBFS = -1.0, -36.0, -3.0
MIN_RUMBLE_HPF_HZ, DEFAULT_RUMBLE_HPF_HZ, PORTED_HPF_SHARE = 18.0, 20.0, 0.75
RUMBLE_HPF_ORDER = 4
MONO_BASS_BELOW_HZ = 100.0

CLIP = 'ADC_CLICK_CLIP_RISK'
UNDERDRIVEN = 'ADC_UNDERDRIVEN_NOISE_FLOOR_WARN'
PORTED_GUARD = 'PORTED_SUB_RUMBLE_GUARD_ACTIVE'
DIGITAL_RIAA = 'DIGITAL_RIAA_CUT_ONLY_ACTIVE'
MONO_BASS = 'MONO_BASS_WARP_CANCEL_RECOMMENDED'
OPTIMAL = 'PHONO_CHAIN_OPTIMAL'

# Typical rated output in mV. Outside of it there is only a note.
CARTRIDGES = {'mm': (2.0, 10.0), 'high_output_mc': (1.0, 3.5), 'low_output_mc': (0.05, 1.0)}
ENCLOSURES = ('sealed', 'ported')
# The smallest and the largest value, both allowed, and the unit.
LIMITS = {
    'cartridge_output_mv': (0.01, 100.0, 'mV'), 'preamp_gain_db': (0.0, 80.0, 'dB'),
    'adc_max_vrms': (0.01, 100.0, 'Vrms'), 'pop_transient_headroom_db': (6.0, 36.0, 'dB'),
    'port_tuning_fb_hz': (5.0, 200.0, 'Hz'), 'rumble_hpf_hz': (MIN_RUMBLE_HPF_HZ, 150.0, 'Hz'),
    'shelf_q': (0.1, 0.7071, ''), 'limiter_db': (-12.0, -0.1, 'dBFS')}
REQUIRED = ('cartridge_type', 'cartridge_output_mv', 'preamp_gain_db', 'adc_max_vrms', 'sub_enclosure')
DEFAULTS = {'pop_transient_headroom_db': 20.0, 'apply_digital_riaa': False, 'port_tuning_fb_hz': None,
            'rumble_hpf_hz': None, 'shelf_q': 0.7071, 'limiter_db': -1.0, 'allow_positive_riaa_boost': False}
OPTIONAL_NUMBERS = ('port_tuning_fb_hz', 'rumble_hpf_hz')

DEFAULT_PRESET = 'mm_hardware_preamp_ported_sub_optimal'
PRESETS = {
    'mm_hardware_preamp_ported_sub_optimal': {
        'cartridge_type': 'mm', 'cartridge_output_mv': 4.0, 'preamp_gain_db': 40.0, 'adc_max_vrms': 4.9,
        'sub_enclosure': 'ported', 'port_tuning_fb_hz': 32.0},
    'hot_mm_clipping_consumer_adc': {
        'cartridge_type': 'mm', 'cartridge_output_mv': 8.0, 'preamp_gain_db': 40.0, 'adc_max_vrms': 2.0,
        'sub_enclosure': 'sealed'},
    'low_output_mc_flat_preamp_digital_riaa': {
        'cartridge_type': 'low_output_mc', 'cartridge_output_mv': 0.4, 'preamp_gain_db': 60.0, 'adc_max_vrms': 4.9,
        'sub_enclosure': 'sealed', 'apply_digital_riaa': True},
    'concrete_slab_warped_vinyl_sealed_sub': {
        'cartridge_type': 'high_output_mc', 'cartridge_output_mv': 2.0, 'preamp_gain_db': 46.0, 'adc_max_vrms': 4.9,
        'sub_enclosure': 'sealed', 'rumble_hpf_hz': 25.0},
    'unsafe_positive_riaa_boost': {
        'cartridge_type': 'low_output_mc', 'cartridge_output_mv': 0.4, 'preamp_gain_db': 60.0, 'adc_max_vrms': 4.9,
        'sub_enclosure': 'sealed', 'apply_digital_riaa': True, 'allow_positive_riaa_boost': True},
    'unsafe_ported_rumble_hpf_below_floor': {
        'cartridge_type': 'mm', 'cartridge_output_mv': 4.0, 'preamp_gain_db': 40.0, 'adc_max_vrms': 4.9,
        'sub_enclosure': 'ported', 'port_tuning_fb_hz': 32.0, 'rumble_hpf_hz': 20.0},
}


class RiaaPhonoRumbleError(ValueError):
    """A value is invalid or unsafe. The message starts with the name of the field."""


# ---- validation ----------------------------------------------------------------------------------
def _number(field, value):
    low, high, unit = LIMITS[field]
    # The comparison comes before float(), which fails for huge integers. It is false for NaN.
    if type(value) not in (int, float) or not low <= value <= high:
        shown = repr(value) if type(value) is float else type(value).__name__ if type(value) is not int else 'integer'
        raise RiaaPhonoRumbleError(f'{field}: must be a number from {low:g} to {high:g} {unit}'.rstrip()
                                   + f', not {shown}')
    return float(value)


def rumble_floor_hz(sub_enclosure, port_tuning_fb_hz=None):
    """The lowest corner allowed for the rumble high-pass."""
    if sub_enclosure not in ENCLOSURES:
        raise RiaaPhonoRumbleError(f"sub_enclosure: must be one of {', '.join(ENCLOSURES)}")
    if sub_enclosure == 'sealed':
        return MIN_RUMBLE_HPF_HZ
    return max(MIN_RUMBLE_HPF_HZ, PORTED_HPF_SHARE * _number('port_tuning_fb_hz', port_tuning_fb_hz))


def validate(values):
    """The complete, checked fields. Anything unsafe raises RiaaPhonoRumbleError."""
    unknown = sorted(set(values) - set(REQUIRED) - set(DEFAULTS), key=str)
    if unknown:
        raise RiaaPhonoRumbleError(f"{unknown[0]}: is not a known field")
    for field in REQUIRED:
        if values.get(field) is None:
            raise RiaaPhonoRumbleError(f'{field}: is required')
    setup = {**DEFAULTS, **values}
    for field, choices in (('cartridge_type', tuple(CARTRIDGES)), ('sub_enclosure', ENCLOSURES)):
        if not isinstance(setup[field], str) or setup[field] not in choices:
            raise RiaaPhonoRumbleError(f"{field}: must be one of {', '.join(choices)}")
    for field in ('apply_digital_riaa', 'allow_positive_riaa_boost'):
        if type(setup[field]) is not bool:
            raise RiaaPhonoRumbleError(f'{field}: must be true or false')
    if setup['allow_positive_riaa_boost']:
        raise RiaaPhonoRumbleError('allow_positive_riaa_boost: refused. A RIAA bass boost of up to 19 dB overloads the '
                                   'converter and the subwoofer; the curve is only applied as a cut')
    for field in LIMITS:
        if setup[field] is not None or field not in OPTIONAL_NUMBERS:
            setup[field] = _number(field, setup[field])
    if setup['sub_enclosure'] == 'ported' and setup['port_tuning_fb_hz'] is None:
        raise RiaaPhonoRumbleError('port_tuning_fb_hz: is required for a ported subwoofer')
    floor = rumble_floor_hz(setup['sub_enclosure'], setup['port_tuning_fb_hz'])
    if setup['rumble_hpf_hz'] is None:
        setup['rumble_hpf_hz'] = max(DEFAULT_RUMBLE_HPF_HZ, floor)
    elif setup['rumble_hpf_hz'] < floor:
        raise RiaaPhonoRumbleError(
            f"rumble_hpf_hz: {setup['rumble_hpf_hz']:g} Hz is below the floor of {floor:g} Hz, which is 0.75 times the "
            f"port tuning of {setup['port_tuning_fb_hz']:g} Hz. Below its tuning a ported driver is not held back")
    return setup


def _merge(preset, values):
    if preset is None:
        return dict(values)
    if not isinstance(preset, str) or preset not in PRESETS:
        raise RiaaPhonoRumbleError(f"preset: must be one of {', '.join(PRESETS)}")
    return {**PRESETS[preset], **values}


# ---- formulas ------------------------------------------------------------------------------------
def preamp_output_vrms(cartridge_output_mv, preamp_gain_db):
    return cartridge_output_mv / 1000 * 10 ** (preamp_gain_db / 20)


def nominal_dbfs(vrms, adc_max_vrms):
    return 20 * math.log10(vrms / adc_max_vrms)


def recommended_gain_db(gain_db, nominal, headroom_db):
    """The gain to set. It is the present one unless clicks clip or the input is driven too low."""
    peak = nominal + headroom_db
    if peak <= CLICK_CLIP_DBFS and nominal >= UNDERDRIVEN_DBFS:
        return gain_db
    target = min(CLICK_CLIP_DBFS, max(TARGET_CLICK_PEAK_DBFS, UNDERDRIVEN_DBFS + headroom_db))
    return min(80.0, max(0.0, gain_db + target - peak))


def riaa_db(freq_hz):
    """The exact de-emphasis in dB, which is 0 dB at DC."""
    def part(seconds):
        return 10 * math.log10(1 + (2 * math.pi * freq_hz * seconds) ** 2)
    return part(RIAA_T2_S) - part(RIAA_T1_S) - part(RIAA_T3_S)


def riaa_cut_only_db(freq_hz):
    """The de-emphasis with 0 dB at 20 Hz. It is above 0 dB below 20 Hz, so only 20 Hz and up are accepted."""
    if not freq_hz >= 20:
        raise RiaaPhonoRumbleError('freq_hz: the cut-only curve starts at 20 Hz')
    return riaa_db(freq_hz) - riaa_db(20)


def rumble_hpf_db(freq_hz, corner_hz):
    """The 4th-order Linkwitz-Riley high-pass in dB."""
    ratio = (freq_hz / corner_hz) ** 4
    return 20 * math.log10(ratio / (1 + ratio))


def _shelf_db(freq_hz, corner_hz, gain_db, q=None):
    """A digital high shelf as CamillaDSP calculates it: first order without a Q, otherwise the RBJ cookbook one."""
    # Both come from the bilinear transform, so the analog formula holds at the warped frequency.
    s = 1j * math.tan(math.pi * freq_hz / SAMPLE_RATE_HZ) / math.tan(math.pi * corner_hz / SAMPLE_RATE_HZ)
    size = 10 ** (gain_db / 40)
    if q is None:
        return 20 * math.log10(abs(size * (size * s + 1) / (s + size)))
    slope = math.sqrt(size) / q * s
    return 20 * math.log10(abs(size * (size * s * s + slope + 1) / (s * s + slope + size)))


def _cascade_db(freq_hz, shelves):
    return sum(_shelf_db(freq_hz, *shelf) for shelf in shelves)


def riaa_cascade(shelf_q):
    """((Hz, dB, Q or None), ...) of the three cuts, and the greatest error in dB from 20 Hz to 20 kHz."""
    shelf_q = _number('shelf_q', shelf_q)
    bass = (round(1 / (2 * math.pi * math.sqrt(RIAA_T1_S * RIAA_T2_S)), 4), -20.0, None)
    rest = [(freq, riaa_db(freq) - _shelf_db(freq, *bass)) for freq in THIRD_OCTAVES_HZ]

    def shelves(point):
        return (point[0], point[1], None), (point[2], point[3], shelf_q)

    def cost(point):
        if not (1000 < point[0] < 20000 and -40 < point[1] <= 0 and 1000 < point[2] < 20000 and -20 < point[3] <= 0):
            return math.inf
        return sum((_cascade_db(freq, shelves(point)) - wanted) ** 2 for freq, wanted in rest)

    point, steps = [5700.0, -18.0, 15000.0, -2.3], [0.1] * 4
    best = cost(point)
    while max(steps) > 1e-3:                # a pattern search along each value; every step is deterministic
        for index in range(4):
            for sign in (1, -1):
                trial = list(point)
                trial[index] *= 1 + sign * steps[index]
                if (value := cost(trial)) < best:
                    point, best = trial, value
                    steps[index] *= 1.3
                    break
            else:
                steps[index] *= 0.6
    found = (bass, *shelves([round(value, 4) for value in point]))
    error = max(abs(_cascade_db(freq, found) - riaa_db(freq)) for freq in THIRD_OCTAVES_HZ)
    if error > MAX_RIAA_ERROR_DB:
        raise RiaaPhonoRumbleError(f'shelf_q: the RIAA cascade is {error:.2f} dB off with this Q')
    return found, error


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(setup):
    """The configuration of a checked setup as a dict."""
    # Rounded up, so that six decimals never put the corner below the floor.
    corner = math.ceil(round(setup['rumble_hpf_hz'] * 1e6, 3)) / 1e6
    filters = {'rumble_highpass': {'type': 'BiquadCombo', 'parameters': {
        'type': 'LinkwitzRileyHighpass', 'freq': corner, 'order': RUMBLE_HPF_ORDER}}}
    if setup['apply_digital_riaa']:
        shelves, _ = riaa_cascade(setup['shelf_q'])
        for name, (freq, gain, q) in zip(('riaa_bass_turnover', 'riaa_treble_cut', 'riaa_treble_trim'), shelves):
            shape = {'type': 'HighshelfFO', 'freq': freq, 'gain': gain} if q is None else {
                'type': 'Highshelf', 'freq': freq, 'gain': gain, 'q': q}
            filters[name] = {'type': 'Biquad', 'parameters': shape}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {
        'clip_limit': round(setup['limiter_db'], 6), 'soft_clip': False}}
    return {
        'devices': {
            'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'phono_capture', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': 2, 'device': 'main_playback', 'format': 'S32_LE'}},
        'mixers': {'phono_stereo': {'channels': {'in': 2, 'out': 2}, 'mapping': [
            {'dest': channel, 'sources': [{'channel': channel, 'gain': 0.0}]} for channel in (0, 1)]}},
        'filters': filters,
        'pipeline': [{'type': 'Mixer', 'name': 'phono_stereo'}] + [
            {'type': 'Filter', 'channels': [channel], 'names': list(filters)} for channel in (0, 1)]}


def _yaml_scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_yaml_scalar, value))}]"
    if isinstance(value, float):                    # never with an exponent
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, str) and not re.fullmatch(r'[A-Za-z_]\w*', value):
        return json.dumps(value)
    return str(value)


def _yaml_lines(value, indent=0):
    lines, pad = [], ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            lines += [f'{pad}{key}:', *_yaml_lines(item, indent + 2)]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            lines.append(f'{pad}{key}:')
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                lines += [f'{pad}  - {first.lstrip()}', *rest]
        else:
            lines.append(f'{pad}{key}: {_yaml_scalar(item)}')
    return lines


def lint_config(config, port_tuning_hz=None):
    """The report of the DSP linter. With a tuning, both outputs feed a ported subwoofer."""
    options = {} if port_tuning_hz is None else {'ported_sub_channels': [0, 1], 'port_tuning_hz': port_tuning_hz}
    return lint_dsp_config(config, max_gain_db=0.0, **options)


def _render(setup):
    """(YAML text, linter report). The text is read back, so that it is what the linter has verified."""
    config = build_config(setup)
    text = '\n'.join(_yaml_lines(config)) + '\n'
    again = parse_yaml(text)
    tuning = setup['port_tuning_fb_hz'] if setup['sub_enclosure'] == 'ported' else None
    report = lint_config(again, tuning)
    if again != config or report['violations'] or report['warnings']:
        raise RiaaPhonoRumbleError('camilladsp: the configuration does not pass the DSP linter: '
                                   + '; '.join(report['violations'] + report['warnings']))
    notes = [
        'CamillaDSP configuration of garage_audio.riaa_phono_rumble_engine. Cut-only, checked by the DSP linter.',
        'Replace both device names, and check with camilladsp --check before use.',
        'There is no crossover and no mono bass in it. The limiter does not undo clipping in the ADC.']
    return ''.join(f'# {note}\n' for note in notes) + text, report


def emit_yaml(preset=None, **values):
    """The CamillaDSP configuration as YAML text."""
    return _render(validate(_merge(preset, values)))[0]


# ---- report --------------------------------------------------------------------------------------
def analyze(preset=None, **values):
    """The report of one phono chain. Values replace those of the preset."""
    setup = validate(_merge(preset, values))
    gain, headroom = setup['preamp_gain_db'], setup['pop_transient_headroom_db']
    vrms = preamp_output_vrms(setup['cartridge_output_mv'], gain)
    nominal = nominal_dbfs(vrms, setup['adc_max_vrms'])
    peak = nominal + headroom
    advised = recommended_gain_db(gain, nominal, headroom)
    ported = setup['sub_enclosure'] == 'ported'
    clips, low = peak > CLICK_CLIP_DBFS, nominal < UNDERDRIVEN_DBFS
    flags = [name for name, active in (
        (CLIP, clips), (UNDERDRIVEN, low), (PORTED_GUARD, ported), (DIGITAL_RIAA, setup['apply_digital_riaa']),
        (MONO_BASS, True), (OPTIMAL, not clips and not low)) if active]

    notes = []
    if clips or low:
        after = nominal + advised - gain
        if after + headroom > CLICK_CLIP_DBFS + 1e-9:
            notes.append('Even 0 dB of gain clips on clicks: use an input with a higher full scale or an attenuator.')
        elif after < UNDERDRIVEN_DBFS - 1e-9:
            notes.append('No gain up to 80 dB satisfies both limits: use a more sensitive input or less click headroom.')
        else:
            notes.append(f'Set the preamp gain to about {advised:.1f} dB.')
    typical = CARTRIDGES[setup['cartridge_type']]
    if not typical[0] <= setup['cartridge_output_mv'] <= typical[1]:
        notes.append(f"{setup['cartridge_output_mv']:g} mV is unusual for {setup['cartridge_type']}, which is typically "
                     f'{typical[0]:g} to {typical[1]:g} mV.')
    if not ported and setup['port_tuning_fb_hz'] is not None:
        notes.append('The port tuning is not used for a sealed subwoofer.')
    if setup['apply_digital_riaa']:
        notes.append('Digital RIAA needs a flat preamp. Behind a preamp with RIAA the curve would be applied twice.')
        notes.append('A flat preamp passes treble clicks up to 19.6 dB louder than at 1 kHz: allow for more headroom.')
    notes.append(f'Sum the bass to mono below {MONO_BASS_BELOW_HZ:g} Hz: it cancels the vertical motion of warps.')

    _, lint = _render(setup)
    shelves, error = riaa_cascade(setup['shelf_q']) if setup['apply_digital_riaa'] else ((), None)
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'riaa_phono_rumble', 'preset': preset, 'inputs': setup,
        'flags': flags,
        'levels': {
            'preamp_output_vrms': round(vrms, 6), 'nominal_adc_dbfs': round(nominal, 4),
            'click_peak_adc_dbfs': round(peak, 4), 'adc_clip_margin_db': round(0.0 - peak, 4),
            'click_threshold_margin_db': round(CLICK_CLIP_DBFS - peak, 4),
            'recommended_preamp_gain_db': round(advised, 4)},
        'riaa': {
            'delta_20hz_to_1khz_db': round(riaa_db(20) - riaa_db(1000), 4),
            'delta_1khz_to_20khz_db': round(riaa_db(20000) - riaa_db(1000), 4),
            'max_gain_db': max(riaa_cut_only_db(freq) for freq in THIRD_OCTAVES_HZ),
            'curve': [{'freq_hz': freq, 'exact_db': round(riaa_db(freq), 4),
                       'cut_only_db': round(riaa_cut_only_db(freq), 4)} for freq in THIRD_OCTAVES_HZ],
            'applied_digitally': setup['apply_digital_riaa'],
            'cascade': [{'freq_hz': freq, 'gain_db': cut, 'q': q} for freq, cut, q in shelves],
            'cascade_max_error_db': None if error is None else round(error, 4)},
        'rumble': {
            'hpf_hz': setup['rumble_hpf_hz'], 'floor_hz': rumble_floor_hz(
                setup['sub_enclosure'], setup['port_tuning_fb_hz']),
            'type': 'LinkwitzRileyHighpass', 'order': RUMBLE_HPF_ORDER,
            'attenuation_at_5hz_db': round(rumble_hpf_db(5, setup['rumble_hpf_hz']), 4),
            'attenuation_at_10hz_db': round(rumble_hpf_db(10, setup['rumble_hpf_hz']), 4),
            'mono_bass_below_hz': MONO_BASS_BELOW_HZ},
        'linter': {key: lint[key] for key in ('verdict', 'violations', 'warnings')},
        'notes': notes}


def format_report(report):
    setup, levels, riaa, rumble = (report[key] for key in ('inputs', 'levels', 'riaa', 'rumble'))
    box = setup['sub_enclosure'] + (f", Fb {setup['port_tuning_fb_hz']:g} Hz" if setup['sub_enclosure'] == 'ported'
                                    else '')
    lines = [
        f"Phono chain: {report['preset'] or 'custom'}",
        f"  Cartridge         {setup['cartridge_type']}, {setup['cartridge_output_mv']:g} mV at 5 cm/s, "
        f"{setup['preamp_gain_db']:g} dB gain",
        f"  Preamp output     {levels['preamp_output_vrms']:.4f} Vrms into {setup['adc_max_vrms']:g} Vrms full scale",
        f"  Nominal level     {levels['nominal_adc_dbfs']:+.2f} dBFS",
        f"  Click peak        {levels['click_peak_adc_dbfs']:+.2f} dBFS (margin to 0 dBFS "
        f"{levels['adc_clip_margin_db']:+.2f} dB)",
        f"  Recommended gain  {levels['recommended_preamp_gain_db']:.2f} dB",
        f"  RIAA              20 Hz {riaa['delta_20hz_to_1khz_db']:+.2f} dB, 20 kHz "
        f"{riaa['delta_1khz_to_20khz_db']:+.2f} dB, relative to 1 kHz",
        '  Digital RIAA      ' + (f"cut-only, error up to {riaa['cascade_max_error_db']:.2f} dB"
                                  if riaa['applied_digitally'] else 'off (in the preamp)'),
        f"  Rumble high-pass  {rumble['hpf_hz']:g} Hz LR4, floor {rumble['floor_hz']:g} Hz ({box})",
        f"  DSP linter        {len(report['linter']['violations'])} violations, "
        f"{len(report['linter']['warnings'])} warnings",
        f"  Flags             {', '.join(report['flags'])}"]
    return '\n'.join(lines + [f'  Note: {note}' for note in report['notes']])


# ---- command line --------------------------------------------------------------------------------
def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.riaa_phono_rumble_engine', allow_abbrev=False,
        description='Vinyl phono headroom, cut-only RIAA and subsonic rumble filter. Unsafe values exit with 2.')
    parser.add_argument('--preset', metavar='NAME', help=f'a preset (default: {DEFAULT_PRESET})')
    parser.add_argument('--list-presets', action='store_true', help='print the names of the presets')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true',
                        help='print the CamillaDSP configuration; with --json, as camilladsp_yaml')
    fields = parser.add_argument_group('fields, which replace those of the preset')
    fields.add_argument('--cartridge-type', help=', '.join(CARTRIDGES))
    fields.add_argument('--sub-enclosure', help=', '.join(ENCLOSURES))
    for field, (low, high, unit) in LIMITS.items():
        fields.add_argument('--' + field.replace('_', '-'), type=float, metavar='N',
                            help=f'{low:g} to {high:g} {unit}'.rstrip())
    fields.add_argument('--apply-digital-riaa', action=argparse.BooleanOptionalAction, default=None,
                        help='the preamp is flat')
    fields.add_argument('--allow-positive-riaa-boost', action='store_true', default=None, help='always refused')
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.list_presets:
        print(json.dumps(list(PRESETS), indent=2) if args.json else '\n'.join(PRESETS))
        return 0
    preset = DEFAULT_PRESET if args.preset is None else args.preset
    values = {field: getattr(args, field) for field in (*REQUIRED, *DEFAULTS) if getattr(args, field) is not None}
    try:
        if args.emit_yaml and not args.json:
            print(emit_yaml(preset, **values), end='')
            return 0
        report = analyze(preset, **values)
        if args.emit_yaml:
            report['camilladsp_yaml'] = emit_yaml(preset, **values)
    except RiaaPhonoRumbleError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else format_report(report))
    return 0


if __name__ == '__main__':
    sys.exit(main())
