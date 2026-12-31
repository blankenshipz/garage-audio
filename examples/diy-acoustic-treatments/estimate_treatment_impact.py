#!/usr/bin/env python3
"""Validate the DIY treatment plans and estimate what they do to a garage's RT60.

Standard library only. Reads the four JSON plans, scans this kit for host-specific details and
prints a table. It writes nothing and plays nothing. Exit codes: 0 valid, 1 validation failure.

RT60 = 0.161 * V / A (Sabine), V in m3 and A in metric Sabins (m2). These are planning estimates:
the formula assumes a diffuse field, which a garage does not have at low frequencies.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
GUIDE = HERE.parents[1] / 'docs' / 'DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md'
PLANS = {
    '01-four-panel-first-reflection-kit.json': ('porous_panel', '1 First-reflection panels'),
    '02-corner-superchunk-bass-traps.json': ('corner_trap', '2 Corner superchunks'),
    '03-workbench-ceiling-cloud.json': ('ceiling_cloud', '3 Ceiling cloud'),
    '04-garage-door-rattle-damping.json': ('rattle_damping', '4 Door rattle damping'),
}
BANDS = (63, 125, 250, 500, 1000, 2000, 4000)

# Reference 2-car garage. Coefficients are typical planning values, not measurements.
LENGTH, WIDTH, HEIGHT = 6.5, 6.5, 2.7
VOLUME = LENGTH * WIDTH * HEIGHT
FLOOR = LENGTH * WIDTH
WALLS = 2 * (LENGTH + WIDTH) * HEIGHT
DOOR = 4.88 * 2.13
SURFACES = {  # name: (area in m2, absorption coefficient per band)
    'concrete': (FLOOR, (0.01, 0.01, 0.01, 0.02, 0.02, 0.02, 0.03)),
    'drywall': (FLOOR + WALLS - DOOR, (0.20, 0.25, 0.10, 0.06, 0.05, 0.07, 0.09)),
    'steel_door': (DOOR, (0.10, 0.10, 0.08, 0.05, 0.05, 0.05, 0.05)),
}
CONTENTS = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.0)  # shelves, bench and clutter, metric Sabins (m2)

ALLOWED_URLS = re.compile(
    r'https://github\.com/blankenshipz/garage-audio/(?:issues|pulls)(?![\w/.?#-])')
# Generic patterns only. A hit is reported by kind and line, never by its text.
HOST_DETAILS = {
    'IPv4 address': r'(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])',
    'IPv6 address': r'(?<![\w:])(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}|f[de][0-9a-f]{2}:[0-9a-f:]{2,})',
    'absolute home path': r'/(?:home|Users)/[\w.-]+|/root/\w|\b[A-Z]:\\+Users\\+\w',
    'tailnet domain': r'\b[\w-]+\.ts\.net\b|\b[\w-]+\.beta\.tailscale\.net\b',
    'local hostname': r'\b[\w-]+\.(?:local|lan|internal)\b',
    'MAC address': r'(?<![\w:-])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![\w:-])',
    'email address': r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+',
    'device serial': r'\bserial(?:[ _-]?(?:number|no))?["\']?\s*[:=#]\s*["\']?(?=\w*\d)\w{6,}'
                     r'|\busb-\w+-\d\d\b',
    'secret': r'\b(?:password|passwd|secret|token|api[_-]?key)["\']?\s*[:=]\s*["\']?[\w/+.-]{6,}'
              r'|\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{16}\b|\bsk-[\w-]{20,}'
              r'|-----BEGIN [A-Z ]*PRIVATE KEY',
    'unexpected repository URL': r'github\.com/[\w-]+/[\w-]+',
}
HOST_DETAILS = {kind: re.compile(pattern, re.IGNORECASE) for kind, pattern in HOST_DETAILS.items()}


def scan_text(text):
    """Return (line number, kind) for everything that looks tied to one host."""
    hits = []
    for number, line in enumerate(text.splitlines(), 1):
        line = ALLOWED_URLS.sub('', line)
        hits += [(number, kind) for kind, pattern in HOST_DETAILS.items() if pattern.search(line)]
    return hits


class Checker:
    """Reads fields from a plan and collects every problem instead of stopping at the first."""

    def __init__(self, name, plan):
        self.name, self.plan, self.errors = name, plan, []

    def need(self, condition, message):
        if not condition:
            self.errors.append(f'{self.name}: {message}')
        return bool(condition)

    def get(self, path, kind, fallback):
        value = self.plan
        for key in path.split('.'):
            value = value.get(key) if isinstance(value, dict) else None
        if kind is float:
            good = is_number(value)
        elif kind is bool:
            good = isinstance(value, bool)
        else:
            good = isinstance(value, kind) and bool(value)
        return value if self.need(good, f'{path} is missing or invalid') else fallback


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def check_plan(name, plan, treatment_type):
    """Return (errors, numbers for the report)."""
    c = Checker(name, plan)
    c.need(plan.get('schema_version') == 1, 'schema_version must be 1')
    c.need(plan.get('treatment_type') == treatment_type, f'treatment_type must be {treatment_type}')
    for path in ('plan_id', 'title', 'summary', 'quantity.unit', 'dimensions.outside', 'placement.location',
                 'placement.mounting', 'safety.fire.core', 'safety.fire.test_basis',
                 'safety.fire.combustible_parts', 'safety.moisture.notes', 'safety.moisture.inspection'):
        c.get(path, str, '')
    for path in ('placement.keep_clear', 'build_steps', 'safety.ppe'):
        items = c.get(path, list, [])
        c.need(all(isinstance(item, str) and item for item in items), f'{path} must hold non-empty text')
    for path, fields in (('materials', ('item', 'unit', 'spec')), ('cut_list', ('part', 'size'))):
        for index, row in enumerate(c.get(path, list, [])):
            c.need(isinstance(row, dict) and all(isinstance(row.get(key), str) and row[key] for key in fields)
                   and is_number(row.get('quantity')), f'{path}[{index}] is incomplete')
    for path in ('estimate_notice', 'costs.basis', 'absorption.basis'):
        c.need('approximate' in c.get(path, str, '').lower(), f'{path} must say that values are approximate')

    count = c.get('quantity.count', int, 0)
    c.need(is_number(count) and count > 0, 'quantity.count must be a positive whole number')
    c.need(c.get('dimensions.unit', str, '') == 'mm', 'dimensions.unit must be mm')
    width = c.get('dimensions.absorbing_face_width', float, 0)
    height = c.get('dimensions.absorbing_face_height', float, 0)
    c.need(width > 0 and height > 0, 'the absorbing face must have a size')
    c.need(c.get('dimensions.core_thickness', float, 0) > 0, 'dimensions.core_thickness must be above 0')
    c.get('dimensions.air_gap', float, 0)
    area = count * width * height / 1e6 if is_number(count) else 0

    # Added absorption is net: what the treatment covers no longer absorbs.
    table = c.get('absorption.coefficients', dict, {})
    c.need(set(table) == {str(band) for band in BANDS}, f'absorption.coefficients must cover {BANDS} Hz')
    alphas = [table.get(str(band)) for band in BANDS]
    if not c.need(all(is_number(a) and a <= 1 for a in alphas), 'absorption coefficients must be 0 to 1'):
        alphas = [0] * len(BANDS)
    low = c.get('absorption.low_confidence_bands_hz', list, [])
    c.need(63 in low and 125 in low, '63 and 125 Hz must be marked as low confidence')
    surface = c.get('absorption.replaced_surface', str, 'none')
    replaced = c.get('absorption.replaced_area_m2_each', float, 0) * (count if is_number(count) else 0)
    c.need(surface == 'none' or surface in SURFACES, 'absorption.replaced_surface is unknown')
    c.need((surface == 'none') == (replaced == 0), 'replaced surface and area do not match')
    old = SURFACES[surface][1] if surface in SURFACES else [0] * len(BANDS)
    net = [area * new - replaced * before for new, before in zip(alphas, old)]

    rows = c.get('costs.items', list, [])
    good = c.need(all(isinstance(row, dict) and row.get('item') and is_number(row.get('amount')) for row in rows),
                  'costs.items is incomplete')
    total = c.get('costs.estimated_total', float, 0)
    budget = c.get('costs.budget', float, 0)
    c.need(c.get('costs.currency', str, '') == 'USD', 'costs.currency must be USD')
    if good:
        c.need(math.isclose(sum(row['amount'] for row in rows), total, abs_tol=0.01),
               'costs.items do not add up to costs.estimated_total')
    c.need(0 < total <= budget, 'costs.estimated_total must be above 0 and within costs.budget')

    finish = c.get('safety.fire.exposed_finish_class', str, '')
    c.need(c.get('safety.fire.keep_certificates', bool, False), 'fire certificates must be kept')
    clearance = c.get('safety.moisture.min_slab_clearance_mm', float, 0)
    c.need(c.get('safety.moisture.vapor_barrier_wrap', bool, True) is False, 'the wrap must be breathable')
    warnings = ' '.join(str(item) for item in c.get('safety.warnings', list, [])).lower()
    overhead = c.get('placement.overhead', bool, False)
    retained = c.get('placement.secondary_retention', bool, False)
    c.need(retained or not overhead, 'overhead treatment needs secondary retention')
    if treatment_type == 'rattle_damping':
        c.need(not any(alphas), 'door damping must not claim absorption')
        c.need(finish == 'not Class A', 'combustible door parts must not be described as Class A')
        c.need(all(word in warnings for word in ('torsion', 'technician', 'carbon monoxide')),
               'warnings must cover torsion springs, a technician and carbon monoxide')
    else:
        c.need(finish == 'Class A', 'the exposed finish must be Class A')
        c.need(clearance >= 50, 'porous material must stay at least 50 mm off the slab')
        c.need(treatment_type != 'ceiling_cloud' or overhead, 'a ceiling cloud must be marked overhead')
    return c.errors, {'net': net, 'cost': total, 'budget': budget}


def load(folder):
    """Return (errors, results by file name) for the plans, after scanning every file for host details."""
    errors, results = [], {}
    found = {path.name for path in folder.glob('*.json')}
    errors += [f'{name}: unexpected plan' for name in sorted(found - set(PLANS))]
    for name, (treatment_type, _) in PLANS.items():
        try:
            plan = json.loads((folder / name).read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            errors.append(f'{name}: cannot be read ({type(error).__name__})')
            continue
        if not isinstance(plan, dict):
            errors.append(f'{name}: must be a JSON object')
            continue
        problems, results[name] = check_plan(name, plan, treatment_type)
        errors += problems
    files = {path.resolve() for path in folder.iterdir() if path.is_file()}
    files |= {Path(__file__).resolve(), HERE / 'README.md', GUIDE}
    for path in sorted(files):
        try:
            hits = scan_text(path.read_text(encoding='utf-8'))
        except (OSError, ValueError) as error:
            errors.append(f'{path.name}: cannot be scanned ({type(error).__name__})')
            continue
        errors += [f'{path.name}:{number}: possible {kind}' for number, kind in hits]
    return errors, results, len(files)


def report(results, scanned):
    base = [sum(area * alphas[i] for area, alphas in SURFACES.values()) + CONTENTS[i] for i in range(len(BANDS))]
    total = [sum(result['net'][i] for result in results.values()) for i in range(len(BANDS))]

    def rt60(added):
        return [0.161 * VOLUME / (a + b) for a, b in zip(base, added)]

    def row(label, values, form):
        return f'{label:<28}' + ''.join(f'{value:>7{form}}' for value in values)

    before, after = rt60([0] * len(BANDS)), rt60(total)
    lines = [
        'DIY garage acoustic treatment estimate (Sabine, approximate planning values)',
        f'Reference garage: {LENGTH} x {WIDTH} x {HEIGHT} m, volume {VOLUME:.1f} m3',
        f'Validated: {len(results)} plans; {scanned} files scanned, no host-specific details found',
        '',
        'Net added absorption, metric Sabins (m2)',
        row('Octave band (Hz)', BANDS, 'd'),
    ]
    lines += [row(PLANS[name][1], [value + 0.0 for value in result['net']], '.2f')
              for name, result in results.items()]
    lines += [row('All four kits', total, '.2f'), row('Untreated garage', base, '.2f'), '',
              'Estimated RT60 (seconds)', row('Octave band (Hz)', BANDS, 'd'), row('Before', before, '.2f')]
    lines += [row(f'Kit {PLANS[name][1][0]} alone', rt60(result['net']), '.2f') for name, result in results.items()]
    lines += [row('After, all four kits', after, '.2f'),
              row('Change, all four kits (%)', [100 * (a / b - 1) for a, b in zip(after, before)], '.0f'), '',
              'Cost (approximate USD; Sabin = metric Sabin, m2)',
              f'{"Kit":<28}{"Cost":>7}{"Budget":>8}{"$/Sabin 125 Hz":>16}{"$/Sabin 500 Hz":>16}']

    def per_sabin(cost, net):
        return f'{cost / net:.0f}' if net > 0.005 else 'N/A'

    def cost_row(label, cost, budget, net):
        at = [per_sabin(cost, net[BANDS.index(band)]) for band in (125, 500)]
        return f'{label:<28}{cost:>7.0f}{budget:>8.0f}{at[0]:>16}{at[1]:>16}'

    lines += [cost_row(PLANS[name][1], r['cost'], r['budget'], r['net']) for name, r in results.items()]
    lines += [cost_row('All four kits', sum(r['cost'] for r in results.values()),
                       sum(r['budget'] for r in results.values()), total), '',
              'Notes',
              '- Net means minus the drywall absorption that a treatment covers.',
              '- 63 and 125 Hz are low confidence: single room modes dominate there, not a diffuse field.',
              '- Kit 4 reduces rattle and leakage. It adds no absorption, so its cost per Sabin is N/A.',
              '- Air absorption is ignored. Measure your own room before and after.']
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description='Validate the DIY plans and estimate their effect on RT60.')
    parser.add_argument('--plans-dir', type=Path, default=HERE, help='folder with the four plans (default: this one)')
    folder = parser.parse_args().plans_dir
    if not folder.is_dir():
        parser.error('--plans-dir is not a folder')
    errors, results, scanned = load(folder)
    if errors:
        print('Validation failed:', *(f'- {error}' for error in errors), sep='\n', file=sys.stderr)
        return 1
    print(report(results, scanned))
    return 0


if __name__ == '__main__':
    sys.exit(main())
