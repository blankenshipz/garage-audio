#!/usr/bin/env python3
"""Speaker Mount Verifier: garage speaker mounting, rigging safety and vibration isolation.

Read-only and standard library only: no network, no audio, no file writes, and nothing is applied. Every figure and
verdict comes from garage_audio.mounting_advisor or garage_audio.vibration_advisor, and each result is checked by the
audit function of its advisor. The stated values are judged; nothing is measured. A PASS is no structural approval.

  python3 examples/mounting-vibration/verify_speaker_mount.py
  python3 examples/mounting-vibration/verify_speaker_mount.py --list-presets
  python3 examples/mounting-vibration/verify_speaker_mount.py --preset ceiling-pa-no-cable --safety-cable --json
  python3 examples/mounting-vibration/verify_speaker_mount.py --preset thin-pad-sub --stiffness 35000 --pad-height 40

A preset has one or more sections: wall, ceiling, stand, isolation, rattle. The options replace single values of its
sections (see --help), and an option for a section that the preset does not have is refused. Good to know:

* --substrate drops the fastener of the preset, because it belongs to the old wall. Give --fastener-size, or both
  --fastener-pullout and --fastener-shear, with it.
* --stiffness and --deflection replace each other. The presets give the stiffness, so another mass or number of mounts
  changes the deflection too. If both options are given, they must agree within 1 %.
* In a preset with isolation and rattle, the rattle section uses the natural frequency of the isolation section.
* --rattle-source can be repeated and replaces the whole list of the preset; "none" empties it.

The worst section decides the status, and a failed audit is a FAIL. A check that the advisor skipped does not change
the status, but the notes name it.

Exit status: 0 for PASS or WARN, and for --help and --list-presets; 1 for FAIL; 2 for an invalid, missing or unfitting
value, with one line on stderr.
Advisors: docs/mounting-advisor.md and docs/vibration-advisor.md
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
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}     # any other verdict is a FAIL
ADVISOR_ERRORS = (mounting.MountingAdvisorError, vibration.VibrationAdvisorError)

# Section: (title, module, name of its function), in the order of the report. Isolation comes before rattle.
SECTIONS = {
    'wall': ('Wall mount', mounting, 'evaluate_wall_mount'),
    'ceiling': ('Ceiling mount', mounting, 'evaluate_ceiling_mount'),
    'stand': ('Floor stand', mounting, 'evaluate_stand_stability'),
    'isolation': ('Isolation mounts', vibration, 'design_isolation_mount'),
    'rattle': ('Garage rattle', vibration, 'evaluate_structure_rattle')}

DEFAULT_PRESET = 'wood-stud-bookshelf'

CEILING_PA = {'speaker_mass_kg': 14.0, 'hardware_mass_kg': 2.5, 'hang_point_count': 2, 'bridle_angle_deg': 20.0,
              'point_ultimate_load_n': 2200.0, 'has_secondary_safety_cable': True, 'ceiling_height_m': 3.0,
              'speaker_bottom_height_m': 2.3, 'garage_door_open_clearance_m': 0.4}
FLOOR_SUB = {'enclosure_mass_kg': 30.0, 'num_mounts': 4, 'mount_type': 'elastomer_pad', 'stiffness_n_per_m': 35000.0,
             'unloaded_height_mm': 40.0, 'enclosure_height_mm': 480.0, 'base_width_mm': 420.0,
             'min_operating_hz': 25.0}
# Preset: what it is, the expected status, and the payload of each section.
PRESETS = {
    'wood-stud-bookshelf': {
        'about': 'bookshelf speaker on a bracket lagged into a wood stud, with a steel safety tether',
        'expected': 'PASS', 'sections': {
            'wall': {'speaker_mass_kg': 6.5, 'bracket_mass_kg': 1.5, 'cantilever_arm_m': 0.22,
                     'bolt_vertical_spacing_m': 0.18, 'top_fastener_count': 1, 'total_fastener_count': 2,
                     'substrate': 'wood_stud', 'fastener_size': 'lag_5/16', 'has_safety_tether': True,
                     'overhead_walkway': True}}},
    'isolated-floor-sub': {
        'about': 'subwoofer on well deflected elastomer pads on a concrete slab, at a moderate 96 dB peak',
        'expected': 'PASS', 'sections': {
            'isolation': FLOOR_SUB,
            'rattle': {'floor_structure': 'concrete_slab_on_grade', 'sub_peak_spl_db': 96.0,
                       'rattle_sources': ['garage_door_track'], 'near_garage_door': False, 'high_pass_hz': 25.0}}},
    'workbench-monitor': {
        'about': 'monitor decoupled from the workbench by small, well deflected elastomer pads',
        'expected': 'PASS', 'sections': {
            'isolation': {'enclosure_mass_kg': 8.0, 'num_mounts': 4, 'mount_type': 'elastomer_pad',
                          'stiffness_n_per_m': 13000.0, 'unloaded_height_mm': 20.0, 'enclosure_height_mm': 330.0,
                          'base_width_mm': 210.0, 'min_operating_hz': 45.0}}},
    'ceiling-pa-safety-cable': {
        'about': 'PA speaker hung from two ceiling joist points, with a secondary safety cable',
        'expected': 'PASS', 'sections': {'ceiling': CEILING_PA}},
    'masonry-long-arm': {
        'about': 'heavier speaker on a long arm on block wall anchors: '
                 'above the minimum of 5:1, below the recommended 10:1',
        'expected': 'WARN', 'sections': {
            'wall': {'speaker_mass_kg': 14.0, 'bracket_mass_kg': 3.0, 'cantilever_arm_m': 0.45,
                     'bolt_vertical_spacing_m': 0.2, 'top_fastener_count': 2, 'total_fastener_count': 4,
                     'substrate': 'concrete_cmu', 'fastener_size': 'anchor_1/4_sleeve', 'has_safety_tether': True,
                     'overhead_walkway': True}}},
    'loud-shop-rattle': {
        'about': 'well isolated subwoofer at 104 dB on a framed shop floor: the tool chest and the shelving rattle',
        'expected': 'WARN', 'sections': {
            'isolation': FLOOR_SUB,
            'rattle': {'floor_structure': 'wood_frame_shop_floor', 'sub_peak_spl_db': 104.0,
                       'rattle_sources': ['tool_chest', 'metal_shelving'], 'near_garage_door': False,
                       'high_pass_hz': 25.0}}},
    'ceiling-pa-no-cable': {
        'about': 'UNSAFE example: the same hung PA speaker without the secondary safety cable',
        'expected': 'FAIL', 'sections': {'ceiling': {**CEILING_PA, 'has_secondary_safety_cable': False}}},
    'drywall-anchors': {
        'about': 'UNSAFE example: 12 kg speaker on toggle anchors in hollow drywall, without a tether',
        'expected': 'FAIL', 'sections': {
            'wall': {'speaker_mass_kg': 12.0, 'bracket_mass_kg': 1.5, 'cantilever_arm_m': 0.25,
                     'bolt_vertical_spacing_m': 0.15, 'top_fastener_count': 2, 'total_fastener_count': 4,
                     'substrate': 'hollow_drywall', 'fastener_size': 'toggle_1/4', 'has_safety_tether': False,
                     'overhead_walkway': True}}},
    'thin-pad-sub': {
        'about': 'BROKEN example: subwoofer on thin, rigid pads that amplify its lowest octave',
        'expected': 'FAIL', 'sections': {
            'isolation': {**FLOOR_SUB, 'stiffness_n_per_m': 400000.0, 'unloaded_height_mm': 6.0}}},
    'tripod-tip-over': {
        'about': 'UNSAFE example: heavy PA speaker high on a light tripod, which a bump can tip over',
        'expected': 'FAIL', 'sections': {
            'stand': {'speaker_mass_kg': 18.0, 'stand_mass_kg': 4.0, 'speaker_cg_height_m': 1.6,
                      'stand_cg_height_m': 0.6, 'base_radius_m': 0.55, 'base_type': 'tripod',
                      'lateral_bump_force_n': 45.0}}}}

VALUES_NOTE = ('The presets are made-up examples, not products. Use the data sheets of your own speaker, bracket, '
               'fasteners and mounts.')
STRUCTURE_NOTE = ('The advisor cannot see whether a fastener really sits in sound structure. Capacities are ULTIMATE '
                  '(breaking) loads, and the advisor applies the safety factor to them itself.')
DYNAMIC_NOTE = ('Elastomers are stiffer in motion than at rest, so the real natural frequency is higher than stated. '
                'Leave a margin.')
AIRBORNE_NOTE = 'Isolation mounts act on vibration in the structure only. They do not stop airborne bass.'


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


def finite_or(word):
    """A type for a finite number, or None for ``word``."""
    def convert(text):
        return None if text == word else finite(text)
    return convert


NUMBER, COUNT = {'type': finite, 'metavar': 'N'}, {'type': whole, 'metavar': 'N'}
SWITCH = {'action': argparse.BooleanOptionalAction}
FASTENERS = tuple(size for sizes in mounting.FASTENER_CAPACITY_N.values() for size in sizes)

# Group: {option: (the field per section, arguments for argparse, help)}.
OPTIONS = {
    'wall, ceiling and stand': {
        '--speaker-mass': ({name: 'speaker_mass_kg' for name in ('wall', 'ceiling', 'stand')}, NUMBER,
                           'mass of the speaker in kg')},
    'wall': {
        '--bracket-mass': ({'wall': 'bracket_mass_kg'}, NUMBER, 'mass of the bracket in kg'),
        '--arm': ({'wall': 'cantilever_arm_m'}, NUMBER, 'from the wall to the centre of gravity in m'),
        '--bolt-spacing': ({'wall': 'bolt_vertical_spacing_m'}, NUMBER, 'from the top to the bottom fasteners in m'),
        '--top-fasteners': ({'wall': 'top_fastener_count'}, COUNT, 'fasteners in the top row'),
        '--total-fasteners': ({'wall': 'total_fastener_count'}, COUNT, 'all fasteners'),
        '--substrate': ({'wall': 'substrate'}, {'choices': mounting.SUBSTRATES}, 'what the fasteners sit in'),
        '--fastener-size': ({'wall': 'fastener_size'}, {'choices': FASTENERS}, 'must suit the substrate'),
        '--fastener-pullout': ({'wall': 'fastener_ultimate_pullout_n'}, NUMBER,
                               'ULTIMATE pull-out load of one fastener in N, instead of the table of the advisor'),
        '--fastener-shear': ({'wall': 'fastener_ultimate_shear_n'}, NUMBER,
                             'ULTIMATE shear load of one fastener in N, instead of the table of the advisor'),
        '--safety-tether': ({'wall': 'has_safety_tether'}, SWITCH, 'a separate steel tether is fitted'),
        '--overhead-walkway': ({'wall': 'overhead_walkway'}, SWITCH, 'people can be below')},
    'ceiling': {
        '--hardware-mass': ({'ceiling': 'hardware_mass_kg'}, NUMBER, 'mass of frame, slings and shackles in kg'),
        '--hang-points': ({'ceiling': 'hang_point_count'}, COUNT, 'number of hang points'),
        '--bridle-angle': ({'ceiling': 'bridle_angle_deg'}, NUMBER,
                           'angle of the slings from the vertical in degrees, below 60'),
        '--point-ultimate-load': ({'ceiling': 'point_ultimate_load_n'}, NUMBER,
                                  'ULTIMATE load of the weakest part of one point in N'),
        '--safety-cable': ({'ceiling': 'has_secondary_safety_cable'}, SWITCH, 'a secondary safety cable is fitted'),
        '--ceiling-height': ({'ceiling': 'ceiling_height_m'}, NUMBER, 'floor to ceiling in m'),
        '--speaker-bottom-height': ({'ceiling': 'speaker_bottom_height_m'}, NUMBER,
                                    'floor to the bottom of the speaker in m'),
        '--door-clearance': ({'ceiling': 'garage_door_open_clearance_m'},
                             {'type': finite_or('unknown'), 'metavar': 'N'},
                             'from the speaker to the open garage door in m, negative for an overlap, or "unknown"')},
    'stand': {
        '--stand-mass': ({'stand': 'stand_mass_kg'}, NUMBER, 'mass of the stand with its ballast in kg'),
        '--speaker-cg-height': ({'stand': 'speaker_cg_height_m'}, NUMBER,
                                'centre of gravity of the speaker above the floor in m'),
        '--stand-cg-height': ({'stand': 'stand_cg_height_m'}, NUMBER,
                              'centre of gravity of the stand above the floor in m'),
        '--base-radius': ({'stand': 'base_radius_m'}, NUMBER,
                          'in m: centre to foot, radius of a round plate, or HALF the side of a square plate'),
        '--base-type': ({'stand': 'base_type'}, {'choices': tuple(mounting.LEVER_SHARE)}, 'kind of base'),
        '--bump-force': ({'stand': 'lateral_bump_force_n'}, NUMBER, 'sideways push at the speaker in N')},
    'isolation': {
        '--enclosure-mass': ({'isolation': 'enclosure_mass_kg'}, NUMBER, 'mass of the enclosure in kg'),
        '--mounts': ({'isolation': 'num_mounts'}, COUNT, 'number of equal mounts'),
        '--mount-type': ({'isolation': 'mount_type'}, {'choices': tuple(vibration.MOUNT_TYPES)},
                         'sets the default damping and compression limit too'),
        '--stiffness': ({'isolation': 'stiffness_n_per_m'}, NUMBER, 'stiffness of one mount in N/m'),
        '--deflection': ({'isolation': 'static_deflection_mm'}, NUMBER,
                         'static deflection under this load in mm, instead of --stiffness'),
        '--damping': ({'isolation': 'damping_ratio'}, NUMBER, 'damping ratio (default: by mount type)'),
        '--pad-height': ({'isolation': 'unloaded_height_mm'}, NUMBER, 'unloaded height of a mount in mm'),
        '--enclosure-height': ({'isolation': 'enclosure_height_mm'}, NUMBER, 'height of the enclosure in mm'),
        '--base-width': ({'isolation': 'base_width_mm'}, NUMBER, 'narrowest side of the base in mm'),
        '--min-frequency': ({'isolation': 'min_operating_hz'}, NUMBER, 'lowest frequency that is played in Hz'),
        '--max-compression': ({'isolation': 'max_compression_pct'}, NUMBER,
                              'largest static compression in percent (default: by mount type)')},
    'rattle': {
        '--floor': ({'rattle': 'floor_structure'}, {'choices': tuple(vibration.FLOORS)}, 'structure of the floor'),
        '--peak-spl': ({'rattle': 'sub_peak_spl_db'}, NUMBER, 'peak level of the subwoofer in dB'),
        '--rattle-source': ({'rattle': 'rattle_sources'},
                            {'action': 'append', 'choices': (*vibration.RATTLE_SOURCES, 'none')},
                            'loose thing in the garage; repeat it for more, "none" for an empty list'),
        '--near-garage-door': ({'rattle': 'near_garage_door'}, SWITCH, 'the subwoofer is near the garage door'),
        '--high-pass': ({'rattle': 'high_pass_hz'}, {'type': finite_or('none'), 'metavar': 'N'},
                        'high-pass of the subwoofer in Hz, or "none"')}}
FIELDS_OF = {option: fields for group in OPTIONS.values() for option, (fields, _, _) in group.items()}


class InputError(ValueError):
    """An option that is invalid, missing or does not fit the preset."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def build_parser():
    listed = '\n'.join(f"  {name} ({preset['expected']}{', default' if name == DEFAULT_PRESET else ''})\n"
                       f"      {preset['about']}\n      sections: {', '.join(preset['sections'])}"
                       for name, preset in PRESETS.items())
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset NAME] [options] | --list-presets    (see --help)',
                    formatter_class=argparse.RawDescriptionHelpFormatter,
                    epilog=f'presets:\n{listed}\n\nRead-only: nothing is played, written or applied.\n'
                           'Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid, missing or unfitting value.')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME', help='one of the presets below')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their expected status')
    parser.add_argument('--json', action='store_true', help='print one JSON object instead of the text')
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(f'for presets with the section {title}')
        for option, (_, arguments, text) in options.items():
            # The option itself is the key, and without a default only the given options are in the result.
            group.add_argument(option, dest=option, default=argparse.SUPPRESS, help=text, **arguments)
    return parser


def in_options(section, message):
    """The message of an advisor with the options instead of its field names."""
    options = {fields[section]: option for option, fields in FIELDS_OF.items() if section in fields}
    message = re.sub(r'\bpayload\.(\w+)', lambda found: options.get(found[1], found[1]), message)
    message = re.sub(r'^payload: ', '', message)
    # The other names, but not plain words such as "substrate".
    return re.sub(r'(?<![-\w])[a-z]+(?:_[a-z]+)+\b', lambda found: options.get(found[0], found[0]), message)


# ---- judgement -----------------------------------------------------------------------------------
def merge(preset, overrides):
    """The payloads of the preset with the overrides, {option: value}. The preset itself is not changed."""
    payloads = {section: dict(payload) for section, payload in PRESETS[preset]['sections'].items()}
    for option in overrides:
        if not any(section in payloads for section in FIELDS_OF[option]):
            raise InputError(f"{option}: does not apply to the preset {preset}, which has only: "
                             f"{', '.join(payloads)}")
    # An option also drops what it replaces in the preset, but never another option.
    if '--substrate' in overrides:
        payloads['wall'].pop('fastener_size', None)
    if '--deflection' in overrides:
        payloads['isolation'].pop('stiffness_n_per_m', None)
    for option, value in overrides.items():
        if option == '--rattle-source' and 'none' in value:
            if len(value) > 1:
                raise InputError('--rattle-source: none does not go together with another source')
            value = []
        for section, field in FIELDS_OF[option].items():
            if section in payloads:
                payloads[section][field] = value
    return payloads


def judge(section, payload):
    """One section: the payload, the result of the advisor function and its audit."""
    title, module, function = SECTIONS[section]
    try:
        result = getattr(module, function)(payload)
    except ADVISOR_ERRORS as error:
        raise InputError(in_options(section, error.message)) from None
    if module is mounting:
        audit = mounting.audit_mounting_plan({'function': function, 'payload': payload}, result)
    else:
        audit = vibration.audit_vibration_plan(payload, result)
    status = STATUS_OF.get(result['status'], 'FAIL') if audit['ok'] else 'FAIL'
    return {'title': title, 'function': function, 'status': status, 'payload': payload, 'result': result,
            'audit': audit}


def notes_for(sections):
    notes = [VALUES_NOTE]
    if 'wall' in sections or 'ceiling' in sections:
        notes.append(STRUCTURE_NOTE)
    if 'isolation' in sections:
        notes.append(DYNAMIC_NOTE)
    if 'rattle' in sections:
        notes.append(AIRBORNE_NOTE)
    notes += [f"Not checked, {part['title'].lower()}, {check['name']}: {check['message']}"
              for part in sections.values() for check in part['result']['checks'] if check['status'] == 'skipped']
    return notes


def verify(preset, overrides=None):
    """The whole report, ready for JSON. ``overrides`` is {option: value}; a refused value raises an InputError."""
    overrides = overrides or {}
    payloads, sections, extra_notes = merge(preset, overrides), {}, []
    for section in SECTIONS:
        if section not in payloads:
            continue
        payload = payloads[section]
        if section == 'rattle' and 'isolation' in sections:
            raw_hz = sections['isolation']['result']['natural_frequency_hz']
            lo_hz, hi_hz = vibration.NATURAL_HZ
            clamped_hz = min(max(raw_hz, lo_hz), hi_hz)
            payload.update(isolation_used=True, natural_frequency_hz=clamped_hz)
            if clamped_hz != raw_hz:
                extra_notes.append(
                    f'Rattle check clamped the isolation natural frequency from {raw_hz:.3g} Hz to '
                    f'{clamped_hz:g} Hz (the rattle advisor accepts {lo_hz:g} to {hi_hz:g} Hz); '
                    'see the isolation section for the actual value.'
                )
        sections[section] = judge(section, payload)
    status = max((part['status'] for part in sections.values()), key=STATUSES.index)
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'preset': preset,
            'about': PRESETS[preset]['about'], 'status': status, 'exit_code': int(status == 'FAIL'),
            'overrides': overrides, 'sections': sections,
            'audits_ok': all(part['audit']['ok'] for part in sections.values()),
            'notes': notes_for(sections) + extra_notes,
            'safety_notes': list(dict.fromkeys(part['result']['safety_note'] for part in sections.values()))}


# ---- text ----------------------------------------------------------------------------------------
def key_rows(section, result):
    """[(label, text)] of the main figures of one section."""
    if section == 'wall':
        return [('Load', f"{result['total_mass_kg']:g} kg, {result['total_weight_n']:.1f} N"),
                ('Per fastener', f"{result['tension_per_top_fastener_n']:.1f} N pull-out in the top row, "
                                 f"{result['shear_per_fastener_n']:.1f} N shear"),
                ('Capacity', f"{result['pullout_capacity_n']:g} N pull-out ({result['pullout_capacity_source']}), "
                             f"{result['shear_capacity_n']:g} N shear ({result['shear_capacity_source']})")]
    if section == 'ceiling':
        return [('Load', f"{result['total_mass_kg']:g} kg, {result['total_weight_n']:.1f} N"),
                ('Per hang point', f"{result['tension_per_point_n']:.1f} N of {result['point_capacity_n']:g} N")]
    if section == 'stand':
        return [('Centre of gravity', f"{result['combined_cg_height_m']:.2f} m above the floor"),
                ('Moments', f"{result['resisting_moment_nm']:.1f} Nm resisting, "
                            f"{result['overturning_moment_nm']:.1f} Nm overturning")]
    if section == 'isolation':
        # Each bound is rounded to its safe side.
        stiffest = math.floor(result['max_stiffness_for_isolation_n_per_m'])
        smallest = math.ceil(result['min_deflection_for_isolation_mm'] * 100) / 100
        return [('Natural frequency', f"{result['natural_frequency_hz']:.1f} Hz, isolates above "
                                      f"{result['isolation_start_hz']:.1f} Hz"),
                ('Per mount', f"{result['mass_per_mount_kg']:.2f} kg, {result['stiffness_n_per_m']:.0f} N/m, "
                              f"{result['static_deflection_mm']:.2f} mm deflection"),
                ('For isolation', f'at most {stiffest} N/m, at least {smallest:.2f} mm deflection')]
    return [('Floor', f"{result['floor_structure']}, benefit of mounts: {result['isolation_benefit']}"),
            *((item['source'], f"{item['severity']}, path: {item['dominant_path']}") for item in result['sources'])]


def as_text(report):
    lines = [f"Speaker Mount Verifier: {report['preset']}", report['about'], f"Status: {report['status']}"]
    if report['overrides']:
        lines.append(f"Given by options: {', '.join(report['overrides'])}")
    for section, part in report['sections'].items():
        result, audit = part['result'], part['audit']
        lines += ['', f"{part['title']}: {part['status']}"]
        lines += [f"  {label + ':':<22}{text}" for label, text in key_rows(section, result)]
        lines += [f"  [{check['status']}] {check['name']}: {check['message']}" for check in result['checks']]
        lines += [f'  - {text}' for text in result['recommendations']]
        lines.append('  Audit: ok, the result belongs to its inputs' if audit['ok'] else
                     f"  Audit: FAILED: {' '.join(audit['errors'])}")
    lines += ['', 'Notes:', *(f'  - {text}' for text in report['notes'])]
    return '\n'.join([*lines, '', *(f'Safety note: {text}' for text in report['safety_notes']),
                      f"Result: {report['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    if as_json:
        return as_json_text({'schema_version': SCHEMA_VERSION, 'presets': [
            {'preset': name, 'about': preset['about'], 'expected_status': preset['expected'],
             'default': name == DEFAULT_PRESET, 'sections': preset['sections']}
            for name, preset in PRESETS.items()]})
    return '\n'.join(f"{name:<25}{preset['expected']:<6}{preset['about']}"
                     f"{' (default)' if name == DEFAULT_PRESET else ''}" for name, preset in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, listing, as_json = (overrides.pop(name) for name in ('preset', 'list_presets', 'json'))
    if listing:
        if overrides:
            parser.error(f'{next(iter(overrides))}: does not apply to --list-presets')
        print(list_presets(as_json))
        return 0
    try:
        report = verify(preset or DEFAULT_PRESET, overrides)
    except InputError as error:
        parser.error(str(error))        # exits with 2
    print(as_json_text(report) if as_json else as_text(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
