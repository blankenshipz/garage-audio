"""Porous absorbers, bass traps and what they do to the reverberation of a room (stdlib only).

``calculate_porous_absorption`` gives the absorption of a panel in front of a hard wall, ``design_bass_trap`` the sizes
of a membrane or Helmholtz trap for one frequency, and ``plan_room_treatment`` the RT60 of a room before and after.
``audit_treatment_plan`` checks a proposed plan and never raises.

These are estimates to choose between options before anything is bought. The RT60 formulas assume an even sound field,
which a small room does not have in the bass. Panel edges, furniture and openings are not counted. Measure afterwards.

Read-only: nothing here plays sound, writes a file or applies a setting. Fire, exits and electrical clearance are
checked only as far as the plan states them; this replaces neither the data sheet nor the local building rules.
"""
import cmath
import json
import math

from .room_acoustics import DIMENSIONS, ROOM_M, SPEED_OF_SOUND_MPS
from .room_decay import AIR_PER_M, SABINE, SURFACES
from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
OCTAVE_BANDS_HZ = (63, 125, 250, 500, 1000, 2000, 4000)
NRC_BANDS_HZ = (250, 500, 1000, 2000)
THIRD_OCTAVES_HZ = (50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150,
                    4000, 5000)

# Limits of the input values.
THICKNESS_MM, AIR_GAP_MM = (5.0, 600.0), (0.0, 1000.0)
FLOW_RESISTIVITY, FREQUENCY_HZ = (1000.0, 200_000.0), (20.0, 20_000.0)
TRAP_HZ, TRAP_DEPTH_MM, PANEL_MASS_KG_M2 = (20.0, 300.0), (10.0, 1000.0), (0.5, 50.0)
PERFORATION_PCT, HOLE_DIAMETER_MM, PANEL_THICKNESS_MM = (0.05, 30.0), (1.0, 50.0), (1.0, 50.0)
BASELINE_RT60_S, TARGET_RT60_S = (0.1, 15.0), (0.1, 5.0)
AREA_M2, SIDE_M = (0.01, 100.0), (0.05, 20.0)
MAX_FREQUENCIES, MAX_ENTRIES, MAX_COUNT, MAX_NAME = 64, 32, 500, 64
MAX_INPUT_BYTES = 1024 * 1024

# Typical values, not those of one product: the flow resistivity of a real one can be a third lower or higher.
MATERIAL_PRESETS = {
    'mineral_wool_45kg': {
        'description': 'Mineral (stone) wool slab, 45 kg/m3', 'kind': 'fibrous', 'density_kg_m3': 45,
        'flow_resistivity_pa_s_m2': 14_000, 'fire_rated': True,
        'fire_note': 'The wool itself does not burn; the fabric and the frame can.',
        'moisture_note': 'Repels water but dries slowly: keep it off the floor and off damp walls.',
        'recommended_thickness_mm': (50, 200)},
    'mineral_wool_60kg': {
        'description': 'Mineral (stone) wool slab, 60 kg/m3', 'kind': 'fibrous', 'density_kg_m3': 60,
        'flow_resistivity_pa_s_m2': 22_000, 'fire_rated': True,
        'fire_note': 'The wool itself does not burn; the fabric and the frame can.',
        'moisture_note': 'Repels water but dries slowly: keep it off the floor and off damp walls.',
        'recommended_thickness_mm': (50, 150)},
    'rigid_fiberglass_48kg': {
        'description': 'Rigid fiberglass board, 48 kg/m3', 'kind': 'fibrous', 'density_kg_m3': 48,
        'flow_resistivity_pa_s_m2': 17_000, 'fire_rated': True,
        'fire_note': 'Unfaced board hardly burns; a paper facing does.',
        'moisture_note': 'Sags and loses its effect when wet: only for a dry place.',
        'recommended_thickness_mm': (25, 150)},
    'rigid_fiberglass_96kg': {
        'description': 'Rigid fiberglass board, 96 kg/m3', 'kind': 'fibrous', 'density_kg_m3': 96,
        'flow_resistivity_pa_s_m2': 36_000, 'fire_rated': True,
        'fire_note': 'Unfaced board hardly burns; a paper facing does.',
        'moisture_note': 'Sags and loses its effect when wet: only for a dry place.',
        'recommended_thickness_mm': (25, 100)},
    'recycled_cotton_40kg': {
        'description': 'Recycled cotton (denim) batt, 40 kg/m3', 'kind': 'fibrous', 'density_kg_m3': 40,
        'flow_resistivity_pa_s_m2': 12_000, 'fire_rated': False,
        'fire_note': 'Burns unless it is treated: use only a product with a fire certificate.',
        'moisture_note': 'Soaks up water and can grow mold: not for a damp garage.',
        'recommended_thickness_mm': (50, 150)},
    'melamine_foam_10kg': {
        'description': 'Open-cell melamine foam, 10 kg/m3', 'kind': 'foam', 'density_kg_m3': 10,
        'flow_resistivity_pa_s_m2': 10_000, 'fire_rated': True,
        'fire_note': 'Melamine foam resists fire; polyurethane foam that looks the same burns fast. Check the label.',
        'moisture_note': 'Soaks up water: keep it dry.',
        'recommended_thickness_mm': (30, 100)},
}

TRAP_TYPES = ('membrane', 'helmholtz')
PLACEMENTS = ('wall', 'ceiling', 'corner')
_CONCRETE, _DRYWALL, _TREATED = SURFACES['concrete'], SURFACES['drywall'], SURFACES['treated']
# (floor, walls, ceiling), each with the absorption per octave band. The bands are those of room_decay.
SURFACE_PRESETS = {'garage_concrete': _CONCRETE, 'drywall_workshop': _DRYWALL, 'treated_studio': _TREATED}
DEFAULT_SURFACE = 'garage_concrete'

# Miki (1990), with 1000 f / flow resistivity: (real factor, imaginary factor, exponent).
MIKI_IMPEDANCE, MIKI_WAVENUMBER = (5.50, 8.43, -0.632), (7.81, 11.41, -0.618)
DELANY_BAZLEY_RANGE = (0.01, 1.0)           # of frequency over flow resistivity
MODEL_RANGE = (0.001, 1.0)                  # Miki stays plausible further down
ANGLE_STEPS = 180                           # even, for Simpson's rule over 0 to 90 degrees

MEMBRANE_FACTOR = 60.0                      # f0 = 60 / sqrt(kg/m2 x m)
END_CORRECTION = 1.6                        # of the hole radius, for both ends together
# Taken where nothing is given and the target alone does not decide it.
DEFAULT_DEPTH_MM = {'membrane': 100.0, 'helmholtz': 150.0}
DEFAULT_HOLE_MM, DEFAULT_PANEL_MM = 6.0, 12.0
TRAP_PEAK_ABSORPTION, TRAP_FLOOR_ABSORPTION = 0.7, 0.05     # built traps seldom reach the ideal 1.0

# Judgements. A value exactly on a limit is still on the better side.
TUNING_TOLERANCE_PCT = 5.0
MAX_DEPTH_WAVELENGTHS = 0.1                 # a deeper cavity is no longer a simple spring
NARROW_Q, HEAVY_PANEL_KG_M2 = 8.0, 15.0
OVER_DAMPED_S, MAX_BASS_RATIO, RT60_TOLERANCE = 0.20, 1.5, 0.2
HIGH_COVERAGE_PCT = 60.0
TREBLE_ONLY = (0.5, 1.5)                    # absorption at 250 Hz below this, and at 2 kHz this many times higher
MAX_DEPTH_SHARE = 0.5                       # of the smallest room dimension
MEAN_ABSORPTION = (0.001, 0.99)
TOLERANCE = 1e-9

SAFETY_RULE = ('Read-only: nothing was changed. Keep exits, vents, heaters and electrical panels clear, and use only '
               'materials with a fire certificate.')
# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class TreatmentPlannerError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a TreatmentPlannerError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise TreatmentPlannerError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _optional(value, field, limits, unit=''):
    return None if value is None else _number(value, field, limits, unit)


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise TreatmentPlannerError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _count(value, field):
    if type(value) is not int or not 1 <= value <= MAX_COUNT:
        raise TreatmentPlannerError(f'{field}: must be a whole number from 1 to {MAX_COUNT}')
    return value


def _flag(value, field):
    if type(value) is not bool:
        raise TreatmentPlannerError(f'{field}: must be true or false')
    return value


def _name(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise TreatmentPlannerError(f'{field}: must be printable text of at most {MAX_NAME} characters')
    return value.strip()


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise TreatmentPlannerError(f'{field}: must be a dict')
    if any(not isinstance(key, str) or key not in allowed for key in value):
        raise TreatmentPlannerError(f"{field}: has an unknown field; allowed: {', '.join(allowed)}")
    return {key: item for key, item in value.items() if item is not None}


def _entries(value, field):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or len(value) > MAX_ENTRIES:
        raise TreatmentPlannerError(f'{field}: must be a list of at most {MAX_ENTRIES} entries')
    return list(value)


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def advise(self, advice):
        if advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def verdict(self):
        verdict = 'fail' if self.violations else 'warn' if self.warnings else 'pass'
        return {'ok': verdict != 'fail', 'verdict': verdict}

    def lists(self):
        return {'checks': self.checks, 'violations': self.violations, 'warnings': self.warnings,
                'recommendations': self.recommendations}


def _report(findings, **parts):
    return {'schema_version': SCHEMA_VERSION, 'applied': False, **findings.verdict(), **parts, **findings.lists()}


# ---- porous absorbers ----------------------------------------------------------------------------
def _absorption(frequency, resistivity, thickness_m, gap_m, cosine):
    """1 - |r|^2 of a porous layer, an air gap and a rigid wall, for one angle of incidence.

    Pressure and velocity are carried from the wall to the front with the transfer matrix of each layer, all impedances
    relative to that of air. For the gap alone this is Z = -j cot(k d), without its poles.
    """
    air = 2 * math.pi * frequency / SPEED_OF_SOUND_MPS
    ratio = 1000 * frequency / resistivity
    real, imaginary, exponent = MIKI_IMPEDANCE
    impedance = 1 + complex(real, -imaginary) * ratio ** exponent
    real, imaginary, exponent = MIKI_WAVENUMBER
    wavenumber = air * (1 + complex(real, -imaginary) * ratio ** exponent)
    # The part of the wave across the layer: the one along it is the same in air and in the layer.
    across = cmath.sqrt(wavenumber ** 2 - air ** 2 * (1 - cosine ** 2))
    layer = impedance * wavenumber / across
    pressure = math.cos(air * gap_m * cosine)
    velocity = 1j * math.sin(air * gap_m * cosine) * cosine
    c, s = cmath.cos(across * thickness_m), 1j * cmath.sin(across * thickness_m)
    pressure, velocity = c * pressure + layer * s * velocity, s / layer * pressure + c * velocity
    reflection = (pressure * cosine - velocity) / (pressure * cosine + velocity)
    return min(max(1 - abs(reflection) ** 2, 0.0), 1.0)


def _random_absorption(frequency, resistivity, thickness_m, gap_m):
    """Paris' formula: the integral of absorption(angle) x sin(2 angle) from 0 to 90 degrees, by Simpson's rule."""
    step = math.pi / 2 / ANGLE_STEPS        # both ends of the integral are 0
    total = math.fsum(
        (4 if index % 2 else 2) * math.sin(2 * index * step)
        * _absorption(frequency, resistivity, thickness_m, gap_m, math.cos(index * step))
        for index in range(1, ANGLE_STEPS))
    return min(max(total * step / 3, 0.0), 1.0)


def _material(preset, resistivity, field=''):
    """(name of the preset or None, flow resistivity)."""
    if (preset is None) == (resistivity is None):
        raise TreatmentPlannerError(f'{field}material: give either preset or flow_resistivity_pa_s_m2')
    if preset is None:
        return None, _number(resistivity, f'{field}flow_resistivity_pa_s_m2', FLOW_RESISTIVITY, ' Pa s/m2')
    _choice(preset, f'{field}preset', MATERIAL_PRESETS)
    return preset, float(MATERIAL_PRESETS[preset]['flow_resistivity_pa_s_m2'])


def _layer(thickness_mm, air_gap_mm, field=''):
    return (_number(thickness_mm, f'{field}thickness_mm', THICKNESS_MM, ' mm'),
            _number(air_gap_mm, f'{field}air_gap_mm', AIR_GAP_MM, ' mm'))


def _preset_view(name):
    return {**MATERIAL_PRESETS[name],
            'recommended_thickness_mm': list(MATERIAL_PRESETS[name]['recommended_thickness_mm'])}


def material_presets():
    """A JSON-ready copy of MATERIAL_PRESETS."""
    return {name: _preset_view(name) for name in MATERIAL_PRESETS}


def _thickness_trouble(preset, thickness, label):
    """What is wrong with the thickness of a preset material, as the list of a check."""
    if preset is None:
        return []
    low, high = MATERIAL_PRESETS[preset]['recommended_thickness_mm']
    if low <= thickness <= high:
        return []
    return [('warn', f'{label}: {thickness:g} mm is outside the {low} to {high} mm that suit {preset}.',
             'Use a thicker layer or an air gap behind it.' if thickness < low
             else 'Use a thinner layer with an air gap, or a material with a lower flow resistivity.')]


def _quarter_wave_hz(depth_mm):
    return SPEED_OF_SOUND_MPS / (4 * depth_mm / 1000)


def calculate_porous_absorption(thickness_mm, flow_resistivity_pa_s_m2=None, preset=None, air_gap_mm=0.0,
                                frequencies_hz=None):
    """The absorption of a porous panel, with an optional air gap, in front of a hard wall.

    Give either ``preset``, one of MATERIAL_PRESETS, or the flow resistivity in Pa s/m2. The material follows the
    model of Miki (1990). That is a refit of the one of Delany and Bazley, which is valid for a frequency over flow
    resistivity of 0.01 to 1 and goes wrong below that, where Miki stays plausible: ``in_delany_bazley_range`` marks
    each frequency.

    ``alpha_normal`` is for sound that arrives straight, ``alpha_random`` for sound from everywhere, by Paris' formula
    over 0 to 90 degrees for an endless panel with an undivided gap. Both are 0 to 1; a laboratory can report more,
    because of the panel edges. ``nrc`` is the mean of ``alpha_random`` at 250, 500, 1000 and 2000 Hz, rounded to 0.05.
    From ``quarter_wave_hz`` up, the panel with its gap is a quarter of a wavelength deep and works best.
    """
    preset, resistivity = _material(preset, flow_resistivity_pa_s_m2)
    thickness, gap = _layer(thickness_mm, air_gap_mm)
    if frequencies_hz is None:
        frequencies = [float(value) for value in THIRD_OCTAVES_HZ]
    elif not isinstance(frequencies_hz, (list, tuple)) or not 1 <= len(frequencies_hz) <= MAX_FREQUENCIES:
        raise TreatmentPlannerError(f'frequencies_hz: must be a list of 1 to {MAX_FREQUENCIES} numbers')
    else:
        frequencies = [_number(value, f'frequencies_hz[{index}]', FREQUENCY_HZ, ' Hz')
                       for index, value in enumerate(frequencies_hz)]
    layer = (resistivity, thickness / 1000, gap / 1000)

    def row(frequency):
        low, high = DELANY_BAZLEY_RANGE
        return {'frequency_hz': _tidy(frequency), 'alpha_normal': _tidy(_absorption(frequency, *layer, 1.0), 4),
                'alpha_random': _tidy(_random_absorption(frequency, *layer), 4),
                'in_delany_bazley_range': low <= frequency / resistivity <= high}

    bands = [row(float(band)) for band in OCTAVE_BANDS_HZ]
    mean = math.fsum(_random_absorption(float(band), *layer) for band in NRC_BANDS_HZ) / len(NRC_BANDS_HZ)
    findings = _Findings()
    findings.add('thickness', _thickness_trouble(preset, thickness, 'The panel'), 'The thickness suits the material.')
    outside = sorted({value for value in (*frequencies, *map(float, OCTAVE_BANDS_HZ))
                      if not MODEL_RANGE[0] <= value / resistivity <= MODEL_RANGE[1]})
    findings.add('model_range', [(
        'warn', f'{len(outside)} frequencies from {outside[0]:g} to {outside[-1]:g} Hz are outside the range of the '
                'model for this flow resistivity.', 'Use the values there only as a rough guide.')] if outside else [],
        'All frequencies are within the range of the model.')
    if preset is not None:
        findings.advise(MATERIAL_PRESETS[preset]['fire_note'])
        findings.advise(MATERIAL_PRESETS[preset]['moisture_note'])
    return _report(
        findings,
        inputs={'thickness_mm': thickness, 'flow_resistivity_pa_s_m2': resistivity, 'preset': preset,
                'air_gap_mm': gap},
        material=None if preset is None else _preset_view(preset), model='miki_1990',
        quarter_wave_hz=_tidy(_quarter_wave_hz(thickness + gap), 2), nrc=_tidy(math.floor(mean * 20 + 0.5) / 20, 2),
        octave_bands=bands, absorption=[row(frequency) for frequency in frequencies])


# ---- bass traps ----------------------------------------------------------------------------------
_TRAP_NUMBERS = {
    'depth_mm': (TRAP_DEPTH_MM, ' mm'), 'panel_mass_kg_m2': (PANEL_MASS_KG_M2, ' kg/m2'),
    'perforation_pct': (PERFORATION_PCT, ' %'), 'hole_diameter_mm': (HOLE_DIAMETER_MM, ' mm'),
    'panel_thickness_mm': (PANEL_THICKNESS_MM, ' mm')}
_TRAP_PARTS = {'membrane': ('depth_mm', 'panel_mass_kg_m2'),
               'helmholtz': ('depth_mm', 'perforation_pct', 'hole_diameter_mm', 'panel_thickness_mm')}


def _resonance_hz(kind, sizes):
    depth_m = sizes['depth_mm'] / 1000
    if kind == 'membrane':
        return MEMBRANE_FACTOR / math.sqrt(sizes['panel_mass_kg_m2'] * depth_m)
    neck_m = (sizes['panel_thickness_mm'] + END_CORRECTION * sizes['hole_diameter_mm'] / 2) / 1000
    return SPEED_OF_SOUND_MPS / (2 * math.pi) * math.sqrt(sizes['perforation_pct'] / 100 / (neck_m * depth_m))


def _solve(kind, target, sizes, unknown):
    """The one unknown size that puts the resonance on the target."""
    if kind == 'membrane':
        product = (MEMBRANE_FACTOR / target) ** 2       # kg/m2 x m
        if unknown == 'depth_mm':
            return product / sizes['panel_mass_kg_m2'] * 1000
        return product / (sizes['depth_mm'] / 1000)
    square = (2 * math.pi * target / SPEED_OF_SOUND_MPS) ** 2       # perforation / (neck x depth), in 1/m2
    if unknown in ('depth_mm', 'perforation_pct'):
        neck_m = (sizes['panel_thickness_mm'] + END_CORRECTION * sizes['hole_diameter_mm'] / 2) / 1000
        if unknown == 'depth_mm':
            return sizes['perforation_pct'] / 100 / (neck_m * square) * 1000
        return square * neck_m * sizes['depth_mm'] / 1000 * 100
    neck_mm = sizes['perforation_pct'] / 100 / (square * sizes['depth_mm'] / 1000) * 1000
    if unknown == 'panel_thickness_mm':
        return neck_mm - END_CORRECTION * sizes['hole_diameter_mm'] / 2
    return (neck_mm - sizes['panel_thickness_mm']) * 2 / END_CORRECTION


def _trap(target_hz, trap_type, given, field=''):
    """(the ``trap`` part of a report, its troubles)."""
    target = _number(target_hz, f'{field}target_hz', TRAP_HZ, ' Hz')
    kind = _choice(trap_type, f'{field}trap_type', TRAP_TYPES)
    parts = _TRAP_PARTS[kind]
    sizes = {}
    for name, value in given.items():
        if value is None:
            continue
        if name not in parts:
            raise TreatmentPlannerError(f'{field}{name}: is not for a {kind} trap')
        sizes[name] = _number(value, f'{field}{name}', *_TRAP_NUMBERS[name])
    missing = [name for name in parts if name not in sizes]
    solved, assumed = None, []
    if missing:
        # Solve for the cavity depth or the front panel, and take usual sizes for the rest.
        order = ('panel_mass_kg_m2', 'depth_mm') if kind == 'membrane' else (
            'perforation_pct', 'depth_mm', 'panel_thickness_mm', 'hole_diameter_mm')
        solved = next(name for name in order if name in missing)
        usual = {'depth_mm': DEFAULT_DEPTH_MM[kind], 'hole_diameter_mm': DEFAULT_HOLE_MM,
                 'panel_thickness_mm': DEFAULT_PANEL_MM}
        assumed = [name for name in missing if name != solved]
        sizes.update({name: usual[name] for name in assumed})
        value = _solve(kind, target, sizes, solved)
        limits, unit = _TRAP_NUMBERS[solved]
        if not limits[0] * (1 - TOLERANCE) <= value <= limits[1] * (1 + TOLERANCE):
            raise TreatmentPlannerError(
                f'{field}{solved}: {target:g} Hz would need {value:.4g}{unit}, outside {limits[0]:g} to '
                f'{limits[1]:g}{unit}; change the other sizes', 'no_solution')
        sizes[solved] = min(max(value, limits[0]), limits[1])
    resonance = _resonance_hz(kind, sizes)
    depth_m = sizes['depth_mm'] / 1000
    # A mass on an air spring, with as much damping as sound radiation (the best case for absorption).
    q = SPEED_OF_SOUND_MPS / (4 * math.pi * resonance * depth_m)
    low, high = (resonance * (math.sqrt(1 + 1 / (4 * q * q)) + sign / (2 * q)) for sign in (-1, 1))
    error_pct = 100 * (resonance / target - 1)

    found = []
    if abs(error_pct) > TUNING_TOLERANCE_PCT * (1 + TOLERANCE):
        found.append(('tuning', f'The trap resonates at {resonance:.1f} Hz, {abs(error_pct):.0f} % '
                                f"{'above' if error_pct > 0 else 'below'} the target of {target:g} Hz.",
                      f"Leave out {' or '.join(parts[:2])} to have it worked out for the target."))
    if depth_m > MAX_DEPTH_WAVELENGTHS * SPEED_OF_SOUND_MPS / resonance:
        found.append(('geometry', f"A cavity of {sizes['depth_mm']:.0f} mm is too deep for the formula at "
                                  f'{resonance:.0f} Hz.', 'Use a shallower cavity with a heavier or less perforated '
                                                          'panel, or a thick porous absorber.'))
    if q > NARROW_Q:
        found.append(('geometry', f'The trap works only over about {resonance / q:.1f} Hz (Q {q:.1f}), so a small '
                                  'error in building it misses the target.', 'Use a deeper cavity for a wider range.'))
    if kind == 'membrane' and sizes['panel_mass_kg_m2'] > HEAVY_PANEL_KG_M2:
        found.append(('geometry', f"The panel is heavy: {sizes['panel_mass_kg_m2']:.1f} kg/m2.",
                      'Fix the trap to studs or masonry, or use a deeper cavity with a lighter panel.'))
    pitch = None
    if kind == 'helmholtz':
        pitch = _tidy(sizes['hole_diameter_mm'] * math.sqrt(math.pi / (4 * sizes['perforation_pct'] / 100)), 2)
    trap = {
        'trap_type': kind, 'target_hz': target, 'resonance_hz': _tidy(resonance, 3),
        'tuning_error_pct': _tidy(error_pct, 3), **{name: _tidy(sizes[name], 4) if name in sizes else None
                                                    for name in _TRAP_NUMBERS},
        'hole_spacing_mm': pitch, 'solved_for': solved, 'assumed': assumed, 'q_factor': _tidy(q, 3),
        'bandwidth_hz': _tidy(resonance / q, 3), 'effective_range_hz': [_tidy(low, 3), _tidy(high, 3)]}
    return trap, found


def _troubles(found, name):
    return [('warn', text, advice) for check, text, advice in found if check == name]


def design_bass_trap(target_hz, trap_type='membrane', depth_mm=None, panel_mass_kg_m2=None, perforation_pct=None,
                     hole_diameter_mm=None, panel_thickness_mm=None):
    """The resonance of a bass trap, or the size that puts it on ``target_hz``.

    ``membrane``: a closed box behind a limp panel, f0 = 60 / sqrt(m d), with m in kg/m2 and the cavity depth d in
    metres. ``helmholtz``: a box behind a perforated panel, f0 = c / (2 pi) sqrt(p / ((t + 1.6 a) d)), with the open
    share p as a fraction, and the panel thickness t, the hole radius a and the cavity depth d in metres. The arguments
    are in mm and percent, and take the hole diameter.

    One missing size is worked out from the target and named in ``solved_for``. If more are missing, usual sizes stand
    in for the rest, named in ``assumed``. With all sizes given, ``tuning_error_pct`` says how far off the trap is.
    ``bandwidth_hz`` is the width at half the peak absorption, estimated for a well damped cavity.
    """
    trap, found = _trap(target_hz, trap_type, {
        'depth_mm': depth_mm, 'panel_mass_kg_m2': panel_mass_kg_m2, 'perforation_pct': perforation_pct,
        'hole_diameter_mm': hole_diameter_mm, 'panel_thickness_mm': panel_thickness_mm})
    findings = _Findings()
    findings.add('tuning', _troubles(found, 'tuning'), f"The trap resonates at {trap['resonance_hz']:.1f} Hz.")
    findings.add('geometry', _troubles(found, 'geometry'), 'The sizes can be built.')
    findings.advise('Fill part of the cavity with mineral wool that does not touch the panel, and seal every joint: a '
                    'leak spoils the tuning.')
    findings.advise('Build one trap first and measure its resonance: panel stiffness and mounting shift it.')
    placement = [
        {'position': 'tri_corner', 'priority': 1,
         'reason': 'Two walls and the ceiling or floor meet: every room mode has its highest pressure here.'},
        {'position': 'wall_ceiling_junction', 'priority': 2,
         'reason': 'High pressure for the modes of the height and of one wall, and out of the way in a garage.'},
        {'position': 'wall_wall_corner', 'priority': 3,
         'reason': 'High pressure for the modes of the length and of the width.'}]
    return _report(findings, trap=trap, placement=placement)


def _trap_band_absorption(trap, band):
    """The mean over one octave band of a resonance curve."""
    f0, q, points = trap['resonance_hz'], trap['q_factor'], 24
    ratios = [band * 2 ** ((index + 0.5) / points - 0.5) / f0 for index in range(points)]
    mean = math.fsum(1 / (1 + (q * (ratio - 1 / ratio)) ** 2) for ratio in ratios) / points
    return max(TRAP_PEAK_ABSORPTION * mean, TRAP_FLOOR_ABSORPTION)


# ---- the room ------------------------------------------------------------------------------------
_CLEARANCES = {'blocks_egress': 'an exit', 'blocks_ventilation': 'a vent or an air intake',
               'blocks_electrical': 'an electrical panel or an outlet'}
_COMMON_FIELDS = ('name', 'count', 'area_m2', 'width_m', 'height_m', 'placement', 'fire_rated', *_CLEARANCES,
                  'near_heat_source')
PANEL_FIELDS = ('preset', 'flow_resistivity_pa_s_m2', 'thickness_mm', 'air_gap_mm', *_COMMON_FIELDS)
TRAP_FIELDS = ('trap_type', 'target_hz', *_TRAP_NUMBERS, *_COMMON_FIELDS)


def _dimensions(value):
    """(length, width, height) from a list of three numbers or a dict with length_m, width_m and height_m."""
    fields = [f'{name}_m' for name in DIMENSIONS]
    if isinstance(value, dict):
        given = _object(value, 'room_dimensions_m', fields)
        value = [given.get(field) for field in fields]
    elif not isinstance(value, (list, tuple)) or len(value) != 3:
        raise TreatmentPlannerError('room_dimensions_m: must be [length, width, height] or a dict with '
                                    + ', '.join(fields))
    return tuple(_number(item, f'room_dimensions_m.{field}', ROOM_M, ' m') for item, field in zip(value, fields))


def _common(given, field):
    """What panels and traps have in common."""
    area, sides = given.get('area_m2'), [given.get('width_m'), given.get('height_m')]
    if area is not None and sides == [None, None]:
        area = _number(area, f'{field}.area_m2', AREA_M2, ' m2')
    elif area is None and None not in sides:
        area = math.prod(_number(side, f'{field}.{name}', SIDE_M, ' m')
                         for side, name in zip(sides, ('width_m', 'height_m')))
    else:
        raise TreatmentPlannerError(f'{field}: needs either area_m2 or both width_m and height_m')
    count = _count(given.get('count', 1), f'{field}.count')
    return {'name': _name(given['name'], f'{field}.name') if 'name' in given else None, 'count': count,
            'placement': _choice(given.get('placement', 'wall'), f'{field}.placement', PLACEMENTS),
            'total_area_m2': area * count,
            **{name: _flag(given[name], f'{field}.{name}') if name in given else None
               for name in ('fire_rated', *_CLEARANCES, 'near_heat_source')}}


def _panel(value, field, findings_list):
    given = _object(value, field, PANEL_FIELDS)
    if 'thickness_mm' not in given:
        raise TreatmentPlannerError(f'{field}.thickness_mm: is missing')
    preset, resistivity = _material(given.get('preset'), given.get('flow_resistivity_pa_s_m2'), f'{field}.')
    thickness, gap = _layer(given['thickness_mm'], given.get('air_gap_mm', 0.0), f'{field}.')
    common = _common(given, field)
    if common['fire_rated'] is None and preset is not None:
        common['fire_rated'] = MATERIAL_PRESETS[preset]['fire_rated']
    findings_list += _thickness_trouble(preset, thickness, field)
    absorption = [_random_absorption(float(band), resistivity, thickness / 1000, gap / 1000)
                  for band in OCTAVE_BANDS_HZ]
    low, high = (absorption[OCTAVE_BANDS_HZ.index(band)] for band in (250, 2000))
    return {**common, 'preset': preset, 'flow_resistivity_pa_s_m2': resistivity, 'thickness_mm': thickness,
            'air_gap_mm': gap, 'depth_mm': thickness + gap,
            'quarter_wave_hz': _tidy(_quarter_wave_hz(thickness + gap), 2),
            'treble_only': low < TREBLE_ONLY[0] and high > TREBLE_ONLY[1] * low, 'absorption': absorption}


def _bass_trap(value, field, target_mode, findings_list):
    given = _object(value, field, TRAP_FIELDS)
    target = given.get('target_hz', target_mode)
    if target is None:
        raise TreatmentPlannerError(f'{field}.target_hz: is missing')
    trap, found = _trap(target, given.get('trap_type', 'membrane'), {name: given.get(name) for name in _TRAP_NUMBERS},
                        f'{field}.')
    findings_list += [('warn', f'{field}: {text}', advice) for _, text, advice in found]
    return {**_common(given, field), **trap, 'absorption': [_trap_band_absorption(trap, float(band))
                                                            for band in OCTAVE_BANDS_HZ]}


def _clamp_mean(value):
    return min(max(value, MEAN_ABSORPTION[0]), MEAN_ABSORPTION[1])


def _reverberation(room, preset, baseline, items):
    """(rows per octave band with exact values, the Eyring mean absorption per band after the treatment)."""
    length, width, height = room
    volume, base, walls = length * width * height, length * width, 2 * (length + width) * height
    area = 2 * base + walls
    floor, wall, ceiling = SURFACE_PRESETS[preset]
    bands = range(len(OCTAVE_BANDS_HZ))
    means = [(base * (floor[i] + ceiling[i]) + walls * wall[i]) / area for i in bands]
    air = [4 * AIR_PER_M[i] * volume for i in bands]

    def sabine(index, mean):
        return SABINE * volume / (area * mean + air[index])

    def eyring(index, mean):
        return SABINE * volume / (-area * math.log1p(-mean) + air[index])

    starts = [(mean, mean) for mean in means]               # (for Sabine, for Eyring)
    if baseline is not None:
        # The preset gives the shape over the bands and the measured value how much of it there is.
        scale = _mid([eyring(i, means[i]) for i in bands]) / baseline
        starts = []
        for i in bands:
            exposure = (SABINE * volume * scale / eyring(i, means[i]) - air[i]) / area
            starts.append((_clamp_mean(exposure), _clamp_mean(-math.expm1(-exposure))))
        if _mid([start[0] for start in starts]) >= MEAN_ABSORPTION[1]:
            raise TreatmentPlannerError('baseline_rt60_s: is too short for a room of this size')
    rows, treated_means = [], []
    for i, band in enumerate(OCTAVE_BANDS_HZ):
        # What a panel covers no longer absorbs. The walls and the ceiling of a preset are alike.
        after = [_clamp_mean(start + math.fsum(
            item['total_area_m2'] * (item['absorption'][i] - min(wall[i] * start / means[i], 1.0))
            for item in items) / area) for start in starts[i]]
        treated_means.append(after[1])
        rows.append({'center_hz': band, 'baseline_sabine_s': sabine(i, starts[i][0]),
                     'baseline_eyring_s': eyring(i, starts[i][1]), 'treated_sabine_s': sabine(i, after[0]),
                     'treated_eyring_s': eyring(i, after[1]),
                     'treatment_absorption_m2': math.fsum(item['total_area_m2'] * item['absorption'][i]
                                                          for item in items)})
    return rows, treated_means


def _mean_of(values, bands):
    return math.fsum(values[OCTAVE_BANDS_HZ.index(band)] for band in bands) / len(bands)


def _mid(values):
    return _mean_of(values, (500, 1000))


def _bass_ratio(values):
    return _mean_of(values, (125, 250)) / _mean_of(values, (500, 1000, 2000))


def _check_clearance(items, findings):
    found, unknown = [], []
    for label, item in items:
        found += [('fail', f'{label}: blocks {what}.', 'Move or leave out whatever covers an exit, a vent or an '
                                                      'electrical panel; the clearance has to stay free.')
                  for name, what in _CLEARANCES.items() if item[name]]
        if any(item[name] is None for name in _CLEARANCES):
            unknown.append(label)
    if found or not unknown:
        findings.add('clearance', found, 'The plan states that nothing blocks an exit, a vent or electrical equipment.'
                     if items else 'There is nothing that could block anything.')
    else:
        findings.skip('clearance', f"Not stated for {', '.join(unknown)}: {', '.join(_CLEARANCES)}.")
    return unknown


def _check_fire(items, findings):
    found = []
    certificate = 'Use only material with a fire certificate for walls and ceilings, and keep the certificate.'
    for label, item in items:
        if item['fire_rated'] is False:
            found.append(('warn', f'{label}: the material is not fire-rated.', certificate))
        elif item['fire_rated'] is None:
            found.append(('warn', f'{label}: the fire rating is not known.', certificate))
        if item['fire_rated'] is not True and item['near_heat_source'] is None:
            found.append(('warn', f'{label}: it is not stated whether this material without a known fire rating is '
                                  'near a heat source.',
                          'State near_heat_source for every material without a fire rating: near heat it is not safe.'))
        if item['near_heat_source']:
            found.append(('warn' if item['fire_rated'] else 'fail',
                          f'{label}: is near a heat source'
                          + ('.' if item['fire_rated'] else ' and has no known fire rating.'),
                          'Keep the clearance that the maker of the heater, the flue or the lamp demands.'))
    findings.add('fire_safety', found, 'Every material has a fire rating.' if items else 'There is no material to '
                                                                                         'check.')


def _check_coverage(items, room, coverage, findings):
    found = []
    if coverage > 100 * (1 + TOLERANCE):
        found.append(('fail', f'The treatment covers {coverage:.0f} % of the walls and the ceiling: it does not fit.',
                      'Correct the areas and the counts.'))
    elif coverage > HIGH_COVERAGE_PCT * (1 + TOLERANCE):
        found.append(('warn', f'The treatment covers {coverage:.0f} % of the walls and the ceiling, which leaves '
                              'little room for doors, tools and light.', 'Start with less and measure.'))
    limit = MAX_DEPTH_SHARE * min(room) * 1000
    found += [('fail', f"{label}: is {item['depth_mm']:.0f} mm deep, more than half of the smallest room dimension.",
               'Use a shallower absorber.') for label, item in items if item['depth_mm'] > limit]
    findings.add('coverage', found, f'The treatment covers {coverage:.1f} % of the walls and the ceiling.')


def _check_sound(panels, traps, after, findings):
    dry = [f'{band} Hz' for band, value in zip(OCTAVE_BANDS_HZ, after) if value < OVER_DAMPED_S * (1 - TOLERANCE)]
    findings.add('over_damping', [(
        'warn', f"The room gets over-damped: the RT60 falls below {OVER_DAMPED_S:.2f} s at {', '.join(dry)}.",
        'Use fewer absorbers, or replace some with diffusers.')] if dry else [],
        f'The RT60 stays at or above {OVER_DAMPED_S:.2f} s.')
    found, ratio = [], _bass_ratio(after)
    advice = 'Put thicker panels with an air gap, or bass traps, into the corners before adding more thin panels.'
    if panels and not traps and all(panel['treble_only'] for panel in panels):
        found.append(('warn', 'All panels are too thin for bass: they absorb only treble, which leaves the room dull '
                              'and boomy.', advice))
    if ratio > MAX_BASS_RATIO * (1 + TOLERANCE):
        found.append(('warn', f'The bass (125 and 250 Hz) lasts {ratio:.1f} times as long as the mid and high '
                              'frequencies: the room sounds boomy.', advice))
    findings.add('tonal_balance', found, 'Bass, mid and high frequencies die away about equally fast.')


def _check_target(target, after, means, room, findings):
    """The ``target`` part of a report."""
    if target is None:
        findings.skip('target_rt60', 'No target RT60 was given.')
        return {'rt60_s': None, 'met': None, 'needed_extra_absorption_m2': None}
    length, width, height = room
    volume, area = length * width * height, 2 * (length * width + length * height + width * height)
    needed = []
    for band in (500, 1000):
        i = OCTAVE_BANDS_HZ.index(band)
        exposure = SABINE * volume / target / area - 4 * AIR_PER_M[i] * volume / area
        needed.append((_clamp_mean(-math.expm1(-exposure)) - means[i]) * area)
    extra, value = max(math.fsum(needed) / 2, 0.0), _mid(after)
    found = []
    if value > target * (1 + RT60_TOLERANCE) * (1 + TOLERANCE):
        found.append(('warn', f'The RT60 at 500 and 1000 Hz is {value:.2f} s, above the target of {target:g} s.',
                      f'Add about {extra:.1f} m2 of absorption (area times its absorption coefficient).'))
    elif value < target * (1 - RT60_TOLERANCE) * (1 - TOLERANCE):
        found.append(('warn', f'The RT60 at 500 and 1000 Hz is {value:.2f} s, below the target of {target:g} s.',
                      'Use fewer absorbers.'))
    findings.add('target_rt60', found, f'The RT60 at 500 and 1000 Hz is {value:.2f} s, near the target of {target:g} '
                                       's.')
    return {'rt60_s': target, 'met': not found, 'needed_extra_absorption_m2': _tidy(extra, 3)}


def _check_mode(mode, panels, traps, findings):
    if mode is None:
        findings.skip('target_mode', 'No room mode was given.')
        return
    ranges = [trap['effective_range_hz'] for trap in traps]
    deep = any(panel['quarter_wave_hz'] <= mode for panel in panels)
    hit = deep or any(low <= mode <= high for low, high in ranges)
    findings.add('target_mode', [] if hit else [(
        'warn', f'Nothing in the plan absorbs the room mode at {mode:g} Hz.',
        f'Add a bass trap tuned to {mode:g} Hz where that mode has its highest pressure.')],
        f'The plan absorbs the room mode at {mode:g} Hz.')


def plan_room_treatment(room_dimensions_m, baseline_rt60_s=None, target_rt60_s=None, surface_preset=DEFAULT_SURFACE,
                        panels=None, bass_traps=None, target_mode_hz=None):
    """The RT60 of a room before and after a treatment, per octave band, and what speaks against it.

    ``room_dimensions_m`` is ``[length, width, height]`` or a dict with ``length_m``, ``width_m`` and ``height_m``.
    ``baseline_rt60_s`` is a measured RT60 at 500 and 1000 Hz; without it, the typical surfaces of ``surface_preset``
    decide, which also give the shape over the bands.

    A panel has ``thickness_mm``, either ``preset`` or ``flow_resistivity_pa_s_m2``, and either ``area_m2`` or
    ``width_m`` with ``height_m``, for one piece. A bass trap has the arguments of ``design_bass_trap``, with
    ``target_mode_hz`` as the default target, and an area too. Both can have ``name``, ``count``, ``placement`` (wall,
    ceiling or corner), ``fire_rated``, ``blocks_egress``, ``blocks_ventilation``, ``blocks_electrical`` and
    ``near_heat_source``. What is not stated about clearance is never passed, and
    neither is a material without a fire rating if ``near_heat_source`` is not stated.

    Judged are the Eyring values; those of Sabine are too long in a room that absorbs much. A trap counts with 0.7
    times its ideal absorption. A plan that is unsafe has the verdict ``fail``; it is a result, not an error.
    ``inputs`` repeats the arguments.
    """
    room = _dimensions(room_dimensions_m)
    baseline = _optional(baseline_rt60_s, 'baseline_rt60_s', BASELINE_RT60_S, ' s')
    target = _optional(target_rt60_s, 'target_rt60_s', TARGET_RT60_S, ' s')
    mode = _optional(target_mode_hz, 'target_mode_hz', TRAP_HZ, ' Hz')
    _choice(surface_preset, 'surface_preset', SURFACE_PRESETS)
    panels, bass_traps = _entries(panels, 'panels'), _entries(bass_traps, 'bass_traps')
    trouble = []
    panel_items = [_panel(value, f'panels[{index}]', trouble) for index, value in enumerate(panels)]
    trap_items = [_bass_trap(value, f'bass_traps[{index}]', mode, trouble) for index, value in enumerate(bass_traps)]
    items = [*((f'panels[{index}]', item) for index, item in enumerate(panel_items)),
             *((f'bass_traps[{index}]', item) for index, item in enumerate(trap_items))]

    length, width, height = room
    treatable = length * width + 2 * (length + width) * height
    covered = math.fsum(item['total_area_m2'] for _, item in items)
    coverage = 100 * covered / treatable
    rows, means = _reverberation(room, surface_preset, baseline, [item for _, item in items])
    before, after = ([row[f'{when}_eyring_s'] for row in rows] for when in ('baseline', 'treated'))

    findings = _Findings()
    _check_clearance(items, findings)
    _check_fire(items, findings)
    _check_coverage(items, room, coverage, findings)
    findings.add('construction', trouble, 'The thickness of the panels and the sizes of the traps are usual.' if items
                 else 'There is nothing to build.')
    _check_sound(panel_items, trap_items, after, findings)
    goal = _check_target(target, after, means, room, findings)
    _check_mode(mode, panel_items, trap_items, findings)
    for name in sorted({panel['preset'] for panel in panel_items if panel['preset']}):
        findings.advise(f"{name}: {MATERIAL_PRESETS[name]['moisture_note']}")
    if any(item['placement'] == 'ceiling' for _, item in items):
        findings.advise('Fix everything overhead with screws or wires into the structure, never with glue alone.')

    def view(item):
        return {**item, 'total_area_m2': _tidy(item['total_area_m2'], 4),
                'absorption': [{'center_hz': band, 'alpha': _tidy(value, 4)}
                               for band, value in zip(OCTAVE_BANDS_HZ, item['absorption'])]}

    inputs = {'room_dimensions_m': {f'{name}_m': value for name, value in zip(DIMENSIONS, room)},
              'baseline_rt60_s': baseline, 'target_rt60_s': target, 'surface_preset': surface_preset,
              'panels': [dict(panel) for panel in panels], 'bass_traps': [dict(trap) for trap in bass_traps],
              'target_mode_hz': mode}
    return _report(
        findings, inputs=inputs,
        room={'volume_m3': _tidy(length * width * height, 4), 'surface_area_m2': _tidy(treatable + length * width, 4),
              'wall_ceiling_area_m2': _tidy(treatable, 4)},
        rt60={'baseline_source': 'surface_preset' if baseline is None else 'given',
              'bands': [{key: value if key == 'center_hz' else _tidy(value, 4) for key, value in row.items()}
                        for row in rows],
              'baseline_mid_s': _tidy(_mid(before), 4), 'treated_mid_s': _tidy(_mid(after), 4),
              'baseline_bass_ratio': _tidy(_bass_ratio(before), 4), 'treated_bass_ratio': _tidy(_bass_ratio(after), 4)},
        treatment={'total_area_m2': _tidy(covered, 4), 'coverage_pct': _tidy(coverage, 3),
                   'panels': [view(item) for item in panel_items], 'bass_traps': [view(item) for item in trap_items]},
        target=goal)


# ---- audit ---------------------------------------------------------------------------------------
PLAN_FIELDS = ('room_dimensions_m', 'baseline_rt60_s', 'target_rt60_s', 'surface_preset', 'panels', 'bass_traps',
               'target_mode_hz')
CHECKS = ('structure', 'clearance', 'fire_safety', 'coverage', 'construction', 'over_damping', 'tonal_balance',
          'target_rt60', 'target_mode')
_MARKS = ('schema_version', 'applied')
RESULT_PARTS = ('room', 'rt60', 'treatment', 'target')
REPORT_FIELDS = (*_MARKS, 'ok', 'verdict', 'inputs', *RESULT_PARTS, 'checks', 'violations', 'warnings',
                 'recommendations')


def _audit(plan):
    """The findings about a plan. TreatmentPlannerError if it cannot be evaluated."""
    if not isinstance(plan, dict) or not plan:
        raise TreatmentPlannerError('the plan: must be a dict with room_dimensions_m, and panels or bass_traps')
    is_report = 'inputs' in plan
    _object(plan, 'the plan', REPORT_FIELDS if is_report else (*_MARKS, *PLAN_FIELDS))
    if plan.get('applied', False) is not False:
        raise TreatmentPlannerError('applied: must be false; a plan is only a proposal')
    version = plan.get('schema_version', SCHEMA_VERSION)
    if type(version) is not int or version != SCHEMA_VERSION:
        raise TreatmentPlannerError(f'schema_version: must be {SCHEMA_VERSION}')
    given = _object(plan['inputs'] if is_report else {key: plan[key] for key in PLAN_FIELDS if key in plan},
                    'inputs', PLAN_FIELDS)
    if 'room_dimensions_m' not in given:
        raise TreatmentPlannerError('room_dimensions_m: is missing')
    report = plan_room_treatment(**given)
    treatment = report['treatment']
    if not treatment['panels'] and not treatment['bass_traps']:
        raise TreatmentPlannerError('the plan: has neither panels nor bass_traps')
    for name in RESULT_PARTS if is_report else ():
        if name in plan and plan[name] != report[name]:
            raise TreatmentPlannerError(f'{name}: does not match what the inputs of the plan give')

    findings, found = _Findings(), []
    entries = (*treatment['panels'], *treatment['bass_traps'])
    if any(item[name] is None for item in entries for name in _CLEARANCES):
        found.append(('warn', 'The plan does not state for everything whether it blocks an exit, a vent or electrical '
                              'equipment.', f"Look at the place and state {', '.join(_CLEARANCES)} for every entry."))
    if any(item['near_heat_source'] is None for item in entries):
        found.append(('warn', 'The plan does not state for everything whether it is near a heat source.',
                      'Look at the place and state near_heat_source for every entry.'))
    if 'baseline_rt60_s' not in given and 'surface_preset' not in given:
        found.append(('warn', 'Neither the surfaces nor a measured RT60 are stated; bare concrete was assumed.',
                      'Measure the RT60 of the room or state its surfaces.'))
    findings.add('structure', found, 'The plan is complete.')
    for name, items in findings.lists().items():
        items += [item for item in report[name] if item not in items]
    return findings


def audit_treatment_plan(plan):
    """Check a proposed treatment: ``{'ok', 'verdict', 'checks', 'violations', 'warnings', 'recommendations'}``.

    The plan is a dict with the arguments of ``plan_room_treatment``, or a result of it. Everything is worked out
    again; a verdict in the plan does not count, and a result that differs from its own inputs fails. This never raises:
    what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    try:
        findings = _audit(plan)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, TreatmentPlannerError)
                  else f'the plan could not be read completely ({type(error).__name__})')
        findings = _Findings()
        findings.add('structure', [('fail', reason, 'Correct the plan and audit it again before building anything.')],
                     '')
        for name in CHECKS[1:]:
            findings.skip(name, 'The plan could not be evaluated.')
    return _report(findings)


# ---- command line --------------------------------------------------------------------------------
_POROUS_OPTIONS = {'thickness_mm': 'thickness_mm', 'flow_resistivity_pa_s_m2': 'flow_resistivity', 'preset': 'preset',
                  'air_gap_mm': 'air_gap_mm', 'frequencies_hz': 'frequency_hz'}
_TRAP_OPTIONS = {name: name for name in ('target_hz', 'trap_type', *_TRAP_NUMBERS)}
_PLAN_OPTIONS = {'room_dimensions_m': 'room', 'baseline_rt60_s': 'baseline_rt60', 'target_rt60_s': 'target_rt60',
                 'surface_preset': 'surface', 'target_mode_hz': 'target_mode_hz'}


def _read(text, option):
    """The JSON value of an option: the text itself if it starts like an object or a list, otherwise a file."""
    if text.lstrip().startswith(('{', '[')):
        try:
            return json.loads(text)
        except (ValueError, RecursionError):
            raise TreatmentPlannerError(f'{option}: not valid JSON', 'invalid_json') from None
    try:
        return read_json_file(text, option, MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise TreatmentPlannerError(str(error), error.code) from None


def _given(names, args):
    return {field: getattr(args, name) for field, name in names.items() if getattr(args, name) is not None}


def _require(options, field, option):
    if field not in options:
        raise TreatmentPlannerError(f'{option}: is required', 'missing_parameter')


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio treatment`` action, or TreatmentPlannerError."""
    if action == 'audit':
        return audit_treatment_plan(_read(args.plan_json, '--plan-json'))
    if action == 'porous':
        if args.list_presets:
            return {'ok': True, 'applied': False, 'presets': material_presets()}
        options = _given(_POROUS_OPTIONS, args)
        _require(options, 'thickness_mm', '--thickness-mm')
        return calculate_porous_absorption(**options)
    if action == 'trap':
        return design_bass_trap(**_given(_TRAP_OPTIONS, args))
    options = {}
    if args.plan_json is not None:
        options = _object(_read(args.plan_json, '--plan-json'), '--plan-json', PLAN_FIELDS)
    options.update(_given(_PLAN_OPTIONS, args))
    for field, name in (('panels', 'panels_json'), ('bass_traps', 'traps_json')):
        text = getattr(args, name)
        if text is not None:
            options[field] = _read(text, f"--{name.replace('_', '-')}")
    _require(options, 'room_dimensions_m', '--room')
    return plan_room_treatment(**options)


def _format_porous(report):
    given = report['inputs']
    yield (f"Porous absorber: {given['preset'] or 'custom material'}, {given['thickness_mm']:g} mm, air gap "
           f"{given['air_gap_mm']:g} mm, {given['flow_resistivity_pa_s_m2']:g} Pa s/m2")
    yield f"  NRC {report['nrc']:.2f} (estimate), works best from {report['quarter_wave_hz']:.0f} Hz up"
    yield '       Hz  straight  from everywhere'
    yield from (f"  {row['frequency_hz']:>7g}  {row['alpha_normal']:>8.2f}  {row['alpha_random']:>15.2f}"
                for row in report['octave_bands'])


def _format_trap(report):
    trap = report['trap']
    low, high = trap['effective_range_hz']
    yield f"Bass trap, {trap['trap_type']}, for {trap['target_hz']:g} Hz"
    yield (f"  Resonance         {trap['resonance_hz']:.1f} Hz, works from about {low:.0f} to {high:.0f} Hz "
           f"(Q {trap['q_factor']:.1f})")
    for name, label, unit in (('depth_mm', 'Cavity depth', 'mm'), ('panel_mass_kg_m2', 'Panel mass', 'kg/m2'),
                              ('perforation_pct', 'Open area', '%'), ('hole_diameter_mm', 'Hole diameter', 'mm'),
                              ('hole_spacing_mm', 'Hole spacing', 'mm'),
                              ('panel_thickness_mm', 'Panel thickness', 'mm')):
        if trap[name] is not None:
            note = ' (worked out)' if name == trap['solved_for'] else ' (assumed)' if name in trap['assumed'] else ''
            yield f'  {label:<17} {trap[name]:.4g} {unit}{note}'
    yield 'Placement:'
    yield from (f"  {place['priority']}. {place['position']}: {place['reason']}" for place in report['placement'])


def _format_plan(report):
    room, rt60, treatment, goal = report['room'], report['rt60'], report['treatment'], report['target']
    yield (f"Room of {room['volume_m3']:.1f} m3: {treatment['total_area_m2']:.1f} m2 of treatment covers "
           f"{treatment['coverage_pct']:.1f} % of the walls and the ceiling")
    yield '       Hz  Sabine before  after  Eyring before  after  (RT60 in s)'
    yield from (f"  {row['center_hz']:>7}  {row['baseline_sabine_s']:>13.2f}  {row['treated_sabine_s']:>5.2f}  "
                f"{row['baseline_eyring_s']:>13.2f}  {row['treated_eyring_s']:>5.2f}" for row in rt60['bands'])
    yield (f"  500 and 1000 Hz: {rt60['baseline_mid_s']:.2f} s before, {rt60['treated_mid_s']:.2f} s after"
           + ('' if goal['rt60_s'] is None else f", target {goal['rt60_s']:g} s"))


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if 'presets' in report:
        return '\n'.join(
            f"{name:<22} {preset['description']}, {preset['flow_resistivity_pa_s_m2']} Pa s/m2, "
            f"{preset['recommended_thickness_mm'][0]} to {preset['recommended_thickness_mm'][1]} mm"
            + ('' if preset['fire_rated'] else ', NOT fire-rated') for name, preset in report['presets'].items())
    lines = [] if action == 'audit' else [
        *{'porous': _format_porous, 'trap': _format_trap, 'plan': _format_plan}[action](report)]
    lines.append(f"Verdict: {report['verdict'].upper()}")
    if action in ('plan', 'audit'):
        lines += [f"  {check['status']:<8} {check['name']}" + (
            f": {check['message']}" if check['status'] in ('pass', 'skipped') else '') for check in report['checks']]
    lines += [f'Violation: {text}' for text in report['violations']]
    lines += [f'Warning: {text}' for text in report['warnings']]
    if report['recommendations']:
        lines += ['Recommended:', *(f'  - {text}' for text in report['recommendations'])]
    return '\n'.join([*lines, SAFETY_RULE])
