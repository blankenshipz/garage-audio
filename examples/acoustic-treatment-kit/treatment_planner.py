#!/usr/bin/env python3
"""Estimate what three DIY treatment packages do to the reverberation of your garage.

    python3 examples/acoustic-treatment-kit/treatment_planner.py --length-m 6.5 --width-m 6.5 --height-m 2.7

Standard library and garage_audio.dsp_linter only. It plays nothing, writes no file and needs no hardware.
Exit status: 0 done, 1 unusable package data or a failed verification, 2 wrong arguments.

Model: a lightly furnished garage with a concrete floor, drywall and one steel door in a wall of the given width.
  Sabine  RT60 = 0.161 V / A              Eyring  RT60 = 0.161 V / (-S ln(1 - A / S))
A treatment adds its own absorption and removes that of the surface it covers. Both formulas assume a diffuse
field, which no garage has, least of all in the bass. Compare packages with them; measure to know your room.
"""
import argparse
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))    # so that it also runs from another directory
sys.dont_write_bytecode = True
from garage_audio import dsp_linter  # noqa: E402

BANDS = (125, 250, 500, 1000, 2000, 4000)
IDS = ('starter-rattle-and-slap', 'workshop-broadband-panels', 'full-garage-traps-and-cloud')
LIMITS = {'length': (4.0, 30.0), 'width': (2.5, 30.0), 'height': (2.1, 8.0)}
EDGE_CLEARANCE_M = 0.10                     # 5 cm above the slab and 5 cm below the ceiling
DOOR_M = (4.88, 2.13)
# Typical planning coefficients per band, not measurements.
CONCRETE = (0.01, 0.01, 0.02, 0.02, 0.02, 0.03)
DRYWALL = (0.25, 0.10, 0.06, 0.05, 0.07, 0.09)
STEEL_DOOR = (0.10, 0.08, 0.05, 0.05, 0.05, 0.05)
CONTENTS_PER_M2 = (0.024, 0.036, 0.047, 0.059, 0.071, 0.071)    # shelves and clutter, m2 per m2 of floor
FLUTTER_BANDS = (1000, 2000, 4000)
SURFACES = ('side_walls', 'front_corners', 'ceiling', 'floor')

# Starting points, not corrections for a measured room. More treatment needs less EQ.
# (name, type, frequency, Q, gain in dB)
EQ = {
    'starter-rattle-and-slap': (('bass_shelf', 'Lowshelf', 90, 0.7, -4.0), ('mud_cut', 'Peaking', 250, 1.0, -3.0),
                                ('treble_shelf', 'Highshelf', 5000, 0.7, -2.0)),
    'workshop-broadband-panels': (('bass_shelf', 'Lowshelf', 90, 0.7, -3.0), ('mud_cut', 'Peaking', 200, 1.0, -2.0)),
    'full-garage-traps-and-cloud': (('bass_shelf', 'Lowshelf', 80, 0.7, -2.0),),
}


class PlannerError(ValueError):
    """Package data or a room that cannot be used."""


def is_number(value, low, high):
    return type(value) in (int, float) and low <= value <= high     # NaN fails every comparison


def nrc(absorption):
    """The mean at 250, 500, 1000 and 2000 Hz, rounded half up to 0.05."""
    return math.floor(sum(absorption[1:5]) / 4 / 0.05 + 0.5 + 1e-9) * 0.05


# ---- packages ------------------------------------------------------------------------------------
def need(condition, message):
    if not condition:
        raise PlannerError(f'packages.json: {message}')


def load_packages():
    try:
        data = json.loads((HERE / 'packages.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise PlannerError(f'packages.json: cannot be read ({type(error).__name__})') from None
    try:
        need(data['schema_version'] == 1 and data['bands_hz'] == list(BANDS), 'unknown version or bands')
        need([package['id'] for package in data['packages']] == list(IDS), f"needs exactly {', '.join(IDS)}")
        for package in data['packages']:
            name = package['id']
            need(all(isinstance(package[key], str) for key in ('title', 'not_modeled')), f'{name}: text is missing')
            need(package['costs_usd'] and all(is_number(row['amount'], 0.01, 1e5) and isinstance(row['item'], str)
                                              for row in package['costs_usd']), f'{name}: invalid costs')
            package['cost_usd'] = sum(row['amount'] for row in package['costs_usd'])
            need(package['elements'], f'{name}: has no elements')
            for item in package['elements']:
                label = f"{name}: {item['name']}"
                need(item['surface'] in SURFACES, f'{label}: unknown surface')
                need(item['surface'] != 'side_walls' or item['walls'] in (1, 2), f'{label}: walls must be 1 or 2')
                need(type(item['count']) is int and 1 <= item['count'] <= 20, f'{label}: invalid count')
                need(all(is_number(item[key], 0.1, 5) for key in ('width_m', 'height_m')), f'{label}: invalid size')
                values = item['absorption']
                need(len(values) == len(BANDS) and all(is_number(value, 0, 1) for value in values),
                     f'{label}: needs {len(BANDS)} coefficients from 0 to 1')
                need(is_number(item['nrc'], 0, 1) and math.isclose(nrc(values), item['nrc'], abs_tol=1e-6),
                     f'{label}: nrc must be {nrc(values):.2f}')
        return data
    except (KeyError, TypeError, AttributeError) as error:
        raise PlannerError(f'packages.json: missing or invalid field ({error})') from None


# ---- room ----------------------------------------------------------------------------------------
class Room:
    def __init__(self, length, width, height):
        self.length, self.width, self.height = length, width, height
        self.volume = length * width * height
        self.floor = length * width
        self.surface = 2 * (self.floor + (length + width) * height)
        self.door = min(DOOR_M[0], width - 0.4) * min(DOOR_M[1], height - 0.2)
        drywall = self.surface - self.floor - self.door
        self.base = [self.floor * (concrete + contents) + drywall * wall + self.door * door
                     for concrete, contents, wall, door in zip(CONCRETE, CONTENTS_PER_M2, DRYWALL, STEEL_DOOR)]
        # The bare area that each kind of element can cover.
        self.available = {'side_walls': 2 * length * height, 'front_corners': 4 * height * width / 2,
                          'ceiling': self.floor, 'floor': self.floor}

    def place(self, element):
        """(exposed area, covered area). What is too tall for the walls is trimmed."""
        height = element['height_m']
        if element['surface'] in ('side_walls', 'front_corners'):
            height = min(height, self.height - EDGE_CLEARANCE_M)
        exposed = element['count'] * element['width_m'] * height
        # A trap across a corner at 45 degrees hides sqrt(2) times its face from the room.
        covered = exposed * math.sqrt(2) if element['surface'] == 'front_corners' else exposed
        # Elements on one side wall have only half of the side-wall area.
        if covered > self.available[element['surface']] * (0.5 if element.get('walls') == 1 else 1):
            raise PlannerError(f"{element['name']}: does not fit in this room")
        return exposed, covered

    def sabine(self, absorption):
        return [0.161 * self.volume / value for value in absorption]

    def eyring(self, absorption):
        if max(absorption) >= self.surface:
            raise PlannerError('the package absorbs more than this room model can describe')
        return [0.161 * self.volume / (-self.surface * math.log(1 - value / self.surface)) for value in absorption]

    def flutter(self, elements=()):
        """Heuristic: the treble loss of one round trip between parallel surfaces, from their mean absorption.

        Under 1 dB the risk is high, under 3 dB moderate, else low. It is a mean over the whole surface: right
        between two panels the echo is weaker, and between two bare spots it is stronger.
        """
        def treble(values):
            return sum(values[BANDS.index(band)] for band in FLUTTER_BANDS) / len(FLUTTER_BANDS)

        side, end = self.length * self.height, self.width * self.height
        wall = treble(DRYWALL)
        # Area and absorption of the two surfaces of each pair.
        pairs = {'side walls': [[side, side * wall], [side, side * wall]],
                 'front wall / door': [[end, end * wall],
                                       [end, (end - self.door) * wall + self.door * treble(STEEL_DOOR)]],
                 'floor / ceiling': [[self.floor, self.floor * treble(CONCRETE)], [self.floor, self.floor * wall]]}
        for element in elements:
            exposed, covered = self.place(element)
            new, surface = treble(element['absorption']), element['surface']
            if surface == 'side_walls':
                shares = [1.0, 0.0] if element['walls'] == 1 else [0.5, 0.5]
                for target, share in zip(pairs['side walls'], shares):
                    target[1] += share * (exposed * new - covered * wall)
            elif surface == 'front_corners':        # half of what a trap covers is front wall, half side wall
                gain = exposed * new - covered * wall
                pairs['front wall / door'][0][1] += gain / 2
                for target in pairs['side walls']:
                    target[1] += gain / 4
            else:
                index, old = (0, treble(CONCRETE)) if surface == 'floor' else (1, wall)
                pairs['floor / ceiling'][index][1] += exposed * new - covered * old
        result = {}
        for name, pair in pairs.items():
            loss = -10 * sum(math.log10(max(1 - absorbed / area, 1e-6)) for area, absorbed in pair)
            result[name] = {'round_trip_loss_db': loss,
                            'risk': 'high' if loss < 1 else 'moderate' if loss < 3 else 'low'}
        return result


def middle(values):
    """The usual single number: the mean of 500 Hz and 1 kHz."""
    return (values[2] + values[3]) / 2


def evaluate(room, package):
    added = [0.0] * len(BANDS)
    for element in package['elements']:
        exposed, covered = room.place(element)
        old = CONCRETE if element['surface'] == 'floor' else DRYWALL
        added = [total + exposed * new - covered * before
                 for total, new, before in zip(added, element['absorption'], old)]
    after = [before + extra for before, extra in zip(room.base, added)]
    result = {'id': package['id'], 'title': package['title'], 'approximate_cost_usd': package['cost_usd'],
              'net_added_absorption_m2': added,
              'sabine_rt60_s': {'before': room.sabine(room.base), 'after': room.sabine(after)},
              'eyring_rt60_s': {'before': room.eyring(room.base), 'after': room.eyring(after)}}
    saved = 1000 * (middle(result['eyring_rt60_s']['before']) - middle(result['eyring_rt60_s']['after']))
    if saved <= 0:
        raise PlannerError(f"{package['id']}: does not shorten the RT60 of this room")
    result['heuristic_estimates'] = {
        'eyring_mid_rt60_reduction_ms': saved, 'usd_per_ms_of_rt60_reduction': package['cost_usd'] / saved,
        'flutter_echo': {'before': room.flutter(), 'after': room.flutter(package['elements'])}}
    result['not_modeled'] = package['not_modeled']
    return result


# ---- CamillaDSP ----------------------------------------------------------------------------------
def dsp_config(name):
    filters = {'headroom': {'type': 'Gain', 'parameters': {'gain': -3.0}},
               'speaker_highpass': {'type': 'BiquadCombo',
                                    'parameters': {'type': 'ButterworthHighpass', 'freq': 45, 'order': 4}}}
    for label, kind, freq, q, gain in EQ[name]:
        filters[label] = {'type': 'Biquad', 'parameters': {'type': kind, 'freq': freq, 'q': q, 'gain': gain}}
    filters['output_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': -6.0, 'soft_clip': True}}

    def device(label):
        return {'type': 'Alsa', 'channels': 2, 'device': f'hw:{label}_PLACEHOLDER', 'format': 'S32_LE'}
    return {'devices': {'samplerate': 48000, 'chunksize': 1024, 'volume_limit': 0.0,
                        'capture': device('CAPTURE'), 'playback': device('PLAYBACK')},
            'filters': filters,
            'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': list(filters)}]}


def yaml_lines(value, indent=0):
    """Block YAML of nested dicts, with lists of dicts and one-line lists of scalars."""
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from yaml_lines(item, indent + 2)
        elif isinstance(item, list) and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        elif isinstance(item, list):
            yield f"{pad}{key}: [{', '.join(map(str, item))}]"
        elif isinstance(item, str) and ':' in item:
            yield f'{pad}{key}: "{item}"'
        else:
            yield f'{pad}{key}: {json.dumps(item) if isinstance(item, bool) else item}'


def dsp_yaml(name):
    return '\n'.join([
        f'# Cut-only starting point for {name}: full-range stereo speakers.',
        '# Not a correction for your room: measure after the treatment, then tune.',
        '# Replace both device names. The 4-hour play cap is in Garage Audio, not in this file.',
        *yaml_lines(dsp_config(name))])


def verify_package(package):
    """(linter report, problems) for one package in the default room and in the smallest one."""
    name, problems = package['id'], []
    for size in ((6.5, 6.5, 2.7), tuple(low for low, _ in LIMITS.values())):
        evaluate(Room(*size), package)
    config = dsp_config(name)
    for label, item in config['filters'].items():
        values = item['parameters']
        if values.get('gain', 0.0) > 0.0:
            problems.append(f'{label}: gain above 0 dB')
        if 'shelf' in values.get('type', '').lower() and values['q'] > 0.7071:
            problems.append(f'{label}: shelf Q above 0.7071')
    last = config['filters'][config['pipeline'][-1]['names'][-1]]
    if last['type'] != 'Limiter' or not -12.0 <= last['parameters']['clip_limit'] <= -0.1:
        problems.append('the last filter must be a limiter from -12.0 to -0.1 dBFS')
    report = dsp_linter.lint_dsp_config(config, speaker_mode='stereo')
    return report, problems + report['violations'] + report['warnings']


# ---- output --------------------------------------------------------------------------------------
def rounded(value):
    if isinstance(value, dict):
        return {key: rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [rounded(item) for item in value]
    return round(value, 3) if isinstance(value, float) else value


def print_json(value):
    print(json.dumps(rounded(value), indent=2, allow_nan=False))


def row(label, values, form):
    return f'  {label:<18}' + ''.join(f'{value:>7{form}}' for value in values)


def print_result(result):
    print(f"\n{result['id']} (about ${result['approximate_cost_usd']:g})")
    print(row('Octave band (Hz)', BANDS, 'd'))
    for name in ('sabine', 'eyring'):
        for state in ('before', 'after'):
            print(row(f'{name.capitalize()} {state} (s)', result[f'{name}_rt60_s'][state], '.2f'))
    guess = result['heuristic_estimates']
    print(f"  Heuristic ROI: {guess['eyring_mid_rt60_reduction_ms']:.0f} ms shorter mid-band RT60, "
          f"about ${guess['usd_per_ms_of_rt60_reduction']:.2f} per ms")
    print('  Heuristic flutter-echo risk (treble loss per round trip):')
    for pair, before in guess['flutter_echo']['before'].items():
        after = guess['flutter_echo']['after'][pair]
        print(f"    {pair:<18} {before['risk']} ({before['round_trip_loss_db']:.1f} dB) -> "
              f"{after['risk']} ({after['round_trip_loss_db']:.1f} dB)")
    print(f"  Not modeled: {result['not_modeled']}")


def dimension(name):
    low, high = LIMITS[name]

    def parse(text):
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not low <= value <= high:        # also refuses NaN and the infinities
            raise argparse.ArgumentTypeError(f'must be a number from {low:g} to {high:g} (meters)')
        return value
    return parse


def main(argv=None):
    parser = argparse.ArgumentParser(description='Estimate RT60 before and after three DIY treatment packages.')
    for name, default in (('length', 6.5), ('width', 6.5), ('height', 2.7)):
        parser.add_argument(f'--{name}-m', type=dimension(name), default=default, metavar='M',
                            help='room {} in meters, {:g} to {:g} (default {})'.format(name, *LIMITS[name], default))
    parser.add_argument('--package', choices=IDS, help='only this package (default: all three)')
    parser.add_argument('--json', action='store_true', help='print JSON')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--list', action='store_true', help='list the packages and their approximate costs')
    mode.add_argument('--emit-dsp', action='store_true', help='print the CamillaDSP YAML of --package')
    mode.add_argument('--verify', action='store_true', help='check the packages and lint their DSP configurations')
    args = parser.parse_args(argv)
    if args.emit_dsp and (args.json or not args.package):
        parser.error('--emit-dsp needs --package and prints YAML, not JSON')

    try:
        data = load_packages()
        packages = [item for item in data['packages'] if args.package in (None, item['id'])]
        if args.emit_dsp:
            print(dsp_yaml(args.package))
            return 0
        if args.list:
            if args.json:
                print_json({'notice': data['notice'], 'packages': packages})
                return 0
            print('Approximate US street prices, materials only')
            for item in packages:
                print(f"\n{item['id']} (about ${item['cost_usd']:g})")
                for cost in item['costs_usd']:
                    print(f"  {'$' + format(cost['amount'], 'g'):>5}  {cost['item']}")
                for element in item['elements']:
                    print(f"  NRC {element['nrc']:.2f}  {element['count']} x {element['name']}")
            return 0
        if args.verify:
            checks = [(item['id'], *verify_package(item)) for item in packages]
            passed = not any(problems for _, _, problems in checks)
            if args.json:
                print_json({'ok': passed, 'packages': [
                    {'id': name, 'ok': not problems, 'violations': len(report['violations']),
                     'warnings': len(report['warnings']), 'problems': problems} for name, report, problems in checks]})
            else:
                for name, report, problems in checks:
                    print(f"{'FAIL' if problems else 'PASS'}  {name}: {len(report['violations'])} violations, "
                          f"{len(report['warnings'])} warnings")
                    for problem in problems:
                        print(f'      {problem}')
                print(f"{'Verified' if passed else 'FAILED'}: {len(checks)} package(s). No sound was played.")
            return 0 if passed else 1
        room = Room(args.length_m, args.width_m, args.height_m)
        results = [evaluate(room, item) for item in packages]
    except PlannerError as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    if args.json:
        print_json({'notice': data['notice'], 'bands_hz': list(BANDS),
                    'room': {'length_m': room.length, 'width_m': room.width, 'height_m': room.height,
                             'volume_m3': room.volume, 'surface_m2': room.surface}, 'packages': results})
        return 0
    print(f'Garage {room.length:g} x {room.width:g} x {room.height:g} m, {room.volume:.1f} m3. '
          'Planning estimates, not measurements.')
    for result in results:
        print_result(result)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
