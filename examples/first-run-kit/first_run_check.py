#!/usr/bin/env python3
"""First-run check: is this Garage Audio setup ready to play? Standard library only, no hardware needed.

    python3 examples/first-run-kit/first_run_check.py --list
    python3 examples/first-run-kit/first_run_check.py --scenario healthy_2_1_usb_dac [--json] [--emit-yaml]
    python3 examples/first-run-kit/first_run_check.py --input <my-setup.json> [--json] [--emit-yaml]

It judges the values in a JSON file. It does not look at your host, plays nothing, writes nothing and sends nothing.

One setup (``--input`` takes exactly one; every key is required, and an unknown key is refused):

    description      text, optional
    receiver         expected_sha256: the pin in audio-boot.json; actual_sha256: of the installed file, null if missing
    playback         played_minutes, cap_minutes, cap_reached (true after playback_cap_reached)
    dac              alsa_card_index (null if ``aplay -l`` does not show the DAC), channels (what the DAC has),
                     configured_channels (what the policy says), sample_rate_hz, channel_map {role: channel from 0}
    speaker_mode     "stereo" (roles left, right) or "biamp" (tweeter_left, tweeter_right, woofer_left, woofer_right);
                     with a sub, also the role sub
    tweeter_hpf_hz   high-pass of the tweeters, null if there is none; not judged in stereo mode
    sub              null, or enclosure ("sealed" or "ported"), port_tune_hz (required if ported), subsonic_hpf_hz
                     (null if there is none), delay_ms
    eq               a list of {name, type: peaking | lowshelf | highshelf, freq, gain_db, q}
    limiter          null, or {ceiling_dbfs}

``--emit-yaml`` prints a corrected CamillaDSP starter configuration instead of the report. garage_audio.dsp_linter
checks it first, and nothing is printed unless it has 0 violations and 0 warnings. With ``--json`` it is a field of the
report. The device names are placeholders. DAC channels count from 0 here and in CamillaDSP, and from 1 in
docker-device.json.

Exit status, always about the setup and also with --emit-yaml: 0 if every check passes, 1 if one fails, 2 for a wrong
argument, invalid input, or a layout for which no configuration can be made.
"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from garage_audio.dsp_linter import DspLinterError, lint_dsp_config  # noqa: E402

SCENARIO_FILE = HERE / 'sample_scenarios.json'
SCHEMA = 'garage-audio/first-run-report'
MAX_INPUT_BYTES = 1_000_000

PLAY_CAP_MINUTES = 240
SHELF_Q_MAX = 0.7071
TWEETER_HPF_MIN_HZ = 800.0
SUBSONIC_MIN_HZ, SUBSONIC_RATIO = 18.0, 0.75        # garage_audio/agent_policy_engine.py
DELAY_MS_MAX = 20.0
LIMITER_DBFS = (-12.0, -0.1)
MAX_ALSA_CARD = 31

# What the starter configuration uses.
STARTER_LIMITER_DBFS = -1.0
STARTER_TWEETER_HPF_HZ = 2000.0     # for a missing or refused one: many tweeters need this much
SUB_CROSSOVER_HZ = 80.0
SUB_LEG_DB = -6.02                  # left + right on one output stay at 0 dB

ROLES = {'stereo': ('left', 'right'), 'biamp': ('tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right')}
EQ_TYPES = {'peaking': 'Peaking', 'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
SEVERITIES = ('critical', 'high', 'medium')

# code: (severity, what is checked, remediation steps in order)
CHECKS = {
    'RECEIVER_PIN_MISMATCH': ('high', 'Receiver binary matches its SHA-256 pin', (
        'Find out why the binary changed. If you did not update anything, treat it as a security problem and stop here.',
        'If it was your own update, put the new SHA-256 into receiver_binary_sha256 in /etc/garage-audio/audio-boot.json '
        '(root, mode 0600).',
        'Turn the amplifier down, then restart garage-audio-network.service once. Never add Restart=always.')),
    'DAC_CARD_INVALID': ('high', 'The DAC has an ALSA card index', (
        'Power the DAC, reconnect its USB cable, and look for it with: aplay -l',
        'Compare the card with identity.alsa_card in /etc/garage-audio/docker-device.json.')),
    'DAC_CHANNEL_MISMATCH': ('high', 'Configured channels and roles fit the DAC', (
        'Turn the amplifiers off and disconnect the tweeters before you change any routing.',
        'Set capabilities.channels in /etc/garage-audio/docker-device.json to what the DAC really has.',
        'Give every speaker role its own channel, then prove each jack before you reconnect the tweeters.')),
    'DAC_CHANNEL_OUT_OF_RANGE': ('high', 'Every mapped channel exists on the DAC', (
        'Count the channels from 0 here and from 1 in docker-device.json: channel 0 is output 1.',
        'Move the role to a channel that the DAC has, or use a DAC with more outputs.')),
    'PLAY_CAP_EXCEEDED': ('medium', 'Play cap of 240 minutes not reached', (
        'Nothing is broken: press Play in Spotify to start a new session.',
        'Keep the cap at 240 minutes or less. A pause does not extend it, and nothing may raise it.')),
    'LIMITER_MISSING': ('critical', 'A limiter protects the outputs', (
        'Do not play. Add a Limiter as the last step of every output.',
        'Set its clip_limit to -1.0 dBFS to start with.')),
    'LIMITER_OUT_OF_RANGE': ('critical', 'Limiter ceiling is -12.0 to -0.1 dBFS', (
        'Set clip_limit to a value from -12.0 to -0.1 dBFS; -1.0 is a good start.',)),
    'TWEETER_HPF_MISSING': ('critical', 'Bi-amp tweeters have a high-pass', (
        'Turn the tweeter amplifier off now: bass destroys a tweeter in seconds.',
        'Add a high-pass at the frequency in the data sheet of the tweeter, never below 800 Hz.')),
    'TWEETER_HPF_TOO_LOW': ('critical', 'Tweeter high-pass is at 800 Hz or higher', (
        'Turn the tweeter amplifier off now.',
        'Raise the high-pass to the frequency in the data sheet. 800 Hz is the floor; many tweeters need 2000 Hz or more.')),
    'SUBSONIC_HPF_TOO_LOW': ('critical', 'Ported sub high-pass is at max(18.0, 0.75 x Fb) or higher', (
        'Turn the sub down: below its port tuning (Fb) nothing holds the cone back.',
        'Set the subsonic high-pass to max(18.0, 0.75 x Fb) Hz or higher.')),
    'EQ_BOOST': ('high', 'EQ only cuts (0 dB or less)', (
        'Remove the boost, or set its gain to 0 dB or less. Do not turn it into a cut of the same size.',
        'Cut the peak beside the dip, or move the speaker or the seat.')),
    'SHELF_Q_TOO_HIGH': ('medium', 'Shelf Q is 0.7071 or lower', (
        'Lower the Q of the shelf to 0.7071 or less: a steeper shelf overshoots beside its corner.',)),
    'DELAY_NEGATIVE': ('medium', 'Sub delay is not negative', (
        'Set the sub delay to 0 ms: nothing can play before it arrives.',
        'If the sub is late, delay the other speakers by that amount instead, then measure again.')),
    'DELAY_TOO_LONG': ('medium', 'Sub delay is 20 ms or less', (
        'Measure the distances again: 20 ms is almost 7 m. A larger value is usually a typing or unit error.',
        'Set a delay from 0 to 20 ms.')),
}


class InputError(ValueError):
    """What was asked for or given cannot be used; exit status 2."""


# ---- input ---------------------------------------------------------------------------------------
def _fields(value, label, required, optional=()):
    if not isinstance(value, dict):
        raise InputError(f'{label}: must be an object')
    missing = [key for key in required if key not in value]
    unknown = sorted(set(value) - set(required) - set(optional))
    if missing:
        raise InputError(f'{label}: missing {", ".join(missing)}')
    if unknown:
        raise InputError(f'{label}: unknown {", ".join(map(ascii, unknown[:5]))}')
    return value


def _number(value, label, low, high):
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise InputError(f'{label}: must be a finite number from {low:g} to {high:g}')
    return float(value) + 0.0


def _whole(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise InputError(f'{label}: must be a whole number from {low} to {high}')
    return value


def _optional(check, value, *rest):
    return None if value is None else check(value, *rest)


def _choice(value, label, allowed):
    if type(value) not in (str, int) or value not in allowed:
        raise InputError(f'{label}: must be one of {", ".join(map(str, allowed))}')
    return value


def _sha256(value, label):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise InputError(f'{label}: must be 64 lowercase hex characters')
    return value


def normalize(setup):
    """A checked copy of one setup, or InputError. Unsafe values are not errors here: ``diagnose`` reports them."""
    top = _fields(setup, 'setup', ('receiver', 'playback', 'dac', 'speaker_mode', 'tweeter_hpf_hz', 'sub', 'eq',
                                   'limiter'), ('description',))
    description = top.get('description', '')
    if not isinstance(description, str) or len(description) > 200 or not (description + ' ').isprintable():
        raise InputError('description: must be one line of at most 200 characters')
    receiver = _fields(top['receiver'], 'receiver', ('expected_sha256', 'actual_sha256'))
    playback = _fields(top['playback'], 'playback', ('played_minutes', 'cap_minutes', 'cap_reached'))
    if type(playback['cap_reached']) is not bool:
        raise InputError('playback.cap_reached: must be true or false')
    dac = _fields(top['dac'], 'dac', ('alsa_card_index', 'channels', 'configured_channels', 'sample_rate_hz',
                                      'channel_map'))
    mode = _choice(top['speaker_mode'], 'speaker_mode', tuple(ROLES))
    sub = top['sub']
    if sub is not None:
        _fields(sub, 'sub', ('enclosure', 'port_tune_hz', 'subsonic_hpf_hz', 'delay_ms'))
        ported = _choice(sub['enclosure'], 'sub.enclosure', ('sealed', 'ported')) == 'ported'
        if ported and sub['port_tune_hz'] is None:
            raise InputError('sub.port_tune_hz: is required for a ported sub')
        sub = {'enclosure': sub['enclosure'],
               'port_tune_hz': _optional(_number, sub['port_tune_hz'], 'sub.port_tune_hz', 10, 80),
               'subsonic_hpf_hz': _optional(_number, sub['subsonic_hpf_hz'], 'sub.subsonic_hpf_hz', 1, 80),
               'delay_ms': _number(sub['delay_ms'], 'sub.delay_ms', -1000, 1000)}
    roles = ROLES[mode] + (('sub',) if sub else ())
    channel_map = _fields(dac['channel_map'], 'dac.channel_map', (), ROLES['stereo'] + ROLES['biamp'] + ('sub',))
    if not isinstance(top['eq'], list) or len(top['eq']) > 32:
        raise InputError('eq: must be a list of at most 32 filters')
    eq = []
    for index, band in enumerate(top['eq']):
        label = f'eq[{index}]'
        _fields(band, label, ('name', 'type', 'freq', 'gain_db', 'q'))
        name = band['name']
        if not isinstance(name, str) or not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,39}', name):
            raise InputError(f'{label}.name: must be 1 to 40 letters, digits, - or _, and start with a letter')
        if name in [other['name'] for other in eq]:
            raise InputError(f'{label}.name: {name} is used twice')
        eq.append({'name': name, 'type': _choice(band['type'], f'{label}.type', tuple(EQ_TYPES)),
                   'freq': _number(band['freq'], f'{label}.freq', 10, 20000),
                   'gain_db': _number(band['gain_db'], f'{label}.gain_db', -40, 40),
                   'q': _number(band['q'], f'{label}.q', 0.1, 20)})
    limiter = top['limiter']
    if limiter is not None:
        _fields(limiter, 'limiter', ('ceiling_dbfs',))
        limiter = {'ceiling_dbfs': _number(limiter['ceiling_dbfs'], 'limiter.ceiling_dbfs', -150, 150)}
    return {
        'description': description,
        'receiver': {'expected_sha256': _sha256(receiver['expected_sha256'], 'receiver.expected_sha256'),
                     'actual_sha256': _optional(_sha256, receiver['actual_sha256'], 'receiver.actual_sha256')},
        'playback': {'played_minutes': _number(playback['played_minutes'], 'playback.played_minutes', 0, 1e6),
                     'cap_minutes': _number(playback['cap_minutes'], 'playback.cap_minutes', 1, 1e6),
                     'cap_reached': playback['cap_reached']},
        'dac': {'alsa_card_index': _optional(_whole, dac['alsa_card_index'], 'dac.alsa_card_index', -1, 1000),
                'channels': _whole(dac['channels'], 'dac.channels', 1, 32),
                'configured_channels': _whole(dac['configured_channels'], 'dac.configured_channels', 1, 1000),
                'sample_rate_hz': _choice(dac['sample_rate_hz'], 'dac.sample_rate_hz', SAMPLE_RATES),
                'channel_map': {role: _whole(channel, f'dac.channel_map.{role}', -1000, 1000)
                                for role, channel in channel_map.items()}},
        'roles': roles, 'speaker_mode': mode,
        'tweeter_hpf_hz': _optional(_number, top['tweeter_hpf_hz'], 'tweeter_hpf_hz', 1, 20000),
        'sub': sub, 'eq': eq, 'limiter': limiter}


def _no_constant(name):
    raise InputError(f'not valid JSON: {name} is not a finite number')


def read_json(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_INPUT_BYTES + 1)
    except (OSError, ValueError) as error:
        raise InputError(f'cannot read the input file ({type(error).__name__})') from None
    if len(data) > MAX_INPUT_BYTES:
        raise InputError('the input file is larger than 1 MB')
    try:
        return json.loads(data.decode('utf-8'), parse_constant=_no_constant)
    except InputError:
        raise
    except (ValueError, RecursionError) as error:
        where = f' at line {error.lineno}' if isinstance(error, json.JSONDecodeError) else ''
        raise InputError(f'not valid JSON{where}') from None


def load_scenarios(path=SCENARIO_FILE):
    data = read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get('scenarios'), dict):
        raise InputError('the scenario file has no "scenarios" object')
    return data['scenarios']


# ---- diagnosis -----------------------------------------------------------------------------------
def subsonic_floor_hz(port_tune_hz):
    return max(SUBSONIC_MIN_HZ, round(SUBSONIC_RATIO * port_tune_hz, 9))    # 0.75 * 33.3 is not exactly 24.975


def _dac_results(setup):
    dac, roles = setup['dac'], setup['roles']
    card, count, mapping = dac['alsa_card_index'], dac['channels'], dac['channel_map']
    if card is None:
        yield 'DAC_CARD_INVALID', False, 'ALSA does not show the DAC.'
    else:
        yield 'DAC_CARD_INVALID', 0 <= card <= MAX_ALSA_CARD, f'ALSA card index {card}; valid are 0 to {MAX_ALSA_CARD}.'
    trouble = []
    if dac['configured_channels'] != count:
        trouble.append(f"{dac['configured_channels']} channels are configured, and the DAC has {count}.")
    missing, extra = [role for role in roles if role not in mapping], [role for role in mapping if role not in roles]
    if missing:
        trouble.append(f'No channel for {", ".join(missing)}.')
    if extra:
        trouble.append(f'Roles that this layout does not have: {", ".join(extra)}.')
    if len(set(mapping.values())) != len(mapping):
        trouble.append('Two roles share a channel.')
    yield 'DAC_CHANNEL_MISMATCH', not trouble, ' '.join(trouble) or f'{count} channels, and one for every role.'
    outside = [f'{role} on {channel}' for role, channel in mapping.items() if not 0 <= channel < count]
    yield ('DAC_CHANNEL_OUT_OF_RANGE', not outside,
           (f'Not on this DAC: {", ".join(outside)}; ' if outside else 'Every role is on ')
           + f'channels 0 to {count - 1}' + (' exist.' if outside else '.'))


def _results(setup):
    """(code, True for pass, False for fail or None for not applicable, message) of every check."""
    pin = setup['receiver']
    if pin['actual_sha256'] is None:
        yield 'RECEIVER_PIN_MISMATCH', False, 'The receiver binary is missing.'
    else:
        same = pin['actual_sha256'] == pin['expected_sha256']
        yield 'RECEIVER_PIN_MISMATCH', same, (
            'The hashes are the same.' if same else
            f"Pinned {pin['expected_sha256'][:12]}..., installed {pin['actual_sha256'][:12]}...")
    yield from _dac_results(setup)

    play = setup['playback']
    trouble = []
    if play['cap_minutes'] > PLAY_CAP_MINUTES:
        trouble.append(f"The cap is set to {play['cap_minutes']:.10g} minutes; at most {PLAY_CAP_MINUTES} is allowed.")
    if play['cap_reached'] or play['played_minutes'] > min(play['cap_minutes'], PLAY_CAP_MINUTES):
        trouble.append(f"Playback stopped at its cap: {play['played_minutes']:.10g} minutes played.")
    yield 'PLAY_CAP_EXCEEDED', not trouble, ' '.join(trouble) or (
        f"{play['played_minutes']:.10g} of {play['cap_minutes']:.10g} minutes played.")

    limiter = setup['limiter']
    yield 'LIMITER_MISSING', limiter is not None, 'There is a limiter.' if limiter else 'There is no limiter.'
    if limiter is None:
        yield 'LIMITER_OUT_OF_RANGE', None, 'There is no ceiling to check.'
    else:
        ceiling = limiter['ceiling_dbfs']
        yield 'LIMITER_OUT_OF_RANGE', LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1], f'The ceiling is {ceiling:.10g} dBFS.'

    corner = setup['tweeter_hpf_hz']
    if setup['speaker_mode'] != 'biamp':
        yield 'TWEETER_HPF_MISSING', None, 'Not bi-amped.'
        yield 'TWEETER_HPF_TOO_LOW', None, 'Not bi-amped.'
    elif corner is None:
        yield 'TWEETER_HPF_MISSING', False, 'The tweeters have no high-pass.'
        yield 'TWEETER_HPF_TOO_LOW', None, 'There is no high-pass to check.'
    else:
        yield 'TWEETER_HPF_MISSING', True, 'The tweeters have a high-pass.'
        yield 'TWEETER_HPF_TOO_LOW', corner >= TWEETER_HPF_MIN_HZ, f'The high-pass is at {corner:.10g} Hz.'

    sub = setup['sub']
    if not sub or sub['enclosure'] != 'ported':
        yield 'SUBSONIC_HPF_TOO_LOW', None, 'No ported sub.'
    else:
        corner, floor = sub['subsonic_hpf_hz'], subsonic_floor_hz(sub['port_tune_hz'])
        have = 'There is no high-pass' if corner is None else f'The high-pass is at {corner:.10g} Hz'
        yield ('SUBSONIC_HPF_TOO_LOW', corner is not None and corner >= floor,
               f"{have}; a port tuned to {sub['port_tune_hz']:.10g} Hz needs {floor:.10g} Hz.")

    boosts = [f"{band['name']} {band['gain_db']:+.10g} dB" for band in setup['eq'] if band['gain_db'] > 0]
    yield 'EQ_BOOST', not boosts, f'Boosts: {", ".join(boosts)}.' if boosts else 'No filter boosts.'
    steep = [f"{band['name']} Q {band['q']:.10g}" for band in setup['eq']
             if band['type'] != 'peaking' and band['q'] > SHELF_Q_MAX]
    yield 'SHELF_Q_TOO_HIGH', not steep, f'Too steep: {", ".join(steep)}.' if steep else 'No shelf is too steep.'

    if not sub:
        yield 'DELAY_NEGATIVE', None, 'No sub.'
        yield 'DELAY_TOO_LONG', None, 'No sub.'
    else:
        text = f"The sub delay is {sub['delay_ms']:.10g} ms."
        yield 'DELAY_NEGATIVE', sub['delay_ms'] >= 0, text
        yield 'DELAY_TOO_LONG', sub['delay_ms'] <= DELAY_MS_MAX, text


def diagnose(setup, name='input'):
    """The report on one setup. ``remediation`` lists the failed checks, the most dangerous first."""
    setup = normalize(setup)
    checks = []
    for code, passed, message in _results(setup):
        severity, title, steps = CHECKS[code]
        checks.append({'code': code, 'severity': severity, 'title': title, 'message': message,
                       'status': 'skip' if passed is None else 'pass' if passed else 'fail',
                       'remediation': list(steps) if passed is False else []})
    failed = sorted((check for check in checks if check['status'] == 'fail'),
                    key=lambda check: SEVERITIES.index(check['severity']))
    return {'schema': SCHEMA, 'schema_version': 1, 'scenario': name, 'description': setup['description'],
            'ready_to_play': not failed, 'problem_count': len(failed), 'checks': checks,
            'remediation': [{'priority': number, 'code': check['code'], 'severity': check['severity'],
                             'steps': check['remediation']} for number, check in enumerate(failed, 1)]}


# ---- starter configuration -----------------------------------------------------------------------
def _biquad(kind, **parameters):
    return {'type': 'Biquad', 'parameters': {'type': kind, **parameters}}


def _combo(kind, freq, order):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': order}}


def _channels(setup, changes):
    """{role: DAC channel}; the default order if the given map cannot be used."""
    roles, count, mapping = setup['roles'], setup['dac']['channels'], setup['dac']['channel_map']
    if len(roles) > count:
        raise InputError(f'no starter configuration: this layout needs {len(roles)} outputs, and the DAC has {count}')
    channels = [mapping.get(role, -1) for role in roles]
    if set(mapping) == set(roles) and len(set(channels)) == len(channels) and all(0 <= c < count for c in channels):
        return dict(zip(roles, channels))
    changes.append('channel map replaced by the default order: prove every jack with the tweeters disconnected')
    return {role: index for index, role in enumerate(roles)}


def build_starter(setup):
    """(CamillaDSP configuration, the changes made, options for the linter) with every problem corrected."""
    setup = normalize(setup)
    changes, filters, eq_names = [], {}, []
    channels = _channels(setup, changes)
    count, sub = setup['dac']['channels'], setup['sub']

    for band in setup['eq']:
        if band['gain_db'] > 0:
            changes.append(f"{band['name']}: boost of {band['gain_db']:+.10g} dB removed")
            continue
        q = band['q']
        if band['type'] != 'peaking' and q > SHELF_Q_MAX:
            changes.append(f"{band['name']}: shelf Q {q:.10g} lowered to {SHELF_Q_MAX}")
            q = SHELF_Q_MAX
        eq_names.append('eq_' + band['name'])
        filters[eq_names[-1]] = _biquad(EQ_TYPES[band['type']], freq=band['freq'], gain=band['gain_db'], q=q)

    chains = {role: [] for role in setup['roles']}
    if sub:
        filters['main_highpass'] = _combo('LinkwitzRileyHighpass', SUB_CROSSOVER_HZ, 4)
        filters['sub_lowpass'] = _combo('LinkwitzRileyLowpass', SUB_CROSSOVER_HZ, 4)
        for role in ('left', 'right', 'woofer_left', 'woofer_right'):
            if role in chains:
                chains[role].append('main_highpass')
        if sub['enclosure'] == 'ported':
            corner, floor = sub['subsonic_hpf_hz'], subsonic_floor_hz(sub['port_tune_hz'])
            if corner is None or corner < floor:
                changes.append(f'subsonic high-pass set to {floor:.10g} Hz')
                corner = floor
        else:
            corner = sub['subsonic_hpf_hz']
        if corner is not None:
            filters['sub_subsonic'] = _combo('ButterworthHighpass', corner, 2)
            chains['sub'].append('sub_subsonic')
        delay = min(max(sub['delay_ms'], 0.0), DELAY_MS_MAX)
        if delay != sub['delay_ms']:
            changes.append(f"sub delay {sub['delay_ms']:.10g} ms set to {delay:.10g} ms: measure the alignment again")
        filters['sub_delay'] = {'type': 'Delay', 'parameters': {'delay': delay, 'unit': 'ms'}}
        chains['sub'] += ['sub_lowpass', 'sub_delay']
    if setup['speaker_mode'] == 'biamp':
        corner = setup['tweeter_hpf_hz']
        if corner is None or corner < TWEETER_HPF_MIN_HZ:
            corner = STARTER_TWEETER_HPF_HZ
            changes.append(f'tweeter high-pass set to {corner:.10g} Hz: check the data sheet of the tweeter')
        filters['tweeter_highpass'] = _combo('LinkwitzRileyHighpass', corner, 4)
        filters['woofer_lowpass'] = _combo('LinkwitzRileyLowpass', corner, 4)
        for side in ('left', 'right'):
            chains['tweeter_' + side].append('tweeter_highpass')
            chains['woofer_' + side].append('woofer_lowpass')
    ceiling = setup['limiter']['ceiling_dbfs'] if setup['limiter'] else None
    if ceiling is None or not LIMITER_DBFS[0] <= ceiling <= LIMITER_DBFS[1]:
        changes.append(f'limiter set to {STARTER_LIMITER_DBFS} dBFS')
        ceiling = STARTER_LIMITER_DBFS
    ceiling = min(ceiling, STARTER_LIMITER_DBFS)        # a valid lower ceiling is stricter, so it stays
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}

    def sources(role):
        if role == 'sub':
            return [{'channel': side, 'gain': SUB_LEG_DB, 'inverted': False} for side in (0, 1)]
        return [{'channel': int(role.endswith('right')), 'gain': 0.0, 'inverted': False}]

    routed = sorted(channels.items(), key=lambda item: item[1])
    pipeline = [{'type': 'Filter', 'channels': [0, 1], 'names': eq_names}] if eq_names else []
    pipeline.append({'type': 'Mixer', 'name': 'speakers'})
    pipeline += [{'type': 'Filter', 'channels': [channel], 'names': chains[role] + ['output_limiter']}
                 for role, channel in routed]
    config = {
        'devices': {
            'samplerate': setup['dac']['sample_rate_hz'], 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'mixers': {'speakers': {'channels': {'in': 2, 'out': count},
                                'mapping': [{'dest': channel, 'sources': sources(role)} for role, channel in routed]}},
        'filters': filters, 'pipeline': pipeline}
    options = {'speaker_mode': 'biamp' if setup['speaker_mode'] == 'biamp' else '2.1' if sub else 'stereo'}
    if setup['speaker_mode'] == 'biamp':
        options['tweeter_channels'] = [channels['tweeter_left'], channels['tweeter_right']]
    if sub and sub['enclosure'] == 'ported':
        options.update(ported_sub_channels=[channels['sub']], port_tuning_hz=sub['port_tune_hz'])
    return config, changes, options, routed


def _scalar(value):
    return json.dumps(value, allow_nan=False)


def to_yaml(value, indent=0):
    """Block YAML of dicts, lists and scalars. Lists of scalars go on one line; text is always quoted."""
    pad, lines = ' ' * indent, []
    items = value.items() if isinstance(value, dict) else ((None, item) for item in value)
    for key, item in items:
        if key is None:                                 # a list entry: a mapping that starts on the line of its dash
            lines.append(pad + '- ' + to_yaml(item, indent + 2)[indent + 2:])
        elif isinstance(item, list) and not any(isinstance(entry, (dict, list)) for entry in item):
            lines.append(f'{pad}{key}: [{", ".join(map(_scalar, item))}]')
        elif isinstance(item, (dict, list)):
            lines.append(f'{pad}{key}:\n{to_yaml(item, indent + 2)}')
        else:
            lines.append(f'{pad}{key}: {_scalar(item)}')
    return '\n'.join(lines)


def starter(setup, name='input'):
    """The corrected starter configuration as YAML, with the verdict of the linter; InputError if it is not clean."""
    config, changes, options, routed = build_starter(setup)
    try:
        lint = lint_dsp_config(config, **options)
    except DspLinterError as error:
        raise InputError(f'no starter configuration: {error.message}') from None
    violations, warnings = lint['violations'], lint['warnings']
    if violations or warnings:
        raise InputError('no starter configuration: dsp_linter refuses it: ' + ' '.join(violations + warnings))
    head = [f'Garage Audio first-run starter: {name}',
            'Outputs from 0: ' + ', '.join(f'{channel} {role}' for role, channel in routed),
            f'dsp_linter: {len(violations)} violations, {len(warnings)} warnings',
            *(f'Changed: {change}' for change in changes),
            'Replace both device placeholders. Start with the amplifier turned down.']
    text = ''.join(f'# {line}\n' for line in head) + '---\n' + to_yaml(config) + '\n'
    return {'yaml': text, 'config': config, 'changes': changes,
            'lint': {'violation_count': len(violations), 'warning_count': len(warnings)}}


# ---- output --------------------------------------------------------------------------------------
def format_report(report):
    lines = [f"Garage Audio first-run check: {report['scenario']}"]
    if report['description']:
        lines.append(report['description'])
    lines.append('')
    for check in report['checks']:
        lines.append(f"[{check['status'].upper()}] {check['title']}")
        if check['status'] == 'fail':
            lines.append(f"       {check['code']} ({check['severity']}): {check['message']}")
    if report['remediation']:
        lines += ['', 'Fix these, most dangerous first:']
        for item in report['remediation']:
            lines.append(f"{item['priority']}. {item['code']}")
            lines += [f"   {item['priority']}.{number} {step}" for number, step in enumerate(item['steps'], 1)]
    count = report['problem_count']
    lines += ['', 'READY TO PLAY' if not count else f"NOT READY: {count} problem{'s' if count > 1 else ''}"]
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check whether a Garage Audio setup is ready to play. Read-only.',
                                     epilog='Exit status: 0 ready, 1 not ready, 2 invalid argument or input.',
                                     allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--list', action='store_true', help='list the sample scenarios')
    source.add_argument('--scenario', metavar='NAME', help='check a sample scenario')
    source.add_argument('--input', metavar='FILE', help='check your own setup, a JSON file with one setup')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true', help='print a corrected CamillaDSP starter configuration')
    args = parser.parse_args(argv)
    if args.list and (args.json or args.emit_yaml):
        parser.error('--list takes no other option')
    try:
        if args.list:
            for name, setup in load_scenarios().items():
                print(f"{name}\n    {normalize(setup)['description']}")
            return 0
        if args.scenario is not None:
            scenarios, name = load_scenarios(), args.scenario
            if name not in scenarios:
                raise InputError(f'unknown scenario {ascii(name)}; choose from {", ".join(scenarios)}')
            setup = scenarios[name]
        else:
            setup, name = read_json(args.input), 'input'
            if isinstance(setup, dict) and 'scenarios' in setup:
                raise InputError('--input takes one setup: copy one object out of "scenarios"')
        report = diagnose(setup, name)
        if args.emit_yaml:
            made = starter(setup, name)
            report['starter'] = {key: made[key] for key in ('yaml', 'changes', 'lint')}
    except InputError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
    elif args.emit_yaml:
        print(report['starter']['yaml'], end='')
    else:
        print(format_report(report))
    return 0 if report['ready_to_play'] else 1


if __name__ == '__main__':
    sys.exit(main())
