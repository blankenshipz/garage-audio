#!/usr/bin/env python3
"""Recommend a Garage Audio hardware tier and print a speaker-safe CamillaDSP starting point for it.

Standard library only. Reads tiers.json, opens no audio device, writes no file and looks up no price.
Exit status: 0 success, 1 no matching tier or a failed check, 2 wrong arguments.
"""
import argparse
import json
import math
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

# The limits of docs/SPEAKER_SAFETY_ARCHITECTURE.md. Some are stricter than the linter.
LIMITER_DBFS = (-12.0, -0.1)
SHELF_MAX_Q = 0.7071
TWEETER_FLOOR_HZ = 800
DELAY_MS = (0.0, 20.0)
PLAY_CAP_MINUTES = 240


def load_tiers():
    return json.loads((HERE / 'tiers.json').read_text(encoding='utf-8'))


# ---- prices and selection ------------------------------------------------------------------------
def price_range(tier, basis):
    """(low, high) of the required parts; ``reuse`` leaves out the host computer."""
    parts = [item['approx_usd'] for item in tier['bom'] if not item.get('optional')
             and not (basis == 'reuse' and item['part'] == 'Host computer')]
    return sum(low for low, _ in parts), sum(high for _, high in parts)


def matches(tier, args):
    return ((args.channels is None or tier['dac_outputs'] >= args.channels)
            and (not args.biamp or tier['biamp']) and (not args.sub or tier['sub']))


def select(tiers, args):
    """(tier, reason), or (None, reason) if nothing fits."""
    if args.tier:
        return next(tier for tier in tiers if args.tier in (tier['id'], str(tier['number']))), 'You asked for this tier.'
    fitting = sorted((tier for tier in tiers if matches(tier, args)), key=lambda tier: tier['target_usd'])
    if not fitting:
        reason = 'No tier has every feature you asked for.'
        if args.biamp and args.sub:
            reason += (' Active 2-way plus a sub needs 5 outputs, and no Docker layout covers it:'
                       ' plan a CamillaDSP configuration of your own.')
        return None, reason
    if args.budget is None:
        return fitting[0], 'Lowest-cost tier with the features you asked for.'
    affordable = [tier for tier in fitting if tier['target_usd'] <= args.budget]
    if affordable:
        return affordable[-1], f'Highest tier with a target within ${args.budget:,.0f}.'
    short = fitting[0]['target_usd'] - args.budget
    return None, (f"The cheapest match is {fitting[0]['id']}, with a target of about ${fitting[0]['target_usd']:,}: "
                  f'${short:,.0f} over your budget. Reuse parts, or save up.')


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(tier):
    """The CamillaDSP configuration of a tier, as a dict. EQ slots are neutral until you have measured."""
    dsp, alsa = tier['dsp'], tier['alsa']

    def crossover(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': 'LinkwitzRiley' + kind, 'freq': freq, 'order': 4}}

    library = {
        'eq_cut': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 125, 'q': 4.0, 'gain': 0.0}},
        'shelf_cut': {'type': 'Biquad', 'parameters': {'type': 'Lowshelf', 'freq': 100, 'q': 0.7, 'gain': 0.0}},
        'output_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': dsp['limiter_dbfs'], 'soft_clip': True}}}
    if 'sub_crossover_hz' in dsp:
        library['main_highpass'] = crossover('Highpass', dsp['sub_crossover_hz'])
        library['sub_lowpass'] = crossover('Lowpass', dsp['sub_crossover_hz'])
        library['sub_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
            'type': 'ButterworthHighpass', 'freq': dsp['subsonic_hz'], 'order': 4}}
    if 'biamp_crossover_hz' in dsp:
        library['tweeter_highpass'] = crossover('Highpass', dsp['biamp_crossover_hz'])
        library['woofer_lowpass'] = crossover('Lowpass', dsp['biamp_crossover_hz'])
        library['tweeter_pad'] = {'type': 'Gain', 'parameters': {'gain': dsp['tweeter_pad_db'], 'scale': 'dB'}}
    chains = {'full': ['eq_cut', 'shelf_cut'], 'main': ['main_highpass', 'eq_cut', 'shelf_cut'],
              'sub': ['sub_subsonic', 'sub_lowpass'], 'tweeter': ['tweeter_highpass', 'tweeter_pad'],
              'woofer': ['woofer_lowpass', 'eq_cut', 'shelf_cut']}

    filters, mapping, steps = {}, [], []
    labels = [f'unused_{index}' for index in range(alsa['playback_channels'])]
    for output in alsa['outputs']:
        channel, label = output['channel'], output['label']
        labels[channel] = label
        # Two inputs summed at -6.03 dB each stay at or below 0 dB.
        gain = -6.03 if len(output['sources']) == 2 else 0
        mapping.append({'dest': channel, 'sources': [{'channel': source, 'gain': gain} for source in output['sources']]})
        delay = f'delay_{label}'
        library[delay] = {'type': 'Delay', 'parameters': {'delay': dsp['delay_ms'], 'unit': 'ms'}}
        names = [*chains[output['role']], delay, 'output_limiter']  # the limiter is always last
        filters.update((name, library[name]) for name in names)
        steps.append({'type': 'Filter', 'channels': [channel], 'names': names})
    return {
        'devices': {
            'samplerate': dsp['sample_rate_hz'], 'chunksize': dsp['chunksize'],
            'capture': {'type': 'Alsa', 'channels': alsa['capture_channels'], 'device': 'hw:CAPTURE_PLACEHOLDER',
                        'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': alsa['playback_channels'], 'device': 'hw:PLAYBACK_PLACEHOLDER',
                         'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {'route': {'channels': {'in': alsa['capture_channels'], 'out': alsa['playback_channels']},
                             'labels': labels, 'mapping': mapping}},
        'pipeline': [{'type': 'Mixer', 'name': 'route'}, *steps]}


def to_yaml(tier, config):
    """Block YAML with one JSON value for each entry, which is YAML too."""
    lines = [f"# {tier['name']}: CamillaDSP starting point from rig_selector.py",
             '# Replace both device names; match channels and format to what your devices report.',
             '# Crossover, pad and delay are placeholders: take them from data sheets and measurements.',
             '# Never boost. Keep the limiter last. Lint again after every edit.',
             f'# CamillaDSP has no play cap: outside the Garage Audio stack, stop playback within {PLAY_CAP_MINUTES} '
             'minutes yourself.']
    lines += [f"#   output {item['channel']}  {item['label']}: {item['connects_to']}" for item in tier['alsa']['outputs']]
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


# ---- checks --------------------------------------------------------------------------------------
def limit_problems(tier, config):
    """What breaks a limit of the project, also where the linter is looser."""
    problems = []
    for name, spec in config['filters'].items():
        kind, values = spec['type'], spec['parameters']
        if values.get('gain', 0) > 0:
            problems.append(f'{name}: gain above 0 dB')
        if 'shelf' in str(values.get('type')) and values['q'] > SHELF_MAX_Q:
            problems.append(f'{name}: shelf Q above {SHELF_MAX_Q}')
        if kind == 'Limiter' and not LIMITER_DBFS[0] <= values['clip_limit'] <= LIMITER_DBFS[1]:
            problems.append(f'{name}: limiter outside -12 to -0.1 dBFS')
        if kind == 'Delay' and not DELAY_MS[0] <= values['delay'] <= DELAY_MS[1]:
            problems.append(f'{name}: delay outside 0 to 20 ms')
        if name == 'tweeter_highpass' and values['freq'] < TWEETER_FLOOR_HZ:
            problems.append(f'{name}: below {TWEETER_FLOOR_HZ} Hz')
    chains = {step['channels'][0]: step['names'] for step in config['pipeline'] if step['type'] == 'Filter'}
    for output in tier['alsa']['outputs']:
        names = chains.get(output['channel'], [])
        if names[-1:] != ['output_limiter']:
            problems.append(f"{output['label']}: the limiter is not last")
        if output['role'] == 'tweeter' and 'tweeter_highpass' not in names:
            problems.append(f"{output['label']}: no tweeter high-pass")
    return problems


def check(tier):
    """(linter report, problems) of the YAML that --emit-dsp prints."""
    config = build_config(tier)
    loaded = from_yaml(to_yaml(tier, config))
    problems = [] if loaded == config else ['the YAML does not read back as the same configuration']

    def of_role(role):
        return [item['label'] for item in tier['alsa']['outputs'] if item['role'] == role] or None

    subs = of_role('sub')
    report = lint_dsp_config(
        loaded, speaker_mode='biamp' if tier['biamp'] else None, tweeter_channels=of_role('tweeter'),
        tweeter_hpf_floor_hz=tier['dsp'].get('tweeter_floor_hz', TWEETER_FLOOR_HZ), ported_sub_channels=subs,
        port_tuning_hz=tier['dsp']['port_tuning_hz'] if subs else None)
    low, high = price_range(tier, tier['budget_basis'])
    if not low <= tier['target_usd'] <= high:
        problems.append(f"the target of ${tier['target_usd']} is outside its parts, ${low} to ${high}")
    return report, problems + limit_problems(tier, loaded)


def verify(data):
    failed = 0 if data['play_cap_minutes'] == PLAY_CAP_MINUTES else 1
    if failed:
        print(f'FAIL play cap: must be {PLAY_CAP_MINUTES} minutes')
    for tier in data['tiers']:
        report, problems = check(tier)
        errors, warnings = report['violations'], report['warnings']
        good = report['verdict'] == 'pass' and not (errors or warnings or problems)
        failed += not good
        print(f"{'ok  ' if good else 'FAIL'} {tier['id']:<10} {len(tier['alsa']['outputs'])} outputs  "
              f"linter: {len(errors)} errors, {len(warnings)} warnings  project limits: {len(problems)} problems")
        for text in (*errors, *warnings, *problems):
            print(f'     {text}')
    print('All generated configurations passed.' if not failed else f'{failed} checks failed.')
    return 1 if failed else 0


# ---- output --------------------------------------------------------------------------------------
def money(limits):
    return f'${limits[0]:,}-{limits[1]:,}'


def print_table(data):
    print('Garage Audio BOM tiers (approximate USD, not quotes)\n')
    print(f"{'#':<3}{'Tier':<11}{'Target':<9}{'All new':<15}{'Host reused':<15}{'Layout':<11}Docker layout")
    for tier in data['tiers']:
        print(f"{tier['number']:<3}{tier['id']:<11}{'$' + format(tier['target_usd'], ','):<9}"
              f"{money(price_range(tier, 'new')):<15}{money(price_range(tier, 'reuse')):<15}"
              f"{tier['topology']:<11}{tier['docker_layout'] or 'none (own config)'}")
    print('\nNext: --tier starter, --budget 500 --sub, --tier biamp --emit-dsp, or --verify')


def print_tier(data, tier, reason):
    print(f"Tier {tier['number']}: {tier['name']} ({tier['id']})")
    print(f'Why: {reason}\n')
    print('Parts (approximate USD, not quotes)')
    for item in tier['bom']:
        note = ' [optional, not in totals]' if item.get('optional') else ' [reuse if you own it]' if item.get('reusable') else ''
        print(f"  {money(item['approx_usd']):<10}{item['part']}{note}\n            {item['example_class']}")
    print(f"\nTarget: about ${tier['target_usd']:,}. All new: {money(price_range(tier, 'new'))}. "
          f"Host reused: {money(price_range(tier, 'reuse'))}.")
    print(f"{tier['budget_note']}\n")
    print('ALSA channel map (from 0)')
    for item in tier['alsa']['outputs']:
        print(f"  {item['channel']}  {item['label']:<14}{item['connects_to']}")
    print(f"\nDocker layout: {tier['docker_layout'] or 'none, use your own CamillaDSP configuration'}")
    print(f"Host: {tier['host_note']}")
    print(data['evidence_note'])
    print(f"Next: python3 examples/hardware-bom/rig_selector.py --tier {tier['id']} --emit-dsp")


def positive(kind):
    def parse(text):
        try:
            value = kind(text)
        except ValueError:
            value = 0
        if not (math.isfinite(value) and value > 0):
            raise argparse.ArgumentTypeError('must be a number above 0')
        return value
    return parse


def main(argv=None):
    data = load_tiers()
    tiers = data['tiers']
    parser = argparse.ArgumentParser(description='Pick a Garage Audio hardware tier. Plays nothing and buys nothing.')
    parser.add_argument('--budget', type=positive(float), metavar='USD', help='highest target price')
    parser.add_argument('--channels', type=positive(int), metavar='N', help='DAC outputs you need at least')
    parser.add_argument('--biamp', action='store_true', help='active 2-way speakers')
    parser.add_argument('--sub', action='store_true', help='a subwoofer with its own output')
    parser.add_argument('--tier', choices=[name for tier in tiers for name in (tier['id'], str(tier['number']))],
                        metavar='TIER', help='show one tier: ' + ', '.join(tier['id'] for tier in tiers) + ', or 1 to 4')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-dsp', action='store_true', help='print the CamillaDSP YAML of the tier (JSON with --json)')
    parser.add_argument('--verify', action='store_true', help='lint the configuration of every tier')
    args = parser.parse_args(argv)
    chosen = args.budget is not None or args.channels is not None or args.biamp or args.sub
    if args.verify and (chosen or args.tier or args.json or args.emit_dsp):
        parser.error('--verify checks every tier and takes no other option')
    if args.tier and chosen:
        parser.error('--tier cannot be combined with --budget, --channels, --biamp or --sub')
    if args.verify:
        return verify(data)
    if not (args.tier or chosen):
        if args.emit_dsp:
            parser.error('--emit-dsp needs --tier, or a selection such as --budget')
        if args.json:
            print(json.dumps(data, indent=2))
        else:
            print_table(data)
        return 0
    tier, reason = select(tiers, args)
    if tier is None:
        print(json.dumps({'tier': None, 'reason': reason}, indent=2) if args.json else reason,
              file=sys.stdout if args.json else sys.stderr)
        return 1
    if args.emit_dsp:
        report, problems = check(tier)
        if report['verdict'] != 'pass' or problems:
            print(f"Refused: the configuration of {tier['id']} fails its checks. Run --verify.", file=sys.stderr)
            return 1
        config = build_config(tier)
        print(json.dumps(config, indent=2) if args.json else to_yaml(tier, config))
    elif args.json:
        print(json.dumps({'reason': reason, 'price_note': data['price_note'], 'evidence_note': data['evidence_note'],
                          'approx_total_new_usd': price_range(tier, 'new'),
                          'approx_total_host_reused_usd': price_range(tier, 'reuse'), 'tier': tier}, indent=2))
    else:
        print_tier(data, tier, reason)
    return 0


if __name__ == '__main__':
    sys.exit(main())
