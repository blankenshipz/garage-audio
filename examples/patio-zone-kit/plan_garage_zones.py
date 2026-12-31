#!/usr/bin/env python3
"""Plan garage, shop and patio zones on one multi-channel DAC, and print a linted CamillaDSP configuration.

Read-only and standard library only: no network, no audio, no file writes, and nothing is applied.

  python3 examples/patio-zone-kit/plan_garage_zones.py --all
  python3 examples/patio-zone-kit/plan_garage_zones.py --list
  python3 examples/patio-zone-kit/plan_garage_zones.py --sample two_bay_plus_driveway_4ch --json
  python3 examples/patio-zone-kit/plan_garage_zones.py --sample two_bay_plus_driveway_4ch --emit-safe-yaml

The layouts are in sample_layouts.json next to this script; copy one entry and change it to plan your own. For each it
checks the DAC channels, the delays, the cuts, the limiters, the subsonic filter, the play time and the estimated level
at the property line. It then builds the configuration, reads it back as YAML and runs garage_audio.dsp_linter on it.

Exit status: 0 if every selected layout passes; 2 if one is refused, and for an unknown name or option. A pass is a check
on paper: nothing here knows your drivers, your amplifier or the volume.
"""
import argparse
import importlib.util
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LAYOUTS = HERE / 'sample_layouts.json'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from garage_audio import dsp_linter  # noqa: E402

SCHEMA_VERSION = 1
SPEED_OF_SOUND_MPS = 343.0                  # in air of 20 C
MAX_DELAY_MS = 20.0
MIN_TRIM_DB = -60.0
LIMITER_RANGE_DBFS = (-12.0, -0.1)
PLAY_RANGE_MIN = (1, 240)
OUTDOOR_HIGHPASS_HZ = (60.0, 200.0)
CURFEW_LIMIT_DBA, CURFEW_HIGHPASS_HZ = 55.0, 80.0
SUBSONIC_FLOOR_HZ, SUBSONIC_RATIO = 18.0, 0.75
CROSSOVER_HZ = 80.0
SUM_GAIN_DB = -6.02                         # per side, so that equal L and R add up to 0 dB
ROLES = ('left', 'right', 'sub')
MIXER = 'stereo_to_zones'
REFUSED_FLAGS = {
    '--allow-positive-trim': 'trims are cut-only, at most 0 dB',
    '--allow-delay-over-20ms': f'delays stay within 0 to {MAX_DELAY_MS:g} ms',
    '--allow-exceed-play-cap': f'the play cap is {PLAY_RANGE_MIN[1]} minutes (4 hours)',
    '--bypass-limiter': 'every output ends with a limiter',
}


class PlanError(ValueError):
    """A layout that is refused, or input that cannot be used."""


def load_reader():
    """The DSP linter example, for its YAML reader: PyYAML is not a dependency of this script."""
    path = ROOT / 'examples' / 'dsp-linter' / 'lint_dsp_config.py'
    spec = importlib.util.spec_from_file_location('patio_zone_yaml_reader', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


READER = load_reader()


# ---- arithmetic ----------------------------------------------------------------------------------
def number(value, what, low=-math.inf, high=math.inf):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PlanError(f'{what}: must be a finite number, not {value!r}')
    if not low <= value <= high:
        raise PlanError(f'{what}: {value:g} is not within {low:g} to {high:g}')
    return value


def check_delay(delay_ms, what='delay_ms'):
    """The delay, or a refusal. The tiny tolerance only absorbs the rounding of 1000 * 6.86 / 343."""
    number(delay_ms, what)
    if delay_ms < 0:
        raise PlanError(f'{what}: {delay_ms:g} ms is negative; delay the nearer zone instead')
    if delay_ms > MAX_DELAY_MS + 1e-9:
        raise PlanError(f'{what}: {delay_ms:g} ms exceeds the cap of {MAX_DELAY_MS:g} ms')
    return min(delay_ms, MAX_DELAY_MS)


def flight_time_ms(distance_m, speed_mps=SPEED_OF_SOUND_MPS):
    return 1000.0 * distance_m / speed_mps


def haas_delay_ms(distance_offset_m, speed_mps=SPEED_OF_SOUND_MPS):
    """1000 * distance / c, refused outside 0 to 20 ms."""
    return check_delay(flight_time_ms(distance_offset_m, speed_mps))


def boundary_spl_dba(zone_spl_1m, boundary_distance_m, barrier_db=0.0):
    """Free field, inverse square: the level at 1 m, less 20 log10(distance), less a barrier."""
    number(boundary_distance_m, 'boundary_distance_m', 1.0, 10_000.0)
    return zone_spl_1m - 20.0 * math.log10(boundary_distance_m) - barrier_db


def subsonic_floor_hz(fb_hz):
    return max(SUBSONIC_FLOOR_HZ, SUBSONIC_RATIO * fb_hz)


# ---- checks --------------------------------------------------------------------------------------
def check_channels(zones, dac_channels):
    """{output: zone name}. Refuses an output that does not exist or is used twice."""
    if isinstance(dac_channels, bool) or not isinstance(dac_channels, int) or not 2 <= dac_channels <= 64:
        raise PlanError(f'dac_channels: must be a whole number from 2 to 64, not {dac_channels!r}')
    owners, wanted = {}, sum(len(zone['channels']) for zone in zones)
    if wanted > dac_channels:
        raise PlanError(f'the zones need {wanted} outputs, but the DAC has {dac_channels}')
    for zone in zones:
        for channel in zone['channels']:
            if isinstance(channel, bool) or not isinstance(channel, int) or not 0 <= channel < dac_channels:
                raise PlanError(f"{zone['name']}: output {channel!r} is not within 0 to {dac_channels - 1}")
            if channel in owners:
                raise PlanError(f"{zone['name']}: output {channel} is already used by {owners[channel]}")
            owners[channel] = zone['name']
    return owners


def plan_delay(zone, speed):
    """(delay in ms, coherent). A zone more than 20 ms away is independent, and waits 0 ms unless told otherwise."""
    what = f"{zone['name']}: delay_ms"
    flight = flight_time_ms(number(zone['distance_offset_m'], f"{zone['name']}: distance_offset_m", high=1000), speed)
    if flight < 0:
        check_delay(flight, what)
    coherent = flight <= MAX_DELAY_MS + 1e-9
    if zone.get('delay_ms') is not None:
        return check_delay(zone['delay_ms'], what), coherent
    return (check_delay(flight, what) if coherent else 0.0), coherent


def plan_sub(zone):
    name, sub = zone['name'], zone.get('sub')
    if 'sub' not in zone['roles']:
        if sub:
            raise PlanError(f'{name}: has sub settings, but no output with the role sub')
        return None
    if not isinstance(sub, dict) or not isinstance(sub.get('ported'), bool):
        raise PlanError(f'{name}: a sub needs "sub" with "ported" true or false')
    corner = sub.get('subsonic_hpf_hz')
    if sub['ported']:
        fb = number(sub.get('fb_hz'), f'{name}: fb_hz', 10, 80)
        floor = subsonic_floor_hz(fb)
        number(corner, f'{name}: subsonic_hpf_hz')
        if corner < floor:
            raise PlanError(f'{name}: subsonic high-pass {corner:g} Hz is below {floor:g} Hz, '
                            f'the least for a port tuned to {fb:g} Hz')
    if corner is not None:
        number(corner, f'{name}: subsonic_hpf_hz', 10, CROSSOVER_HZ / 2 if not sub['ported'] else CROSSOVER_HZ - 1)
    return {'ported': sub['ported'], 'fb_hz': sub.get('fb_hz'), 'subsonic_hpf_hz': corner}


def plan_boundary(zone):
    """The property-line budget and the high-pass of an outdoor zone."""
    name = zone['name']
    level = number(zone.get('zone_spl_1m_dba'), f'{name}: zone_spl_1m_dba', 0, 130)
    barrier = number(zone.get('barrier_attenuation_db', 0.0), f'{name}: barrier_attenuation_db', 0, 25)
    limit = number(zone.get('boundary_limit_dba'), f'{name}: boundary_limit_dba', 20, 85)
    distance = number(zone.get('boundary_distance_m'), f'{name}: boundary_distance_m', 1, 10_000)
    highpass = number(zone.get('outdoor_highpass_hz'), f'{name}: outdoor_highpass_hz', *OUTDOOR_HIGHPASS_HZ)
    if limit <= CURFEW_LIMIT_DBA and highpass < CURFEW_HIGHPASS_HZ:
        raise PlanError(f'{name}: an evening limit needs a high-pass of at least {CURFEW_HIGHPASS_HZ:g} Hz')
    spl = boundary_spl_dba(level, distance, barrier)
    if spl > limit:
        raise PlanError(f'{name}: {spl:.1f} dBA at the property line is above the limit of {limit:g} dBA')
    return {'spl_dba': round(spl, 2), 'limit_dba': limit, 'margin_db': round(limit - spl, 2), 'distance_m': distance,
            'highpass_hz': highpass}


def plan_zone(zone, speed):
    name = zone['name']
    if zone.get('kind') not in ('indoor', 'outdoor'):
        raise PlanError(f'{name}: kind must be indoor or outdoor')
    roles = zone['roles']
    if len(roles) != len(zone['channels']) or not roles or any(role not in ROLES for role in roles):
        raise PlanError(f"{name}: needs one role for each output: {', '.join(ROLES)}")
    if len(set(roles)) != len(roles):
        raise PlanError(f'{name}: a role is used twice')
    trim = number(zone['trim_db'], f'{name}: trim_db', MIN_TRIM_DB)
    if trim > 0:
        raise PlanError(f'{name}: trim {trim:+g} dB is a boost; trims are cut-only, at most 0 dB')
    limiter = number(zone.get('limiter_dbfs'), f'{name}: limiter_dbfs', *LIMITER_RANGE_DBFS)
    delay, coherent = plan_delay(zone, speed)
    return {'name': name, 'kind': zone['kind'], 'channels': list(zone['channels']), 'roles': list(roles),
            'distance_offset_m': zone['distance_offset_m'], 'delay_ms': round(delay, 4), 'coherent': coherent,
            'trim_db': trim, 'limiter_dbfs': limiter, 'sub': plan_sub(zone),
            'boundary': plan_boundary(zone) if zone['kind'] == 'outdoor' else None}


def total_boundary(zones):
    """All outdoor zones together, against the strictest limit. The nearest line is assumed to be the same one."""
    outdoor = [zone['boundary'] for zone in zones if zone['boundary']]
    if not outdoor:
        return None
    total = 10 * math.log10(sum(10 ** (item['spl_dba'] / 10) for item in outdoor))
    limit = min(item['limit_dba'] for item in outdoor)
    if len(outdoor) > 1 and total > limit:
        raise PlanError(f'the outdoor zones together reach {total:.1f} dBA at the property line, above {limit:g} dBA')
    return {'spl_dba': round(total, 2), 'limit_dba': limit, 'margin_db': round(limit - total, 2)}


def plan_layout(layout):
    """The plan of one layout, with its linted configuration. Raises PlanError if anything is out of bounds."""
    try:
        return _plan_layout(layout)
    except (AttributeError, KeyError, TypeError) as error:
        raise PlanError(f'the layout is not complete ({type(error).__name__}: {error})') from None


def _plan_layout(layout):
    low, high = PLAY_RANGE_MIN
    minutes = number(layout['max_play_minutes'], 'max_play_minutes')
    if not low <= minutes <= high:
        raise PlanError(f'max_play_minutes: {minutes:g} is not within {low} to {high} (the 4-hour play cap)')
    speed = number(layout.get('speed_of_sound_mps', SPEED_OF_SOUND_MPS), 'speed_of_sound_mps', 300, 360)
    if not layout['zones']:
        raise PlanError('zones: at least one is needed')
    owners = check_channels(layout['zones'], layout['dac_channels'])
    zones = [plan_zone(zone, speed) for zone in layout['zones']]
    plan = {'name': layout['name'], 'description': layout.get('description', ''), 'dac_channels': layout['dac_channels'],
            'channels_used': len(owners), 'spare_channels': sorted(set(range(layout['dac_channels'])) - set(owners)),
            'max_play_minutes': minutes, 'speed_of_sound_mps': speed, 'zones': zones, 'boundary': total_boundary(zones)}
    plan['camilladsp'] = build_config(plan)
    plan['lint'] = lint_yaml(to_yaml(plan), plan)
    return plan


# ---- CamillaDSP ----------------------------------------------------------------------------------
def _combo(kind, freq):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}


def build_config(plan):
    """The CamillaDSP configuration as a dict: stereo in, one output per speaker, a limiter last on each."""
    filters, rows, pipeline = {}, {}, [{'type': 'Mixer', 'name': MIXER}]
    labels = [f'spare_{index}' for index in range(plan['dac_channels'])]
    for number_, zone in enumerate(plan['zones'], 1):
        prefix = f'zone{number_}'
        for channel, role in zip(zone['channels'], zone['roles']):
            chain, sub = [], zone['sub']

            def add(name, item):
                filters[f'{prefix}_{name}'] = item
                chain.append(f'{prefix}_{name}')

            if role == 'sub':
                if sub['subsonic_hpf_hz'] is not None:
                    add('subsonic', _combo('ButterworthHighpass', sub['subsonic_hpf_hz']))
                add('sub_lowpass', _combo('LinkwitzRileyLowpass', CROSSOVER_HZ))
            else:
                if zone['boundary']:
                    add('outdoor_highpass', _combo('ButterworthHighpass', zone['boundary']['highpass_hz']))
                if sub:
                    add('main_highpass', _combo('LinkwitzRileyHighpass', CROSSOVER_HZ))
            if zone['trim_db']:
                add('trim', {'type': 'Gain', 'parameters': {'gain': zone['trim_db'], 'scale': 'dB'}})
            if zone['delay_ms']:
                add('delay', {'type': 'Delay', 'parameters': {'delay': zone['delay_ms'], 'unit': 'ms'}})
            add('limiter', {'type': 'Limiter', 'parameters': {'clip_limit': zone['limiter_dbfs'], 'soft_clip': True}})
            sources = {'left': [(0, 0)], 'right': [(1, 0)], 'sub': [(0, SUM_GAIN_DB), (1, SUM_GAIN_DB)]}[role]
            rows[channel] = {'dest': channel, 'sources': [{'channel': source, 'gain': gain} for source, gain in sources]}
            labels[channel] = f'{prefix}_{role}'
            pipeline.append({'type': 'Filter', 'description': f"{zone['name']}, {role}", 'channels': [channel],
                             'names': chain})
    count = plan['dac_channels']
    return {
        'devices': {
            'samplerate': 48000, 'chunksize': 1024,
            'capture': {'type': 'Alsa', 'channels': 2, 'device': 'hw:CAPTURE_PLACEHOLDER', 'format': 'S32_LE'},
            'playback': {'type': 'Alsa', 'channels': count, 'device': 'hw:PLAYBACK_PLACEHOLDER', 'format': 'S32_LE'}},
        'filters': filters,
        'mixers': {MIXER: {'channels': {'in': 2, 'out': count}, 'labels': labels,
                           'mapping': [rows[channel] for channel in sorted(rows)]}},
        'pipeline': pipeline}


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    # JSON strings are valid YAML; plain words stay readable without quotes.
    if isinstance(value, str):
        return value if value.replace('_', '').isalnum() and value[0].isalpha() else json.dumps(value)
    return repr(value)


def _lines(value, indent):
    pad = ' ' * indent
    items = value.items() if isinstance(value, dict) else enumerate(value)
    for key, item in items:
        head = f'{pad}{key}:' if isinstance(value, dict) else f'{pad}-'
        if isinstance(item, list) and not any(isinstance(entry, (dict, list)) for entry in item):
            yield f"{head} [{', '.join(map(_scalar, item))}]"
        elif isinstance(item, (dict, list)):
            nested = list(_lines(item, indent + 2))
            if isinstance(value, dict):
                yield head
                yield from nested
            else:
                yield f'{head} {nested[0].lstrip()}'
                yield from nested[1:]
        else:
            yield f'{head} {_scalar(item)}'


def to_yaml(plan):
    head = ['---', f"# {json.dumps(plan['name'])}: stereo in, {plan['channels_used']} of {plan['dac_channels']} outputs",
            '# Replace both device placeholders in a copy, and lint it again after every edit.',
            f"# Play at most {plan['max_play_minutes']:g} minutes. CamillaDSP has no timer: stop the player yourself."]
    return '\n'.join(head + list(_lines(plan['camilladsp'], 0))) + '\n'


def lint_yaml(text, plan):
    """Reads the YAML back and lints it. Anything but a clean pass is a refusal."""
    ported = [(channel, zone['sub']['fb_hz']) for zone in plan['zones'] if zone['sub'] and zone['sub']['ported']
              for channel, role in zip(zone['channels'], zone['roles']) if role == 'sub']
    options = {}
    if ported:  # the linter takes one tuning: the highest is the strictest
        options = {'ported_sub_channels': [channel for channel, _ in ported],
                   'port_tuning_hz': float(max(fb for _, fb in ported))}
    report = dsp_linter.lint_dsp_config(READER.parse_config(text, '.yml')[0], **options)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise PlanError(f"the DSP linter does not pass it: {report['violations'] + report['warnings']}")
    return {'verdict': report['verdict'], 'violations': report['violations'], 'warnings': report['warnings'],
            'options': options}


# ---- command -------------------------------------------------------------------------------------
def load_layouts(path=LAYOUTS):
    try:
        layouts = json.loads(Path(path).read_text(encoding='utf-8'))['layouts']
        return {layout['name']: layout for layout in layouts}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise PlanError(f'{Path(path).name}: cannot be used ({type(error).__name__}: {error})') from None


def as_text(plan):
    lines = [f"PASS  {plan['name']}: {plan['description']}",
             f"      {plan['channels_used']} of {plan['dac_channels']} DAC outputs, play at most "
             f"{plan['max_play_minutes']:g} min, linter: 0 violations, 0 warnings"]
    for zone in plan['zones']:
        outputs = ', '.join(f'{channel} {role}' for channel, role in zip(zone['channels'], zone['roles']))
        lines.append(f"      {zone['name']} ({zone['kind']}): outputs {outputs}; trim {zone['trim_db']:g} dB, "
                     f"delay {zone['delay_ms']:.2f} ms, limiter {zone['limiter_dbfs']:g} dBFS")
        if not zone['coherent']:
            lines.append('        independent zone: more than 20 ms away, not aligned as a Haas fill')
        if zone['sub'] and zone['sub']['ported']:
            lines.append(f"        ported sub: tuned to {zone['sub']['fb_hz']:g} Hz, subsonic high-pass "
                         f"{zone['sub']['subsonic_hpf_hz']:g} Hz")
        if zone['boundary']:
            edge = zone['boundary']
            lines.append(f"        property line at {edge['distance_m']:g} m: {edge['spl_dba']:.1f} dBA, limit "
                         f"{edge['limit_dba']:g} dBA; high-pass {edge['highpass_hz']:g} Hz")
    return '\n'.join(lines)


class Refuse(argparse.Action):
    """An option that exists only to say no."""

    def __call__(self, parser, namespace, values, option_string=None):
        parser.exit(2, f'{parser.prog}: REFUSED {option_string}: {REFUSED_FLAGS[option_string]}\n')


def build_parser():
    parser = argparse.ArgumentParser(description='Plan garage and patio zones. Read-only; plays and applies nothing.',
                                     allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--sample', metavar='NAME', help='plan only this layout')
    choice.add_argument('--all', action='store_true', help='plan every safe layout (default)')
    choice.add_argument('--list', action='store_true', help='list the layouts and stop')
    parser.add_argument('--json', action='store_true', help='print a machine-readable result')
    parser.add_argument('--emit-safe-yaml', action='store_true', help='print the linted CamillaDSP YAML')
    for flag, reason in REFUSED_FLAGS.items():
        parser.add_argument(flag, action=Refuse, nargs=0, help=f'always refused: {reason}')
    return parser


def run(args):
    layouts = load_layouts()
    if args.list:
        if args.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'layouts': [
                {key: layout.get(key) for key in ('name', 'description', 'safe')} for layout in layouts.values()]}, indent=2))
        else:
            for layout in layouts.values():
                print(f"{layout['name']}  [{'safe' if layout.get('safe') else 'refused'}]  {layout.get('description', '')}")
        return
    if args.sample is None:
        chosen = [layout for layout in layouts.values() if layout.get('safe') is True]
    elif args.sample in layouts:
        chosen = [layouts[args.sample]]
    else:
        raise PlanError(f"unknown layout {args.sample!r}; choose from: {', '.join(layouts)}")
    plans = []
    for layout in chosen:
        try:
            plans.append(plan_layout(layout))
        except PlanError as error:
            raise PlanError(f"REFUSED {layout['name']}: {error}") from None
    if args.json:
        if args.emit_safe_yaml:
            plans = [{**plan, 'yaml': to_yaml(plan)} for plan in plans]
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'ok': True, 'applied': False, 'count': len(plans),
                          'plans': plans}, indent=2))
    elif args.emit_safe_yaml:
        print(''.join(map(to_yaml, plans)), end='')
    else:
        print('\n'.join(map(as_text, plans)))
        print(f'PASS: {len(plans)} of {len(plans)} layouts')


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        run(args)
    except PlanError as error:
        print(f'plan_garage_zones.py: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
