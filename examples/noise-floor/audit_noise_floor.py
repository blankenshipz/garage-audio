#!/usr/bin/env python3
"""Audit the noise floor of a garage, workbench, studio or PA system: hiss, gain structure, background noise and SNR.

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. Not a measurement.

  python3 examples/noise-floor/audit_noise_floor.py
  python3 examples/noise-floor/audit_noise_floor.py --list-presets
  python3 examples/noise-floor/audit_noise_floor.py --preset high-gain-rca-hiss-warn --analog-pad-db -12
  python3 examples/noise-floor/audit_noise_floor.py --preset open-bay-pa-warn --ambient-dba 52 --json

Two advisors, two kinds of noise:
  * the hiss of the DAC through the amplifier and the speaker, the overdrive and the clipping are those of
    garage_audio.gain_staging, and its result is checked by audit_gain_staging_plan;
  * the background noise of the room, its masking, NC rating, noise dose and trim are those of
    garage_audio.noise_floor_advisor, and its result is checked by audit_noise_plan.

Derived here, from figures of the two advisors only (marked as derived in the JSON):
  system_noise_db            10 * log10(10^(hiss / 10) + 10^(background / 10)), both at the listener
  system_snr_db              listening level - system noise: the headroom of the music above the whole noise floor
  listening_minus_hiss_db    listening level - hiss
  hiss_minus_background_db   hiss - background
  hiss_masked_by_background  true if the hiss is below the background
  chain_snr_db               20 * log10(min(DAC level after trim, limiter and pad, amplifier input sensitivity)
                             / DAC noise after the pad)
  max_clean_level_db         hiss at the listener + chain SNR: the loudest sine that is neither limited nor clipped
  headroom_above_listening_db  max clean level - listening level

FAIL if
  * the DAC overdrives the amplifier input by more than 6 dB, as in examples/gain-staging;
  * the limiter ceiling is above -0.1 dBFS: the Garage Audio safety bound is -12.0 to -0.1 dBFS, and 0 dBFS leaves no
    protection against clipping between the samples;
  * the noise floor advisor fails: background noise of 80 dBA or more (loud tools run), or a dose above 100 %;
  * the audit function of an advisor fails. Overdrive alone does not count here, as it is judged above by its size.
WARN if
  * the DAC overdrives the input by up to 6 dB, or stays more than 6 dB below it;
  * the limiter ceiling is below -12.0 dBFS, which Garage Audio does not store;
  * the hiss risk is moderate or audible (20 dB SPL or more at the listener), even if the background masks it;
  * the hiss is more than 3 dB above the background;
  * the system SNR is below 20 dB;
  * the listening level is above the max clean level;
  * the noise floor advisor warns: masking, rumble, a small dynamic range window, or a high combined level.
Otherwise PASS. The worst status decides.

How the inputs are put together:
  * an option replaces that one value of the preset, and the JSON lists what was replaced;
  * a DAC dynamic range that a preset states stays when only the DAC class is replaced. --dac-max-vrms and --dac-max-dbu
    win over the DAC class, and are refused together unless they agree;
  * the background has exactly one source. --noise-preset, --ambient-dba or --octave-bands replaces the source of the
    preset together with its dBC level; two of them together are refused;
  * --ambient-dbc is refused while the source is a noise preset, which has its own dBC level.

Limits of the model: the hiss is that of one DAC channel. The noise of the amplifier itself, hum of a ground loop and
the power limit of the speaker are not in it. The hiss is an unweighted level and is compared with dBA as it is. Hiss is
high-pitched and can be heard below a background of the same level. The dose does not count the hiss.

The presets are ILLUSTRATIVE, MADE-UP EXAMPLE VALUES and not measurements. Replace them with your own.

Safety: trims, pads and limiter ceilings are cuts only. Never turn up the music against noise or hiss.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import gain_staging as gain  # noqa: E402
from garage_audio import noise_floor_advisor as noise  # noqa: E402

SCHEMA_VERSION = 1
TOOL = 'audit_noise_floor'
WIDTH = 100
STATUSES = ('PASS', 'WARN', 'FAIL')
SEVERE_OVERDRIVE_DB = 6.0                   # as in examples/gain-staging
LIMITER_CEILING_DB = (-12.0, -0.1)          # the hard safety bound of Garage Audio
HISS_ABOVE_BACKGROUND_DB = 3.0
SMALL_SNR_DB = 20.0
DEFAULT_PRESET = 'quiet-studio-monitors-pass'
VALUES_NOTE = 'The presets are illustrative, made-up example values, not measurements. Replace them with your own.'
SAFETY_NOTE = ('Read-only: nothing was measured, played, written or applied. Trims, pads and limiter ceilings are cuts '
               'only. Never turn up the music against noise or hiss. Lower the volume before you change a pad, a trim '
               'or a gain.')

# Every input of the advisors, by the name that the advisor gives it. None is a value that is not given.
GAIN_DEFAULTS = {
    'dac_preset': None, 'dac_max_vrms': None, 'dac_max_dbu': None, 'dac_dynamic_range_db': None,
    'digital_trim_db': 0.0, 'limiter_ceiling_db': -1.0, 'analog_pad_db': 0.0, 'amp_input_sensitivity_vrms': 1.4,
    'amp_gain_db': 26.0, 'speaker_sensitivity_db_1w1m': 88.0, 'speaker_impedance_ohm': 8.0, 'distance_m': 2.5}
NOISE_DEFAULTS = {
    'preset': None, 'ambient_dba': None, 'octave_bands_db': None, 'ambient_dbc': None, 'target_listening_dba': 75.0,
    'session_minutes': 60.0, 'safe_ceiling_dba': 85.0}
NOISE_SOURCES = ('preset', 'ambient_dba', 'octave_bands_db')

# MADE-UP EXAMPLE VALUES, not measurements: status, description, and what differs from the defaults above.
PRESETS = {
    'quiet-studio-monitors-pass': (
        'PASS', 'Balanced DAC with a 10 dB pad into active studio monitors, in a quiet closed garage',
        {'dac_preset': 'balanced_pro_4dbu', 'analog_pad_db': -10.0, 'distance_m': 1.2},
        {'preset': 'idle_garage', 'session_minutes': 120.0}),
    'nearfield-workbench-desk-pass': (
        'PASS', 'USB dongle into small powered speakers at arm\'s length on the workbench, with a known dBA and dBC',
        {'dac_preset': 'usb_dongle_1vrms', 'amp_input_sensitivity_vrms': 1.1, 'speaker_sensitivity_db_1w1m': 86.0,
         'speaker_impedance_ohm': 4.0, 'distance_m': 0.7},
        {'ambient_dba': 38.0, 'ambient_dbc': 52.0, 'target_listening_dba': 72.0, 'session_minutes': 180.0}),
    'analog-pad-fix-pass': (
        'PASS', 'The high-gain RCA chain below with a 12 dB analog pad and no digital trim: no overdrive and less hiss',
        {'dac_preset': 'consumer_2vrms', 'dac_dynamic_range_db': 92.0, 'analog_pad_db': -12.0,
         'amp_input_sensitivity_vrms': 0.775, 'amp_gain_db': 32.0, 'speaker_sensitivity_db_1w1m': 92.0},
        {'preset': 'idle_garage'}),
    'high-gain-rca-hiss-warn': (
        'WARN', 'Noisy unbalanced RCA output into a sensitive high-gain amplifier, tamed by a digital trim: the hiss '
                'stays',
        {'dac_preset': 'consumer_2vrms', 'dac_dynamic_range_db': 92.0, 'digital_trim_db': -8.5,
         'amp_input_sensitivity_vrms': 0.775, 'amp_gain_db': 32.0, 'speaker_sensitivity_db_1w1m': 92.0},
        {'preset': 'idle_garage'}),
    'horn-low-dynamic-range-warn': (
        'WARN', 'Horn speakers of 107 dB on a source with little dynamic range, on a very quiet night: audible hiss',
        {'dac_preset': 'consumer_2vrms', 'dac_dynamic_range_db': 88.0, 'amp_input_sensitivity_vrms': 2.0,
         'speaker_sensitivity_db_1w1m': 107.0, 'distance_m': 3.0},
        {'ambient_dba': 28.0, 'target_listening_dba': 70.0}),
    'hot-rca-bookshelf-warn': (
        'WARN', '2 Vrms RCA output straight into a 1.4 Vrms input: about 3 dB too hot, without any hiss',
        {'dac_preset': 'consumer_2vrms'},
        {'preset': 'mini_split_hvac'}),
    'digital-volume-open-bay-warn': (
        'WARN', 'Volume set by a 40 dB digital trim, with the bay door open to the street: little SNR and not '
                'enough level',
        {'dac_preset': 'consumer_2vrms', 'digital_trim_db': -40.0},
        {'preset': 'open_bay_street'}),
    'open-bay-pa-warn': (
        'WARN', 'PA speakers with a clean gain structure, but street traffic through the open bay masks the bass',
        {'dac_preset': 'balanced_pro_4dbu', 'analog_pad_db': -10.0, 'amp_gain_db': 29.0,
         'speaker_sensitivity_db_1w1m': 97.0, 'distance_m': 4.0},
        {'preset': 'open_bay_street', 'target_listening_dba': 80.0}),
    'ground-loop-hot-input-fail': (
        'FAIL', 'What not to do: +16 dBu into a 1 Vrms input to drown the hum of a ground loop. The input clips long '
                'before full scale. Fix the loop instead; the hum itself is not in the model',
        {'dac_preset': 'studio_interface_16dbu', 'amp_input_sensitivity_vrms': 1.0},
        {'preset': 'idle_garage'}),
    'compressor-running-pa-fail': (
        'FAIL', 'The PA with a piston compressor running: pause the music, do not play over it',
        {'dac_preset': 'balanced_pro_4dbu', 'analog_pad_db': -10.0, 'amp_gain_db': 29.0,
         'speaker_sensitivity_db_1w1m': 97.0, 'distance_m': 4.0},
        {'preset': 'air_compressor', 'target_listening_dba': 80.0}),
}


# ---- options -------------------------------------------------------------------------------------
def number(text):
    """A finite decimal number. The advisors check the range."""
    if re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
        value = float(text)
        if math.isfinite(value):                # 1e999 is an infinity
            return value + 0.0                  # no -0.0
    raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')


def bands(text):
    """Eight numbers, from 63 Hz to 8 kHz."""
    parts = text.split(',')
    if len(parts) != len(noise.OCTAVE_BANDS_HZ):
        raise argparse.ArgumentTypeError(f'needs {len(noise.OCTAVE_BANDS_HZ)} levels with commas between them, from '
                                         f'63 Hz to 8 kHz, not {len(parts)}')
    return [number(part.strip()) for part in parts]


NUMBER = {'type': number, 'metavar': 'N'}
# Option: the input of the advisor, its argparse settings and its help. The limits in the help are those of the advisor.
GAIN_OPTIONS = {
    '--dac-preset': ('dac_preset', {'choices': tuple(gain.DAC_PRESETS), 'metavar': 'NAME'},
                     'class of the DAC: ' + ', '.join(gain.DAC_PRESETS)),
    '--dac-max-vrms': ('dac_max_vrms', NUMBER, 'output at 0 dBFS in Vrms; wins over the DAC class'),
    '--dac-max-dbu': ('dac_max_dbu', NUMBER, 'the same in dBu'),
    '--dac-dynamic-range-db': ('dac_dynamic_range_db', NUMBER, 'above 0, at most 150; decides about the hiss'),
    '--digital-trim-db': ('digital_trim_db', NUMBER, 'before the limiter, at most 0; does not lower the hiss'),
    '--limiter-ceiling-db': ('limiter_ceiling_db', NUMBER,
                             'in dBFS, at most 0; -12.0 to -0.1 passes, above -0.1 is a FAIL, below -12.0 a WARN'),
    '--analog-pad-db': ('analog_pad_db', NUMBER, 'between the DAC and the amplifier, at most 0; lowers the hiss'),
    '--amp-sensitivity-vrms': ('amp_input_sensitivity_vrms', NUMBER, 'input for the rated output of the amplifier'),
    '--amp-gain-db': ('amp_gain_db', NUMBER, '0 to 100'),
    '--speaker-sensitivity': ('speaker_sensitivity_db_1w1m', NUMBER, 'dB SPL at 1 W and 1 m'),
    '--speaker-impedance': ('speaker_impedance_ohm', NUMBER, 'nominal impedance in ohm'),
    '--distance': ('distance_m', NUMBER, 'from the speaker to the listener in m, above 0')}
NOISE_OPTIONS = {
    '--noise-preset': ('preset', {'choices': tuple(noise.NOISE_PRESETS), 'metavar': 'NAME'},
                       'typical background, an estimate: ' + ', '.join(noise.NOISE_PRESETS)),
    '--ambient-dba': ('ambient_dba', NUMBER, 'background from a sound level meter, 0 to 140'),
    '--octave-bands': ('octave_bands_db', {'type': bands, 'metavar': 'N,N,N,N,N,N,N,N'},
                       'unweighted background per octave band, 8 levels from 63 Hz to 8 kHz'),
    '--ambient-dbc': ('ambient_dbc', NUMBER, 'the same in dBC, for the rumble; not with a noise preset'),
    '--listening-dba': ('target_listening_dba', NUMBER, 'level of the music at the listener, 30 to 110'),
    '--session-minutes': ('session_minutes', NUMBER, 'above 0, at most 240'),
    '--safe-ceiling-dba': ('safe_ceiling_dba', NUMBER, '30 to 85; can be lowered, never raised')}
SECTIONS = {'gain_staging': GAIN_OPTIONS, 'noise_floor': NOISE_OPTIONS}


class InputError(ValueError):
    """A value or a combination that cannot be used."""


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the usage text."""

    def error(self, message):
        self.exit(2, 'error: ' + ' '.join(message.split()) + '\n')


def build_parser():
    presets = '\n'.join(textwrap.fill(f'{name} [{status}]: {text}', WIDTH, initial_indent='  ',
                                      subsequent_indent='      ', break_on_hyphens=False)
                        for name, (status, text, _, _) in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter, description=__doc__,
        usage='%(prog)s [--preset NAME] [value options] [--json | --format text|json] | --list-presets',
        epilog=f'presets (illustrative, made-up example values, not measurements):\n{presets}')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the system to start from, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and stop')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='output format (default: text)')
    for title, options in (('gain structure and hiss', GAIN_OPTIONS), ('background noise and listening',
                                                                       NOISE_OPTIONS)):
        group = parser.add_argument_group(title)
        for option, (_, settings, text) in options.items():
            # Without a default, only the options that were given are in the result. The option is the key.
            group.add_argument(option, dest=option, default=argparse.SUPPRESS, help=text, **settings)
    return parser


# ---- inputs --------------------------------------------------------------------------------------
def merge(preset, overrides):
    """(inputs of both advisors, list of what was replaced) for a preset and {option: value}."""
    inputs = {'gain_staging': {**GAIN_DEFAULTS, **PRESETS[preset][2]},
              'noise_floor': {**NOISE_DEFAULTS, **PRESETS[preset][3]}}
    replaced = []

    def put(section, option, value, given):
        field = SECTIONS[section][option][0]
        replaced.append({'section': section, 'input': field, 'option': option, 'given': given,
                         'preset_value': inputs[section][field], 'value': value})
        inputs[section][field] = value

    # The background has one source. A new one takes the old one away, together with the dBC level that belongs to it.
    sources = [option for option, (field, _, _) in NOISE_OPTIONS.items()
               if field in NOISE_SOURCES and option in overrides]
    if len(sources) > 1:
        raise InputError(f"{' and '.join(sources)}: give only one source of the background noise")
    for section, options in SECTIONS.items():
        for option, (field, _, _) in options.items():
            if option in overrides:
                put(section, option, overrides[option], True)
            elif sources and field in (*NOISE_SOURCES, 'ambient_dbc') and inputs[section][field] is not None:
                put(section, option, None, False)
    background = inputs['noise_floor']
    if background['preset'] is not None and background['ambient_dbc'] is not None:
        raise InputError(f"--ambient-dbc: does not go with the noise preset {background['preset']}, which has its own "
                         'dBC level; also give --ambient-dba or --octave-bands')
    return inputs, replaced


def in_options(message):
    """The refusal of an advisor with the options instead of its field names."""
    message = re.sub(r'\bpayload\.octave_bands_db\.([0-9]+)', r'--octave-bands at \1 Hz', message)
    names = {field: option for options in SECTIONS.values() for option, (field, _, _) in options.items()
             if '_' in field}                   # "preset" is also a plain word
    return re.sub(rf"\b(?:payload\.)?({'|'.join(names)})\b", lambda found: names[found[1]], message)


# ---- judgement -----------------------------------------------------------------------------------
def tidy(value):
    return round(value, 6) + 0.0                # no -0.0


def derive(analysis, background):
    """The few figures that need both advisors, or two figures of one. The module docstring has the formulas."""
    hiss, ambient = analysis['noise_floor']['idle_spl_listening_db'], background['ambient_dba']
    listening = background['target_listening_dba']
    low, high = sorted((hiss, ambient))
    total = high + 10 * math.log10(1 + 10 ** ((low - high) / 10))   # the energy sum, without an overflow
    clean = min(analysis['dac_output']['post_limiter_vrms'], analysis['amp_interface']['amp_input_sensitivity_vrms'])
    chain = 20 * math.log10(clean / analysis['noise_floor']['post_pad_noise_vrms'])
    return {
        'derived': True,
        'system_noise_db': tidy(total), 'system_snr_db': tidy(listening - total),
        'listening_minus_hiss_db': tidy(listening - hiss), 'hiss_minus_background_db': tidy(hiss - ambient),
        'hiss_masked_by_background': hiss < ambient, 'chain_snr_db': tidy(chain),
        'max_clean_level_db': tidy(hiss + chain), 'headroom_above_listening_db': tidy(hiss + chain - listening),
        'formulas': {
            'system_noise_db': '10 * log10(10 ** (idle_spl_listening_db / 10) + 10 ** (ambient_dba / 10))',
            'system_snr_db': 'target_listening_dba - system_noise_db',
            'listening_minus_hiss_db': 'target_listening_dba - idle_spl_listening_db',
            'hiss_minus_background_db': 'idle_spl_listening_db - ambient_dba',
            'hiss_masked_by_background': 'idle_spl_listening_db < ambient_dba',
            'chain_snr_db': '20 * log10(min(post_limiter_vrms, amp_input_sensitivity_vrms) / post_pad_noise_vrms)',
            'max_clean_level_db': 'idle_spl_listening_db + chain_snr_db',
            'headroom_above_listening_db': 'max_clean_level_db - target_listening_dba'}}


def judge_gain(analysis, audit):
    """Findings (status, check, message) of the gain structure and the hiss."""
    amp, hiss = analysis['amp_interface'], analysis['noise_floor']
    over = amp['overdrive_db']
    if amp['clips_amp_before_0dbfs']:
        severe = over > SEVERE_OVERDRIVE_DB
        yield ('FAIL' if severe else 'WARN', 'overdrive',
               f"The DAC overdrives the amplifier input by {over:.2f} dB, {'more than' if severe else 'within'} the "
               f'{SEVERE_OVERDRIVE_DB:g} dB that count as mild.')
    elif amp['under_drives_amp']:
        yield ('WARN', 'overdrive', f'The DAC stays {-over:.2f} dB below full power, more than '
                                    f'{-gain.UNDER_DRIVE_DB:g} dB.')
    else:
        yield 'PASS', 'overdrive', f'The DAC stays {abs(over):.2f} dB below clipping of the amplifier input.'
    ceiling = analysis['inputs']['limiter_ceiling_db']
    low, high = LIMITER_CEILING_DB
    if ceiling > high:
        yield ('FAIL', 'limiter_ceiling',
               f'The limiter ceiling of {ceiling:g} dBFS is too high: the Garage Audio safety bound requires a limiter '
               f'ceiling between {low:.1f} and {high:.1f} dBFS. 0 dBFS leaves no protection against inter-sample '
               'clipping.')
    elif ceiling < low:
        yield ('WARN', 'limiter_ceiling', f'The limiter ceiling of {ceiling:g} dBFS is below the Garage Audio stored '
                                          f'range of {low:.1f} to {high:.1f} dBFS.')
    else:
        yield ('PASS', 'limiter_ceiling',
               f'The limiter ceiling of {ceiling:g} dBFS leaves room for peaks between the samples.')
    yield ('WARN' if hiss['hiss_risk'] in ('moderate', gain.HISS_WORST) else 'PASS', 'hiss',
           f"The DAC noise is {hiss['idle_spl_listening_db']:.1f} dB SPL at the listener: {hiss['hiss_risk']}.")
    # Overdrive is judged above, by its size; the audit refuses any.
    failed = [check['name'] for check in audit['checks'] if not check['ok'] and check['name'] != 'amp_clipping']
    if failed:
        yield 'FAIL', 'gain_staging_audit', f"The audit fails: {', '.join(failed)}."
    elif not audit['ok']:
        yield 'WARN', 'gain_staging_audit', 'The audit refuses the overdrive of the amplifier input, and nothing else.'
    else:
        yield 'PASS', 'gain_staging_audit', 'The audit passes.'


def judge_noise(background, audit):
    """Findings of the background noise: the checks of the advisor as they are."""
    for check in background['checks']:
        if check['status'] != 'skipped':
            yield check['status'].upper(), check['name'], check['message']
    # An honest result with warnings is ok; those warnings are already above.
    yield ('PASS' if audit['ok'] else 'FAIL', 'noise_floor_audit',
           'The audit passes.' if audit['ok'] else f"The audit fails: {' '.join(audit['violations'])}")


def judge_derived(derived, background):
    """Findings of the derived figures."""
    margin, snr = derived['hiss_minus_background_db'], derived['system_snr_db']
    masked = derived['hiss_masked_by_background']
    yield ('WARN' if margin > HISS_ABOVE_BACKGROUND_DB else 'PASS', 'hiss_against_background',
           f"The hiss is {abs(margin):.1f} dB {'below' if masked else 'above'} the background.")
    small = snr < SMALL_SNR_DB
    yield ('WARN' if small else 'PASS', 'system_snr',
           f"The SNR over hiss and background together is {snr:.1f} dB, {'less than' if small else 'at least'} the "
           f'{SMALL_SNR_DB:g} dB that this audit asks for.')
    headroom, listening = derived['headroom_above_listening_db'], background['target_listening_dba']
    yield ('WARN' if headroom < 0 else 'PASS', 'level_in_reach',
           f"The chain gives at most {derived['max_clean_level_db']:.1f} dB SPL cleanly at the listener: "
           f"{abs(headroom):.1f} dB {'less' if headroom < 0 else 'more'} than the {listening:g} dBA to listen at.")


def advice(analysis, background, findings):
    """The advice of the advisors, the pause of the music first, and what the derived figures add."""
    electrical = [step for step in analysis['recommendations']['remediation_steps'] if step != 'No change is needed.']
    room = background['recommendations']
    status = {item['check']: item['status'] for item in findings}
    own = []
    if status['hiss_against_background'] != 'PASS' or status['hiss'] != 'PASS':
        own.append('Do not count on the background to mask the hiss: it comes back as soon as the garage is quiet.')
    if status['system_snr'] != 'PASS':
        own.append('Improve the SNR by less noise, not by more level.')
    if status['level_in_reach'] != 'PASS':
        own.append('Do not make up for the missing level with digital gain. Undo cuts step by step with the volume '
                   'down, or listen at a lower level.')
    first, second = (room, electrical) if background['status'] == 'fail' else (electrical, room)
    return list(dict.fromkeys([*first, *second, *own]))


def build_report(preset=DEFAULT_PRESET, overrides=None):
    """The whole result as plain JSON. ``overrides`` is {option: value}. Raises InputError."""
    inputs, replaced = merge(preset, overrides or {})
    try:
        analysis = gain.analyze_gain_staging(**inputs['gain_staging'])
        background = noise.evaluate_noise_floor(inputs['noise_floor'])
    except (gain.GainStagingError, noise.NoiseFloorAdvisorError) as error:
        raise InputError(in_options(str(error))) from None
    audits = {'gain_staging': gain.audit_gain_staging_plan(analysis), 'noise_floor': noise.audit_noise_plan(background)}
    derived = derive(analysis, background)
    findings = [{'source': source, 'status': status, 'check': check, 'message': message}
                for source, found in (('gain_staging', judge_gain(analysis, audits['gain_staging'])),
                                      ('noise_floor', judge_noise(background, audits['noise_floor'])),
                                      ('derived', judge_derived(derived, background)))
                for status, check, message in found]
    status = max((item['status'] for item in findings), key=STATUSES.index)
    return {
        'schema_version': SCHEMA_VERSION, 'tool': TOOL, 'read_only': True, 'applied': False,
        'live_sound_changed': False, 'measured': False, 'status': status, 'exit_code': int(status == 'FAIL'),
        'preset': preset, 'preset_description': PRESETS[preset][1], 'replaced': replaced, 'inputs': inputs,
        'gain_staging': analysis, 'noise_floor': background, 'derived': derived, 'audits': audits,
        'findings': findings,
        'not_judged': [{'check': check['name'], 'message': check['message']}
                       for check in background['checks'] if check['status'] == 'skipped'],
        'recommendations': advice(analysis, background, findings), 'values_note': VALUES_NOTE,
        'safety_note': SAFETY_NOTE}


# ---- text ----------------------------------------------------------------------------------------
def _wrap(text, first='  - ', rest='    '):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=rest, break_on_hyphens=False)


def _shown(value):
    if value is None:
        return 'none'
    if isinstance(value, list):
        return ','.join(map(_shown, value))
    return value if isinstance(value, str) else format(value, '.10g')


def _level(volts, dbu):
    return f'{volts:.4g} Vrms ({dbu:+.2f} dBu)'


def _chain_rows(analysis):
    given, dac, amp = (analysis[key] for key in ('inputs', 'dac_output', 'amp_interface'))
    source = given['dac_preset'] if given['dac_level_source'] == 'dac_preset' else 'given level'
    over = amp['overdrive_db']
    drive = f'{over:+.2f} dB, '
    if amp['clips_amp_before_0dbfs']:
        drive += f"clips from {amp['digital_clip_point_dbfs']:.2f} dBFS up"
    else:
        drive += 'no clipping' + (', under-driven' if amp['under_drives_amp'] else '')
    yield 'DAC at 0 dBFS', (f"{_level(dac['peak_0dbfs_vrms'], dac['peak_0dbfs_dbu'])}, {source}, dynamic range "
                            f"{given['dac_dynamic_range_db']:g} dB")
    yield 'After trim and pad', (f"{_level(dac['post_trim_vrms'], dac['post_trim_dbu'])}, digital trim "
                                 f"{given['digital_trim_db']:g} dB, analog pad {given['analog_pad_db']:g} dB")
    yield 'After the limiter', (f"{_level(dac['post_limiter_vrms'], dac['post_limiter_dbu'])}, ceiling "
                                f"{given['limiter_ceiling_db']:g} dBFS")
    yield 'Amplifier input', (f"{_level(amp['amp_input_sensitivity_vrms'], amp['amp_input_sensitivity_dbu'])} for full "
                              f"power, gain {given['amp_gain_db']:g} dB")
    yield 'Overdrive', drive
    yield 'Speaker', (f"{given['speaker_sensitivity_db_1w1m']:g} dB at 1 W and 1 m, {given['speaker_impedance_ohm']:g} "
                      f"ohm, {given['distance_m']:g} m away")


def _hiss_rows(hiss):
    yield 'At 1 m', f"{hiss['idle_spl_1m_db']:.1f} dB SPL"
    yield 'At the listener', f"{hiss['idle_spl_listening_db']:.1f} dB SPL: {hiss['hiss_risk']}"


def _background_rows(result):
    source = f"noise preset {result['preset']}, an estimate" if result['ambient_is_estimate'] else (
        'octave bands' if result['ambient_source'] == 'octave_bands_db' else 'given level')
    c_level = '' if result['ambient_dbc'] is None else f" / {result['ambient_dbc']:.1f} dBC"
    yield 'Level', f"{result['ambient_dba']:.1f} dBA{c_level} ({source})"
    yield 'Noise criterion', result['nc']['label'] or 'not known without octave bands'
    if result['masking_margins'] is not None:
        masked = [str(row['frequency_hz']) for row in result['masking_margins'] if row['masked']]
        yield 'Masked bands', ', '.join(masked) + ' Hz' if masked else 'none'
    yield 'Listening level', (f"{result['target_listening_dba']:g} dBA for {result['session_minutes']:g} minutes, with "
                              f"the noise {result['combined_leq_dba']:.1f} dBA")
    yield 'Room to the ceiling', (f"{result['dynamic_range_window_db']:.1f} dB from the noise to "
                                  f"{result['safe_ceiling_dba']:g} dBA")
    yield 'Noise dose', f"{result['dose_pct']:.1f} % of the day of NIOSH"
    yield 'Trim of the music', ('pause the music' if result['pause_music_recommended'] else
                                f"{result['recommended_trim_db']:g} dB")
    yield 'Hearing protection', 'wear it' if result['hearing_protection_recommended'] else 'not needed at this level'


def _derived_rows(derived):
    margin = derived['hiss_minus_background_db']
    yield 'Hiss + background', f"{derived['system_noise_db']:.1f} dB"
    yield 'System SNR', f"{derived['system_snr_db']:.1f} dB at the listening level"
    yield 'Listening - hiss', f"{derived['listening_minus_hiss_db']:.1f} dB"
    masked = 'masked' if derived['hiss_masked_by_background'] else 'not masked'
    yield 'Hiss - background', f'{margin:+.1f} dB, {masked} by the background'
    yield 'Chain SNR', f"{derived['chain_snr_db']:.1f} dB from the DAC noise to the loudest clean sine"
    yield 'Loudest clean sine', (f"{derived['max_clean_level_db']:.1f} dB SPL at the listener, "
                                 f"{derived['headroom_above_listening_db']:+.1f} dB against the listening level")


def render_text(report):
    lines = ['System noise floor audit', '', f"Preset: {report['preset']}",
             *_wrap(report['preset_description'], '  ', '  '),
             '  ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.']
    if report['replaced']:
        lines.append('Replaced:')
        for item in report['replaced']:
            lines += _wrap(f"{item['option']}: {_shown(item['value'])} instead of {_shown(item['preset_value'])}", '  ')
    lines += ['', f"OVERALL STATUS: {report['status']}"]
    for title, rows in (('Gain structure', _chain_rows(report['gain_staging'])),
                        ('Hiss of the DAC', _hiss_rows(report['gain_staging']['noise_floor'])),
                        ('Background noise', _background_rows(report['noise_floor'])),
                        ('Derived from both', _derived_rows(report['derived']))):
        lines += ['', f'{title}:']
        for label, text in rows:
            lines += _wrap(text, f'  {label:<21}', ' ' * 23)
    lines += ['', 'Checks:']
    for item in report['findings']:
        lines += _wrap(f"[{item['status']}] {item['check']}: {item['message']}", '  ')
    for item in report['not_judged']:
        lines += _wrap(f"[not judged] {item['check']}: {item['message']}", '  ')
    lines += ['', 'Recommendations:']
    for text in report['recommendations'] or ['none']:
        lines += _wrap(text)
    return '\n'.join([*lines, '', 'Safety note:', *_wrap(report['safety_note'])])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'tool': TOOL, 'illustrative_values': True, 'default': DEFAULT_PRESET,
            'presets': [{'preset': name, 'expected_status': status, 'description': text}
                        for name, (status, text, _, _) in PRESETS.items()]})
    lines = ['Presets (illustrative, made-up example values, not measurements):']
    for name, (status, text, _, _) in PRESETS.items():
        default = ' (default)' if name == DEFAULT_PRESET else ''
        lines.append(f'  {name:<31}{status}  {text}{default}')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def emit(text: str) -> None:
    """Print to stdout. A closed pipe, such as "| head", keeps the exit status and gives no traceback."""
    try:
        print(text, flush=True)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, sys.stdout.fileno())   # what is still buffered goes there when Python exits
        finally:
            os.close(devnull)


def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, listing, as_json, chosen = (overrides.pop(name) for name in ('preset', 'list_presets', 'json', 'format'))
    if as_json and chosen == 'text':
        parser.error('--json: cannot be combined with --format text')
    as_json = as_json or chosen == 'json'
    if listing:
        if overrides:
            parser.error(f'{next(iter(overrides))}: cannot be combined with --list-presets')
        emit(list_presets(as_json))
        return 0
    try:
        report = build_report(preset or DEFAULT_PRESET, overrides)
    except InputError as error:
        parser.error(str(error))                # exits with 2
    emit(as_json_text(report) if as_json else render_text(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
