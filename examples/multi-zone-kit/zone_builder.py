#!/usr/bin/env python3
"""Multi-zone kit: one multi-channel USB DAC, several zones, one checked CamillaDSP configuration.

Read-only and standard library only: it writes no file, opens no audio device and plays nothing.

  python3 examples/multi-zone-kit/zone_builder.py --list
  python3 examples/multi-zone-kit/zone_builder.py --template garage-plus-patio-4ch
  python3 examples/multi-zone-kit/zone_builder.py --template garage-plus-patio-4ch --emit-dsp
  python3 examples/multi-zone-kit/zone_builder.py --verify

The templates are in zones.json. --verify builds all of them, reads the YAML text back, and checks that with
garage_audio.dsp_linter and with the rules of this kit. A pass judges the configuration, not your wiring, your
amplifiers or the loudness.

Exit status: 0 if all is well; 1 if a template fails a check or zones.json cannot be used; 2 for an invalid option.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from garage_audio.dsp_linter import DspLinterError, lint_dsp_config  # noqa: E402

ZONES_FILE = HERE / 'zones.json'
SUBSONIC_MIN_HZ, SUBSONIC_FACTOR = 18.0, 0.7    # stricter than the linter, which asks for 0.65 of the tuning
OUTDOOR_HPF_MIN_HZ = 60.0
DELAY_MS, LIMITER_DBFS = (0.0, 20.0), (-12.0, -0.1)
TRIM_DB, EQ_DB = (-24.0, 0.0), (-12.0, 0.0)
MONO_SUM_MAX_DB = -6.0
ROLES = ('main', 'ported_sub', 'nearfield', 'outdoor')
EQ_TYPES = {'peaking': 'Peaking', 'lowshelf': 'Lowshelf', 'highshelf': 'Highshelf'}
PASS_TYPES = {'highpass': 'Highpass', 'lowpass': 'Lowpass'}


class KitError(ValueError):
    """zones.json cannot be used."""


# ---- templates -----------------------------------------------------------------------------------
def load_templates():
    """{name: template} in the order of the file."""
    try:
        templates = json.loads(ZONES_FILE.read_text(encoding='utf-8'))['templates']
        result = {template['name']: template for template in templates}
    except OSError as error:
        raise KitError(error.strerror or 'cannot be read') from None
    except (ValueError, KeyError, TypeError) as error:
        raise KitError(f'not a list of templates ({type(error).__name__}: {error})') from None
    if not result or len(result) != len(templates):
        raise KitError('needs at least one template, and every name only once')
    return result


def outputs_of(template):
    """(zone, output, chain) of every routed output, by channel."""
    found = [(zone, output, zone['chains'][output['chain']])
             for zone in template['zones'] for output in zone['outputs']]
    return sorted(found, key=lambda item: item[1]['channel'])


def subsonic_floor(tuning_hz):
    return max(SUBSONIC_MIN_HZ, SUBSONIC_FACTOR * tuning_hz)


# ---- CamillaDSP configuration --------------------------------------------------------------------
def camilla_filter(item):
    kind = item['type']
    if kind in PASS_TYPES:
        return {'type': 'BiquadCombo', 'parameters': {
            'type': item['family'] + PASS_TYPES[kind], 'freq': item['freq_hz'], 'order': item['order']}}
    if kind in EQ_TYPES:
        return {'type': 'Biquad', 'parameters': {
            'type': EQ_TYPES[kind], 'freq': item['freq_hz'], 'q': item['q'], 'gain': item['gain_db']}}
    raise KitError(f'unknown filter type {kind!r}')


def build_config(template):
    """The CamillaDSP configuration of a template: one mixer, then one filter chain per group of outputs."""
    rows, filters, steps = outputs_of(template), {}, []
    labels = [None] * template['dac_channels']
    for _, output, _ in rows:
        labels[output['channel']] = output['label']
    for spare in template['spare_channels']:
        labels[spare['channel']] = f"spare_{spare['channel']}"
    for zone in template['zones']:
        for name, chain in zone['chains'].items():
            names = []

            def add(suffix, value):
                if f'{name}_{suffix}' in filters:
                    raise KitError(f'the filter {name}_{suffix} exists twice')
                filters[f'{name}_{suffix}'] = value
                names.append(f'{name}_{suffix}')
            number = 0
            for item in chain['filters']:
                if item['type'] in PASS_TYPES:
                    add(item['type'], camilla_filter(item))
                else:
                    number += 1
                    add(f'eq_{number}', camilla_filter(item))
            if chain['trim_db']:
                add('trim', {'type': 'Gain', 'parameters': {'gain': chain['trim_db']}})
            if chain['delay_ms']:
                add('delay', {'type': 'Delay', 'parameters': {'delay': chain['delay_ms'], 'unit': 'ms'}})
            add('limiter', {'type': 'Limiter', 'parameters': {'clip_limit': chain['limiter_dbfs'], 'soft_clip': True}})
            channels = [output['channel'] for _, output, _ in rows if output['chain'] == name]
            steps.append({'type': 'Filter', 'channels': channels, 'names': names})
    return {
        'devices': {
            'samplerate': template['sample_rate_hz'], 'chunksize': 1024, 'volume_limit': 0.0,
            'capture': {'type': 'Alsa', 'channels': template['capture_channels'], 'device': 'hw:CAPTURE_PLACEHOLDER',
                        'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': template['dac_channels'], 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'route': {
            'channels': {'in': template['capture_channels'], 'out': template['dac_channels']}, 'labels': labels,
            'mapping': [{'dest': output['channel'], 'sources': [
                {'channel': source['capture'], 'gain': source['gain_db']} for source in output['sources']]}
                for _, output, _ in rows]}},
        'pipeline': [{'type': 'Mixer', 'name': 'route'}, *steps]}


# ---- YAML ----------------------------------------------------------------------------------------
def scalar(value):
    """JSON text is valid YAML; names of plain letters need no quotes."""
    if isinstance(value, str) and value.isascii() and value.replace('_', 'a').isalnum() and value[0].isalpha() \
            and value.lower() not in ('true', 'false', 'null', 'yes', 'no', 'on', 'off', 'y', 'n'):
        return value
    return json.dumps(value, allow_nan=False)


def yaml_lines(value, indent=0):
    """Block YAML for objects, and lists of plain values on one line."""
    pad = ' ' * indent
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict):
                yield f'{pad}{scalar(key)}:'
                yield from yaml_lines(item, indent + 2)
            elif isinstance(item, list) and any(isinstance(entry, dict) for entry in item):
                yield f'{pad}{scalar(key)}:'
                yield from yaml_lines(item, indent + 2)
            elif isinstance(item, list):
                yield f"{pad}{scalar(key)}: [{', '.join(map(scalar, item))}]"
            else:
                yield f'{pad}{scalar(key)}: {scalar(item)}'
    else:
        for entry in value:
            first, *rest = yaml_lines(entry, indent + 2)
            yield f'{pad}- {first.lstrip()}'
            yield from rest


def to_yaml(template, config):
    head = [f"# {template['name']}: {template['title']}",
            '# Generated by examples/multi-zone-kit/zone_builder.py. Example values, not applied.',
            '# Replace both hw: placeholders, and the formats if your devices need others.',
            '# Channels count from 0. The limiter is the last filter of every routed output.']
    head += [f"# Channel {spare['channel']} is spare: {spare['note']}" for spare in template['spare_channels']]
    return '\n'.join([*head, *yaml_lines(config)]) + '\n'


def parse_yaml(text):
    """Read YAML back with the standard library reader of examples/dsp-linter."""
    path = ROOT / 'examples/dsp-linter/lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('multi_zone_kit_yaml_reader', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.parse_yaml(text)


# ---- checks --------------------------------------------------------------------------------------
def inside(value, limits):
    return type(value) in (int, float) and limits[0] <= value <= limits[1]


def template_problems(template):
    """What is wrong with the definition itself."""
    problems, rows = [], outputs_of(template)
    routed = [output['channel'] for _, output, _ in rows]
    every = routed + [spare['channel'] for spare in template['spare_channels']]
    if sorted(every) != list(range(template['dac_channels'])):
        problems.append('every DAC channel must be routed once or listed once in spare_channels')
    declared = template['linter'].get('ported_sub_channels', [])
    if sorted(declared) != [output['channel'] for _, output, _ in rows if output['role'] == 'ported_sub']:
        problems.append('linter.ported_sub_channels must list exactly the outputs with the role ported_sub')
    for zone, output, _ in rows:
        if output['role'] not in ROLES:
            problems.append(f"{output['label']}: unknown role {output['role']!r}")
    for zone in template['zones']:
        for name, chain in zone['chains'].items():
            if name not in [output['chain'] for output in zone['outputs']]:
                problems.append(f'{name}: no output uses this chain')
            if not inside(chain['trim_db'], TRIM_DB):
                problems.append(f'{name}: the trim must be from {TRIM_DB[0]:g} to {TRIM_DB[1]:g} dB')
            for item in chain['filters']:
                if item['type'] in EQ_TYPES and not inside(item['gain_db'], EQ_DB):
                    problems.append(f'{name}: EQ must be from {EQ_DB[0]:g} to {EQ_DB[1]:g} dB')
    return problems


def config_problems(template, config, report):
    """The rules of this kit, on the configuration that was read back and on what the linter saw in it."""
    problems, seen = [], {channel['channel']: channel for channel in report['channels']}
    sources = {row['dest']: row['sources'] for row in config['mixers']['route']['mapping']}
    for _, output, _ in outputs_of(template):
        label, channel = output['label'], seen.get(output['channel'])
        if channel is None:
            problems.append(f'{label}: not routed')
            continue
        if not inside(channel['delay_ms'], DELAY_MS):
            problems.append(f'{label}: the delay must be from {DELAY_MS[0]:g} to {DELAY_MS[1]:g} ms')
        if not inside(channel['limiter_ceiling_db'], LIMITER_DBFS):
            problems.append(f'{label}: the limiter must be from {LIMITER_DBFS[0]:g} to {LIMITER_DBFS[1]:g} dBFS')
        mix = [source['gain'] for source in sources[output['channel']]]
        if len(mix) > 1 and max(mix) > MONO_SUM_MAX_DB:
            problems.append(f'{label}: every source of a mono sum must be at {MONO_SUM_MAX_DB:g} dB or lower')
        corner = channel['highpass_hz'] or 0.0
        if output['role'] == 'ported_sub':
            floor = subsonic_floor(template['linter']['port_tuning_hz'])
            if corner < floor:
                problems.append(f'{label}: the subsonic high-pass is at {corner:g} Hz and must be at {floor:g} Hz or above')
        if output['role'] == 'outdoor' and corner < OUTDOOR_HPF_MIN_HZ:
            problems.append(f'{label}: an outdoor speaker needs a high-pass at {OUTDOOR_HPF_MIN_HZ:g} Hz or above')
    return problems


def verify(template):
    """The result of every check of one template."""
    result = {'template': template['name'], 'ok': False, 'verdict': None, 'verdict_yaml': None, 'violations': [],
              'warnings': [], 'kit_problems': [], 'routed_outputs': 0}
    try:
        problems = template_problems(template)
        config = build_config(template)
        reread = parse_yaml(to_yaml(template, config))
        if reread != config:
            problems.append('the YAML text does not read back as the same configuration')
        reports = [lint_dsp_config(item, **template['linter']) for item in (config, reread)]
        problems += config_problems(template, reread, reports[1])
    except (KitError, DspLinterError, ValueError, KeyError, TypeError, AttributeError) as error:
        result['kit_problems'] = [f'cannot be built ({type(error).__name__}: {error})']
        return result
    result.update(verdict=reports[0]['verdict'], verdict_yaml=reports[1]['verdict'], kit_problems=problems,
                  routed_outputs=len(reports[1]['channels']))
    for key in ('violations', 'warnings'):
        result[key] = list(dict.fromkeys(text for report in reports for text in report[key]))
    result['ok'] = (result['verdict'] == result['verdict_yaml'] == 'pass'
                    and not (result['violations'] or result['warnings'] or problems))
    return result


# ---- output --------------------------------------------------------------------------------------
def summary(template):
    """The channel map of a template, ready for JSON."""
    rows = []
    for zone, output, chain in outputs_of(template):
        rows.append({'channel': output['channel'], 'zone': zone['id'], 'label': output['label'], 'role': output['role'],
                     'sources': output['sources'], 'filters': chain['filters'], 'trim_db': chain['trim_db'],
                     'delay_ms': chain['delay_ms'], 'limiter_dbfs': chain['limiter_dbfs']})
    result = {key: template[key] for key in ('name', 'title', 'summary', 'dac_channels', 'capture_channels',
                                             'sample_rate_hz')}
    result.update(outputs=rows, spare_channels=template['spare_channels'], linter=template['linter'])
    tuning = template['linter'].get('port_tuning_hz')
    if tuning is not None:
        result['subsonic_floor_hz'] = round(subsonic_floor(tuning), 4)
    return result


def source_text(sources):
    names = '+'.join('LR'[source['capture']] if source['capture'] < 2 else str(source['capture']) for source in sources)
    return names if len(sources) == 1 else f"{names} at {sources[0]['gain_db']:.2f} dB"


def filter_text(item):
    if item['type'] in PASS_TYPES:
        return f"{'HPF' if item['type'] == 'highpass' else 'LPF'} {item['freq_hz']:g} Hz"
    return f"{item['type']} {item['freq_hz']:g} Hz {item['gain_db']:g} dB"


def summary_text(template):
    data = summary(template)
    lines = [f"{data['name']}: {data['title']}",
             f"{data['dac_channels']} DAC channels, {data['capture_channels']} capture channels, "
             f"{data['sample_rate_hz']} Hz", '']
    for row in data['outputs']:
        lines.append(f"  ch {row['channel']}  {row['label']:<13} {source_text(row['sources']):<17} trim {row['trim_db']:g} dB, "
                     f"delay {row['delay_ms']:g} ms, limiter {row['limiter_dbfs']:g} dBFS")
        lines.append(f"{'':<8}{', '.join(map(filter_text, row['filters']))}")
    lines += [f"  ch {spare['channel']}  spare: {spare['note']}" for spare in data['spare_channels']]
    if 'subsonic_floor_hz' in data:
        lines += ['', f"Subsonic floor: max({SUBSONIC_MIN_HZ:g}, {SUBSONIC_FACTOR:g} x "
                      f"{data['linter']['port_tuning_hz']:g}) = {data['subsonic_floor_hz']:g} Hz"]
    return '\n'.join(lines)


def list_text(templates):
    lines = ['Multi-zone templates:']
    for template in templates.values():
        lines += [f"  {template['name']}", f"      {template['title']}", f"      {template['summary']}"]
    return '\n'.join(lines)


def verify_text(results):
    lines = []
    for result in results:
        lines.append(f"{'PASS' if result['ok'] else 'FAIL'}  {result['template']}: {result['routed_outputs']} outputs, "
                     f"linter {result['verdict']}, YAML read back {result['verdict_yaml']}, "
                     f"{len(result['violations'])} violations, {len(result['warnings'])} warnings, "
                     f"{len(result['kit_problems'])} kit problems")
        for key, name in (('violations', 'violation'), ('warnings', 'warning'), ('kit_problems', 'kit rule')):
            lines += [f'      {name}: {text}' for text in result[key]]
    passed = sum(result['ok'] for result in results)
    lines += ['', f"{'PASS' if passed == len(results) else 'FAIL'}: {passed} of {len(results)} templates passed. "
                  'Nothing was written, applied or played.']
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Build and check CamillaDSP configurations for several zones on one multi-channel DAC.',
        epilog='Without --list, --emit-dsp or --verify it prints the channel map of the template. Read-only.',
        allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--list', action='store_true', help='list the templates')
    action.add_argument('--emit-dsp', action='store_true', help='print the CamillaDSP configuration as YAML')
    action.add_argument('--verify', action='store_true', help='build and check all templates')
    parser.add_argument('--template', metavar='NAME', help='template to use (default: the first one)')
    parser.add_argument('--json', action='store_true', help='print JSON instead of text or YAML')
    args = parser.parse_args(argv)
    try:
        templates = load_templates()
        if args.template is not None and args.template not in templates:
            print(f"error: unknown template {args.template!r}. Choose from: {', '.join(templates)}", file=sys.stderr)
            return 2
        status = 0
        template = templates[args.template] if args.template is not None else next(iter(templates.values()))
        if args.list:
            data, text = [summary(item) for item in templates.values()] if args.json else None, list_text(templates)
        elif args.verify:
            data = [verify(item) for item in templates.values()]
            text, status = verify_text(data), 0 if all(item['ok'] for item in data) else 1
        elif args.emit_dsp:
            data = build_config(template)
            text = to_yaml(template, data).rstrip('\n')
        else:
            data, text = summary(template), summary_text(template)
    except KitError as error:
        print(f'error: zones.json: {error}', file=sys.stderr)
        return 1
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        print(f'error: zones.json: a template is incomplete ({type(error).__name__}: {error})', file=sys.stderr)
        return 1
    print(json.dumps(data, indent=2, allow_nan=False) if args.json else text)
    return status


if __name__ == '__main__':
    sys.exit(main())
