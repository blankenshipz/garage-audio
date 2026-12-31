"""How much garage or workshop sound reaches the neighbours, and what would lower it (stdlib only).

``evaluate_barrier`` finds the transmission loss (TL) and the weak link of a facade, ``evaluate_neighbor_spill`` the
level at a distance outside, ``solve_indoor_ceiling`` the loudest indoor level that keeps a limit, and
``plan_isolation_upgrades`` ranks improvements. ``audit_isolation_plan`` computes a finished plan again and refuses
whatever it cannot confirm.

A barrier is everything that radiates towards the neighbour. It is given in one of these forms:

* a name from ``BARRIER_PRESETS``, which then has the ``default_area_m2`` of that preset;
* one segment, ``{'assembly': name, 'area_m2': 10.4}`` or ``{'custom_density_kg_m2': 12.0, 'area_m2': 10.4}``, with an
  optional ``'label'``;
* a list of segments;
* ``{'segments': [...]}``, optionally with air gaps: either ``'air_gap_area_m2'``, or ``'gap_length_m'`` together with
  ``'gap_height_mm'``. Only this form can have gaps. Their area adds to that of the segments; 0 means no gap.

The model, per octave band f, with levels in dB SPL, areas in m2 and the distance r in m:

* composite: ``TL(f) = -10*log10(sum(A_i * 10^(-TL_i(f)/10)) / sum(A_i))``, where an air gap has TL = 0 dB;
* custom segment, the field-incidence mass law: ``TL(f) = 20*log10(m*f) - 47``, kept within 0 to 70 dB;
* outside, after ISO 12354-4: ``L_out(f) = L_in(f) - TL(f) - 6 + 10*log10(S) - 20*log10(r) - 8 - fence - air``. The -6 dB
  is the step from a diffuse indoor field to the facade. The -8 dB is ``10*log10(1/(2*pi))``: a facade standing on the
  ground radiates into a half space. (-11 dB is the full sphere and would understate the level by 3 dB.)
* ``L_out(f)`` never exceeds ``L_in(f)``, which matters only for a large opening close by.

Everything after the indoor level is a constant per band, so a change of the indoor level moves the outdoor level by
exactly as much. The ceiling solver rests on that.

These are estimates from typical laboratory values for comparing options. They are not a measurement and not legal
advice: flanking paths, reflections and the background noise are not in the model. Advice only: nothing here plays
sound, opens a file or a device or applies a setting, and every result has ``applied: False`` and
``live_sound_changed: False``.
"""
import math
from dataclasses import dataclass, replace

SCHEMA_VERSION = 1
OCTAVE_BANDS_HZ = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0)
BAND_KEYS = tuple(f'{band:g}' for band in OCTAVE_BANDS_HZ)  # names of the bands in every result
INDEX_63_HZ = OCTAVE_BANDS_HZ.index(63.0)

AREA_M2, DENSITY_KG_M2 = (0.01, 5000.0), (0.1, 2000.0)
GAP_AREA_M2, GAP_LENGTH_M, GAP_HEIGHT_MM = (0.0, 100.0), (0.0, 200.0), (0.0, 500.0)
DISTANCE_M, INDOOR_SPL_DB, LIMIT_DB = (1.0, 500.0), (30.0, 140.0), (20.0, 120.0)
FENCE_DB, WARN_MARGIN_DB = (0.0, 10.0), (0.0, 20.0)
MAX_SEGMENTS, MAX_TEXT = 50, 80
DEFAULT_DISTANCE_M, DEFAULT_SPECTRUM = 15.0, 'music_balanced'

TL_LIMITS_DB, MASS_LAW_CONSTANT_DB = (0.0, 70.0), 47.0
DIFFUSE_FIELD_DB, HALF_SPACE_DB = 6.0, 8.0
COMPLIANCE_WARN_DB = 3.0                    # nearer than this to a limit is a warning
LOUD_DBA = 85.0
CEILING_STEP_DB = 0.5
TOLERANCE_DB = 1e-9                         # rounding of floating point only

# Diffraction: a wave much longer than the fence is high passes over it.
FENCE_SHARE = (0.0, 0.0, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0)
# dB per km near 70 % humidity, from ISO 9613-1: the lower of the values for 10 and 20 degrees C, so never flattering.
AIR_DB_PER_KM = (0.0, 0.0, 0.0, 0.0, 0.0, 3.7, 9.0, 22.9)
# The reference contour of ISO 717-1 and ASTM E413 relative to 500 Hz, at the octave bands from 125 Hz.
STC_CONTOUR_DB = (-16.0, -7.0, 0.0, 3.0, 4.0, 4.0)
STC_MAX_SUM_DB, STC_MAX_SINGLE_DB = 12.0, 8.0  # 32 dB over 16 third-octaves is 12 dB over 6 octaves

# Unweighted octave-band levels relative to the loudest band. Only the shape matters.
SOURCE_SPECTRA = {
    'music_sub_heavy': {
        'description': 'electronic or hip-hop with a subwoofer turned up',
        'levels_db': (-2.0, 0.0, -4.0, -10.0, -13.0, -15.0, -18.0, -23.0)},
    'music_balanced': {
        'description': 'mixed music on full-range speakers',
        'levels_db': (-8.0, -1.0, 0.0, -3.0, -5.0, -7.0, -10.0, -14.0)},
    'rock_live': {
        'description': 'a band with drums, bass and guitar amplifiers',
        'levels_db': (-12.0, -2.0, 0.0, -1.0, -2.0, -3.0, -6.0, -10.0)},
    'voice_workshop': {
        'description': 'speech, radio and light hand-tool work, with little bass',
        'levels_db': (-30.0, -24.0, -13.0, -4.0, 0.0, -2.0, -6.0, -11.0)},
    'pink_noise': {
        'description': 'pink noise: equal energy in every octave',
        'levels_db': (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)},
}

# Typical laboratory values, rounded. A real installation, a door above all, is often several dB worse.
BARRIER_PRESETS = {
    'garage_door_uninsulated_steel': {
        'description': 'single-skin sectional steel garage door, closed, without counting its perimeter gap',
        'tl_db': (5.0, 7.0, 11.0, 14.0, 17.0, 20.0, 22.0, 24.0), 'stc': 20, 'surface_density_kg_m2': 5.4,
        'default_area_m2': 10.4},
    'garage_door_insulated_steel': {
        'description': 'double-skin steel garage door with a foam core, closed, without counting its perimeter gap',
        'tl_db': (7.0, 10.0, 14.0, 17.0, 20.0, 24.0, 28.0, 32.0), 'stc': 24, 'surface_density_kg_m2': 11.0,
        'default_area_m2': 10.4},
    'drywall_single_wood_stud': {
        'description': 'wood studs with fiberglass and one layer of 12.7 mm drywall on each side',
        'tl_db': (10.0, 13.0, 15.0, 26.0, 35.0, 41.0, 43.0, 44.0), 'stc': 35, 'surface_density_kg_m2': 21.0,
        'default_area_m2': 15.0},
    'drywall_double_rc_green_glue': {
        'description': 'wood studs with fiberglass, resilient channel and double drywall with a damping compound',
        'tl_db': (16.0, 22.0, 34.0, 45.0, 53.0, 58.0, 60.0, 62.0), 'stc': 54, 'surface_density_kg_m2': 46.0,
        'default_area_m2': 15.0},
    'cmu_concrete_block_8in': {
        'description': 'painted 200 mm hollow concrete block',
        'tl_db': (29.0, 32.0, 35.0, 40.0, 46.0, 52.0, 57.0, 60.0), 'stc': 50, 'surface_density_kg_m2': 190.0,
        'default_area_m2': 15.0},
    'poured_concrete_8in': {
        'description': '200 mm poured solid concrete',
        'tl_db': (35.0, 39.0, 43.0, 49.0, 55.0, 62.0, 67.0, 70.0), 'stc': 58, 'surface_density_kg_m2': 470.0,
        'default_area_m2': 15.0},
    'door_hollow_core': {
        'description': 'hollow-core interior door with ordinary clearances',
        'tl_db': (6.0, 9.0, 12.0, 15.0, 18.0, 19.0, 21.0, 24.0), 'stc': 20, 'surface_density_kg_m2': 7.0,
        'default_area_m2': 1.9},
    'door_solid_core_gasketed': {
        'description': 'solid-core door with perimeter gaskets and a drop seal',
        'tl_db': (13.0, 17.0, 22.0, 26.0, 29.0, 32.0, 35.0, 38.0), 'stc': 32, 'surface_density_kg_m2': 25.0,
        'default_area_m2': 1.9},
    'window_single_pane': {
        'description': 'closed single 3 mm glass pane',
        'tl_db': (10.0, 13.0, 17.0, 21.0, 25.0, 29.0, 31.0, 27.0), 'stc': 27, 'surface_density_kg_m2': 7.5,
        'default_area_m2': 1.2},
    'window_double_pane': {
        'description': 'closed double glazing, 3 mm panes with a 12 mm air space (it resonates near 250 Hz)',
        'tl_db': (12.0, 16.0, 20.0, 21.0, 29.0, 36.0, 39.0, 36.0), 'stc': 31, 'surface_density_kg_m2': 15.0,
        'default_area_m2': 1.2},
}

GARAGE_DOORS = ('garage_door_uninsulated_steel', 'garage_door_insulated_steel')
# A limp vinyl curtain of 4.9 kg/m2 (1 lb/ft2) close to a door. See _with_mlv.
MLV_DENSITY_KG_M2, MLV_MAX_GAIN_DB = 4.9, 12.0
MLV_MASS_SHARE = (0.5, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
MLV_TL_SHARE = (0.0, 0.0, 0.0, 0.2, 0.3, 0.3, 0.3, 0.3)
NIGHT_MODE_DB = (-10.0, -6.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

LEVEL_CLAIM_TOLERANCE_DB, CEILING_CLAIM_TOLERANCE_DB = 1.5, 1.0
CLAIM_DB = (-200.0, 200.0)
STATUSES = ('not_evaluated', 'pass', 'warn', 'fail')  # from the best to the worst
PLAN_REQUIRED = ('barrier', 'distance_m', 'spectrum_preset', 'claimed_outdoor_dba', 'claimed_outdoor_dbc')
PLAN_OPTIONAL = ('indoor_spl_dbc', 'indoor_spl_dba', 'fence_attenuation_db', 'limit_dba', 'limit_dbc',
                 'claimed_indoor_ceiling_dbc', 'claimed_indoor_ceiling_dba', 'claimed_foam_isolation_db',
                 'claimed_compliance_status', 'applied', 'live_sound_changed')

ISO_FORMULA = ('L_out(f) = min(L_in(f), L_in(f) - TL(f) - 6 + 10*log10(S) - 20*log10(r) - 8 - fence(f) - air(f)); '
               'ISO 12354-4 facade radiation into a half space')
SAFETY_RULE = 'Advice only: nothing was applied, played or recorded. An estimate, not a measurement or legal advice.'
FOAM_NOTE = ('Acoustic foam and fiberglass panels inside the room absorb echoes and shorten RT60. They do NOT stop '
             'low-frequency bass from passing through walls or garage doors: that takes airtight seals, mass and '
             'decoupling.')
COINCIDENCE_NOTE = ('The mass law ignores the coincidence dip: near its critical frequency a stiff panel can lose 5 to '
                    '15 dB of the estimated TL, and resonances can do the same in the bass.')


class IsolationAdvisorError(ValueError):
    """A refusal with a stable ``code``: invalid_argument."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an IsolationAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- frequency weighting -------------------------------------------------------------------------
def _weightings():
    """The A and C weighting per band, from the formulas of IEC 61672-1, normalized to 0 dB at 1 kHz.

    R_C(f) = 12194^2 f^2 / ((f^2 + 20.6^2) (f^2 + 12194^2))
    R_A(f) = R_C(f) * f^2 / sqrt((f^2 + 107.7^2) (f^2 + 737.9^2))

    The standard's tables hold for the exact band centres 1000 * 10^(3k/10) Hz, so those are used, not 31.5 or 63.
    """
    def response(f):
        square = f * f
        c = 12194.0 ** 2 * square / ((square + 20.6 ** 2) * (square + 12194.0 ** 2))
        a = c * square / math.sqrt((square + 107.7 ** 2) * (square + 737.9 ** 2))
        return 20 * math.log10(a), 20 * math.log10(c)

    a_ref, c_ref = response(1000.0)
    pairs = [response(1000.0 * 10 ** (0.3 * k)) for k in range(-5, 3)]
    return tuple(a - a_ref for a, _ in pairs), tuple(c - c_ref for _, c in pairs)


A_WEIGHTING_DB, C_WEIGHTING_DB = _weightings()


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A float within the limits. A bool, NaN, an infinity or anything that is not a number is refused."""
    low, high = limits
    if type(value) not in (int, float) or not low <= value <= high:  # NaN fails every comparison
        raise IsolationAdvisorError(f'{field}: must be a finite number from {low:g} to {high:g}{unit}')
    return float(value)


def _optional(value, field, limits, unit=''):
    return None if value is None else _number(value, field, limits, unit)


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise IsolationAdvisorError(f'{field}: must be one of {", ".join(allowed)}')
    return value


def _text(value, field):
    if not isinstance(value, str) or not 0 < len(value) <= MAX_TEXT or not value.isprintable():
        raise IsolationAdvisorError(f'{field}: must be printable text of 1 to {MAX_TEXT} characters')
    return value


def _known_keys(value, field, allowed):
    """The refusal does not repeat an unknown name."""
    if not set(value) <= set(allowed):
        raise IsolationAdvisorError(f'{field}: accepts only {", ".join(allowed)}')


@dataclass(frozen=True)
class _Segment:
    label: str
    assembly: str | None   # None: custom, from the mass law
    density_kg_m2: float
    area_m2: float
    tl_db: tuple
    area_assumed: bool = False


@dataclass(frozen=True)
class _Barrier:
    segments: tuple
    gap_area_m2: float = 0.0

    @property
    def area_m2(self):
        return sum(segment.area_m2 for segment in self.segments) + self.gap_area_m2


def _mass_law(density_kg_m2):
    low, high = TL_LIMITS_DB
    return tuple(min(high, max(low, 20 * math.log10(density_kg_m2 * band) - MASS_LAW_CONSTANT_DB))
                 for band in OCTAVE_BANDS_HZ)


def _preset_segment(name, area_m2=None, label=None):
    preset = BARRIER_PRESETS[name]
    return _Segment(label or name, name, preset['surface_density_kg_m2'],
                    preset['default_area_m2'] if area_m2 is None else area_m2, preset['tl_db'], area_m2 is None)


def _segment(value, field):
    if not isinstance(value, dict):
        raise IsolationAdvisorError(f'{field}: must be an object with assembly or custom_density_kg_m2, and area_m2')
    _known_keys(value, field, ('assembly', 'custom_density_kg_m2', 'area_m2', 'label'))
    if ('assembly' in value) == ('custom_density_kg_m2' in value):
        raise IsolationAdvisorError(f'{field}: needs exactly one of assembly and custom_density_kg_m2')
    if 'area_m2' not in value:
        raise IsolationAdvisorError(f'{field}: needs area_m2')
    area = _number(value['area_m2'], f'{field}.area_m2', AREA_M2, ' m2')
    label = None if value.get('label') is None else _text(value['label'], f'{field}.label')
    if 'assembly' in value:
        return _preset_segment(_choice(value['assembly'], f'{field}.assembly', BARRIER_PRESETS), area, label)
    density = _number(value['custom_density_kg_m2'], f'{field}.custom_density_kg_m2', DENSITY_KG_M2, ' kg/m2')
    return _Segment(label or 'custom', None, density, area, _mass_law(density))


def _segments(value, field):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= MAX_SEGMENTS:
        raise IsolationAdvisorError(f'{field}: must be a list of 1 to {MAX_SEGMENTS} segments')
    return tuple(_segment(item, f'{field}[{index}]') for index, item in enumerate(value))


def _gap_area(value):
    by_size = [name for name in ('gap_length_m', 'gap_height_mm') if name in value]
    if 'air_gap_area_m2' in value:
        if by_size:
            raise IsolationAdvisorError('barrier: give either air_gap_area_m2, or gap_length_m and gap_height_mm')
        return _number(value['air_gap_area_m2'], 'barrier.air_gap_area_m2', GAP_AREA_M2, ' m2')
    if not by_size:
        return 0.0
    if len(by_size) != 2:
        raise IsolationAdvisorError('barrier: gap_length_m and gap_height_mm must be given together')
    return (_number(value['gap_length_m'], 'barrier.gap_length_m', GAP_LENGTH_M, ' m')
            * _number(value['gap_height_mm'], 'barrier.gap_height_mm', GAP_HEIGHT_MM, ' mm') / 1000)


def _parse_barrier(value):
    if isinstance(value, str):
        return _Barrier((_preset_segment(_choice(value, 'barrier', BARRIER_PRESETS)),))
    if isinstance(value, (list, tuple)):
        return _Barrier(_segments(value, 'barrier'))
    if not isinstance(value, dict):
        raise IsolationAdvisorError('barrier: must be a preset name, a segment, a list of segments or an object with '
                                    'segments')
    if 'segments' not in value:
        return _Barrier((_segment(value, 'barrier'),))
    _known_keys(value, 'barrier', ('segments', 'air_gap_area_m2', 'gap_length_m', 'gap_height_mm'))
    return _Barrier(_segments(value['segments'], 'barrier.segments'), _gap_area(value))


@dataclass(frozen=True)
class _Scenario:
    """Everything about a spill estimate except the indoor level."""
    barrier: _Barrier
    distance_m: float
    spectrum: str
    shape_db: tuple
    fence_db: float


def _scenario(barrier, distance_m, spectrum_preset, fence_attenuation_db):
    spectrum = _choice(spectrum_preset, 'spectrum_preset', SOURCE_SPECTRA)
    return _Scenario(_parse_barrier(barrier), _number(distance_m, 'distance_m', DISTANCE_M, ' m'), spectrum,
                     SOURCE_SPECTRA[spectrum]['levels_db'],
                     _number(fence_attenuation_db, 'fence_attenuation_db', FENCE_DB, ' dB'))


def _limits(limit_dba, limit_dbc):
    """The given limits by metric."""
    limits = {'dBA': _optional(limit_dba, 'limit_dba', LIMIT_DB, ' dBA'),
              'dBC': _optional(limit_dbc, 'limit_dbc', LIMIT_DB, ' dBC')}
    return {metric: limit for metric, limit in limits.items() if limit is not None}


# ---- acoustics -----------------------------------------------------------------------------------
WEIGHTINGS = {'dBA': A_WEIGHTING_DB, 'dBC': C_WEIGHTING_DB}


def _tidy(value, digits=3):
    return round(value, digits) + 0.0  # no -0.0


def _floor(value, step):
    """Rounded down, so that a ceiling fed back into the spill estimate cannot exceed the limit."""
    return _tidy(math.floor(value / step + 1e-9) * step)


def _by_band(values):
    return {key: _tidy(value) for key, value in zip(BAND_KEYS, values)}


def _energy(level_db):
    return 10 ** (level_db / 10)


def _total(levels, metric):
    return 10 * math.log10(sum(_energy(level + weight) for level, weight in zip(levels, WEIGHTINGS[metric])))


def _controlling_band(levels, metric):
    """The band with the largest share of a weighted level."""
    energies = [_energy(level + weight) for level, weight in zip(levels, WEIGHTINGS[metric])]
    index = energies.index(max(energies))
    return {'band_hz': OCTAVE_BANDS_HZ[index], 'share_percent': _tidy(100 * energies[index] / sum(energies), 1)}


def _parts(barrier):
    """(label, area, TL per band) of each segment, and of the air gaps if there are any."""
    parts = [(segment.label, segment.area_m2, segment.tl_db) for segment in barrier.segments]
    if barrier.gap_area_m2 > 0:
        parts.append(('air gaps', barrier.gap_area_m2, (0.0,) * len(OCTAVE_BANDS_HZ)))
    return parts


def _composite(barrier):
    parts = _parts(barrier)
    area = barrier.area_m2
    return tuple(max(0.0, -10 * math.log10(sum(size * _energy(-tl[band]) for _, size, tl in parts) / area))
                 for band in range(len(OCTAVE_BANDS_HZ)))


def _pink_dba_reduction(tl_db):
    """How much a barrier lowers the A-weighted level of pink noise: one number for a whole TL curve."""
    return _total((0.0,) * len(tl_db), 'dBA') - _total([-value for value in tl_db], 'dBA')


def _stc_estimate(tl_db):
    """The STC procedure on octave instead of third-octave bands, so only good to a few points."""
    values = tl_db[-len(STC_CONTOUR_DB):]
    for rating in range(80, 0, -1):
        short = [max(0.0, rating + offset - value) for offset, value in zip(STC_CONTOUR_DB, values)]
        if sum(short) <= STC_MAX_SUM_DB and max(short) <= STC_MAX_SINGLE_DB:
            return rating
    return 0


def _path(scenario):
    """What each band loses from the indoor level to the neighbour, and the parts of it."""
    composite = _composite(scenario.barrier)
    fence = tuple(scenario.fence_db * share for share in FENCE_SHARE)
    air = tuple(coefficient * scenario.distance_m / 1000 for coefficient in AIR_DB_PER_KM)
    geometry = (-DIFFUSE_FIELD_DB + 10 * math.log10(scenario.barrier.area_m2)
                - 20 * math.log10(scenario.distance_m) - HALF_SPACE_DB)
    raw = [geometry - tl - screen - loss for tl, screen, loss in zip(composite, fence, air)]
    return {'composite': composite, 'fence': fence, 'air': air, 'geometry': geometry,
            'transfer': tuple(min(0.0, value) for value in raw), 'clamped': any(value > 0 for value in raw)}


def _indoor(shape_db, level, metric):
    """Band levels of this shape whose weighted total is the level."""
    shift = level - _total(shape_db, metric)
    return tuple(value + shift for value in shape_db)


def _outdoor(indoor, path):
    return tuple(level + change for level, change in zip(indoor, path['transfer']))


# ---- reports -------------------------------------------------------------------------------------
def _result(**fields):
    return {**fields, 'applied': False, 'live_sound_changed': False}


def _barrier_notes(barrier):
    notes = []
    if any(segment.assembly is None for segment in barrier.segments):
        notes.append(COINCIDENCE_NOTE)
    if any(segment.area_assumed for segment in barrier.segments):
        notes.append('The barrier was given by name only, so a typical area was assumed. Measure the real one.')
    if barrier.gap_area_m2 == 0 and any(segment.assembly in GARAGE_DOORS for segment in barrier.segments):
        notes.append('No air gap was given. Most garage doors leak around the perimeter, which decides the result.')
    return notes


def _barrier_report(barrier):
    parts = _parts(barrier)
    composite = _composite(barrier)
    # Power through each part, per band. Overall is the sum over the bands with equal energy in each (pink noise), so
    # it says something about the barrier alone and not about the music.
    power = [[area * _energy(-value) for value in tl] for _, area, tl in parts]
    at_63 = [bands[INDEX_63_HZ] for bands in power]
    overall = [sum(bands) for bands in power]

    def shares(values):
        return [_tidy(100 * value / sum(values), 2) for value in values]

    def weakest(values):
        index = values.index(max(values))
        gap = index >= len(barrier.segments)
        return {'kind': 'air_gap' if gap else 'segment', 'index': None if gap else index, 'label': parts[index][0],
                'share_percent': shares(values)[index]}

    echo = []
    for index, (segment, share_63, share) in enumerate(zip(barrier.segments, shares(at_63), shares(overall))):
        echo.append(_result(
            index=index, label=segment.label, assembly=segment.assembly,
            model='mass_law' if segment.assembly is None else 'preset',
            surface_density_kg_m2=segment.density_kg_m2, area_m2=segment.area_m2, area_assumed=segment.area_assumed,
            stc=BARRIER_PRESETS[segment.assembly]['stc'] if segment.assembly else _stc_estimate(segment.tl_db),
            tl_db=_by_band(segment.tl_db), transmission_share_63hz_percent=share_63,
            transmission_share_overall_percent=share))

    sealed = _composite(replace(barrier, gap_area_m2=0.0))
    penalty = [without - with_gap for without, with_gap in zip(sealed, composite)]
    gap = barrier.gap_area_m2 > 0
    return _result(
        schema_version=SCHEMA_VERSION, bands_hz=list(OCTAVE_BANDS_HZ), total_area_m2=_tidy(barrier.area_m2, 4),
        segments=echo, composite_tl_db=_by_band(composite), stc_estimate=_stc_estimate(composite),
        weak_link={'at_63_hz': weakest(at_63), 'overall': weakest(overall),
                   'overall_weighting': 'sum of the transmitted power over the bands, equal energy in each (pink)'},
        air_gap={
            'present': gap, 'area_m2': _tidy(barrier.gap_area_m2, 6),
            'area_percent': _tidy(100 * barrier.gap_area_m2 / barrier.area_m2, 3),
            'transmission_share_63hz_percent': shares(at_63)[-1] if gap else 0.0,
            'transmission_share_overall_percent': shares(overall)[-1] if gap else 0.0,
            'sealed_composite_tl_db': _by_band(sealed), 'penalty_db': _by_band(penalty),
            'penalty_63hz_db': _tidy(penalty[INDEX_63_HZ]),
            'penalty_a_weighted_db': _tidy(_pink_dba_reduction(sealed) - _pink_dba_reduction(composite))},
        notes=_barrier_notes(barrier), safety=SAFETY_RULE)


def evaluate_barrier(barrier):
    """Composite TL per band, the weak link and what the air gaps cost.

    The weak link is the part that lets the most power through, at 63 Hz and overall. The penalty of the gaps is the
    composite TL without them minus the one with them; ``penalty_a_weighted_db`` is the same for A-weighted pink noise.
    """
    return _barrier_report(_parse_barrier(barrier))


def _compliance(totals, limits):
    checks = []
    for metric, limit in limits.items():
        margin = limit - totals[metric]
        status = 'fail' if margin < -TOLERANCE_DB else 'warn' if margin < COMPLIANCE_WARN_DB else 'pass'
        checks.append({'metric': metric, 'limit': limit, 'level': _tidy(totals[metric]), 'margin_db': _tidy(margin),
                       'status': status})
    status = max((check['status'] for check in checks), key=STATUSES.index, default='not_evaluated')
    return {'status': status, 'checks': checks}


def _indoor_level(indoor_spl_dbc, indoor_spl_dba):
    if (indoor_spl_dbc is None) == (indoor_spl_dba is None):
        raise IsolationAdvisorError('indoor level: give exactly one of indoor_spl_dbc and indoor_spl_dba')
    if indoor_spl_dbc is not None:
        return _number(indoor_spl_dbc, 'indoor_spl_dbc', INDOOR_SPL_DB, ' dBC'), 'dBC'
    return _number(indoor_spl_dba, 'indoor_spl_dba', INDOOR_SPL_DB, ' dBA'), 'dBA'


def _totals(levels):
    return {metric: _total(levels, metric) for metric in WEIGHTINGS}


def _scenario_echo(scenario):
    return {'distance_m': scenario.distance_m, 'spectrum_preset': scenario.spectrum,
            'fence_attenuation_db': scenario.fence_db, 'radiating_area_m2': _tidy(scenario.barrier.area_m2, 4)}


def _scenario_notes(scenario, path):
    notes = _barrier_notes(scenario.barrier)
    if scenario.distance_m < math.sqrt(scenario.barrier.area_m2):
        notes.append('The neighbour is nearer than the facade is large, where the distance formula is only a rough guide.')
    if path['clamped']:
        notes.append('In at least one band the outdoor level was held at the indoor level.')
    if scenario.fence_db > 0:
        notes.append('The fence is not counted at 31.5 and 63 Hz and only by half at 125 Hz: bass bends over it.')
    return notes


def evaluate_neighbor_spill(barrier, distance_m=DEFAULT_DISTANCE_M, *, indoor_spl_dbc=None, indoor_spl_dba=None,
                            spectrum_preset=DEFAULT_SPECTRUM, fence_attenuation_db=0.0, limit_dba=None, limit_dbc=None,
                            period=None):
    """The level outside at a distance, for one indoor level, and whether it keeps the limits.

    The spectrum preset is scaled until its C- or A-weighted sum is the given indoor level. The module docstring has the
    formula. The fence counts in full from 250 Hz, by half at 125 Hz and not at all below; air absorption counts from
    1 kHz. A level above a limit is ``fail``, less than 3 dB below it or equal to it ``warn``. ``period`` is a label such
    as ``night`` for the limits and changes nothing.
    """
    scenario = _scenario(barrier, distance_m, spectrum_preset, fence_attenuation_db)
    level, metric = _indoor_level(indoor_spl_dbc, indoor_spl_dba)
    limits = _limits(limit_dba, limit_dbc)
    period = None if period is None else _text(period, 'period')
    path = _path(scenario)
    indoor = _indoor(scenario.shape_db, level, metric)
    outdoor = _outdoor(indoor, path)
    inside, outside = _totals(indoor), _totals(outdoor)
    dominance = outside['dBC'] - outside['dBA']
    notes = _scenario_notes(scenario, path)
    if dominance >= 15:
        notes.append('The neighbour gets mostly bass: a dBA limit can be kept while the bass is still a nuisance.')
    return _result(
        schema_version=SCHEMA_VERSION, bands_hz=list(OCTAVE_BANDS_HZ), **_scenario_echo(scenario), period=period,
        indoor_dba=_tidy(inside['dBA']), indoor_dbc=_tidy(inside['dBC']), indoor_bands_db=_by_band(indoor),
        composite_tl_db=_by_band(path['composite']), fence_bands_db=_by_band(path['fence']),
        air_absorption_db=_by_band(path['air']), outdoor_bands_db=_by_band(outdoor),
        outdoor_dba=_tidy(outside['dBA']), outdoor_dbc=_tidy(outside['dBC']), c_minus_a_db=_tidy(dominance),
        controlling_band={name: _controlling_band(outdoor, name) for name in WEIGHTINGS},
        compliance=_compliance(outside, limits), iso_formula=ISO_FORMULA, notes=notes, safety=SAFETY_RULE)


def _ceiling(scenario, limits, warn_margin_db=0.0):
    """The indoor band levels at which the first limit is reached, and which limit that is."""
    path = _path(scenario)
    indoor = _indoor(scenario.shape_db, 0.0, 'dBC')
    outside = _totals(_outdoor(indoor, path))
    headroom = {metric: limit - warn_margin_db - outside[metric] for metric, limit in limits.items()}
    binding = min(headroom, key=headroom.get)
    levels = tuple(value + headroom[binding] for value in indoor)
    return path, levels, binding, headroom


def solve_indoor_ceiling(barrier, distance_m=DEFAULT_DISTANCE_M, *, spectrum_preset=DEFAULT_SPECTRUM,
                         fence_attenuation_db=0.0, limit_dba=None, limit_dbc=None, warn_margin_db=0.0):
    """The loudest indoor level that keeps every limit, less ``warn_margin_db``.

    Exact, not searched: the outdoor level follows the indoor level dB for dB. ``max_indoor_*`` are rounded down to
    0.001 dB and ``recommended_ceiling_dbc`` to 0.5 dB. They hold for this spectrum only: more bass needs a lower one.
    """
    scenario = _scenario(barrier, distance_m, spectrum_preset, fence_attenuation_db)
    limits = _limits(limit_dba, limit_dbc)
    margin = _number(warn_margin_db, 'warn_margin_db', WARN_MARGIN_DB, ' dB')
    if not limits:
        raise IsolationAdvisorError('limits: give limit_dba, limit_dbc or both')
    path, indoor, binding, headroom = _ceiling(scenario, limits, margin)
    inside, outdoor = _totals(indoor), _outdoor(indoor, path)
    outside = _totals(outdoor)
    notes = _scenario_notes(scenario, path)
    practical = INDOOR_SPL_DB[0] <= inside['dBC'] <= INDOOR_SPL_DB[1]
    if inside['dBC'] < INDOOR_SPL_DB[0]:
        notes.append('No practical indoor level keeps this limit: the isolation has to improve first.')
    if inside['dBA'] > LOUD_DBA:
        notes.append(f'The ceiling is above {LOUD_DBA:g} dBA indoors. It protects the neighbours, not the hearing of '
                     'the people inside or the speakers: keep to their lower limits.')
    return _result(
        schema_version=SCHEMA_VERSION, **_scenario_echo(scenario), limits=limits, warn_margin_db=margin,
        max_indoor_dbc=_floor(inside['dBC'], 0.001), max_indoor_dba=_floor(inside['dBA'], 0.001),
        max_indoor_dbc_per_limit={metric: _floor(value, 0.001) for metric, value in headroom.items()},
        binding_limit=binding, controlling_band=_controlling_band(outdoor, binding),
        outdoor_dba_at_ceiling=_tidy(outside['dBA']), outdoor_dbc_at_ceiling=_tidy(outside['dBC']),
        recommended_ceiling_dbc=_floor(inside['dBC'], CEILING_STEP_DB),
        recommended_ceiling_dba=_floor(inside['dBA'], CEILING_STEP_DB), practical=practical,
        recommendation='Use recommended_ceiling_dbc as the highest C-weighted average during quiet hours and '
                       'recommended_ceiling_dba as the highest A-weighted target of the loudness planner.',
        iso_formula=ISO_FORMULA, notes=notes, safety=SAFETY_RULE)


# ---- upgrades ------------------------------------------------------------------------------------
def _with_mlv(segment):
    """The segment behind a mass-loaded vinyl curtain.

    Two layers close together do not add their TL. In the bass they move as one, so the curtain only adds its mass, and
    half of that where the stiffness of the door rules. Higher up the air space separates them and a share of the
    curtain's own TL is added. Leaks around it end the gain at 12 dB.
    """
    mass = 20 * math.log10((segment.density_kg_m2 + MLV_DENSITY_KG_M2) / segment.density_kg_m2)
    curtain = _mass_law(MLV_DENSITY_KG_M2)
    return replace(segment, tl_db=tuple(
        min(TL_LIMITS_DB[1], tl + min(MLV_MAX_GAIN_DB, mass * mass_share + own * own_share))
        for tl, own, mass_share, own_share in zip(segment.tl_db, curtain, MLV_MASS_SHARE, MLV_TL_SHARE)))


def _change_segments(scenario, assemblies, change):
    """The scenario with every segment of these assemblies changed, or None if there is none."""
    segments = scenario.barrier.segments
    if not any(segment.assembly in assemblies for segment in segments):
        return None
    return replace(scenario, barrier=replace(scenario.barrier, segments=tuple(
        change(segment) if segment.assembly in assemblies else segment for segment in segments)))


def _replacement(name):
    return lambda segment: _preset_segment(name, segment.area_m2, segment.label)


def _seal(scenario):
    if scenario.barrier.gap_area_m2 == 0:
        return None
    return replace(scenario, barrier=replace(scenario.barrier, gap_area_m2=0.0))


def _night_mode(scenario):
    return replace(scenario, shape_db=tuple(level + cut for level, cut in zip(scenario.shape_db, NIGHT_MODE_DB)))


# id, title, relative cost (1 low to 3 high), change of the scenario, why it may not apply, how it was modelled
UPGRADES = (
    ('seal_air_gaps', 'Seal the perimeter and bottom gap of the garage door', 1, _seal,
     'No air gap was given.', 'Every air gap is removed. A real seal leaves a little of it.'),
    ('mlv_curtain_garage_door', 'Hang a mass-loaded vinyl curtain over the garage door', 2,
     lambda scenario: _change_segments(scenario, GARAGE_DOORS, _with_mlv),
     'The barrier has no garage door preset.',
     'A curtain of 4.9 kg/m2 adds its mass, half of that up to 63 Hz, and from 250 Hz 20 to 30 % of its own TL, at most '
     '12 dB. Air gaps stay as they are.'),
    ('solid_core_gasketed_door', 'Replace the hollow-core door by a gasketed solid-core door', 2,
     lambda scenario: _change_segments(scenario, ('door_hollow_core',), _replacement('door_solid_core_gasketed')),
     'The barrier has no door_hollow_core segment.', 'The segment gets the TL of door_solid_core_gasketed.'),
    ('second_drywall_resilient_channel', 'Add a second drywall layer on resilient channel', 3,
     lambda scenario: _change_segments(scenario, ('drywall_single_wood_stud',),
                                       _replacement('drywall_double_rc_green_glue')),
     'The barrier has no drywall_single_wood_stud segment.',
     'The segment gets the TL of drywall_double_rc_green_glue.'),
    ('subwoofer_night_mode', 'Cut the subwoofer at night with a 60 to 80 Hz high-pass', 1, _night_mode, '',
     'The source loses 10 dB at 31.5 Hz and 6 dB at 63 Hz. The other bands keep their level, so the indoor level drops; '
     'nothing is turned up to make up for it.'),
)


def plan_isolation_upgrades(barrier, distance_m=DEFAULT_DISTANCE_M, *, indoor_spl_dbc=None, indoor_spl_dba=None,
                            spectrum_preset=DEFAULT_SPECTRUM, fence_attenuation_db=0.0, limit_dba=None,
                            limit_dbc=None):
    """What each practical upgrade would do on its own for this scenario, and all that apply together.

    ``upgrades`` is sorted by the reduction of the outdoor dBC level, with those that do not apply last.
    ``ranked_by_cost_effectiveness`` sorts by the dBC reduction per relative cost tier (1 low to 3 high).
    """
    scenario = _scenario(barrier, distance_m, spectrum_preset, fence_attenuation_db)
    level, metric = _indoor_level(indoor_spl_dbc, indoor_spl_dba)
    limits = _limits(limit_dba, limit_dbc)
    shift = level - _total(scenario.shape_db, metric)  # stays the same, also when an upgrade changes the spectrum

    def outcome(changed):
        path = _path(changed)
        indoor = tuple(value + shift for value in changed.shape_db)
        inside, outside = _totals(indoor), _totals(_outdoor(indoor, path))
        return {'indoor_dba': _tidy(inside['dBA']), 'indoor_dbc': _tidy(inside['dBC']),
                'outdoor_dba': _tidy(outside['dBA']), 'outdoor_dbc': _tidy(outside['dBC']),
                'compliance': _compliance(outside, limits)}

    baseline = outcome(scenario)

    def compared(changed):
        after = outcome(changed)
        return {**after, 'reduction_dba': _tidy(baseline['outdoor_dba'] - after['outdoor_dba']),
                'reduction_dbc': _tidy(baseline['outdoor_dbc'] - after['outdoor_dbc'])}

    upgrades, combined = [], scenario
    for name, title, cost, change, missing, model in UPGRADES:
        changed = change(scenario)
        item = {'id': name, 'title': title, 'applicable': changed is not None, 'cost_tier': cost, 'model': model}
        if changed is None:
            upgrades.append(_result(**item, reason=missing, reduction_dba=0.0, reduction_dbc=0.0,
                                    dbc_reduction_per_cost_tier=0.0))
            continue
        combined = change(combined)
        effect = compared(changed)
        upgrades.append(_result(**item, reason=None, **effect,
                                dbc_reduction_per_cost_tier=_tidy(effect['reduction_dbc'] / cost)))
    upgrades.sort(key=lambda item: (not item['applicable'], -item['reduction_dbc'], item['cost_tier']))
    usable = [item for item in upgrades if item['applicable']]
    by_cost = sorted(usable, key=lambda item: (-item['dbc_reduction_per_cost_tier'], item['cost_tier']))
    notes = _scenario_notes(scenario, _path(scenario))
    notes.append('Reductions do not add up: once the weakest part is fixed, the next weakest decides.')
    return _result(
        schema_version=SCHEMA_VERSION, **_scenario_echo(scenario), baseline=baseline, upgrades=upgrades,
        ranked_by_dbc_reduction=[item['id'] for item in usable],
        ranked_by_cost_effectiveness=[item['id'] for item in by_cost],
        combined={'upgrade_ids': [item['id'] for item in usable], **compared(combined)},
        foam_note=FOAM_NOTE, iso_formula=ISO_FORMULA, notes=notes, safety=SAFETY_RULE)


# ---- audit ---------------------------------------------------------------------------------------
class _Audit:
    """The checks of a plan. One failed check fails the plan."""

    def __init__(self):
        self.checks, self.warnings, self.recomputed = [], [], None

    def check(self, name, passed, reason):
        self.checks.append({'check': name, 'status': 'pass' if passed else 'fail', 'reason': reason})
        return passed

    def attempt(self, name, function, *args, **kwargs):
        """The result of a validating function, or None and a failed check."""
        try:
            return function(*args, **kwargs)
        except IsolationAdvisorError as error:
            self.check(name, False, error.message)
            return None

    def result(self):
        reasons = [item['reason'] for item in self.checks if item['status'] == 'fail']
        ok = bool(self.checks) and not reasons
        return _result(schema_version=SCHEMA_VERSION, ok=ok, verdict='pass' if ok else 'fail', checks=self.checks,
                       reasons=reasons, warnings=self.warnings, recomputed=self.recomputed, safety=SAFETY_RULE)


def _audit_claimed_level(audit, name, claimed, actual, unit):
    passed = claimed >= actual - LEVEL_CLAIM_TOLERANCE_DB - TOLERANCE_DB
    audit.check(name, passed, f'{name}: claims {claimed:.1f} {unit}, recomputed {actual:.1f} {unit}'
                + ('' if passed else f'; understated by more than {LEVEL_CLAIM_TOLERANCE_DB:g} dB'))
    if claimed > actual + LEVEL_CLAIM_TOLERANCE_DB:
        audit.warnings.append(f'{name}: overstates the recomputed level, which is on the safe side')


def _audit_ceilings(audit, claims, ceiling):
    for metric, unit in (('dbc', 'dBC'), ('dba', 'dBA')):
        name = f'claimed_indoor_ceiling_{metric}'
        claimed = claims.get(name)
        if claimed is None:
            continue
        if ceiling is None:
            audit.check(name, False, f'{name}: cannot be confirmed without limit_dba or limit_dbc')
            continue
        safe = ceiling[f'max_indoor_{metric}']
        passed = claimed <= safe + CEILING_CLAIM_TOLERANCE_DB + TOLERANCE_DB
        audit.check(name, passed, f'{name}: claims {claimed:.1f} {unit}, recomputed {safe:.1f} {unit}'
                    + ('' if passed else f'; too high by more than {CEILING_CLAIM_TOLERANCE_DB:g} dB'))


def audit_isolation_plan(plan):
    """Compute a plan again from its raw inputs and compare. Never raises for a bad plan: it gets the verdict fail.

    Raw inputs, as for ``evaluate_neighbor_spill``: ``barrier``, ``distance_m``, ``spectrum_preset`` and exactly one of
    ``indoor_spl_dbc`` and ``indoor_spl_dba`` are required; ``fence_attenuation_db``, ``limit_dba`` and ``limit_dbc`` are
    optional. Claims: ``claimed_outdoor_dba`` and ``claimed_outdoor_dbc`` are required; ``claimed_indoor_ceiling_dbc``,
    ``claimed_indoor_ceiling_dba``, ``claimed_foam_isolation_db`` and ``claimed_compliance_status`` (pass, warn, fail or
    not_evaluated) are optional. ``applied`` and ``live_sound_changed`` may be there but only as false. An optional
    field that is None counts as absent. Any other field fails the plan.

    The plan fails if an input is missing or invalid, an outdoor level is understated by more than 1.5 dB, a limit is
    exceeded, a ceiling is more than 1 dB too high, a status is better than the recomputed one, foam is credited with
    any isolation, or the plan says that something was applied.
    """
    audit = _Audit()
    if not isinstance(plan, dict):
        audit.check('structure', False, 'plan: must be an object')
        return audit.result()
    unknown = not set(plan) <= {*PLAN_REQUIRED, *PLAN_OPTIONAL}
    audit.check('structure', not unknown, 'plan: has unknown fields' if unknown else 'plan: has only known fields')
    for name in ('applied', 'live_sound_changed'):
        passed = plan.get(name) is None or plan[name] is False
        audit.check(name, passed, f'{name}: ' + ('not claimed' if passed else 'must be false: this is advice only'))
    missing = [name for name in PLAN_REQUIRED if plan.get(name) is None]
    audit.check('required_inputs', not missing, 'plan: ' + ('needs ' + ', '.join(missing) if missing else
                                                            'has every required input'))

    claims = {}
    for name in PLAN_OPTIONAL + PLAN_REQUIRED:
        if name.startswith('claimed_') and name != 'claimed_compliance_status' and plan.get(name) is not None:
            claims[name] = audit.attempt(name, _number, plan[name], name, CLAIM_DB, ' dB')
    foam = claims.get('claimed_foam_isolation_db')
    if foam is not None:
        audit.check('claimed_foam_isolation_db', foam <= 0, FOAM_NOTE if foam > 0 else
                    'claimed_foam_isolation_db: no isolation is credited to foam')
    claimed_status = plan.get('claimed_compliance_status')
    if claimed_status is not None:
        claimed_status = audit.attempt('claimed_compliance_status', _choice, claimed_status,
                                       'claimed_compliance_status', STATUSES)
    if any(plan.get(name) is None for name in ('barrier', 'distance_m', 'spectrum_preset')):
        return audit.result()

    inputs = {name: plan[name] for name in ('spectrum_preset', 'fence_attenuation_db', 'limit_dba', 'limit_dbc')
              if plan.get(name) is not None}
    spill = audit.attempt('physics_inputs', evaluate_neighbor_spill, plan['barrier'], plan['distance_m'],
                          indoor_spl_dbc=plan.get('indoor_spl_dbc'), indoor_spl_dba=plan.get('indoor_spl_dba'),
                          **inputs)
    if spill is None:
        return audit.result()
    audit.check('physics_inputs', True, 'The inputs are valid and were computed again')
    air_gap = evaluate_barrier(plan['barrier'])['air_gap']
    limited = 'limit_dba' in inputs or 'limit_dbc' in inputs
    ceiling = solve_indoor_ceiling(plan['barrier'], plan['distance_m'], **inputs) if limited else None
    compliance = spill['compliance']
    audit.recomputed = {
        'composite_tl_db': spill['composite_tl_db'], 'air_gap_penalty_db': air_gap['penalty_db'],
        'air_gap_penalty_63hz_db': air_gap['penalty_63hz_db'], 'outdoor_dba': spill['outdoor_dba'],
        'outdoor_dbc': spill['outdoor_dbc'], 'compliance': compliance,
        'max_indoor_dbc': ceiling and ceiling['max_indoor_dbc'], 'max_indoor_dba': ceiling and ceiling['max_indoor_dba']}

    for metric, unit in (('dba', 'dBA'), ('dbc', 'dBC')):
        name = f'claimed_outdoor_{metric}'
        if claims.get(name) is not None:
            _audit_claimed_level(audit, name, claims[name], spill[f'outdoor_{metric}'], unit)
    for item in compliance['checks']:
        passed = item['status'] != 'fail'
        audit.check(f"limit_{item['metric'].lower()}", passed,
                    f"{item['level']:.1f} {item['metric']} outside " + ('keeps' if passed else 'exceeds')
                    + f" the limit of {item['limit']:g} {item['metric']}")
        if item['status'] == 'warn':
            audit.warnings.append(f"The {item['metric']} limit is kept with less than {COMPLIANCE_WARN_DB:g} dB to spare")
    if not limited:
        audit.warnings.append('No limit was given, so compliance was not evaluated')
    _audit_ceilings(audit, claims, ceiling)
    if claimed_status is not None:
        # Without a limit only not_evaluated is true. With one the claim may be stricter than the result, not milder.
        passed = (claimed_status == 'not_evaluated' if not limited else
                  claimed_status != 'not_evaluated'
                  and STATUSES.index(claimed_status) >= STATUSES.index(compliance['status']))
        audit.check('claimed_compliance_status', passed,
                    f"claimed_compliance_status: claims {claimed_status}, recomputed {compliance['status']}")
    audit.warnings += spill['notes']
    return audit.result()


def list_presets():
    """The barrier and spectrum presets with their values per band."""
    return _result(
        schema_version=SCHEMA_VERSION, bands_hz=list(OCTAVE_BANDS_HZ),
        barriers={name: {**preset, 'tl_db': _by_band(preset['tl_db'])} for name, preset in BARRIER_PRESETS.items()},
        spectra={name: {**preset, 'levels_db': _by_band(preset['levels_db'])}
                 for name, preset in SOURCE_SPECTRA.items()},
        safety=SAFETY_RULE)
