#!/usr/bin/env python3
"""Mount & Vibration Safety Checker: wall brackets, hung speakers, and a subwoofer on isolation pads.

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. The verdicts are
those of garage_audio.mounting_advisor and garage_audio.vibration_advisor, each checked by the audit function of its
advisor.

  python3 examples/mounting/verify_speaker_mounts.py --preset stud-wall-bookshelf
  python3 examples/mounting/verify_speaker_mounts.py --preset ceiling-overhead-pa --no-safety-cable --format json

Presets, which are examples and not your mount; replace their values with your own by the options:

* stud-wall-bookshelf: PASS. A bookshelf speaker on a bracket that is lagged into a wood stud, with a safety tether.
* ceiling-overhead-pa: PASS. A PA speaker below ceiling joists with a safety cable, clear of the open garage door.
* drywall-toggle-unsafe: FAIL. What not to do: 12 kg on toggle bolts in hollow drywall, without a tether.
* concrete-slab-sub: WARN. The pads pass, but at a peak of 104 dB the garage door track and the tool chest rattle. On a
  slab that rattle is airborne, so no pad stops it. It is a PASS below 100 dB, and a FAIL from 110 dB, with a third
  source, or with --near-garage-door.

The pads of the subwoofer are given by their stiffness, so another mass or number of pads changes the deflection and the
natural frequency. --pad-deflection-mm replaces the stiffness, and is the deflection under the load as it then is.

The worst status decides. A failed audit is a FAIL, and a check that was skipped is at best a WARN: it did not pass.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid, missing or unfitting option.
Background: docs/mounting-advisor.md and docs/vibration-advisor.md
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import mounting_advisor as mounting  # noqa: E402
from garage_audio import vibration_advisor as vibration  # noqa: E402

SCHEMA_VERSION = 1
STATUSES = ('PASS', 'WARN', 'FAIL')
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL', 'skipped': 'SKIPPED'}
ADVISOR_ERRORS = (mounting.MountingAdvisorError, vibration.VibrationAdvisorError)
MAX_ADVICE = 4                              # per advisor function, in the table

WALL, CEILING = 'evaluate_wall_mount', 'evaluate_ceiling_mount'
PADS, RATTLE = 'design_isolation_mount', 'evaluate_structure_rattle'
TITLES = {WALL: 'Wall mount', CEILING: 'Ceiling mount', PADS: 'Isolation pads', RATTLE: 'Garage rattle'}

# Preset: what it is, and the payload of each advisor function that judges it.
PRESETS = {
    'stud-wall-bookshelf': ('Bookshelf speaker on a bracket lagged into a wood stud, with a safety tether', {
        WALL: {'speaker_mass_kg': 7.0, 'bracket_mass_kg': 1.5, 'cantilever_arm_m': 0.2, 'bolt_vertical_spacing_m': 0.15,
               'top_fastener_count': 2, 'total_fastener_count': 4, 'substrate': 'wood_stud',
               'fastener_size': 'lag_5/16', 'has_safety_tether': True, 'overhead_walkway': True}}),
    'ceiling-overhead-pa': ('PA speaker hung from ceiling joists, with a secondary safety cable', {
        CEILING: {'speaker_mass_kg': 16.0, 'hardware_mass_kg': 3.0, 'hang_point_count': 2, 'bridle_angle_deg': 30.0,
                  'point_ultimate_load_n': 2000.0, 'has_secondary_safety_cable': True, 'ceiling_height_m': 3.0,
                  'speaker_bottom_height_m': 2.3, 'garage_door_open_clearance_m': 0.3}}),
    'drywall-toggle-unsafe': ('UNSAFE example: speaker on toggle bolts in hollow drywall, without a tether', {
        WALL: {'speaker_mass_kg': 12.0, 'bracket_mass_kg': 1.5, 'cantilever_arm_m': 0.25,
               'bolt_vertical_spacing_m': 0.2, 'top_fastener_count': 2, 'total_fastener_count': 4,
               'substrate': 'hollow_drywall', 'fastener_size': 'toggle_1/4',
               'has_safety_tether': False, 'overhead_walkway': True}}),
    'concrete-slab-sub': ('Subwoofer on isolation pads on a slab on grade, with loose things around it', {
        PADS: {'enclosure_mass_kg': 35.0, 'num_mounts': 4, 'mount_type': 'sorbothane', 'stiffness_n_per_m': 17000.0,
               'unloaded_height_mm': 40.0, 'enclosure_height_mm': 500.0, 'base_width_mm': 450.0,
               'min_operating_hz': 25.0},
        # The natural frequency comes from the design of the pads.
        RATTLE: {'floor_structure': 'concrete_slab_on_grade', 'sub_peak_spl_db': 104.0,
                 'rattle_sources': ['garage_door_track', 'tool_chest'], 'isolation_used': True,
                 'near_garage_door': False, 'high_pass_hz': 25.0}})}


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisors check the range."""
    try:
        value = float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


def whole(text):
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'must be a whole number, not {text[:40]!r}') from None


def clearance(text):
    """A finite number, or None for ``unknown``."""
    return None if text == 'unknown' else finite(text)


NUMBER, COUNT, SWITCH = {'type': finite}, {'type': whole}, {'action': argparse.BooleanOptionalAction}
FASTENERS = tuple(size for sizes in mounting.FASTENER_CAPACITY_N.values() for size in sizes)

# Group: {option: (field per advisor function, arguments for argparse, help)}.
OPTIONS = {
    'speaker': {
        'speaker_mass_kg': ({WALL: 'speaker_mass_kg', CEILING: 'speaker_mass_kg', PADS: 'enclosure_mass_kg'}, NUMBER,
                            'every preset: mass of the speaker or subwoofer'),
        'safety_cable': ({WALL: 'has_safety_tether', CEILING: 'has_secondary_safety_cable'}, SWITCH,
                         'wall and ceiling presets: an independent steel tether or cable is fitted')},
    'wall presets': {
        'bracket_mass_kg': ({WALL: 'bracket_mass_kg'}, NUMBER, 'mass of the bracket'),
        'cantilever_arm_m': ({WALL: 'cantilever_arm_m'}, NUMBER, 'from the wall to the centre of gravity'),
        'bolt_spacing_m': ({WALL: 'bolt_vertical_spacing_m'}, NUMBER,
                           'from the top row of fasteners to the bottom row'),
        'top_fasteners': ({WALL: 'top_fastener_count'}, COUNT, 'fasteners in the top row'),
        'total_fasteners': ({WALL: 'total_fastener_count'}, COUNT, 'all fasteners'),
        'substrate': ({WALL: 'substrate'}, {'choices': mounting.SUBSTRATES},
                      'what the fasteners sit in; another one than that of the preset needs --fastener-size or both '
                      'ultimate loads too'),
        'fastener_size': ({WALL: 'fastener_size'}, {'choices': FASTENERS}, 'must suit the substrate'),
        'fastener_pullout_n': ({WALL: 'fastener_ultimate_pullout_n'}, NUMBER,
                               'ULTIMATE pull-out load of one fastener, instead of the table of the advisor'),
        'fastener_shear_n': ({WALL: 'fastener_ultimate_shear_n'}, NUMBER, 'ULTIMATE shear load of one fastener'),
        'overhead_walkway': ({WALL: 'overhead_walkway'}, SWITCH, 'people can be below')},
    'ceiling preset': {
        'hardware_mass_kg': ({CEILING: 'hardware_mass_kg'}, NUMBER, 'frame, slings and shackles'),
        'hang_points': ({CEILING: 'hang_point_count'}, COUNT, 'number of hang points'),
        'bridle_angle_deg': ({CEILING: 'bridle_angle_deg'}, NUMBER, 'slings from the vertical, below 60'),
        'point_ultimate_load_n': ({CEILING: 'point_ultimate_load_n'}, NUMBER,
                                  'ULTIMATE load of the weakest part of one point'),
        'ceiling_height_m': ({CEILING: 'ceiling_height_m'}, NUMBER, 'floor to ceiling'),
        'speaker_bottom_height_m': ({CEILING: 'speaker_bottom_height_m'}, NUMBER, 'floor to the bottom of the speaker'),
        'garage_door_clearance_m': ({CEILING: 'garage_door_open_clearance_m'}, {'type': clearance},
                                    'to the open door, its tracks and opener rail; negative is an overlap; "unknown" '
                                    'skips the check')},
    'subwoofer preset': {
        'pad_type': ({PADS: 'mount_type'}, {'choices': tuple(vibration.MOUNT_TYPES)}, 'type of the pads or springs'),
        'pad_count': ({PADS: 'num_mounts'}, COUNT, 'number of pads'),
        'pad_stiffness_n_per_m': ({PADS: 'stiffness_n_per_m'}, NUMBER, 'of one pad'),
        'pad_deflection_mm': ({PADS: 'static_deflection_mm'}, NUMBER,
                              'under the load; replaces the stiffness of the preset'),
        'pad_height_mm': ({PADS: 'unloaded_height_mm'}, NUMBER, 'without load'),
        'pad_damping_ratio': ({PADS: 'damping_ratio'}, NUMBER, 'by default typical for the type'),
        'pad_max_compression_pct': ({PADS: 'max_compression_pct'}, NUMBER, 'by default typical for the type'),
        'enclosure_height_mm': ({PADS: 'enclosure_height_mm'}, NUMBER, 'height of the subwoofer'),
        'base_width_mm': ({PADS: 'base_width_mm'}, NUMBER, 'narrowest side of its base'),
        'min_operating_hz': ({PADS: 'min_operating_hz'}, NUMBER, 'lowest frequency that is played'),
        'floor': ({RATTLE: 'floor_structure'}, {'choices': tuple(vibration.FLOORS)}, 'floor under the subwoofer'),
        'sub_peak_spl_db': ({RATTLE: 'sub_peak_spl_db'}, NUMBER, 'peak level of the subwoofer'),
        'rattle_sources': ({RATTLE: 'rattle_sources'}, {'nargs': '*', 'choices': vibration.RATTLE_SOURCES},
                           'loose things; replaces those of the preset, and may be empty'),
        'near_garage_door': ({RATTLE: 'near_garage_door'}, SWITCH, 'the subwoofer is near the door'),
        'high_pass_hz': ({RATTLE: 'high_pass_hz'}, NUMBER,
                         'high-pass filter of the subwoofer; it does not change --min-operating-hz')}}
FIELDS = {name: option[0] for group in OPTIONS.values() for name, option in group.items()}


class InputError(ValueError):
    """An option that cannot be used here."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def flag(name):
    return '--' + name.replace('_', '-')


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s --preset PRESET [options]    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Exit status: 0 PASS or WARN, 1 FAIL, '
                           '2 invalid, missing or unfitting option.')
    parser.add_argument('--preset', choices=tuple(PRESETS), required=True, help='the mount to start from')
    parser.add_argument('--format', choices=('table', 'json'), default='table', help='output format (default: table)')
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(f'values for the {title}')
        for name, (_, arguments, text) in options.items():
            extra = {} if arguments is SWITCH or 'choices' in arguments else {'metavar': 'N'}
            # Without a default, only the options that were given are in the result.
            group.add_argument(flag(name), default=argparse.SUPPRESS, help=text, **arguments, **extra)
    return parser


def build_payloads(preset, overrides):
    """{advisor function: payload} of a preset with the options that were given."""
    payloads = {function: dict(payload) for function, payload in PRESETS[preset][1].items()}
    for name in overrides:
        if not set(FIELDS[name]) & set(payloads):
            raise InputError(f'{flag(name)}: does not apply to the preset {preset}')
    # These values of a preset belong to what is replaced here.
    if 'substrate' in overrides and overrides['substrate'] != payloads[WALL]['substrate']:
        del payloads[WALL]['fastener_size']
    if 'pad_deflection_mm' in overrides:
        del payloads[PADS]['stiffness_n_per_m']
    for name, value in overrides.items():
        for function, field in FIELDS[name].items():
            if function in payloads:
                payloads[function][field] = value
    return payloads


def in_options(message, functions):
    """The message of an advisor with the names of the options instead of those of its fields."""
    names = {field: flag(name) for name, fields in FIELDS.items() for function, field in fields.items()
             if function in functions}
    message = re.sub(r'(?:payload\.)?\b([a-z_]+)\b',
                     lambda found: names.get(found[1], found[0]), message)
    return message.removeprefix('payload: ')


# ---- judgement -----------------------------------------------------------------------------------
def worst(statuses):
    """The worst status. Nothing to judge, or an unknown status, is a FAIL."""
    statuses = ['WARN' if status == 'SKIPPED' else status for status in statuses]
    if not statuses or any(status not in STATUSES for status in statuses):
        return 'FAIL'
    return max(statuses, key=STATUSES.index)


def judge(function, payload):
    """One advisor function with its audit. A value that the advisor refuses raises the error of the advisor."""
    if function in (WALL, CEILING):
        result = getattr(mounting, function)(payload)
        audit = mounting.audit_mounting_plan({'function': function, 'payload': payload}, result)
    else:
        result = getattr(vibration, function)(payload)
        audit = vibration.audit_vibration_plan(payload, result)
    genuine = audit['ok'] is True
    status = worst([STATUS_OF.get(result['status']), *(STATUS_OF.get(check['status']) for check in result['checks']),
                    'PASS' if genuine else 'FAIL'])
    return {'status': status, 'audit_ok': genuine, 'audit_errors': list(audit['errors']), 'result': result}


def check_mount(preset, overrides):
    """The whole report, ready for JSON."""
    payloads, results = build_payloads(preset, overrides), {}
    for function, payload in payloads.items():
        if function == RATTLE:
            natural, (low, high) = results[PADS]['result']['natural_frequency_hz'], vibration.NATURAL_HZ
            if not low <= natural <= high:
                raise InputError(f'the pads would have a natural frequency of {natural:.4g} Hz; the rattle advisor '
                                 f'takes {low:g} to {high:g} Hz. Check their stiffness or deflection')
            payload['natural_frequency_hz'] = natural
        results[function] = judge(function, payload)
    overall = worst(item['status'] for item in results.values())
    return {'schema_version': SCHEMA_VERSION, 'preset': preset, 'description': PRESETS[preset][0], 'applied': False,
            'live_sound_changed': False, 'overall_status': overall, 'exit_code': 1 if overall == 'FAIL' else 0,
            'overrides': overrides, 'inputs': {name: item['result']['inputs'] for name, item in results.items()},
            'results': results,
            'safety_notes': list(dict.fromkeys(item['result']['safety_note'] for item in results.values()))}


# ---- table ---------------------------------------------------------------------------------------
def cut(value):
    """Cut and not rounded: a safety factor of 4.999 must not read as 5.00."""
    return f'{math.floor(value * 100) / 100:.2f}'


def band_text(band):
    return f"{band['frequency_hz']:g} Hz {band['transmissibility']:.3f} ({band['transmissibility_db']:+.1f} dB)"


def figures(function, result):
    """[(label, text)] of the key figures."""
    inputs = result['inputs']
    if function in (WALL, CEILING):
        rows = [('Governing safety factor', f"{cut(result['governing_safety_factor'])} (minimum "
                                            f"{result['minimum_safety_factor']:g}, target "
                                            f"{result['target_safety_factor']:g})"),
                ('Load', f"{result['total_mass_kg']:g} kg, {result['total_weight_n']:.1f} N")]
        if function == WALL:
            size = inputs['fastener_size'] or 'fasteners with stated loads'
            return rows + [
                ('Fasteners', f"{inputs['total_fastener_count']} x {size} in {inputs['substrate']}, "
                              f"{inputs['top_fastener_count']} in the top row"),
                ('Per fastener', f"pull-out {result['tension_per_top_fastener_n']:.1f} of "
                                 f"{result['pullout_capacity_n']:g} N, shear {result['shear_per_fastener_n']:.1f} of "
                                 f"{result['shear_capacity_n']:g} N"),
                ('Safety tether', 'fitted' if inputs['has_safety_tether'] else 'NOT FITTED')]
        door = inputs['garage_door_open_clearance_m']
        return rows + [
            ('Hang points', f"{inputs['hang_point_count']} at {inputs['bridle_angle_deg']:g} degrees, "
                            f"{result['tension_per_point_n']:.1f} of {result['point_capacity_n']:g} N each"),
            ('Safety cable', 'fitted' if inputs['has_secondary_safety_cable'] else 'NOT FITTED'),
            ('Clearance to open door', 'unknown' if door is None else f'{door:g} m')]
    if function == PADS:
        return [('Pads', f"{inputs['num_mounts']} x {inputs['mount_type']}, {result['mass_per_mount_kg']:g} kg each"),
                ('Static deflection', f"{result['static_deflection_mm']:.2f} mm, "
                                      f"{result['static_compression_pct']:.1f} % of the height (limit "
                                      f"{inputs['max_compression_pct']:g} %)"),
                ('Natural frequency', f"{result['natural_frequency_hz']:.2f} Hz"),
                ('Isolation start', f"{result['isolation_start_hz']:.2f} Hz"),
                ('Transmissibility', f"{band_text(result['at_min_operating'])} at the lowest operating frequency"),
                ('Bands', ', '.join(map(band_text, result['bands'])))]
    sources = ', '.join(f"{item['source']} ({item['dominant_path']})" for item in result['sources'])
    return [('Peak level', f"{result['sub_peak_spl_db']:g} dB on {result['floor_structure']}"),
            ('Rattle sources', sources or 'none'),
            ('Benefit of pads here', result['isolation_benefit'])]


def as_table(report):
    lines = [f"Mount & Vibration Safety Check: {report['preset']}", report['description']]
    for function, item in report['results'].items():
        result = item['result']
        lines += ['', f"{TITLES[function]} ({function}): {item['status']}"]
        lines += [f'  {label + ":":<25}{text}' for label, text in figures(function, result)]
        lines += [f"  [{STATUS_OF.get(check['status'], 'FAIL')}] {check['name']}: {check['message']}"
                  for check in result['checks']]
        lines.append('  [PASS] audit: The result agrees with its inputs.' if item['audit_ok'] else
                     f"  [FAIL] audit: {' '.join(item['audit_errors'])}")
    items = report['results'].values()
    for title, texts in (
            ('Violations', [text for item in items for text in (*item['result']['violations'], *item['audit_errors'])]),
            ('Warnings', [text for item in items for text in item['result']['warnings']]),
            ('Recommendations', [text for item in items for text in item['result']['recommendations'][:MAX_ADVICE]])):
        if texts:
            lines += ['', f'{title}:', *(f'  - {text}' for text in dict.fromkeys(texts))]
    hidden = sum(max(0, len(item['result']['recommendations']) - MAX_ADVICE) for item in items)
    if hidden:
        lines.append(f'  ({hidden} more with --format json)')
    return '\n'.join([*lines, '', f"Overall: {report['overall_status']}",
                      *(f'Safety note: {text}' for text in report['safety_notes'])])


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, output = overrides.pop('preset'), overrides.pop('format')
    try:
        report = check_mount(preset, overrides)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    except ADVISOR_ERRORS as error:
        parser.error(in_options(error.message, PRESETS[preset][1]))
    print(json.dumps(report, indent=2, allow_nan=False) if output == 'json' else as_table(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
