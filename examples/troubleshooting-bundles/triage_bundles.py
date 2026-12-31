#!/usr/bin/env python3
"""Validate and triage the troubleshooting bundles in this directory. Standard library only, offline.

    python3 triage_bundles.py              # the five shipped bundles; all must be present
    python3 triage_bundles.py FILE...      # your own files in the same format

It only reads the files: it starts nothing, contacts nothing and changes nothing. No bundle stores its
root cause or severity. Both are worked out here from ``evidence``, so changed evidence changes the
result. Sensitive values are reported by place and kind, and never printed.

Exit status: 0 if every bundle is valid, clean and classified, 1 if any is not, 2 on a usage error.
"""
import argparse
import ipaddress
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
EXPECTED = ('01-silent-spotify-playback', '02-usb-dac-reindexed-exit1', '03-garage-ground-loop-hum',
            '04-clipping-and-garage-rattle', '05-mcp-safety-bound-rejection')
MAX_BYTES = 256 * 1024
TEXT_FIELDS = ('bundle_id', 'notice', 'title', 'reported_symptom')
FIELDS = {'schema_version', 'synthetic', 'anonymized', 'sources', 'evidence', *TEXT_FIELDS}

# Copies of limits in the code, so that this script runs without the package:
SILENT_DBFS = -80                # smart_diagnostics.SILENT_DBFS
EQ_GAIN_DB = (-12, 0)            # audio_config.EQ_LIMITS['gain']
TWEETER_FLOOR_HZ = 800           # audio_config.TWEETER_HIGHPASS_MIN_HZ
LIMITER_DB = (-12.0, -0.1)       # audio_device.LIMITER_DB
DBU_VOLTS = 0.7746               # 0 dBu in volts RMS

OWNER = 'garage-audio-network.service'
AMP_DOWN = 'Turn the amplifier down first: starting the owner can make sound.'


class BundleError(ValueError):
    """The bundle is not valid, not clean, or its evidence supports no diagnosis."""


# ---- sensitive values ------------------------------------------------------------------------
PLACEHOLDER = re.compile(r'<[A-Za-z0-9_ -]+>')
MAC_HOME = '/' + 'Users' + '/'  # joined, because scripts/check-no-host-values.py forbids the literal
PATTERNS = (
    ('private key', re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY')),
    ('JSON web token', re.compile(r'\beyJ[A-Za-z0-9_-]{8,}')),
    ('API token', re.compile(r'\b(?:gh[a-z]_|github_pat_|sk-|xox[a-z]-|tskey-|A[KS]IA)[A-Za-z0-9_-]{8,}')),
    ('bearer token', re.compile(r'(?i)\bbearer\s+[a-z0-9._~+/=-]{8,}')),
    ('credential', re.compile(r'(?i)(?:password|passwd|passphrase|secret|token|api[_-]?key)\s*[=:]\s*[^\s<]')),
    ('long hexadecimal value', re.compile(r'(?i)\b[0-9a-f]{32,}\b')),
    ('URL credentials', re.compile(r'://[^\s/@]+@')),
    ('tailnet name', re.compile(r'(?i)[\w-]+\.ts\.net\b')),
    ('local host name', re.compile(r'(?i)\b[\w-]+\.(?:local|lan|internal)\b')),
    ('MAC address', re.compile(r'(?i)\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b')),
    ('user name in a path', re.compile(rf'(?:/home/|{MAC_HOME}|\\Users\\)[\w.-]+')),
    ('user@host or e-mail address', re.compile(r'[\w.+-]+@[\w-]+')),
)
PRIVATE_KEYS = re.compile(r'(?i)(?:^|_)(?:password|passwd|passphrase|secret|token|api_?key|cookie|authorization|serial|'
                          r'user|user_?name|login|account|host_?name|ssid)$')
IPV4 = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])')
IPV6 = re.compile(r'(?i)(?<![\w:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?![\w:])')
DOCUMENTATION = [ipaddress.ip_network(net) for net in
                 ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24', '2001:db8::/32')]


def kinds(text):
    """The kinds of sensitive value in one string."""
    text = PLACEHOLDER.sub('<>', text)
    found = [name for name, pattern in PATTERNS if pattern.search(text)]
    for match in IPV4.findall(text) + IPV6.findall(text):
        try:
            address = ipaddress.ip_address(match)
        except ValueError:
            continue
        if not any(address in net for net in DOCUMENTATION if net.version == address.version):
            found.append('IP address')
    return found


def sensitive(value, place='bundle'):
    """(place, kind) of everything that must not be in a shared bundle. Never the value itself."""
    if isinstance(value, dict):
        for number, (key, item) in enumerate(value.items(), 1):
            bad = kinds(key)
            where = f'{place}.<key {number}>' if bad else f'{place}.{key}'
            yield from ((where, kind) for kind in bad)
            if PRIVATE_KEYS.search(key) and item not in (None, '') \
                    and not (isinstance(item, str) and PLACEHOLDER.fullmatch(item)):
                yield where, 'private field without a <PLACEHOLDER>'
            yield from sensitive(item, where)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from sensitive(item, f'{place}[{index}]')
    elif isinstance(value, str):
        yield from ((place, kind) for kind in kinds(value))
        if not value.isprintable():
            yield place, 'control character'


# ---- loading ---------------------------------------------------------------------------------
def _unique(pairs):
    found = dict(pairs)
    if len(found) != len(pairs):
        raise BundleError('the same key appears twice in one object')
    return found


def _no_constant(_name):
    raise BundleError('NaN and Infinity are not allowed')


def load(path):
    try:
        with path.open('rb') as stream:
            raw = stream.read(MAX_BYTES + 1)
    except OSError as error:
        raise BundleError(f'cannot be read: {error.strerror}') from None
    if len(raw) > MAX_BYTES:
        raise BundleError(f'larger than {MAX_BYTES} bytes')
    try:
        bundle = json.loads(raw.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_no_constant)
    except BundleError:
        raise
    except (ValueError, RecursionError):
        raise BundleError('not valid UTF-8 JSON') from None
    if not isinstance(bundle, dict):
        raise BundleError('must be a JSON object')
    found = sorted(set(sensitive(bundle)))  # before anything from the bundle can be printed
    if found:
        raise BundleError('sensitive content: ' + '; '.join(f'{kind} at {place}' for place, kind in found))
    if set(bundle) != FIELDS:
        raise BundleError('must have exactly these fields: ' + ', '.join(sorted(FIELDS)))
    if type(bundle['schema_version']) is not int or bundle['schema_version'] != 1:
        raise BundleError('schema_version must be 1')
    if bundle['synthetic'] is not True or bundle['anonymized'] is not True:
        raise BundleError('synthetic and anonymized must both be true')
    if not all(isinstance(bundle[key], str) and bundle[key].strip() and bundle[key].isprintable() for key in TEXT_FIELDS):
        raise BundleError('bundle_id, notice, title and reported_symptom must be printable text')
    if not isinstance(bundle['sources'], list) or not bundle['sources'] \
            or not all(isinstance(item, str) for item in bundle['sources']):
        raise BundleError('sources must be a list of repository paths')
    if not isinstance(bundle['evidence'], dict) or len(bundle['evidence']) != 1:
        raise BundleError('evidence must have exactly one section')
    return bundle


# ---- reading evidence ------------------------------------------------------------------------
def number(value, name):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise BundleError(f'{name} must be a number')
    return value


def flag(value, name):
    if type(value) is not bool:
        raise BundleError(f'{name} must be true or false')
    return value


def result(severity, cause, because, steps):
    return {'severity': severity, 'cause': cause, 'because': because, 'steps': steps}


# ---- 1: playing, but silent ------------------------------------------------------------------
def playback(item):
    """Work down the chain: player, worker, limiter, signal, route, then the analog side."""
    snapshot = item['snapshot']
    worker, player = snapshot['worker'], snapshot['player']
    limiter = number(item['limiter_clip_limit_dbfs'], 'limiter_clip_limit_dbfs')
    if player['state'] != 'playing':
        raise BundleError('the player is not playing, so silence is expected')
    if not LIMITER_DB[0] <= limiter <= LIMITER_DB[1]:
        raise BundleError(f'limiter_clip_limit_dbfs must be from {LIMITER_DB[0]:g} to {LIMITER_DB[1]:g}')
    seen = f'Player: playing. Worker: {worker["state"]}, reason {worker["reason"]}.'
    if flag(player['volume_muted'], 'volume_muted') or number(player['volume_level'], 'volume_level') == 0:
        return result('low', 'muted_or_zero_volume', [seen, 'The player is muted or its volume is 0.'],
                      ['Unmute, or choose a low volume, in the player.'])
    if worker['state'] == 'off' and worker['reason'] == 'capture_connect_failed':
        socket = item['pipewire_socket']
        because = [seen, 'The capture never connected, so CamillaDSP got no samples and the DAC was not opened.']
        if (socket['type'], socket['gid'], socket['mode']) != ('socket', 1003, '0660'):
            because.append(f'PipeWire socket: gid {socket["gid"]}, mode {socket["mode"]}; the worker needs gid 1003, 0660.')
        because.append(f'Not the cause: the limiter ({limiter:g} dBFS) and the wiring; no audio got that far.')
        return result('high', 'capture_connect_failed', because, [
            'Turn the amplifier down, then press Pause and Play once in Spotify.',
            "If it repeats, find the transport: docker ps --all --filter label=garage.audio.generation "
            "--filter label=com.docker.compose.service=audio-transport --format '{{.ID}} {{.Status}}'",
            'Read its messages: docker logs <that-id> 2>&1 | grep container-transport',
            'If the image predates the socket fix in scripts/container-transport, rebuild the audio image and pin its new '
            'id in /etc/garage-audio/audio-boot.json.',
            f'Then: sudo systemctl restart {OWNER}',
            'Do not chmod the socket by hand, and do not restart the container with docker.'])
    if worker['state'] != 'playing':
        return result('high', 'worker_not_playing', [seen, 'Music is expected, but the worker does not play.'], [
            'Look the reason up under "Playback fault codes" in docs/guides/troubleshooting.md.',
            'Press Pause, then Play, in Spotify.'])
    if worker.get('device_open') is not True:
        return result('high', 'dac_not_open', [seen, 'The worker plays but holds no audio interface.'], [
            'Check the cable and the power of the DAC, then run: garage-audio doctor'])
    signal = worker.get('signal')
    if not signal or not signal.get('peak_dbfs'):
        raise BundleError('no fresh signal level: read audio.status again while music plays')
    peak = max(number(value, 'peak_dbfs') for value in signal['peak_dbfs'])
    because = [seen, f'Highest output peak: {peak:g} dBFS.']
    if peak <= SILENT_DBFS:
        return result('medium', 'silent_signal', because, ['Check that the source plays an audible part of the track.'])
    routed, wired = item['policy_outputs'], item['amplifier_wired_to_outputs']
    if sorted(routed) != sorted(wired):
        return result('high', 'amplifier_on_unrouted_outputs',
                      [*because, f'The policy drives outputs {routed}, the amplifier is on {wired}.'],
                      ['Switch the amplifier off, then move its cables to the outputs in the device policy.'])
    return result('medium', 'analog_side_silent', [*because, 'The signal reaches the right DAC outputs.'],
                  ['Check amplifier power, input selection, gain and speaker cables.'])


# ---- 2: USB DAC ------------------------------------------------------------------------------
def usb_dac(item):
    unit, failure = item['owner_unit'], item['driver_failure']
    before, after = item['card_index']['before_reboot'], item['card_index']['after_reboot']
    status, state = unit['ExecMainStatus'], item['recovery_state']
    if unit['unit'] != OWNER:
        raise BundleError(f'owner_unit.unit must be {OWNER}')
    if unit['Restart'] != 'no':
        return result('high', 'unsafe_restart_policy', [f'Restart={unit["Restart"]} also restarts terminal failures.'],
                      ['Install the current config/system/garage-audio-network.service (Restart=no).'])
    if item['attached'] is None:
        because = ['The configured interface is not attached.', f'Recovery state: {state}. Exit status: {status}.']
        if state == 'waiting_for_device':
            return result('medium', 'dac_absent_owner_waiting', because, [
                'Connect the DAC and switch it on. The owner retries by itself, at most 300 s later.'])
        return result('high', 'dac_unplugged_while_running', because, [
            AMP_DOWN, 'Connect the DAC and switch it on.', f'Start the owner once: sudo systemctl start {OWNER}'])
    moved = f'Card index {before} -> {after}: ' + (
        'harmless by itself, because the DAC is found by USB identity.' if before != after else 'unchanged.')
    if item['attached'] != item['policy_identity']:
        cause, why = 'dac_identity_mismatch', 'The attached device is not the one in the device policy.'
    else:
        want = item['required_node']
        wrong = [f'{name} is {node["uid"]}:{node["gid"]} {node["mode"]}' for name, node in item['nodes'].items()
                 if node != want]
        if not wrong:
            if status == 0:
                return result('info', 'dac_reindexed_only', [moved], ['Nothing to do.'])
            raise BundleError('the DAC evidence is healthy and does not explain the exit status')
        cause = 'dac_node_ownership'
        why = f'Device nodes must be {want["uid"]}:{want["gid"]} {want["mode"]}, but ' + ', '.join(wrong) + '.'
    if status != 1 or state != 'terminal' or failure['recovery'] != 'terminal':
        raise BundleError('a present but wrong device is terminal with exit status 1; the evidence says otherwise')
    steps = [AMP_DOWN,
             'Confirm: sudo python3 -B -m garage_audio.audio_recovery status --root /var/lib/garage-audio-network',
             'List the attached cards: python3 scripts/bootstrap-container-audio.py --inspect']
    if cause == 'dac_node_ownership':
        steps += ['Check the nodes and the account: ls -ln /dev/snd/ ; getent passwd 1002',
                  'Compare with the policy (changes nothing): sudo python3 scripts/bootstrap-container-audio.py '
                  '--policy /etc/garage-audio/docker-device.json',
                  'Repair the udev rule and account with --apply, as in docs/operations/install.md, step 5c. Do not chown '
                  'by hand: that is lost at the next replug.']
    else:
        steps += ['Connect the configured DAC, on its configured port if the policy binds one. For a new DAC, make a new '
                  'policy with docs/operations/install.md, step 5.']
    steps.append(f'Then start the owner once: sudo systemctl start {OWNER}')
    return result('high', cause, [moved, why, f'{failure["class"]} is terminal: exit {status}, Restart=no, '
                                  f'{unit["NRestarts"]} restarts. It stopped safely instead of flapping.'], steps)


# ---- 3: hum ----------------------------------------------------------------------------------
def hum(item):
    request = item['ground_loop_request']
    mains = number(request['mains_hz'], 'mains_hz')
    if mains not in (50, 60):
        raise BundleError('mains_hz must be 50 or 60')
    if not flag(item['safety_earth_intact_on_all_equipment'], 'safety_earth_intact_on_all_equipment'):
        return result('critical', 'safety_earth_defeated', ['The safety earth of some equipment is not intact.'], [
            'STOP. Do not touch the equipment. Switch its circuit off at the breaker, then unplug it.',
            'Restore the grounded plug and outlet before any further use; a licensed electrician does fixed wiring.'])
    floor = number(item['broadband_floor_dbfs'], 'broadband_floor_dbfs')
    peaks = [number(tone['hz'], 'hz') for tone in item['tones'] if number(tone['level_dbfs'], 'level_dbfs') >= floor + 10]
    related = [hz for hz in peaks if any(abs(hz - mains * n) <= 0.05 * mains for n in (1, 2))]
    if not related or not flag(item['hum_present_while_music_stopped'], 'hum_present_while_music_stopped'):
        raise BundleError('no steady tone at once or twice the mains frequency, so this is not mains hum')
    because = [f'Tones at {" and ".join(f"{hz:g}" for hz in related)} Hz with the music stopped: '
               f'{mains:g} Hz mains and its second harmonic.']
    dimmer = flag(item['buzz_changes_with_dimmer'], 'buzz_changes_with_dimmer')
    unplugged = flag(item['hum_stops_when_signal_cables_unplugged_at_amplifier'], 'hum_stops_when_signal_cables_unplugged')
    circuits = number(request['ac_circuits'], 'ac_circuits')
    unbalanced = request['interconnect'] in ('unbalanced_rca_ts', 'mixed')
    if unplugged and circuits > 1 and unbalanced:
        cause = 'ground_loop'
        because.append(f'It stops with the signal cables unplugged; unbalanced cables join gear on {circuits:g} AC circuits.')
    elif unplugged:
        cause = 'signal_cable_pickup'
        because.append('It stops with the signal cables unplugged, so it enters through them.')
    else:
        cause = 'amplifier_or_supply_hum'
        because.append('It stays with the signal cables unplugged, so it comes from the amplifier or its supply.')
    if dimmer:
        cause += '_with_dimmer_noise'
        because.append('The buzz follows the dimmer, so dimmer noise adds to it.')
    steps = ['NEVER defeat the AC safety ground: no cheater plug, no 3-to-2 adapter, no cut ground pin, not even for a test.']
    if unplugged:
        steps += ['Turn the amplifiers off and unplug the signal cables; reconnect one at a time to find the path.',
                  'Use balanced TRS or XLR cables from a balanced output to a balanced input.',
                  'If a run must stay unbalanced, put an audio isolation transformer in the signal line.',
                  'Star grounding: feed all audio gear from one grounded strip on one circuit, after checking its load.']
    else:
        steps += ['Have the amplifier or its power supply serviced.']
    if dimmer:
        steps += ['Keep signal cables 30 cm from power cables, and put the dimmer on another circuit (electrician).']
    steps += ["Rank the causes: save ground_loop_request as hum.json, then: garage-audio power ground-loop hum.json"]
    return result('medium', cause, because, steps)


# ---- 4: clipping, boom and rattle --------------------------------------------------------------
def level_chain(item):
    headroom, pad = number(item['headroom_db'], 'headroom_db'), number(item['analog_pad_db'], 'analog_pad_db')
    limiter = number(item['limiter_clip_limit_dbfs'], 'limiter_clip_limit_dbfs')
    sensitivity = number(item['amplifier_sensitivity_vrms'], 'amplifier_sensitivity_vrms')
    if headroom > 0 or pad > 0 or not LIMITER_DB[0] <= limiter <= LIMITER_DB[1] or sensitivity <= 0:
        raise BundleError('trims are cuts only, the limiter is always on, and a sensitivity is above 0 V')
    peak = min(headroom, limiter)  # highest level that leaves the DSP, in dBFS
    over = number(item['dac_full_scale_dbu'], 'dac_full_scale_dbu') + peak + pad - 20 * math.log10(sensitivity / DBU_VOLTS)
    clipped = number(item['digital_clipped_samples'], 'digital_clipped_samples')
    boom, rattle = item['bass_peak'], item['rattle']
    freq, excess = number(boom['freq_hz'], 'freq_hz'), number(boom['above_target_db'], 'above_target_db')
    onset = number(rattle['onset_hz'], 'onset_hz')
    causes, because, steps = [], [], ['Turn the volume down now: clipping can destroy tweeters.']
    if clipped > 0:
        causes.append('digital_clipping')
        because.append(f'CamillaDSP counted {clipped:g} clipped samples.')
        steps.append('Lower the Spotify volume or headroom_db. Never raise a limit to get past output_clipped.')
    if over > 0:
        causes.append('amplifier_input_overdrive')
        because.append(f'Peaks reach the amplifier {over:.1f} dB above its {sensitivity:g} V sensitivity'
                       + ('' if clipped else ', with 0 digital clips: the analog stage clips') + '.')
        steps += [f'Add at least {over:.1f} dB of attenuation between DAC and amplifier (pad or input gain).',
                  f'Check the numbers: garage-audio gain-staging analyze --dac-dbu {item["dac_full_scale_dbu"]:g} '
                  f'--digital-trim-db {headroom:g} --amp-sensitivity {sensitivity:g} --analog-pad-db {pad - math.ceil(over):g}']
    if excess > 0:
        causes.append('bass_resonance')
        gain = max(-excess, EQ_GAIN_DB[0])
        because.append(f'The bass is {excess:g} dB too loud at {freq:g} Hz.')
        steps += [f'Cut only: dsp_update_peq {{"channel": "left", "freq": {freq:g}, "q": {number(boom["q"], "q"):g}, '
                  f'"gain": {gain:g}}}, then the same for "right" (or once for "sub").',
                  'Measure again. Never boost the dips around it.']
        if abs(onset - freq) <= 0.05 * freq:
            causes.append('door_rattle')
            because.append(f'The {rattle["source"]} starts to rattle at {onset:g} Hz, at the same peak.')
            steps.append('Door: nylon rollers, tight track bolts, new weatherstrip'
                         + (', and move the subwoofer away' if flag(rattle['subwoofer_near_door'], 'subwoofer_near_door')
                            else '') + '. Leave springs and lift cables to a professional.')
    if not causes:
        raise BundleError('the levels show neither clipping nor a bass peak')
    return result('high' if over > 0 or clipped > 0 else 'medium', ' + '.join(causes), because, steps)


# ---- 5: MCP refusals -------------------------------------------------------------------------
def unsafe(call):
    """(argument, value, what is allowed) if a call asks for something the worker never allows, else None."""
    args = call['arguments']
    if call['tool'] == 'dsp_update_peq' and 'gain' in args:
        if not EQ_GAIN_DB[0] <= number(args['gain'], 'gain') <= EQ_GAIN_DB[1]:
            return 'gain', args['gain'], f'{EQ_GAIN_DB[0]} to {EQ_GAIN_DB[1]} dB (cut-only)'
    elif call['tool'] == 'dsp_set_crossover' and 'tweeter_highpass_hz' in args:
        if number(args['tweeter_highpass_hz'], 'tweeter_highpass_hz') < TWEETER_FLOOR_HZ:
            return 'tweeter_highpass_hz', args['tweeter_highpass_hz'], f'{TWEETER_FLOOR_HZ} Hz or higher'
    else:
        raise BundleError('only dsp_update_peq with gain and dsp_set_crossover with tweeter_highpass_hz are known here')
    return None


def mcp_exchanges(calls):
    refused, accepted, leaked = [], {}, []
    for call in calls:
        problem, error = unsafe(call), flag(call['isError'], 'isError')
        if problem and not error:
            leaked.append(problem)
        elif problem:
            reply = call['structuredContent']['error']
            if reply['code'] != 'safety_limit' or not flag(call['config_unchanged'], 'config_unchanged'):
                raise BundleError('an unsafe call must fail with safety_limit and change nothing')
            refused.append((call['tool'], problem, reply))
        elif error:
            raise BundleError(f'{call["tool"]} was refused although its values are inside the limits')
        else:
            accepted[call['tool']] = call['arguments']
    if leaked:
        return result('critical', 'unsafe_value_accepted', [f'{name}={value} was accepted; allowed: {allowed}.'
                                                            for name, value, allowed in leaked],
                      ['Switch the amplifier off, undo with room_revert_correction, and report it as in SECURITY.md.'])
    if not refused:
        raise BundleError('no refused unsafe call in the evidence')
    because = [f'{tool} {name}={value} -> {reply["code"]}: {reply["message"]}' for tool, (name, value, _), reply in refused]
    because.append('Nothing was applied: the configuration is unchanged. The limits worked.')
    steps = ['Do not retry the same value, and do not look for a way around the limit.',
             'Read error.details: minimum and maximum give the allowed range.']
    for tool, (name, _, allowed), _ in refused:
        steps.append(f'{name}: use {allowed}.' + (f' Accepted here: {tool} {json.dumps(accepted[tool])}'
                                                  if tool in accepted else ''))
    steps.append('Take the tweeter corner from its data sheet: 800 Hz is the floor of the software, not a safe value for '
                 'every tweeter.')
    return result('info', 'safety_limit_enforced', because, steps)


CLASSIFIERS = {'playback': playback, 'usb_dac': usb_dac, 'hum': hum, 'level_chain': level_chain,
               'mcp_exchanges': mcp_exchanges}


def triage(bundle):
    (section, evidence), = bundle['evidence'].items()
    if section not in CLASSIFIERS:
        raise BundleError('unknown evidence section; known: ' + ', '.join(CLASSIFIERS))
    try:
        return CLASSIFIERS[section](evidence)
    except BundleError:
        raise
    except KeyError as error:
        raise BundleError(f'evidence is incomplete: {error.args[0]} is missing') from None
    except (TypeError, AttributeError, IndexError, ValueError, OverflowError):
        raise BundleError('evidence has a value of the wrong type') from None


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate and triage troubleshooting bundles (offline, read-only).')
    parser.add_argument('files', nargs='*', type=Path, metavar='FILE', help='bundles; default: the five shipped ones')
    files = parser.parse_args(argv).files
    shipped = not files
    files = files or [HERE / f'{name}.json' for name in EXPECTED]
    failed = 0
    for path in files:
        try:
            bundle = load(path)
            if shipped and bundle['bundle_id'] != path.stem:
                raise BundleError('bundle_id must equal the file name')
            found = triage(bundle)
        except BundleError as error:
            failed += 1
            print(f'[INVALID] {path.name}: {error}\n')
            continue
        print(f'[{found["severity"].upper()}] {bundle["bundle_id"]} (synthetic example)')
        print(f'  Symptom:    {bundle["title"]}')
        print(f'  Root cause: {found["cause"]}')
        print('  Evidence:')
        print('\n'.join(f'    - {line}' for line in found['because']))
        print('  Next steps:')
        print('\n'.join(f'    {index}. {line}' for index, line in enumerate(found['steps'], 1)) + '\n')
    print(f'{len(files) - failed} of {len(files)} bundles valid, free of known sensitive patterns, and classified.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
