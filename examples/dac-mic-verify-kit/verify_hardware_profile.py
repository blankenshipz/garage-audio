#!/usr/bin/env python3
"""Check a planned DAC, amplifier, speaker and microphone list before you buy it.

Standard library only, and no hardware: it reads JSON, plays nothing, writes no file and opens no device.

  python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --all
  python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --list
  python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --rig two_car_garage_2_1_sealed_sub --json
  python3 examples/dac-mic-verify-kit/verify_hardware_profile.py --rig-file my-rig.json --emit-starter-yaml

It judges what the file says, not the hardware itself. Every safe rig also gets a starter CamillaDSP configuration,
which must pass garage_audio.dsp_linter without a violation or a warning.

Exit status: 0 if every selected rig is safe, also with warnings; 2 if one is refused or the input is not usable.
"""
import argparse
import importlib.util
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

SAMPLES = Path(__file__).resolve().with_name('sample_rigs.json')
YAML_READER = ROOT / 'examples/dsp-linter/lint_dsp_config.py'
RATE_HZ = 48000
MAX_FILE_BYTES = 1_000_000
MEASUREMENT_MAX_DBFS = -12.0
LIMITER_DBFS = (-12.0, -0.1)
TWEETER_HPF_HZ = (800.0, 8000.0)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE, SUBSONIC_MAX_HZ = 18.0, 0.75, 60.0
MAX_PLAY_MINUTES = 240
SUB_CROSSOVER_HZ = 80
# topology: (outputs in order, number of subs)
TOPOLOGIES = {
    'stereo_2_0': (('main_left', 'main_right'), 0),
    'stereo_2_1': (('main_left', 'main_right', 'sub'), 1),
    'dual_sub_2_2': (('main_left', 'main_right', 'sub_1', 'sub_2'), 2),
    'active_biamp_4ch': (('tweeter_left', 'tweeter_right', 'woofer_left', 'woofer_right'), 0),
}
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')
REFUSED_FLAGS = ('--bypass-channel-check', '--bypass-safety-bounds', '--disable-limiter')


class InputError(ValueError):
    """The input cannot be used."""


# ---- reading -------------------------------------------------------------------------------------
def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('a key is given twice')
    return result


def _no_constant(name):
    raise ValueError(f'{name} is not a JSON number')


def read_json(path):
    try:
        with open(path, 'rb') as file:
            data = file.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise InputError(f'the rig file cannot be read: {error.strerror}') from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError('the rig file is too large')
    try:
        return json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError) as error:
        raise InputError(f'not valid JSON: {error}') from None


def rigs_of(data):
    """The rigs of a file: one rig object, or an object with a list named rigs."""
    if isinstance(data, dict) and 'rigs' in data:
        rigs = data['rigs']
        if not isinstance(rigs, list) or not rigs:
            raise InputError('"rigs" must be a list with at least one rig')
        return rigs
    if not isinstance(data, dict):
        raise InputError('the file must hold one rig object or {"rigs": [...]}')
    return [data]


# ---- checking ------------------------------------------------------------------------------------
class _Check:
    """Collects the errors of one rig. A value that cannot be used is an error and reads as None."""

    def __init__(self):
        self.errors, self.warnings = [], []

    def error(self, code, message):
        self.errors.append({'code': code, 'message': message})

    def warn(self, code, message):
        self.warnings.append({'code': code, 'message': message})

    def number(self, table, key, label, whole=False):
        value = table.get(key)
        good = type(value) is int or type(value) is float and not whole
        try:
            good = good and math.isfinite(float(value))
        except OverflowError:
            good = False
        if not good:
            self.error('INVALID_VALUE', f'{label} must be a {"whole" if whole else "finite"} number')
            return None
        return value

    def flag(self, table, key, label):
        value = table.get(key)
        if type(value) is not bool:
            self.error('INVALID_VALUE', f'{label} must be true or false')
            return None
        return value

    def text(self, table, key, label):
        value = table.get(key)
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            self.error('INVALID_VALUE', f'{label} must be printable text')

    def table(self, rig, key):
        value = rig.get(key)
        if not isinstance(value, dict):
            self.error('INVALID_VALUE', f'{key} must be an object')
            return None
        return value

    def within(self, table, key, label, low, high, code, unit):
        value = self.number(table, key, label)
        if value is not None and not low <= value <= high:
            self.error(code, f'{label} is {value:g} {unit}; it must be from {low:g} to {high:g} {unit}')
        return value


def _check_dac(check, rig, needed):
    dac = check.table(rig, 'dac')
    if dac is None:
        return None
    check.text(dac, 'model_class', 'dac.model_class')
    check.flag(dac, 'balanced', 'dac.balanced')
    if check.flag(dac, 'uac2', 'dac.uac2') is False:
        check.error('UAC2_REQUIRED', 'the DAC must be USB Audio Class 2 compliant, so that Linux needs no vendor driver')
    channels = check.number(dac, 'output_channels', 'dac.output_channels', whole=True)
    if channels is not None and not 1 <= channels <= 64:
        check.error('INVALID_VALUE', 'dac.output_channels must be from 1 to 64')
    elif channels is not None and needed and channels < needed:
        check.error('INSUFFICIENT_DAC_CHANNELS',
                    f'{rig["topology"]} needs {needed} DAC output channels; this DAC has {channels}')
    rates = dac.get('sample_rates_hz')
    if not isinstance(rates, list) or not rates or any(type(rate) is not int or rate <= 0 for rate in rates):
        check.error('INVALID_VALUE', 'dac.sample_rates_hz must be a list of whole numbers above 0')
    elif RATE_HZ not in rates:
        check.error('SAMPLE_RATE_48K_REQUIRED', 'the DAC must support 48000 Hz, the rate of the whole pipeline')
    return check.within(dac, 'max_output_vrms', 'dac.max_output_vrms', 0.01, 100, 'INVALID_VALUE', 'Vrms')


def _check_amp(check, rig, dac_volts):
    """The gain trim in dB, never above 0."""
    amp = check.table(rig, 'amp')
    if amp is None:
        return 0.0
    check.text(amp, 'type', 'amp.type')
    fixed = check.flag(amp, 'fixed_gain', 'amp.fixed_gain')
    volts = check.within(amp, 'max_input_vrms', 'amp.max_input_vrms', 0.01, 100, 'INVALID_VALUE', 'Vrms')
    if check.errors or dac_volts <= volts:
        return 0.0
    # Rounded down, so that the trim is never smaller than what the amplifier needs.
    trim = math.floor(2000 * math.log10(volts / dac_volts)) / 100
    check.warn('HOT_DAC_GAIN_TRIM_WARN',
               f'the DAC gives up to {dac_volts:g} Vrms and the amplifier takes {volts:g} Vrms: use a cut-only digital '
               f'gain trim of {trim:.2f} dB, never a boost'
               + ('; the amplifier has no gain control to do it instead' if fixed else ''))
    return trim


def _check_subs(check, rig, wanted):
    """The port tuning of every sub, None for a sealed one."""
    subs = rig.get('subs', [])
    if not isinstance(subs, list) or any(not isinstance(sub, dict) for sub in subs):
        check.error('INVALID_VALUE', 'subs must be a list of objects')
        return []
    if wanted is not None and len(subs) != wanted:
        check.error('SUB_COUNT_MISMATCH', f'{rig["topology"]} needs {wanted} subs in the list; it has {len(subs)}')
    tunings = []
    for index, sub in enumerate(subs):
        kind = sub.get('type')
        if kind == 'ported':
            tunings.append(check.within(sub, 'fb_hz', f'subs[{index}].fb_hz', 5, 80, 'INVALID_VALUE', 'Hz'))
        else:
            tunings.append(None)
            if kind != 'sealed':
                check.error('INVALID_VALUE', f'subs[{index}].type must be sealed or ported')
    ported = [tuning for tuning in tunings if tuning is not None]
    has_ported = any(sub.get('type') == 'ported' for sub in subs)
    if rig.get('subsonic_hpf_hz') is None:
        if has_ported:
            check.error('PORTED_SUBSONIC_HPF_REQUIRED', 'a ported sub needs subsonic_hpf_hz: below its tuning the port '
                        'no longer holds the cone back')
        return tunings
    corner = check.within(rig, 'subsonic_hpf_hz', 'subsonic_hpf_hz', 5, SUBSONIC_MAX_HZ, 'INVALID_VALUE', 'Hz')
    if corner is not None and ported:
        floor = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * max(ported))
        if corner < floor:
            check.error('PORTED_SUBSONIC_HPF_TOO_LOW', f'subsonic_hpf_hz is {corner:g} Hz; a port tuned to '
                        f'{max(ported):g} Hz needs at least {floor:g} Hz')
    return tunings


def _check_tweeter(check, rig, topology):
    corner = rig.get('tweeter_hpf_hz')
    if corner is None:
        if topology == 'active_biamp_4ch':
            check.error('TWEETER_HPF_REQUIRED', 'active bi-amp needs tweeter_hpf_hz of 800 Hz or more; without it, bass '
                        'destroys the tweeters')
        return
    check.within(rig, 'tweeter_hpf_hz', 'tweeter_hpf_hz', *TWEETER_HPF_HZ, 'TWEETER_HPF_OUT_OF_RANGE', 'Hz')


def _check_mic(check, rig):
    mic = check.table(rig, 'mic')
    if mic is None:
        return
    check.text(mic, 'type', 'mic.type')
    calibrated, file = check.flag(mic, 'calibrated', 'mic.calibrated'), mic.get('calibration_file')
    if file is not None and (not isinstance(file, str) or not file.isprintable()):
        check.error('INVALID_VALUE', 'mic.calibration_file must be text or null')
    elif calibrated is False or not (file or '').strip():
        check.warn('MIC_CALIBRATION_FILE_MISSING_WARN', 'the microphone has no calibration file: get the file for its '
                   'own serial number before you trust or apply an EQ from it')


def verify(rig):
    """The report of one rig. Never raises for its content."""
    check = _Check()
    if not isinstance(rig, dict):
        check.error('INVALID_VALUE', 'a rig must be an object')
        return _report(None, None, check)
    name, topology = rig.get('name'), rig.get('topology')
    if not isinstance(name, str) or not NAME.fullmatch(name):
        check.error('INVALID_VALUE', 'name must be 1 to 64 letters, digits, "_", "." or "-"')
        name = None
    if not isinstance(topology, str) or topology not in TOPOLOGIES:
        check.error('UNKNOWN_TOPOLOGY', f'topology must be one of {", ".join(TOPOLOGIES)}')
        topology, labels, subs = None, (), None
    else:
        labels, subs = TOPOLOGIES[topology]
    for key in ('description', 'host', 'speakers'):
        check.text(rig, key, key)
    dac_volts = _check_dac(check, rig, len(labels))
    tunings = _check_subs(check, rig, subs)
    _check_tweeter(check, rig, topology)
    level = check.number(rig, 'measurement_level_dbfs', 'measurement_level_dbfs')
    if level is not None and level > MEASUREMENT_MAX_DBFS:
        check.error('MEASUREMENT_LEVEL_TOO_HIGH', f'measurement_level_dbfs is {level:g}; the ceiling is -12 dBFS')
    check.within(rig, 'limiter_ceiling_dbfs', 'limiter_ceiling_dbfs', *LIMITER_DBFS, 'LIMITER_OUT_OF_RANGE', 'dBFS')
    play = check.number(rig, 'max_play_minutes', 'max_play_minutes')
    if play is not None and not 0 < play <= MAX_PLAY_MINUTES:
        check.error('PLAY_CAP_EXCEEDED', f'max_play_minutes is {play:g}; it must be above 0 and at most 240')
    rate = check.number(rig, 'sample_rate_hz', 'sample_rate_hz', whole=True)
    if rate is not None and rate != RATE_HZ:
        check.error('SAMPLE_RATE_48K_REQUIRED', f'sample_rate_hz is {rate}; the pipeline is locked to 48000 Hz')
    _check_mic(check, rig)
    trim = _check_amp(check, rig, dac_volts)
    if check.errors:
        return _report(name, topology, check)
    text = starter_yaml(rig, labels, tunings, trim)
    lint = lint_starter(text, topology, tunings)
    if lint['violations'] or lint['warnings']:
        check.error('STARTER_YAML_LINT_FAILED', 'the starter configuration does not pass the DSP linter')
    return _report(name, topology, check, required_output_channels=len(labels),
                   dac_output_channels=rig['dac']['output_channels'],
                   recommended_gain_trim_db=trim, lint=lint, starter_yaml=text)


def _report(name, topology, check, **more):
    status = 'refused' if check.errors else 'warn' if check.warnings else 'pass'
    return {'name': name, 'topology': topology, 'status': status, 'safe': not check.errors, 'errors': check.errors,
            'warnings': check.warnings, **more}


# ---- starter configuration -----------------------------------------------------------------------
def _combo(name, kind, freq):
    return (f'  {name}:\n    type: BiquadCombo\n    parameters:\n      type: {kind}\n      freq: {float(freq)!r}\n'
            '      order: 4\n')


def _chains(rig, labels, tunings):
    """The crossover and protection filters of every output, and their definitions."""
    if labels[0] == 'tweeter_left':
        corner = rig['tweeter_hpf_hz']
        return ([['tweeter_highpass']] * 2 + [['woofer_lowpass']] * 2,
                _combo('tweeter_highpass', 'LinkwitzRileyHighpass', corner)
                + _combo('woofer_lowpass', 'LinkwitzRileyLowpass', corner))
    if not tunings:
        return [[], []], ''
    filters = (_combo('main_highpass', 'LinkwitzRileyHighpass', SUB_CROSSOVER_HZ)
               + _combo('sub_lowpass', 'LinkwitzRileyLowpass', SUB_CROSSOVER_HZ))
    sub = ['sub_lowpass']
    if rig.get('subsonic_hpf_hz') is not None:
        filters += _combo('sub_subsonic', 'ButterworthHighpass', rig['subsonic_hpf_hz'])
        sub = ['sub_subsonic', 'sub_lowpass']
    chains = [['main_highpass']] * 2
    for label in labels[2:]:
        filters += f'  {label}_delay:                  # 0 to 20 ms, never negative\n    type: Delay\n' \
                   '    parameters:\n      delay: 0.0\n      unit: ms\n'
        chains.append(sub + [f'{label}_delay'])
    return chains, filters


def starter_yaml(rig, labels, tunings, trim):
    """CamillaDSP YAML of a rig that passed every check. Only cuts, and the limiter last on every output."""
    outputs = rig['dac']['output_channels']
    chains, filters = _chains(rig, labels, tunings)
    if trim < 0:
        filters += f'  dac_gain_trim:                      # the DAC is hotter than the amplifier input\n    type: Gain\n' \
                   f'    parameters:\n      gain: {trim!r}\n      scale: dB\n'
        chains = [chain + ['dac_gain_trim'] for chain in chains]
    text = [f'# {rig["name"]}: starter for {rig["topology"]}, not a tuned system. Replace both device names.\n']
    text += [f'#   Output {index}  {label}\n' for index, label in enumerate(labels)]
    if outputs > len(labels):
        text.append(f'#   Outputs {len(labels)} to {outputs - 1} are silent\n')
    text.append('# Never boost. Keep the limiter last. Lint it again after every edit, and start with the amplifiers off.\n'
                f'# CamillaDSP has no play cap: stop playback within {rig["max_play_minutes"]:g} minutes yourself.\n'
                f'---\ndevices:\n  samplerate: {RATE_HZ}\n  chunksize: 1024\n')
    for side, channels in (('capture', 2), ('playback', outputs)):
        text.append(f'  {side}:\n    type: Alsa\n    channels: {channels}\n'
                    f'    device: "hw:{side.upper()}_PLACEHOLDER"\n    format: S32_LE\n')
    text.append(f'\nfilters:\n{filters}  output_limiter:                     # mandatory, last on every output\n'
                f'    type: Limiter\n    parameters:\n      clip_limit: {float(rig["limiter_ceiling_dbfs"])!r}\n'
                '      soft_clip: true\n')
    text.append(f'\nmixers:\n  routing:\n    channels:\n      in: 2\n      out: {outputs}\n    mapping:\n')
    for index, label in enumerate(labels):
        text.append(f'      - dest: {index}\n        sources:\n')
        if label.startswith('sub'):  # -6.02 dB each, so that equal bass in both channels adds up to 0 dB
            text += [f'          - {{channel: {channel}, gain: -6.02}}\n' for channel in (0, 1)]
        else:
            text.append(f'          - {{channel: {int(label.endswith("right"))}, gain: 0}}\n')
    text.append('\npipeline:\n  - type: Mixer\n    name: routing\n')
    for index in range(outputs):
        chain = (chains[index] if index < len(chains) else []) + ['output_limiter']
        text.append(f'  - type: Filter\n    channels: [{index}]\n    names: [{", ".join(chain)}]\n')
    return ''.join(text)


def parse_yaml(text):
    spec = importlib.util.spec_from_file_location('garage_dsp_lint_example', YAML_READER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse_yaml(text)


def lint_starter(text, topology, tunings):
    """The verdict of garage_audio.dsp_linter on a starter configuration."""
    options = {}
    if topology == 'active_biamp_4ch':
        options = {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1]}
    ported = {2 + index: tuning for index, tuning in enumerate(tunings) if tuning is not None}
    if ported:
        options = {'ported_sub_channels': list(ported), 'port_tuning_hz': max(ported.values())}
    report = lint_dsp_config(parse_yaml(text), **options)
    return {key: report[key] for key in ('verdict', 'violations', 'warnings')}


# ---- command -------------------------------------------------------------------------------------
def build_parser():
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0], allow_abbrev=False)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--all', action='store_true', help='check every safe sample rig (default)')
    source.add_argument('--rig', metavar='NAME', help='check one sample rig')
    source.add_argument('--rig-file', metavar='PATH', help='check a JSON file with one rig or {"rigs": [...]}')
    source.add_argument('--list', action='store_true', help='list the sample rigs')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-starter-yaml', action='store_true',
                        help='print a starter CamillaDSP configuration for each selected rig')
    for flag in REFUSED_FLAGS:
        parser.add_argument(flag, action='store_true', help='always refused')
    return parser


def _print_report(report, out):
    print(f'{report["status"].upper():8}{report["name"] or "(unnamed rig)"}  [{report["topology"] or "?"}]', file=out)
    for kind in ('errors', 'warnings'):
        for item in report[kind]:
            print(f'        {item["code"]}: {item["message"]}', file=out)
    if 'lint' in report:
        lint = report['lint']
        print(f'        DAC channels {report["dac_output_channels"]}, needed {report["required_output_channels"]}; starter '
              f'YAML lint: {lint["verdict"]}, {len(lint["violations"])} violations, {len(lint["warnings"])} warnings',
              file=out)


def _list(samples, as_json):
    rows = [{'name': rig['name'], 'topology': rig['topology'], 'expected': expected, 'description': rig['description']}
            for key, expected in (('rigs', 'safe'), ('unsafe_rigs', 'refused')) for rig in samples[key]]
    if as_json:
        print(json.dumps({'rigs': rows}, indent=2))
    else:
        for row in rows:
            print(f'{row["expected"]:8} {row["name"]:42} {row["topology"]:17} {row["description"]}')
    return 0


def run(args):
    for flag in REFUSED_FLAGS:
        if getattr(args, flag[2:].replace('-', '_')):
            raise InputError(f'{flag} is refused: the channel check, the safety bounds and the limiter cannot be switched off')
    if args.rig_file is not None:
        rigs = rigs_of(read_json(args.rig_file))
    else:
        samples = read_json(SAMPLES)
        if args.list:
            return _list(samples, args.json)
        rigs = samples['rigs']
        if args.rig is not None:
            rigs = [rig for rig in rigs + samples['unsafe_rigs'] if rig['name'] == args.rig]
            if not rigs:
                raise InputError('unknown rig name; --list shows the names')
    reports = [verify(rig) for rig in rigs]
    safe = all(report['safe'] for report in reports)
    if args.json:
        shown = [{key: value for key, value in report.items()
                  if key != 'starter_yaml' or args.emit_starter_yaml and safe} for report in reports]
        print(json.dumps({'ok': safe, 'rigs': shown}, indent=2))
    else:
        # With YAML on the standard output, the report goes to the standard error, so that > file works.
        out = sys.stderr if args.emit_starter_yaml else sys.stdout
        for report in reports:
            _print_report(report, out)
        refused = sum(not report['safe'] for report in reports)
        print(f'Result: {len(reports) - refused} safe, {refused} refused', file=out)
        if args.emit_starter_yaml and safe:
            print('\n'.join(report['starter_yaml'] for report in reports), end='')
    return 0 if safe else 2


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return run(args)
    except InputError as error:
        if args.json:
            print(json.dumps({'ok': False, 'error': str(error)}, indent=2))
        print(f'REFUSED: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
