#!/usr/bin/env python3
"""Verify the order for switching a garage rig on and off: thumps, starting currents and what an outage does.

Read-only and standard library only: nothing uses the network, switches a plug or a relay, opens a sound device, plays
sound, writes a file or applies a setting. It judges stated times and values and measures nothing.

  python3 examples/amp-sequencing/verify_power_sequence.py
  python3 examples/amp-sequencing/verify_power_sequence.py --list-presets
  python3 examples/amp-sequencing/verify_power_sequence.py --all
  python3 examples/amp-sequencing/verify_power_sequence.py --preset short-dac-settle --dac-settle-s 5
  python3 examples/amp-sequencing/verify_power_sequence.py --preset dual-class-ab-subs-15a-simultaneous --stagger-s 2.5
  python3 examples/amp-sequencing/verify_power_sequence.py --restore-policy on --host-ready-trigger no --json
  python3 examples/amp-sequencing/verify_power_sequence.py --power-on sub:20 --power-off usb_dac:1 --circuit eu_16a_230v

From other modules of Garage Audio:
  * power_grounding_advisor: the circuits, the draw, power factor and inrush multiplier of typical loads, the running
    and starting current of each load, the verdict on the running load (breaker rating and the 80 % rule), and the
    limits for the starting current: above 3 times the breaker rating warns, above 5 times fails;
  * audio_device: the range of the limiter ceiling (-12.0 to -0.1 dBFS);
  * source_routing: the 4-hour play cap (1 to 240 min).

DERIVED here, because no module has it. The times are rules of thumb and not values of a standard:
  * roles: host_dsp, usb_dac and preamp_mixer are upstream; active_sub, main_amp and tweeter_amp are amplifiers. They go
    on in this order and off in the reverse. other_load is anything else on the circuit, such as a workshop machine.
    power_grounding_advisor puts subwoofers after the other amplifiers; for a thump only "amplifiers last" matters;
  * ready = the time of power-on plus the time that the device needs to start (for the host: until CamillaDSP runs);
  * an amplifier that goes on before every upstream device is ready fails, and so does an upstream device that goes off
    while an amplifier is on. A wrong order among the upstream devices, or among the amplifiers, only warns, and so does
    an other_load that switches while an amplifier is on;
  * settling = first amplifier on (or unmuted) - last upstream device ready: 3 s or more passes, 1 s up to 3 s warns,
    less than 1 s fails;
  * discharge = first upstream device off - last amplifier off: 2 s or more passes, less warns, and below 0 fails;
  * loads that go on less than 1.5 s apart start together. Their current is the sum of their starting currents and of
    the running current of what is already on. The limits of 3 and 5 times are where a type B breaker trips at once.
    Many breakers, such as North American ones, stand more for a moment, so this is on the careful side. Real inrush
    also depends on the wire and on the moment of switching. 2 to 3 s between two amplifiers is the recommended step;
  * after an outage: restore policy off passes and last warns, because nobody knows the state. on fails, because the
    amplifiers come back while the host still boots, unless a 12 V trigger holds them until the host is ready. That only
    warns, because everything then depends on this trigger. For on and last, all that returns at the same moment is also
    judged by the limits for the starting current. A plain mechanical switch that stays closed behaves like on;
  * a missing boot mute or soft ramp warns: the order of switching is then the only protection from a thump;
  * the worst finding decides the status, and with --all the worst preset.

Times are in seconds. Those for power-on count from the start of switching on, those for power-off from the start of
switching off. An option replaces that one value of the preset, or of the default preset. --stagger-s, --dac-settle-s
and --amp-discharge-s move the events, in this order and after --power-on, --power-off and --host-boot-s: the first
spreads the amplifiers from the first one on, the second moves all amplifiers together, and the third moves the
power-off of all upstream devices together. The report says what was moved.

The values of the presets are ILLUSTRATIVE and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. As in verify_source_chain.py, a limiter outside its range and a play cap over 240 min are
invalid input and not a FAIL.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import power_grounding_advisor as power  # noqa: E402
from garage_audio.audio_device import LIMITER_DB  # noqa: E402
from garage_audio.source_routing import PLAY_MINUTES  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
SEVERITIES = ('PASS', 'WARN', 'FAIL')
CHECKS = {'power_up_order': 'Power-up order', 'power_down_order': 'Power-down order',
          'settle_discharge': 'Settling and discharge delays', 'inrush_stagger': 'Starting current and staggering',
          'post_outage': 'After a power outage', 'dsp_safety': 'Limiter, play cap and boot mute'}
ILLUSTRATIVE_NOTE = 'The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.'
SAFETY_NOTE = ('Read-only: nothing was switched or changed. These are planning figures, not an electrical inspection. '
               'Turn the volume down before you try a new order, never lift a safety earth, never fit a larger '
               'breaker, and leave mains wiring to an electrician.')

# Role: category in power_grounding_advisor, in the order for switching on.
UPSTREAM = {'host_dsp': 'audio_source', 'usb_dac': 'dac_dsp', 'preamp_mixer': 'dac_dsp'}
AMPLIFIERS = {'active_sub': 'subwoofer', 'main_amp': 'power_amp', 'tweeter_amp': 'power_amp'}
OTHER = 'other_load'                                # its category is that of its load
ROLES = (*UPSTREAM, *AMPLIFIERS, OTHER)

# A value exactly on a limit is on the better side.
SETTLE_S = (1.0, 3.0)                               # (fails below, warns below)
DISCHARGE_S = 2.0                                   # warns below; fails below 0
SIMULTANEOUS_S = 1.5
STAGGER_S = (2.0, 3.0)
# The recommended sequence keeps some margin above the limits.
PLAN_STEP_S, PLAN_STAGGER_S, PLAN_MARGIN_S = 2.0, 3.0, 5.0

RESTORE_POLICIES = ('off', 'last', 'on')
MAX_DEVICES = 16
DEVICE_FIELDS = ('name', 'role', 'load', 'watts', 'inrush_multiplier', 'power_factor', 'quantity', 'power_on',
                 'ready_after_s', 'power_off')


def _device(name, role, power_on, power_off, load=None, ready_after_s=0.0, watts=None, quantity=1):
    """One device with the values of a load preset of power_grounding_advisor, or with the defaults of its category."""
    if load is None:
        inrush, factor = power.CATEGORY_DEFAULTS[{**UPSTREAM, **AMPLIFIERS}[role]][:2]
    else:
        typical = power.LOAD_PRESETS[load]
        inrush, factor = typical['inrush_multiplier'], typical['power_factor']
        watts = typical['continuous_watts'] if watts is None else watts
    return {'name': name, 'role': role, 'load': load, 'watts': float(watts), 'inrush_multiplier': inrush,
            'power_factor': factor, 'quantity': quantity, 'power_on': float(power_on),
            'ready_after_s': float(ready_after_s), 'power_off': None if power_off is None else float(power_off)}


def _upstream(mixer_off=14, dac_off=16, host_off=20, mixer=True):
    """The host needs 30 s to start, so everything upstream is ready after 30 s."""
    devices = [_device('host', 'host_dsp', 0, host_off, 'mini_pc_streamer', 30),
               _device('usb_dac', 'usb_dac', 2, dac_off, 'usb_dac_interface', 2)]
    return devices + ([_device('mixer', 'preamp_mixer', 4, mixer_off, watts=15, ready_after_s=1)] if mixer else [])


def _sub(on, off, name='sub'):
    return _device(name, 'active_sub', on, off, 'powered_sub_12in')


def _main(on, off, name='main', load='class_ab_stereo_amp'):
    return _device(name, 'main_amp', on, off, load)


def _tweeter(on, off):
    return _device('tweeter', 'tweeter_amp', on, off, 'class_d_stereo_amp')


def _preset(description, devices, circuit=power.DEFAULT_CIRCUIT, **values):
    limits = {name: power.CIRCUIT_PRESETS[circuit][name] for name in ('voltage_v', 'breaker_amps')}
    return {'description': description, 'inputs': {
        **limits, 'restore_policy': 'off', 'host_ready_trigger': False, 'limiter_dbfs': -1.0, 'play_cap_min': 240,
        'boot_mute': True, **values, 'devices': devices}}


DEFAULT_PRESET = 'single-strip-hand-sequenced'
# ILLUSTRATIVE values, not measurements.
PRESETS = {
    'single-strip-hand-sequenced': _preset(
        'Everything on one strip and switched by hand. The amplifiers have soft power buttons and stay off after an '
        'outage.', [*_upstream(), _sub(40, 3), _main(43, 0)]),
    'sequenced-rack-pdu': _preset(
        'A rack sequencer on a 20 A circuit switches a tri-amped rig in steps of 3 s and stays off after an outage.',
        [*_upstream(), _sub(36, 4), _main(39, 2), _tweeter(42, 0)], 'us_20a_120v'),
    '12v-trigger-relay-chain': _preset(
        'The host raises a 12 V trigger when CamillaDSP runs, and delay relays switch on class-D amplifiers one by '
        'one. Europe, 16 A at 230 V.',
        [*_upstream(), _sub(35, 5), _main(37.5, 2.5, load='class_d_stereo_amp'), _tweeter(40, 0)], 'eu_16a_230v',
        host_ready_trigger=True),
    'smart-plug-automation-host-ready': _preset(
        'Smart plugs that restore to on, but the amplifiers wait for a trigger of the host. The recovery depends on '
        'this trigger alone.',
        [*_upstream(mixer=False), _sub(35, 3), _main(38, 0)], restore_policy='on', host_ready_trigger=True),
    'manual-early-dac-off-thump': _preset(
        'Switched off by hand in the wrong order: the DAC goes off while the amplifiers still play its thump.',
        [*_upstream(mixer_off=12, dac_off=1), _sub(40, 8), _main(43, 5)]),
    'amp-before-dac-ready': _preset(
        'The amplifiers go on after 10 s, when the host still boots and the DAC has no stable clock.',
        [*_upstream(), _sub(10, 3), _main(13, 0)]),
    'short-dac-settle': _preset(
        'The right order, but the first amplifier goes on only 2 s after the host is ready.',
        [*_upstream(), _sub(32, 3), _main(35, 0)]),
    'dual-class-ab-subs-15a-simultaneous': _preset(
        'Two class-AB amplifiers and two powered subwoofers go on at the same moment on one 15 A circuit.',
        [*_upstream(), _sub(40, 0, 'sub_left'), _sub(40, 0, 'sub_right'), _main(40, 0, 'main_low'),
         _main(40, 0, 'main_high')]),
    'post-outage-restore-on-smart-plugs': _preset(
        'A staggered start on normal days, but the smart plugs restore to on: after an outage everything returns at '
        'once, while the host boots.',
        [*_upstream(), _sub(36, 6, 'sub_left'), _sub(39, 4, 'sub_right'), _main(42, 2, 'main_low'),
         _main(45, 0, 'main_high')], restore_policy='on'),
    'no-boot-mute-policy': _preset(
        'The right order, but CamillaDSP starts at full level without a mute or a ramp.',
        [*_upstream(), _sub(40, 3), _main(43, 0)], boot_mute=False),
}
BASE = PRESETS[DEFAULT_PRESET]['inputs']

_TIME = (0.0, 3600.0, 's')
WHOLE = {'play_cap_min': (*PLAY_MINUTES, 'min')}
NUMBERS = {'voltage_v': (*power.VOLTAGE_V, 'V'), 'breaker_amps': (*power.BREAKER_AMPS, 'A'),
           'limiter_dbfs': (*LIMITER_DB, 'dBFS')}
# Options that move events. They are not inputs of their own.
MOVES = {'stagger_s': (0.0, 60.0, 's'), 'dac_settle_s': (0.0, 600.0, 's'), 'amp_discharge_s': (0.0, 600.0, 's')}
DEVICE_NUMBERS = {'watts': (*power.LOAD_WATTS, 'W'), 'inrush_multiplier': (*power.INRUSH_MULTIPLIER, ''),
                  'power_factor': (*power.POWER_FACTOR, ''), 'power_on': _TIME, 'ready_after_s': _TIME,
                  'power_off': _TIME}
PER_DEVICE = ('power_on', 'power_off', 'watts', 'inrush_multiplier')    # options with NAME:VALUE
FLAGS = ('host_ready_trigger', 'boot_mute')


class PowerSequenceError(ValueError):
    """An invalid input. ``field`` is the name in the inputs or in the overrides."""

    def __init__(self, field, message):
        super().__init__(f'{field}: {message}')
        self.field, self.message = field, message


# ---- inputs --------------------------------------------------------------------------------------
def _tidy(value):
    return round(value, 6) + 0.0                    # no -0.0, and 5.6 - 4.1 is 1.5


def _check_number(field, value, limits, whole=False, of=''):
    low, high, unit = limits
    if type(value) not in ((int,) if whole else (int, float)) or not low <= value <= high:      # also refuses NaN
        raise PowerSequenceError(field, f"{of}must be a {'whole' if whole else 'finite'} number from {low:.10g} to "
                                        f'{high:.10g} {unit}'.rstrip())


def _check_device(device, seen):
    if type(device) is not dict or set(device) != set(DEVICE_FIELDS):
        raise PowerSequenceError('devices', 'each one must have exactly the fields ' + ', '.join(DEVICE_FIELDS))
    name, role, load = device['name'], device['role'], device['load']
    if type(name) is not str or not re.fullmatch(r'[a-z][a-z0-9_]{0,23}', name):
        raise PowerSequenceError('devices', 'a name has 1 to 24 lower-case letters, digits or _, first a letter')
    if name in seen:
        raise PowerSequenceError('devices', f'{name} is there twice')
    if type(role) is not str or role not in ROLES:
        raise PowerSequenceError('devices', f'{name}: role must be one of ' + ', '.join(ROLES))
    if not (load is None and role != OTHER) and (type(load) is not str or load not in power.LOAD_PRESETS):
        raise PowerSequenceError('devices', f'{name}: load must be one of ' + ', '.join(power.LOAD_PRESETS))
    if type(device['quantity']) is not int or not 1 <= device['quantity'] <= power.MAX_QUANTITY:
        raise PowerSequenceError('devices', f'{name}: quantity must be a whole number from 1 to {power.MAX_QUANTITY}')
    for field, limits in DEVICE_NUMBERS.items():
        if not (field == 'power_off' and role == OTHER and device[field] is None):              # it may stay on
            _check_number(field, device[field], limits, of=f'{name} ')


def validate(inputs):
    """Raises a PowerSequenceError unless ``inputs`` has exactly the fields of BASE with valid values."""
    if type(inputs) is not dict or set(inputs) != set(BASE):
        raise PowerSequenceError('inputs', 'must have exactly the fields ' + ', '.join(BASE))
    for field, limits in NUMBERS.items():
        _check_number(field, inputs[field], limits)
    for field, limits in WHOLE.items():
        _check_number(field, inputs[field], limits, whole=True)
    for field in FLAGS:
        if type(inputs[field]) is not bool:
            raise PowerSequenceError(field, 'must be true or false')
    if type(inputs['restore_policy']) is not str or inputs['restore_policy'] not in RESTORE_POLICIES:
        raise PowerSequenceError('restore_policy', 'must be one of ' + ', '.join(RESTORE_POLICIES))
    devices, seen = inputs['devices'], set()
    if type(devices) is not list or len(devices) > MAX_DEVICES:
        raise PowerSequenceError('devices', f'must be a list of at most {MAX_DEVICES} devices')
    for device in devices:
        _check_device(device, seen)
        seen.add(device['name'])
    roles = {device['role'] for device in devices}
    if not {'host_dsp', 'usb_dac'} <= roles or not roles & set(AMPLIFIERS):
        raise PowerSequenceError('devices', 'needs a host_dsp, a usb_dac and at least one amplifier')


def _rank(device):
    return ROLES.index(device['role'])


def _of(devices, roles):
    return [device for device in devices if device['role'] in roles]


def _ready(device):
    return _tidy(device['power_on'] + device['ready_after_s'])


def _delays(devices):
    """The two delays that decide about a thump, and the times that they come from."""
    upstream, amps = _of(devices, UPSTREAM), _of(devices, AMPLIFIERS)
    last_ready, first_on = max(upstream, key=_ready), min(amps, key=lambda device: device['power_on'])
    last_off = max(amps, key=lambda device: device['power_off'])
    first_off = min(upstream, key=lambda device: device['power_off'])
    times = sorted(device['power_on'] for device in amps)
    return {'upstream_ready_s': _ready(last_ready), 'last_ready_device': last_ready['name'],
            'first_amp_on_s': first_on['power_on'], 'first_amp_on_device': first_on['name'],
            'dac_settle_s': _tidy(first_on['power_on'] - _ready(last_ready)),
            'last_amp_off_s': last_off['power_off'], 'last_amp_off_device': last_off['name'],
            'first_upstream_off_s': first_off['power_off'], 'first_upstream_off_device': first_off['name'],
            'amp_discharge_s': _tidy(first_off['power_off'] - last_off['power_off']),
            'smallest_amp_step_s': min((_tidy(late - early) for early, late in zip(times, times[1:])), default=None)}


def _move(devices, field, shift):
    for device in devices:
        device[field] = _tidy(device[field] + shift)


def merge(preset, overrides):
    """(inputs, notes on the events that were moved). The preset itself is not changed."""
    inputs, notes = json.loads(json.dumps(PRESETS[preset]['inputs'])), []
    devices = inputs['devices']
    by_name = {device['name']: device for device in devices}
    if 'circuit' in overrides:
        if overrides['circuit'] not in power.CIRCUIT_PRESETS:
            raise PowerSequenceError('circuit', 'must be one of ' + ', '.join(power.CIRCUIT_PRESETS))
        circuit = power.CIRCUIT_PRESETS[overrides['circuit']]
        inputs.update({name: circuit[name] for name in ('voltage_v', 'breaker_amps')})
    inputs.update({name: value for name, value in overrides.items() if name in BASE})
    for field in PER_DEVICE:
        for name, value in overrides.get(field, {}).items():
            if name not in by_name:
                raise PowerSequenceError(field, f'unknown device {name[:24]!r}; this preset has ' + ', '.join(by_name))
            by_name[name][field] = value
    if 'host_boot_s' in overrides:
        _check_number('host_boot_s', overrides['host_boot_s'], _TIME)
        for device in _of(devices, ('host_dsp',)):
            device['ready_after_s'] = overrides['host_boot_s']
    validate(inputs)                                # the moves below need valid times
    for field, limits in MOVES.items():
        if field in overrides:
            _check_number(field, overrides[field], limits)
    upstream, amps = _of(devices, UPSTREAM), sorted(_of(devices, AMPLIFIERS), key=_rank)
    if 'stagger_s' in overrides:
        first = min(device['power_on'] for device in amps)
        for step, device in enumerate(amps):
            device['power_on'] = _tidy(first + step * overrides['stagger_s'])
        notes.append('--stagger-s switches the amplifiers on at ' + ', '.join(
            f"{device['power_on']:g} s ({device['name']})" for device in amps) + '.')
    if 'dac_settle_s' in overrides:
        shift = _tidy(overrides['dac_settle_s'] - _delays(devices)['dac_settle_s'])
        _move(amps, 'power_on', shift)
        notes.append(f'--dac-settle-s moves the power-on of every amplifier by {shift:+g} s.')
    if 'amp_discharge_s' in overrides:
        shift = _tidy(overrides['amp_discharge_s'] - _delays(devices)['amp_discharge_s'])
        _move(upstream, 'power_off', shift)
        notes.append(f'--amp-discharge-s moves the power-off of every upstream device by {shift:+g} s.')
    return inputs, notes


# ---- currents ------------------------------------------------------------------------------------
def circuit_budget(inputs):
    """The report of power_grounding_advisor. Its loads are in the order of the devices."""
    return power.evaluate_circuit_budget(
        [{'name': device['name'],
          'category': power.LOAD_PRESETS[device['load']]['category'] if device['role'] == OTHER
          else {**UPSTREAM, **AMPLIFIERS}[device['role']],
          'continuous_watts': device['watts'], 'inrush_multiplier': device['inrush_multiplier'],
          'power_factor': device['power_factor'], 'quantity': device['quantity']} for device in inputs['devices']],
        voltage_v=inputs['voltage_v'], breaker_amps=inputs['breaker_amps'])


def _currents(budget):
    """{name: (running, starting)} in A for all units of a device."""
    return {load['name']: tuple(load['quantity'] * load[name] for name in ('running_amps', 'start_amps'))
            for load in budget['loads']}


def start_severity(multiple):
    """The verdict on a starting current in multiples of the breaker rating, as power_grounding_advisor has it."""
    warn, fail = (limit * (1 + power.TOLERANCE) for limit in power.START_MULTIPLE)
    return 'FAIL' if multiple > fail else 'WARN' if multiple > warn else 'PASS'


def _start(starting, running, currents, breaker):
    """The current when ``starting`` go on together while ``running`` are on."""
    begin, already = sum(currents[name][1] for name in starting), sum(currents[name][0] for name in running)
    multiple = (begin + already) / breaker
    return {'starting_amps': _tidy(begin), 'already_running_amps': _tidy(already), 'total_amps': _tidy(begin + already),
            'breaker_multiple': _tidy(multiple), 'status': start_severity(multiple)}


def inrush_groups(devices, currents, breaker):
    """Every set of devices that go on less than SIMULTANEOUS_S apart, without those that are part of another set."""
    groups, ordered = [], sorted(devices, key=lambda device: (device['power_on'], _rank(device)))
    for begin in sorted({device['power_on'] for device in devices}):
        names = [device['name'] for device in ordered if 0 <= _tidy(device['power_on'] - begin) < SIMULTANEOUS_S]
        if any(set(names) <= set(group['devices']) for group in groups):
            continue
        running = [device['name'] for device in ordered if device['power_on'] < begin]
        groups.append({'at_s': begin, 'devices': names, **_start(names, running, currents, breaker)})
    return groups


# ---- the checks ----------------------------------------------------------------------------------
class _Findings:
    def __init__(self):
        self.items = []

    def add(self, severity, code, message, remedy=None):
        self.items.append({'severity': severity, 'code': code, 'message': message, 'remedy': remedy})


def _names(devices):
    return ', '.join(device['name'] for device in devices)


def _wrong_pairs(devices, field, sign):
    """The pairs of devices whose times contradict their roles. ``sign`` is 1 for power-on and -1 for power-off."""
    return [(first, second) for first in devices for second in devices
            if _rank(first) < _rank(second) and sign * first[field] > sign * second[field]]


def check_power_up(devices):
    found, upstream, amps = _Findings(), _of(devices, UPSTREAM), _of(devices, AMPLIFIERS)
    ready = max(map(_ready, upstream))
    for amp in sorted(amps, key=lambda device: device['power_on']):
        missing = [device for device in upstream if _ready(device) > amp['power_on']]
        if missing:
            found.add('FAIL', 'AMP_ON_BEFORE_UPSTREAM_READY', f"{amp['name']} goes on at {amp['power_on']:g} s, but "
                      + ', '.join(f"{device['name']} is only ready at {_ready(device):g} s" for device in missing)
                      + '. Its thump goes to the loudspeakers.',
                      f'Switch on every amplifier at {_tidy(ready + SETTLE_S[1]):g} s or later.')
    for group in (upstream, amps):
        for first, second in _wrong_pairs(group, 'power_on', 1):
            found.add('WARN', 'POWER_UP_ORDER', f"{second['name']} ({second['role']}) goes on before {first['name']} "
                      f"({first['role']}).", 'Switch on in the order ' + ', '.join(ROLES[:-1]) + '.')
    late = [device for device in _of(devices, (OTHER,))
            if device['power_on'] > min(amp['power_on'] for amp in amps)]
    if late:
        found.add('WARN', 'OTHER_LOAD_ON_AFTER_AMP', f'{_names(late)} goes on while an amplifier is on, which passes '
                  'the switching noise to the loudspeakers.', 'Switch on workshop loads before the amplifiers.')
    if not found.items:
        found.add('PASS', 'POWER_UP_ORDER_OK', 'Every upstream device is ready before the first amplifier goes on.')
    return found.items


def check_power_down(devices):
    found, upstream, amps = _Findings(), _of(devices, UPSTREAM), _of(devices, AMPLIFIERS)
    last = max(amp['power_off'] for amp in amps)
    for device in sorted(upstream, key=lambda device: device['power_off']):
        still_on = [amp for amp in amps if amp['power_off'] > device['power_off']]
        if still_on:
            found.add('FAIL', 'UPSTREAM_OFF_WHILE_AMP_ON', f"{device['name']} goes off at {device['power_off']:g} s "
                      f"while {_names(still_on)} {'is' if len(still_on) == 1 else 'are'} still on. "
                      'Its thump goes to the loudspeakers.',
                      f'Switch off every amplifier first, then wait {DISCHARGE_S:g} s or more.')
    for group in (upstream, amps):
        for first, second in _wrong_pairs(group, 'power_off', -1):
            found.add('WARN', 'POWER_DOWN_ORDER', f"{first['name']} ({first['role']}) goes off before {second['name']} "
                      f"({second['role']}).", 'Switch off in the order ' + ', '.join(ROLES[-2::-1]) + '.')
    early = [device for device in _of(devices, (OTHER,))
             if device['power_off'] is not None and device['power_off'] < last]
    if early:
        found.add('WARN', 'OTHER_LOAD_OFF_BEFORE_AMP', f'{_names(early)} goes off while an amplifier is on, which '
                  'passes the switching noise to the loudspeakers.', 'Switch off workshop loads after the amplifiers.')
    if not found.items:
        found.add('PASS', 'POWER_DOWN_ORDER_OK', 'Every amplifier is off before the first upstream device goes off.')
    return found.items


def check_delays(delays):
    found, (fail, warn) = _Findings(), SETTLE_S
    settle, discharge = delays['dac_settle_s'], delays['amp_discharge_s']
    text = f"{delays['first_amp_on_device']} goes on {abs(settle):g} s {'after' if settle >= 0 else 'before'} " \
           f"{delays['last_ready_device']} is ready"
    remedy = f'Leave {warn:g} s or more between the last upstream device that gets ready and the first amplifier.'
    if settle < fail:
        found.add('FAIL', 'SETTLE_TOO_SHORT', f'{text}; less than {fail:g} s is no time to settle.', remedy)
    elif settle < warn:
        found.add('WARN', 'SETTLE_SHORT', f'{text}; {warn:g} s or more is safe for slow outputs.', remedy)
    else:
        found.add('PASS', 'SETTLE_OK', f'{text}.')
    text = f"{delays['first_upstream_off_device']} goes off {abs(discharge):g} s " \
           f"{'after' if discharge >= 0 else 'before'} {delays['last_amp_off_device']}"
    remedy = f'Leave {DISCHARGE_S:g} s or more between the last amplifier and the first upstream device that goes off.'
    if discharge < 0:
        found.add('FAIL', 'DISCHARGE_NEGATIVE', f'{text}, so the amplifier is still on.', remedy)
    elif discharge < DISCHARGE_S:
        found.add('WARN', 'DISCHARGE_SHORT', f'{text}; its supply may still hold the output relay closed.', remedy)
    else:
        found.add('PASS', 'DISCHARGE_OK', f'{text}.')
    return found.items


def _start_text(start, breaker):
    return f"about {start['total_amps']:.1f} A, {start['breaker_multiple']:.1f} times the {breaker:g} A of the breaker"


def _stagger_advice():
    return f'Switch the amplifiers on one by one, {STAGGER_S[0]:g} to {STAGGER_S[1]:g} s apart, with a sequencer or ' \
           'delay relays.'


_RISK = {'WARN': 'The breaker may trip.', 'FAIL': 'The breaker is likely to trip.'}


def check_inrush(devices, groups, budget, breaker):
    found, amps = _Findings(), {device['name'] for device in _of(devices, AMPLIFIERS)}
    for group in groups:
        if group['status'] != 'PASS':
            several = len(group['devices']) > 1
            found.add(group['status'], 'INRUSH_BREAKER_RISK', f"At {group['at_s']:g} s {', '.join(group['devices'])} "
                      f"start{'' if several else 's'}{' together' if several else ''}: {_start_text(group, breaker)}. "
                      f"{_RISK[group['status']]}", _stagger_advice() if several else
                      f"Start {group['devices'][0]} on its own circuit, or with a soft starter.")
    if not found.items:
        worst_group = max(groups, key=lambda group: group['breaker_multiple'])
        found.add('PASS', 'INRUSH_OK', f"The worst start is at {worst_group['at_s']:g} s with "
                  f'{_start_text(worst_group, breaker)}.')
    joined = [group for group in groups if len(amps & set(group['devices'])) > 1]
    if joined and all(group['status'] == 'PASS' for group in joined):
        found.add('PASS', 'AMPS_TOGETHER_WITHIN_LIMIT', f'Amplifiers start less than {SIMULTANEOUS_S:g} s apart. The '
                  f'breaker takes it, but {STAGGER_S[0]:g} to {STAGGER_S[1]:g} s between them is better.')
    # The verdict on the running load is that of the advisor.
    for check in budget['checks']:
        if check['name'] in ('breaker_capacity', 'continuous_load'):
            passed = check['status'] == 'pass'
            found.add(check['status'].upper(), {'breaker_capacity': 'RUNNING_LOAD', 'continuous_load': 'LASTING_LOAD'}[
                check['name']] + ('_OK' if passed else '_TOO_HIGH'), check['message'],
                None if passed else 'Move loads to another branch circuit. Never fit a larger breaker.')
    return found.items


def outage(inputs, currents):
    """What returns at the moment when the mains come back."""
    policy, gated, devices = inputs['restore_policy'], inputs['host_ready_trigger'], inputs['devices']
    returns = [] if policy == 'off' else [device['name'] for device in devices
                                          if not (gated and device['role'] in AMPLIFIERS)]
    everything = _start([device['name'] for device in devices], [], currents, inputs['breaker_amps'])
    return {'restore_policy': policy, 'host_ready_trigger': gated, 'returns_at_once': returns,
            'amps_return_with_host': bool(returns) and not gated,
            **_start(returns, [], currents, inputs['breaker_amps']),
            'everything_at_once_amps': everything['total_amps'],
            'everything_at_once_multiple': everything['breaker_multiple']}


def check_outage(result, breaker):
    found, policy, gated = _Findings(), result['restore_policy'], result['host_ready_trigger']
    if policy == 'off':
        found.add('PASS', 'RESTORE_OFF', 'Everything stays off after an outage until somebody starts the sequence.')
    elif policy == 'last':
        held = ' The trigger holds the amplifiers until the host is ready.' if gated else \
            ' Amplifiers that were on return while the host still boots.'
        found.add('WARN', 'RESTORE_LAST_STATE_UNKNOWN', 'The plugs return to their last state, which nobody knows '
                  f'after an outage.{held}', 'Set the power-loss state of every amplifier plug to off.')
    elif gated:
        found.add('WARN', 'RESTORE_ON_BEHIND_TRIGGER', 'The plugs return to on, and only the 12 V trigger holds the '
                  'amplifiers until the host is ready.', 'Set the amplifier plugs to off as well, and test the trigger '
                  'by pulling the plug of the host.')
    else:
        found.add('FAIL', 'RESTORE_ON_AMPS_WITH_HOST', 'The amplifiers return at the same moment as the host, which '
                  'still boots. Every click of its start goes to the loudspeakers.',
                  'Set the power-loss state of every amplifier plug to off, or hold the amplifiers with a 12 V trigger '
                  'that the host raises when it is ready.')
    if policy != 'off':
        severity = result['status']
        found.add(severity, 'OUTAGE_INRUSH_OK' if severity == 'PASS' else 'OUTAGE_INRUSH_BREAKER_RISK',
                  f"{', '.join(result['returns_at_once'])} can return at once: {_start_text(result, breaker)}."
                  + (f' {_RISK[severity]}' if severity != 'PASS' else ''),
                  None if severity == 'PASS' else 'Let the plugs stay off, and start with the sequence.')
    return found.items


def check_dsp_safety(inputs):
    found = _Findings()
    found.add('PASS', 'LIMITER_AND_PLAY_CAP_OK', f"The limiter ceiling of {inputs['limiter_dbfs']:g} dBFS is within "
              f"{LIMITER_DB[0]:g} to {LIMITER_DB[1]:g} dBFS, and {inputs['play_cap_min']} min is within the play cap "
              f'of {PLAY_MINUTES[1]} min.')
    if inputs['boot_mute']:
        found.add('PASS', 'BOOT_MUTE_OK', 'The DSP starts muted or with a soft ramp.')
    else:
        found.add('WARN', 'BOOT_MUTE_MISSING', 'The DSP starts at full level. The order of switching is the only '
                  'protection from a thump or a loud start.', 'Start CamillaDSP muted, and raise the volume with a '
                  'ramp when it runs.')
    return found.items


# ---- result --------------------------------------------------------------------------------------
def worst(statuses):
    return max(statuses, key=SEVERITIES.index, default='PASS')


def recommended_devices(devices):
    """The same devices with safe times: the order of the roles, with a margin above every limit."""
    plan = json.loads(json.dumps(devices))
    others, upstream, amps = (sorted(_of(plan, roles), key=_rank) for roles in ((OTHER,), UPSTREAM, AMPLIFIERS))
    clock = 0.0
    for device in (*others, *upstream):
        device['power_on'] = clock
        clock += PLAN_STEP_S
    clock = max(map(_ready, upstream)) + PLAN_MARGIN_S
    clock = max(clock, upstream[-1]['power_on'] + PLAN_MARGIN_S)
    for device in amps:
        device['power_on'] = _tidy(clock)
        clock += PLAN_STAGGER_S
    clock = 0.0
    for group in (amps, upstream, others):
        for device in reversed(group):
            if device['power_off'] is not None:     # what stays on stays on
                device['power_off'] = clock
                clock += PLAN_STEP_S
        clock += PLAN_MARGIN_S - PLAN_STEP_S if group is amps else 0
    return plan


def _on_order(devices):
    return sorted(devices, key=lambda device: (device['power_on'], _rank(device)))


def _off_order(devices):
    return sorted((device for device in devices if device['power_off'] is not None),
                  key=lambda device: (device['power_off'], -_rank(device)))


def _events(devices, currents):
    return {'power_on': [{'at_s': device['power_on'], 'device': device['name'], 'role': device['role'],
                          'ready_at_s': _ready(device), 'running_amps': _tidy(currents[device['name']][0]),
                          'start_amps': _tidy(currents[device['name']][1])} for device in _on_order(devices)],
            'power_off': [{'at_s': device['power_off'], 'device': device['name'], 'role': device['role']}
                          for device in _off_order(devices)]}


def evaluate(inputs):
    """{'checks', 'computed', 'recommendations', 'status'} for a full set of inputs, see BASE."""
    validate(inputs)
    devices, breaker = inputs['devices'], inputs['breaker_amps']
    budget = circuit_budget(inputs)
    currents, delays = _currents(budget), _delays(devices)
    groups, recovery = inrush_groups(devices, currents, breaker), outage(inputs, currents)
    items = {'power_up_order': check_power_up(devices), 'power_down_order': check_power_down(devices),
             'settle_discharge': check_delays(delays), 'inrush_stagger': check_inrush(devices, groups, budget, breaker),
             'post_outage': check_outage(recovery, breaker), 'dsp_safety': check_dsp_safety(inputs)}
    checks = {name: {'title': CHECKS[name], 'status': worst(item['severity'] for item in found), 'findings': found}
              for name, found in items.items()}
    plan = recommended_devices(devices)
    warn, fail = power.START_MULTIPLE
    return {
        'checks': checks, 'status': worst(check['status'] for check in checks.values()),
        'computed': {
            'sequence': _events(devices, currents), 'delays': delays,
            'inrush': {'simultaneous_below_s': SIMULTANEOUS_S, 'warn_above_amps': _tidy(warn * breaker),
                       'fail_above_amps': _tidy(fail * breaker),
                       'running_total_amps': budget['totals']['running_amps'],
                       'worst_multiple': max(group['breaker_multiple'] for group in groups), 'groups': groups},
            'post_outage': recovery,
            'recommended_sequence': {
                **_events(plan, currents), 'worst_multiple': max(
                    group['breaker_multiple'] for group in inrush_groups(plan, currents, breaker))}},
        'recommendations': list(dict.fromkeys(item['remedy'] for found in items.values() for item in found
                                              if item['remedy']))}


def verify(preset=DEFAULT_PRESET, overrides=None):
    """The whole result as plain JSON data."""
    overrides = dict(overrides or {})
    inputs, changes = merge(preset, overrides)
    result = evaluate(inputs)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'power_sequence_verification', 'read_only': True,
            'applied': False, 'preset': preset, 'description': PRESETS[preset]['description'],
            'status': result['status'], 'exit_code': int(result['status'] == 'FAIL'),
            'overrides': overrides, 'inputs': inputs, 'checks': result['checks'], 'computed': result['computed'],
            'recommendations': result['recommendations'],
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'changes': changes, 'safety': SAFETY_NOTE}}


def verify_all():
    results = [verify(name) for name in PRESETS]
    status = worst(result['status'] for result in results)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'power_sequence_verifications', 'read_only': True,
            'applied': False, 'status': status, 'exit_code': int(status == 'FAIL'),
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'safety': SAFETY_NOTE}, 'verifications': results}


# ---- text ----------------------------------------------------------------------------------------
def option(name):
    return {'inrush_multiplier': '--inrush', 'ready_after_s': '--host-boot-s', 'devices': 'devices',
            'inputs': 'inputs'}.get(name, '--' + name.replace('_', '-'))


def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _row(label, text):
    return _wrap(text, f'  {label:<18}', ' ' * 20)


def _plain(value):
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, dict):
        return ', '.join(f'{name}:{_plain(item)}' for name, item in value.items())
    return f'{value:.10g}' if isinstance(value, float) else str(value)


def _steps(events):
    """In the form of --power-on and --power-off."""
    return ', '.join(f"{event['device']}:{event['at_s']:g}" for event in events)


def _figures(name, result):
    """The figures of a check that its findings do not show."""
    computed, inputs = result['computed'], result['inputs']
    sequence, delays = computed['sequence'], computed['delays']
    if name == 'power_up_order':
        lines = [f"  {'At':>8}  {'Device':<20}{'Role':<14}{'Ready at':>10}{'Running':>10}{'Starting':>10}"]
        for event in sequence['power_on']:
            lines.append(f"  {event['at_s']:>6g} s  {event['device']:<20}{event['role']:<14}{event['ready_at_s']:>8g} s"
                         f"{event['running_amps']:>8.1f} A{event['start_amps']:>8.1f} A")
        return lines
    if name == 'power_down_order':
        return [f"  {'At':>8}  {'Device':<20}Role", *(
            f"  {event['at_s']:>6g} s  {event['device']:<20}{event['role']}" for event in sequence['power_off'])]
    if name == 'settle_discharge':
        step = delays['smallest_amp_step_s']
        return [*_row('Settling', f"{delays['dac_settle_s']:g} s (passes from {SETTLE_S[1]:g} s, fails below "
                                  f'{SETTLE_S[0]:g} s)'),
                *_row('Discharge', f"{delays['amp_discharge_s']:g} s (passes from {DISCHARGE_S:g} s, fails below 0 s)"),
                *_row('Amplifier step', 'only one amplifier' if step is None else f'{step:g} s at least')]
    if name == 'inrush_stagger':
        inrush = computed['inrush']
        lines = _row('Circuit', f"{inputs['breaker_amps']:g} A at {inputs['voltage_v']:g} V; warns above "
                     f"{inrush['warn_above_amps']:g} A, fails above {inrush['fail_above_amps']:g} A")
        for group in inrush['groups']:
            lines += _row(f"Start at {group['at_s']:g} s", f"{group['total_amps']:.1f} A = "
                          f"{group['starting_amps']:.1f} A starting + {group['already_running_amps']:.1f} A running, "
                          f"{group['breaker_multiple']:.2f} times the rating: {', '.join(group['devices'])}")
        return lines
    if name == 'post_outage':
        recovery = computed['post_outage']
        return [*_row('Restore policy', f"{recovery['restore_policy']}, host-ready 12 V trigger "
                      f"{_plain(recovery['host_ready_trigger'])}"),
                *_row('All at once', f"{recovery['everything_at_once_amps']:.1f} A, "
                      f"{recovery['everything_at_once_multiple']:.2f} times the rating, if nothing held a device back")]
    return _row('Settings', f"limiter {inputs['limiter_dbfs']:g} dBFS, play cap {inputs['play_cap_min']} min, boot "
                f"mute or soft ramp {_plain(inputs['boot_mute'])}")


def render_text(result):
    lines = ['Power sequence', '', f"Preset: {result['preset']}", *_wrap(result['description'], '  '),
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
    for text in result['recommendations'] or ['None. The sequence can stay as it is.']:
        lines += _wrap(text, '  - ', '    ')
    if result['status'] != 'PASS':
        plan = result['computed']['recommended_sequence']
        lines += ['', 'Recommended sequence (not applied), device:seconds:', *_row('On', _steps(plan['power_on'])),
                  *_row('Off', _steps(plan['power_off'])),
                  *_row('Worst start', f"{plan['worst_multiple']:.2f} times the rating")]
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"STATUS: {result['status']}"])


def render_all(result):
    lines = ['Power sequences of all presets', '', *_wrap(ILLUSTRATIVE_NOTE), '',
             f"{'Status':<8}{'Preset':<37}{'Up':<6}{'Down':<6}{'Delays':<8}{'Inrush':<8}{'Outage':<8}{'DSP':<6}"
             f"{'Worst start':>11}"]
    for item in result['verifications']:
        up, down, delays, inrush, recovery, dsp = (check['status'] for check in item['checks'].values())
        lines.append(f"{item['status']:<8}{item['preset']:<37}{up:<6}{down:<6}{delays:<8}{inrush:<8}{recovery:<8}"
                     f"{dsp:<6}{item['computed']['inrush']['worst_multiple']:>9.2f} x")
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    results = [verify(name) for name in PRESETS]
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'power_sequence_presets', 'illustrative': ILLUSTRATIVE_NOTE,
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


def yes_no(text):
    if text.lower() not in ('yes', 'no'):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not yes or no')
    return text.lower() == 'yes'


def device_value(text):
    """An argparse type: NAME:VALUE."""
    name, colon, value = text.partition(':')
    if not name or not colon:
        raise argparse.ArgumentTypeError(f'{text[:40]!r} is not NAME:VALUE, such as sub:40')
    return name, number(value)


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        emit(self.format_help().rstrip('\n'))


_YES = {'type': yes_no, 'nargs': '?', 'const': True, 'metavar': 'yes|no'}
_EACH = {'type': device_value, 'action': 'append', 'metavar': 'NAME:N'}
# Group: {field: (help, arguments for argparse)}. Limits are added to the help of numbers.
OPTIONS = {
    'sequence': {
        'power_on': ('time when a device of the preset goes on; can be repeated', _EACH),
        'power_off': ('time when it goes off, from the start of switching off; can be repeated', _EACH),
        'host_boot_s': ('time from power-on of the host until CamillaDSP runs', {}),
        'stagger_s': ('spread the amplifiers by this step', {}),
        'dac_settle_s': ('move the amplifiers to this time after the last upstream device is ready', {}),
        'amp_discharge_s': ('move the power-off of the upstream devices to this time after the last amplifier', {})},
    'circuit and loads': {
        'circuit': (f"voltage and breaker of {', '.join(power.CIRCUIT_PRESETS)}",
                    {'choices': tuple(power.CIRCUIT_PRESETS), 'metavar': 'NAME'}),
        'voltage_v': ('mains voltage', {}), 'breaker_amps': ('rating of the breaker that is there', {}),
        'watts': ('running power of a device at loud music; can be repeated', _EACH),
        'inrush_multiplier': ('its starting current as a multiple of the running one; can be repeated', _EACH)},
    'outage and safety': {
        'restore_policy': ('what plugs, PDU or relays do when the mains come back', {'choices': RESTORE_POLICIES}),
        'host_ready_trigger': ('a 12 V trigger holds the amplifiers until the host is ready', _YES),
        'limiter_dbfs': ('ceiling of the limiter', {}), 'play_cap_min': ('play time', {}),
        'boot_mute': ('the DSP starts muted or with a soft ramp', _YES)},
}
FIELDS = tuple(name for group in OPTIONS.values() for name in group)
_LIMITS = {**NUMBERS, **WHOLE, **MOVES, 'host_boot_s': _TIME,
           **{name: DEVICE_NUMBERS[name] for name in PER_DEVICE}}


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {preset['description']}", '  ', '      '))
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json] | --all | --list-presets',
        description='Verify the order for switching a rig on and off, its starting currents and what an outage does.\n'
                    'Read-only: uses no network, switches nothing, writes no file, applies nothing.',
        epilog=f'presets (illustrative values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the starting values, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='judge every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(title)
        for name, (text, arguments) in options.items():
            if name in _LIMITS:
                low, high, unit = _LIMITS[name]
                text = f'{text}; {low:.10g} to {high:.10g} {unit}'.rstrip()
                arguments = arguments or {'type': whole if name in WHOLE else number, 'metavar': 'N'}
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
        if overrides:
            parser.error(f"{'--all' if args['all'] else '--list-presets'}: cannot be combined with options for values")
        if args['list_presets']:
            emit(list_presets(as_json))
            return 0
        result = verify_all()
        emit(as_json_text(result) if as_json else render_all(result))
        return result['exit_code']
    for name in PER_DEVICE:
        if name in overrides:
            pairs = overrides[name]
            overrides[name] = dict(pairs)
            if len(overrides[name]) < len(pairs):
                parser.error(f'{option(name)}: names the same device twice')
    try:
        result = verify(args['preset'] or DEFAULT_PRESET, overrides)
    except PowerSequenceError as error:
        parser.error(f'{option(error.field)}: {error.message}')         # exits with 2
    emit(as_json_text(result) if as_json else render_text(result))
    return result['exit_code']


if __name__ == '__main__':
    sys.exit(main())
