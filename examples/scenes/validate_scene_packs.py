"""Check a scene pack: listening scenes, quiet-hours rules and the limiter level that they expect.

    python3 examples/scenes/validate_scene_packs.py examples/scenes/shop-workday-scenes.example.json [--json]

A pack is a documented example format, not the private file in which the dashboard keeps its scenes. The limits are those
of the code itself: listening_scenes, dsp_model, playback_schedules, loudness_planner and audio_device.

Read-only: it plays nothing, writes nothing and applies nothing. It does not read the limiter of your system either.
Exit status: 0 = PASS, 1 = FAIL (also for a file that cannot be read or is not JSON), 2 = usage error.
"""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))  # so that it also runs from another directory
sys.dont_write_bytecode = True

from garage_audio import listening_scenes, loudness_planner, playback_schedules
from garage_audio.audio_device import LIMITER_DB

SCHEMA = 1
PACK_FIELDS = ('schema', 'name', 'description', 'protection', 'scenes', 'quiet_hours')
SCENE_ENTRY = ('scene',), ('notes', 'loudness')  # required, optional
LOUDNESS_FIELDS = ('listening_spl_db', 'reference_spl_db', 'strength', 'max_cut_db')
MAX_BYTES = 1024 * 1024


# ---- reading -------------------------------------------------------------------------------------
def _refuse_constant(name):
    raise ValueError(f'{name} is not a number')


def _unique(pairs):
    found = {}
    for key, value in pairs:
        if key in found:  # json would silently keep the last one
            raise ValueError(f'the key {ascii(key)} occurs twice in one object')
        found[key] = value
    return found


def read_pack(path):
    """The parsed file. Raises OSError, ValueError or RecursionError."""
    with open(path, 'rb') as file:
        data = file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f'larger than {MAX_BYTES} bytes')
    return json.loads(data.decode('utf-8'), parse_constant=_refuse_constant, object_pairs_hook=_unique)


# ---- checks --------------------------------------------------------------------------------------
def _number(value):
    """A finite int or float. A bool is not a number."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:  # an integer beyond the float range
        return False


def _fields(value, where, required, optional=()):
    """Problems with the fields of an object."""
    if not isinstance(value, dict):
        return [f'{where}: must be an object']
    return ([f'{where}: missing field {name}' for name in required if name not in value]
            + [f'{where}: unknown field {ascii(name)}' for name in value if name not in (*required, *optional)])


def _text(value, where):
    return [] if isinstance(value, str) and value.strip() else [f'{where}: must be text, not blank']


def _items(pack, field, most):
    """(the list, problems)"""
    items = pack.get(field, [])
    if not isinstance(items, list):
        return [], [f'{field}: must be a list']
    return items, [f'{field}: {len(items)} entries; at most {most} are allowed'] if len(items) > most else []


def _real(check, value, where):
    """The reasons of a validator of the codebase, each with its place."""
    try:
        return [f'{where}: {reason}' for reason in check(value)]
    except OverflowError:
        return [f'{where}: a number is too large']


def _identifier(value):
    found = value.get('id') if isinstance(value, dict) else None
    return found if isinstance(found, str) else None


def _repeated(identifier, seen, where):
    if identifier is None:
        return []
    if identifier in seen:
        return [f'{where}: duplicate id {ascii(identifier)}']
    seen.add(identifier)
    return []


def _check_protection(protection):
    found = _fields(protection, 'protection', ('limiter_db',))
    if isinstance(protection, dict) and 'limiter_db' in protection:
        low, high = LIMITER_DB
        if not (_number(protection['limiter_db']) and low <= protection['limiter_db'] <= high):
            found.append(f'protection.limiter_db: a number from {low} to {high} dBFS; the limiter has no "off"')
    return found


def _check_loudness(settings, where):
    found = _fields(settings, where, LOUDNESS_FIELDS)
    if found:
        return found
    try:
        loudness_planner.compute_cut_only_loudness_curve(**settings)
    except loudness_planner.LoudnessError as error:
        return [f'{where}.{error}']
    return []


def _check_scene_entry(entry, where, seen):
    found = _fields(entry, where, *SCENE_ENTRY)
    if not isinstance(entry, dict):
        return found
    if 'scene' in entry:
        scene, place = entry['scene'], f'{where}.scene'
        shape = _fields(scene, place, listening_scenes.FIELDS)  # names the field; the real validator only lists all
        found += shape or _real(listening_scenes.problems, scene, place)
        identifier = _identifier(scene)
        if identifier in listening_scenes.BUILTIN_IDS:
            found.append(f'{place}: {ascii(identifier)} is the id of a built-in scene and cannot be saved over')
        found += _repeated(identifier, seen, place)
    if 'notes' in entry:
        found += _text(entry['notes'], f'{where}.notes')
    if 'loudness' in entry:
        found += _check_loudness(entry['loudness'], f'{where}.loudness')
    return found


def _check_rule(rule, where, seen, scenes):
    shape = _fields(rule, where, playback_schedules.RULE_FIELDS)
    found = shape or _real(playback_schedules.problems, rule, where)
    found += _repeated(_identifier(rule), seen, where)
    wanted = rule.get('scene_id') if isinstance(rule, dict) else None
    if isinstance(wanted, str) and wanted not in scenes:
        found.append(f'{where}: scene_id {ascii(wanted)} is neither in this pack nor built in')
    return found


def pack_problems(pack):
    """Why this is not a valid pack: a list of reasons, empty if it is one."""
    found = _fields(pack, 'pack', PACK_FIELDS)
    if not isinstance(pack, dict):
        return found
    if 'schema' in pack and (type(pack['schema']) is not int or pack['schema'] != SCHEMA):
        found.append(f'schema: must be {SCHEMA}')
    for field in ('name', 'description'):
        if field in pack:
            found += _text(pack[field], field)
    if 'protection' in pack:
        found += _check_protection(pack['protection'])
    entries, too_many = _items(pack, 'scenes', listening_scenes.MAX_SCENES)
    found += too_many
    if entries == [] and isinstance(pack.get('scenes'), list):
        found.append('scenes: at least one scene is required')
    seen = set()
    for index, entry in enumerate(entries):
        found += _check_scene_entry(entry, f'scenes[{index}]', seen)
    rules, too_many = _items(pack, 'quiet_hours', playback_schedules.MAX_RULES)
    found += too_many
    known, seen = seen | listening_scenes.BUILTIN_IDS, set()
    for index, rule in enumerate(rules):
        found += _check_rule(rule, f'quiet_hours[{index}]', seen, known)
    return found


def check_file(path):
    """The report on one file, ready for JSON. Never raises for bad contents."""
    pack = None
    try:
        pack = read_pack(path)
        found = pack_problems(pack)
    except OSError as error:
        found = [f'the file cannot be read: {error.strerror or type(error).__name__}']
    except RecursionError:
        found = ['the file is not usable JSON: nested too deeply']
    except ValueError as error:
        found = [f'the file is not usable JSON: {error}']
    count = {field: len(pack[field]) if isinstance(pack, dict) and isinstance(pack.get(field), list) else 0
             for field in ('scenes', 'quiet_hours')}
    return {'ok': not found, 'status': 'FAIL' if found else 'PASS', 'pack': str(path), **count, 'problems': found}


def main():
    parser = argparse.ArgumentParser(
        description='Check a scene pack against the limits of Garage Audio. Read-only: plays, writes and applies nothing.',
        epilog='Exit status: 0 = PASS, 1 = FAIL, 2 = usage error.', allow_abbrev=False)
    parser.add_argument('pack', help='path of the pack, a JSON file')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    args = parser.parse_args()
    report = check_file(args.pack)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        summary = f"{report['scenes']} scenes, {report['quiet_hours']} quiet-hours rules"
        print(f"{report['status']} {ascii(args.pack)[1:-1]}: "
              + (summary if report['ok'] else f"{len(report['problems'])} problem(s)"))
        for problem in report['problems']:
            print(f'  * {problem}')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
