#!/usr/bin/env python3
"""Would this Music Assistant / Spotify Connect boot contract be safe to start?

Read-only and standard library only: no network, no hardware, no file writes, no audio, and nothing is applied.

  python3 examples/audio-boot-verify-kit/verify_boot_contract.py                 # every sample, same as --all
  python3 examples/audio-boot-verify-kit/verify_boot_contract.py --list
  python3 examples/audio-boot-verify-kit/verify_boot_contract.py --sample stereo_2ch_spotify_connect_pinned_valid
  python3 examples/audio-boot-verify-kit/verify_boot_contract.py --contract-file my-contract.json --json
  python3 examples/audio-boot-verify-kit/verify_boot_contract.py --sample active_biamp_4ch_ma_pinned_valid --emit-safe-yaml

A contract is a review sheet: one JSON object with the facts that decide whether a start is safe. It is not
audio-boot.json, and this script never reads your host: you write down what you observed.

Exit status of --sample and --contract-file: 0 valid; 1 the receiver differs from its SHA-256 pin (terminal stop);
2 refused, unsafe, malformed or a usage error. A contract that is unsafe as well as mismatched is refused with 2.
--all exits 0 if every sample gives its documented result, the blocked and unsafe ones included, and otherwise 2.

The generated CamillaDSP YAML is a starting point with placeholder devices. A pass is not a permission to play loud:
nothing here knows your drivers, your amplifier or your volume.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

SAMPLES = HERE / 'sample_boot_contracts.json'
SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 64 * 1024
VALID, MISMATCH, REFUSED = 'CONTRACT_VALID', 'RECEIVER_SHA256_MISMATCH_TERMINAL_STOP', 'CONTRACT_REFUSED'
EXIT_CODES = {VALID: 0, MISMATCH: 1, REFUSED: 2}

BOOT_MODE, DEVICE_MODE = '0600', '0444'
PLAY_MINUTES = (1, 240)
LIMITER_DBFS = (-12.0, -0.1)
PORT_TUNING_HZ = (10.0, 60.0)
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE, SUBSONIC_MAX_HZ = 18.0, 0.75, 60.0
TWEETER_HPF_HZ = (800.0, 10_000.0)
CROSSOVER_HZ = 80
LABELS = {'stereo': ('main_left', 'main_right'), '2.1': ('main_left', 'main_right', 'sub'),
          'biamp': ('tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right')}
SOURCES = ('spotify_connect', 'music_assistant', 'airplay', 'local_library')
REQUIRED = ('audio_boot_json_mode', 'docker_device_json_mode', 'receiver_binary_sha256', 'observed_receiver_sha256',
            'systemd_restart', 'max_play_minutes', 'limiter_dbfs', 'output_channels', 'speaker_mode',
            'streaming_source')
OPTIONAL = ('ported_sub', 'fb_hz', 'subsonic_hpf_hz', 'tweeter_hpf_hz')
WRAPPER = {'contract', 'name', 'description', 'expected'}
REFUSED_FLAGS = {
    '--bypass-sha256-pin': 'the pin is the only proof that the receiver is the one you accepted',
    '--allow-restart-always': 'a restart loop would hide a terminal security stop',
    '--allow-exceed-play-cap': 'the standing play cap is 240 minutes, and no option raises it'}
OPERATOR_STEPS = (
    'Leave the service stopped. Never auto-restart it, and keep the journal.',
    'Find out why the binary changed. An unexplained change is a possible compromise.',
    'Verify the provenance and version of the new binary, with a hash from its publisher and not from this host.',
    'Then either update the pin deliberately, or roll back to the previously pinned binary.',
    'Verify the contract again, turn the amplifier down, and start once by hand.')


class ContractError(ValueError):
    """An input that cannot be read as a contract."""


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError(f'the key {key!r} is given twice')
        result[key] = value
    return result


def _no_constant(name):
    raise ContractError(f'{name} is not a number')


def read_json(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ContractError(f'larger than {MAX_INPUT_BYTES} bytes')
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_no_constant)
    except OSError as error:
        raise ContractError(f'cannot read the file: {error.strerror}') from None
    except ContractError:
        raise
    except (ValueError, RecursionError) as error:
        raise ContractError(f'not valid JSON: {error}') from None


def load_samples():
    return read_json(SAMPLES)['samples']


def load_contract(path):
    """One contract, given as the object itself or as {"contract": {...}}."""
    value = read_json(path)
    if isinstance(value, dict) and 'contract' in value:
        if unknown := sorted(set(value) - WRAPPER):
            raise ContractError('unknown keys beside "contract": ' + ', '.join(map(repr, unknown)))
        value = value['contract']
    if not isinstance(value, dict):
        raise ContractError('a contract is one JSON object')
    return value


# ---- checks --------------------------------------------------------------------------------------
def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _within(value, limits):
    return _is_number(value) and limits[0] <= value <= limits[1]


def _is_sha256(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _shown(value):
    text = json.dumps(value)
    return text if len(text) <= 60 else text[:57] + '...'


def check_contract(contract):
    """[(check, passed, detail)] for a contract, without the lint of the generated configuration."""
    if not isinstance(contract, dict):
        return [('fields', False, 'a contract is one JSON object')]
    missing = [key for key in REQUIRED if key not in contract]
    unknown = sorted(set(contract) - set(REQUIRED) - set(OPTIONAL))
    if missing or unknown:
        parts = [f'{label}: ' + ', '.join(map(str, keys))
                 for label, keys in (('missing', missing), ('unknown', unknown)) if keys]
        return [('fields', False, '; '.join(parts))]
    checks = [('fields', True, 'all required fields, no unknown ones')]

    def add(name, passed, good, bad):
        checks.append((name, bool(passed), good if passed else bad))

    def equals(name, wanted, why):
        value = contract[name]
        add(name, isinstance(value, str) and value == wanted, wanted, f'{_shown(value)}, but must be "{wanted}": {why}')

    equals('audio_boot_json_mode', BOOT_MODE, 'only root may read or change the pins')
    equals('docker_device_json_mode', DEVICE_MODE, 'everyone may read the DAC policy and nobody may write it')
    pin, observed = contract['receiver_binary_sha256'], contract['observed_receiver_sha256']
    for name, value in (('receiver_binary_sha256', pin), ('observed_receiver_sha256', observed)):
        add(name, _is_sha256(value), '64 lowercase hex characters', 'must be exactly 64 lowercase hex characters')
    if _is_sha256(pin) and _is_sha256(observed):
        add('receiver_sha256_match', pin == observed, 'the receiver is the pinned one',
            f'PermissionError: the receiver binary differs from its pin (pinned {pin[:12]}..., '
            f'observed {observed[:12]}...)')
    equals('systemd_restart', 'no', 'any other value can hide a terminal security stop behind a restart loop')
    minutes = contract['max_play_minutes']
    add('max_play_minutes', type(minutes) is int and _within(minutes, PLAY_MINUTES),
        f'{_shown(minutes)} min, at most {PLAY_MINUTES[1]}',
        f'{_shown(minutes)}, but must be a whole number from {PLAY_MINUTES[0]} to {PLAY_MINUTES[1]}: '
        'the standing play cap is 4 hours')
    limiter = contract['limiter_dbfs']
    add('limiter_dbfs', _within(limiter, LIMITER_DBFS), f'{_shown(limiter)} dBFS',
        f'{_shown(limiter)}, but must be a number from {LIMITER_DBFS[0]} to {LIMITER_DBFS[1]} dBFS')

    mode, channels = contract['speaker_mode'], contract['output_channels']
    known = isinstance(mode, str) and mode in LABELS
    add('speaker_mode', known, str(mode), f'{_shown(mode)}, but must be one of ' + ', '.join(LABELS))
    if known:
        wanted = list(range(len(LABELS[mode])))
        add('output_channels', isinstance(channels, list) and all(type(item) is int for item in channels)
            and channels == wanted, f'{len(wanted)} outputs for {mode}',
            f'{_shown(channels)}, but {mode} needs {wanted}')
    source = contract['streaming_source']
    add('streaming_source', isinstance(source, str) and source in SOURCES, str(source),
        f'{_shown(source)}, but must be one of ' + ', '.join(SOURCES))

    ported = contract.get('ported_sub', False)
    port_keys = [key for key in ('fb_hz', 'subsonic_hpf_hz') if key in contract]
    if type(ported) is not bool:
        add('subsonic_hpf_hz', False, '', 'ported_sub must be true or false')
    elif ported:
        fb, subsonic = contract.get('fb_hz'), contract.get('subsonic_hpf_hz')
        if mode != '2.1':
            add('subsonic_hpf_hz', False, '', 'ported_sub needs the speaker mode 2.1')
        elif not _within(fb, PORT_TUNING_HZ):
            add('subsonic_hpf_hz', False, '',
                f'fb_hz must be a number from {PORT_TUNING_HZ[0]:g} to {PORT_TUNING_HZ[1]:g} Hz')
        else:
            floor = max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * fb)
            add('subsonic_hpf_hz', _within(subsonic, (floor, SUBSONIC_MAX_HZ)),
                f'{_shown(subsonic)} Hz, at least {floor:g} Hz for a port at {fb:g} Hz',
                f'{_shown(subsonic)}, but must be a number from {floor:g} to {SUBSONIC_MAX_HZ:g} Hz '
                f'for a port at {fb:g} Hz')
    elif port_keys:
        add('subsonic_hpf_hz', False, '', ' and '.join(port_keys) + ' given without "ported_sub": true')
    tweeter = contract.get('tweeter_hpf_hz')
    if mode == 'biamp':
        add('tweeter_hpf_hz', _within(tweeter, TWEETER_HPF_HZ), f'{_shown(tweeter)} Hz',
            f'{_shown(tweeter)}, but bi-amp needs a tweeter high-pass from {TWEETER_HPF_HZ[0]:g} to '
            f'{TWEETER_HPF_HZ[1]:g} Hz')
    elif 'tweeter_hpf_hz' in contract:
        add('tweeter_hpf_hz', False, '', 'only valid with the speaker mode biamp')
    return checks


# ---- CamillaDSP ----------------------------------------------------------------------------------
def lint_options(contract):
    """What the linter has to know about the speakers."""
    options = {'speaker_mode': contract['speaker_mode']}
    if contract['speaker_mode'] == 'biamp':
        options['tweeter_channels'] = ['tweeter_left', 'tweeter_right']
    if contract.get('ported_sub'):
        options.update(ported_sub_channels=['sub'], port_tuning_hz=contract['fb_hz'])
    return options


def safe_yaml(contract):
    """The CamillaDSP configuration of a contract that passed: only cuts, and the limiter last on every output."""
    mode, labels = contract['speaker_mode'], LABELS[contract['speaker_mode']]
    count = len(labels)
    filters, chains = [], []

    def add(name, kind, **parameters):
        filters.extend([f'  {name}:', f'    type: {kind}', '    parameters:'])
        filters.extend(f'      {key}: {value if isinstance(value, str) else json.dumps(value)}'
                       for key, value in parameters.items())

    def crossover(name, kind, freq):
        add(name, 'BiquadCombo', type=kind, freq=freq, order=4)

    if mode == 'biamp':
        crossover('tweeter_highpass', 'LinkwitzRileyHighpass', contract['tweeter_hpf_hz'])
        crossover('woofer_lowpass', 'LinkwitzRileyLowpass', contract['tweeter_hpf_hz'])
        chains = [['tweeter_highpass']] * 2 + [['woofer_lowpass', 'room_cut']] * 2
    elif mode == '2.1':
        crossover('main_highpass', 'LinkwitzRileyHighpass', CROSSOVER_HZ)
        crossover('sub_lowpass', 'LinkwitzRileyLowpass', CROSSOVER_HZ)
        sub = ['sub_lowpass']
        if contract.get('ported_sub'):
            crossover('sub_subsonic', 'ButterworthHighpass', contract['subsonic_hpf_hz'])
            sub = ['sub_subsonic', *sub]
        chains = [['main_highpass', 'room_cut']] * 2 + [sub]
    else:
        chains = [['room_cut']] * 2
    add('room_cut', 'Biquad', type='Peaking', freq=125, q=4.0, gain=-3.0)
    add('output_limiter', 'Limiter', clip_limit=contract['limiter_dbfs'], soft_clip=True)

    mapping, pipeline = [], []
    for index, (label, chain) in enumerate(zip(labels, chains, strict=True)):
        # Two sources at -6.02 dB each, so that equal bass on both sides adds up to 0 dB.
        sources = [(0, -6.02), (1, -6.02)] if label == 'sub' else [(index % 2, 0)]
        mapping += [f'      - dest: {index}', '        sources:']
        mapping += [f'          - {{channel: {channel}, gain: {gain}}}' for channel, gain in sources]
        pipeline += ['  - type: Filter', f'    description: {label}', f'    channels: [{index}]',
                     f'    names: [{", ".join([*chain, "output_limiter"])}]']
    device = '    device: "hw:AudioInterface,0"  # placeholder'
    return '\n'.join([
        '# Generated by verify_boot_contract.py. Placeholder devices and EQ: replace them, then lint again.',
        f'# CamillaDSP does not enforce the play cap of this contract: {contract["max_play_minutes"]} minutes.',
        '---', 'devices:', '  samplerate: 48000', '  chunksize: 1024',
        '  capture:', '    type: Alsa', '    channels: 2', device, '    format: S32_LE',
        '  playback:', '    type: Alsa', f'    channels: {count}', device, '    format: S32_LE',
        'filters:', *filters,
        'mixers:', '  garage_outputs:', '    channels:', '      in: 2', f'      out: {count}',
        f'    labels: [{", ".join(labels)}]', '    mapping:', *mapping,
        'pipeline:', '  - type: Mixer', '    name: garage_outputs', *pipeline]) + '\n'


def parse_yaml(text):
    """The strict YAML reader of examples/dsp-linter, so that the text itself is checked."""
    path = ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('audio_boot_kit_yaml', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse_yaml(text)


def verify(contract, name='contract'):
    """The result for one contract. ``yaml`` is there only if the contract is valid."""
    checks, text = check_contract(contract), None
    failed = [check for check, passed, _ in checks if not passed]
    if not failed:
        text = safe_yaml(contract)
        report = dsp_linter.lint_dsp_config(parse_yaml(text), **lint_options(contract))
        found = len(report['violations']), len(report['warnings'])
        clean = report['verdict'] == 'pass' and found == (0, 0)
        checks.append(('dsp_lint', clean, '{} violations, {} warnings'.format(*found)))
        if not clean:
            failed, text = ['dsp_lint'], None
    status = VALID if not failed else MISMATCH if failed == ['receiver_sha256_match'] else REFUSED
    notes = []
    if status == VALID and contract['streaming_source'] != 'spotify_connect':
        notes.append('The Docker stack opens the DAC for Spotify Connect only; other sources need your own hub.')
    return {'name': name, 'status': status, 'exit_code': EXIT_CODES[status], 'failed_checks': failed,
            'checks': [{'name': check, 'status': 'pass' if passed else 'fail', 'detail': detail}
                       for check, passed, detail in checks],
            'operator_steps': list(OPERATOR_STEPS) if 'receiver_sha256_match' in failed else [],
            'notes': notes, 'yaml': text}


def as_expected(result, sample):
    return all(result[key] == value for key, value in sample['expected'].items())


# ---- command line --------------------------------------------------------------------------------
class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f'{self.prog}: error: {message}\n')


def build_parser():
    parser = Parser(description='Verify Music Assistant / Spotify Connect boot contracts. Read-only.',
                    epilog='Exit status: 0 valid, 1 receiver SHA-256 mismatch (terminal stop), 2 refused or usage '
                           'error. --all: 0 if every sample gives its documented result.', allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--all', action='store_true', help='verify every sample (default)')
    choice.add_argument('--list', action='store_true', help='list the samples')
    choice.add_argument('--sample', metavar='NAME', help='verify one sample')
    choice.add_argument('--contract-file', metavar='PATH', help='verify your own contract, a JSON file')
    parser.add_argument('--json', action='store_true', help='JSON output')
    parser.add_argument('--emit-safe-yaml', action='store_true', help='print the CamillaDSP YAML of valid contracts')
    for flag in REFUSED_FLAGS:
        parser.add_argument(flag, action='store_true', help='always refused')
    return parser


def print_result(result):
    print(f"{result['status']}  {result['name']}  (exit {result['exit_code']})")
    for check in result['checks']:
        print(f"  {'ok  ' if check['status'] == 'pass' else 'FAIL'} {check['name']}: {check['detail']}")
    for note in result['notes']:
        print(f'  note: {note}')
    if result['operator_steps']:
        print('  What to do now:')
        for number, step in enumerate(result['operator_steps'], 1):
            print(f'    {number}. {step}')


def print_yaml(results):
    for result in results:
        if result['yaml']:
            print(f"# contract: {ascii(result['name'])}\n{result['yaml']}", end='')
        else:
            print(f"{ascii(result['name'])}: no YAML, {result['status']}: {', '.join(result['failed_checks'])}",
                  file=sys.stderr)


def main(argv=None):
    parser = build_parser()
    options = parser.parse_args(argv)
    for flag, reason in REFUSED_FLAGS.items():
        if getattr(options, flag[2:].replace('-', '_')):
            parser.error(f'{flag} is always refused: {reason}')
    if options.list and options.emit_safe_yaml:
        parser.error('--emit-safe-yaml needs contracts to verify, not --list')
    try:
        if options.contract_file is not None:
            results = [verify(load_contract(options.contract_file), Path(options.contract_file).name)]
        else:
            samples = load_samples()
            if options.sample is not None:
                samples = [sample for sample in samples if sample['name'] == options.sample]
                if not samples:
                    parser.error('unknown sample; see --list')
            if options.list:
                if options.json:
                    print(json.dumps([{key: sample[key] for key in ('name', 'description', 'expected')}
                                      for sample in samples], indent=2))
                else:
                    for sample in samples:
                        print(f"{sample['name']}  (exit {sample['expected']['exit_code']})\n    {sample['description']}")
                return 0
            results = [verify(sample['contract'], sample['name']) for sample in samples]
    except ContractError as error:
        parser.error(str(error))

    if options.contract_file is not None or options.sample is not None:
        code, summary = results[0]['exit_code'], None
    else:
        for result, sample in zip(results, samples, strict=True):
            result['as_expected'] = as_expected(result, sample)
        matched = sum(result['as_expected'] for result in results)
        code = 0 if matched == len(results) else 2
        counts = [sum(result['status'] == status for result in results) for status in EXIT_CODES]
        summary = (f'{matched} of {len(results)} samples gave the documented result: '
                   '{} valid, {} terminal stop, {} refused.'.format(*counts))
    if options.json:
        shown = [result if options.emit_safe_yaml else {key: value for key, value in result.items() if key != 'yaml'}
                 for result in results]
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'exit_code': code, 'results': shown}, indent=2))
    elif options.emit_safe_yaml:
        print_yaml(results)
    elif summary:
        for result in results:
            reason = f": {', '.join(result['failed_checks'])}" if result['failed_checks'] else ''
            print(f"{'ok  ' if result['as_expected'] else 'FAIL'} exit {result['exit_code']}  "
                  f"{result['name']}\n       {result['status']}{reason}")
        print(summary)
    else:
        print_result(results[0])
    return code


if __name__ == '__main__':
    sys.exit(main())
