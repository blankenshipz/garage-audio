#!/usr/bin/env python3
"""Verify the load that speakers put on one amplifier output: wiring, bridged mode, cable, power and safety limits.

Read-only and standard library only: nothing uses the network, opens a sound device, plays sound, writes a file or
applies a setting. It judges stated data sheet values and measures nothing.

  python3 examples/impedance-load/verify_amp_load.py
  python3 examples/impedance-load/verify_amp_load.py --list-presets
  python3 examples/impedance-load/verify_amp_load.py --all
  python3 examples/impedance-load/verify_amp_load.py --preset quad-8ohm-parallel-amp-killer
  python3 examples/impedance-load/verify_amp_load.py --compare quad-8ohm-parallel-amp-killer quad-8ohm-series-parallel
  python3 examples/impedance-load/verify_amp_load.py --preset quad-8ohm-series-parallel --compare parallel series
  python3 examples/impedance-load/verify_amp_load.py --preset long-16awg-run --awg 10 --length-ft 60 --json
  python3 examples/impedance-load/verify_amp_load.py --topology series --speaker-ohms 8,4 --amp-watts 60

Everything is for ONE amplifier output with one cable run that carries the whole load.

From other modules of Garage Audio:
  * amp_matching: the impedance of the wired speakers, the assumed dip to 0.8 times the nominal impedance, the
    resistance and the loss of the cable, the default damping factor (100 at 8 ohm, so 0.08 ohm), and the power limits:
    more than 1.5 times the RMS rating of a speaker warns, more than 4 times fails, less than 0.5 times warns;
  * cabling_advisor: the limit of 0.5 dB for the loss of the cable;
  * audio_device, audio_config and source_routing: the range of the limiter ceiling (-12.0 to -0.1 dBFS), cut-only EQ
    (-12 to 0 dB) and the 4-hour play cap (1 to 240 min).

DERIVED here:
  * topologies: single is 1 speaker, parallel and series are 2 or more, and series-parallel is 4 or more in strings of
    --speakers-per-string speakers (default 2) in series, with the strings in parallel;
  * Z_nom and Z_min are the impedance of the network at the nominal and at the lowest impedance of every speaker. All
    dips are taken to be at the same frequency, which is the worst case;
  * bridged-mono doubles the lowest load of the amplifier, because each half sees half of the load: 4 ohm per channel
    becomes 8 ohm bridged. --amp-min-ohm is always the value per channel in stereo;
  * Z_min or Z_nom below this limit fails. Z_min below 1.15 times the limit warns. The cable is no protection;
  * speakers with different impedances in one series string warn. Only impedances are compared: different models with
    the same impedance do not belong in series either, but are not noticed;
  * loss in dB = 20 * log10(1 + R_wire / Z_nom), with R_wire there and back. The output impedance of the amplifier is
    not in it. Damping factor = Z_nom / (R_amp + R_wire). A damping factor below 20 warns;
  * R_amp is that of the output in use. It is not doubled for bridged-mono: state it with --amp-output-ohm if you
    know it;
  * --amp-watts is the power of this output, in this mode, into this load. What the cable takes is not subtracted. Equal
    speakers share it equally; others by their impedance;
  * the limiter ceiling, a positive EQ gain and the play cap fail outside their limits. An EQ cut below -12 dB only
    warns, because Garage Audio refuses it, but it harms nothing;
  * a value exactly on a limit is on the better side, and the worst finding decides the status. With --all and --compare
    the worst result does.

An option replaces that one value of the preset, or of the default preset. --compare takes two names, each of a preset
or of a topology. A topology is applied to --preset, or else to the other preset, or else to the default one.

The values of the presets are ILLUSTRATIVE and not products. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. A limiter, EQ gain or play cap that is possible but not allowed is a FAIL. One that makes no
sense, such as a limiter at 100 dBFS, is invalid input.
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
from garage_audio import amp_matching as matching  # noqa: E402
from garage_audio import cabling_advisor as cabling  # noqa: E402
from garage_audio.audio_config import EQ_LIMITS  # noqa: E402
from garage_audio.audio_device import LIMITER_DB  # noqa: E402
from garage_audio.source_routing import PLAY_MINUTES  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
SEVERITIES = ('PASS', 'WARN', 'FAIL')
CHECKS = {'amplifier_load': 'Load on the amplifier', 'speaker_match': 'Speakers in series', 'cable': 'Speaker cable',
          'power': 'Power per speaker', 'dsp_safety': 'Limiter, EQ and play cap'}
ILLUSTRATIVE_NOTE = 'The preset values are ILLUSTRATIVE and not products. Replace them with your own.'
SAFETY_NOTE = ('Read-only: nothing was played or changed. These are planning figures from stated values; if the manual '
               'of the amplifier is stricter, the manual is right. Switch the amplifier off and unplug it before '
               'you change any wiring.')

TOPOLOGIES = ('single', 'parallel', 'series', 'series-parallel')
AMP_MODES = ('stereo', 'bridged-mono')
AWGS = (10, 12, 14, 16, 18)

# A value exactly on a limit is on the better side.
BRIDGED_LOAD_FACTOR = 2.0
TIGHT_MARGIN = 1.15                                 # of the lowest load of the amplifier; warns below
MIN_DAMPING_FACTOR = 20.0                           # warns below
RESOLUTION = 1e-6                                   # amp_matching rounds to this


def _preset(description, **values):
    inputs = {
        'topology': 'single', 'speakers': 1, 'speaker_nom_ohm': 8.0, 'speaker_min_ohm': None, 'speaker_ohms': None,
        'speakers_per_string': None, 'speaker_rms_watts': 60.0, 'amp_mode': 'stereo', 'amp_min_ohm': 4.0,
        'amp_watts': 50.0, 'amp_damping_factor': matching.DEFAULT_DAMPING_FACTOR, 'amp_output_ohm': None, 'awg': 14,
        'length_ft': 20.0, 'limiter_dbfs': -1.0, 'eq_gain_db': 0.0, 'play_cap_min': 240}
    return {'description': description, 'inputs': {**inputs, **values}}


_QUAD = {'speakers': 4, 'speaker_rms_watts': 50.0, 'amp_watts': 120.0, 'awg': 12, 'length_ft': 30.0}
DEFAULT_PRESET = 'pair-8ohm-parallel-shop'
PRESETS = {
    'pair-8ohm-parallel-shop': _preset(
        'Two 8 ohm shop speakers in parallel, 4 ohm, on a 2-ohm-stable amplifier',
        topology='parallel', speakers=2, amp_min_ohm=2.0, amp_watts=100.0, awg=12, length_ft=25.0),
    'single-8ohm-bookshelf': _preset(
        'One 8 ohm bookshelf speaker on a channel of a 4-ohm-stable amplifier', awg=16, length_ft=15.0),
    'quad-8ohm-series-parallel': _preset(
        'Four 8 ohm speakers as two strings of two, 8 ohm again, on a 4-ohm-stable amplifier',
        topology='series-parallel', speakers_per_string=2, **_QUAD),
    'quad-8ohm-parallel-amp-killer': _preset(
        'What not to do: the same four 8 ohm speakers all in parallel, 2 ohm, on the same amplifier',
        topology='parallel', **_QUAD),
    'bridged-8ohm-sub': _preset(
        'One 8 ohm subwoofer on a bridged 2-ohm-stable amplifier, which then takes 4 ohm or more',
        speaker_rms_watts=400.0, amp_mode='bridged-mono', amp_min_ohm=2.0, amp_watts=500.0, awg=12, length_ft=15.0),
    'bridged-4ohm-sub-overload': _preset(
        'What not to do: a 4 ohm subwoofer on a bridged 4-ohm-stable amplifier, which then takes only 8 ohm or more',
        speaker_nom_ohm=4.0, speaker_rms_watts=400.0, amp_mode='bridged-mono', amp_watts=500.0, awg=12,
        length_ft=10.0),
    'long-16awg-run': _preset(
        'One 8 ohm speaker at the far end of 100 ft of 16 AWG cable', awg=16, length_ft=100.0),
    'tight-margin-6ohm': _preset(
        'One 6 ohm speaker with a stated dip to 4.3 ohm, just above the minimum of a 4-ohm-stable amplifier',
        speaker_nom_ohm=6.0, speaker_min_ohm=4.3),
    'series-mismatch-8-and-4': _preset(
        'An 8 ohm and a 4 ohm speaker in series: an uneven split of the voltage',
        topology='series', speakers=2, speaker_nom_ohm=None, speaker_ohms=[8.0, 4.0]),
    'unsafe-limiter-and-play-cap': _preset(
        'What not to do: a safe load, but a limiter at 0 dBFS and 5 hours of play', limiter_dbfs=0.0,
        play_cap_min=300),
}
BASE = PRESETS[DEFAULT_PRESET]['inputs']

# Field: (lowest, highest, unit) of what makes sense at all. What is safe is judged later.
WHOLE = {'speakers': (1, matching.MAX_SPEAKERS, ''), 'speakers_per_string': (2, matching.MAX_SPEAKERS // 2, ''),
         'play_cap_min': (0, 10_080, 'min')}
_OHM = (*matching.IMPEDANCE_OHM, 'ohm')
NUMBERS = {'speaker_nom_ohm': _OHM, 'speaker_min_ohm': _OHM, 'speaker_rms_watts': (*matching.POWER_W, 'W'),
           'amp_min_ohm': (*matching.AMP_MIN_IMPEDANCE_OHM, 'ohm'), 'amp_watts': (*matching.POWER_W, 'W'),
           'amp_damping_factor': (*matching.DAMPING_FACTOR, ''),
           'amp_output_ohm': (*matching.OUTPUT_IMPEDANCE_OHM, 'ohm'), 'length_ft': (*cabling.LENGTH_FT, 'ft'),
           'limiter_dbfs': (-120.0, 24.0, 'dBFS'), 'eq_gain_db': (-120.0, 24.0, 'dB')}
CHOICES = {'topology': TOPOLOGIES, 'amp_mode': AMP_MODES, 'awg': AWGS}
UNIFORM = ('speakers', 'speaker_nom_ohm', 'speaker_min_ohm')            # what --speaker-ohms replaces
AMPLIFIER = ('amp_mode', 'amp_min_ohm', 'amp_watts', 'amp_damping_factor', 'amp_output_ohm')


class AmpLoadError(ValueError):
    """An invalid input. ``field`` is the name in the inputs or in the overrides."""

    def __init__(self, field, message):
        super().__init__(f'{field}: {message}')
        self.field, self.message = field, message


# ---- inputs --------------------------------------------------------------------------------------
def _tidy(value):
    return round(value, 6) + 0.0                    # no -0.0


def _check_number(field, value, limits, whole=False):
    low, high, unit = limits
    if type(value) not in ((int,) if whole else (int, float)) or not low <= value <= high:      # also refuses NaN
        raise AmpLoadError(field, f"must be a {'whole' if whole else 'finite'} number from {low:.10g} to {high:.10g} "
                                  f'{unit}'.rstrip())


def validate(inputs):
    """Raises an AmpLoadError unless ``inputs`` has exactly the fields of BASE with valid values that fit together."""
    if type(inputs) is not dict or set(inputs) != set(BASE):
        raise AmpLoadError('inputs', 'must have exactly the fields ' + ', '.join(BASE))
    for field, allowed in CHOICES.items():
        if type(inputs[field]) is not type(allowed[0]) or inputs[field] not in allowed:
            raise AmpLoadError(field, 'must be one of ' + ', '.join(map(str, allowed)))
    topology, ohms = inputs['topology'], inputs['speaker_ohms']
    optional = {'speaker_min_ohm', *(('speaker_nom_ohm',) if ohms is not None else ()),
                *(('speakers_per_string',) if topology != 'series-parallel' else ())}
    # Exactly one of these two is needed.
    optional.add('amp_damping_factor' if inputs['amp_output_ohm'] is not None else 'amp_output_ohm')
    for limits, whole_ in ((WHOLE, True), (NUMBERS, False)):
        for field, limit in limits.items():
            if inputs[field] is not None or field not in optional:
                _check_number(field, inputs[field], limit, whole_)
    if inputs['amp_output_ohm'] is not None and inputs['amp_damping_factor'] is not None:
        raise AmpLoadError('amp_output_ohm', 'cannot be combined with --amp-damping-factor')
    if ohms is not None:
        if type(ohms) is not list or len(ohms) != inputs['speakers']:
            raise AmpLoadError('speaker_ohms', 'must be a list with one impedance for each speaker')
        for ohm in ohms:
            _check_number('speaker_ohms', ohm, _OHM)
        for field in UNIFORM[1:]:
            if inputs[field] is not None:
                raise AmpLoadError('speaker_ohms', f'cannot be combined with {option(field)}')
    elif inputs['speaker_min_ohm'] is not None and inputs['speaker_min_ohm'] > inputs['speaker_nom_ohm']:
        raise AmpLoadError('speaker_min_ohm', 'must not be above the nominal impedance of '
                                              f"{inputs['speaker_nom_ohm']:g} ohm")

    count, size = inputs['speakers'], inputs['speakers_per_string']
    if topology == 'single' and count != 1:
        raise AmpLoadError('speakers', f'must be 1 for single, not {count}; choose another --topology')
    if topology in ('parallel', 'series') and count < 2:
        raise AmpLoadError('speakers', f'must be 2 or more for {topology}, not {count}')
    if topology != 'series-parallel' and size is not None:
        raise AmpLoadError('speakers_per_string', 'is only for the topology series-parallel')
    if topology == 'series-parallel' and (count < 4 or count % size or count // size < 2):
        raise AmpLoadError('speakers', f'must be 4 or more for series-parallel and make two or more full strings of '
                                       f'{size}, not {count}')
    nominal = network(inputs)['nominal_impedance_ohm']
    if not matching.IMPEDANCE_OHM[0] <= nominal <= matching.IMPEDANCE_OHM[1]:
        raise AmpLoadError('speakers', f'the network has {nominal:g} ohm, but must have {_OHM[0]:g} to {_OHM[1]:g} ohm')


def merge(preset, overrides):
    """(inputs, notes) of a preset with the overrides."""
    if preset not in PRESETS:
        raise AmpLoadError('preset', 'must be one of ' + ', '.join(PRESETS))
    if unknown := set(overrides) - set(BASE):
        raise AmpLoadError('overrides', 'has unknown fields: ' + ', '.join(sorted(unknown)))
    base, notes = PRESETS[preset]['inputs'], []
    inputs = {**base, **overrides}
    if 'speaker_ohms' in overrides:
        for field in UNIFORM:
            if field in overrides:
                raise AmpLoadError('speaker_ohms', f'cannot be combined with {option(field)}')
        inputs.update(speakers=len(overrides['speaker_ohms']), speaker_nom_ohm=None, speaker_min_ohm=None)
    elif base['speaker_ohms'] is not None and set(overrides) & set(UNIFORM):
        if 'speaker_nom_ohm' not in overrides:
            raise AmpLoadError('speaker_nom_ohm', 'is needed too, because the speakers of the preset differ')
        inputs['speaker_ohms'] = None
    elif base['speaker_min_ohm'] is not None and 'speaker_nom_ohm' in overrides and 'speaker_min_ohm' not in overrides:
        inputs['speaker_min_ohm'] = None
        notes.append('The stated dip of the preset was left out, because it belongs to another nominal impedance.')
    if 'speakers_per_string' not in overrides:
        inputs['speakers_per_string'] = None if inputs['topology'] != 'series-parallel' else (
            base['speakers_per_string'] or matching.DEFAULT_SPEAKERS_PER_STRING)
    if 'amp_output_ohm' in overrides and 'amp_damping_factor' not in overrides:
        inputs['amp_damping_factor'] = None
    return {**inputs, 'speaker_ohms': None if inputs['speaker_ohms'] is None else list(inputs['speaker_ohms'])}, notes


# ---- figures -------------------------------------------------------------------------------------
def _below(value, limit):
    return value < limit - RESOLUTION


def _above(value, limit):
    return value > limit + RESOLUTION


def speaker_list(inputs):
    """The speakers in the form of amp_matching, in the order of the wiring."""
    if inputs['speaker_ohms'] is not None:
        return [{'nominal_impedance_ohm': ohm} for ohm in inputs['speaker_ohms']]
    return [{'nominal_impedance_ohm': inputs['speaker_nom_ohm'], 'min_impedance_ohm': inputs['speaker_min_ohm'],
             'count': inputs['speakers']}]


def _load(speakers, topology, size):
    wiring = 'parallel' if topology == 'single' else topology.replace('-', '_')
    return matching.calculate_speaker_load(speakers, wiring, size)['load']


def network(inputs):
    return _load(speaker_list(inputs), inputs['topology'], inputs['speakers_per_string'])


def shares(ohms, size):
    """(string, voltage share, power share) of every speaker, with ``size`` speakers in each string.

    Every string gets the full voltage and splits it by impedance; the power of a string is inverse to its impedance.
    """
    strings = [math.fsum(ohms[start:start + size]) for start in range(0, len(ohms), size)]
    conductance = math.fsum(1 / total for total in strings)
    return [(index // size + 1, ohm / strings[index // size], ohm / strings[index // size] ** 2 / conductance)
            for index, ohm in enumerate(ohms)]


def compute(inputs):
    """The figures that the checks judge."""
    load, count = network(inputs), inputs['speakers']
    limit = inputs['amp_min_ohm'] * (BRIDGED_LOAD_FACTOR if inputs['amp_mode'] == 'bridged-mono' else 1.0)
    cable = matching.calculate_cable_loss(
        inputs['awg'], inputs['length_ft'], 'ft', load_impedance_ohm=load['nominal_impedance_ohm'],
        amp_damping_factor=inputs['amp_damping_factor'], amp_output_impedance_ohm=inputs['amp_output_ohm'])['cable']
    ohms = inputs['speaker_ohms'] or [inputs['speaker_nom_ohm']] * count
    speakers = []
    for number_, (ohm, (string, voltage, power)) in enumerate(
            zip(ohms, shares(ohms, load['speakers_per_string'])), 1):
        watts = inputs['amp_watts'] * power
        speakers.append({'speaker': number_, 'string': string, 'nominal_ohm': ohm, 'voltage_share': _tidy(voltage),
                         'power_share': _tidy(power), 'watts': _tidy(watts),
                         'rating_ratio': _tidy(watts / inputs['speaker_rms_watts'])})
    ratios = [speaker['rating_ratio'] for speaker in speakers]
    return {
        'load': {'z_nom_ohm': load['nominal_impedance_ohm'], 'z_min_ohm': load['min_impedance_ohm'],
                 'z_min_assumed': load['min_impedance_assumed'], 'speakers_in_series': load['speakers_per_string'],
                 'parallel_strings': load['parallel_strings'], 'amp_effective_min_ohm': _tidy(limit),
                 'warn_below_ohm': _tidy(TIGHT_MARGIN * limit),
                 'margin_ratio': _tidy(load['min_impedance_ohm'] / limit)},
        'cable': {'awg': inputs['awg'], 'length_ft': inputs['length_ft'], 'r_wire_ohm': cable['resistance_ohm'],
                  'r_amp_ohm': cable['amp_output_impedance_ohm'], 'loss_db': cable['power_loss_db'],
                  'damping_factor': cable['effective_damping_factor']},
        'power': {'amp_watts': inputs['amp_watts'], 'speaker_rms_watts': inputs['speaker_rms_watts'],
                  'highest_ratio': max(ratios), 'lowest_ratio': min(ratios), 'speakers': speakers}}


# ---- checks --------------------------------------------------------------------------------------
class _Findings:
    def __init__(self):
        self.items = []

    def add(self, severity, code, message, remedy=None):
        self.items.append({'severity': severity, 'code': code, 'message': message, 'remedy': remedy})


def safer_wiring(inputs, load):
    """The wiring of the same equal speakers with the lowest impedance that passes, or None."""
    speakers, count = speaker_list(inputs), inputs['speakers']
    if len({ohm for ohm in inputs['speaker_ohms'] or ()}) > 1:
        return None                                 # different speakers do not belong in series
    options = []
    for size in range(2, count + 1):                # all in parallel is the lowest impedance there is
        if count % size == 0:
            topology = 'series' if size == count else 'series-parallel'
            result = _load(speakers, topology, None if size == count else size)
            if not _below(result['min_impedance_ohm'], load['warn_below_ohm']):
                options.append((result['min_impedance_ohm'], topology, size))
    if not options:
        return None
    lowest, topology, size = min(options)
    strings = f' --speakers-per-string {size}' if topology == 'series-parallel' else ''
    return (f'Wire the same speakers with --topology {topology}{strings}: that never drops below {lowest:.2f} ohm. '
            'The amplifier then delivers fewer watts.')


def check_load(inputs, load):
    found = _Findings()
    limit, lowest, nominal = load['amp_effective_min_ohm'], load['z_min_ohm'], load['z_nom_ohm']
    bridged = inputs['amp_mode'] == 'bridged-mono'
    source = (f"{limit:g} ohm minimum of the bridged amplifier ({BRIDGED_LOAD_FACTOR:g} x {inputs['amp_min_ohm']:g} "
              'ohm per channel)' if bridged else f'{limit:g} ohm minimum of the amplifier')
    if _below(lowest, limit):
        nominal_text = (f'Even the nominal {nominal:.2f} ohm are' if _below(nominal, limit)
                        else f'The nominal {nominal:.2f} ohm are not, but the dip is')
        remedy = safer_wiring(inputs, load) or (
            'Use speakers with a higher impedance, or an amplifier that is rated for this load'
            + (' in bridged mode, or leave the bridged mode.' if bridged else '.'))
        found.add('FAIL', 'LOAD_BELOW_AMP_MINIMUM', f'The load drops to {lowest:.2f} ohm, below the {source}. '
                  f'{nominal_text} below it. The output stage can overheat, shut down or fail from overcurrent.',
                  remedy)
    elif _below(lowest, load['warn_below_ohm']):
        found.add('WARN', 'LOAD_MARGIN_TIGHT', f'The load drops to {lowest:.2f} ohm, less than {TIGHT_MARGIN:g} times '
                  f'the {source}. There is little reserve of current.',
                  'Watch the temperature of the amplifier, give it air and keep the limiter ceiling low.')
    else:
        found.add('PASS', 'LOAD_OK', f'The load never drops below {lowest:.2f} ohm, which is enough for the {source}.')
    return found.items


def check_match(load, speakers):
    found, strings = _Findings(), {}
    for speaker in speakers:
        strings.setdefault(speaker['string'], []).append(speaker)
    for name, string in strings.items():
        if len({speaker['nominal_ohm'] for speaker in string}) > 1:
            split = ', '.join(f"{speaker['nominal_ohm']:g} ohm {100 * speaker['voltage_share']:.0f} %"
                              for speaker in string)
            found.add('WARN', 'SERIES_MISMATCH', f'String {name} has different speakers in series. They split the '
                      f'voltage unevenly ({split}), and as the impedances change with frequency, so does the split: '
                      'the crossovers and the tonal balance shift.', 'Put only identical speakers in series.')
    if not found.items:
        found.add('PASS', 'SERIES_MATCH_OK', 'No speakers are in series.' if load['speakers_in_series'] == 1
                  else 'All speakers in series have the same impedance.')
    return found.items


def _cable_ok(cable):
    return (not _above(cable['loss_db'], cabling.MAX_LOSS_DB)
            and not _below(cable['damping_factor'], MIN_DAMPING_FACTOR))


def cable_advice(inputs, cable):
    """The thinnest gauge that is good for this run, or what else helps."""
    for awg in reversed(AWGS):
        if awg < inputs['awg'] and _cable_ok(compute({**inputs, 'awg': awg})['cable']):
            return f'Use {awg} AWG or thicker for this run.'
    if _below(network(inputs)['nominal_impedance_ohm'] / cable['r_amp_ohm'], MIN_DAMPING_FACTOR):
        return ('Even without a cable the damping factor is too low: use an amplifier with a lower output impedance, '
                'or a load with a higher impedance.')
    return f'Even {AWGS[0]} AWG is too thin: move the amplifier closer to the speakers.'


def check_cable(inputs, cable):
    found = _Findings()
    run = f"{cable['length_ft']:g} ft of {cable['awg']} AWG ({cable['r_wire_ohm']:.3f} ohm there and back)"
    advice = None if _cable_ok(cable) else cable_advice(inputs, cable)
    if _above(cable['loss_db'], cabling.MAX_LOSS_DB):
        found.add('WARN', 'CABLE_LOSS_HIGH', f"{run} lose {cable['loss_db']:.2f} dB, more than "
                  f'{cabling.MAX_LOSS_DB:g} dB.', advice)
    if _below(cable['damping_factor'], MIN_DAMPING_FACTOR):
        found.add('WARN', 'DAMPING_LOW', f"The damping factor at the speakers is {cable['damping_factor']:.1f}, below "
                  f'{MIN_DAMPING_FACTOR:g}: the bass is less controlled.', advice)
    if not found.items:
        found.add('PASS', 'CABLE_OK', f"{run} lose {cable['loss_db']:.2f} dB and leave a damping factor of "
                  f"{cable['damping_factor']:.1f}.")
    return found.items


def check_power(power):
    found = _Findings()
    warn, fail = matching.OVERPOWER_RATIO
    ratio, rating = power['highest_ratio'], power['speaker_rms_watts']
    watts = max(speaker['watts'] for speaker in power['speakers'])
    message = f'A speaker can get {watts:.1f} W, {ratio:.2f} times its rating of {rating:g} W RMS'
    if _above(ratio, warn):
        severe = _above(ratio, fail)
        found.add('FAIL' if severe else 'WARN', 'OVERPOWERED', f'{message}, more than {fail if severe else warn:g} '
                  'times: the voice coil can burn.', 'Use a smaller amplifier or speakers with a higher RMS rating.'
                  if severe else 'Keep the level down and the limiter ceiling low, or use speakers with a higher RMS '
                  'rating.')
    elif _below(ratio, matching.UNDERPOWER_RATIO):
        found.add('WARN', 'UNDERPOWERED_CLIPPING_RISK', f'{message}, less than {matching.UNDERPOWER_RATIO:g} times: '
                  'the amplifier may clip before it is loud, and clipping burns tweeters.',
                  'Turn down as soon as it sounds harsh, or use a stronger amplifier.')
    else:
        found.add('PASS', 'POWER_OK', f'{message}.')
    return found.items


def check_dsp_safety(inputs):
    found = _Findings()
    ceiling, gain, minutes = inputs['limiter_dbfs'], inputs['eq_gain_db'], inputs['play_cap_min']
    if LIMITER_DB[0] <= ceiling <= LIMITER_DB[1]:
        found.add('PASS', 'LIMITER_OK', f'The limiter ceiling of {ceiling:.10g} dBFS is within {LIMITER_DB[0]:g} to '
                  f'{LIMITER_DB[1]:g} dBFS.')
    else:
        found.add('FAIL', 'LIMITER_OUT_OF_RANGE', f'The limiter ceiling of {ceiling:.10g} dBFS is not within '
                  f'{LIMITER_DB[0]:g} to {LIMITER_DB[1]:g} dBFS.', f'Set the limiter ceiling of every channel to '
                  f'{LIMITER_DB[0]:g} to {LIMITER_DB[1]:g} dBFS.')
    lowest, highest = EQ_LIMITS['gain']
    if gain > highest:
        found.add('FAIL', 'EQ_BOOST', f'The EQ boosts by {gain:.10g} dB, but it may only cut. A boost takes headroom '
                  'and power.', 'Use cuts only: an EQ gain of 0 dB or less.')
    elif gain < lowest:
        found.add('WARN', 'EQ_CUT_TOO_DEEP', f'The EQ cut of {gain:.10g} dB is deeper than the {lowest:g} dB that '
                  'Garage Audio accepts.', f'Keep the EQ gain at {lowest:g} dB or above.')
    else:
        found.add('PASS', 'EQ_CUT_ONLY_OK', f'The EQ gain of {gain:.10g} dB is no boost.')
    if PLAY_MINUTES[0] <= minutes <= PLAY_MINUTES[1]:
        found.add('PASS', 'PLAY_CAP_OK', f'{minutes} min of play are within {PLAY_MINUTES[0]} to {PLAY_MINUTES[1]} '
                  'min.')
    else:
        found.add('FAIL', 'PLAY_CAP_OUT_OF_RANGE', f'A play cap of {minutes} min is not within {PLAY_MINUTES[0]} to '
                  f'{PLAY_MINUTES[1]} min.', f'Stop after {PLAY_MINUTES[1]} min at most and let the amplifier cool.')
    return found.items


# ---- result --------------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=SEVERITIES.index, default='PASS')


def evaluate(inputs):
    """{'checks', 'computed', 'recommendations', 'status'} for a full set of inputs, see BASE."""
    validate(inputs)
    computed = compute(inputs)
    items = {'amplifier_load': check_load(inputs, computed['load']),
             'speaker_match': check_match(computed['load'], computed['power']['speakers']),
             'cable': check_cable(inputs, computed['cable']), 'power': check_power(computed['power']),
             'dsp_safety': check_dsp_safety(inputs)}
    checks = {name: {'title': CHECKS[name], 'status': worst(item['severity'] for item in found), 'findings': found}
              for name, found in items.items()}
    return {'checks': checks, 'status': worst(check['status'] for check in checks.values()), 'computed': computed,
            'recommendations': list(dict.fromkeys(item['remedy'] for found in items.values() for item in found
                                                  if item['remedy']))}


def _header(kind, status):
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'read_only': True, 'applied': False, 'status': status,
            'exit_code': int(status == 'FAIL')}


def verify(preset=DEFAULT_PRESET, overrides=None):
    """The whole result as plain JSON data."""
    overrides = dict(overrides or {})
    inputs, changes = merge(preset, overrides)
    result = evaluate(inputs)
    now, before = result['computed']['load']['z_nom_ohm'], network(PRESETS[preset]['inputs'])['nominal_impedance_ohm']
    if now != before and 'amp_watts' not in overrides:
        changes.append(f"The load is {now:g} ohm and not the {before:g} ohm of the preset, but the "
                       f"{inputs['amp_watts']:g} W of the preset are still used. Give --amp-watts for the new load.")
    return {**_header('amp_load_verification', result['status']), 'preset': preset,
            'description': PRESETS[preset]['description'], 'overrides': overrides, 'inputs': inputs,
            'checks': result['checks'], 'computed': result['computed'], 'recommendations': result['recommendations'],
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'changes': changes, 'safety': SAFETY_NOTE}}


def verify_all():
    results = [verify(name) for name in PRESETS]
    return {**_header('amp_load_verifications', worst(result['status'] for result in results)),
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'safety': SAFETY_NOTE}, 'verifications': results}


# Figure: (part of 'computed', label, format).
COMPARED = {'z_nom_ohm': ('load', 'Z_nom', '.2f', 'ohm'), 'z_min_ohm': ('load', 'Z_min', '.2f', 'ohm'),
            'amp_effective_min_ohm': ('load', 'Amplifier minimum', '.2f', 'ohm'),
            'margin_ratio': ('load', 'Z_min / minimum', '.2f', 'x'),
            'loss_db': ('cable', 'Cable loss', '.2f', 'dB'), 'damping_factor': ('cable', 'Damping factor', '.1f', ''),
            'highest_ratio': ('power', 'Power / RMS rating', '.2f', 'x')}


def compare(names, preset=None, overrides=None):
    """Two results and the difference between them. A name is that of a preset or of a topology."""
    overrides, names = dict(overrides or {}), list(names)
    for name in names:
        if name not in PRESETS and name not in TOPOLOGIES:
            raise AmpLoadError('compare', f'{name[:40]!r} is neither a preset nor a topology ('
                                          + ', '.join(TOPOLOGIES) + ')')
    wirings = [name for name in names if name in TOPOLOGIES]
    if preset is not None and not wirings:
        raise AmpLoadError('preset', 'is only for a --compare with a topology')
    if wirings and 'topology' in overrides:
        raise AmpLoadError('topology', 'cannot be combined with a --compare that names a topology')
    base = preset or next((name for name in names if name in PRESETS), DEFAULT_PRESET)
    results = []
    for name in names:
        values = dict(overrides)
        if name in TOPOLOGIES:
            values['topology'] = name
        topology = values.get('topology') or PRESETS[name]['inputs']['topology']
        if topology != 'series-parallel' and 'series-parallel' in names:
            values.pop('speakers_per_string', None)             # it is meant for the other side
        results.append(verify(base if name in TOPOLOGIES else name, values))
    first, second = results
    difference = {key: _tidy(second['computed'][part][key] - first['computed'][part][key])
                  for key, (part, *_) in COMPARED.items()}
    same = all(first['inputs'][field] == second['inputs'][field] for field in AMPLIFIER)
    changes = []
    if not same:
        changes.append('The two sides do not have the same amplifier.')
    elif difference['z_nom_ohm']:
        changes.append(f"Both sides count with {first['inputs']['amp_watts']:g} W, but a real amplifier delivers "
                       'different watts into different loads.')
    return {**_header('amp_load_comparison', worst(result['status'] for result in results)), 'names': names,
            'same_amplifier': same, 'a': first, 'b': second, 'difference': difference,
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'changes': changes, 'safety': SAFETY_NOTE}}


# ---- text ----------------------------------------------------------------------------------------
def option(name):
    return name if name in ('inputs', 'overrides') else '--' + name.replace('_', '-')


def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _row(label, text):
    return _wrap(text, f'  {label:<18}', ' ' * 20)


def _plain(value):
    if isinstance(value, list):
        return ','.join(map(_plain, value))
    return f'{value:.10g}' if isinstance(value, float) else str(value)


def _wiring_text(inputs, load):
    each = (f"{_plain(inputs['speaker_ohms'])} ohm" if inputs['speaker_ohms'] is not None
            else f"{inputs['speakers']} x {inputs['speaker_nom_ohm']:g} ohm")
    strings = (f", {load['parallel_strings']} strings of {load['speakers_in_series']}"
               if inputs['topology'] == 'series-parallel' else '')
    return f"{each}, {inputs['topology']}{strings}"


def _figures(name, result):
    """The figures of a check that its findings do not show."""
    inputs, computed = result['inputs'], result['computed']
    load, cable, power = computed['load'], computed['cable'], computed['power']
    if name == 'amplifier_load':
        assumed = (f' (assumed dip to {matching.MIN_IMPEDANCE_RATIO:.0%} of nominal)' if load['z_min_assumed']
                   else ' (stated dip)')
        return [*_row('Speakers', _wiring_text(inputs, load)), *_row('Z_nom', f"{load['z_nom_ohm']:.2f} ohm"),
                *_row('Z_min', f"{load['z_min_ohm']:.2f} ohm{assumed}"),
                *_row('Amplifier', f"{inputs['amp_mode']}, {inputs['amp_min_ohm']:g} ohm per channel in stereo; fails "
                      f"below {load['amp_effective_min_ohm']:g} ohm, warns below {load['warn_below_ohm']:g} ohm")]
    if name == 'cable':
        return [*_row('Resistance', f"wire {cable['r_wire_ohm']:.3f} ohm, amplifier {cable['r_amp_ohm']:.3f} ohm"),
                *_row('Loss', f"{cable['loss_db']:.2f} dB (warns above {cabling.MAX_LOSS_DB:g} dB)"),
                *_row('Damping factor', f"{cable['damping_factor']:.1f} (warns below {MIN_DAMPING_FACTOR:g})")]
    if name == 'power':
        lines = _row('Amplifier', f"{power['amp_watts']:g} W into this load")
        speakers = power['speakers']
        if len({speaker['power_share'] for speaker in speakers}) == 1:
            return lines + _row('Each speaker', f"{speakers[0]['watts']:.1f} W of {power['speaker_rms_watts']:g} W RMS")
        for speaker in speakers:
            lines += _row(f"Speaker {speaker['speaker']}", f"{speaker['nominal_ohm']:g} ohm, {speaker['watts']:.1f} W "
                          f"of {power['speaker_rms_watts']:g} W RMS")
        return lines
    return []


def render_text(result):
    lines = ['Amplifier load', '', f"Preset: {result['preset']}", *_wrap(result['description'], '  '),
             *_wrap(ILLUSTRATIVE_NOTE, '  ')]
    if result['overrides']:
        lines.append('Overrides:')
        for name, value in result['overrides'].items():
            lines += _wrap(f'{option(name)} {_plain(value)}', '  ')
    for note in result['notes']['changes']:
        lines += _wrap(note, '  Note: ', '    ')
    for number_, (name, check) in enumerate(result['checks'].items(), 1):
        lines += ['', f"{number_}. {check['title']}: {check['status']}", *_figures(name, result)]
        for item in check['findings']:
            lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ', '    ')
    lines += ['', 'Recommendations:']
    for text in result['recommendations'] or ['None. The load can stay as it is.']:
        lines += _wrap(text, '  - ', '    ')
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"STATUS: {result['status']}"])


def render_all(result):
    lines = ['Amplifier loads of all presets', '', *_wrap(ILLUSTRATIVE_NOTE), '',
             f"{'Status':<8}{'Preset':<31}{'Load':<6}{'Series':<8}{'Cable':<7}{'Power':<7}{'DSP':<6}"
             f"{'Z_nom':>7}{'Z_min':>7}{'Limit':>7}"]
    for item in result['verifications']:
        load, match, cable, power, dsp = (check['status'] for check in item['checks'].values())
        figures = item['computed']['load']
        lines.append(f"{item['status']:<8}{item['preset']:<31}{load:<6}{match:<8}{cable:<7}{power:<7}{dsp:<6}"
                     f"{figures['z_nom_ohm']:>7.2f}{figures['z_min_ohm']:>7.2f}"
                     f"{figures['amp_effective_min_ohm']:>7.2f}")
    return '\n'.join([*lines, '', *_wrap('Z_nom, Z_min and the limit of the amplifier are in ohm.'),
                      *_wrap(SAFETY_NOTE), '', f"WORST STATUS: {result['status']}"])


def render_comparison(result):
    sides = {'A': result['a'], 'B': result['b']}
    lines = ['Comparison of two amplifier loads', '']
    for (letter, side), name in zip(sides.items(), result['names']):
        base = f" (with the values of {side['preset']})" if name in TOPOLOGIES else ''
        lines += _wrap(f'{name}{base}: ' + _wiring_text(side['inputs'], side['computed']['load']), f'{letter}: ', '   ')
    lines += _wrap(ILLUSTRATIVE_NOTE)
    for note in dict.fromkeys([*result['notes']['changes'], *(
            note for side in sides.values() for note in side['notes']['changes'])]):
        lines += _wrap(note, 'Note: ', '  ')
    lines += ['', f"  {'':<26}{'A':>13}{'B':>13}{'B - A':>13}"]
    for key, (part, label, digits, unit) in COMPARED.items():
        first, second = (side['computed'][part][key] for side in sides.values())
        lines.append(f'  {label:<26}' + ''.join(f'{text + " " + unit:>13}'.rstrip().rjust(13) for text in (
            f'{first:{digits}}', f'{second:{digits}}', f"{result['difference'][key]:+{digits}}")))
    lines.append('')
    for name, title in CHECKS.items():
        lines.append(f'  {title:<26}' + ''.join(f"{side['checks'][name]['status']:>13}" for side in sides.values()))
    lines.append(f"  {'STATUS':<26}" + ''.join(f"{side['status']:>13}" for side in sides.values()))
    for letter, side in sides.items():
        for check in side['checks'].values():
            for item in check['findings']:
                if item['severity'] != 'PASS':
                    lines += ['', *_wrap(f"{letter}: [{item['severity']}] {item['code']}: {item['message']}", '',
                                         '   ')]
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    results = [verify(name) for name in PRESETS]
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'amp_load_presets', 'illustrative': ILLUSTRATIVE_NOTE,
            'default': DEFAULT_PRESET,
            'presets': [{name: result[name] for name in ('preset', 'description', 'status', 'exit_code', 'inputs')}
                        for result in results]})
    lines = _wrap(ILLUSTRATIVE_NOTE)
    for result in results:
        default = ' (default)' if result['preset'] == DEFAULT_PRESET else ''
        lines += _wrap(f"{result['preset']} [{result['status']}]{default}: {result['description']}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(text):
    """An argparse type: a decimal number. The range is checked later, which also refuses 1e999, an infinity."""
    if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
    return float(text) + 0.0                        # no -0.0


def whole(text):
    if not re.fullmatch(r'[+-]?[0-9]{1,9}', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a whole number of at most 9 digits')
    return int(text)


def number_list(text):
    """An argparse type: OHM,OHM,..."""
    return [number(part) for part in text.split(',')]


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        emit(self.format_help().rstrip('\n'))


# Group: {field: (help, arguments for argparse)}. Limits are added to the help of numbers.
OPTIONS = {
    'speakers': {
        'topology': ('how the speakers of this output are wired: ' + ', '.join(TOPOLOGIES),
                     {'choices': TOPOLOGIES, 'metavar': 'NAME'}),
        'speakers': ('number of equal speakers on this output', {}),
        'speaker_nom_ohm': ('nominal impedance of each speaker', {}),
        'speaker_min_ohm': (f'its lowest impedance; without it {matching.MIN_IMPEDANCE_RATIO:g} times the nominal '
                            'one', {}),
        'speaker_ohms': ('nominal impedance of every speaker in the order of the wiring, such as 8,4, instead of the '
                         'three options above; different speakers in one series string warn',
                         {'type': number_list, 'metavar': 'N,N'}),
        'speakers_per_string': ('speakers in series in each string, only for series-parallel; default '
                                f'{matching.DEFAULT_SPEAKERS_PER_STRING}', {}),
        'speaker_rms_watts': ('continuous rating of each speaker', {})},
    'amplifier': {
        'amp_mode': ('bridged-mono doubles the lowest load', {'choices': AMP_MODES}),
        'amp_min_ohm': ('lowest load per channel in stereo, also for bridged-mono', {}),
        'amp_watts': ('power of this output, in this mode, into this load', {}),
        'amp_damping_factor': (f'its damping factor at {matching.DEFAULT_DAMPING_REFERENCE_OHM:g} ohm', {}),
        'amp_output_ohm': ('its output impedance, instead of the damping factor', {})},
    'cable': {
        'awg': ('gauge of the copper cable: ' + ', '.join(map(str, AWGS)), {'type': whole, 'metavar': 'N'}),
        'length_ft': ('length of the cable, one way', {})},
    'safety limits': {
        'limiter_dbfs': (f'limiter ceiling of the channel; fails outside {LIMITER_DB[0]:g} to {LIMITER_DB[1]:g}', {}),
        'eq_gain_db': ('highest gain of the EQ; fails above 0', {}),
        'play_cap_min': (f'play time; fails outside {PLAY_MINUTES[0]} to {PLAY_MINUTES[1]}', {})},
}
FIELDS = tuple(name for group in OPTIONS.values() for name in group)


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {preset['description']}", '  ', '      '))
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json] | --compare A B | --all | --list-presets',
        description='Verify the load that speakers put on one amplifier output, its cable, power and safety limits.\n'
                    'Read-only: uses no network, plays nothing, writes no file, applies nothing.',
        epilog=f'presets (illustrative values, not products):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the starting values, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='judge every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--compare', nargs=2, metavar=('A', 'B'),
                        help='two presets or topologies side by side; the worst status decides')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')
    limits = {**NUMBERS, **WHOLE}
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(title)
        for name, (text, arguments) in options.items():
            if name in limits:
                low, high, unit = limits[name]
                text = f'{text}; {low:.10g} to {high:.10g} {unit}'.rstrip()
                arguments = {'type': whole if name in WHOLE else number, 'metavar': 'N'}
            # Without a default, only the options that were given are in the result.
            group.add_argument(option(name), dest=name, default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def emit(text):
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped; the verdict still counts
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    as_json = args['json'] or args['format'] == 'json'
    overrides = {name: args[name] for name in FIELDS if name in args}
    if args['all'] or args['list_presets']:
        if overrides or args['compare']:
            parser.error(f"{'--all' if args['all'] else '--list-presets'}: cannot be combined with "
                         + ('--compare' if args['compare'] else 'options for values'))
        if args['list_presets']:
            emit(list_presets(as_json))
            return 0
        result, render = verify_all(), render_all
    else:
        try:
            if args['compare']:
                result, render = compare(args['compare'], args['preset'], overrides), render_comparison
            else:
                result, render = verify(args['preset'] or DEFAULT_PRESET, overrides), render_text
        except AmpLoadError as error:
            parser.error(f'{option(error.field)}: {error.message}')     # exits with 2
    emit(as_json_text(result) if as_json else render(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
