"""Workshop power-tool masking, speech clarity and auto-ducking safety engine (stdlib only).

``analyze(**values)`` or ``analyze_preset(name)`` judges one session: a tool, a playback level, a duration and optional
hearing protection. ``camilladsp_config(report)`` and ``emit_yaml(report)`` give a cut-only CamillaDSP configuration.
Playback is never turned up over a tool. Every invalid or unsafe value raises ``WorkshopToolMaskingError``.

Tool noise, octave bands k from 125 Hz to 8 kHz:

* Every profile has an overall level in dBA and a relative, unweighted spectrum shape S_k in dB. A_k is the A-weighting.
* Band level N_k = L_tool + S_k - 10 log10(sum(10^((S_k + A_k) / 10))).
  So the A-weighted energy sum of the bands is exactly L_tool, also with a ``tool_spl_dba`` that replaces the level.
* Levels and shapes are typical, illustrative values and not measurements of a certain machine.

Exposure:

* combined_spl_dba = 10 log10(10^(L_tool / 10) + 10^(L_music / 10)).
* OSHA derating: effective_nrr_db = max(0, (NRR - 7) / 2). ear_spl_dba = combined_spl_dba - effective_nrr_db.
* NIOSH REL, 3 dB exchange rate: safe_duration_min = 480 / 2^((ear_spl_dba - 85) / 3).
  niosh_dose_pct = 100 * session_duration_min / safe_duration_min. The tool is taken to run for the whole session.

Speech Intelligibility Index, in the style of ANSI S3.5:

* Speech band level P_k = L_music + V_k. V_k is the long-term male speech spectrum of a normal voice relative to its
  dBA level, and ``music_spl_dba`` is the level of the programme at the listener. For music, the SII is that of a voice
  as loud as the whole programme, which is a stand-in for the lyrics and rather optimistic.
* SNR_k = P_k - N_k. Audibility a_k = (SNR_k + 15) / 30, limited to 0..1.
* SII = sum(w_k * a_k) with w = 0.06, 0.10, 0.18, 0.22, 0.22, 0.15, 0.07, which add up to 1.
* Hearing protection lowers speech and noise alike, so it does not change the SNR. Reverberation, hearing threshold,
  level distortion and upward spread of masking are left out.

Policy, by the level of the tool:

* From 85 dBA: AUTO_DUCK_OR_PAUSE_RECOMMENDED. Duck = -12 - 6 * (L_tool - 85) / 10 dB, which is -12 to -18 dB. From
  95 dBA the action is ``pause``; its -18 dB is only what the configuration holds if the player is not paused.
* 65 to below 85 dBA with speech: CUT_ONLY_SPEECH_CLARITY_ACTIVE. A Lowshelf at 150 Hz with a gain of
  -(4 + 5 * (L_tool - 65) / 20) dB, which is -4 to -9 dB. It takes away bass, which carries little
  speech and adds to the total level. It lowers the 125 Hz band, so this simplified SII does not rise and can fall a
  little: ``after_action`` shows it.
* 65 to below 85 dBA with music: MODERATE_NOISE_MUSIC_UNCHANGED. Flat playback with the limiter, no EQ and no boost.
* Below 65 dBA: WORKSHOP_QUIET_NORMAL. Flat playback with the limiter.
* At any tool level: HEARING_PROTECTION_REQUIRED from 85 dBA at the ear, NIOSH_EXPOSURE_EXCEEDED if the session is
  longer than the safe duration, SPEECH_MASKED_SEVERE if the SII is below 0.35. They are for the levels as entered;
  ``after_action`` has the levels once the advice is followed.

This is an estimate from entered values. It is no dosimeter, no certified ANSI S3.5 measurement and no replacement for
hearing protection. Read-only: nothing here plays sound, opens a device or applies a setting.
"""
import argparse
import json
import math
import sys

from garage_audio.dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
BANDS_HZ = (125, 250, 500, 1000, 2000, 4000, 8000)
A_WEIGHTING_DB = (-16.1, -8.6, -3.2, 0.0, 1.2, 1.0, -1.1)
SII_WEIGHTS = (0.06, 0.10, 0.18, 0.22, 0.22, 0.15, 0.07)
# Male speech octave levels relative to the A-weighted level, as in speech_intelligibility_sti_engine.
SPEECH_SPECTRUM_DB = (2.9, 2.9, -0.8, -6.8, -12.8, -18.8, -24.8)
SII_SNR_RANGE_DB = 15.0
SII_SEVERE = 0.35

NIOSH_REL_DBA, NIOSH_REL_MIN, NIOSH_EXCHANGE_DB = 85.0, 480.0, 3.0
LOUD_TOOL_DBA, MODERATE_TOOL_DBA, PAUSE_TOOL_DBA = 85.0, 65.0, 95.0
DUCK_MIN_DB, DUCK_MAX_DB = -12.0, -18.0
SHELF_FREQ_HZ = 150.0
SHELF_MIN_DB, SHELF_MAX_DB = -4.0, -9.0
SAMPLE_RATE_HZ = 48000

# Safety bounds.
MAX_GAIN_DB = 0.0
MIN_SHELF_Q, MAX_SHELF_Q = 0.01, 0.7071  # below the minimum the filter is no longer a useful shelf
LIMITER_DBFS = (-12.0, -0.1)
MAX_PLAY_CAP_MIN = 240.0
MAX_MUSIC_DBA = 115.0
MAX_TOOL_DBA = 130.0
MAX_NRR_DB = 40.0

CONTENT_MODES = ('speech', 'music')

# Overall dBA, and unweighted octave-band shape in dB from 125 Hz to 8 kHz.
TOOL_PROFILES = {
    'quiet_bench': {'description': 'Hand tools, room rumble and ventilation', 'overall_dba': 48.0,
                    'shape_db': (6.0, 3.0, 0.0, -4.0, -8.0, -12.0, -16.0)},
    'box_fan_dust_collector': {'description': 'Box fan or dust collector: broad low-mid airflow', 'overall_dba': 68.0,
                               'shape_db': (4.0, 4.0, 2.0, 0.0, -4.0, -9.0, -15.0)},
    'orbital_sander': {'description': 'Random orbital sander: mid and high buzz', 'overall_dba': 82.0,
                       'shape_db': (-8.0, -5.0, -2.0, 0.0, 1.0, 0.0, -4.0)},
    'shop_vac': {'description': 'Shop vacuum: broadband motor and airflow', 'overall_dba': 86.0,
                 'shape_db': (-6.0, -3.0, 0.0, 0.0, 0.0, -3.0, -8.0)},
    'air_compressor': {'description': 'Piston air compressor: low-frequency pulses', 'overall_dba': 90.0,
                       'shape_db': (5.0, 4.0, 2.0, 0.0, -3.0, -7.0, -12.0)},
    'impact_wrench': {'description': 'Impact wrench: metallic hammering', 'overall_dba': 94.0,
                      'shape_db': (-10.0, -7.0, -3.0, 0.0, 1.0, 2.0, -1.0)},
    'table_saw': {'description': 'Table saw under load: blade whine', 'overall_dba': 99.0,
                  'shape_db': (-9.0, -6.0, -2.0, 0.0, 1.0, 1.0, -3.0)},
    'angle_grinder': {'description': 'Angle grinder on steel: high-frequency screech', 'overall_dba': 102.0,
                      'shape_db': (-14.0, -11.0, -6.0, -2.0, 0.0, 2.0, 0.0)},
}

DEFAULTS = {'tool': 'quiet_bench', 'music_spl_dba': 72.0, 'session_duration_min': 120.0, 'content_mode': 'speech',
            'tool_spl_dba': None, 'hearing_protection_nrr': 0.0, 'shelf_q': 0.7, 'limiter_db': -1.0,
            'allow_boost_over_tool': False}


def _preset(description, safe=True, **values):
    return {'description': description, 'safe': safe, 'values': {**DEFAULTS, **values}}


DEFAULT_PRESET = 'quiet_bench_podcast_72db'
PRESETS = {
    DEFAULT_PRESET: _preset('Podcast at 72 dBA at a quiet bench', session_duration_min=180.0),
    'dust_collector_speech_clarity_cut_only': _preset(
        'Podcast next to a dust collector, bass cut for clarity', tool='box_fan_dust_collector', music_spl_dba=74.0),
    'shop_vac_auto_duck_no_earplugs': _preset(
        'Music while the shop vacuum runs, bare ears', tool='shop_vac', music_spl_dba=78.0,
        session_duration_min=60.0, content_mode='music'),
    'table_saw_pause_nrr28_muffs': _preset(
        'Table saw with NRR 28 earmuffs, music paused', tool='table_saw', music_spl_dba=80.0,
        session_duration_min=60.0, content_mode='music', hearing_protection_nrr=28.0),
    'unsafe_boost_over_table_saw': _preset(
        'Refused: music turned up over a table saw', safe=False, tool='table_saw', music_spl_dba=105.0,
        content_mode='music', allow_boost_over_tool=True),
    'unsafe_session_300min_exceeds_4hr_cap': _preset(
        'Refused: 300 min is above the 4-hour play cap', safe=False, tool='box_fan_dust_collector',
        session_duration_min=300.0),
}

SAFETY_NOTE = ('Estimate from entered values, not a dosimeter or a certified measurement. Nothing was played or '
               'changed.')


class WorkshopToolMaskingError(ValueError):
    """An invalid or unsafe request. The message is one line and starts with the parameter."""


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WorkshopToolMaskingError(f'{name}: must be a finite number')
    try:
        value = float(value)
    except OverflowError:
        value = math.inf
    if not math.isfinite(value):
        raise WorkshopToolMaskingError(f'{name}: must be a finite number')
    return value


def _within(value, name, low, high, unit='', above_low=False):
    value = _number(value, name)
    if value > high or value < low or above_low and value == low:
        lower = f'above {low:g}' if above_low else f'from {low:g}'
        raise WorkshopToolMaskingError(f'{name}: {value:g} is refused, must be {lower} to {high:g}{unit}')
    return value


def _choice(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise WorkshopToolMaskingError(f"{name}: unknown {ascii(value)[:60]}, use one of {', '.join(allowed)}")
    return value


def validate(**values):
    """All inputs with their defaults, checked. The level of the tool is filled in from its profile."""
    unknown = sorted(set(values) - set(DEFAULTS))
    if unknown:
        raise WorkshopToolMaskingError(f'{unknown[0]}: unknown parameter')
    given = {**DEFAULTS, **values}
    if not isinstance(given['allow_boost_over_tool'], bool):
        raise WorkshopToolMaskingError('allow_boost_over_tool: must be false')
    if given['allow_boost_over_tool']:
        raise WorkshopToolMaskingError('allow_boost_over_tool: refused, playback is never boosted over a power tool')
    tool = _choice(given['tool'], 'tool', TOOL_PROFILES)
    level = given['tool_spl_dba']
    if level is None:
        level = TOOL_PROFILES[tool]['overall_dba']
    return {
        'tool': tool,
        'tool_spl_dba': _within(level, 'tool_spl_dba', 0.0, MAX_TOOL_DBA, ' dBA'),
        'music_spl_dba': _within(given['music_spl_dba'], 'music_spl_dba', 0.0, MAX_MUSIC_DBA, ' dBA', True),
        'session_duration_min': _within(given['session_duration_min'], 'session_duration_min', 0.0, MAX_PLAY_CAP_MIN,
                                        ' min (4-hour play cap)', True),
        'content_mode': _choice(given['content_mode'], 'content_mode', CONTENT_MODES),
        'hearing_protection_nrr': _within(given['hearing_protection_nrr'], 'hearing_protection_nrr', 0.0, MAX_NRR_DB,
                                          ' dB'),
        'shelf_q': _within(given['shelf_q'], 'shelf_q', MIN_SHELF_Q, MAX_SHELF_Q),
        'limiter_db': _within(given['limiter_db'], 'limiter_db', *LIMITER_DBFS, ' dBFS'),
        'allow_boost_over_tool': False,
    }


# ---- physics -------------------------------------------------------------------------------------
def combine_spl_dba(*levels):
    """Energy sum of levels in dB."""
    if not levels:
        raise WorkshopToolMaskingError('levels: at least one is needed')
    return 10 * math.log10(sum(10 ** (_number(level, 'level') / 10) for level in levels))


def a_weighted_sum_dba(band_levels_db):
    """Overall dBA of seven unweighted octave-band levels."""
    if len(band_levels_db) != len(BANDS_HZ):
        raise WorkshopToolMaskingError(f'band_levels_db: must have {len(BANDS_HZ)} values')
    return combine_spl_dba(*(level + weight for level, weight in zip(band_levels_db, A_WEIGHTING_DB)))


def tool_band_levels(tool, tool_spl_dba=None):
    """Unweighted octave-band levels of a tool. Their A-weighted sum is ``tool_spl_dba`` or the profile level."""
    profile = TOOL_PROFILES[_choice(tool, 'tool', TOOL_PROFILES)]
    level = profile['overall_dba'] if tool_spl_dba is None else tool_spl_dba
    level = _within(level, 'tool_spl_dba', 0.0, MAX_TOOL_DBA, ' dBA')
    offset = level - a_weighted_sum_dba(profile['shape_db'])
    return [shape + offset for shape in profile['shape_db']]


def speech_band_levels(speech_spl_dba):
    """Unweighted octave-band levels of speech with this overall dBA."""
    level = _number(speech_spl_dba, 'speech_spl_dba')
    return [level + band for band in SPEECH_SPECTRUM_DB]


def effective_nrr_db(nrr):
    """OSHA derating of a label NRR for A-weighted levels."""
    return max(0.0, (_within(nrr, 'hearing_protection_nrr', 0.0, MAX_NRR_DB, ' dB') - 7) / 2)


def niosh_safe_duration_min(ear_spl_dba):
    """NIOSH REL duration in minutes for a level at the ear."""
    level = _within(ear_spl_dba, 'ear_spl_dba', -100.0, 200.0, ' dBA')
    return NIOSH_REL_MIN / 2 ** ((level - NIOSH_REL_DBA) / NIOSH_EXCHANGE_DB)


def band_audibility(snr_db):
    return min(1.0, max(0.0, (_number(snr_db, 'snr_db') + SII_SNR_RANGE_DB) / (2 * SII_SNR_RANGE_DB)))


def speech_intelligibility_index(speech_levels_db, noise_levels_db):
    """SII from 0 to 1, from the octave-band levels of speech and noise."""
    if len(speech_levels_db) != len(BANDS_HZ) or len(noise_levels_db) != len(BANDS_HZ):
        raise WorkshopToolMaskingError(f'band levels: must have {len(BANDS_HZ)} values')
    total = sum(weight * band_audibility(speech - noise)
                for weight, speech, noise in zip(SII_WEIGHTS, speech_levels_db, noise_levels_db))
    return min(1.0, max(0.0, total))


def lowshelf_response_db(freq_hz, gain_db, q, corner_hz=SHELF_FREQ_HZ):
    """Gain of the CamillaDSP (RBJ) Lowshelf at one frequency."""
    a = 10 ** (gain_db / 40)
    w0 = 2 * math.pi * corner_hz / SAMPLE_RATE_HZ
    cos, slope = math.cos(w0), 2 * math.sqrt(a) * math.sin(w0) / (2 * q)
    b = (a * ((a + 1) - (a - 1) * cos + slope), 2 * a * ((a - 1) - (a + 1) * cos),
         a * ((a + 1) - (a - 1) * cos - slope))
    d = ((a + 1) + (a - 1) * cos + slope, -2 * ((a - 1) + (a + 1) * cos), (a + 1) + (a - 1) * cos - slope)
    w = 2 * math.pi * freq_hz / SAMPLE_RATE_HZ
    z = complex(math.cos(w), -math.sin(w))
    return 20 * math.log10(abs((b[0] + b[1] * z + b[2] * z * z) / (d[0] + d[1] * z + d[2] * z * z)))


# ---- policy --------------------------------------------------------------------------------------
def recommended_duck_db(tool_spl_dba):
    """0 dB below 85 dBA, then -12 dB falling to -18 dB at 95 dBA. Never positive."""
    level = _within(tool_spl_dba, 'tool_spl_dba', 0.0, MAX_TOOL_DBA, ' dBA')
    if level < LOUD_TOOL_DBA:
        return 0.0
    share = min(1.0, (level - LOUD_TOOL_DBA) / (PAUSE_TOOL_DBA - LOUD_TOOL_DBA))
    return DUCK_MIN_DB + share * (DUCK_MAX_DB - DUCK_MIN_DB)


def clarity_shelf_gain_db(tool_spl_dba):
    """Cut of the clarity shelf: -4 dB at 65 dBA falling to -9 dB at 85 dBA."""
    level = _within(tool_spl_dba, 'tool_spl_dba', 0.0, MAX_TOOL_DBA, ' dBA')
    share = min(1.0, max(0.0, (level - MODERATE_TOOL_DBA) / (LOUD_TOOL_DBA - MODERATE_TOOL_DBA)))
    return SHELF_MIN_DB + share * (SHELF_MAX_DB - SHELF_MIN_DB)


def assert_safe_filters(filters):
    """Refuse everything but cut-only Gain and Lowshelf filters and one compliant Limiter."""
    limiters = 0
    for name, item in filters.items():
        kind, values = item.get('type'), item.get('parameters', {})
        if kind == 'Limiter':
            limiters += 1
            _within(values.get('clip_limit'), f'{name}.clip_limit', *LIMITER_DBFS, ' dBFS')
        elif kind == 'Gain':
            _within(values.get('gain'), f'{name}.gain', -60.0, MAX_GAIN_DB, ' dB')
        elif kind == 'Biquad' and values.get('type') == 'Lowshelf':
            _within(values.get('gain'), f'{name}.gain', -60.0, MAX_GAIN_DB, ' dB')
            _within(values.get('q'), f'{name}.q', MIN_SHELF_Q, MAX_SHELF_Q)
            _within(values.get('freq'), f'{name}.freq', 20.0, SHELF_FREQ_HZ, ' Hz')
        else:
            raise WorkshopToolMaskingError(f'{name}: only Gain, Lowshelf and Limiter filters are allowed')
    if limiters != 1:
        raise WorkshopToolMaskingError('filters: exactly one Limiter is needed')


def _exposure(tool, music, attenuation, session):
    """Levels and dose; ``music`` is None if nothing plays."""
    combined = tool if music is None else combine_spl_dba(tool, music)
    ear = combined - attenuation
    safe = niosh_safe_duration_min(ear)
    return {'combined_spl_dba': combined, 'ear_spl_dba': ear, 'niosh_safe_duration_min': safe,
            'niosh_dose_pct': 100 * session / safe}


def analyze(**values):
    """The report for one session, as a plain dict with unrounded numbers. See ``DEFAULTS`` for the parameters."""
    inputs = validate(**values)
    tool, music, session = inputs['tool_spl_dba'], inputs['music_spl_dba'], inputs['session_duration_min']
    noise, speech = tool_band_levels(inputs['tool'], tool), speech_band_levels(music)
    snrs = [s - n for s, n in zip(speech, noise)]
    sii = speech_intelligibility_index(speech, noise)
    attenuation = effective_nrr_db(inputs['hearing_protection_nrr'])
    exposure = _exposure(tool, music, attenuation, session)

    flags, advice, filters = [], [], {}
    duck, shaped, after_music = recommended_duck_db(tool), list(speech), music
    if tool >= LOUD_TOOL_DBA:
        flags.append('AUTO_DUCK_OR_PAUSE_RECOMMENDED')
        action = 'pause' if tool >= PAUSE_TOOL_DBA else 'duck'
        filters['tool_duck'] = {'type': 'Gain', 'parameters': {'gain': duck, 'scale': 'dB'}}
        shaped = [level + duck for level in speech]
        after_music = None if action == 'pause' else music + duck
        advice.append('Pause playback while the tool runs. The configuration only holds a '
                      f'{duck:.1f} dB duck as a fallback.' if action == 'pause' else
                      f'Turn playback down by {-duck:.1f} dB while the tool runs, or pause it.')
    elif tool >= MODERATE_TOOL_DBA and inputs['content_mode'] == 'speech':
        flags.append('CUT_ONLY_SPEECH_CLARITY_ACTIVE')
        action, gain, q = 'speech_clarity', clarity_shelf_gain_db(tool), inputs['shelf_q']
        filters['speech_clarity_lowshelf'] = {'type': 'Biquad', 'parameters': {
            'type': 'Lowshelf', 'freq': SHELF_FREQ_HZ, 'q': q, 'gain': gain}}
        shaped = [level + lowshelf_response_db(band, gain, q) for band, level in zip(BANDS_HZ, speech)]
        after_music = music + a_weighted_sum_dba(shaped) - a_weighted_sum_dba(speech)
        advice.append(f'Cut bass by {-gain:.1f} dB below {SHELF_FREQ_HZ:g} Hz. Do not turn the volume up.')
    elif tool >= MODERATE_TOOL_DBA:
        flags.append('MODERATE_NOISE_MUSIC_UNCHANGED')
        action = 'normal'
        advice.append('Play music flat. Do not boost it over the noise.')
    else:
        flags.append('WORKSHOP_QUIET_NORMAL')
        action = 'normal'
        advice.append('Normal playback.')
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': inputs['limiter_db']}}
    assert_safe_filters(filters)

    if exposure['ear_spl_dba'] >= NIOSH_REL_DBA:
        flags.append('HEARING_PROTECTION_REQUIRED')
        advice.append('Wear earmuffs over earplugs: this protection leaves 85 dBA or more at the ear.'
                      if attenuation else 'Wear hearing protection: 85 dBA or more reaches the ear.')
    if session > exposure['niosh_safe_duration_min']:
        flags.append('NIOSH_EXPOSURE_EXCEEDED')
        advice.append(f"Shorten the session to {exposure['niosh_safe_duration_min']:.1f} min or lower the level at the "
                      'ear.')
    if music > tool and exposure['ear_spl_dba'] >= NIOSH_REL_DBA:
        advice.append('The playback is louder than the tool: turn it down first.')
    if sii < SII_SEVERE:
        flags.append('SPEECH_MASKED_SEVERE')
        advice.append('Speech is masked. Pause it or listen when the tool is off; do not turn it up.')

    after = _exposure(tool, after_music, attenuation, session)
    after['sii'] = None if after_music is None else speech_intelligibility_index(shaped, noise)
    return {
        'schema_version': SCHEMA_VERSION, 'inputs': inputs, 'effective_nrr_db': attenuation, **exposure, 'sii': sii,
        'bands': [{'freq_hz': band, 'speech_db': s, 'noise_db': n, 'snr_db': snr, 'audibility': band_audibility(snr),
                   'weight': weight}
                  for band, s, n, snr, weight in zip(BANDS_HZ, speech, noise, snrs, SII_WEIGHTS)],
        'action': action, 'recommended_duck_db': duck, 'pause_recommended': action == 'pause',
        'flags': flags, 'advice': advice, 'after_action': after, 'filters': filters, 'note': SAFETY_NOTE}


def preset_values(name):
    return dict(PRESETS[_choice(name, 'preset', PRESETS)]['values'])


def analyze_preset(name, **overrides):
    return analyze(**{**preset_values(name), **overrides})


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(report):
    """A stereo CamillaDSP configuration as a dict, with placeholder devices. It must pass the DSP linter cleanly."""
    filters = report['filters']
    assert_safe_filters(filters)
    names = [name for name in filters if filters[name]['type'] != 'Limiter']
    names += [name for name in filters if filters[name]['type'] == 'Limiter']
    config = {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024,
                    'capture': {'type': 'Stdin', 'channels': 2, 'format': 'F32_LE'},
                    'playback': {'type': 'Stdout', 'channels': 2, 'format': 'F32_LE'}},
        'mixers': {'stereo': {'channels': {'in': 2, 'out': 2}, 'mapping': [
            {'dest': channel, 'sources': [{'channel': channel, 'gain': 0.0}]} for channel in (0, 1)]}},
        'filters': {name: filters[name] for name in names},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo'},
                     {'type': 'Filter', 'channels': [0, 1], 'names': names}]}
    lint = lint_dsp_config(config)
    if lint['violations'] or lint['warnings']:
        raise WorkshopToolMaskingError('configuration: refused, it does not pass the DSP linter')
    return config


def _scalar(value):
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value + 0.0:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    return str(value)


def _yaml(value, indent=0):
    pad, lines = ' ' * indent, []
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict) or isinstance(item, list) and isinstance(item[0], dict):
                lines += [f'{pad}{key}:', *_yaml(item, indent + 2)]
            elif isinstance(item, list):
                lines.append(f"{pad}{key}: [{', '.join(map(_scalar, item))}]")
            else:
                lines.append(f'{pad}{key}: {_scalar(item)}')
    else:
        for item in value:
            block = _yaml(item, indent + 2)
            lines += [f'{pad}- {block[0].lstrip()}', *block[1:]]
    return lines


def emit_yaml(report):
    """The checked configuration as YAML text."""
    lines = ['# Cut-only workshop playback for CamillaDSP. Set the devices before use. Not applied.']
    if report['pause_recommended']:
        lines.append('# PAUSE playback while this tool runs. The duck below is only a fallback.')
    return '\n'.join(lines + _yaml(camilladsp_config(report))) + '\n'


# ---- command line --------------------------------------------------------------------------------
def _rounded(value):
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item) for item in value]
    return value


def format_report(report):
    inputs, after = report['inputs'], report['after_action']
    after_sii = 'paused' if after['sii'] is None else f"SII {after['sii']:.2f}"
    lines = [
        f"Tool:            {inputs['tool']} at {inputs['tool_spl_dba']:.1f} dBA",
        f"Playback:        {inputs['content_mode']} at {inputs['music_spl_dba']:.1f} dBA for "
        f"{inputs['session_duration_min']:g} min",
        f"Combined:        {report['combined_spl_dba']:.1f} dBA",
        f"At the ear:      {report['ear_spl_dba']:.1f} dBA (NRR {inputs['hearing_protection_nrr']:g} counts as "
        f"{report['effective_nrr_db']:.1f} dB)",
        f"NIOSH safe time: {report['niosh_safe_duration_min']:.1f} min (dose {report['niosh_dose_pct']:.1f} %)",
        f"SII:             {report['sii']:.2f}",
        f"Action:          {report['action']} (duck {report['recommended_duck_db']:.1f} dB)",
        f"After action:    {after['ear_spl_dba']:.1f} dBA at the ear, {after_sii}",
        f"Flags:           {', '.join(report['flags'])}"]
    return '\n'.join(lines + [f'- {line}' for line in report['advice']] + [report['note']])


def format_presets():
    width = max(map(len, PRESETS))
    return '\n'.join(f"{'safe   ' if item['safe'] else 'refused'}  {name:<{width}}  {item['description']}"
                     for name, item in PRESETS.items())


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.workshop_tool_masking_engine', allow_abbrev=False,
        description='Tool noise masking, speech clarity and hearing safety for workshop playback. Never boosts.')
    parser.add_argument('--preset', default=DEFAULT_PRESET, help='default: %(default)s')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print the report as JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print the cut-only CamillaDSP configuration')
    output.add_argument('--list-presets', action='store_true', help='list the presets')
    values = parser.add_argument_group('values that replace those of the preset')
    values.add_argument('--tool', help=', '.join(TOOL_PROFILES))
    values.add_argument('--content-mode', help=' or '.join(CONTENT_MODES))
    for name in ('tool_spl_dba', 'music_spl_dba', 'session_duration_min', 'hearing_protection_nrr', 'shelf_q',
                 'limiter_db'):
        values.add_argument('--' + name.replace('_', '-'), type=float, metavar='N')
    values.add_argument('--allow-boost-over-tool', action='store_true', default=None, help='always refused')
    return parser


def main(argv=None):
    options = vars(_parser().parse_args(argv))
    try:
        if options['list_presets']:
            print(format_presets())
            return 0
        overrides = {name: options[name] for name in DEFAULTS if options[name] is not None}
        report = analyze_preset(options['preset'], **overrides)
        if options['emit_yaml']:
            print(emit_yaml(report), end='')
        elif options['json']:
            print(json.dumps(_rounded({'preset': options['preset'], **report}), indent=2, allow_nan=False))
        else:
            print(format_report(report))
    except WorkshopToolMaskingError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
