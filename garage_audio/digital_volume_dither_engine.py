"""Digital volume, bit depth, dither, noise shaping and the dynamic range of a DAC (stdlib only).

``analyze_digital_volume(**values)`` tells how much dynamic range is left after a digital volume control, whether the
hiss of the DAC can be heard in the room, how far to turn the knob of the amplifier down instead, and which dither fits.
``emit_camilladsp_yaml(**values)`` writes the attenuation and a limiter as a CamillaDSP configuration.

Formulas, all in dB:

* quantization_snr = 6.0206 * dac_bit_depth + 1.7609, for a full-scale sine.
* quantization_with_dither_snr = quantization_snr + dither_penalty. The penalties:

  - ``none`` 0.00. That is not better than dither: the error is then distortion that follows the music.
  - ``rectangular`` -3.01, because the dither doubles the noise power.
  - ``triangular_tpdf`` -4.77, because it triples it. The error no longer follows the music at all.
  - ``lipshitz_441`` at 44100 Hz: -4.77 + 10.0 = +5.23. ``f_weighted_48`` at 48000 Hz: -4.77 + 12.0 = +7.23. The bonus is
    PERCEPTUAL. Noise shaping moves noise to where the ear is less sensitive, and the total noise power even rises.
    Published curves give some 8 to 12 dB and 10 to 15 dB; the constants are values from the middle of these ranges.
  - A shaped dither at any other sample rate has its curve at the wrong frequencies. It counts as plain TPDF, -4.77.

* combined_dac_dr = -10 log10(10^(-quantization_with_dither_snr / 10) + 10^(-dac_real_snr / 10)), the sum of the powers.
* total_attenuation = digital_attenuation + dsp_cut_headroom, never above 0.
* effective_dr = combined_dac_dr + total_attenuation, and effective_bits = (effective_dr - 1.7609) / 6.0206. Both may be
  negative, when the music is below the noise.
* acoustic_dac_floor = amp_max_spl - combined_dac_dr. This hiss does NOT fall with the digital volume, only with the knob
  of the amplifier. It is audible as soon as it is above room_noise_floor - 6.

``source_bit_depth`` is only reported, as the SNR of the source. It changes no other result.

recommended_amp_knob_cut is 0.0 unless total_attenuation <= -30 or the hiss is audible. Then it is the larger cut of

* the part of total_attenuation beyond -20 dB, and
* if the hiss is audible, what brings it down to room_noise_floor - 6,

rounded to a whole dB towards more cut, but never more than digital_attenuation, because only that much can be given back
in the digital domain at the same loudness. The knob goes down FIRST and the digital volume up by the same amount after.

Dither: 16-bit playback wants ``triangular_tpdf``, or the shaped dither that fits the sample rate if it is already in use.
24-bit playback needs ``none`` as long as the DAC is noisier than -130 dB, because that noise is the dither, and 32-bit
playback never needs any.

Severity: WARN if a flag says so or if effective_dr is below 75 dB, else PASS. Both are an exit status of 0. Anything
unsafe or implausible, above all a boost, raises ``DigitalVolumeError`` and is an exit status of 2.

Nothing here opens a device or a network connection, plays sound or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'digital_volume_dither'

# ---- constants of the model
DB_PER_BIT, SINE_OFFSET_DB = 6.0206, 1.7609
RECTANGULAR_PENALTY_DB, TPDF_PENALTY_DB = -3.01, -4.77
SHAPED_BONUS_DB = {'lipshitz_441': 10.0, 'f_weighted_48': 12.0}         # perceptual, relative to TPDF
SHAPED_RATE_HZ = {'lipshitz_441': 44100, 'f_weighted_48': 48000}
DITHER_TYPES = ('none', 'rectangular', 'triangular_tpdf', *SHAPED_RATE_HZ)
TRANSPARENT_DR_DB, MASKING_MARGIN_DB = 75.0, 6.0
EXCESSIVE_ATTENUATION_DB, KNOB_ADVICE_FROM_DB, KEEP_DIGITAL_DB = -35.0, -30.0, -20.0
SELF_DITHER_BELOW_SNR_DB = 130.0

# ---- hard limits; the limits themselves are allowed
BIT_DEPTHS = (16, 24, 32)
DAC_SNR_DB, AMP_MAX_SPL_DB, ROOM_NOISE_DBA = (40.0, 150.0), (50.0, 135.0), (0.0, 100.0)
LIMITER_DBFS, DEFAULT_LIMITER_DBFS = (-12.0, -0.1), -1.0
MIN_GAIN_DB = -150.0                        # the lowest gain that CamillaDSP takes
CHUNK_SIZE, CHANNELS = 1024, 2

# ---- flags
TRANSPARENT = 'DIGITAL_VOLUME_TRANSPARENT'
EXCESSIVE = 'EXCESSIVE_DIGITAL_ATTENUATION_WARN'
HISS = 'AUDIBLE_DAC_NOISE_FLOOR_RISK'
DITHER_16BIT = 'DITHER_RECOMMENDED_16BIT_DAC'
SELF_DITHERED = 'ANALOG_SELF_DITHERED_24BIT'
MISMATCH = 'SAMPLE_RATE_SHAPED_DITHER_MISMATCH'
FLAG_CODES = (TRANSPARENT, EXCESSIVE, HISS, DITHER_16BIT, SELF_DITHERED, MISMATCH)
WARN_CODES = (EXCESSIVE, HISS, DITHER_16BIT, MISMATCH)

SAFETY_NOTE = ('Read-only: nothing was played or applied. This is a calculation from stated values and not a '
               'measurement. Turn the amplifier down before you turn any digital volume up.')


class DigitalVolumeError(ValueError):
    """An input that is unsafe or unusable, with a stable ``code``. The message starts with the name of the field."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


# ---- inputs --------------------------------------------------------------------------------------
def _number(value, label, low=-math.inf, high=math.inf, unit=''):
    try:
        usable = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:                   # an int that no float can hold
        usable = False
    if not usable:
        raise DigitalVolumeError(f'{label}: must be a finite number')
    if not low <= value <= high:
        raise DigitalVolumeError(f'{label}: must be from {low:g} to {high:g} {unit}, not {value:.10g}', 'out_of_range')
    return float(value) + 0.0               # no -0.0


def _cut(value, label):
    number = _number(value, label)
    if number > 0:
        raise DigitalVolumeError(f'{label}: must be 0 dB or below, because this engine only cuts', 'positive_gain')
    return number


def _bits(value, label):
    if _number(value, label) not in BIT_DEPTHS:
        raise DigitalVolumeError(f'{label}: must be 16, 24 or 32 bits, not {value:.10g}', 'unsupported_bit_depth')
    return int(value)


def _rate(value):
    number = _number(value, 'sample_rate_hz')
    if number <= 0:
        raise DigitalVolumeError('sample_rate_hz: must be above 0 Hz', 'out_of_range')
    return int(number) if number.is_integer() else number


def _dither(value):
    if not isinstance(value, str) or value not in DITHER_TYPES:
        raise DigitalVolumeError(f"dither_type: must be one of {', '.join(DITHER_TYPES)}", 'unknown_dither_type')
    return value


def validate_inputs(*, source_bit_depth=24, dac_bit_depth=24, dac_real_snr_db=106.0, sample_rate_hz=48000,
                    digital_attenuation_db=-12.0, dsp_cut_headroom_db=0.0, dither_type='none', amp_max_spl_db=102.0,
                    room_noise_floor_dba=38.0, limiter_db=DEFAULT_LIMITER_DBFS, allow_positive_digital_gain=False):
    """The checked values as a dict, or DigitalVolumeError. The hard limits are here and cannot be switched off."""
    if allow_positive_digital_gain:
        raise DigitalVolumeError('allow_positive_digital_gain: a digital boost is never allowed', 'positive_gain')
    values = {
        'source_bit_depth': _bits(source_bit_depth, 'source_bit_depth'),
        'dac_bit_depth': _bits(dac_bit_depth, 'dac_bit_depth'),
        'dac_real_snr_db': _number(dac_real_snr_db, 'dac_real_snr_db', *DAC_SNR_DB, 'dB'),
        'sample_rate_hz': _rate(sample_rate_hz),
        'digital_attenuation_db': _cut(digital_attenuation_db, 'digital_attenuation_db'),
        'dsp_cut_headroom_db': _cut(dsp_cut_headroom_db, 'dsp_cut_headroom_db'),
        'dither_type': _dither(dither_type),
        'amp_max_spl_db': _number(amp_max_spl_db, 'amp_max_spl_db', *AMP_MAX_SPL_DB, 'dB SPL'),
        'room_noise_floor_dba': _number(room_noise_floor_dba, 'room_noise_floor_dba', *ROOM_NOISE_DBA, 'dBA'),
        'limiter_db': _number(limiter_db, 'limiter_db', *LIMITER_DBFS, 'dBFS'),
        'allow_positive_digital_gain': False}
    if not math.isfinite(values['digital_attenuation_db'] + values['dsp_cut_headroom_db']):
        raise DigitalVolumeError('digital_attenuation_db: the sum with dsp_cut_headroom_db is not finite')
    return values


# ---- model ---------------------------------------------------------------------------------------
def quantization_snr_db(bits):
    """The SNR of an ideal converter with a full-scale sine."""
    return DB_PER_BIT * bits + SINE_OFFSET_DB


def shaped_dither_matches(dither_type, sample_rate_hz):
    """Whether a noise-shaped dither runs at the rate it is made for. True for every dither that is not shaped."""
    return SHAPED_RATE_HZ.get(dither_type, sample_rate_hz) == sample_rate_hz


def dither_penalty_db(dither_type, sample_rate_hz):
    """What a dither adds to the SNR: negative for its noise, positive for a noise shaping that fits."""
    kind = _dither(dither_type)
    if kind == 'none':
        return 0.0
    if kind == 'rectangular':
        return RECTANGULAR_PENALTY_DB
    if kind in SHAPED_BONUS_DB and shaped_dither_matches(kind, sample_rate_hz):
        return TPDF_PENALTY_DB + SHAPED_BONUS_DB[kind]
    return TPDF_PENALTY_DB


def combine_snr_db(*snrs_db):
    """The SNR of several independent noises together: their powers add up."""
    return -10 * math.log10(sum(10 ** (-snr / 10) for snr in snrs_db))


def effective_bits(dynamic_range_db):
    """The bits of an ideal converter with this dynamic range."""
    return (dynamic_range_db - SINE_OFFSET_DB) / DB_PER_BIT


def recommended_knob_cut_db(digital_attenuation_db, total_attenuation_db, acoustic_floor_dba, room_noise_floor_dba):
    """How far to turn the amplifier down instead, 0.0 or negative. The rule is in the text of the module."""
    allowed = room_noise_floor_dba - MASKING_MARGIN_DB
    hiss = acoustic_floor_dba > allowed
    if not hiss and total_attenuation_db > KNOB_ADVICE_FROM_DB:
        return 0.0
    wanted = min(0.0, total_attenuation_db - KEEP_DIGITAL_DB)
    if hiss:
        wanted = min(wanted, allowed - acoustic_floor_dba)
    return max(math.floor(round(wanted, 6)), math.ceil(digital_attenuation_db)) + 0.0


def recommended_dither(dac_bit_depth, dac_real_snr_db, dither_type, sample_rate_hz):
    """The dither type for the last step before the DAC."""
    if dac_bit_depth == 16:
        shaped = dither_type in SHAPED_RATE_HZ and shaped_dither_matches(dither_type, sample_rate_hz)
        return dither_type if shaped else 'triangular_tpdf'
    if dac_bit_depth == 24 and dac_real_snr_db >= SELF_DITHER_BELOW_SNR_DB:
        return 'triangular_tpdf'
    return 'none'


def _flags(values, total, effective, floor):
    hiss = floor > values['room_noise_floor_dba'] - MASKING_MARGIN_DB
    bits, dither = values['dac_bit_depth'], values['dither_type']
    raised = {
        TRANSPARENT: effective >= TRANSPARENT_DR_DB and not hiss,
        EXCESSIVE: total <= EXCESSIVE_ATTENUATION_DB,
        HISS: hiss,
        DITHER_16BIT: bits == 16 and dither == 'none',
        SELF_DITHERED: bits >= 24 and values['dac_real_snr_db'] < SELF_DITHER_BELOW_SNR_DB,
        MISMATCH: not shaped_dither_matches(dither, values['sample_rate_hz'])}
    return [code for code in FLAG_CODES if raised[code]]


def _recommendations(values, flags, results):
    """What to do, the most important first."""
    found, knob, digital = [], results['recommended_amp_knob_cut_db'], values['digital_attenuation_db']
    if EXCESSIVE in flags:
        found.append(f"The signal is turned down by {-results['total_attenuation_db']:g} dB in the digital domain, which "
                     f"leaves {results['effective_dr_db']:.1f} dB of dynamic range. Lower the gain of the amplifier "
                     'instead.')
    if HISS in flags:
        found.append(f"The hiss of the DAC reaches {results['acoustic_dac_floor_dba']:.1f} dBA in a room with "
                     f"{values['room_noise_floor_dba']:g} dBA. The digital volume cannot lower it, only the knob of the "
                     'amplifier or a quieter DAC can.')
    if knob:
        found.append(f'Turn the knob of the amplifier down by {-knob:g} dB first, and only then the digital volume up '
                     f'from {digital:g} to {digital - knob:g} dB. The loudness stays the same, and the hiss falls to '
                     f"{results['acoustic_floor_after_knob_cut_dba']:.1f} dBA.")
    if HISS in flags and (results['acoustic_floor_after_knob_cut_dba']
                          > values['room_noise_floor_dba'] - MASKING_MARGIN_DB):
        found.append('That much is not enough against the hiss. Turning the amplifier down further costs loudness, so '
                     'accept a lower maximum level or use a quieter DAC.')
    if EXCESSIVE in flags and not knob:
        found.append('The attenuation comes from the cuts of the DSP, which the volume cannot give back. Cut less.')
    if MISMATCH in flags:
        dither = values['dither_type']
        found.append(f"{dither} is made for {SHAPED_RATE_HZ[dither]} Hz and not for {values['sample_rate_hz']:g} Hz. "
                     'Use triangular_tpdf, or a noise shaping for this sample rate.')
    if DITHER_16BIT in flags:
        found.append('A 16-bit DAC without dither turns quiet passages into distortion. Add triangular_tpdf, or play in '
                     'a 24-bit format if the DAC has one.')
    elif values['dac_bit_depth'] == 16 and values['dither_type'] == 'rectangular':
        found.append('With rectangular dither the noise still changes with the music. triangular_tpdf avoids that.')
    if SELF_DITHERED in flags:
        found.append(f"No dither is needed: the analog noise of the DAC at -{values['dac_real_snr_db']:g} dB covers the "
                     f"last bit of {values['dac_bit_depth']}.")
    if TRANSPARENT in flags:
        found.append('The digital volume is transparent at this setting.')
    return found


def _tidy(value):
    return round(value, 6) + 0.0 if isinstance(value, float) else value


def analyze_digital_volume(**values):
    """The report as plain JSON. The arguments are those of ``validate_inputs``."""
    values = validate_inputs(**values)
    ideal = quantization_snr_db(values['dac_bit_depth'])
    penalty = dither_penalty_db(values['dither_type'], values['sample_rate_hz'])
    combined = combine_snr_db(ideal + penalty, values['dac_real_snr_db'])
    total = round(values['digital_attenuation_db'] + values['dsp_cut_headroom_db'], 9) + 0.0
    effective, floor = combined + total, values['amp_max_spl_db'] - combined
    knob = recommended_knob_cut_db(values['digital_attenuation_db'], total, floor, values['room_noise_floor_dba'])
    results = {
        'source_quantization_snr_db': quantization_snr_db(values['source_bit_depth']),
        'quantization_snr_db': ideal, 'dither_penalty_db': penalty, 'quantization_with_dither_snr_db': ideal + penalty,
        'combined_dac_dr_db': combined, 'total_attenuation_db': total, 'effective_dr_db': effective,
        'effective_bits': effective_bits(effective), 'acoustic_dac_floor_dba': floor,
        'recommended_amp_knob_cut_db': knob,
        'digital_attenuation_after_knob_cut_db': values['digital_attenuation_db'] - knob,
        'acoustic_floor_after_knob_cut_dba': floor + knob,
        'recommended_dither_type': recommended_dither(values['dac_bit_depth'], values['dac_real_snr_db'],
                                                      values['dither_type'], values['sample_rate_hz'])}
    flags = _flags(values, total, effective, floor)
    advice = _recommendations(values, flags, results)
    warn = effective < TRANSPARENT_DR_DB or any(code in WARN_CODES for code in flags)
    if warn and not any(code in WARN_CODES for code in flags):
        advice.insert(0, f'Only {effective:.1f} dB of dynamic range are left, less than the {TRANSPARENT_DR_DB:g} dB that '
                      'count as transparent.')
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_analysis', 'applied': False,
            'live_sound_changed': False, 'ok': True, 'verdict': 'WARN' if warn else 'PASS',
            'inputs': {key: _tidy(value) for key, value in values.items()},
            'results': {key: _tidy(value) for key, value in results.items()},
            'flags': flags, 'recommendations': advice, 'safety_note': SAFETY_NOTE}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _down(value):
    """Down to 0.0001 dB: a rounded level is never louder than the exact one."""
    return math.floor(round(value * 10000, 4)) / 10000 + 0.0


def camilladsp_config(total_attenuation_db, limiter_db, sample_rate_hz):
    """A stereo configuration as a dict, from the standard input to the standard output: a cut, and a limiter last."""
    gain = _cut(total_attenuation_db, 'total_attenuation_db')
    if gain < MIN_GAIN_DB:
        raise DigitalVolumeError(f'total_attenuation_db: CamillaDSP takes no gain below {MIN_GAIN_DB:g} dB',
                                 'unsafe_config')
    ceiling = _number(limiter_db, 'limiter_db', *LIMITER_DBFS, 'dBFS')
    rate = _rate(sample_rate_hz)
    if not isinstance(rate, int):
        raise DigitalVolumeError('sample_rate_hz: CamillaDSP takes only whole numbers', 'unsafe_config')
    filters = {
        'digital_volume': {'type': 'Gain', 'parameters': {
            'gain': _down(gain), 'scale': 'dB', 'inverted': False, 'mute': False}},
        'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': _down(ceiling), 'soft_clip': False}}}
    return {
        'devices': {'samplerate': rate, 'chunksize': CHUNK_SIZE,
                    'capture': {'type': 'Stdin', 'channels': CHANNELS, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': CHANNELS, 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(CHANNELS)), 'names': list(filters)}]}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float):            # never as 1e-05, which YAML 1.1 reads as text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    if isinstance(value, list):
        return f"[{', '.join(map(_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_scalar(item)}'


_YAML_HEAD = ('# Digital volume: cut-only gain and limiter. Calculated, not measured, and not applied.',
              '# The devices are neutral pipes: put your own capture and playback devices in their place.',
              '# Keep the limiter as the last filter, and start with the volume down.')
# The types of CamillaDSP. It has no F-weighted curve for 48 kHz, but others with the same purpose.
_CAMILLADSP_DITHER = {'triangular_tpdf': 'type Flat, amplitude 2', 'lipshitz_441': 'type Lipshitz441',
                      'f_weighted_48': 'type Gesemann48 or Shibata48'}


def _yaml_comments(report):
    results, bits = report['results'], report['inputs']['dac_bit_depth']
    dither, knob = results['recommended_dither_type'], results['recommended_amp_knob_cut_db']
    if dither == 'none':
        yield f'# Dither: none is needed for this {bits}-bit DAC.'
    else:
        yield (f'# Dither: {dither} is recommended for this {bits}-bit DAC (CamillaDSP filter Dither, '
               f'{_CAMILLADSP_DITHER[dither]}, bits {bits}).')
        yield '# It is not part of this configuration, which ends with the limiter.'
    if knob:
        yield (f'# Amplifier: better turn its knob down by {-knob:g} dB first, and then this gain up by the same '
               'amount.')


def render_yaml(config, comments=()):
    """The text of a configuration as ``camilladsp_config`` makes it, with comment lines at the top."""
    return '\n'.join([*_YAML_HEAD, *comments, *_yaml_lines(config)]) + '\n'


def emit_camilladsp_yaml(**values):
    """The checked CamillaDSP configuration, or DigitalVolumeError if the linter has any objection."""
    report = analyze_digital_volume(**values)
    config = camilladsp_config(report['results']['total_attenuation_db'], report['inputs']['limiter_db'],
                               report['inputs']['sample_rate_hz'])
    lint = lint_dsp_config(config)
    if lint['verdict'] != 'pass' or lint['violations'] or lint['warnings']:
        raise DigitalVolumeError('no configuration is written, because it did not pass the DSP linter', 'unsafe_config')
    return render_yaml(config, _yaml_comments(report))


# ---- presets -------------------------------------------------------------------------------------
DEFAULT_PRESET = 'umc1820_24bit_daytime_transparent'
PRESETS = {
    'umc1820_24bit_daytime_transparent': {
        'description': '24-bit USB interface at -12 dB in a garage by day',
        'source_bit_depth': 16, 'dac_bit_depth': 24, 'dac_real_snr_db': 106.0, 'sample_rate_hz': 48000,
        'digital_attenuation_db': -12.0, 'dsp_cut_headroom_db': -4.0, 'dither_type': 'none', 'amp_max_spl_db': 102.0,
        'room_noise_floor_dba': 38.0, 'limiter_db': -1.0},
    'late_night_minus48db_turn_down_amp_knob': {
        'description': 'the same interface at -48 dB late at night, with the amplifier still wide open',
        'source_bit_depth': 16, 'dac_bit_depth': 24, 'dac_real_snr_db': 106.0, 'sample_rate_hz': 48000,
        'digital_attenuation_db': -48.0, 'dsp_cut_headroom_db': -4.0, 'dither_type': 'none', 'amp_max_spl_db': 102.0,
        'room_noise_floor_dba': 28.0, 'limiter_db': -1.0},
    'budget_16bit_usb_dongle_needs_tpdf': {
        'description': '16-bit USB dongle without dither behind a DSP',
        'source_bit_depth': 16, 'dac_bit_depth': 16, 'dac_real_snr_db': 94.0, 'sample_rate_hz': 48000,
        'digital_attenuation_db': -18.0, 'dsp_cut_headroom_db': -3.0, 'dither_type': 'none', 'amp_max_spl_db': 98.0,
        'room_noise_floor_dba': 38.0, 'limiter_db': -1.0},
    'pro_24bit_high_gain_pa_hiss_floor': {
        'description': 'professional 24-bit DAC on a loud PA with full gain, in a quiet room at night',
        'source_bit_depth': 24, 'dac_bit_depth': 24, 'dac_real_snr_db': 112.0, 'sample_rate_hz': 96000,
        'digital_attenuation_db': -15.0, 'dsp_cut_headroom_db': -3.0, 'dither_type': 'none', 'amp_max_spl_db': 134.0,
        'room_noise_floor_dba': 24.0, 'limiter_db': -3.0},
    'unsafe_positive_digital_volume': {
        'description': 'REFUSED: a digital boost of 6 dB',
        'source_bit_depth': 24, 'dac_bit_depth': 24, 'dac_real_snr_db': 106.0, 'sample_rate_hz': 48000,
        'digital_attenuation_db': 6.0, 'dsp_cut_headroom_db': 0.0, 'dither_type': 'none', 'amp_max_spl_db': 102.0,
        'room_noise_floor_dba': 38.0, 'limiter_db': -1.0},
    'unsafe_12bit_unsupported': {
        'description': 'REFUSED: a DAC with 12 bits',
        'source_bit_depth': 16, 'dac_bit_depth': 12, 'dac_real_snr_db': 70.0, 'sample_rate_hz': 48000,
        'digital_attenuation_db': -12.0, 'dsp_cut_headroom_db': 0.0, 'dither_type': 'triangular_tpdf',
        'amp_max_spl_db': 98.0, 'room_noise_floor_dba': 38.0, 'limiter_db': -1.0},
}


def list_presets():
    """The values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_inputs(name):
    """The arguments of a preset for ``analyze_digital_volume``. They are not checked yet."""
    if not isinstance(name, str) or name not in PRESETS:
        raise DigitalVolumeError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return {key: value for key, value in PRESETS[name].items() if key != 'description'}


# ---- command line --------------------------------------------------------------------------------
def _report_text(report, title):
    inputs, results = report['inputs'], report['results']
    return '\n'.join([
        f"Digital volume: {report['verdict']} ({title})",
        f"  Source             {inputs['source_bit_depth']} bit, {inputs['sample_rate_hz']:g} Hz",
        f"  DAC                {inputs['dac_bit_depth']} bit, {inputs['dac_real_snr_db']:g} dB analog SNR",
        f"  Quantization SNR   {results['quantization_snr_db']:.2f} dB, with dither {inputs['dither_type']} "
        f"{results['quantization_with_dither_snr_db']:.2f} dB",
        f"  DAC dynamic range  {results['combined_dac_dr_db']:.2f} dB",
        f"  Attenuation        {results['total_attenuation_db']:.1f} dB (volume {inputs['digital_attenuation_db']:g}, "
        f"DSP cuts {inputs['dsp_cut_headroom_db']:g})",
        f"  Effective range    {results['effective_dr_db']:.2f} dB, {results['effective_bits']:.2f} bits",
        f"  DAC hiss in room   {results['acoustic_dac_floor_dba']:.1f} dBA, room noise "
        f"{inputs['room_noise_floor_dba']:g} dBA",
        f"  Amplifier knob     {results['recommended_amp_knob_cut_db']:g} dB recommended",
        f"  Dither             {results['recommended_dither_type']} recommended",
        f"Flags: {', '.join(report['flags']) or 'none'}",
        'Recommendations:', *(f'  - {item}' for item in report['recommendations'] or ['Nothing to change.']),
        report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        print(f"error: {' '.join(message.split())}", file=sys.stderr)
        raise SystemExit(2)


_NUMBER_OPTIONS = {
    'source_bit_depth': '16, 24 or 32', 'dac_bit_depth': '16, 24 or 32', 'dac_real_snr_db': 'analog SNR of the DAC',
    'sample_rate_hz': 'sample rate', 'digital_attenuation_db': 'digital volume, 0 or below',
    'dsp_cut_headroom_db': 'sum of the cuts of the DSP, 0 or below',
    'amp_max_spl_db': 'level in the room at 0 dBFS', 'room_noise_floor_dba': 'noise of the room',
    'limiter_db': 'ceiling of the limiter, -12.0 to -0.1 dBFS'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.digital_volume_dither_engine', allow_abbrev=False,
        description='Check a digital volume, the noise of the DAC and the dither. Read-only.',
        epilog='The values replace those of the preset. Exit status: 0 pass or warn, 2 refused or wrong arguments.')
    parser.add_argument('--preset', metavar='NAME', help=f"{', '.join(PRESETS)} (default: {DEFAULT_PRESET})")
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print a CamillaDSP configuration')
    for name, text in _NUMBER_OPTIONS.items():
        parser.add_argument('--' + name.replace('_', '-'), type=float, metavar='N', help=text)
    parser.add_argument('--dither-type', metavar='TYPE', help=', '.join(DITHER_TYPES))
    parser.add_argument('--allow-positive-digital-gain', action='store_true', default=None, help='always refused')
    return parser


def _run(options):
    if options.list_presets:
        return (json.dumps(list_presets(), indent=2, allow_nan=False) if options.json else
                '\n'.join(['Presets:', *(f"  {name:<40} {item['description']}" for name, item in PRESETS.items())]))
    name = DEFAULT_PRESET if options.preset is None else options.preset
    values = preset_inputs(name)
    changed = {key: value for key in (*_NUMBER_OPTIONS, 'dither_type', 'allow_positive_digital_gain')
               if (value := getattr(options, key)) is not None}
    values.update(changed)
    if options.emit_yaml:
        return emit_camilladsp_yaml(**values).rstrip('\n')
    report = analyze_digital_volume(**values)
    return (json.dumps(report, indent=2, allow_nan=False) if options.json else
            _report_text(report, name + (', changed' if changed else '')))


def main(argv=None):
    """Run the command line. 0 is pass or warn, 2 refused."""
    options = _parser().parse_args(argv)
    try:
        print(_run(options))
    except DigitalVolumeError as error:
        if options.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
