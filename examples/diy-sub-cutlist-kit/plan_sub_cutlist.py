#!/usr/bin/env python3
"""DIY subwoofer cut list, bracing check and cut-only CamillaDSP starter.

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied.

  python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py                 # the same as --all
  python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --list
  python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --sample two_bay_15in_ported_28hz_birch --json
  python3 examples/diy-sub-cutlist-kit/plan_sub_cutlist.py --sample two_bay_15in_ported_28hz_birch --emit-safe-yaml

The builds are in sample_builds.json. All sizes are millimetres; W, H and D are outer sizes and t is the wall thickness.

Cut list, butt joints: front and back W x H, top and bottom W x (D - 2t), sides (H - 2t) x (D - 2t). A double baffle is
a second W x H layer inside the outer depth, so every D - 2t becomes D - 3t.

Braces: horizontal window shelves of inner W x inner D, evenly spaced over the height. The central window is half as
wide and half as deep as the shelf, so 75 % of the shelf stays wood. The sheet area counts the whole shelf, because
the window is offcut.

Panel resonance: a clamped square plate, f = 35.99 / (2 pi) * sqrt(D / (rho t)) / a^2 with nu = 0.3 and
D = E t^3 / (12 (1 - nu^2)). The span a is the largest panel dimension / (brace_count + 1).
Shelves do not support the top and bottom, so their span is checked separately, without braces. This is an upper
estimate for comparing designs: real joints are not fully clamped, bays are not square, and plywood is not isotropic.

Not computed: the port, the alignment of the driver, the strength of joints, or whether the pieces nest on a sheet.

Exit status: 0 if the plan is within the limits; 2 for a refused build, option or number. A flag is only advice.
A plan is not a permission to play loud: nothing here knows your driver, amplifier or volume.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE.parents[1]))
from garage_audio import dsp_linter  # noqa: E402

SCHEMA_VERSION = 1
BUILDS_FILE = HERE / 'sample_builds.json'
UNSAFE_PREFIX = 'unsafe_'
MATERIALS = {'baltic_birch': {'density_kg_m3': 680.0, 'youngs_gpa': 9.5},
             'mdf': {'density_kg_m3': 750.0, 'youngs_gpa': 4.0}}
MM_PER_INCH, LB_PER_KG = 25.4, 2.20462
SHEET_M2 = 1.220 * 2.440
WASTE_FACTOR = 1.15
BRACE_WOOD_SHARE = 0.75                             # 1 - 0.5 * 0.5 for the window
POISSON, PLATE_CONSTANT = 0.3, 35.99
PANEL_MIN_HZ = 250.0
LIFT_MAX_KG = 30.0
WALL_MIN_MM = 15.0
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.75        # stricter than the linter
LIMITER_DBFS = (-12.0, -0.1)
CROSSOVER_HZ = 80
EPSILON = 1e-9
# field: (lowest, highest). Values outside are typing mistakes, not subwoofers.
NUMBERS = {'wall_thickness_mm': (1, 60), 'outer_w_mm': (100, 2000), 'outer_h_mm': (100, 2000),
           'outer_d_mm': (100, 2000),
           'driver_size_in': (5, 24), 'brace_count': (0, 12), 'driver_displacement_l': (0, 100),
           'brace_displacement_l': (0, 200), 'port_displacement_l': (0, 200), 'driver_mass_kg': (0.1, 60),
           'trim_db': (-60, 60), 'limiter_dbfs': (-100, 100)}
PORTED_NUMBERS = {'fb_hz': dsp_linter.PORT_TUNING_HZ, 'subsonic_hpf_hz': (1, 200)}
TEXTS = ('title', 'description', 'material', 'enclosure')
UNSAFE_FLAGS = {'--allow-thin-wall': f'walls stay at {WALL_MIN_MM:g} mm or more',
                '--allow-subsonic-bypass': 'a ported sub always keeps its subsonic high-pass',
                '--allow-positive-eq': 'every gain stays at 0 dB or below',
                '--bypass-limiter': 'the limiter stays last on every output'}


class Refusal(ValueError):
    """A build, a number or an option that is not accepted. ``reasons`` lists every cause."""

    def __init__(self, *reasons):
        super().__init__('; '.join(reasons))
        self.reasons = list(reasons)


# ---- input ---------------------------------------------------------------------------------------
def _unique(pairs):
    table = dict(pairs)
    if len(table) != len(pairs):
        raise Refusal('a key is given twice')
    return table


def load_builds(path=BUILDS_FILE):
    """{name: build} of a JSON file. The builds themselves are checked by check_safety."""
    try:
        builds = json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=_unique)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise Refusal(f'cannot read the builds: {error}') from None
    if not isinstance(builds, dict) or not builds or not all(isinstance(item, dict) for item in builds.values()):
        raise Refusal('the builds must be a mapping of names to builds')
    return builds


def is_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _input_errors(build):
    if not isinstance(build, dict):
        return ['the build must be a mapping']
    ported = build.get('enclosure') == 'ported'
    numbers = {**NUMBERS, **(PORTED_NUMBERS if ported else {})}
    errors = [f'{key}: missing' for key in (*TEXTS, 'double_baffle', *numbers) if key not in build]
    errors += [f'{key}: unknown field, or only for a ported box' for key in build
               if key not in numbers and key not in TEXTS and key != 'double_baffle']
    errors += [f'{key}: must be text' for key in TEXTS if key in build and not isinstance(build[key], str)]
    if errors:
        return errors
    if build['material'] not in MATERIALS:
        errors.append(f"material: must be one of {', '.join(MATERIALS)}")
    if build['enclosure'] not in ('sealed', 'ported'):
        errors.append('enclosure: must be sealed or ported')
    if type(build['double_baffle']) is not bool:
        errors.append('double_baffle: must be true or false')
    for key, (low, high) in numbers.items():
        if not is_number(build[key]) or not low <= build[key] <= high:
            errors.append(f'{key}: must be a finite number from {low:g} to {high:g}')
    if type(build['brace_count']) is not int:
        errors.append('brace_count: must be a whole number')
    if errors:
        return errors
    if not ported and build['port_displacement_l'] > 0:
        errors.append('port_displacement_l: must be 0 for a sealed box')
    if min(inner_size(build)) <= 0:
        errors.append('the walls leave no room inside the cabinet')
    return errors


def subsonic_floor(fb_hz):
    """The lowest subsonic high-pass that is accepted for a port tuning."""
    return max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * fb_hz)


def check_safety(build):
    """Every reason to refuse the build; an empty list if it is accepted."""
    reasons = _input_errors(build)
    if reasons:
        return reasons
    wall = build['wall_thickness_mm']
    if wall < WALL_MIN_MM:
        reasons.append(f'wall thickness {wall:g} mm is below {WALL_MIN_MM:g} mm: severe panel resonance and buzz risk')
    net = net_volume(build)['net_l']
    if net <= 0:
        reasons.append(f'net volume {net:.1f} L: driver, braces and port do not fit')
    if build['enclosure'] == 'ported':
        floor = subsonic_floor(build['fb_hz'])
        if build['subsonic_hpf_hz'] < floor - EPSILON:
            reasons.append(f"subsonic high-pass {build['subsonic_hpf_hz']:.1f} Hz is below {floor:.1f} Hz, "
                           f"max(18.0, 0.75 x {build['fb_hz']:g}): cone unloading hazard")
    if build['trim_db'] > 0:
        reasons.append(f"trim {build['trim_db']:+.1f} dB is a boost: this kit only cuts, 0.0 dB or below")
    low, high = LIMITER_DBFS
    if not low <= build['limiter_dbfs'] <= high:
        reasons.append(f"limiter {build['limiter_dbfs']:g} dBFS is outside {low:g} to {high:g} dBFS")
    return reasons


# ---- cabinet -------------------------------------------------------------------------------------
def inner_size(build):
    """(W, H, D) inside, in mm."""
    wall, layers = build['wall_thickness_mm'], 3 if build['double_baffle'] else 2
    return build['outer_w_mm'] - 2 * wall, build['outer_h_mm'] - 2 * wall, build['outer_d_mm'] - layers * wall


def cut_list(build):
    """The pieces, their area and the number of 1220 x 2440 mm sheets, by area."""
    width, height = build['outer_w_mm'], build['outer_h_mm']
    inner_w, inner_h, inner_d = inner_size(build)
    pieces = [('front_baffle', 2 if build['double_baffle'] else 1, width, height), ('back', 1, width, height),
              ('top_bottom', 2, width, inner_d), ('left_right', 2, inner_h, inner_d)]
    if build['brace_count']:
        pieces.append(('window_brace', build['brace_count'], inner_w, inner_d))
    area = sum(count * a * b for _, count, a, b in pieces) / 1e6
    return {'pieces': [{'piece': name, 'quantity': count, 'size_mm': [a, b],
                        'size_in': [round(a / MM_PER_INCH, 2), round(b / MM_PER_INCH, 2)]}
                       for name, count, a, b in pieces],
            'brace_window_mm': [inner_w / 2, inner_d / 2] if build['brace_count'] else None,
            'area_m2': area, 'area_with_waste_m2': area * WASTE_FACTOR,
            'sheets': math.ceil(area * WASTE_FACTOR / SHEET_M2)}


def net_volume(build):
    """Litres inside, before and after the driver, the braces and the port."""
    gross = math.prod(inner_size(build)) / 1e6
    return {'gross_l': gross, 'net_l': gross - build['driver_displacement_l'] - build['brace_displacement_l']
            - build['port_displacement_l']}


def brace_wood_l(build):
    """Litres of wood in the window braces."""
    inner_w, _, inner_d = inner_size(build)
    return build['brace_count'] * inner_w * inner_d * build['wall_thickness_mm'] * BRACE_WOOD_SHARE / 1e6


def weight(build):
    """Mass of the wood and the driver. Port, glue, finish, feet and hardware are not included."""
    panels = sum(item['quantity'] * math.prod(item['size_mm']) for item in cut_list(build)['pieces']
                 if item['piece'] != 'window_brace') * build['wall_thickness_mm'] / 1e6
    cabinet = (panels + brace_wood_l(build)) / 1000 * MATERIALS[build['material']]['density_kg_m3']
    total = cabinet + build['driver_mass_kg']
    return {'cabinet_kg': cabinet, 'total_kg': total, 'total_lb': total * LB_PER_KG,
            'two_person_lift': total > LIFT_MAX_KG}


def plate_frequency(material, thickness_mm, span_mm):
    """Fundamental of a clamped square plate, in Hz."""
    density, young = MATERIALS[material]['density_kg_m3'], MATERIALS[material]['youngs_gpa'] * 1e9
    thickness = thickness_mm / 1000
    stiffness = young * thickness ** 3 / (12 * (1 - POISSON ** 2))
    return PLATE_CONSTANT / (2 * math.pi) * math.sqrt(stiffness / (density * thickness)) / (span_mm / 1000) ** 2


def panel_resonance(build):
    """Upper estimates for the braced span, and for the top and bottom, which the shelves do not support."""
    sizes = [item['size_mm'] for item in cut_list(build)['pieces'] if item['piece'] != 'window_brace']
    span = max(map(max, sizes)) / (build['brace_count'] + 1)
    end_span = max(build['outer_w_mm'], inner_size(build)[2])
    found = [plate_frequency(build['material'], build['wall_thickness_mm'], length) for length in (span, end_span)]
    return {'span_mm': span, 'f_panel_hz': found[0], 'top_bottom_span_mm': end_span, 'f_top_bottom_hz': found[1],
            'add_bracing': min(found) < PANEL_MIN_HZ}


# ---- CamillaDSP ----------------------------------------------------------------------------------
def build_config(build):
    """A 2.1 starter: mains on outputs 0 and 1, this sub on output 2, the limiter last on each."""
    reasons = check_safety(build)
    if reasons:
        raise Refusal(*reasons)

    def combo(kind, freq):
        return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': freq, 'order': 4}}

    def device(channels):
        return {'type': 'Alsa', 'channels': channels, 'device': 'hw:AudioInterface,0', 'format': 'S32_LE'}

    filters = {'main_highpass': combo('LinkwitzRileyHighpass', CROSSOVER_HZ),
               'sub_lowpass': combo('LinkwitzRileyLowpass', CROSSOVER_HZ)}
    sub = ['sub_lowpass']
    if build['enclosure'] == 'ported':
        filters['sub_subsonic'] = combo('ButterworthHighpass', build['subsonic_hpf_hz'])
        sub.insert(0, 'sub_subsonic')
    filters['sub_trim'] = {'type': 'Gain', 'parameters': {'gain': build['trim_db']}}
    filters['output_limiter'] = {'type': 'Limiter',
                                 'parameters': {'clip_limit': build['limiter_dbfs'], 'soft_clip': True}}
    mapping = [{'dest': index, 'sources': [{'channel': index, 'gain': 0}]} for index in (0, 1)]
    mapping.append({'dest': 2, 'sources': [{'channel': index, 'gain': -6.02} for index in (0, 1)]})
    return {
        'devices': {'samplerate': 48000, 'chunksize': 1024, 'capture': device(2), 'playback': device(3)},
        'filters': filters,
        'mixers': {'stereo_to_2_1': {'channels': {'in': 2, 'out': 3}, 'labels': ['main_left', 'main_right', 'sub'],
                                     'mapping': mapping}},
        'pipeline': [{'type': 'Mixer', 'name': 'stereo_to_2_1'},
                     {'type': 'Filter', 'channels': [0], 'names': ['main_highpass', 'output_limiter']},
                     {'type': 'Filter', 'channels': [1], 'names': ['main_highpass', 'output_limiter']},
                     {'type': 'Filter', 'channels': [2], 'names': [*sub, 'sub_trim', 'output_limiter']}]}


def lint(build, config):
    """The report of garage_audio.dsp_linter, told about the ported sub."""
    options = {'speaker_mode': '2.1'}
    if build['enclosure'] == 'ported':
        options.update(ported_sub_channels=['sub'], port_tuning_hz=build['fb_hz'])
    return dsp_linter.lint_dsp_config(config, **options)


def _scalar(value):
    if isinstance(value, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', value) \
            and value.lower() not in ('true', 'false', 'null', 'yes', 'no', 'on', 'off', 'y', 'n'):
        return value
    return json.dumps(value)


def _yaml_lines(value, indent):
    """Block YAML of mappings and lists; a list of scalars stays on one line."""
    space = '  ' * indent
    if isinstance(value, list):
        for item in value:
            first, *rest = _yaml_lines(item, indent + 1)
            yield f'{space}- {first.lstrip()}'
            yield from rest
        return
    for key, item in value.items():
        if isinstance(item, list) and not any(isinstance(entry, (dict, list)) for entry in item):
            yield f"{space}{_scalar(key)}: [{', '.join(map(_scalar, item))}]"
        elif isinstance(item, (dict, list)):
            yield f'{space}{_scalar(key)}:'
            yield from _yaml_lines(item, indent + 1)
        else:
            yield f'{space}{_scalar(key)}: {_scalar(item)}'


def render_yaml(config, comments=()):
    """The configuration as YAML text, below one comment line for each of ``comments``."""
    return '\n'.join([*(f'# {line}' for line in comments), *_yaml_lines(config, 0)]) + '\n'


def starter_yaml(name, build):
    ported = f" sub=ported port_tuning_hz={build['fb_hz']:g}" if build['enclosure'] == 'ported' else ' sub=sealed'
    return render_yaml(build_config(build), (
        f'{name}: cut-only 2.1 starter', f'garage-preset: mode=2.1{ported}',
        'PLACEHOLDERS: replace the devices, formats and channel counts, then validate again.',
        'NEVER BOOST. Keep output_limiter last on every output. Start with the amplifiers turned down.'))


# ---- report --------------------------------------------------------------------------------------
def _rounded(table, digits=2):
    return {key: round(value, digits) if type(value) is float else value for key, value in table.items()}


def evaluate(name, build):
    """The whole plan of one build. Raises Refusal if it is unsafe."""
    config = build_config(build)
    report = lint(build, config)
    if report['verdict'] != 'pass' or report['violations'] or report['warnings']:
        raise Refusal('the starter configuration does not pass garage_audio.dsp_linter')
    mass, panels = weight(build), panel_resonance(build)
    flags = [flag for flag, on in (('ADD_INTERNAL_BRACING', panels['add_bracing']),
                                   ('TWO_PERSON_LIFT_RECOMMENDED', mass['two_person_lift'])) if on]
    return {'name': name, 'title': build['title'], 'material': build['material'],
            'wall_thickness_mm': build['wall_thickness_mm'],
            'outer_mm': [build[key] for key in ('outer_w_mm', 'outer_h_mm', 'outer_d_mm')],
            'inner_mm': list(inner_size(build)), 'enclosure': build['enclosure'], 'fb_hz': build.get('fb_hz'),
            'subsonic_hpf_hz': build.get('subsonic_hpf_hz'), 'trim_db': build['trim_db'],
            'limiter_dbfs': build['limiter_dbfs'], 'cut_list': _rounded(cut_list(build), 3),
            'volume': _rounded(net_volume(build)), 'weight': _rounded(mass), 'panel_resonance': _rounded(panels, 1),
            'flags': flags, 'linter': {key: report[key] for key in ('verdict', 'violations', 'warnings')},
            'config': config}


def format_plan(plan):
    cut, volume, mass, panels = (plan[key] for key in ('cut_list', 'volume', 'weight', 'panel_resonance'))
    lines = [f"{plan['name']}: {plan['title']}",
             f"  Outer W x H x D    {' x '.join(f'{size:g}' for size in plan['outer_mm'])} mm, "
             f"{plan['wall_thickness_mm']:g} mm {plan['material']}, {plan['enclosure']}"]
    for item in cut['pieces']:
        metric = ' x '.join(f'{size:g}' for size in item['size_mm'])
        inches = ' x '.join(f'{size:.2f}' for size in item['size_in'])
        lines.append(f"  {item['quantity']} x {item['piece']:<14} {metric} mm  ({inches} in)")
    if cut['brace_window_mm']:
        lines.append(f"  Brace window       {' x '.join(f'{size:g}' for size in cut['brace_window_mm'])} mm, centred")
    subsonic = f"subsonic {plan['subsonic_hpf_hz']:.1f} Hz (port {plan['fb_hz']:g} Hz), " if plan['fb_hz'] else ''
    return '\n'.join([
        *lines,
        f"  Sheets             {cut['sheets']} of 1220 x 2440 mm ({cut['area_with_waste_m2']:.2f} m2 with 15 % waste)",
        f"  Volume             {volume['gross_l']:.1f} L gross, {volume['net_l']:.1f} L net",
        f"  Panel resonance    {panels['f_panel_hz']:.0f} Hz over {panels['span_mm']:.0f} mm; "
        f"top and bottom {panels['f_top_bottom_hz']:.0f} Hz",
        f"  Weight             {mass['total_kg']:.1f} kg ({mass['total_lb']:.1f} lb) with the driver",
        f"  Starter DSP        {subsonic}trim {plan['trim_db']:.1f} dB, limiter {plan['limiter_dbfs']:g} dBFS last; "
        f"linter {plan['linter']['verdict'].upper()}",
        f"  Flags              {', '.join(plan['flags']) or 'none'}"])


def _run_all(builds, as_json):
    plans, refused, wrong = [], {}, []
    for name, build in builds.items():
        try:
            plans.append(evaluate(name, build))
        except Refusal as error:
            refused[name] = error.reasons
        if (name in refused) != name.startswith(UNSAFE_PREFIX):
            wrong.append(name)
    if as_json:
        print(json.dumps({'schema_version': SCHEMA_VERSION, 'builds': plans, 'refused': refused}, indent=2))
    else:
        print('\n\n'.join(map(format_plan, plans)))
        print('\nRefused, as they must be:')
        for name, reasons in refused.items():
            print(f"  {name}\n    {'; '.join(reasons)}")
    if wrong:
        raise Refusal(f"unexpected result for {', '.join(wrong)}")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refusal(message)


def _parser():
    parser = _Parser(description='DIY subwoofer cut list, bracing check and cut-only CamillaDSP starter.',
                     epilog='Exit status: 0 for a plan, 2 for a refused build or option.', allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--sample', metavar='NAME', help='plan one build')
    choice.add_argument('--all', action='store_true', help='plan every safe build and list the refused ones (default)')
    choice.add_argument('--list', action='store_true', help='list the names of the builds')
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--emit-safe-yaml', action='store_true', help='print the CamillaDSP starter; needs --sample')
    for flag, reason in UNSAFE_FLAGS.items():
        parser.add_argument(flag, action='store_true', help=f'always refused: {reason}')
    return parser


def _run(argv):
    options = _parser().parse_args(argv)
    asked = [f'{flag} is not available: {reason}' for flag, reason in UNSAFE_FLAGS.items()
             if getattr(options, flag[2:].replace('-', '_'))]
    if asked:
        raise Refusal(*asked)
    if options.emit_safe_yaml and options.sample is None:
        raise Refusal('--emit-safe-yaml needs --sample NAME: a CamillaDSP file holds one configuration')
    builds = load_builds()
    if options.list:
        if options.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'names': list(builds)}, indent=2))
        else:
            print('\n'.join(f"{name}: {build['title']}" for name, build in builds.items()))
    elif options.sample is None:
        _run_all(builds, options.json)
    elif options.sample not in builds:
        raise Refusal(f"unknown sample {options.sample!r}; one of {', '.join(builds)}")
    else:
        build = builds[options.sample]
        plan = evaluate(options.sample, build)
        text = starter_yaml(options.sample, build) if options.emit_safe_yaml else None
        if options.json:
            print(json.dumps({'schema_version': SCHEMA_VERSION, **plan, **({'yaml': text} if text else {})}, indent=2))
        else:
            print(text.rstrip('\n') if text else format_plan(plan))


def main(argv=None):
    try:
        _run(argv)
    except Refusal as error:
        for reason in error.reasons:
            print(f'REFUSED: {reason}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
