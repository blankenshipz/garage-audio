#!/usr/bin/env python3
"""Audio benchmarks: how long do the checks and calculations of this project take on this computer?

Standard library and the repository's garage_audio modules only. No network, no audio and no device is opened.
The only files written are temporary configurations for CamillaDSP, and only when a CamillaDSP binary is found.

  python3 examples/audio-benchmarks/run_benchmarks.py
  python3 examples/audio-benchmarks/run_benchmarks.py --quick --json
  python3 examples/audio-benchmarks/run_benchmarks.py --verify
  python3 examples/audio-benchmarks/run_benchmarks.py --camilladsp PATH
  python3 examples/audio-benchmarks/run_benchmarks.py --tiers

For each of three profiles (stereo, 2.1, bi-amp) it times: building the CamillaDSP configuration, linting it,
evaluating its frequency response, and, if there is a binary, `camilladsp --check` including process startup.
It also times a pure-Python biquad loop and a subwoofer alignment solve on a synthetic room.

The numbers describe this computer and this Python. They are not CamillaDSP's real-time load.
--verify checks results that do not depend on speed. It never fails because a computer is slow.

Exit status: 0 for success; 1 if a check of --verify or a `camilladsp --check` fails; 2 for an invalid option.
"""
import argparse
import cmath
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import audio_config, dsp_linter, multisub_optimizer  # noqa: E402

SCHEMA_VERSION = 1
FIXTURES = Path(__file__).resolve().with_name('hardware-tiers.json')
TIER_IDS = ('raspberry-pi-4', 'raspberry-pi-5', 'intel-n100-mini-pc', 'repurposed-office-pc', 'generic-arm-sbc')
BASES = ('measured', 'vendor', 'estimate')
RATE = 48000
DEVICE_CHANNELS = 4
ROOM_PRESET = 'garage_dual_corners'
MAX_PEQ = 2

PROFILES = {
    'stereo': {'spec': {'layout': 'stereo', 'left': 1, 'right': 2, 'sub': None, 'crossover_hz': 80,
                        'headroom_db': -6}, 'lint': {}},
    '2.1': {'spec': {'layout': '2.1', 'left': 1, 'right': 2, 'sub': 3, 'crossover_hz': 80, 'headroom_db': -6},
            'lint': {}},
    'bi-amp': {'spec': {'schema': 2, 'layout': 'bi-amp', 'headroom_db': -6,
                        'outputs': {'high_left': 1, 'high_right': 2, 'low_left': 3, 'low_right': 4},
                        'crossover': {'tweeter_highpass_hz': 2000}},
               'lint': {'speaker_mode': 'biamp', 'tweeter_channels': [0, 1]}},
}


# ---- work ----------------------------------------------------------------------------------------
def build_config(name, output='unused.raw'):
    """The configuration that the project compiles for a profile. Its playback is a file, not a device."""
    return audio_config.compile_graph(PROFILES[name]['spec'], output, channels=DEVICE_CHANNELS)


def lint(name, config):
    return dsp_linter.lint_dsp_config(config, **PROFILES[name]['lint'])


def response(config):
    return dsp_linter.analyze_chain_response(config)


def biquad_loop(samples, sections):
    """Run a test signal through a cascade of identical low-pass biquads (RBJ, Q 0.707, 80 Hz)."""
    omega = 2 * math.pi * 80 / RATE
    alpha = math.sin(omega) / math.sqrt(2)
    a0 = 1 + alpha
    b0 = b2 = (1 - math.cos(omega)) / 2 / a0
    b1 = (1 - math.cos(omega)) / a0
    a1 = -2 * math.cos(omega) / a0
    a2 = (1 - alpha) / a0
    signal = [math.sin(2 * math.pi * 60 * index / RATE) for index in range(samples)]
    for _ in range(sections):
        z1 = z2 = 0.0
        for index, value in enumerate(signal):
            out = b0 * value + z1
            z1 = b1 * value - a1 * out + z2
            z2 = b2 * value - a2 * out
            signal[index] = out
    return signal


def room_data():
    return multisub_optimizer.generate_synthetic_room_responses(preset=ROOM_PRESET)


def solve(data):
    return multisub_optimizer.optimize_multisub(data, max_peq=MAX_PEQ)


# ---- CamillaDSP ----------------------------------------------------------------------------------
def find_camilladsp(option):
    """The binary to use, or None. A given path that cannot run is an error."""
    if option is None:
        return shutil.which('camilladsp')
    path = Path(option)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError('--camilladsp: not an executable file')
    return str(path.resolve())


def camilladsp_version(binary):
    try:
        done = subprocess.run([binary, '--version'], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r'\d+\.\d+\.\d+', done.stdout)
    return found.group() if found else None


def camilladsp_check(binary, path):
    """Run `camilladsp --check`, which reads the file and exits. True if it accepts the configuration."""
    try:
        return subprocess.run([binary, '--check', str(path)], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def write_config(directory, name):
    path = Path(directory) / f'{name}.json'
    path.write_text(json.dumps(build_config(name, str(Path(directory) / 'unused.raw'))), encoding='utf-8')
    return path


def bench_camilladsp(binary, repeats):
    if binary is None:
        return {'status': 'skipped', 'reason': 'no camilladsp binary on PATH and no --camilladsp option'}
    result = {'status': 'ran', 'version': camilladsp_version(binary), 'profiles': {}}
    with tempfile.TemporaryDirectory() as directory:
        for name in PROFILES:
            path = write_config(directory, name)
            if not camilladsp_check(binary, path):
                result['status'] = 'failed'
                result['profiles'][name] = {'accepted': False}
                continue
            result['profiles'][name] = {'accepted': True,
                                        **measure(lambda: camilladsp_check(binary, path), repeats)}
    return result


# ---- measuring -----------------------------------------------------------------------------------
def measure(work, repeats, warmup=1):
    """Milliseconds of `repeats` calls after `warmup` calls that do not count."""
    for _ in range(warmup):
        work()
    times = []
    for _ in range(repeats):
        start = time.perf_counter()
        work()
        times.append((time.perf_counter() - start) * 1000)
    return {'repeats': repeats, 'median_ms': round(statistics.median(times), 3),
            'min_ms': round(min(times), 3), 'max_ms': round(max(times), 3)}


def peak_memory_mib():
    """The largest memory use of this Python process so far, or None where the system does not say."""
    try:
        import resource
    except ImportError:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return round(peak / (1024 * 1024 if sys.platform == 'darwin' else 1024), 1)


def environment():
    """Coarse facts only: no host name, user, path or device."""
    machine = platform.machine().lower()
    known = {'x86_64': 'x86_64', 'amd64': 'x86_64', 'aarch64': 'arm64', 'arm64': 'arm64', 'armv7l': 'armv7',
             'armv6l': 'armv6'}
    return {'system': platform.system(), 'arch': known.get(machine, 'other'), 'python': platform.python_version()}


def run_benchmarks(binary, quick):
    repeats = 3 if quick else 15
    samples, sections = (4800 if quick else RATE), 8
    profiles = {}
    for name in PROFILES:
        config = build_config(name)
        profiles[name] = {'verdict': lint(name, config)['verdict'],
                          'build': measure(lambda: build_config(name), repeats),
                          'lint': measure(lambda: lint(name, config), repeats),
                          'response': measure(lambda: response(config), repeats)}
    loop = measure(lambda: biquad_loop(samples, sections), repeats)
    loop.update(samples=samples, sections=sections,
                million_sample_sections_per_s=round(samples * sections / loop['median_ms'] / 1000, 2))
    data = room_data()
    solver = measure(lambda: solve(data), 1 if quick else 5, warmup=0 if quick else 1)
    solver.update(solver='multisub_optimizer.optimize_multisub', room_preset=ROOM_PRESET,
                  subs=len(data['responses']), seats=len(data['seat_names']), points=len(data['freqs_hz']),
                  max_peq=MAX_PEQ)
    return {'schema_version': SCHEMA_VERSION, 'quick': quick, 'environment': environment(), 'profiles': profiles,
            'camilladsp': bench_camilladsp(binary, repeats), 'biquad_loop': loop, 'room_solve': solver,
            'peak_memory_mib': peak_memory_mib()}


def _timing(entry):
    return f"{entry['median_ms']:>10.3f} ms   (min {entry['min_ms']:.3f}, max {entry['max_ms']:.3f}, n={entry['repeats']})"


def format_report(report):
    env = report['environment']
    lines = [f"Audio benchmarks: {env['system']} {env['arch']}, Python {env['python']}"
             f"{', quick mode' if report['quick'] else ''}",
             'Median of the repeats. Timings vary from run to run and from computer to computer.', '']
    for name, entry in report['profiles'].items():
        lines.append(f"Profile {name} (lint verdict: {entry['verdict']})")
        for key, label in (('build', 'build config'), ('lint', 'lint'), ('response', 'frequency response')):
            lines.append(f'  {label:<20}{_timing(entry[key])}')
    camilla = report['camilladsp']
    lines.append('')
    if camilla['status'] == 'skipped':
        lines.append(f"CamillaDSP --check: skipped, {camilla['reason']}")
    else:
        lines.append(f"CamillaDSP {camilla['version'] or '(version unknown)'} --check, including process startup")
        for name, entry in camilla['profiles'].items():
            lines.append(f'  {name:<20}' + (_timing(entry) if entry['accepted'] else 'REJECTED'))
    loop, solver = report['biquad_loop'], report['room_solve']
    lines += ['', f"Pure-Python biquad loop, {loop['samples']} samples x {loop['sections']} sections",
              f"  {'time':<20}{_timing(loop)}",
              f"  {'throughput':<20}{loop['million_sample_sections_per_s']:>10.2f} million sample-sections per second",
              "  This is Python speed. It is not CamillaDSP's real-time load.", '',
              f"Subwoofer alignment, synthetic room: {solver['subs']} subs, {solver['seats']} seats, "
              f"{solver['points']} points, up to {solver['max_peq']} cuts",
              f"  {'solve':<20}{_timing(solver)}"]
    if report['peak_memory_mib'] is not None:
        lines += ['', f"Peak memory of this Python process: {report['peak_memory_mib']} MiB"]
    return '\n'.join(lines)


# ---- tiers ---------------------------------------------------------------------------------------
def fixture_problems(data):
    """Why the hardware tiers are not usable: a list of texts, empty when they are."""
    if not isinstance(data, dict) or data.get('schema') != 'garage-audio/hardware-tiers' \
            or data.get('schema_version') != SCHEMA_VERSION or not isinstance(data.get('tiers'), list):
        return ['wrong schema']
    problems = []
    if tuple(tier.get('id') for tier in data['tiers']) != TIER_IDS:
        problems.append('wrong tiers')
    for tier in data['tiers']:
        name = tier.get('id')
        if type(tier.get('full_stack')) is not bool or not tier.get('name') or not tier.get('roles'):
            problems.append(f'{name}: name, roles or full_stack is missing')
        if name in ('raspberry-pi-4', 'raspberry-pi-5', 'generic-arm-sbc') and tier.get('full_stack') is not False:
            problems.append(f'{name}: the full stack is x86_64 only')
        for key, figure in (tier.get('figures') or {'none': {}}).items():
            basis = figure.get('basis')
            if not figure.get('value') or basis not in BASES:
                problems.append(f'{name}.{key}: needs a value and a basis')
            elif basis == 'measured':
                problems.append(f'{name}.{key}: no machine of this tier was measured')
            elif (basis == 'vendor') != str(figure.get('source', '')).startswith('https://'):
                problems.append(f'{name}.{key}: a vendor figure, and only that, has a source URL')
    return problems


def load_fixtures():
    return json.loads(FIXTURES.read_text(encoding='utf-8'))


def format_tiers(data):
    lines = [data['note']]
    for tier in data['tiers']:
        lines += ['', f"{tier['name']}: full stack {'possible (x86_64)' if tier['full_stack'] else 'NOT supported'}",
                  f"  {tier['roles']}"]
        lines += [f"  {key:<24}{figure['value']}  [{figure['basis']}]" for key, figure in tier['figures'].items()]
    return '\n'.join(lines)


# ---- verify --------------------------------------------------------------------------------------
def _finite(value):
    if isinstance(value, dict):
        return all(_finite(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return all(_finite(item) for item in value)
    if isinstance(value, (float, complex)):
        return cmath.isfinite(value)
    return True


def verify(binary):
    """(name, passed) for every check that does not depend on speed."""
    checks = [('hardware tiers are valid', not fixture_problems(load_fixtures()))]
    for name in PROFILES:
        config = build_config(name)
        report = lint(name, config)
        checks.append((f'{name}: lint verdict is pass', report['verdict'] == 'pass'))
        unprotected = dict(config, pipeline=[step for step in config['pipeline']
                                             if step['type'] != 'Processor' and 'limiter' not in str(step)])
        checks.append((f'{name}: lint fails without the limiter', lint(name, unprotected)['verdict'] == 'fail'))
        first, second = response(config), response(config)
        checks.append((f'{name}: response is finite and repeatable', first == second and _finite(first)))
    signal = biquad_loop(4800, 8)
    checks.append(('biquad loop is finite and repeatable', signal == biquad_loop(4800, 8) and _finite(signal)))
    data = room_data()
    plan = solve(data)
    checks.append(('room solve is finite and repeatable', plan == solve(data) and _finite(plan)))
    checks.append(('room solve passes its safety audit', plan['safety']['safe'] is True))
    skipped = bench_camilladsp(None, 1)
    checks.append(('missing CamillaDSP is reported as skipped',
                   skipped['status'] == 'skipped' and 'profiles' not in skipped))
    if binary is not None:
        with tempfile.TemporaryDirectory() as directory:
            checks += [(f'{name}: CamillaDSP accepts the configuration',
                        camilladsp_check(binary, write_config(directory, name))) for name in PROFILES]
    return checks


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify', action='store_true', help='check deterministic results; ignores speed')
    mode.add_argument('--tiers', action='store_true', help='show the hardware tiers; runs no benchmark')
    parser.add_argument('--quick', action='store_true', help='fewer repeats and samples')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--camilladsp', metavar='PATH', help='CamillaDSP binary (default: search PATH)')
    args = parser.parse_args(argv)
    if args.tiers:
        data = load_fixtures()
        print(json.dumps(data, indent=2) if args.json else format_tiers(data))
        return 0
    try:
        binary = find_camilladsp(args.camilladsp)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if args.verify:
        checks = verify(binary)
        passed = all(ok for _, ok in checks)
        if args.json:
            print(json.dumps({'ok': passed, 'checks': [{'name': name, 'ok': ok} for name, ok in checks],
                              'camilladsp': 'checked' if binary else 'skipped'}, indent=2))
        else:
            for name, ok in checks:
                print(f"{'PASS' if ok else 'FAIL'}  {name}")
            if binary is None:
                print('SKIP  CamillaDSP --check: no binary')
            print('All checks passed.' if passed else 'Some checks FAILED.')
        return 0 if passed else 1
    report = run_benchmarks(binary, args.quick)
    print(json.dumps(report, indent=2, allow_nan=False) if args.json else format_report(report))
    return 1 if report['camilladsp']['status'] == 'failed' else 0


if __name__ == '__main__':
    sys.exit(main())
