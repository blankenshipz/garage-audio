"""Passive-radiator (PR) subwoofer: box tuning, tuning mass, displacement and excursion check, subsonic protection.

``analyze(values)`` gives the report, ``dsp_config(values)`` a checked cut-only CamillaDSP snippet and
``render_yaml(config)`` its text. ``values`` is a dict with the fields in DEFAULTS; ``preset_values`` returns those of a
preset. An invalid or unsafe value raises ``PassiveRadiatorError``, a ``ValueError``.

Tuning, in SI units, for n identical PRs:

* c = 331.3 sqrt(1 + T / 273.15) as in ``port_velocity_advisor``, and rho = 101325 / (287.05 (T + 273.15)) for dry air
  at sea level. rho c^2 is then the same at every temperature, and so is the tuning.
* C_ab = Vb / (rho c^2) for the box, C_ap = n Vas_pr / (rho c^2) for all PR suspensions in parallel.
* The air spring and the suspensions both push the PRs back, so their stiffnesses add: C = C_ab C_ap / (C_ab + C_ap).
* M_ap = M / (n Sd^2) with M = Mmp + added mass of one PR, and fb = 1 / (2 pi sqrt(M_ap C)).
* f_pr = 1 / (2 pi sqrt(M C_mp)), the free-air resonance of a PR with its mass. It is always below fb.
* n cancels in f_pr, but NOT in fb: fb^2 = rho c^2 Sd^2 (n / Vb + 1 / Vas_pr) / (4 pi^2 M). A second PR on the same box
  raises the tuning, and each PR then needs more mass. Only the split of the box matters: two PRs in Vb tune like one
  in Vb / 2.

Displacement and excursion:

* vd_ratio = n Sd_pr Xmax_pr / (Sd Xmax). SAFE from 2.0, MARGINAL_DUAL_PR_RECOMMENDED from 1.5,
  UNDERSIZED_PR_BOTTOMING_RISK below that, and refused below 1.0.
* x_pr = Sd Xmax / (n Sd_pr) * sqrt(amp_rms_watts / active_xmax_watts): the PRs move the volume that the active cone
  could, scaled by the drive. ``active_xmax_watts`` is the power that takes the active cone to its Xmax. This is a
  sizing rule and no simulation of the driver.
* Trim = min(0, 20 log10(vd_ratio / 2), 20 log10(Xmax_pr / x_pr)), rounded down to 0.1 dB. It is never positive.

Below fb the PRs unload the active cone, so a high-pass at or above max(18 Hz, 0.75 fb) and a limiter as the last step
are always there. Standard library and this package only. Read-only: nothing is played, written or applied.
"""
import argparse
import json
import math
import sys

from .dsp_linter import lint_dsp_config
from .port_velocity_advisor import speed_of_sound

SCHEMA_VERSION = 1
KIND = 'passive_radiator_alignment'
PRESSURE_PA, R_DRY_AIR = 101325.0, 287.05
MIN_SUBSONIC_HZ, SUBSONIC_FLOOR_RATIO, SUBSONIC_DEFAULT_RATIO, SUBSONIC_HIGH_RATIO = 18.0, 0.75, 0.78, 0.95
SAFE_VD_RATIO, MARGINAL_VD_RATIO, MIN_VD_RATIO = 2.0, 1.5, 1.0
SAFE, MARGINAL, UNDERSIZED = 'SAFE', 'MARGINAL_DUAL_PR_RECOMMENDED', 'UNDERSIZED_PR_BOTTOMING_RISK'
HIGHPASS_ORDER = 4
TARGET_TOLERANCE = 0.02                     # further off the target tuning than this is a warning
TOLERANCE = 1e-9                            # so that a value typed exactly on a limit is not below it
MODELLED_FB_HZ = (10.0, 100.0)

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'vb_liters': (1.0, 5000.0, 'l'), 'pr_sd_cm2': (10.0, 5000.0, 'cm2'), 'pr_vas_liters': (0.1, 10000.0, 'l'),
    'pr_mmp_g': (0.1, 20000.0, 'g'), 'pr_added_mass_g': (0.0, 20000.0, 'g'), 'pr_xmax_mm': (0.1, 200.0, 'mm'),
    'active_sd_cm2': (10.0, 5000.0, 'cm2'), 'active_xmax_mm': (0.1, 100.0, 'mm'),
    'amp_rms_watts': (0.1, 20000.0, 'W'), 'active_xmax_watts': (0.1, 20000.0, 'W'), 'target_fb_hz': (10.0, 100.0, 'Hz'),
    'subsonic_hpf_hz': (0.0, 250.0, 'Hz'), 'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'eq_boost_db': (-24.0, 0.0, 'dB'),
    'ambient_temp_c': (-20.0, 60.0, 'C')}
HELP = {
    'vb_liters': 'net internal volume of the box', 'pr_sd_cm2': 'piston area of one PR',
    'pr_vas_liters': 'equivalent compliance volume of one PR',
    'pr_mmp_g': 'moving mass of one PR with its air load, without added mass',
    'pr_added_mass_g': 'tuning mass added to each PR (default 0)', 'pr_xmax_mm': 'excursion of the PR, one way',
    'active_sd_cm2': 'piston area of the active driver', 'active_xmax_mm': 'excursion of the active driver, one way',
    'amp_rms_watts': 'amplifier power', 'active_xmax_watts': 'power that takes the active driver to its Xmax',
    'target_fb_hz': 'wanted tuning; gives the mass to add',
    'subsonic_hpf_hz': 'subsonic high-pass, at least max(18, 0.75 fb) (default max(18, 0.78 fb))',
    'limiter_dbfs': 'limiter ceiling (default -1)', 'eq_boost_db': 'user gain, cut-only: above 0 is refused',
    'ambient_temp_c': 'air temperature (default 20)'}
# None: required, unless OPTIONAL.
DEFAULTS = {
    'vb_liters': None, 'pr_count': None, 'pr_sd_cm2': None, 'pr_vas_liters': None, 'pr_mmp_g': None,
    'pr_added_mass_g': 0.0, 'pr_xmax_mm': None, 'active_sd_cm2': None, 'active_xmax_mm': None, 'amp_rms_watts': None,
    'active_xmax_watts': 300.0, 'target_fb_hz': None, 'subsonic_hpf_hz': None, 'limiter_dbfs': -1.0,
    'eq_boost_db': 0.0, 'ambient_temp_c': 20.0}
OPTIONAL = ('target_fb_hz', 'subsonic_hpf_hz')
# What moves the tuning, and with it the floor of the subsonic high-pass.
TUNING_FIELDS = ('vb_liters', 'pr_count', 'pr_sd_cm2', 'pr_vas_liters', 'pr_mmp_g', 'pr_added_mass_g')
UNSAFE_FLAGS = {
    'allow_subsonic_bypass': 'the subsonic high-pass is mandatory, as a PR box does not hold the cone below its tuning',
    'allow_positive_eq': 'the DSP is cut-only: no positive EQ gain',
    'bypass_limiter': 'the limiter is mandatory and always the last step'}

_DUAL_12 = {
    'vb_liters': 45.0, 'pr_count': 2, 'pr_sd_cm2': 480.0, 'pr_vas_liters': 100.0, 'pr_mmp_g': 320.0,
    'pr_added_mass_g': 346.0, 'pr_xmax_mm': 18.0, 'active_sd_cm2': 480.0, 'active_xmax_mm': 14.0,
    'amp_rms_watts': 500.0, 'active_xmax_watts': 500.0, 'target_fb_hz': 26.0, 'subsonic_hpf_hz': 20.5}
PRESETS = {
    'compact_12in_dual_12in_pr_26hz_clean': ('45 l box, 12 inch driver, two 12 inch PRs, 26 Hz', _DUAL_12),
    'under_bench_10in_single_12in_pr_30hz_clean': ('32 l under a workbench, 10 inch driver, one long-throw 12 inch PR', {
        'vb_liters': 32.0, 'pr_count': 1, 'pr_sd_cm2': 480.0, 'pr_vas_liters': 100.0, 'pr_mmp_g': 210.0,
        'pr_added_mass_g': 169.5, 'pr_xmax_mm': 20.0, 'active_sd_cm2': 330.0, 'active_xmax_mm': 12.0,
        'amp_rms_watts': 300.0, 'active_xmax_watts': 300.0, 'target_fb_hz': 30.0}),
    'marginal_single_10in_pr_trimmed': ('35 l box, 10 inch driver, one 10 inch PR that is a little small: trimmed', {
        'vb_liters': 35.0, 'pr_count': 1, 'pr_sd_cm2': 330.0, 'pr_vas_liters': 60.0, 'pr_mmp_g': 150.0,
        'pr_added_mass_g': 76.0, 'pr_xmax_mm': 19.8, 'active_sd_cm2': 330.0, 'active_xmax_mm': 12.0,
        'amp_rms_watts': 300.0, 'active_xmax_watts': 300.0, 'target_fb_hz': 28.0}),
    'deep_15in_dual_15in_pr_22hz_garage_monster': ('95 l box, 15 inch driver, two 15 inch PRs, 22 Hz', {
        'vb_liters': 95.0, 'pr_count': 2, 'pr_sd_cm2': 810.0, 'pr_vas_liters': 200.0, 'pr_mmp_g': 650.0,
        'pr_added_mass_g': 619.0, 'pr_xmax_mm': 20.0, 'active_sd_cm2': 810.0, 'active_xmax_mm': 14.0,
        'amp_rms_watts': 1000.0, 'active_xmax_watts': 1000.0, 'target_fb_hz': 22.0, 'subsonic_hpf_hz': 18.0}),
    'unsafe_subsonic_below_pr_floor': ('REFUSED: subsonic high-pass at 15 Hz, far below the floor',
                                       {**_DUAL_12, 'subsonic_hpf_hz': 15.0}),
    'unsafe_undersized_pr_bottoming': ('REFUSED: one short-throw 10 inch PR for a long-throw 12 inch driver', {
        'vb_liters': 45.0, 'pr_count': 1, 'pr_sd_cm2': 330.0, 'pr_vas_liters': 60.0, 'pr_mmp_g': 150.0,
        'pr_added_mass_g': 50.0, 'pr_xmax_mm': 12.0, 'active_sd_cm2': 480.0, 'active_xmax_mm': 16.0,
        'amp_rms_watts': 500.0, 'active_xmax_watts': 500.0}),
    'unsafe_positive_pr_eq_boost': ('REFUSED: +4 dB of bass boost at the tuning', {**_DUAL_12, 'eq_boost_db': 4.0}),
}
ASSUMPTIONS = (
    'Lossless lumped model of identical PRs. Vb is the net volume, without the driver, the braces and the PRs.',
    'The PR excursion is a sizing estimate from displaced volume and sqrt(power), not a simulation or a measurement.',
    'The limiter is not counted as less excursion. The snippet belongs to the box with its present added mass: run this '
    'again after every change of the mass.')
SAFETY_NOTE = ('Read-only: nothing was changed. Check the tuning with an impedance sweep, and never play a PR box '
               'without its subsonic high-pass.')


class PassiveRadiatorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_input'):
        super().__init__(message)
        self.message, self.code = message, code


def error_payload(error):
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False, 'status': 'REFUSED', 'applied': False,
            'live_sound_changed': False, 'error': {'code': error.code, 'message': error.message}}


# ---- input ---------------------------------------------------------------------------------------
def _number(name, value):
    low, high, unit = LIMITS[name]
    number = type(value) in (int, float)
    if not number or not low <= value <= high:                          # NaN fails every comparison
        code = 'invalid_input'
        if number and name == 'eq_boost_db' and value > 0:
            raise PassiveRadiatorError('eq_boost_db: no boost above 0 dB is allowed, as it drives the PRs into their '
                                       'stops: the DSP is cut-only', 'unsafe_positive_eq')
        if number and name == 'limiter_dbfs':
            code = 'unsafe_limiter'
        raise PassiveRadiatorError(f'{name}: must be a finite number from {low:g} to {high:g} {unit}', code)
    return float(value) + 0.0               # no -0.0


def _count(value):
    if type(value) is not int or value not in (1, 2):
        raise PassiveRadiatorError('pr_count: must be 1 or 2')
    return value


def refuse_unsafe_flags(names):
    """Raise for the first override; there is none that is allowed."""
    for name in names:
        raise PassiveRadiatorError(f"--{name.replace('_', '-')}: {UNSAFE_FLAGS[name]}", 'unsafe_override')


def validate(values=None):
    """All inputs as numbers within LIMITS, with the defaults filled in. None stands for a value that is not given."""
    values = {} if values is None else values
    if not isinstance(values, dict):
        raise PassiveRadiatorError('values: must be a dict')
    for name in values:
        if name not in DEFAULTS:
            raise PassiveRadiatorError(f'unknown input: {name!r}')
    result = {**DEFAULTS, **{name: value for name, value in values.items() if value is not None}}
    for name, value in result.items():
        if value is None:
            if name not in OPTIONAL:
                raise PassiveRadiatorError(f'{name}: is required')
        else:
            result[name] = _count(value) if name == 'pr_count' else _number(name, value)
    return result


def preset_values(name):
    """A copy of the values of a preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise PassiveRadiatorError(f"preset: must be one of {', '.join(PRESETS)}")
    return dict(PRESETS[name][1])


# ---- tuning --------------------------------------------------------------------------------------
def air_density(ambient_temp_c=20.0):
    """rho = p / (R T) in kg/m3, for dry air at sea level."""
    return PRESSURE_PA / (R_DRY_AIR * (_number('ambient_temp_c', ambient_temp_c) + 273.15))


def acoustic_compliance(volume_liters, ambient_temp_c=20.0):
    """V / (rho c^2) in m^5/N, for a box or for a Vas."""
    if type(volume_liters) not in (int, float) or not 0 < volume_liters < math.inf:
        raise PassiveRadiatorError('volume_liters: must be a finite number above 0')
    return volume_liters / 1000 / (air_density(ambient_temp_c) * speed_of_sound(ambient_temp_c) ** 2)


def series_compliance(c_ab, c_ap_total):
    """C_ab C_ap / (C_ab + C_ap): the stiffnesses add."""
    return c_ab * c_ap_total / (c_ab + c_ap_total)


def resonance_hz(mass, compliance):
    """1 / (2 pi sqrt(M C)), both acoustic or both mechanical."""
    return 1 / (2 * math.pi * math.sqrt(mass * compliance))


def _tuning(box):
    area = box['pr_sd_cm2'] / 1e4
    temperature, count = box['ambient_temp_c'], box['pr_count']
    c_ab = acoustic_compliance(box['vb_liters'], temperature)
    c_ap = acoustic_compliance(box['pr_vas_liters'], temperature)
    combined = series_compliance(c_ab, count * c_ap)
    mass = box['pr_mmp_g'] + box['pr_added_mass_g']
    m_ap = mass / 1000 / area ** 2
    fb = resonance_hz(m_ap / count, combined)
    return {
        'speed_of_sound_mps': speed_of_sound(temperature), 'air_density_kgm3': air_density(temperature),
        'c_ab_m5n': c_ab, 'c_ap_per_pr_m5n': c_ap, 'c_ap_total_m5n': count * c_ap, 'c_combined_m5n': combined,
        'm_total_per_pr_g': mass, 'm_ap_per_pr_kgm4': m_ap, 'm_ap_total_kgm4': m_ap / count, 'fb_hz': fb,
        'f_pr_hz': resonance_hz(mass / 1000, c_ap / area ** 2),
        'fb_without_added_mass_hz': resonance_hz(box['pr_mmp_g'] / 1000 / area ** 2 / count, combined)}


def tuning(values):
    """fb, f_pr and the compliances and masses behind them, not rounded."""
    return _tuning(validate(values))


def _mass(box):
    target, combined = box['target_fb_hz'], _tuning(box)['c_combined_m5n']
    result = {'target_fb_hz': target, 'status': 'NO_TARGET', 'required_total_mass_g': None,
              'recommended_added_mass_g': None, 'excess_mass_g': None}
    if target is None:
        return result
    total = 1 / ((2 * math.pi * target) ** 2 * combined) * box['pr_count'] * (box['pr_sd_cm2'] / 1e4) ** 2 * 1000
    added = total - box['pr_mmp_g']
    result['required_total_mass_g'] = total
    if added < -TOLERANCE * total:
        return {**result, 'status': 'REMOVE_MASS_OR_USE_ANOTHER_PR', 'excess_mass_g': -added}
    return {**result, 'status': 'ADD_MASS', 'recommended_added_mass_g': max(added, 0.0)}


def recommend_mass(values):
    """The mass to add to each PR so that fb is ``target_fb_hz``.

    ``recommended_added_mass_g`` counts from the bare PR, so it replaces ``pr_added_mass_g``. It is None if the PR alone
    is already too heavy: then ``excess_mass_g`` says by how much, as no mass can be added to raise a tuning.
    """
    return _mass(validate(values))


# ---- displacement --------------------------------------------------------------------------------
def vd_verdict(ratio):
    """SAFE from 2.0, MARGINAL from 1.5, UNDERSIZED below that. Below 1.0 the engine refuses the box."""
    if ratio >= SAFE_VD_RATIO - TOLERANCE:
        return SAFE
    return MARGINAL if ratio >= MARGINAL_VD_RATIO - TOLERANCE else UNDERSIZED


def _displacement(box):
    active = box['active_sd_cm2'] * (box['active_xmax_mm'] / 10.0)
    area = box['pr_count'] * box['pr_sd_cm2']
    radiator = area * (box['pr_xmax_mm'] / 10.0)
    drive = math.sqrt(box['amp_rms_watts'] / box['active_xmax_watts'])
    excursion = active / area * 10.0 * drive
    ratio = radiator / active
    return {'vd_active_cm3': active, 'vd_pr_total_cm3': radiator, 'vd_ratio': ratio, 'verdict': vd_verdict(ratio),
            'drive_level': drive, 'pr_excursion_peak_mm': excursion, 'pr_xmax_mm': box['pr_xmax_mm'],
            'pr_exceeds_xmax': excursion > box['pr_xmax_mm'] * (1 + TOLERANCE)}


def displacement(values):
    """The displaced volumes, their ratio and verdict, and the estimated PR excursion at fb without any trim."""
    return _displacement(validate(values))


def protection_trim_db(vd_ratio, excursion_mm, pr_xmax_mm):
    """0 or a cut, rounded down to 0.1 dB, that makes up for a small ratio and for too much excursion."""
    exact = min(0.0, 20 * math.log10(vd_ratio / SAFE_VD_RATIO), 20 * math.log10(pr_xmax_mm / excursion_mm))
    return math.floor(round(exact * 10, 6)) / 10 + 0.0


# ---- protection ----------------------------------------------------------------------------------
def subsonic_floor_hz(fb_hz):
    return max(MIN_SUBSONIC_HZ, SUBSONIC_FLOOR_RATIO * fb_hz)


def default_subsonic_hz(fb_hz):
    return max(MIN_SUBSONIC_HZ, SUBSONIC_DEFAULT_RATIO * fb_hz)


def _config(trim, corner, ceiling):
    """A Gain if there is a cut, the high-pass, and the limiter last."""
    filters = {}
    if trim < 0:
        filters['pr_trim'] = {'type': 'Gain', 'parameters': {'gain': trim, 'scale': 'dB'}}
    filters['pr_subsonic'] = {'type': 'BiquadCombo', 'parameters': {
        'type': 'ButterworthHighpass', 'freq': math.ceil(round(corner * 1e4, 4)) / 1e4,     # never below the exact one
        'order': HIGHPASS_ORDER}}
    filters['pr_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
    return {'filters': filters, 'pipeline': [{'type': 'Filter', 'channels': [0], 'names': list(filters)}]}


def lint_config(config, fb_hz):
    """The report of the DSP linter, with this box as the ported subwoofer on output 0."""
    return lint_dsp_config(config, ported_sub_channels=[0], port_tuning_hz=fb_hz)


def _tidy(value):
    """JSON values with 12 significant digits, which hides the last bits of the floating-point library."""
    if isinstance(value, dict):
        return {key: _tidy(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_tidy(item) for item in value]
    return float(f'{value:.12g}') + 0.0 if type(value) is float else value


def _findings(box, tuned, mass, moved, corner, trim):
    found = []

    def add(code, severity, message):
        found.append({'code': code, 'severity': severity, 'message': message})

    ratio, level = moved['vd_ratio'], moved['verdict']
    text = f'The PRs can displace {ratio:.2f} times the volume of the active driver'
    if level == SAFE:
        add('VD_RATIO_SAFE', 'PASS', f'{text}, at least {SAFE_VD_RATIO:g} times.')
    elif level == MARGINAL:
        add(level, 'WARN', f'{text}, below {SAFE_VD_RATIO:g}: use a second or a larger PR, or keep the trim.')
    else:
        add(level, 'WARN', f'{text}, below {MARGINAL_VD_RATIO:g}: they can bottom out. Use more PR area or excursion; '
            'the trim is only a stopgap.')
    text = (f"The PRs move about {moved['pr_excursion_peak_mm']:.1f} mm of their {box['pr_xmax_mm']:g} mm at "
            f"{tuned['fb_hz']:.1f} Hz and {box['amp_rms_watts']:g} W")
    if moved['pr_exceeds_xmax']:
        add('PR_OVER_XMAX', 'WARN', f'{text}: too far without the trim of {trim:.1f} dB.')
    else:
        add('PR_EXCURSION_OK', 'PASS', text + '.')
    if mass['status'] == 'REMOVE_MASS_OR_USE_ANOTHER_PR':
        add('TARGET_ABOVE_BARE_PR', 'WARN', f"Without any added mass the box tunes to "
            f"{tuned['fb_without_added_mass_hz']:.2f} Hz, below the target of {box['target_fb_hz']:g} Hz. Each PR is "
            f"{mass['excess_mass_g']:.1f} g too heavy: remove mass, or use another PR or a smaller box.")
    elif mass['status'] == 'ADD_MASS':
        off = abs(tuned['fb_hz'] / box['target_fb_hz'] - 1) > TARGET_TOLERANCE
        add('TUNING_OFF_TARGET' if off else 'TUNING_OK', 'WARN' if off else 'PASS',
            f"The box tunes to {tuned['fb_hz']:.2f} Hz; {box['target_fb_hz']:g} Hz takes "
            f"{mass['recommended_added_mass_g']:.1f} g on each PR (now {box['pr_added_mass_g']:g} g).")
    if corner > SUBSONIC_HIGH_RATIO * tuned['fb_hz']:
        add('SUBSONIC_HIGH', 'WARN', f"The subsonic high-pass at {corner:.2f} Hz is close to or above the tuning at "
            f"{tuned['fb_hz']:.2f} Hz and takes away deep bass. That is safe.")
    else:
        add('SUBSONIC_OK', 'PASS', f'The subsonic high-pass is at {corner:.2f} Hz, and at least '
            f"{subsonic_floor_hz(tuned['fb_hz']):.2f} Hz is needed. The PR notch is at {tuned['f_pr_hz']:.2f} Hz.")
    return found


def _evaluate(values):
    box = validate(values)
    tuned, mass, moved = _tuning(box), _mass(box), _displacement(box)
    fb, ratio = tuned['fb_hz'], moved['vd_ratio']
    if not MODELLED_FB_HZ[0] <= fb <= MODELLED_FB_HZ[1]:
        raise PassiveRadiatorError(f'fb_hz: the box tunes to {fb:.4g} Hz, outside {MODELLED_FB_HZ[0]:g} to '
                                   f'{MODELLED_FB_HZ[1]:g} Hz: check the volumes, area and masses')
    if ratio < MIN_VD_RATIO - TOLERANCE:
        raise PassiveRadiatorError(f'vd_ratio: {ratio:.3f} is below {MIN_VD_RATIO:g}: the PRs displace less than the '
                                   'active driver and will bottom out', 'unsafe_vd_ratio')
    floor, corner = subsonic_floor_hz(fb), box['subsonic_hpf_hz']
    if corner is None:
        corner = default_subsonic_hz(fb)
    elif corner < floor - TOLERANCE:
        raise PassiveRadiatorError(f'subsonic_hpf_hz: {corner:g} Hz is below {floor:.4g} Hz, max(18, 0.75 x fb) for '
                                   f'fb = {fb:.4g} Hz', 'unsafe_subsonic_hpf')
    safety = protection_trim_db(ratio, moved['pr_excursion_peak_mm'], box['pr_xmax_mm'])
    trim = round(safety + box['eq_boost_db'], 6) + 0.0
    config = _config(trim, corner, box['limiter_dbfs'])
    lint = lint_config(config, fb)
    if lint['verdict'] != 'pass':
        raise PassiveRadiatorError(f"dsp: the snippet fails the linter: {(lint['violations'] + lint['warnings'])[0]}",
                                   'internal')
    findings = _findings(box, tuned, mass, moved, corner, safety)
    report = {
        'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': True, 'status': 'TRIMMED' if safety < 0 else 'CLEAN',
        'applied': False, 'live_sound_changed': False, 'inputs': box, 'tuning': tuned, 'mass': mass,
        'displacement': {**moved, 'pr_excursion_trimmed_mm': moved['pr_excursion_peak_mm'] * 10 ** (trim / 20)},
        'protection': {'safety_trim_db': safety, 'trim_db': trim, 'subsonic_hpf_hz': corner,
                       'subsonic_floor_hz': floor, 'limiter_dbfs': box['limiter_dbfs']},
        'findings': findings, 'warnings': [item['message'] for item in findings if item['severity'] == 'WARN'],
        'lint': {name: lint[name] for name in ('verdict', 'violations', 'warnings')},
        'camilladsp_yaml': render_yaml(config), 'assumptions': list(ASSUMPTIONS), 'safety_note': SAFETY_NOTE}
    return _tidy(report), config


def analyze(values=None):
    """The report as plain JSON. Raises PassiveRadiatorError for everything that is refused."""
    return _evaluate(values)[0]


def dsp_config(values=None):
    """The CamillaDSP filters and pipeline as a dict; the linter has passed them."""
    return _evaluate(values)[1]


def _scalar(value):
    if type(value) is bool:
        return 'true' if value else 'false'
    if type(value) is float:                # fixed notation: YAML 1.1 reads 1e-05 as a text
        text = f'{value:.6f}'.rstrip('0')
        return text + '0' if text.endswith('.') else text
    return str(value)


def render_yaml(config):
    """A configuration of ``dsp_config`` as YAML text."""
    lines = ['filters:']
    for name, item in config['filters'].items():
        lines += [f'  {name}:', f"    type: {item['type']}", '    parameters:',
                  *(f'      {key}: {_scalar(value)}' for key, value in item['parameters'].items())]
    lines.append('pipeline:')
    for step in config['pipeline']:
        lines += [f"  - type: {step['type']}", f"    channels: [{', '.join(map(str, step['channels']))}]",
                  f"    names: [{', '.join(step['names'])}]"]
    return '\n'.join(lines) + '\n'


# ---- command line --------------------------------------------------------------------------------
def format_report(report, title='custom'):
    box, tuned, mass = report['inputs'], report['tuning'], report['mass']
    moved, guard = report['displacement'], report['protection']
    wanted = {'NO_TARGET': 'no target tuning given',
              'REMOVE_MASS_OR_USE_ANOTHER_PR': f"not possible for {box['target_fb_hz'] or 0:g} Hz: each PR is "
              f"{mass['excess_mass_g'] or 0:.1f} g too heavy"}.get(
                  mass['status'], f"{mass['recommended_added_mass_g'] or 0:.1f} g on each PR for "
                  f"{box['target_fb_hz'] or 0:g} Hz")
    lines = [
        f"Passive radiator: {report['status']} ({title})",
        f"  Box             {box['vb_liters']:g} l net, {box['ambient_temp_c']:g} C",
        f"  Active driver   Sd {box['active_sd_cm2']:g} cm2, Xmax {box['active_xmax_mm']:g} mm, Vd "
        f"{moved['vd_active_cm3']:.0f} cm3",
        f"  PR              {box['pr_count']} x Sd {box['pr_sd_cm2']:g} cm2, Xmax {box['pr_xmax_mm']:g} mm, Vd "
        f"{moved['vd_pr_total_cm3']:.0f} cm3 in total",
        f"  Moving mass     {box['pr_mmp_g']:g} + {box['pr_added_mass_g']:g} g added on each PR",
        f"  Tuning          fb {tuned['fb_hz']:.2f} Hz, PR notch {tuned['f_pr_hz']:.2f} Hz",
        f"  Mass to add     {wanted}",
        f"  Vd ratio        {moved['vd_ratio']:.2f}: {moved['verdict']}",
        f"  PR excursion    {moved['pr_excursion_peak_mm']:.1f} mm peak at {box['amp_rms_watts']:g} W, "
        f"{moved['pr_excursion_trimmed_mm']:.1f} mm with the trim",
        f"  Protection      trim {guard['trim_db']:.1f} dB, subsonic high-pass {guard['subsonic_hpf_hz']:.2f} Hz (floor "
        f"{guard['subsonic_floor_hz']:.2f} Hz), limiter {guard['limiter_dbfs']:g} dBFS",
        'Checks:', *(f"  [{item['severity']}] {item['code']}: {item['message']}" for item in report['findings']),
        'Assumptions:', *(f'  - {text}' for text in report['assumptions']),
        'CamillaDSP snippet (cut-only, not applied; set channels to the outputs of this subwoofer):',
        *('  ' + line for line in report['camilladsp_yaml'].splitlines()), report['safety_note']]
    return '\n'.join(lines)


def _all_presets():
    """(rows, whether exactly the unsafe_ presets are refused)."""
    rows, expected = [], True
    for name in PRESETS:
        try:
            row = analyze(preset_values(name))
        except PassiveRadiatorError as error:
            row = error_payload(error)
        expected = expected and row['ok'] != name.startswith('unsafe_')
        rows.append({'preset': name, **row})
    return rows, expected


def _row_text(row):
    if not row['ok']:
        return f"REFUSED  {row['preset']}: {row['error']['message']}"
    guard = row['protection']
    return (f"{row['status']:<8} {row['preset']}: fb {row['tuning']['fb_hz']:.2f} Hz, Vd ratio "
            f"{row['displacement']['vd_ratio']:.2f} {row['displacement']['verdict']}, trim {guard['trim_db']:.1f} dB, "
            f"subsonic {guard['subsonic_hpf_hz']:.2f} Hz")


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.passive_radiator_engine', allow_abbrev=False,
        description='Tuning, mass, excursion and protection of a passive-radiator subwoofer. Read-only.',
        epilog='Exit status: 0 on success, also with a trim; 2 if refused or for wrong arguments. --all-presets is 0 '
               'if exactly the unsafe presets are refused.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help='start from this preset; other options replace its values')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--all-presets', action='store_true', help='evaluate every preset as it is')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP snippet')
    parser.add_argument('--pr-count', type=int, metavar='N', help='number of identical PRs, 1 or 2')
    for name, (low, high, unit) in LIMITS.items():
        options = ['--' + name.replace('_', '-')]
        if name != 'active_xmax_watts':                     # --active-xmax is the excursion
            options.append('--' + name.rpartition('_')[0].replace('_', '-'))
        parser.add_argument(*options, dest=name, type=float, metavar=unit.upper(),
                            help=f'{HELP[name]}; {low:g} to {high:g} {unit}')
    for name, reason in UNSAFE_FLAGS.items():
        parser.add_argument('--' + name.replace('_', '-'), action='store_true', help='always refused: ' + reason)
    return parser


def main(argv=None):
    """0 is safe, with or without a trim; 2 is refused or invalid."""
    parser = _parser()
    args = parser.parse_args(argv)
    given = {name: getattr(args, name) for name in DEFAULTS if getattr(args, name) is not None}
    if args.list_presets or args.all_presets:
        if given:
            parser.error('--list-presets and --all-presets take no box values')
        if args.emit_yaml:
            parser.error('--emit-yaml needs one box')
    try:
        refuse_unsafe_flags(name for name in UNSAFE_FLAGS if getattr(args, name))
        if args.list_presets:
            print(json.dumps({name: item[0] for name, item in PRESETS.items()}, indent=2) if args.json else
                  '\n'.join(f'{name:<44}{item[0]}' for name, item in PRESETS.items()))
            return 0
        if args.all_presets:
            rows, expected = _all_presets()
            print(json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'ok': expected,
                              'reports': rows}, indent=2, allow_nan=False) if args.json else
                  '\n'.join(map(_row_text, rows)))
            return 0 if expected else 2
        values = {} if args.preset is None else preset_values(args.preset)
        if any(name in given for name in TUNING_FIELDS):    # the high-pass of the preset was for its own tuning
            values.pop('subsonic_hpf_hz', None)
        report, config = _evaluate({**values, **given})
    except PassiveRadiatorError as error:
        if args.json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print('refused: ' + error.message.encode('ascii', 'backslashreplace').decode('ascii'), file=sys.stderr)
        return 2
    title = (args.preset or 'custom') + (' (changed)' if args.preset and given else '')
    if args.emit_yaml:
        sys.stdout.write(render_yaml(config))
    elif args.json:
        print(json.dumps({'preset': args.preset, 'overrides': given, **report}, indent=2, allow_nan=False))
    else:
        print(format_report(report, title))
    return 0


if __name__ == '__main__':
    sys.exit(main())
