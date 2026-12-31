"""End-to-end commissioning acceptance: seven gates in a fixed order and a reproducible certificate (stdlib only).

``evaluate_commissioning(spec)`` judges the evidence that was collected while commissioning a rig and returns the
certificate, a plain JSON dict. ``diff_certificates(prev, curr)`` compares two of them. ``render_markdown`` and
``render_diff_markdown`` print them for people. ``validate_spec``, ``apply_overrides``, ``canonical_sha256``,
``list_presets`` and ``preset_spec`` are the parts.

The gates, in order, and what has to pass or warn before them:

1. ``host_policy_gate``: Restart=no, a play cap above 0 and up to 240 min, the host-pin file and its mode.
2. ``dac_clock_gate``: the DAC, its channels, a locked clock at 44100, 48000 or 96000 Hz, no xruns or clock slips.
3. ``dsp_safety_gate``: valid configuration, cut-only EQ, limiter from -12.0 to -0.1 dBFS on every routed channel,
   tweeter high-pass of at least 800 Hz (bi-amp), subsonic high-pass of at least 0.75 * fb (ported), delays from 0 to
   20 ms.
4. ``zero_check_gate`` after 2 and 3: noise floor, DC offset, digital zero with the amplifiers muted.
5. ``channel_identify_gate`` after 3 and 4: identify level of at most -20.0 dBFS, channel map, polarity. A tweeter is
   never identified without a verified high-pass.
6. ``sweep_calibration_gate`` after 5: sweep level of at most -12.0 dBFS, microphone calibration, SNR, no clipping.
7. ``playback_acceptance_gate`` after 1 and 6: sources, the active audio path, a snapshot for the rollback.

Rules:

* A gate whose prerequisite is FAIL or SKIPPED_BLOCKED is SKIPPED_BLOCKED. Its checks still show what was stated, but
  they are not judged.
* Missing evidence never passes. A field that is left out or null fails its check, or warns if the check is not
  critical (owner of the host pin, checksum of the microphone calibration, state of the backup sources).
* A value of the right type but out of bounds fails its gate. An unknown field, a wrong type, a bool as a number, NaN
  or an infinity is no evidence at all and raises ``CommissioningError``, a ``ValueError``.
* The certificate has no time stamp, so equal evidence gives an equal ``content_sha256``. The digest finds accidental
  changes. It is no signature and does not prove who made the certificate.

Read-only: nothing here opens a device or a network connection, plays or applies a setting. The values are taken as
stated; the suite does not measure them.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import json
import math
import os
import re
import sys

SCHEMA_VERSION = '1.0'
SUITE_NAME = 'garage-audio-commissioning-acceptance'
PASS, WARN, FAIL, SKIPPED = 'PASS', 'WARN', 'FAIL', 'SKIPPED_BLOCKED'
STATUSES = (PASS, WARN, FAIL, SKIPPED)
BLOCKING = (FAIL, SKIPPED)
VERDICTS = ('CERTIFIED', 'CERTIFIED_WITH_WARNINGS', 'BLOCKED')      # from the best to the worst

# Each gate and its prerequisites, in the order of execution.
GATES = {
    'host_policy_gate': (),
    'dac_clock_gate': (),
    'dsp_safety_gate': (),
    'zero_check_gate': ('dac_clock_gate', 'dsp_safety_gate'),
    'channel_identify_gate': ('dsp_safety_gate', 'zero_check_gate'),
    'sweep_calibration_gate': ('channel_identify_gate',),
    'playback_acceptance_gate': ('host_policy_gate', 'sweep_calibration_gate')}

PLAY_CAP_MAX_MIN = 240.0
HOST_PIN_MODES = ('0600', '0444')
MIN_OUTPUTS = 2
SAMPLE_RATES_HZ = (44100, 48000, 96000)
RESAMPLED_RATE_HZ = 44100                   # is resampled to the 48000 Hz of the pipeline
LIMITER_DBFS = (-12.0, -0.1)
TWEETER_HPF_MIN_HZ = 800.0                  # audio_config.TWEETER_HIGHPASS_MIN_HZ
SUBSONIC_RATIO = 0.75
DELAY_MS = (0.0, 20.0)                      # audio_config.ALIGNMENT_LIMITS['delay_ms']
NOISE_PASS_DBFS, NOISE_WARN_DBFS = -70.0, -60.0
DC_PASS_MV, DC_WARN_MV = 5.0, 15.0
IDENTIFY_MAX_DBFS = -20.0
SWEEP_MAX_DBFS = -12.0
SNR_MIN_DB, SNR_GOOD_DB = 25.0, 30.0
PEAK_LIMIT_DBFS = -0.5                      # a peak has to stay below it

# Bounds of the input. A certificate made from the largest valid input is within them too.
MAX_DEPTH, MAX_NODES, MAX_TEXT, MAX_INT = 12, 20000, 20000, 10 ** 9
MAX_JSON_BYTES = 1 << 20
MAX_NAME, MAX_CHANNELS, MAX_FILTERS = 80, 32, 64

FIELDS = {
    'rig_name': 'name',
    'restart_policy': 'text', 'play_cap_minutes': 'number', 'host_pin_present': 'bool', 'host_pin_mode': 'text',
    'host_pin_owner_root': 'bool',
    'dac_enumerated': 'bool', 'dac_name': 'text', 'dac_channels': 'int', 'required_outputs': 'int',
    'sample_rate_hz': 'int', 'clock_locked': 'bool', 'xrun_count': 'int', 'clock_slip_count': 'int',
    'config_syntax_valid': 'bool', 'eq_filters': 'filters', 'max_eq_gain_db': 'number', 'routed_channels': 'channels',
    'limiter_ceilings_dbfs': 'levels', 'biamp_enabled': 'bool', 'tweeter_hpf_hz': 'number',
    'ported_sub_enabled': 'bool', 'ported_sub_fb_hz': 'number', 'subsonic_hpf_hz': 'number', 'sub_delay_ms': 'number',
    'driver_delays_ms': 'levels',
    'idle_noise_floor_dbfs': 'number', 'dc_offset_mv': 'number', 'zero_signal_verified': 'bool',
    'amps_muted_during_check': 'bool',
    'identify_includes_tweeter': 'bool', 'identify_level_dbfs': 'number', 'channel_map_verified': 'bool',
    'polarity_verified': 'bool', 'polarity_inverted_channels': 'channels',
    'sweep_level_dbfs': 'number', 'mic_cal_loaded': 'bool', 'mic_cal_sha256': 'text', 'snr_db': 'number',
    'peak_dbfs': 'number',
    'source_routing_healthy': 'bool', 'active_audio_path_confirmed': 'bool', 'rollback_snapshot_recorded': 'bool',
    'backup_sources_degraded': 'bool'}
FILTER_FIELDS = {'channel': 'name', 'type': 'name', 'freq_hz': 'number', 'q': 'number', 'gain_db': 'number'}
# Overrides for a quick what-if, by the name of the option.
OVERRIDES = {
    'restart_policy': (str, 'systemd Restart= policy'),
    'play_cap_minutes': (float, 'play cap in minutes'),
    'sample_rate': (int, 'sample rate of the DAC in Hz'),
    'tweeter_hpf_hz': (float, 'corner of the tweeter high-pass'),
    'limiter_ceiling_dbfs': (float, 'limiter ceiling of every routed channel'),
    'identify_level_dbfs': (float, 'level of the channel identify'),
    'sweep_level_dbfs': (float, 'level of the measurement sweep'),
    'max_eq_gain_db': (float, 'stated largest EQ gain; the gain of each filter is still checked'),
    'sub_delay_ms': (float, 'delay of the subwoofer')}

SAFETY_NOTE = 'Read-only: judged from the stated evidence; nothing was played, measured or applied.'


class CommissioningError(ValueError):
    """An invalid specification, certificate or argument."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a CommissioningError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _is_finite(value):
    """Whether this is an int or float, no bool, that is finite also as a float."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:                   # an int that is too large for a float
        return False


def _guard(value, name):
    """Refuse anything but plain, finite JSON of a limited size. It is iterative, so depth and cycles are no danger."""
    stack, nodes = [(name, value, 1)], 0
    while stack:
        path, item, depth = stack.pop()
        nodes += 1
        if nodes > MAX_NODES:
            raise CommissioningError(f'{name}: has more than {MAX_NODES} values', 'too_large')
        if type(item) in (dict, list):
            if depth > MAX_DEPTH:
                raise CommissioningError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if type(item) is list:
                stack.extend((f'{path}[{index}]', child, depth + 1) for index, child in enumerate(item))
                continue
            for key, child in item.items():
                if type(key) is not str or not key.isprintable() or len(key) > MAX_NAME:
                    raise CommissioningError(
                        f'{path}: keys must be printable texts of at most {MAX_NAME} characters')
                stack.append((f'{path}.{key}', child, depth + 1))
        elif type(item) is str:
            if not item.isprintable() or len(item) > MAX_TEXT:
                raise CommissioningError(f'{path}: must be a printable text of at most {MAX_TEXT} characters')
        elif item is not None and type(item) is not bool and not _is_finite(item):
            raise CommissioningError(f'{path}: must be plain JSON with finite numbers')
        elif type(item) is int and abs(item) > MAX_INT:
            raise CommissioningError(f'{path}: must be from {-MAX_INT} to {MAX_INT}')


def _name(value, path):
    if type(value) is not str or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise CommissioningError(f'{path}: must be a printable text of 1 to {MAX_NAME} characters')
    return value


def _text(value, path):
    if type(value) is not str or len(value) > MAX_NAME or not value.isprintable():
        raise CommissioningError(f'{path}: must be a printable text of at most {MAX_NAME} characters')
    return value


def _number(value, path):
    if not _is_finite(value):
        raise CommissioningError(f'{path}: must be a finite number')
    return float(value) + 0.0               # no -0.0, so that equal values have an equal digest


def _integer(value, path):
    if type(value) is not int or abs(value) > MAX_INT:
        raise CommissioningError(f'{path}: must be a whole number')
    return value


def _bool(value, path):
    if type(value) is not bool:
        raise CommissioningError(f'{path}: must be true or false')
    return value


def _channels(value, path):
    if type(value) is not list or len(value) > MAX_CHANNELS:
        raise CommissioningError(f'{path}: must be a list of at most {MAX_CHANNELS} channel names')
    return [_name(item, f'{path}[{index}]') for index, item in enumerate(value)]


def _levels(value, path):
    """Numbers by channel, sorted by name; null means not stated."""
    if type(value) is not dict or len(value) > MAX_CHANNELS:
        raise CommissioningError(f'{path}: must be an object with a number for each of at most {MAX_CHANNELS} channels')
    for key in value:
        _name(key, f'{path}: channel')
    return {key: None if value[key] is None else _number(value[key], f'{path}.{key}') for key in sorted(value)}


def _filters(value, path):
    if type(value) is not list or len(value) > MAX_FILTERS:
        raise CommissioningError(f'{path}: must be a list of at most {MAX_FILTERS} filters')
    result = []
    for index, item in enumerate(value):
        where = f'{path}[{index}]'
        if type(item) is not dict:
            raise CommissioningError(f'{where}: must be an object')
        _known(item, FILTER_FIELDS, where)
        if item.get('gain_db') is None:
            raise CommissioningError(f'{where}.gain_db: is required')
        result.append({key: KINDS[kind](item[key], f'{where}.{key}') for key, kind in FILTER_FIELDS.items()
                       if item.get(key) is not None})
    return result


KINDS = {'name': _name, 'text': _text, 'number': _number, 'int': _integer, 'bool': _bool, 'channels': _channels,
         'levels': _levels, 'filters': _filters}


def _known(value, fields, path):
    unknown = sorted(set(value) - set(fields))
    if unknown:
        raise CommissioningError(f'{path}: unknown field {unknown[0]}')


def validate_spec(spec):
    """The specification with every field, null where nothing is stated. The argument is not changed."""
    if type(spec) is not dict:
        raise CommissioningError('spec: must be an object')
    _guard(spec, 'spec')
    _known(spec, FIELDS, 'spec')
    if spec.get('rig_name') is None:
        raise CommissioningError('rig_name: is required')
    return {name: None if spec.get(name) is None else KINDS[kind](spec[name], name) for name, kind in FIELDS.items()}


def apply_overrides(spec, overrides):
    """The validated specification with the values of command line options (see OVERRIDES); None changes nothing."""
    result = validate_spec(spec)
    if type(overrides) is not dict:
        raise CommissioningError('overrides: must be an object')
    _known(overrides, OVERRIDES, 'overrides')
    for name, value in overrides.items():
        if value is None:
            continue
        if name == 'limiter_ceiling_dbfs':
            channels = {*(result['routed_channels'] or ()), *(result['limiter_ceilings_dbfs'] or ())}
            result['limiter_ceilings_dbfs'] = dict.fromkeys(sorted(channels), _number(value, name))
        else:
            field = 'sample_rate_hz' if name == 'sample_rate' else name
            result[field] = KINDS[FIELDS[field]](value, name)
    return result


# ---- checks --------------------------------------------------------------------------------------
def _show(value):
    """A number without a trailing .0 and otherwise exact, so that -19.99 is never shown as -20."""
    text = repr(value)
    return text.removesuffix('.0')


def _worst(statuses):
    return max(statuses, key=STATUSES.index, default=PASS)


class _Checks:
    """The checks of one gate, each with its remediation."""

    def __init__(self):
        self.items = []

    def add(self, check_id, status, message, observed, expected, fix):
        self.items.append(({'check_id': check_id, 'status': status, 'message': message, 'observed': observed,
                            'expected': expected}, fix))

    def flag(self, check_id, value, good, bad, fix, *, wanted=True, otherwise=FAIL):
        """A bool that has to be ``wanted``; anything else, also a missing one, is ``otherwise``."""
        ok = value is wanted
        message = good if ok else f'Not stated: {check_id}.' if value is None else bad
        self.add(check_id, PASS if ok else otherwise, message, value, wanted, fix)

    def level(self, check_id, value, judge, what, unit, expected, fix):
        """A number that ``judge`` turns into a status; a missing one fails."""
        status = FAIL if value is None else judge(value)
        message = f'{what} is not stated.' if value is None else f'{what} is {_show(value)} {unit}'.rstrip() + '.'
        self.add(check_id, status, message, value, expected, fix)


def _host_policy(spec, checks):
    policy = spec['restart_policy']
    checks.add('restart_policy', PASS if policy == 'no' else FAIL,
               'The restart policy is not stated.' if policy is None else f'The unit has Restart={policy}.',
               policy, 'no', 'Set Restart=no in the systemd unit of the audio service and run systemctl daemon-reload, '
               'so that a terminal exit 1 stops without a restart loop.')
    checks.level('play_cap', spec['play_cap_minutes'], lambda v: PASS if 0 < v <= PLAY_CAP_MAX_MIN else FAIL,
                 'The play cap', 'min', '> 0 and <= 240 min',
                 'Set the play cap to more than 0 and at most 240 minutes.')
    checks.flag('host_pin_present', spec['host_pin_present'], 'The host-pin file is present.',
                'The host-pin file is missing.', 'Create the host-pin file on the audio host with mode 0600.')
    mode = spec['host_pin_mode']
    checks.add('host_pin_mode', PASS if mode in HOST_PIN_MODES else FAIL,
               'The mode of the host-pin file is not stated.' if mode is None else
               f'The mode of the host-pin file is {mode or "empty"}.', mode, '0600 or 0444',
               'Run chmod 0600 on the host-pin file (0444 is accepted too).')
    checks.flag('host_pin_owner_root', spec['host_pin_owner_root'], 'The host-pin file belongs to root.',
                'The host-pin file does not belong to root.', 'Run chown root:root on the host-pin file.',
                otherwise=WARN)


def _dac_clock(spec, checks):
    name, found = spec['dac_name'], spec['dac_enumerated']
    ok = found is True and bool((name or '').strip())
    checks.add('dac_enumerated', PASS if ok else FAIL,
               'The USB DAC is enumerated.' if ok else 'The USB DAC is enumerated without a name.' if found is True else
               'The USB DAC is not enumerated.', {'dac_enumerated': found, 'dac_name': name},
               'dac_enumerated true and a dac_name',
               'Reconnect and power the USB DAC, check that aplay -l lists it, and record its name.')
    have, need = spec['dac_channels'], spec['required_outputs']
    ok = have is not None and need is not None and have >= need >= MIN_OUTPUTS
    checks.add('dac_channels', PASS if ok else FAIL,
               'The channels of the DAC or the required outputs are not stated.' if have is None or need is None else
               f'The DAC has {have} channels for {need} required outputs.',
               {'dac_channels': have, 'required_outputs': need}, 'dac_channels >= required_outputs >= 2',
               'Use a DAC with at least as many output channels as the rig requires, and state at least 2 required '
               'outputs.')
    rate = spec['sample_rate_hz']
    status = WARN if rate == RESAMPLED_RATE_HZ else PASS if rate in SAMPLE_RATES_HZ else FAIL
    checks.add('sample_rate', status, 'The sample rate is not stated.' if rate is None else
               f'The sample rate is {rate} Hz' + (' and is resampled to the 48000 Hz of the pipeline.'
                                                  if status == WARN else '.'),
               rate, '48000 or 96000 Hz (44100 Hz warns)', 'Set the DAC and the pipeline to 48000 Hz or 96000 Hz.')
    checks.flag('clock_locked', spec['clock_locked'], 'The clock is locked.', 'The clock is not locked.',
                'Select one clock source for the DAC and wait until it reports a lock.')
    for key, what in (('xrun_count', 'xruns'), ('clock_slip_count', 'clock slips')):
        count = spec[key]
        checks.add(key, PASS if count == 0 else FAIL,
                   f'The number of {what} is not stated.' if count is None else f'{count} {what} were counted.',
                   count, 0, f'Remove the cause of the {what} (buffer size, USB port, clock source), reset the counter '
                   'and repeat the soak until it stays at 0.')


def _tweeter_verified(spec):
    corner = spec['tweeter_hpf_hz']
    return corner is not None and corner >= TWEETER_HPF_MIN_HZ


def _dsp_eq(spec, checks):
    filters, stated = spec['eq_filters'], spec['max_eq_gain_db']
    gains = [item['gain_db'] for item in filters or ()] + ([] if stated is None else [stated])
    boosts = [f'eq_filters[{index}] ({_show(item["gain_db"])} dB)' for index, item in enumerate(filters or ())
              if item['gain_db'] > 0]
    if stated is not None and stated > 0:
        boosts.append(f'max_eq_gain_db ({_show(stated)} dB)')
    if filters is None:
        message = 'The EQ filters are not stated.'
    elif boosts:
        message = f"The EQ boosts: {', '.join(boosts)}."
    else:
        message = f'All {len(filters)} EQ filters only cut' + (f', at most {_show(max(gains))} dB.' if gains else '.')
    checks.add('eq_cut_only', FAIL if filters is None or boosts else PASS, message,
               {'eq_filters': filters, 'max_eq_gain_db': stated}, 'every gain <= 0.0 dB',
               'List every EQ filter and set each gain to 0.0 dB or less; lower the other bands instead of a boost.')


def _dsp_channels(spec, checks):
    routed, need, have = spec['routed_channels'], spec['required_outputs'], spec['dac_channels']
    twice = routed is not None and len(set(routed)) < len(routed)
    short = routed is not None and need is not None and len(routed) < need
    over = routed is not None and have is not None and len(routed) > have
    checks.add('routed_channels', FAIL if not routed or twice or short or over else PASS,
               'No routed channels are stated.' if not routed else 'A routed channel is listed twice.' if twice else
               f'{len(routed)} channels are routed' + (f', but {need} outputs are required.' if short else
                                                    f', but the DAC has only {have}.' if over else '.'),
               {'routed_channels': routed, 'required_outputs': need, 'dac_channels': have},
               'each routed output once, at least the required and at most the channels of the DAC',
               'List every routed output channel exactly once, so that its limiter is checked, and route no more '
               'channels than the DAC has.')
    ceilings = spec['limiter_ceilings_dbfs'] or {}
    low, high = LIMITER_DBFS
    bad = [f'{name} has none' for name in dict.fromkeys(routed or ()) if ceilings.get(name) is None]
    bad += [f'{name} has {_show(value)} dBFS' for name, value in ceilings.items()
            if value is not None and not low <= value <= high]
    checks.add('limiter_ceilings', FAIL if bad or not routed else PASS,
               f"Limiter ceilings: {', '.join(bad)}." if bad else 'The limiters cannot be checked without routed '
               'channels.' if not routed else 'Every routed channel has a limiter within the bounds.',
               spec['limiter_ceilings_dbfs'], '-12.0 to -0.1 dBFS on every routed channel',
               'Add a limiter with a ceiling from -12.0 to -0.1 dBFS to every routed channel.')


def _dsp_highpasses(spec, checks):
    biamp, corner = spec['biamp_enabled'], spec['tweeter_hpf_hz']
    ok = biamp is False or biamp is True and _tweeter_verified(spec)
    checks.add('tweeter_hpf', PASS if ok else FAIL,
               'It is not stated whether the rig is bi-amped.' if biamp is None else
               'The rig is not bi-amped, so no tweeter high-pass is required.' if biamp is False else
               'The bi-amped tweeters have no high-pass.' if corner is None else
               f'The tweeter high-pass is at {_show(corner)} Hz.',
               {'biamp_enabled': biamp, 'tweeter_hpf_hz': corner}, '>= 800.0 Hz if bi-amped',
               'State biamp_enabled and, for a bi-amped rig, set the high-pass of every tweeter to the crossover '
               'frequency of the driver, never below 800 Hz. Keep the tweeter amplifiers off until then.')
    ported, tuning, subsonic = spec['ported_sub_enabled'], spec['ported_sub_fb_hz'], spec['subsonic_hpf_hz']
    # The tolerance only takes up the rounding of the product.
    ok = ported is False or ported is True and tuning is not None and tuning > 0 and subsonic is not None \
        and subsonic >= SUBSONIC_RATIO * tuning - 1e-9
    fix = 'State ported_sub_enabled and, for a ported subwoofer, its tuning ported_sub_fb_hz and a subsonic ' \
          'high-pass of at least 0.75 times the tuning'
    if ported is True and tuning is not None and tuning > 0:
        fix += f', here at least {_show(round(SUBSONIC_RATIO * tuning, 6))} Hz'
    checks.add('subsonic_hpf', PASS if ok else FAIL,
               'It is not stated whether the subwoofer is ported.' if ported is None else
               'There is no ported subwoofer, so no subsonic high-pass is required.' if ported is False else
               'The tuning of the ported subwoofer is not stated, so its high-pass is not verified.'
               if tuning is None else f'The tuning of {_show(tuning)} Hz is not above 0.' if tuning <= 0 else
               f'The ported subwoofer, tuned to {_show(tuning)} Hz, has no subsonic high-pass.' if subsonic is None else
               f'The subsonic high-pass is at {_show(subsonic)} Hz for a tuning of {_show(tuning)} Hz.',
               {'ported_sub_enabled': ported, 'ported_sub_fb_hz': tuning, 'subsonic_hpf_hz': subsonic},
               '>= 0.75 * ported_sub_fb_hz if ported', fix + '.')


def _dsp_safety(spec, checks):
    checks.flag('config_syntax', spec['config_syntax_valid'], 'The CamillaDSP configuration is valid.',
                'The CamillaDSP configuration is not valid.',
                'Run camilladsp --check on the configuration and correct what it reports.')
    _dsp_eq(spec, checks)
    _dsp_channels(spec, checks)
    _dsp_highpasses(spec, checks)
    sub, drivers = spec['sub_delay_ms'], spec['driver_delays_ms']
    delays = [('sub', sub), *((drivers or {}).items())]
    low, high = DELAY_MS
    bad = [f'{name} {_show(value)} ms' for name, value in delays if value is not None and not low <= value <= high]
    bad += [f'{name} not stated' for name, value in (drivers or {}).items() if value is None]
    missing = sub is None and not drivers
    checks.add('delays', FAIL if bad or missing else PASS,
               'No delays are stated.' if missing else f"Delays out of bounds: {', '.join(bad)}." if bad else
               'All delays are within the bounds.', {'sub_delay_ms': sub, 'driver_delays_ms': drivers},
               '0.0 to 20.0 ms', 'Set every delay from 0.0 to 20.0 ms; instead of a negative delay, delay the other '
               'drivers.')


def _zero_check(spec, checks):
    checks.level('idle_noise_floor', spec['idle_noise_floor_dbfs'],
                 lambda v: PASS if v <= NOISE_PASS_DBFS else WARN if v <= NOISE_WARN_DBFS else FAIL,
                 'The idle noise floor', 'dBFS', '<= -70.0 dBFS (up to -60.0 warns)',
                 'Lower the idle noise floor to -70 dBFS or less: check grounding, cabling and gain staging.')
    checks.level('dc_offset', spec['dc_offset_mv'],
                 lambda v: PASS if abs(v) <= DC_PASS_MV else WARN if abs(v) <= DC_WARN_MV else FAIL,
                 'The DC offset', 'mV', 'within 5.0 mV (up to 15.0 warns)',
                 'Bring the DC offset within 5 mV before a speaker is connected: check the DAC output and the '
                 'amplifier input.')
    checks.flag('zero_signal', spec['zero_signal_verified'], 'Digital zero was verified.',
                'Digital zero was not verified.', 'Verify digital zero on every output before unmuting the amplifiers.')
    checks.flag('amps_muted', spec['amps_muted_during_check'], 'The amplifiers were muted during the check.',
                'The amplifiers were not muted during the check.',
                'Mute or switch off all amplifiers and repeat the zero check.')


def _channel_identify(spec, checks):
    biamp, wanted, verified = spec['biamp_enabled'], spec['identify_includes_tweeter'], _tweeter_verified(spec)
    tweeter = biamp is not False or wanted is True
    checks.add('tweeter_protection', FAIL if tweeter and not verified else PASS,
               'No tweeter is identified directly.' if not tweeter else 'The tweeter high-pass is verified.' if verified
               else 'A direct tweeter identify is refused: no high-pass of at least 800 Hz is verified.',
               {'biamp_enabled': biamp, 'identify_includes_tweeter': wanted, 'tweeter_hpf_verified': verified},
               'a verified tweeter high-pass >= 800.0 Hz before a tweeter identify',
               'Do not identify the tweeters. Set and verify a tweeter high-pass of at least 800 Hz first.')
    checks.level('identify_level', spec['identify_level_dbfs'], lambda v: PASS if v <= IDENTIFY_MAX_DBFS else FAIL,
                 'The identify level', 'dBFS', '<= -20.0 dBFS',
                 'Lower the channel identify stimulus to -20.0 dBFS or less.')
    checks.flag('channel_map', spec['channel_map_verified'], 'The channel map is verified.',
                'The channel map is not verified.',
                'Identify one channel at a time and correct the routing until each one is heard from its own driver.')
    polarity, inverted = spec['polarity_verified'], spec['polarity_inverted_channels']
    checks.add('polarity', PASS if polarity is True and not inverted else FAIL,
               f"Inverted channels: {', '.join(inverted)}." if inverted else 'The polarity is verified.'
               if polarity is True else 'The polarity is not verified.',
               {'polarity_verified': polarity, 'polarity_inverted_channels': inverted},
               'verified and no inverted channel',
               'Correct the wiring of every inverted channel and verify the polarity of all channels.')


def _sweep_calibration(spec, checks):
    checks.level('sweep_level', spec['sweep_level_dbfs'], lambda v: PASS if v <= SWEEP_MAX_DBFS else FAIL,
                 'The sweep level', 'dBFS', '<= -12.0 dBFS', 'Lower the measurement sweep to -12.0 dBFS or less.')
    checks.flag('mic_cal_loaded', spec['mic_cal_loaded'], 'The microphone calibration is loaded.',
                'The microphone calibration is not loaded.',
                'Load the calibration file that belongs to the measurement microphone.')
    digest = spec['mic_cal_sha256']
    valid = digest is not None and re.fullmatch('[0-9a-fA-F]{64}', digest) is not None
    checks.add('mic_cal_sha256', PASS if valid else WARN if digest is None else FAIL,
               'The checksum of the microphone calibration is recorded.' if valid else
               'The checksum of the microphone calibration is not stated.' if digest is None else
               'The checksum of the microphone calibration is no SHA-256.', digest, '64 hexadecimal digits',
               'Run sha256sum on the microphone calibration file and record the result as mic_cal_sha256.')
    checks.level('snr', spec['snr_db'], lambda v: FAIL if v < SNR_MIN_DB else WARN if v < SNR_GOOD_DB else PASS,
                 'The signal-to-noise ratio', 'dB', '>= 30.0 dB (from 25.0 warns)',
                 'Raise the SNR to 30 dB or more: quieten the room, move the microphone closer or average more sweeps. '
                 'Do not raise the sweep above -12.0 dBFS.')
    checks.level('peak', spec['peak_dbfs'], lambda v: PASS if v < PEAK_LIMIT_DBFS else FAIL,
                 'The recorded peak', 'dBFS', '< -0.5 dBFS',
                 'Lower the microphone input gain until the peak stays below -0.5 dBFS, and repeat the sweep.')


def _playback_acceptance(spec, checks):
    checks.flag('source_routing', spec['source_routing_healthy'], 'The source routing is healthy.',
                'The source routing is not healthy.',
                'Repair the source routing until every configured source (such as Spotify Connect, AirPlay or Music '
                'Assistant) is listed as available.')
    checks.flag('active_audio_path', spec['active_audio_path_confirmed'], 'The active audio path is confirmed.',
                'The active audio path is not confirmed.',
                'Play a source at a low level and confirm the path from the source through the DSP to the DAC.')
    checks.flag('rollback_snapshot', spec['rollback_snapshot_recorded'], 'A snapshot for the rollback is recorded.',
                'No snapshot for the rollback is recorded.',
                'Record a snapshot of the working configuration for the rollback before accepting playback.')
    checks.flag('backup_sources', spec['backup_sources_degraded'], 'The backup sources are available.',
                'The backup sources are degraded.', 'Restore the backup sources and state backup_sources_degraded.',
                wanted=False, otherwise=WARN)


_JUDGES = {
    'host_policy_gate': _host_policy, 'dac_clock_gate': _dac_clock, 'dsp_safety_gate': _dsp_safety,
    'zero_check_gate': _zero_check, 'channel_identify_gate': _channel_identify,
    'sweep_calibration_gate': _sweep_calibration, 'playback_acceptance_gate': _playback_acceptance}


# ---- certificate ---------------------------------------------------------------------------------
def canonical_sha256(payload):
    """SHA-256 of the canonical JSON of a certificate, without its own ``content_sha256``."""
    body = {key: value for key, value in payload.items() if key != 'content_sha256'}
    text = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


def _blockers(gate_id, statuses):
    return [name for name in GATES[gate_id] if statuses[name] in BLOCKING]


def _blocked_text(blocked_by, statuses):
    """What to resolve: the blocking gates and, if they are blocked themselves, the failed gates behind them."""
    roots, waiting = [], list(blocked_by)
    while waiting:
        gate_id = waiting.pop(0)
        if statuses[gate_id] == FAIL:
            roots.append(gate_id)
        else:
            waiting += _blockers(gate_id, statuses)
    text = ' and '.join(f'{name} ({statuses[name]})' for name in blocked_by)
    behind = [name for name in GATES if name in roots and name not in blocked_by]
    return text + (f", caused by {' and '.join(behind)}" if behind else '')


def _judge_gate(order, gate_id, spec, statuses):
    checks = _Checks()
    _JUDGES[gate_id](spec, checks)
    items, fixes = [item for item, _ in checks.items], [fix for item, fix in checks.items if item['status'] != PASS]
    status, blocked_by = _worst(item['status'] for item in items), _blockers(gate_id, statuses)
    if blocked_by:
        status, text = SKIPPED, _blocked_text(blocked_by, statuses)
        for item in items:
            item.update(status=SKIPPED, message='Not judged, a prerequisite is blocking.')
        fixes = [f'Resolve {text}, then run {gate_id} again.']
    details = {'tweeter_hpf_verified': _tweeter_verified(spec)} if gate_id == 'dsp_safety_gate' else {}
    return {'gate_id': gate_id, 'order': order, 'status': status, 'prerequisites': list(GATES[gate_id]),
            'blocked_by': blocked_by, 'checks': items, 'details': details, 'remediation': fixes}


def _summary(gates):
    by_status = {status: [gate['gate_id'] for gate in gates if gate['status'] == status] for status in STATUSES}
    return {**{status: len(names) for status, names in by_status.items()}, 'total_gates': len(gates),
            'blocked_gates': by_status[SKIPPED], 'warning_gates': by_status[WARN], 'failed_gates': by_status[FAIL]}


def _verdict(gates):
    worst = _worst(gate['status'] for gate in gates)
    return VERDICTS[min(STATUSES.index(worst), 2)]


def evaluate_commissioning(spec):
    """Judge the evidence of a rig through all seven gates and return the certificate."""
    values = validate_spec(spec)
    gates, statuses = [], {}
    for order, gate_id in enumerate(GATES, 1):
        gates.append(_judge_gate(order, gate_id, values, statuses))
        statuses[gate_id] = gates[-1]['status']
    verdict = _verdict(gates)
    certificate = {
        'schema_version': SCHEMA_VERSION, 'suite_name': SUITE_NAME, 'rig_name': values['rig_name'], 'verdict': verdict,
        'exit_code': int(verdict == 'BLOCKED'), 'summary': _summary(gates), 'gates': gates,
        'remediation_plan': [fix for gate in gates for fix in gate['remediation']]}
    certificate = copy.deepcopy(certificate)        # no part of it is shared
    certificate['content_sha256'] = canonical_sha256(certificate)
    return certificate


_CERTIFICATE_KEYS = {'schema_version', 'suite_name', 'rig_name', 'verdict', 'exit_code', 'summary', 'gates',
                     'remediation_plan', 'content_sha256'}
_GATE_KEYS = {'gate_id', 'order', 'status', 'prerequisites', 'blocked_by', 'checks', 'details', 'remediation'}
_CHECK_KEYS = {'check_id', 'status', 'message', 'observed', 'expected'}


def _exact(value, keys, path):
    if type(value) is not dict or set(value) != keys:
        raise CommissioningError(f"{path}: must be an object with exactly {', '.join(sorted(keys))}",
                                 'invalid_certificate')


def _texts(value, path):
    if type(value) is not list or any(type(item) is not str for item in value):
        raise CommissioningError(f'{path}: must be a list of texts', 'invalid_certificate')


def _same(left, right):
    """Equality of JSON values, for which true is not 1."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _checked_gate(gate, order, gate_id, statuses, path):
    def need(condition, field):
        if not condition:
            raise CommissioningError(f'{path}.{field}: does not fit the certificate', 'invalid_certificate')

    _exact(gate, _GATE_KEYS, path)
    need(gate['gate_id'] == gate_id, 'gate_id')
    need(_same(gate['order'], order), 'order')
    need(gate['prerequisites'] == list(GATES[gate_id]), 'prerequisites')
    need(gate['blocked_by'] == _blockers(gate_id, statuses), 'blocked_by')
    need(type(gate['details']) is dict, 'details')
    _texts(gate['remediation'], f'{path}.remediation')
    need(type(gate['checks']) is list and gate['checks'], 'checks')
    for index, check in enumerate(gate['checks']):
        where = f'checks[{index}]'
        _exact(check, _CHECK_KEYS, f'{path}.{where}')
        need(type(check['check_id']) is str, f'{where}.check_id')
        need(type(check['message']) is str, f'{where}.message')
        need(check['status'] in STATUSES and (check['status'] == SKIPPED) == bool(gate['blocked_by']),
             f'{where}.status')
    need(len({check['check_id'] for check in gate['checks']}) == len(gate['checks']), 'checks')
    need(gate['status'] == _worst(check['status'] for check in gate['checks']), 'status')
    need(bool(gate['remediation']) == (gate['status'] != PASS), 'remediation')


def _checked_certificate(certificate, name='certificate'):
    """Refuse anything that is no complete, consistent and unchanged certificate."""
    if type(certificate) is not dict:
        raise CommissioningError(f'{name}: must be a certificate object', 'invalid_certificate')
    _guard(certificate, name)
    _exact(certificate, _CERTIFICATE_KEYS, name)
    for key, wanted in (('schema_version', SCHEMA_VERSION), ('suite_name', SUITE_NAME)):
        if certificate[key] != wanted:
            raise CommissioningError(f'{name}.{key}: must be {wanted}', 'invalid_certificate')
    _name(certificate['rig_name'], f'{name}.rig_name')
    gates, statuses = certificate['gates'], {}
    if type(gates) is not list or len(gates) != len(GATES):
        raise CommissioningError(f'{name}.gates: must be a list of {len(GATES)} gates', 'invalid_certificate')
    for index, gate_id in enumerate(GATES):
        _checked_gate(gates[index], index + 1, gate_id, statuses, f'{name}.gates[{index}]')
        statuses[gate_id] = gates[index]['status']
    verdict = _verdict(gates)
    for key, wanted in (('verdict', verdict), ('exit_code', int(verdict == 'BLOCKED')), ('summary', _summary(gates)),
                        ('remediation_plan', [fix for gate in gates for fix in gate['remediation']])):
        if not _same(certificate[key], wanted):
            raise CommissioningError(f'{name}.{key}: does not fit the gates', 'invalid_certificate')
    if certificate['content_sha256'] != canonical_sha256(certificate):
        raise CommissioningError(f'{name}.content_sha256: does not fit the content', 'invalid_certificate')
    return certificate


# ---- comparison ----------------------------------------------------------------------------------
def _rank(status):
    """FAIL and SKIPPED_BLOCKED are equally bad."""
    return min(STATUSES.index(status), 2)


def _classify(before, after):
    if _rank(after) > _rank(before):
        return 'regressed'
    if _rank(after) < _rank(before):
        return 'newly_fixed'
    return 'still_failing' if after in BLOCKING else 'unchanged'


def _drift(gate_id, before, after):
    """The checks of a gate whose observed values differ."""
    old, new = ({check['check_id']: check for check in gate['checks']} for gate in (before, after))
    result = []
    for check_id in dict.fromkeys([*old, *new]):
        left, right = old.get(check_id, {}), new.get(check_id, {})
        if not left or not right or not _same(left['observed'], right['observed']):
            result.append({'gate_id': gate_id, 'check_id': check_id, 'before': left.get('observed'),
                           'after': right.get('observed'), 'before_status': left.get('status'),
                           'after_status': right.get('status')})
    return result


def diff_certificates(prev, curr):
    """Compare two certificates. Every gate is in one of regressions, newly_fixed, still_failing, unchanged_gates."""
    _checked_certificate(prev, 'prev')
    _checked_certificate(curr, 'curr')
    transitions, drift = [], []
    for before, after in zip(prev['gates'], curr['gates']):
        gate_id = before['gate_id']
        transitions.append({'gate_id': gate_id, 'order': before['order'], 'before': before['status'],
                            'after': after['status'], 'classification': _classify(before['status'], after['status'])})
        drift += _drift(gate_id, before, after)
    groups = {kind: [item['gate_id'] for item in transitions if item['classification'] == kind]
              for kind in ('regressed', 'newly_fixed', 'still_failing', 'unchanged')}
    old, new = (VERDICTS.index(item['verdict']) for item in (prev, curr))
    return copy.deepcopy({
        'schema_version': SCHEMA_VERSION, 'suite_name': SUITE_NAME + '-diff',
        'rig_name': {'from': prev['rig_name'], 'to': curr['rig_name']},
        'content_sha256': {'from': prev['content_sha256'], 'to': curr['content_sha256']},
        'verdict_change': {'from': prev['verdict'], 'to': curr['verdict'],
                           'direction': 'regressed' if new > old else 'improved' if new < old else 'unchanged'},
        'digest_changed': prev['content_sha256'] != curr['content_sha256'],
        'has_regressions': bool(groups['regressed']), 'regressions': groups['regressed'],
        'newly_fixed': groups['newly_fixed'], 'still_failing': groups['still_failing'],
        'unchanged_gates': groups['unchanged'], 'gate_transitions': transitions, 'config_drift': drift})


# ---- Markdown ------------------------------------------------------------------------------------
def _md(text):
    """A text as Markdown that shows it literally."""
    return re.sub(r'([\\`*<>\[\]|])', r'\\\1', text)


def _code(value):
    """A JSON value, or a text as it is, as code that also fits into a table."""
    text = value if type(value) is str else json.dumps(value)
    return '`' + (text.replace('`', "'").replace('|', '\\|') or ' ') + '`'


def _table(titles, rows):
    return ['| ' + ' | '.join(titles) + ' |', '|' + ' --- |' * len(titles),
            *('| ' + ' | '.join(row) + ' |' for row in rows)]


def _names(values):
    return ', '.join(map(_code, values)) or '-'


def render_markdown(cert):
    """The acceptance certificate as Markdown."""
    _checked_certificate(cert)
    summary = cert['summary']
    lines = ['# Commissioning Acceptance Certificate', '', f"**Verdict: {_code(cert['verdict'])}**", '',
             *_table(('Field', 'Value'), (
                 ('Rig', _md(cert['rig_name'])), ('Suite', f"{cert['suite_name']} {cert['schema_version']}"),
                 ('Exit code', str(cert['exit_code'])),
                 ('Gates', ', '.join(f'{summary[status]} {status}' for status in STATUSES)),
                 ('SHA-256', _code(cert['content_sha256'])))), '', '## Gates', '',
             *_table(('#', 'Gate', 'Status', 'Blocked by'), (
                 (str(gate['order']), _code(gate['gate_id']), gate['status'], _names(gate['blocked_by']))
                 for gate in cert['gates'])), '', '## Findings']
    for gate in cert['gates']:
        lines += ['', f"### {gate['order']}. {_code(gate['gate_id'])}: {gate['status']}", '',
                  *_table(('Check', 'Status', 'Finding', 'Observed', 'Expected'), (
                      (_code(check['check_id']), check['status'], _md(check['message']), _code(check['observed']),
                       _code(check['expected'])) for check in gate['checks']))]
    lines += ['', '## Remediation checklist', '']
    lines += [f"- [ ] {_code(gate['gate_id'])}: {_md(fix)}" for gate in cert['gates'] for fix in gate['remediation']] \
        or ['Nothing to do.']
    return '\n'.join([*lines, '', f'_{SAFETY_NOTE}_'])


_DIFF_KEYS = {'schema_version', 'suite_name', 'rig_name', 'content_sha256', 'verdict_change', 'digest_changed',
              'has_regressions', 'regressions', 'newly_fixed', 'still_failing', 'unchanged_gates', 'gate_transitions',
              'config_drift'}


def render_diff_markdown(diff):
    """The result of diff_certificates as Markdown."""
    if type(diff) is not dict or set(diff) != _DIFF_KEYS:
        raise CommissioningError('diff: must be a result of diff_certificates', 'invalid_diff')
    change, rigs, digests = diff['verdict_change'], diff['rig_name'], diff['content_sha256']
    lines = ['# Commissioning Certificate Comparison', '',
             f"**Result: {'REGRESSIONS' if diff['has_regressions'] else 'NO REGRESSIONS'}**", '',
             *_table(('Field', 'Before', 'After'), (
                 ('Rig', _md(rigs['from']), _md(rigs['to'])),
                 (f"Verdict ({change['direction']})", _code(change['from']), _code(change['to'])),
                 ('SHA-256', _code(digests['from']), _code(digests['to'])))), '', '## Gates', '',
             *_table(('#', 'Gate', 'Before', 'After', 'Change'), (
                 (str(item['order']), _code(item['gate_id']), item['before'], item['after'], item['classification'])
                 for item in diff['gate_transitions'])), '',
             f"- Regressions: {_names(diff['regressions'])}", f"- Newly fixed: {_names(diff['newly_fixed'])}",
             f"- Still failing: {_names(diff['still_failing'])}", f"- Unchanged: {_names(diff['unchanged_gates'])}",
             '', '## Configuration drift', '']
    lines += _table(('Gate', 'Check', 'Before', 'After'), (
        (_code(item['gate_id']), _code(item['check_id']), _code(item['before']), _code(item['after']))
        for item in diff['config_drift'])) if diff['config_drift'] else ['No observed value differs.']
    return '\n'.join(lines)


# ---- presets -------------------------------------------------------------------------------------
_CLEAN = {
    'restart_policy': 'no', 'play_cap_minutes': 240, 'host_pin_present': True, 'host_pin_mode': '0600',
    'host_pin_owner_root': True,
    'dac_enumerated': True, 'dac_name': 'Example USB DAC', 'dac_channels': 8, 'required_outputs': 3,
    'sample_rate_hz': 48000, 'clock_locked': True, 'xrun_count': 0, 'clock_slip_count': 0,
    'config_syntax_valid': True, 'eq_filters': [
        {'channel': 'main_left', 'type': 'Peaking', 'freq_hz': 120.0, 'q': 2.0, 'gain_db': -3.0},
        {'channel': 'main_right', 'type': 'Peaking', 'freq_hz': 120.0, 'q': 2.0, 'gain_db': -2.5},
        {'channel': 'sub_1', 'type': 'Peaking', 'freq_hz': 45.0, 'q': 4.0, 'gain_db': -6.0}],
    'max_eq_gain_db': -2.5, 'routed_channels': ['main_left', 'main_right', 'sub_1'],
    'limiter_ceilings_dbfs': {'main_left': -1.0, 'main_right': -1.0, 'sub_1': -3.0},
    'biamp_enabled': False, 'ported_sub_enabled': True, 'ported_sub_fb_hz': 32.0, 'subsonic_hpf_hz': 24.0,
    'sub_delay_ms': 0.0, 'driver_delays_ms': {'main_left': 4.2, 'main_right': 4.2},
    'idle_noise_floor_dbfs': -92.0, 'dc_offset_mv': 1.2, 'zero_signal_verified': True, 'amps_muted_during_check': True,
    'identify_includes_tweeter': False, 'identify_level_dbfs': -30.0, 'channel_map_verified': True,
    'polarity_verified': True, 'polarity_inverted_channels': [],
    'sweep_level_dbfs': -18.0, 'mic_cal_loaded': True, 'mic_cal_sha256': '0123456789abcdef' * 4, 'snr_db': 42.0,
    'peak_dbfs': -9.0,
    'source_routing_healthy': True, 'active_audio_path_confirmed': True, 'rollback_snapshot_recorded': True,
    'backup_sources_degraded': False}
_BIAMP = {
    **_CLEAN, 'required_outputs': 4, 'eq_filters': [
        {'channel': 'woofer_left', 'type': 'Peaking', 'freq_hz': 95.0, 'q': 3.0, 'gain_db': -4.0},
        {'channel': 'woofer_right', 'type': 'Peaking', 'freq_hz': 95.0, 'q': 3.0, 'gain_db': -4.0}],
    'max_eq_gain_db': -4.0, 'routed_channels': ['woofer_left', 'tweeter_left', 'woofer_right', 'tweeter_right'],
    'limiter_ceilings_dbfs': {'woofer_left': -1.0, 'tweeter_left': -6.0, 'woofer_right': -1.0, 'tweeter_right': -6.0},
    'biamp_enabled': True, 'tweeter_hpf_hz': 2200.0, 'ported_sub_enabled': False, 'ported_sub_fb_hz': None,
    'subsonic_hpf_hz': None, 'sub_delay_ms': None, 'driver_delays_ms': {
        'woofer_left': 0.0, 'tweeter_left': 0.12, 'woofer_right': 0.0, 'tweeter_right': 0.12},
    'identify_includes_tweeter': True}
_BOOST = [{**item, 'gain_db': 3.0} if item['channel'] == 'sub_1' else item for item in _CLEAN['eq_filters']]


def _preset(name, description, base=None, **changes):
    return name, {'description': description, 'spec': {'rig_name': name, **(base or _CLEAN), **changes}}


PRESETS = dict([
    _preset('clean-2-1-rig', 'stereo mains and a ported subwoofer, everything in order'),
    _preset('biamp-4ch-rig', 'active 4-channel bi-amp with a tweeter high-pass at 2200 Hz', _BIAMP),
    _preset('fresh-install-warnings', 'works, but 44100 Hz is resampled, some idle noise and a low SNR',
            sample_rate_hz=44100, idle_noise_floor_dbfs=-65.0, snr_db=27.0),
    _preset('biamp-missing-tweeter-hpf', 'bi-amp with the tweeter high-pass at only 400 Hz', _BIAMP,
            tweeter_hpf_hz=400.0),
    _preset('excessive-sweep-level', 'measurement sweep at -6.0 dBFS', sweep_level_dbfs=-6.0),
    _preset('restart-always-policy', 'Restart=always and a play cap of 360 min', restart_policy='always',
            play_cap_minutes=360),
    _preset('excessive-identify-level', 'channel identify at -14.0 dBFS', identify_level_dbfs=-14.0),
    _preset('boost-eq-and-bad-limiter', 'EQ boost of 3 dB, limiter at 0.0 dBFS and a negative subwoofer delay',
            eq_filters=_BOOST, max_eq_gain_db=3.0, sub_delay_ms=-1.5,
            limiter_ceilings_dbfs=dict.fromkeys(_CLEAN['routed_channels'], 0.0)),
])


def list_presets():
    """Description and specification of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_spec(name):
    """The specification of a preset, as a copy."""
    if type(name) is not str or name not in PRESETS:
        raise CommissioningError(f"preset: must be one of {', '.join(PRESETS)}", 'unknown_preset')
    return copy.deepcopy(PRESETS[name]['spec'])


# ---- command line --------------------------------------------------------------------------------
def _check_nesting(text, name):
    """Limit the nesting before the recursive parser of the standard library sees the text."""
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in '[{':
            depth += 1
            if depth > MAX_DEPTH:
                raise CommissioningError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
        elif char in ']}':
            depth -= 1


def _unique(pairs):
    """An object without repeated keys, of which the parser would silently keep only the last."""
    result = dict(pairs)
    if len(result) < len(pairs):
        raise ValueError('a key is repeated in an object')
    return result


def _constant(text):
    raise ValueError(f'{text} is no JSON number')


def _load_json(path):
    """The JSON of a file, or of stdin for -."""
    name = 'stdin' if path == '-' else path
    try:
        if path == '-':
            data = sys.stdin.buffer.read(MAX_JSON_BYTES + 1) if sys.stdin else b''
        else:
            with open(path, 'rb') as file:
                data = file.read(MAX_JSON_BYTES + 1)
    except OSError as error:
        raise CommissioningError(f'{name}: cannot be read: {error.strerror or error}', 'unreadable') from None
    if len(data) > MAX_JSON_BYTES:
        raise CommissioningError(f'{name}: is larger than {MAX_JSON_BYTES} bytes', 'too_large')
    try:
        text = data.decode('utf-8')
        _check_nesting(text, name)
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_constant)
    except CommissioningError:
        raise
    except ValueError as error:             # also a UnicodeDecodeError and a JSONDecodeError
        raise CommissioningError(f'{name}: is no valid JSON: {error}', 'invalid_json') from None


def _certificate_text(cert):
    summary = cert['summary']
    lines = [f"Commissioning of {cert['rig_name']}: {cert['verdict']}",
             '  ' + ', '.join(f'{summary[status]} {status}' for status in STATUSES)]
    for gate in cert['gates']:
        lines.append(f"  {gate['order']}. {gate['gate_id']:<26} {gate['status']}")
        lines += [f"       [{check['status']}] {check['check_id']}: {check['message']}" for check in gate['checks']
                  if check['status'] in (WARN, FAIL)]
        if gate['blocked_by']:
            lines.append(f"       blocked by {', '.join(gate['blocked_by'])}")
    if cert['remediation_plan']:
        lines += ['Remediation:', *(f'  {number}. {fix}' for number, fix in enumerate(cert['remediation_plan'], 1))]
    return '\n'.join([*lines, f"SHA-256: {cert['content_sha256']}", SAFETY_NOTE])


def _diff_text(diff):
    change = diff['verdict_change']
    lines = ['Regressions found' if diff['has_regressions'] else 'No regressions',
             f"  Verdict: {change['from']} -> {change['to']} ({change['direction']})",
             f"  Digest: {'changed' if diff['digest_changed'] else 'unchanged'}"]
    lines += [f"  {item['order']}. {item['gate_id']:<26} {item['before']} -> {item['after']} ({item['classification']})"
              for item in diff['gate_transitions']]
    if diff['config_drift']:
        lines += ['Configuration drift:', *(
            f"  {item['gate_id']}.{item['check_id']}: {json.dumps(item['before'])} -> {json.dumps(item['after'])}"
            for item in diff['config_drift'])]
    return '\n'.join(lines)


def _presets_text(markdown):
    if markdown:
        return '\n'.join(['# Commissioning presets', '',
                          *(f"- {_code(name)}: {_md(item['description'])}" for name, item in PRESETS.items())])
    return '\n'.join(['Presets:', *(f"  {name:<28} {item['description']}" for name, item in PRESETS.items())])


def _discard(stream):
    """Send what is left in a stream that cannot be written to nowhere, also the flush of the interpreter at its end."""
    sink = os.open(os.devnull, os.O_WRONLY)
    os.dup2(sink, stream.fileno())
    os.close(sink)


def _emit(text):
    """Print a text. If the reader, like head, has stopped, that is no error, and the verdict still counts.

    Any other failure, like a full disk, is an error: the certificate is lost, and that must not look like a verdict.
    """
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    text = text.encode(encoding, 'backslashreplace').decode(encoding)
    try:
        print(text, flush=True)                     # does nothing if sys.stdout is None, as with a closed stdout
    except BrokenPipeError:
        _discard(sys.stdout)
    except OSError as error:
        _discard(sys.stdout)
        raise CommissioningError(f'stdout: cannot be written: {error.strerror or error}', 'unwritable') from None


def _fail(message):
    """Print one error line and return the exit status 2, which counts even if nobody can read the line."""
    if sys.stderr is not None:                      # print would take stdout instead
        try:
            print(f"error: {' '.join(message.split())}", file=sys.stderr, flush=True)
        except OSError:
            _discard(sys.stderr)
    return 2


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(_fail(message))

    def print_help(self, file=None):
        if file is not None:
            super().print_help(file)
            return
        try:
            _emit(self.format_help().rstrip('\n'))
        except CommissioningError as error:
            self.error(error.message)


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.commissioning_suite', allow_abbrev=False,
        description='Judge the commissioning evidence of a rig through seven gates and print the acceptance '
                    'certificate. Read-only.',
        epilog='Exit status: 0 certified, also with warnings, or no regressions; 1 blocked (with --all: any preset '
               'blocked) or regressions; 2 invalid values, wrong arguments or an output that '
               'cannot be written.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help=', '.join(PRESETS))
    which.add_argument('--all', action='store_true', help='evaluate every preset; some are blocked on purpose')
    which.add_argument('--input', metavar='PATH', help='evaluate a JSON specification; - reads stdin')
    which.add_argument('--diff', nargs=2, metavar=('PREV', 'CURR'),
                       help='compare two certificates, each a JSON file, - for stdin or the name of a preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    form = parser.add_mutually_exclusive_group()
    form.add_argument('--json', action='store_true', help='print JSON')
    form.add_argument('--emit-markdown', action='store_true', help='print Markdown')
    group = parser.add_argument_group('what-if values', 'They replace those of --preset, --all or --input.')
    for name, (kind, text) in OVERRIDES.items():
        group.add_argument('--' + name.replace('_', '-'), dest=name, type=kind,
                           metavar='NAME' if kind is str else 'N', help=text)
    return parser


def _run_all(overrides, options):
    certificates = [evaluate_commissioning(apply_overrides(preset_spec(name), overrides)) for name in PRESETS]
    code = max(item['exit_code'] for item in certificates)
    if options.json:
        return _json({'schema_version': SCHEMA_VERSION, 'suite_name': SUITE_NAME + '-set', 'exit_code': code,
                      'certificates': certificates}), code
    if options.emit_markdown:
        return '\n\n---\n\n'.join(map(render_markdown, certificates)), code
    lines = [*map(_certificate_text, certificates), '\n'.join(
        ['Summary:', *(f"  {item['rig_name']:<28} {item['verdict']}" for item in certificates)])]
    return '\n\n'.join(lines), code


def _run_diff(paths, options):
    if paths == ['-', '-']:
        raise CommissioningError('diff: only one certificate can be read from stdin')
    diff = diff_certificates(*(evaluate_commissioning(preset_spec(path)) if path in PRESETS else _load_json(path)
                               for path in paths))
    text = (_json if options.json else render_diff_markdown if options.emit_markdown else _diff_text)(diff)
    return text, int(diff['has_regressions'])


def _run(options, overrides):
    """The text to print and the exit status."""
    if options.list_presets:
        return _json(list_presets()) if options.json else _presets_text(options.emit_markdown), 0
    if options.diff:
        return _run_diff(options.diff, options)
    if options.all:
        return _run_all(overrides, options)
    spec = preset_spec(options.preset) if options.preset is not None else _load_json(options.input)
    cert = evaluate_commissioning(apply_overrides(spec, overrides))
    render = _json if options.json else render_markdown if options.emit_markdown else _certificate_text
    return render(cert), cert['exit_code']


def main(argv=None):
    """Print a certificate or a comparison. 0 is certified or no regression, 1 blocked or regressed, 2 invalid."""
    parser = _parser()
    options = parser.parse_args(argv)
    overrides = {name: getattr(options, name) for name in OVERRIDES if getattr(options, name) is not None}
    if overrides and (options.diff or options.list_presets):
        parser.error('what-if values need --preset, --all or --input')
    try:
        text, code = _run(options, overrides)
        _emit(text)
        return code
    except CommissioningError as error:
        if options.json:
            with contextlib.suppress(CommissioningError):       # the first error is the one to report
                _emit(_json(error_payload(error)))
        return _fail(error.message)


if __name__ == '__main__':
    sys.exit(main())
