#!/usr/bin/env python3
"""Check a hardware bill of materials (BOM) for Garage Audio before you buy it.

Standard library only. Opens no audio device, writes no file and looks up no price. The JSON schema and the issue
codes are documented in docs/HARDWARE_BUILD_GUIDES.md.

Exit status: 0 the build passed, 1 it did not, 2 wrong arguments or malformed input. With --all: 0 if every sample
build has the outcome in its ``expected_status`` (two of them are unsafe on purpose), otherwise 1.
"""
import argparse
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from garage_audio.dsp_linter import DspLinterError, lint_dsp_config  # noqa: E402

SAMPLES = HERE / 'sample_builds.json'
SAFE, UNSAFE = 'BUILD_COMPATIBLE_AND_SAFE', 'BUILD_INCOMPATIBLE_OR_UNSAFE'

# (label, role, sources, sub or zone index) of every output, in channel order.
MAINS = [('main_left', 'main', (0,), None), ('main_right', 'main', (1,), None)]
BIAMP = [('tweeter_left', 'tweeter', (0,), None), ('tweeter_right', 'tweeter', (1,), None),
         ('woofer_left', 'woofer', (0,), None), ('woofer_right', 'woofer', (1,), None)]
SUBS = [('sub_1', 'sub', (0, 1), 0), ('sub_2', 'sub', (0, 1), 1)]
TOPOLOGIES = {
    '2.0': [('main_left', 'full', (0,), None), ('main_right', 'full', (1,), None)],
    '2.1': MAINS + SUBS[:1],
    '2.2': MAINS + SUBS,
    'biamp_2way_plus_sub': BIAMP + SUBS[:1],
    'biamp_2way_plus_dual_sub': BIAMP + SUBS,
    'dual_zone_stereo': [('zone_1_left', 'zone', (0,), 0), ('zone_1_right', 'zone', (1,), 0),
                         ('zone_2_left', 'zone', (0,), 1), ('zone_2_right', 'zone', (1,), 1)],
}

SAMPLE_RATE_HZ = 48000
MIN_IMPEDANCE_OHM = 2.0
TWEETER_FLOOR_HZ = 800.0
SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE = 18.0, 0.75
LIMITER_DBFS = (-12.0, -0.1)
DELAY_MS = (0.0, 20.0)
CONTINUOUS_SHARE = 0.8
SUB_CROSSOVER_HZ = 80  # a placeholder in the emitted YAML
TOLERANCE = 1e-9

# Stable: scripts may rely on these names.
ISSUE_CODES = {
    'DAC_CHANNELS_INSUFFICIENT': 'The DAC has fewer outputs than the topology needs.',
    'SAMPLE_RATE_48K_UNSUPPORTED': 'The DAC does not support 48000 Hz.',
    'SPEAKER_IMPEDANCE_TOO_LOW': 'A speaker load falls below 2.0 ohm.',
    'TWEETER_HPF_BELOW_800HZ': 'A bi-amped tweeter has no high-pass, or one below 800 Hz.',
    'SUBSONIC_HPF_BELOW_FLOOR': 'A ported sub has no port tuning, no subsonic high-pass, or one below max(18.0, 0.75 x Fb).',
    'LIMITER_OUT_OF_RANGE': 'The limiter is outside -12.0 to -0.1 dBFS.',
    'SUB_DELAY_OUT_OF_RANGE': 'A sub alignment delay is outside 0 to 20 ms.',
    'CIRCUIT_LOAD_EXCEEDS_80_PERCENT': 'The continuous load is above 80 % of the breaker rating.',
    'POSITIVE_GAIN_NOT_ALLOWED': 'A zone trim or another gain is above 0 dB.',
    'TOPOLOGY_MISMATCH': 'The bi-amp, sub or zone fields contradict the topology.',
}


class BuildError(ValueError):
    """The input is no build that can be checked."""


# ---- reading -------------------------------------------------------------------------------------
_REQUIRED = object()


def _get(mapping, key, where, default=_REQUIRED):
    value = mapping.get(key)
    if value is None:
        if default is _REQUIRED:
            raise BuildError(f'{where}{key} is missing')
        return default
    return value


def _number(value, field, low=-math.inf, high=math.inf):
    """A finite number. The limits are those of a usable value, not of a safe one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BuildError(f'{field} must be a number')
    if not (abs(value) < 1e9 and low <= value <= high):
        raise BuildError(f'{field} is not a usable value')
    return value


def _text(value, field):
    # Printable only: the text goes into YAML comments, where a line break would start a new entry.
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or not value.isprintable():
        raise BuildError(f'{field} must be one line of text')
    return value


def _object(value, field):
    if not isinstance(value, dict):
        raise BuildError(f'{field} must be an object')
    return value


def _list(value, field):
    if not isinstance(value, list) or not value:
        raise BuildError(f'{field} must be a list with at least one entry')
    return value


def _flag(value, field):
    if not isinstance(value, bool):
        raise BuildError(f'{field} must be true or false')
    return value


def parse_build(raw):
    """A normalized build. Raises BuildError if a field is missing or has the wrong type."""
    raw = _object(raw, 'the build')
    if 'topology' not in raw and raw and all(isinstance(item, dict) and 'topology' in item for item in raw.values()):
        raise BuildError('the file holds several builds; give one build object')
    topology = _get(raw, 'topology', '')
    if not isinstance(topology, str) or topology not in TOPOLOGIES:
        raise BuildError(f"unknown topology {topology!r}; use one of: {', '.join(TOPOLOGIES)}")
    dac = _object(_get(raw, 'dac', ''), 'dac')
    channels = _number(_get(dac, 'output_channels', 'dac.'), 'dac.output_channels', 1, 64)
    if channels != int(channels):
        raise BuildError('dac.output_channels must be a whole number')
    rates = [_number(rate, 'dac.sample_rates_hz', 1)
             for rate in _list(_get(dac, 'sample_rates_hz', 'dac.'), 'dac.sample_rates_hz')]
    speakers = []
    for item in _list(_get(raw, 'speakers', ''), 'speakers'):
        item = _object(item, 'a speaker')
        speakers.append((_text(_get(item, 'name', 'speaker '), 'speaker name'),
                         _number(_get(item, 'min_impedance_ohm', 'speaker '), 'min_impedance_ohm', 0)))

    biamp = _object(_get(raw, 'biamp', '', {}), 'biamp')
    sub = _object(_get(raw, 'sub', '', {}), 'sub')
    enclosure = _get(sub, 'enclosure', 'sub.', None)
    present = _flag(_get(sub, 'present', 'sub.', False), 'sub.present')
    if enclosure not in ('sealed', 'ported') and (present or enclosure is not None):
        raise BuildError('sub.enclosure must be "sealed" or "ported"')
    delays = _get(sub, 'alignment_delay_ms', 'sub.', 0.0)
    delays = [_number(delay, 'sub.alignment_delay_ms')
              for delay in (_list(delays, 'sub.alignment_delay_ms') if isinstance(delays, list) else [delays])]

    def optional(mapping, key, where, high):
        value = _get(mapping, key, where, None)
        return None if value is None else _number(value, where + key, 1, high)

    zones = []
    if _get(raw, 'zones', '', None) is not None:
        for item in _list(raw['zones'], 'zones'):
            item = _object(item, 'a zone')
            zones.append((_text(_get(item, 'name', 'zone '), 'zone name'),
                          _number(_get(item, 'trim_db', 'zone ', 0.0), 'trim_db', -60, 60)))
    gains = _object(_get(raw, 'gains_db', '', {}), 'gains_db')
    for name, value in gains.items():
        if name not in ('tweeter_pad', 'sub_trim'):
            raise BuildError(f'gains_db has an unknown entry {name!r}; use tweeter_pad or sub_trim')
        _number(value, f'gains_db.{name}', -60, 60)

    power = _object(_get(raw, 'power', ''), 'power')
    amps = _number(_get(power, 'circuit_amps', 'power.'), 'power.circuit_amps')
    if amps not in (15, 20):
        raise BuildError('power.circuit_amps must be 15 or 20')
    total = _get(raw, 'approx_total_usd', '', None)
    return {
        'name': _text(_get(raw, 'name', ''), 'name'), 'topology': topology,
        'approx_total_usd': None if total is None else _number(total, 'approx_total_usd', 0),
        'channels': int(channels), 'rates': rates,
        'uac2': _flag(_get(dac, 'uac2', 'dac.'), 'dac.uac2'), 'speakers': speakers,
        'biamp': _flag(_get(biamp, 'enabled', 'biamp.', False), 'biamp.enabled'),
        'tweeter_hpf_hz': optional(biamp, 'tweeter_hpf_hz', 'biamp.', 20000),
        'capacitor': _flag(_get(biamp, 'series_protection_capacitor', 'biamp.', False), 'biamp.series_protection_capacitor'),
        'sub': present, 'ported': enclosure == 'ported', 'port_tuning_hz': optional(sub, 'port_tuning_hz', 'sub.', 200),
        'subsonic_hpf_hz': optional(sub, 'subsonic_hpf_hz', 'sub.', SUB_CROSSOVER_HZ - 1), 'delays_ms': delays,
        'zones': zones, 'gains_db': gains,
        'limiter_dbfs': _number(_get(raw, 'limiter_dbfs', ''), 'limiter_dbfs'),
        'circuit_amps': amps, 'mains_volts': _number(_get(power, 'mains_volts', 'power.'), 'power.mains_volts', 100, 240),
        'load_watts': _number(_get(power, 'total_load_watts', 'power.'), 'power.total_load_watts', 0)}


# ---- checks --------------------------------------------------------------------------------------
def subsonic_floor(port_tuning_hz):
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_SHARE * port_tuning_hz)


def find_issues(build):
    """[(code, message)] of a parsed build."""
    issues = []

    def add(code, message):
        issues.append((code, message))

    topology, outputs = build['topology'], TOPOLOGIES[build['topology']]
    roles = [role for _, role, _, _ in outputs]
    if build['channels'] < len(outputs):
        add('DAC_CHANNELS_INSUFFICIENT', f"{topology} needs {len(outputs)} outputs; the DAC has {build['channels']}.")
    if SAMPLE_RATE_HZ not in build['rates']:
        add('SAMPLE_RATE_48K_UNSUPPORTED', f'The DAC must support {SAMPLE_RATE_HZ} Hz.')
    for name, ohm in build['speakers']:
        if ohm < MIN_IMPEDANCE_OHM - TOLERANCE:
            add('SPEAKER_IMPEDANCE_TOO_LOW', f'{name}: {ohm:g} ohm; at least {MIN_IMPEDANCE_OHM:g} ohm is needed.')

    # A bi-amp topology has bare tweeters, whatever the flag says.
    corner = build['tweeter_hpf_hz']
    if (build['biamp'] or 'tweeter' in roles) and (corner is None or corner < TWEETER_FLOOR_HZ - TOLERANCE):
        state = 'No tweeter high-pass' if corner is None else f'Tweeter high-pass at {corner:g} Hz'
        add('TWEETER_HPF_BELOW_800HZ', f'{state}; at least {TWEETER_FLOOR_HZ:g} Hz is needed.')
    if build['sub'] and build['ported']:
        tuning, corner = build['port_tuning_hz'], build['subsonic_hpf_hz']
        if tuning is None:
            add('SUBSONIC_HPF_BELOW_FLOOR', 'The sub is ported, but its port tuning is not given.')
        elif corner is None or corner < subsonic_floor(tuning) - TOLERANCE:
            state = 'No subsonic high-pass' if corner is None else f'Subsonic high-pass at {corner:g} Hz'
            add('SUBSONIC_HPF_BELOW_FLOOR',
                f'{state}; a port tuned to {tuning:g} Hz needs at least {subsonic_floor(tuning):g} Hz.')
    if not LIMITER_DBFS[0] <= build['limiter_dbfs'] <= LIMITER_DBFS[1]:
        add('LIMITER_OUT_OF_RANGE', f"Limiter at {build['limiter_dbfs']:g} dBFS; it must be from -12.0 to -0.1 dBFS.")
    for delay in build['delays_ms']:
        if not DELAY_MS[0] <= delay <= DELAY_MS[1]:
            add('SUB_DELAY_OUT_OF_RANGE', f'Sub delay of {delay:g} ms; it must be from 0 to 20 ms.')
    limit = CONTINUOUS_SHARE * build['circuit_amps'] * build['mains_volts']
    if build['load_watts'] > limit + TOLERANCE:
        add('CIRCUIT_LOAD_EXCEEDS_80_PERCENT', f"{build['load_watts']:g} W on a {build['circuit_amps']:g} A, "
            f"{build['mains_volts']:g} V circuit; the continuous limit is {limit:g} W.")
    for name, gain in [*((f'Zone {name}', trim) for name, trim in build['zones']), *build['gains_db'].items()]:
        if gain > 0:
            add('POSITIVE_GAIN_NOT_ALLOWED', f'{name}: {gain:+g} dB; only 0 dB or less is allowed.')

    subs, zones = roles.count('sub'), 2 if 'zone' in roles else 0
    if build['biamp'] != ('tweeter' in roles):
        add('TOPOLOGY_MISMATCH', f"biamp.enabled is {str(build['biamp']).lower()}, which does not fit {topology}.")
    if build['sub'] != bool(subs):
        add('TOPOLOGY_MISMATCH', f"sub.present is {str(build['sub']).lower()}, which does not fit {topology}.")
    elif len(build['delays_ms']) not in (1, subs):
        add('TOPOLOGY_MISMATCH', f"{len(build['delays_ms'])} sub delays for {subs} sub outputs.")
    if len(build['zones']) != zones:
        add('TOPOLOGY_MISMATCH', f"{topology} has {zones} zones; the build lists {len(build['zones'])}.")
    return issues


def find_notes(build):
    """Advice that does not change the status."""
    notes = []
    if not build['uac2']:
        notes.append('The DAC is not marked as USB Audio Class 2: confirm that Linux offers every output at 48000 Hz.')
    if build['biamp'] and not build['capacitor']:
        notes.append('No series protection capacitor: a DC fault or thump from the amplifier reaches the tweeter directly.')
    return notes


def check_build(raw):
    """The report of one build. Raises BuildError for malformed input."""
    build = parse_build(raw)
    issues = find_issues(build)
    return {'name': build['name'], 'topology': build['topology'], 'approx_total_usd': build['approx_total_usd'],
            'status': UNSAFE if issues else SAFE, 'required_dac_channels': len(TOPOLOGIES[build['topology']]),
            'dac_channels': build['channels'],
            'issue_codes': list(dict.fromkeys(code for code, _ in issues)),
            'issues': [{'code': code, 'message': message} for code, message in issues], 'notes': find_notes(build)}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(build):
    """The CamillaDSP configuration of a parsed build, as a dict. EQ is neutral until you have measured."""
    def crossover(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': 'LinkwitzRiley' + kind, 'freq': freq, 'order': 4}}

    def gain(value):
        return {'type': 'Gain', 'parameters': {'gain': value, 'scale': 'dB'}}

    outputs = TOPOLOGIES[build['topology']]
    filters, mapping, steps = {}, [], []
    # The device is opened with all its channels; those that the topology does not need stay silent.
    labels = [f'unused_{index}' for index in range(build['channels'])]
    for channel, (label, role, sources, index) in enumerate(outputs):
        labels[channel] = label
        # Two inputs summed at -6.03 dB each stay at or below 0 dB.
        level = -6.03 if len(sources) == 2 else 0
        mapping.append({'dest': channel, 'sources': [{'channel': source, 'gain': level} for source in sources]})
        chain = {}
        if role == 'sub':
            if build['subsonic_hpf_hz'] is not None:
                chain['sub_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
                    'type': 'ButterworthHighpass', 'freq': build['subsonic_hpf_hz'], 'order': 4}}
            chain['sub_lowpass'] = crossover('Lowpass', SUB_CROSSOVER_HZ)
            chain['sub_trim'] = gain(build['gains_db'].get('sub_trim', 0.0))
            delays = build['delays_ms']
            chain[f'delay_{label}'] = {'type': 'Delay', 'parameters': {
                'delay': delays[index] if len(delays) > 1 else delays[0], 'unit': 'ms'}}
        elif role == 'tweeter':
            chain['tweeter_highpass'] = crossover('Highpass', build['tweeter_hpf_hz'])
            chain['tweeter_pad'] = gain(build['gains_db'].get('tweeter_pad', 0.0))
        else:
            if role in ('main', 'woofer'):
                chain['main_highpass'] = crossover('Highpass', SUB_CROSSOVER_HZ)
            if role == 'woofer':
                chain['woofer_lowpass'] = crossover('Lowpass', build['tweeter_hpf_hz'])
            chain['eq_cut'] = {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 125, 'q': 4.0, 'gain': 0.0}}
            if role == 'zone':
                chain[f'zone_{index + 1}_trim'] = gain(build['zones'][index][1])
        # The limiter is always last.
        chain['output_limiter'] = {'type': 'Limiter', 'parameters': {
            'clip_limit': build['limiter_dbfs'], 'soft_clip': True}}
        filters.update(chain)
        steps.append({'type': 'Filter', 'channels': [channel], 'names': list(chain)})

    def device(channels, name):
        return {'type': 'Alsa', 'channels': channels, 'device': f'hw:{name}_PLACEHOLDER', 'format': 'S32_LE'}
    return {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': 1024, 'capture': device(2, 'CAPTURE'),
                    'playback': device(build['channels'], 'PLAYBACK')},
        'filters': filters,
        'mixers': {'route': {'channels': {'in': 2, 'out': build['channels']}, 'labels': labels, 'mapping': mapping}},
        'pipeline': [{'type': 'Mixer', 'name': 'route'}, *steps]}


def to_yaml(build, config):
    """Block YAML with one JSON value for each entry, which is YAML too."""
    lines = [f"# {build['name']}: CamillaDSP starting point from bom_check.py ({build['topology']})",
             '# Replace both device names; match channels and format to what your devices report.',
             '# Crossovers are placeholders: take them from data sheets and measurements.',
             '# Never boost. Keep the limiter last. Lint again after every edit.']
    for channel, (label, role, _, index) in enumerate(TOPOLOGIES[build['topology']]):
        zone = f" ({build['zones'][index][0]})" if role == 'zone' else ''
        lines.append(f'#   output {channel}  {label}{zone}')
    for section, content in config.items():
        lines.append(f'{section}:')
        if isinstance(content, list):
            lines += [f'  - {json.dumps(value)}' for value in content]
        else:
            lines += [f'  {name}: {json.dumps(value)}' for name, value in content.items()]
    return '\n'.join(lines)


def from_yaml(text):
    """Read back what to_yaml writes, and nothing else, so that the printed text itself is checked."""
    config, section = {}, None
    for line in text.splitlines():
        if line.startswith('#'):
            continue
        if not line.startswith(' '):
            section = line.removesuffix(':')
            config[section] = None
        elif line.startswith('  - '):
            config[section] = [*(config[section] or []), json.loads(line[4:])]
        else:
            name, value = line.strip().split(': ', 1)
            config[section] = {**(config[section] or {}), name: json.loads(value)}
    return config


def lint_yaml(build, text):
    """The report of garage_audio.dsp_linter for the YAML of a parsed build."""
    def of_role(role):
        return [label for label, kind, _, _ in TOPOLOGIES[build['topology']] if kind == role] or None

    ported = of_role('sub') if build['ported'] else None
    return lint_dsp_config(
        from_yaml(text), speaker_mode='biamp' if build['biamp'] else None, tweeter_channels=of_role('tweeter'),
        tweeter_hpf_floor_hz=TWEETER_FLOOR_HZ, ported_sub_channels=ported,
        port_tuning_hz=build['port_tuning_hz'] if ported else None)


def emit_yaml(raw):
    """(YAML, linter report) of a valid build. Raises BuildError if the build or its YAML is not clean."""
    build = parse_build(raw)
    if find_issues(build):
        raise BuildError('the build has issues, so there is no configuration for it')
    config = build_config(build)
    text = to_yaml(build, config)
    if from_yaml(text) != config:
        raise BuildError('the YAML does not read back as the same configuration')
    try:
        report = lint_yaml(build, text)
    except DspLinterError as error:
        raise BuildError(f'the linter cannot check this build: {error}') from error
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise BuildError('the linter does not pass the configuration: '
                         + '; '.join([*report['violations'], *report['warnings']]))
    return text, report


# ---- output --------------------------------------------------------------------------------------
def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError) as error:
        reason = error.strerror if isinstance(error, OSError) else 'not valid JSON'
        raise BuildError(f'cannot read {path}: {reason}') from error


def report_lines(report):
    price = '' if report['approx_total_usd'] is None else f", about ${report['approx_total_usd']:,}"
    return [f"{report['name']} ({report['topology']}{price})",
            f"DAC outputs: {report['dac_channels']}, needed: {report['required_dac_channels']}",
            f"Status: {report['status']}",
            *(f"  [{item['code']}] {item['message']}" for item in report['issues']),
            *(f'  note: {note}' for note in report['notes'])]


def print_list(samples, as_json):
    rows = [{'build': key, 'topology': item['topology'], 'approx_total_usd': item['approx_total_usd'],
             'expected_status': item['expected_status']} for key, item in samples.items()]
    if as_json:
        print(json.dumps(rows, indent=2))
        return 0
    print(f"{'Build':<42}{'Topology':<26}{'Approx.':<9}Expected status")
    for row in rows:
        print(f"{row['build']:<42}{row['topology']:<26}{'$' + format(row['approx_total_usd'], ','):<9}{row['expected_status']}")
    return 0


def check_all(samples, as_json):
    results = []
    for key, item in samples.items():
        report = check_build(item)
        results.append({'build': key, 'expected_status': item['expected_status'],
                        'as_expected': report['status'] == item['expected_status'], **report})
    matched = sum(item['as_expected'] for item in results)
    good = matched == len(results)
    if as_json:
        print(json.dumps({'status': 'ALL_AS_EXPECTED' if good else 'UNEXPECTED_RESULT', 'builds': results}, indent=2))
    else:
        for item in results:
            print(f"{'ok  ' if item['as_expected'] else 'FAIL'} {item['build']:<42}{item['status']}")
            if item['issue_codes']:
                print(f"     {', '.join(item['issue_codes'])}")
        print(f'{matched} of {len(results)} builds have the expected status.')
    return 0 if good else 1


def check_one(raw, as_json, with_yaml):
    report = check_build(raw)
    if with_yaml:
        if report['issues']:
            print('\n'.join(report_lines(report)), file=sys.stderr)
            return 1
        text, lint = emit_yaml(raw)
        print(json.dumps({**report, 'camilladsp_yaml': text}, indent=2) if as_json else text)
        print(f"dsp_linter: verdict {lint['verdict']}, {len(lint['violations'])} violations, "
              f"{len(lint['warnings'])} warnings", file=sys.stderr)
        return 0
    print(json.dumps(report, indent=2) if as_json else '\n'.join(report_lines(report)))
    return 1 if report['issues'] else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Check a hardware BOM for Garage Audio. Plays nothing and buys nothing.')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--list', action='store_true', help='list the sample builds')
    action.add_argument('--build', metavar='NAME', help='check one sample build')
    action.add_argument('--all', action='store_true', help='check every sample build against its expected status')
    action.add_argument('--input', metavar='FILE', help='check one build of your own, as JSON')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-yaml', action='store_true', help='print a linted CamillaDSP YAML for a build that passes')
    args = parser.parse_args(argv)
    if args.emit_yaml and (args.list or args.all):
        parser.error('--emit-yaml needs --build or --input')
    try:
        if args.input is not None:
            return check_one(load_json(args.input), args.json, args.emit_yaml)
        samples = load_json(SAMPLES)
        if args.list:
            return print_list(samples, args.json)
        if args.all:
            return check_all(samples, args.json)
        if args.build not in samples:
            raise BuildError(f"no sample build {args.build!r}; use one of: {', '.join(samples)}")
        return check_one(samples[args.build], args.json, args.emit_yaml)
    except BuildError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
