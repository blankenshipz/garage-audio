#!/usr/bin/env python3
"""Estimate whether a class of computer fits a CamillaDSP workload. Standard library only, Python 3.9 or newer.

It reads profiles.json next to this file and nothing else: no audio device, network or host information.
Every figure is a planning estimate, not a measurement. Exit status: 0 for every valid run, whatever the
verdict; 2 for arguments that are refused.
"""
import argparse
import json
import math
from pathlib import Path
import sys

PROFILES = Path(__file__).resolve().parent / 'profiles.json'
SAMPLE_RATES = (44100, 48000, 88200, 96000, 176400, 192000)
MIN_CHANNELS, MAX_CHANNELS = 2, 16
MAX_BIQUADS, MAX_FIR_TAPS = 256, 1048576
BYTES_PER_SAMPLE = 4
FULL_SPEED_BYTES_PER_MS = 1023  # largest isochronous packet of a 12 Mbit/s USB device
VERDICTS = ('PASS', 'WARN', 'OVERLOAD')
CAVEAT = 'Planning estimates, not measurements. Nothing was played or changed.'


def load_profiles():
    return json.loads(PROFILES.read_text(encoding='utf-8'))


def rate_class(samplerate):
    return '48k' if samplerate <= 48000 else '96k' if samplerate <= 96000 else '192k'


def cpu_percent(tier, model, channels, samplerate, biquads, fir_taps):
    """Percent of one core, with the cost assumptions of docs/dsp-pipeline-budget-engine.md.

    The chunk is fixed here, so that a higher sample rate can never look cheaper than a lower one.
    """
    chunk = model['model_chunk_frames']
    per_channel = 9 * biquads + 10 + 4 + 8  # biquads, sample format, two mixer cells, limiter
    if fir_taps:  # partitioned FFT convolution
        per_channel += 10 * math.log2(2 * chunk) + 8 * math.ceil(fir_taps / chunk) * (chunk + 1) / chunk
    flops = 2 * 10 + tier['resampler_flops_per_sample'] + channels * per_channel  # stereo capture
    capacity = model['base_mflops'] * 1e6 * tier['dsp_capacity_factor']
    wakeups = tier['wakeup_us_per_chunk'] * 1e-6 * samplerate / chunk
    return 100 * (flops * samplerate / capacity + wakeups)


def ram_mb(tier, channels, chunksize, queuelimit, fir_taps, full_stack):
    budget = tier['ram_budget_mb']
    parts = budget if full_stack else ('host_os', 'camilladsp')
    buffers = channels * chunksize * (queuelimit + 2) * 8 + channels * fir_taps * 8
    return sum(budget[name] for name in parts) + math.ceil(buffers / 2 ** 20)


def evaluate(tier, model, channels, samplerate, biquads, fir_taps, full_stack):
    level, notes = 0, []

    def flag(severity, text):
        nonlocal level
        level = max(level, severity)
        notes.append(text)

    def limit(value, what, warn, overload):
        if value > overload:
            flag(2, f'Estimated {what} is above {overload:g} %.')
        elif value > warn:
            flag(1, f'Estimated {what} is above {warn:g} %.')

    recommended = dict(tier['recommended'][rate_class(samplerate)])
    cpu = cpu_percent(tier, model, channels, samplerate, biquads, fir_taps)
    ram = ram_mb(tier, channels, recommended['chunksize'], recommended['queuelimit'], fir_taps, full_stack)
    limit(cpu, 'DSP load of one core', model['cpu_warn_above_percent'], model['cpu_overload_above_percent'])
    limit(100 * ram / tier['ram_mb'], 'memory use', model['ram_warn_above_percent'], model['ram_overload_above_percent'])
    if full_stack and not tier['full_stack']:
        flag(2, 'The full stack runs on Linux x86_64 (amd64) only, so it cannot run on this tier.')
    if full_stack and channels > model['docker_stack_max_channels']:
        flag(1, f"The Docker stack has at most {model['docker_stack_max_channels']} outputs: more need your own "
                'CamillaDSP configuration.')
    if channels > tier['max_channels']:
        flag(1, f"More than the {tier['max_channels']} channels suggested for this tier.")
    if samplerate > tier['max_safe_samplerate']:
        flag(1, f"Above the {tier['max_safe_samplerate']} Hz suggested for this tier.")
    if channels * BYTES_PER_SAMPLE * samplerate / 1000 > FULL_SPEED_BYTES_PER_MS:
        notes.append('Needs a high-speed (480 Mbit/s) USB DAC. This does not change the verdict.')
    return {
        'tier': tier['id'],
        'tier_name': tier['name'],
        'channels': channels,
        'samplerate': samplerate,
        'biquads_per_channel': biquads,
        'fir_taps': fir_taps,
        'with_music_assistant': full_stack,
        'estimated_dsp_cpu_percent': round(cpu, 2),
        'total_stack_ram_mb': ram,
        'usb_audio_bandwidth_mbps': round(channels * BYTES_PER_SAMPLE * samplerate * 8 / 1e6, 4),
        'recommended': recommended,
        'buffer_latency_ms': round(1000 * recommended['chunksize'] * recommended['queuelimit'] / samplerate, 2),
        'verdict': VERDICTS[level],
        'notes': notes,
        'basis': 'estimate',
    }


def whole_number(low, high):
    def convert(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError('must be a whole number') from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be from {low} to {high}')
        return value
    return convert


def build_parser(tier_ids):
    parser = argparse.ArgumentParser(description='Estimate whether a class of computer fits a CamillaDSP workload.',
                                     epilog=CAVEAT, allow_abbrev=False)
    parser.add_argument('--tier', choices=tier_ids, help='hardware tier, see --list-tiers')
    parser.add_argument('--channels', type=whole_number(MIN_CHANNELS, MAX_CHANNELS), default=2, metavar='N',
                        help=f'output channels, {MIN_CHANNELS} to {MAX_CHANNELS} (default 2)')
    parser.add_argument('--samplerate', type=int, choices=SAMPLE_RATES, default=48000, help='in Hz (default 48000)')
    parser.add_argument('--biquads-per-ch', type=whole_number(0, MAX_BIQUADS), default=8, metavar='N',
                        help=f'biquad filters on each channel, 0 to {MAX_BIQUADS} (default 8)')
    parser.add_argument('--fir-taps', type=whole_number(0, MAX_FIR_TAPS), default=0, metavar='N',
                        help=f'FIR taps on each channel, 0 to {MAX_FIR_TAPS} (default 0)')
    stack = parser.add_mutually_exclusive_group()
    stack.add_argument('--with-ma', dest='with_ma', action='store_true', default=None,
                       help='the full stack with Music Assistant, dashboard and agent (default on x86_64 tiers)')
    stack.add_argument('--no-ma', dest='with_ma', action='store_false',
                       help='only a CamillaDSP that you manage yourself (default on Raspberry Pi tiers)')
    parser.add_argument('--json', action='store_true', help='print one JSON object')
    parser.add_argument('--list-tiers', action='store_true', help='list the tiers and exit')
    return parser


def print_report(result):
    recommended = result['recommended']
    print(f"{result['tier']} ({result['tier_name']}): {result['verdict']}")
    print(f"  workload:  {result['channels']} ch at {result['samplerate']} Hz, "
          f"{result['biquads_per_channel']} biquads and {result['fir_taps']} FIR taps per channel")
    print(f"  software:  {'full stack with Music Assistant' if result['with_music_assistant'] else 'CamillaDSP alone'}")
    print(f"  DSP CPU:   {result['estimated_dsp_cpu_percent']:.2f} % of one core")
    print(f"  RAM:       {result['total_stack_ram_mb']} MB, operating system included")
    print(f"  USB audio: {result['usb_audio_bandwidth_mbps']:.2f} Mbit/s")
    print(f"  try first: chunksize {recommended['chunksize']}, queuelimit {recommended['queuelimit']}, "
          f"resampler {recommended['resampler']} (up to {result['buffer_latency_ms']:.1f} ms of buffer)")
    for note in result['notes']:
        print(f'  - {note}')
    print(CAVEAT)


def main(argv=None):
    profiles = load_profiles()
    tiers = {tier['id']: tier for tier in profiles['tiers']}
    parser = build_parser(list(tiers))
    args = parser.parse_args(argv)
    if args.list_tiers:
        if args.json:
            print(json.dumps({'tiers': [{key: tier[key] for key in ('id', 'name', 'arch', 'full_stack')}
                                        for tier in tiers.values()]}, indent=2))
        else:
            for tier in tiers.values():
                print(f"{tier['id']:<18}{tier['name']:<27}"
                      f"{'full stack possible, not tested' if tier['full_stack'] else 'not for the full stack'}")
        return 0
    if args.tier is None:
        parser.error('--tier is required (see --list-tiers)')
    tier = tiers[args.tier]
    full_stack = tier['full_stack'] if args.with_ma is None else args.with_ma
    result = evaluate(tier, profiles['model'], args.channels, args.samplerate, args.biquads_per_ch, args.fir_taps,
                      full_stack)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print_report(result)
    return 0


if __name__ == '__main__':
    sys.exit(main())
