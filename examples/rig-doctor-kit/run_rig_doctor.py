#!/usr/bin/env python3
"""Rig Doctor: check a recorded snapshot of an audio rig, offline and read-only.

It reads one JSON bundle (or a built-in preset) that you fill in from your host, and nothing else. It opens no
network connection, runs no command, changes no file and plays no sound. A healthy report means only that the
recorded values pass these checks, not that the live host is healthy. See README.md.

Exit status: 0 no check failed (warnings are possible), 2 at least one check failed or the input is unusable.
"""

import argparse
import copy
import importlib.util
import json
import math
import os
from pathlib import Path
import stat
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from garage_audio import audio_boot, audio_device, dsp_linter, hardware_profile, host_config  # noqa: E402

_spec = importlib.util.spec_from_file_location('rig_doctor_yaml', ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py')
yaml_reader = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(yaml_reader)

MAX_BUNDLE_BYTES = 1024 * 1024
SERVICE = 'garage-audio-network.service'
BOOT_MODE, POLICY_MODE = 0o600, 0o444
LIMITER_DBFS = (-12.0, -0.1)
SHELF_Q_MAX = 0.7071
DELAY_MS = (0.0, 20.0)
TWEETER_HPF_HZ = 800.0
SUB_HPF_MIN_HZ, SUB_HPF_SHARE = 18.0, 0.75
PLAY_CAP_MINUTES = 240
TOLERANCE = 1e-6
BUNDLE_KEYS = {'audio_boot', 'docker_device', 'usb_devices', 'systemd', 'camilladsp_config', 'speakers'}
MODE_OF_LAYOUT = {'2.0': 'stereo', '2.1': '2.1', '2.2': '2.2', 'bi-amp': 'biamp'}
SPEAKER_KEYS = {'speaker_mode', 'tweeter_channels', 'ported_sub_channels', 'port_tuning_hz'}
# Everything that is not listed here cannot be proven to cut only, so it fails.
BIQUADS = {'Highpass', 'Lowpass', 'HighpassFO', 'LowpassFO', 'Highpass12dB', 'Lowpass12dB', 'Peaking', 'Notch',
           'Bandpass', 'Allpass', 'AllpassFO', 'Highshelf', 'Lowshelf', 'HighshelfFO', 'LowshelfFO'}
COMBOS = {'ButterworthHighpass', 'ButterworthLowpass', 'LinkwitzRileyHighpass', 'LinkwitzRileyLowpass', 'Tilt',
          'FivePointPeq', 'GraphicEqualizer'}
SAMPLES_DEFAULT_HZ = 48000


class BundleError(ValueError):
    """The input cannot be read."""


def _finding(check, severity, summary, *remediation):
    return {'id': check, 'severity': severity, 'summary': _clean(summary), 'remediation': list(remediation)}


def _clean(text):
    """One bounded printable line: bundle text must not control the terminal."""
    return ''.join(char if char.isprintable() else '?' for char in str(text))[:400]


def _number(value):
    """A finite real number, or None. True and '1' are not numbers."""
    if type(value) not in (int, float):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except OverflowError:
        return None


def _mode(value):
    """The permission bits of text such as '0600' or '600', or None."""
    if not isinstance(value, str) or not 3 <= len(value) <= 4 or any(char not in '01234567' for char in value):
        return None
    return int(value, 8)


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(char in '0123456789abcdef' for char in value)


# ---- audio boot contract ---------------------------------------------------------------------------
def _repair(name, command):
    """Compare first: a new owner or mode would approve whatever somebody else wrote into the file."""
    return (f'First compare /etc/garage-audio/{name} with your trusted backup: sudo diff <BACKUP_DIR>/etc-garage-audio/'
            f'{name} /etc/garage-audio/{name}',
            'If they differ, or you have no trusted backup, treat the file as tampered with: keep the amplifier off, '
            'keep the file and do not repair its owner or mode.',
            f'Only if they are identical: {command}')


def _check_owner(check, name, owner):
    if owner == 'root':
        return _finding(check, 'ok', f'{name} belongs to root.')
    return _finding(check, 'fail', f'{name} must belong to root, not {owner!r}.',
                    *_repair(name, f'sudo chown root:root /etc/garage-audio/{name}'))


def check_audio_boot(section):
    keys = {'file_owner', 'file_mode', 'contract', 'expected_sha256', 'observed_sha256', 'play_cap_minutes'}
    if not isinstance(section, dict) or set(section) != keys:
        return [_finding('audio_boot', 'fail', f'audio_boot must be an object with exactly: {", ".join(sorted(keys))}.',
                         'Fill in the section as README.md describes it, then run Rig Doctor again.')]
    found = []
    contract = section['contract']
    try:
        audio_boot.validate_config(contract)
        found.append(_finding('boot_contract', 'ok', 'The boot contract has the exact schema.'))
    except Exception as error:  # fail closed: whatever the validator cannot accept is a failure
        contract = None
        found.append(_finding('boot_contract', 'fail', f'The boot contract is refused: {error}',
                              'Compare with examples/deploy/audio-boot.example.json and docs/audio-boot.md.',
                              'Restore your last known good /etc/garage-audio/audio-boot.json; see '
                              'examples/deploy/ROLLBACK.example.md.'))
    if _mode(section['file_mode']) == BOOT_MODE:
        found.append(_finding('boot_mode', 'ok', 'audio-boot.json has mode 0600.'))
    else:
        found.append(_finding('boot_mode', 'fail', f'audio-boot.json must have mode 0600, not {section["file_mode"]!r}.',
                              *_repair('audio-boot.json', 'sudo chmod 0600 /etc/garage-audio/audio-boot.json')))
    found.append(_check_owner('boot_owner', 'audio-boot.json', section['file_owner']))
    expected, observed = section['expected_sha256'], section['observed_sha256']
    pin_fix = ('Find out why the receiver binary changed: sudo sha256sum <install-root>/state/ma/soloist/soloist',
               'If you did not update anything, treat it as a security problem and do NOT change the pin.',
               'Only for an update that you made and reviewed, record the new hash in receiver_binary_sha256, '
               'turn the amplifier off and start the owner once.')
    if not _digest(expected) or not _digest(observed):
        found.append(_finding('receiver_pin', 'fail', 'expected_sha256 and observed_sha256 must each be 64 lowercase '
                              'hexadecimal characters.', 'Record both values again.'))
    elif contract is not None and contract['receiver_binary_sha256'] != expected:
        found.append(_finding('receiver_pin', 'fail', 'expected_sha256 is not the receiver_binary_sha256 of the '
                              'contract.', 'Copy the pin from the boot contract, not from the running binary.'))
    elif expected != observed:
        found.append(_finding('receiver_pin', 'fail', 'Receiver SHA-256 pin mismatch: the running binary is not the '
                              'pinned one. The owner stops and does not restart.', *pin_fix))
    else:
        found.append(_finding('receiver_pin', 'ok', 'The observed receiver binary matches the pin.'))
    minutes = _number(section['play_cap_minutes'])
    if minutes is None or not 0 < minutes <= PLAY_CAP_MINUTES:
        found.append(_finding('play_cap', 'fail', f'play_cap_minutes must be above 0 and at most {PLAY_CAP_MINUTES}.',
                              'Keep the 4-hour cap. Do not raise or remove it; press Play to start a new session.'))
    else:
        found.append(_finding('play_cap', 'ok', f'Playback cap is {minutes:g} minutes.'))
    return found


# ---- device pin and USB DAC ------------------------------------------------------------------------
def check_device(section, devices):
    """(findings, the validated policy or None)."""
    if not isinstance(section, dict) or set(section) != {'file_owner', 'file_mode', 'policy'}:
        return [_finding('docker_device', 'fail', 'docker_device must be an object with exactly: file_mode, file_owner, '
                         'policy.',
                         'Fill in the section as README.md describes it.')], None
    found, policy = [], None
    try:
        policy = audio_device.validate_policy(section['policy'])
        host_config.validate_device_identity(policy['identity'])
        found.append(_finding('device_policy', 'ok', 'The device pin is valid; outputs: '
                              f'{", ".join(map(str, policy["outputs"]))}.'))
    except Exception as error:  # fail closed
        policy = None
        found.append(_finding('device_policy', 'fail', f'The device pin is refused: {error}',
                              'Compare with examples/deploy/docker-device.example.json.',
                              'Check the cabling before you restore an older docker-device.json: a wrong output order '
                              'can destroy a tweeter.'))
    if _mode(section['file_mode']) == POLICY_MODE:
        found.append(_finding('device_mode', 'ok', 'docker-device.json has mode 0444.'))
    else:
        found.append(_finding('device_mode', 'fail', f'docker-device.json must have mode 0444, not '
                              f'{section["file_mode"]!r}.',
                              *_repair('docker-device.json', 'sudo chmod 0444 /etc/garage-audio/docker-device.json')))
    found.append(_check_owner('device_owner', 'docker-device.json', section['file_owner']))
    found.append(_check_usb(policy, devices))
    return found, policy


def _check_usb(policy, devices):
    fields = ('vendor', 'product', 'serial', 'alsa_card')
    if not isinstance(devices, list) or len(devices) > 64 or not all(
            isinstance(item, dict) and all(isinstance(item.get(key), str) for key in fields) for item in devices):
        return _finding('usb_dac', 'fail', 'usb_devices must be a list of objects with vendor, product, serial and '
                        'alsa_card.', 'Record the attached USB audio devices; use [] if there are none.')
    if policy is None:
        return _finding('usb_dac', 'fail', 'The USB DAC cannot be checked without a valid device pin.',
                        'Correct the device pin first.')
    pin = policy['identity']
    kind, bound = host_config.identity_binding(pin)
    field = 'serial' if kind == 'serial' else 'port'
    same = [item for item in devices
            if item['vendor'] == pin['vendor'] and item['product'] == pin['product'] and item.get(field) == bound]
    if not same:
        return _finding('usb_dac', 'fail', 'The pinned USB DAC is not present.',
                        'Turn the amplifier off, then check the DAC power and USB cable.',
                        'For a pin bound to a USB port, record the port of each device as "port", such as "1-2.3".',
                        'List what the system sees: cat /proc/asound/cards and lsusb',
                        'Do not repoint the pin at another device to silence the error; there is no fallback.')
    if len(same) > 1:
        return _finding('usb_dac', 'fail', 'More than one device matches the pinned identity.',
                        'Leave only the pinned DAC attached.')
    if same[0]['alsa_card'] != pin['alsa_card']:
        return _finding('usb_dac', 'fail', f'ALSA card mismatch: the DAC is card {same[0]["alsa_card"]!r}, the pin '
                        f'says {pin["alsa_card"]!r}.', 'Find out why the card id changed (cat /proc/asound/cards).',
                        'Write a new pin only after you have verified the device and its wiring; there is no remap.')
    return _finding('usb_dac', 'ok', 'The pinned USB DAC is present with the pinned ALSA card id.')


# ---- systemd ---------------------------------------------------------------------------------------
def check_systemd(section):
    keys = {'unit', 'restart', 'restart_force_exit_status', 'active_state', 'exec_main_status'}
    if not isinstance(section, dict) or set(section) != keys:
        return [_finding('systemd', 'fail', f'systemd must be an object with exactly: {", ".join(sorted(keys))}.',
                         f'Record: systemctl show {SERVICE} -p Id -p Restart -p RestartForceExitStatus '
                         '-p ActiveState -p ExecMainStatus')]
    found = []
    if section['unit'] != SERVICE:
        found.append(_finding('unit_name', 'fail', f'The unit must be {SERVICE}.', f'Record the state of {SERVICE}.'))
    if section['restart'] == 'no':
        found.append(_finding('restart_policy', 'ok', 'Restart=no, as required.'))
    else:
        found.append(_finding('restart_policy', 'fail', f'Restart must be no, not {section["restart"]!r}: a security '
                              'or device fault needs a person, not a loop.',
                              'Remove the override that sets Restart=, then: sudo systemctl daemon-reload',
                              'Keep only the shipped recovery drop-in (RestartForceExitStatus=75).'))
    forced = section['restart_force_exit_status']
    if isinstance(forced, str) and set(forced.split()) <= {'75'}:
        found.append(_finding('restart_forced', 'ok', 'No exit status other than 75 forces a restart.'))
    else:
        found.append(_finding('restart_forced', 'fail', f'RestartForceExitStatus must be 75 or empty, not {forced!r}: '
                              'exit 1 must never restart.',
                              'Remove the override that adds it, then: sudo systemctl daemon-reload',
                              'Keep only the shipped recovery drop-in (RestartForceExitStatus=75).'))
    state, code = section['active_state'], section['exec_main_status']
    read = (f'Read the cause: journalctl -u {SERVICE} -n 200 --no-pager',
            'From the checkout: sudo python3 -B -m garage_audio.audio_recovery status')
    if type(code) is not int or not 0 <= code <= 255 or not isinstance(state, str):
        found.append(_finding('unit_state', 'fail', 'active_state must be text and exec_main_status a whole number '
                              'from 0 to 255.', 'Record both values again.'))
    elif code == 1:
        found.append(_finding('unit_state', 'fail', 'Terminal stop (exit 1): a terminal fault or exhausted retries. '
                              'systemd will not restart it.', *read,
                              f'Fix the cause. If the unit is still active, stop it first: sudo systemctl stop {SERVICE}',
                              'Then confirm that no generation container is left: docker ps --all '
                              '--filter label=garage.audio.generation',
                              f'Only if the start limit was hit: sudo systemctl reset-failed {SERVICE}',
                              f'Turn the amplifier off, then start once: sudo systemctl start {SERVICE}'))
    elif code == 75 and state in ('activating', 'failed'):
        found.append(_finding('unit_state', 'warn' if state == 'activating' else 'fail',
                              'Temporary start failure (exit 75); the recovery drop-in allows a bounded retry.', *read))
    elif state == 'active' and code == 0:
        found.append(_finding('unit_state', 'ok', 'The unit is active.'))
    elif state in ('inactive', 'activating', 'deactivating', 'reloading') and code == 0:
        found.append(_finding('unit_state', 'warn', f'The unit is {state} with no recorded failure.', *read))
    else:
        found.append(_finding('unit_state', 'fail', f'The unit is {state!r} with exit status {code}.', *read))
    return found


# ---- CamillaDSP ------------------------------------------------------------------------------------
def _load_dsp(config):
    """The configuration as a mapping, unwrapped as the linter does it. YAML text is read, never skipped."""
    if isinstance(config, str):
        config, _ = yaml_reader.parse_config(config)
    if not isinstance(config, dict):
        raise BundleError('camilladsp_config must be a mapping, or JSON or YAML text of one')
    if isinstance(config.get('config'), dict):
        if set(config) != {'config'}:
            raise BundleError('camilladsp_config has keys beside its config wrapper; they would be ignored')
        config = config['config']
    return config


def _filter_problems(spec, rate):
    """Why one defined filter, in the pipeline or not, breaks a hard bound."""
    kind, parameters = spec.get('type'), spec.get('parameters', {})
    if not isinstance(parameters, dict):
        return ['has parameters that are not a mapping']
    subtype, problems = parameters.get('type'), []

    def value(key, default=None):
        number = _number(parameters.get(key, default))
        if number is None:
            problems.append(f'has a {key} that is missing or not a finite number')
        return number

    def no_boost(key, default=None):
        number = value(key, default)
        if number is not None and number > TOLERANCE:
            problems.append(f'boosts ({key} {number:+g} dB); only cuts are allowed')

    if kind == 'Gain':
        number, scale = value('gain'), parameters.get('scale', 'dB')
        if scale not in ('dB', 'linear'):
            problems.append('has an unknown scale')
        elif number is not None and (abs(number) > 1 + TOLERANCE if scale == 'linear' else number > TOLERANCE):
            problems.append('has a positive gain')
    elif kind == 'Delay':
        number, unit = value('delay'), parameters.get('unit', 'ms')
        scales = {'ms': 1.0, 'us': 1e-3, 'mm': 1 / 343.0, 'samples': 1000.0 / rate}
        if not isinstance(unit, str) or unit not in scales:
            problems.append('has an unknown delay unit')
        elif number is not None and not DELAY_MS[0] <= number * scales[unit] <= DELAY_MS[1] + TOLERANCE:
            problems.append(f'has a delay outside {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms')
    elif kind == 'Limiter':
        number = value('clip_limit')
        if number is not None and not LIMITER_DBFS[0] - TOLERANCE <= number <= LIMITER_DBFS[1] + TOLERANCE:
            problems.append(f'has a clip_limit outside [{LIMITER_DBFS[0]:g}, {LIMITER_DBFS[1]:g}] dBFS')
    elif kind == 'Biquad':
        if not isinstance(subtype, str) or subtype not in BIQUADS:
            problems.append(f'has the biquad type {subtype!r}, which cannot be proven to cut only')
        elif subtype == 'Peaking':
            no_boost('gain')
        elif 'shelf' in subtype:
            no_boost('gain')
            if not subtype.endswith('FO'):
                if 'q' in parameters:
                    q = value('q')
                    if q is not None and not 0 < q <= SHELF_Q_MAX:
                        problems.append(f'has a shelf Q above {SHELF_Q_MAX} (or not above 0)')
                elif (slope := value('slope')) is not None and not 0 < slope <= 12:
                    problems.append('has a shelf slope outside (0, 12] dB per octave')
    elif kind == 'BiquadCombo':
        if not isinstance(subtype, str) or subtype not in COMBOS:
            problems.append(f'has the combination type {subtype!r}, which is not known')
        elif subtype == 'Tilt':
            number = value('gain')
            if number is not None and abs(number) > TOLERANCE:
                problems.append('tilts the response, which boosts one side')
        elif subtype == 'FivePointPeq':
            for band in ('ls', 'p1', 'p2', 'p3', 'hs'):
                no_boost('g' + band)
                q = value('q' + band)
                if band in ('ls', 'hs') and q is not None and q > SHELF_Q_MAX:
                    problems.append(f'has a shelf Q above {SHELF_Q_MAX}')
        elif subtype == 'GraphicEqualizer':
            gains = parameters.get('gains')
            if not isinstance(gains, list) or any(_number(gain) is None for gain in gains):
                problems.append('has gains that are not finite numbers')
            elif any(gain > TOLERANCE for gain in gains):
                problems.append('boosts; only cuts are allowed')
    elif kind != 'Dither' and not (kind == 'Conv' and subtype == 'Dummy'):
        problems.append(f'has the type {kind!r}, which is forbidden or cannot be verified')
    return problems


def _raw_problems(config):
    """Bounds that the linter does not judge: it ignores whatever the pipeline does not use."""
    problems = []
    devices = config.get('devices', {})
    if not isinstance(devices, dict):
        return ['devices must be a mapping']
    rate = _number(devices.get('samplerate', SAMPLES_DEFAULT_HZ))
    if rate is None or rate <= 0:
        return ['devices.samplerate must be a positive number']
    limit = _number(devices.get('volume_limit'))
    if limit is None or limit > TOLERANCE:
        problems.append('devices.volume_limit must be set to 0 or below; without it the volume fader can boost by 50 dB')
    if config.get('processors') not in (None, {}):
        problems.append('processors (Compressor and others) are forbidden')
    pipeline = config.get('pipeline')
    if not isinstance(pipeline, list) or not pipeline:
        return problems + ['pipeline must be a non-empty list']
    if any(not isinstance(step, dict) or step.get('type') not in ('Filter', 'Mixer') for step in pipeline):
        problems.append('every pipeline step must be a Filter or a Mixer; Processor steps are forbidden')
    filters, mixers = config.get('filters', {}), config.get('mixers', {})
    if not isinstance(filters, dict) or not isinstance(mixers, dict):
        return problems + ['filters and mixers must be mappings']
    for name, spec in filters.items():
        if not isinstance(spec, dict):
            problems.append(f'filter {name!r} is not a mapping')
        else:
            problems += [f'filter {name!r} {text}' for text in _filter_problems(spec, rate)]
    for name, mixer in mixers.items():
        try:
            for row in mixer['mapping']:
                for source in row['sources']:
                    gain, linear = _number(source.get('gain', 0)), source.get('scale', 'dB') == 'linear'
                    if gain is None or source.get('scale', 'dB') not in ('dB', 'linear') \
                            or (abs(gain) > 1 + TOLERANCE if linear else gain > TOLERANCE):
                        problems.append(f'mixer {name!r} has a positive or unreadable gain')
        except (AttributeError, KeyError, TypeError):
            problems.append(f'mixer {name!r} cannot be read')
    return problems


def _speaker_options(speakers, policy):
    """The linter options. What drives which socket has to be said; it is never guessed."""
    if not isinstance(speakers, dict) or set(speakers) != SPEAKER_KEYS:
        raise BundleError(f'speakers must be an object with exactly: {", ".join(sorted(SPEAKER_KEYS))}')
    mode, tweeters, subs = speakers['speaker_mode'], speakers['tweeter_channels'], speakers['ported_sub_channels']
    if not all(isinstance(value, list) and all(type(item) is int and item >= 0 for item in value)
               and len(set(value)) == len(value) for value in (tweeters, subs)):
        raise BundleError('tweeter_channels and ported_sub_channels must be lists of different output numbers from 0; '
                          'use [] for none')
    if policy is not None:
        layout = hardware_profile.policy_layout(policy)
        if mode != MODE_OF_LAYOUT[layout]:
            raise BundleError(f'speaker_mode must be {MODE_OF_LAYOUT[layout]} for the device layout {layout}')
        channels = [socket - 1 for socket in policy['outputs']]
        # The pinned order says what each socket drives: tweeters first for bi-amp, subwoofers last for 2.1 and 2.2.
        if layout == 'bi-amp' and set(tweeters) != set(channels[:2]):
            raise BundleError(f'tweeter_channels must be {sorted(channels[:2])}: the first two pinned outputs drive the '
                              'tweeters')
        low = channels[2:] if layout in ('bi-amp', '2.1', '2.2') else channels
        if subs and set(subs) != set(low):
            raise BundleError(f'ported_sub_channels must be [] or {sorted(low)} for the device layout {layout}')
    if (mode == 'biamp') != bool(tweeters):
        raise BundleError('name the tweeter_channels exactly when speaker_mode is biamp')
    tuning = speakers['port_tuning_hz']
    if (tuning is None) == bool(subs):
        raise BundleError('give port_tuning_hz exactly when ported_sub_channels are named')
    return {'speaker_mode': mode, 'tweeter_channels': tweeters or None, 'ported_sub_channels': subs or None,
            'port_tuning_hz': tuning}


def _protection_problems(report, options, policy):
    problems, channels = [], {item['channel']: item for item in report['channels']}
    subs = options['ported_sub_channels'] or []
    floor = max(SUB_HPF_MIN_HZ, SUB_HPF_SHARE * options['port_tuning_hz']) if subs else None
    for index, item in channels.items():
        ceiling = item['limiter_ceiling_db']
        if ceiling is None or not LIMITER_DBFS[0] - TOLERANCE <= ceiling <= LIMITER_DBFS[1] + TOLERANCE:
            problems.append(f'output {index} has no verifiable limiter in [-12.0, -0.1] dBFS')
        if not DELAY_MS[0] <= item['delay_ms'] <= DELAY_MS[1] + TOLERANCE:
            problems.append(f'output {index} is delayed by more than {DELAY_MS[1]:g} ms')
    for wanted, needed, label in ((options['tweeter_channels'] or [], TWEETER_HPF_HZ, 'tweeter'),
                                  (subs, floor, 'ported subwoofer')):
        for name in wanted:
            item = channels.get(name)
            if item is None or item['highpass_hz'] is None or item['highpass_hz'] < needed - TOLERANCE:
                problems.append(f'{label} output {name!r} needs a high-pass at {needed:g} Hz or higher')
    if policy is not None:
        declared = {socket - 1 for socket in policy['outputs']}
        if silent := sorted(declared - set(channels)):
            problems.append(f'declared sockets {[index + 1 for index in silent]} receive no signal (muted or wrong '
                            'mapping)')
        if extra := sorted(set(channels) - declared):
            problems.append(f'sockets {[index + 1 for index in extra]} receive signal but are not declared')
    return problems


def _not_last(config, index):
    """True unless a Limiter is the very last thing that touches one output."""
    for step in reversed(config['pipeline']):
        if step.get('bypassed'):
            continue
        if step['type'] == 'Mixer':
            return True
        if (step.get('channels') is None or index in step['channels']) and step['names']:
            return config['filters'][step['names'][-1]]['type'] != 'Limiter'
    return True


def check_dsp(config, speakers, policy):
    advice = ('Fix the configuration in a copy; never raise a limit to make this pass.',
              'Audit it: python3 examples/diagnostics-kit/doctor.py --config <config.yml>',
              'See docs/TROUBLESHOOTING_AND_RECOVERY_GUIDE.md and docs/dsp-linter.md.')
    notes = []
    try:
        config = _load_dsp(config)
        problems = _raw_problems(config)
        options = _speaker_options(speakers, policy)
        report = dsp_linter.lint_dsp_config(config, **options)
        if report['verdict'] == 'fail':
            problems += report['violations'] or ['the linter failed the configuration']
        else:
            problems += _protection_problems(report, options, policy)
            # The linter also counts HighpassFO and BiquadCombo; the loader does not. It ignores bypassed, so drop those.
            live = [step for step in config['pipeline'] if not step.get('bypassed')]
            if options['tweeter_channels'] and not audio_device._tweeters_protected(
                    dict(config, pipeline=live), options['tweeter_channels']):
                problems.append(f'the loader refuses this tweeter protection: the first Filter step after the one "route" '
                                f'mixer must hold only Biquad Highpass filters at {TWEETER_HPF_HZ:g} Hz or higher')
            problems += [f'output {item["channel"]}: the limiter is not the last step' for item in report['channels']
                         if _not_last(config, item['channel'])]
            # The linter only warns about these, but here each one breaks a bound or contradicts the device.
            for check in report['checks']:
                if check['status'] == 'warn':
                    (problems if check['name'] in ('structure', 'cut_only', 'limiter') else notes).append(
                        check['message'])
            if policy is not None:
                pinned = audio_device.capabilities(policy)['channels']
                playback = config['devices'].get('playback')
                if not isinstance(playback, dict) or _number(playback.get('channels')) != pinned:
                    problems.append(f'devices.playback.channels must be {pinned}, as the device pin says')
                if hardware_profile.policy_layout(policy) in ('2.1', '2.2') and not options['ported_sub_channels']:
                    notes.append('No subwoofer was said to have a port, so no subsonic high-pass was checked.')
    except Exception as error:  # fail closed: what cannot be checked is not safe
        return [_finding('camilladsp', 'fail', f'The CamillaDSP configuration cannot be verified: {error}', *advice)]
    warned = [_finding('camilladsp', 'warn', text, *advice) for text in notes]
    if problems:
        return [_finding('camilladsp', 'fail', text, *advice) for text in list(dict.fromkeys(problems))[:40]] + warned
    return warned or [_finding('camilladsp', 'ok', 'The CamillaDSP configuration passes the linter and the hard bounds.')]


# ---- report ----------------------------------------------------------------------------------------
def diagnose(bundle):
    """The report of one bundle. It never raises for the content of the bundle."""
    try:
        if not isinstance(bundle, dict):
            raise BundleError('The bundle must be a JSON object.')
        if unknown := sorted(map(repr, set(bundle) - BUNDLE_KEYS)):
            raise BundleError(f'Unknown bundle keys: {", ".join(unknown)}.')
        found = check_audio_boot(bundle.get('audio_boot'))
        device, policy = check_device(bundle.get('docker_device'), bundle.get('usb_devices'))
        found += device + check_systemd(bundle.get('systemd'))
        if 'camilladsp_config' in bundle:
            found += check_dsp(bundle['camilladsp_config'], bundle.get('speakers'), policy)
        elif 'speakers' in bundle:
            found.append(_finding('camilladsp', 'fail', 'speakers is given without camilladsp_config.',
                                  'Add the configuration, or remove speakers.'))
        else:
            found.append(_finding('camilladsp', 'warn', 'No camilladsp_config was given: the DSP was NOT checked.',
                                  'Add camilladsp_config and speakers to check the speaker protection.'))
    except Exception as error:  # fail closed
        found = [_finding('bundle', 'fail', f'The bundle cannot be checked: {error}',
                          'Start from a preset: python3 examples/rig-doctor-kit/run_rig_doctor.py --list-presets')]
    return _report(found)


def _report(found):
    failed = [item for item in found if item['severity'] == 'fail']
    warned = [item for item in found if item['severity'] == 'warn']
    status = 'failing' if failed else 'healthy'
    return {'status': status, 'exit_code': 2 if failed else 0,
            'root_causes': [item['summary'] for item in failed],
            'warnings': len(warned), 'checks': found}


def load_bundle(path):
    """The strict JSON of a regular file: no duplicate keys, no NaN or infinity, bounded size."""
    try:
        with open(path, 'rb', opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise BundleError('the bundle must be a regular file')
            data = stream.read(MAX_BUNDLE_BYTES + 1)
        if len(data) > MAX_BUNDLE_BYTES:
            raise BundleError(f'the bundle is larger than {MAX_BUNDLE_BYTES} bytes')
        return host_config.strict_json(data.decode('utf-8'))
    except BundleError:
        raise
    except (OSError, ValueError, RecursionError) as error:
        raise BundleError(f'cannot read the bundle: {type(error).__name__}') from None


# ---- presets ---------------------------------------------------------------------------------------
_PIN = 'a' * 64
_RELEASE = '/opt/garage-audio/releases/example'


def _healthy():
    contract = {
        'project': host_config.PROJECT,
        'compose': [{'path': f'{_RELEASE}/compose.yaml', 'sha256': '1' * 64}],
        'environment': {'path': f'{_RELEASE}/deployment.env', 'sha256': '2' * 64},
        'hook': {'path': '/usr/local/libexec/garage-audio-network/dhcp-hook', 'sha256': '3' * 64},
        'install_root': '/opt/garage-audio',
        'ma_settings': '/opt/garage-audio/state/ma/settings.json',
        'parent_interface': 'eth0',
        'carrier_mac': '02:00:00:00:00:01',
        'carrier_image': 'sha256:' + '4' * 64,
        'receiver_binary_sha256': _PIN,
        'images': {role: 'sha256:' + '5' * 64 for role in audio_boot.ROLES},
    }
    policy = {'version': 2,
              'identity': {'vendor': '1234', 'product': '5678', 'serial': 'EXAMPLE0001', 'alsa_card': 'ExampleDAC',
                           'pcm': 0},
              'capabilities': {'channels': 8, 'format': 'S32_LE', 'samplerate': 48000},
              'device_uid': 1002, 'device_gid': 1003, 'outputs': [1, 2, 3, 4], 'layout': 'bi-amp'}

    def biquad(kind, freq):
        return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': 0.707}}

    dsp = {
        'devices': {'samplerate': 48000, 'volume_limit': 0, 'capture': {'channels': 2}, 'playback': {'channels': 8}},
        'filters': {'woofer_lp': biquad('Lowpass', 2500), 'tweeter_hp': biquad('Highpass', 2500),
                    'limit': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0}}},
        'mixers': {'route': {'channels': {'in': 2, 'out': 8},
                             'mapping': [{'dest': dest, 'sources': [{'channel': dest % 2, 'gain': 0}]}
                                         for dest in range(4)]}},
        'pipeline': [{'type': 'Mixer', 'name': 'route'},
                     {'type': 'Filter', 'channels': [2, 3], 'names': ['woofer_lp', 'limit']},
                     {'type': 'Filter', 'channels': [0, 1], 'names': ['tweeter_hp']},
                     {'type': 'Filter', 'channels': [0, 1], 'names': ['limit']}],
    }
    return {
        'audio_boot': {'file_owner': 'root', 'file_mode': '0600', 'contract': contract, 'expected_sha256': _PIN,
                       'observed_sha256': _PIN, 'play_cap_minutes': 240},
        'docker_device': {'file_owner': 'root', 'file_mode': '0444', 'policy': policy},
        'usb_devices': [dict(policy['identity'])],
        'systemd': {'unit': SERVICE, 'restart': 'no', 'restart_force_exit_status': '75',
                    'active_state': 'active', 'exec_main_status': 0},
        'camilladsp_config': dsp,
        'speakers': {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1], 'ported_sub_channels': [],
                     'port_tuning_hz': None},
    }


def _pin_mismatch():
    bundle = _healthy()
    bundle['audio_boot']['observed_sha256'] = 'b' * 64
    bundle['systemd'].update(active_state='failed', exec_main_status=1)
    return bundle


def _unsafe_dsp():
    bundle = _healthy()
    dsp = bundle['camilladsp_config']
    dsp['filters']['boost'] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 60, 'q': 1, 'gain': 6}}
    dsp['processors'] = {'loud': {'type': 'Compressor', 'parameters': {'makeup_gain': 12}}}
    dsp['pipeline'] = [dsp['pipeline'][0],
                       {'type': 'Filter', 'channels': [2, 3], 'names': ['boost', 'woofer_lp', 'limit']},
                       {'type': 'Filter', 'channels': [0, 1], 'names': ['limit']}]
    return bundle


def _dac_missing():
    bundle = _healthy()
    bundle['usb_devices'] = []
    return bundle


PRESETS = {
    'healthy': ('Every check passes.', _healthy),
    'pin-mismatch': ('The receiver binary changed; the owner stopped with exit 1.', _pin_mismatch),
    'unsafe-dsp': ('A boost, a Compressor and an unprotected tweeter.', _unsafe_dsp),
    'dac-missing': ('The pinned USB DAC is not attached.', _dac_missing),
}


def preset(name):
    return copy.deepcopy(PRESETS[name][1]())


# ---- command line ----------------------------------------------------------------------------------
def render(report):
    lines = [f'Rig Doctor: {report["status"].upper()} (exit {report["exit_code"]})']
    for item in report['checks']:
        lines.append(f'  [{item["severity"].upper()}] {item["id"]}: {item["summary"]}')
    if report['root_causes']:
        lines.append('Root causes:')
        lines += [f'  {number}. {text}' for number, text in enumerate(report['root_causes'], 1)]
    steps = list(dict.fromkeys(step for item in report['checks'] if item['severity'] != 'ok'
                               for step in item['remediation']))
    if steps:
        lines.append('Remediation:')
        lines += [f'  - {step}' for step in steps]
    lines.append('This checks only the recorded values, not the live host.')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check a recorded rig snapshot (offline, read-only).',
                                     allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--preset', choices=list(PRESETS), help='check a built-in example')
    source.add_argument('--list-presets', action='store_true', help='list the built-in examples')
    source.add_argument('--bundle', metavar='PATH', help='check your own JSON bundle')
    parser.add_argument('--json', action='store_true', help='machine-readable output')
    args = parser.parse_args(argv)
    if args.list_presets:
        described = {name: text for name, (text, _) in PRESETS.items()}
        print(json.dumps(described, indent=2) if args.json
              else '\n'.join(f'{name}: {text}' for name, text in described.items()))
        return 0
    if args.preset:
        report = diagnose(preset(args.preset))
    else:
        try:
            report = diagnose(load_bundle(args.bundle))
        except BundleError as error:
            report = _report([_finding('bundle', 'fail', str(error), 'Give a readable, strict JSON file.')])
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else render(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
