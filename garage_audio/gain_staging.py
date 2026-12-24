"""Match a DAC to an amplifier, estimate the hiss, and lay out the DAC channels (stdlib only).

``analyze_gain_staging`` follows the signal from 0 dBFS to the amplifier input and the DAC noise to the listener,
``plan_channel_matrix`` gives every speaker driver its own DAC channel, and ``audit_gain_staging_plan`` checks either
result or both, also a hand-made one, and never raises.

The safety rule: nothing is ever boosted. Trims, pads, limiter ceilings and mixer gains are at most 0 dB, a mono sum is
lowered by 6.02 dB per input, and a tweeter channel always demands a high-pass of at least 800 Hz. Nothing here plays
sound, reads a device or applies a setting: a plan holds a CamillaDSP mixer as a preview.
"""
import json
import math
import re

from .target_curves import TargetCurveError, read_json_file

SCHEMA_VERSION = 1
DBU_REFERENCE_VRMS = math.sqrt(0.6)         # 0 dBu: 1 mW into 600 ohm

# Classes of devices, not products. ``max_vrms`` is the output of a full-scale (0 dBFS) sine; ``nominal_dbu`` is the
# operating level the class is named after, if it has one.
DAC_PRESETS = {
    'usb_dongle_1vrms': {
        'description': 'USB dongle or phone-size DAC, 1 Vrms at 0 dBFS',
        'max_vrms': 1.0, 'nominal_dbu': None, 'dynamic_range_db': 108.0},
    'consumer_2vrms': {
        'description': 'consumer line output (RCA), 2 Vrms at 0 dBFS',
        'max_vrms': 2.0, 'nominal_dbu': None, 'dynamic_range_db': 112.0},
    'balanced_pro_4dbu': {
        'description': 'balanced output for a nominal +4 dBu, 4 Vrms (+14.26 dBu) at 0 dBFS: 10.3 dB above nominal',
        'max_vrms': 4.0, 'nominal_dbu': 4.0, 'dynamic_range_db': 116.0},
    'studio_interface_16dbu': {
        'description': 'studio interface, +16 dBu (4.887 Vrms) at 0 dBFS',
        'max_vrms': DBU_REFERENCE_VRMS * 10 ** (16 / 20), 'nominal_dbu': None, 'dynamic_range_db': 118.0},
}
DEFAULT_PRESET, DEFAULT_DYNAMIC_RANGE_DB = 'consumer_2vrms', 112.0

VOLTAGE_VRMS, LEVEL_DBU, CUT_DB = (1e-6, 100.0), (-60.0, 40.0), (-200.0, 0.0)
MAX_DYNAMIC_RANGE_DB, AMP_GAIN_DB, MAX_SENSITIVITY_DB = 150.0, (0.0, 100.0), 130.0
MAX_IMPEDANCE_OHM, MAX_DISTANCE_M = 10_000.0, 1000.0
CLIP_TOLERANCE, SAME_LEVEL_DB = 1e-9, 0.01
UNDER_DRIVE_DB = -6.0
SAFE_CEILING_DB, NEAR_FULL_SCALE_DB = -1.0, -0.1
# Rules of thumb for the hiss at the listener: (below this level in dB SPL, risk).
HISS_LEVELS, HISS_WORST = ((10.0, 'inaudible'), (20.0, 'low'), (30.0, 'moderate')), 'audible'

DAC_CHANNELS, MIN_ZONES = (2, 18), 2
INPUTS = ('left', 'right')
MONO_SUM_DB = -6.0206                       # -20 * log10(2), rounded down: two full-scale inputs stay below 0 dBFS
MONO_SUM_LIMIT_DB, SUM_TOLERANCE = -6.0, 1e-9  # the tolerance is for the last digit of a float
TWEETER_HPF_HZ = (800.0, 20000.0)
# Roles in the order of the default channels. The tweeters are not on the first two channels, because a player without
# a configuration sends the full range there.
TOPOLOGY_ROLES = {
    'stereo': ('left', 'right'),
    '2.1': ('left', 'right', 'sub'),
    '2.2': ('left', 'right', 'sub_1', 'sub_2'),
    'biamp_2way': ('woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right'),
    'biamp_2way_sub': ('woofer_left', 'woofer_right', 'tweeter_left', 'tweeter_right', 'sub'),
    'multi_zone': None,                     # zone1_left, zone1_right, zone2_left, ...
}
TOPOLOGIES = tuple(TOPOLOGY_ROLES)

MAX_INPUT_BYTES = 4 * 1024 * 1024
SAFETY_RULE = ('Cuts only: no trim, pad, limiter ceiling or mixer gain above 0 dB, and no tweeter without a high-pass '
               'of at least 800 Hz.')

# Trouble with a file rather than with what was asked for.
RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})


class GainStagingError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.code = code


# ---- validation ----------------------------------------------------------------------------------
def _is_number(value):
    """A finite int or float; a bool is not a number, and an int too large for a float is not finite."""
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _within(value, limits):
    return _is_number(value) and limits[0] <= value <= limits[1]


def _is_index(value, count):
    return type(value) is int and 0 <= value < count


def _number(value, field, limits, unit=''):
    if not _within(value, limits):
        raise GainStagingError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _positive(value, field, high, unit):
    if not _is_number(value) or not 0 < value <= high:
        raise GainStagingError(f'{field}: must be a number above 0 and at most {high:g}{unit}')
    return float(value)


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise GainStagingError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _volts(value):
    """Nine significant digits: the noise is only microvolts."""
    return float(f'{value:.9g}')


def _round_down(value):
    """To 0.01 dB, so that a rounded cut is never too small."""
    return math.floor(value * 100 + 1e-7) / 100 + 0.0


# ---- units ---------------------------------------------------------------------------------------
def _db(ratio):
    return 20 * math.log10(ratio)


def _ratio(level_db):
    return 10 ** (level_db / 20)


def vrms_to_dbu(vrms):
    """Volts RMS as dBu; 0 dBu is sqrt(0.6), about 0.7746 Vrms."""
    if not _is_number(vrms) or vrms <= 0:
        raise GainStagingError('vrms: must be a finite number above 0')
    return _db(vrms) - _db(DBU_REFERENCE_VRMS)


def dbu_to_vrms(dbu):
    """dBu as volts RMS."""
    return DBU_REFERENCE_VRMS * _ratio(_number(dbu, 'dbu', DBU_RANGE, ' dBu'))


# ---- gain staging --------------------------------------------------------------------------------
def _dac_level(preset, vrms, dbu):
    """(preset or None, full-scale output in Vrms, where that came from)."""
    if preset is None and vrms is None and dbu is None:
        preset = DEFAULT_PRESET
    if preset is not None:
        _choice(preset, 'dac_preset', DAC_PRESETS)
    if vrms is not None:
        vrms = _number(vrms, 'dac_max_vrms', VOLTAGE_VRMS, ' Vrms')
    if dbu is not None:
        dbu = _number(dbu, 'dac_max_dbu', LEVEL_DBU, ' dBu')
    if vrms is not None and dbu is not None and abs(vrms_to_dbu(vrms) - dbu) > SAME_LEVEL_DB:
        raise GainStagingError(f'dac_max_vrms and dac_max_dbu: {vrms:g} Vrms is {vrms_to_dbu(vrms):.2f} dBu, not '
                               f'{dbu:g} dBu; give only one of them')
    if vrms is not None:
        return preset, vrms, 'dac_max_vrms'
    if dbu is not None:
        return preset, dbu_to_vrms(dbu), 'dac_max_dbu'
    return preset, DAC_PRESETS[preset]['max_vrms'], 'dac_preset'


def _hiss_risk(spl_db):
    return next((risk for below, risk in HISS_LEVELS if spl_db < below), HISS_WORST)


def analyze_gain_staging(dac_preset=None, dac_max_vrms=None, dac_max_dbu=None, dac_dynamic_range_db=None,
                         digital_trim_db=0.0, limiter_ceiling_db=-1.0, analog_pad_db=0.0,
                         amp_input_sensitivity_vrms=1.4, amp_gain_db=26.0, speaker_sensitivity_db_1w1m=88.0,
                         speaker_impedance_ohm=8.0, distance_m=2.5):
    """Whether the DAC overdrives the amplifier, and how loud its noise is at the listener. Nothing is applied.

    ``dac_max_vrms`` or ``dac_max_dbu`` win over the level of the preset. ``amp_input_sensitivity_vrms`` is the input
    that drives the amplifier to its rated power. The digital trim comes before the limiter, and the analog pad after
    the DAC: only the pad lowers the noise of the DAC. The noise is that of one channel, without the amplifier's own.
    """
    preset, peak, source = _dac_level(dac_preset, dac_max_vrms, dac_max_dbu)
    if dac_dynamic_range_db is None:
        dac_dynamic_range_db = DAC_PRESETS[preset]['dynamic_range_db'] if preset else DEFAULT_DYNAMIC_RANGE_DB
    dynamic_range = _positive(dac_dynamic_range_db, 'dac_dynamic_range_db', MAX_DYNAMIC_RANGE_DB, ' dB')
    trim = _number(digital_trim_db, 'digital_trim_db', CUT_DB, ' dB')
    ceiling = _number(limiter_ceiling_db, 'limiter_ceiling_db', CUT_DB, ' dBFS')
    pad = _number(analog_pad_db, 'analog_pad_db', CUT_DB, ' dB')
    sensitivity = _number(amp_input_sensitivity_vrms, 'amp_input_sensitivity_vrms', VOLTAGE_VRMS, ' Vrms')
    amp_gain = _number(amp_gain_db, 'amp_gain_db', AMP_GAIN_DB, ' dB')
    speaker = _positive(speaker_sensitivity_db_1w1m, 'speaker_sensitivity_db_1w1m', MAX_SENSITIVITY_DB, ' dB')
    impedance = _positive(speaker_impedance_ohm, 'speaker_impedance_ohm', MAX_IMPEDANCE_OHM, ' ohm')
    distance = _positive(distance_m, 'distance_m', MAX_DISTANCE_M, ' m')

    post_trim, post_limiter = peak * _ratio(trim + pad), peak * _ratio(min(trim, ceiling) + pad)
    overdrive = _db(post_trim / sensitivity)
    clips, under = post_trim > sensitivity * (1 + CLIP_TOLERANCE), overdrive < UNDER_DRIVE_DB

    dac_noise = peak * _ratio(-dynamic_range)
    pad_noise = dac_noise * _ratio(pad)
    amp_noise = pad_noise * _ratio(amp_gain)
    spl_1m = speaker + _db(amp_noise) - 10 * math.log10(impedance)  # 1 W is sqrt(impedance) volts
    spl_seat = spl_1m - _db(distance)
    risk = _hiss_risk(spl_seat)

    better_trim = min(0.0, _round_down(trim - overdrive)) if clips else trim
    better_ceiling = min(SAFE_CEILING_DB, better_trim, ceiling)  # a stricter ceiling may protect a speaker: keep it
    warnings, steps = [], []
    if clips:
        warnings.append(f'The DAC overdrives the amplifier input by {overdrive:.2f} dB: it clips from '
                        f'{-overdrive:.2f} dBFS up.')
        steps.append(f'Set the analog pad to {_round_down(pad - overdrive):.2f} dB. This also lowers the hiss.')
        steps.append(f'Or, without changing the pad, set the digital trim to {better_trim:.2f} dB and the limiter '
                     f'ceiling to {better_ceiling:.2f} dBFS. The hiss stays the same.')
    if under:
        warnings.append(f'The DAC stays {-overdrive:.2f} dB below what the amplifier needs for full power.')
        steps.append('For more level, first undo cuts (analog pad, then digital trim), then use a DAC with a higher '
                     'output or a more sensitive amplifier input. Do not add digital gain.')
    if ceiling > SAFE_CEILING_DB:
        steps.append(f'Set the limiter ceiling to {SAFE_CEILING_DB:g} dBFS or less.')
    if ceiling > NEAR_FULL_SCALE_DB:
        warnings.append(f'A limiter ceiling of {ceiling:g} dBFS leaves no room for peaks between the samples.')
    if risk in ('moderate', HISS_WORST):
        warnings.append(f'The DAC noise reaches about {spl_seat:.1f} dB SPL at the listener ({risk}).')
        steps.append('Against hiss, use an analog pad or less amplifier gain. A digital trim does not lower it.')
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False,
        'inputs': {
            'dac_preset': preset, 'dac_level_source': source, 'dac_max_vrms': _volts(peak),
            'dac_max_dbu': _tidy(vrms_to_dbu(peak)), 'dac_dynamic_range_db': dynamic_range, 'digital_trim_db': trim,
            'limiter_ceiling_db': ceiling, 'analog_pad_db': pad, 'amp_input_sensitivity_vrms': sensitivity,
            'amp_gain_db': amp_gain, 'speaker_sensitivity_db_1w1m': speaker, 'speaker_impedance_ohm': impedance,
            'distance_m': distance},
        'dac_output': {
            'peak_0dbfs_vrms': _volts(peak), 'peak_0dbfs_dbu': _tidy(vrms_to_dbu(peak)),
            'post_trim_vrms': _volts(post_trim), 'post_trim_dbu': _tidy(vrms_to_dbu(post_trim)),
            'post_limiter_vrms': _volts(post_limiter), 'post_limiter_dbu': _tidy(vrms_to_dbu(post_limiter))},
        'amp_interface': {
            'amp_input_sensitivity_vrms': sensitivity, 'amp_input_sensitivity_dbu': _tidy(vrms_to_dbu(sensitivity)),
            'overdrive_db': _tidy(overdrive), 'headroom_margin_db': _tidy(-overdrive),
            'clips_amp_before_0dbfs': clips, 'under_drives_amp': under,
            'digital_clip_point_dbfs': _tidy(min(0.0, -overdrive))},
        'noise_floor': {
            'dac_noise_vrms': _volts(dac_noise), 'post_pad_noise_vrms': _volts(pad_noise),
            'amp_output_noise_vrms': _volts(amp_noise), 'idle_spl_1m_db': _tidy(spl_1m),
            'idle_spl_listening_db': _tidy(spl_seat), 'hiss_risk': risk},
        'recommendations': {
            'recommended_digital_trim_db': better_trim, 'recommended_limiter_ceiling_db': better_ceiling,
            'remediation_steps': steps or ['No change is needed.']},
        'warnings': warnings}


# ---- channel matrix ------------------------------------------------------------------------------
def _is_tweeter(role):
    return 'tweeter' in role.lower()


def _is_sub(role):
    return role == 'sub' or role.startswith('sub_')


def _roles(topology, dac_channels, zone_count):
    if topology != 'multi_zone':
        if zone_count is not None:
            raise GainStagingError('multi_zone_count: is only for the topology multi_zone')
        roles = TOPOLOGY_ROLES[topology]
    else:
        zone_count = MIN_ZONES if zone_count is None else zone_count
        if type(zone_count) is not int or not MIN_ZONES <= zone_count <= DAC_CHANNELS[1] // 2:
            raise GainStagingError(f'multi_zone_count: must be a whole number from {MIN_ZONES} to '
                                   f'{DAC_CHANNELS[1] // 2}')
        roles = tuple(f'zone{zone + 1}_{side}' for zone in range(zone_count) for side in INPUTS)
    if len(roles) > dac_channels:
        raise GainStagingError(f'dac_channels: {topology} needs {len(roles)} channels, not {dac_channels}',
                               'insufficient_channels')
    return roles


def _role_dict(value, field, roles):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise GainStagingError(f'{field}: must be a dict')
    if any(not isinstance(role, str) or role not in roles for role in value):
        raise GainStagingError(f"{field}: has an unknown role; allowed: {', '.join(roles)}")
    return value


def _assign(channel_map, roles, dac_channels, index_base):
    """{role: 0-based channel}, in the order of the roles."""
    if channel_map is None:
        return {role: index for index, role in enumerate(roles)}
    channel_map = _role_dict(channel_map, 'channel_map', roles)
    missing = [role for role in roles if role not in channel_map]
    if missing:
        raise GainStagingError(f"channel_map: has no channel for {', '.join(missing)}")
    assigned, users = {}, {}
    for role in roles:
        channel = channel_map[role]
        if type(channel) is not int or not _is_index(channel - index_base, dac_channels):
            raise GainStagingError(f'channel_map: {role} must be a whole number from {index_base} to '
                                   f'{dac_channels - 1 + index_base} (index_base {index_base})', 'channel_out_of_range')
        if channel in users:
            raise GainStagingError(f'channel_map: {users[channel]} and {role} are both on channel {channel}',
                                   'channel_collision')
        users[channel], assigned[role] = role, channel - index_base
    return assigned


def _sources(role, trim_db):
    if _is_sub(role):
        return [{'channel': index, 'gain': _tidy(MONO_SUM_DB + trim_db)} for index in range(len(INPUTS))]
    return [{'channel': 0 if role.endswith('left') else 1, 'gain': trim_db}]


def plan_channel_matrix(topology='stereo', dac_channels=2, channel_map=None, channel_trims_db=None, index_base=0,
                        multi_zone_count=None, tweeter_hpf_hz=None):
    """Give every role of a topology its own DAC channel, and show that as a CamillaDSP mixer. Nothing is applied.

    ``channel_map`` is ``{role: channel}`` for every role, counted from ``index_base`` (0 or 1); without it, the roles
    take the first channels in order. The result counts from 0. Every zone of ``multi_zone`` plays the same two inputs.

    ``tweeter_hpf_hz`` only states the high-pass that protects the tweeters. The mixer does not contain it.
    """
    _choice(topology, 'topology', TOPOLOGIES)
    if type(dac_channels) is not int or not _within(dac_channels, DAC_CHANNELS):
        raise GainStagingError('dac_channels: must be a whole number from {} to {}'.format(*DAC_CHANNELS))
    if type(index_base) is not int or index_base not in (0, 1):
        raise GainStagingError('index_base: must be 0 or 1')
    roles = _roles(topology, dac_channels, multi_zone_count)
    assigned = _assign(channel_map, roles, dac_channels, index_base)
    trims = {role: _number(trim, f'channel_trims_db: {role}', CUT_DB, ' dB')
             for role, trim in _role_dict(channel_trims_db, 'channel_trims_db', roles).items()}
    if tweeter_hpf_hz is not None:
        tweeter_hpf_hz = _number(tweeter_hpf_hz, 'tweeter_hpf_hz', TWEETER_HPF_HZ, ' Hz')

    channels = []
    for role, channel in assigned.items():
        trim, tweeter = trims.get(role, 0.0), _is_tweeter(role)
        channels.append({
            'role': role, 'dac_channel_0based': channel, 'dac_channel_1based': channel + 1, 'trim_db': trim,
            'is_tweeter': tweeter, 'is_subwoofer': _is_sub(role), 'tweeter_protection_required': tweeter,
            'min_hpf_hz': TWEETER_HPF_HZ[0] if tweeter else None, 'sources': _sources(role, trim)})
    tweeters = [entry['dac_channel_0based'] for entry in channels if entry['is_tweeter']]
    warning, warnings = None, []
    if tweeters:
        warning = (f'Tweeters on DAC channels {_listed(tweeters)} (counted from 0): each needs a high-pass of at least '
                   f'{TWEETER_HPF_HZ[0]:g} Hz before anything is played. The mixer preview does not contain one.')
        warnings.append(warning)
    elif tweeter_hpf_hz is not None:
        warnings.append(f'tweeter_hpf_hz has no use here: {topology} has no tweeter channel.')
    unused = sorted(set(range(dac_channels)) - set(assigned.values()))
    if unused:
        warnings.append(f'Not used and silent, counted from 0: DAC channel {_listed(unused)}.')
    mixer = f'gain_staging_{topology}'
    return {
        'schema_version': SCHEMA_VERSION, 'applied': False, 'topology': topology, 'dac_channels': dac_channels,
        'index_base': 0, 'channel_indexing': '0-based', 'tweeter_hpf_hz': tweeter_hpf_hz, 'channels': channels,
        'tweeter_protection': {
            'required': bool(tweeters), 'min_hpf_hz': TWEETER_HPF_HZ[0] if tweeters else None,
            'tweeter_channels': tweeters, 'warning': warning},
        'camilladsp_preview': {
            'applied': False, 'mixer_name': mixer,
            'mixers': {mixer: {
                'description': f'{topology}: 2 inputs to {len(channels)} of {dac_channels} DAC channels, cuts only',
                'channels': {'in': len(INPUTS), 'out': dac_channels},
                'mapping': [{'dest': entry['dac_channel_0based'],
                             'sources': [dict(source) for source in entry['sources']]} for entry in channels]}}},
        'warnings': warnings}


def _listed(channels):
    return ', '.join(map(str, channels))


# ---- audit ---------------------------------------------------------------------------------------
MAX_DEPTH, MAX_NODES, MAX_FINDINGS = 32, 100_000, 100
MAX_PATH, SAFE_KEY = 160, re.compile(r'[A-Za-z0-9_]{1,40}')  # what a message may repeat of a plan
STATED_TOLERANCE = 1e-6                     # relative; the voltages in a report are rounded
STATED_TOLERANCE_DB = _db(1 + STATED_TOLERANCE)
CHECKS = ('structure', 'finite_numbers', 'not_applied', 'zero_gain', 'limiter_ceiling', 'amp_clipping',
          'channel_assignment', 'mono_sum', 'tweeter_protection')
ANALYSIS_CHECKS, MATRIX_CHECKS = CHECKS[4:6], CHECKS[6:]
CUT_KEYS = ('digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db', 'trim_db', 'gain', 'gain_db', 'max_gain_db',
            'recommended_digital_trim_db', 'recommended_limiter_ceiling_db')
TRIM_DICTS = ('channel_trims_db', 'channel_trims')
SECTIONS = ('analysis', 'matrix')           # as printed with --json, or both in one plan
ANALYSIS_PARTS = ('inputs', 'dac_output', 'amp_interface')
ANALYSIS_KEYS = (*ANALYSIS_PARTS, 'digital_trim_db', 'limiter_ceiling_db', 'analog_pad_db', 'post_trim_vrms',
                 'clips_amp_before_0dbfs')
# Any of these makes a dict an analysis, wherever it is in a plan.
LEVEL_KEYS = ('dac_output', 'amp_interface', 'dac_max_vrms', 'dac_max_dbu', 'peak_0dbfs_vrms', 'peak_0dbfs_dbu',
              'post_trim_vrms', 'post_trim_dbu', 'amp_input_sensitivity_vrms', 'amp_input_sensitivity_dbu',
              'clips_amp_before_0dbfs', 'overdrive_db', 'headroom_margin_db', 'digital_clip_point_dbfs')
MATRIX_KEYS = ('channels', 'camilladsp_preview', 'topology', 'dac_channels', 'tweeter_protection')
KNOWN_ROLES = frozenset(role for roles in TOPOLOGY_ROLES.values() if roles for role in roles)
ZONE_ROLE = re.compile(r'zone[1-9]_(left|right)')
DBU_RANGE = (-1000.0, 1000.0)              # what dbu_to_vrms converts


def _is_cut(value):
    return _is_number(value) and value <= 0


def _is_tweeter_hpf(value):
    return _within(value, TWEETER_HPF_HZ)


def _has_levels(value):
    """Whether this is an analysis, or enough of one to say how the DAC drives the amplifier."""
    inputs = value.get('inputs')
    return any(key in value or isinstance(inputs, dict) and key in inputs for key in LEVEL_KEYS)


def _has_sources(value):
    """Whether this says which inputs an output plays, as an entry of a mixer mapping or of a channel list does."""
    if 'sources' not in value:
        return False
    sources = value['sources']
    if isinstance(sources, dict):
        sources = list(sources.values())
    return 'dest' in value or isinstance(sources, (list, tuple)) and any(
        isinstance(source, dict) and ('channel' in source or 'gain' in source) for source in sources)


def _at(where, key):
    """The place of ``key`` for a message. The plan may come from a stranger: a key that is not a plain name is not
    repeated, and a long path is cut."""
    at = f'{where}.{key}' if where else key
    if not isinstance(key, str) or not SAFE_KEY.fullmatch(key):
        at = f'{where}.<key>' if where else '<key>'
    return at if len(at) <= MAX_PATH else f'{at[:MAX_PATH - 3]}...'


class _Audit:
    def __init__(self):
        self.violations, self.warnings, self.failed, self.nodes = [], [], set(), 0
        self.applicable = set(CHECKS[:4])
        self.analyses, self.routes = [], []     # (value, place) of all that the sweep finds
        self.checked = set()                    # the id() of those that were checked as part of a section

    def fail(self, check, message):
        self.failed.add(check)
        if len(self.violations) < MAX_FINDINGS and message not in self.violations:
            self.violations.append(message)

    def cut(self, value, at):
        if not _is_cut(value):
            self.fail('zero_gain', f'{at}: must be a finite number of at most 0 dB')

    def sweep(self, value, where='', depth=0, part=False):
        """Check every gain, every ``applied`` and every number, wherever it is: somebody may copy it.

        Analyses and mixer sources are only collected, for ``strays``. ``part`` is true for a part of an analysis.
        """
        self.nodes += 1
        if depth > MAX_DEPTH or self.nodes > MAX_NODES:
            raise ValueError('too deep or too large')
        if isinstance(value, dict):
            whole = _has_levels(value) and not (part and not any(key in value for key in ANALYSIS_PARTS))
            if whole:
                self.analyses.append((value, f'{where}.' if where else ''))
            if _has_sources(value):
                self.routes.append((value['sources'], _at(where, 'sources')))
            for key, item in value.items():
                at = _at(where, key)
                if key in CUT_KEYS:
                    self.cut(item, at)
                elif key in TRIM_DICTS and item is not None:
                    for role, trim in item.items() if isinstance(item, dict) else [('', None)]:
                        self.cut(trim, _at(at, role))
                elif key == 'scale' and item not in (None, 'dB'):
                    self.fail('zero_gain', f'{at}: must be dB; a linear gain cannot be compared with 0 dB')
                elif key == 'applied' and item is not False:
                    self.fail('not_applied', f'{at}: must be false; a plan is only a preview')
                elif key == 'tweeter_hpf_hz' and item is not None and not _is_tweeter_hpf(item):
                    self.applicable.add('tweeter_protection')
                    self.fail('tweeter_protection', '{}: must be a number from {:g} to {:g} Hz'.format(
                        at, *TWEETER_HPF_HZ))
                self.sweep(item, at, depth + 1, whole and key in ANALYSIS_PARTS)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                self.sweep(item, f'{where}[{index}]', depth + 1)
        elif type(value) in (int, float) and not _is_number(value):
            self.fail('finite_numbers', f'{where}: is not a finite number')

    def strays(self):
        """Check the analyses and mixer sources outside the usual places: somebody may copy them too."""
        for section, at in self.analyses:
            if id(section) not in self.checked:
                self.levels(section, at)
        for sources, at in self.routes:
            if id(sources) not in self.checked:
                self.applicable.add('mono_sum')
                self.sources(sources, at, DAC_CHANNELS[1])  # such a mixer may come after another one

    def not_applied(self, section, at):
        if 'applied' not in section:
            self.fail('not_applied', f'{at}applied: is missing; it must be false')

    # ---- analysis
    def analysis(self, section, at):
        self.not_applied(section, at)
        self.levels(section, at)

    def levels(self, section, at):
        self.checked.add(id(section))
        self.applicable.update(ANALYSIS_CHECKS)
        parts = [section]
        for name in ANALYSIS_PARTS:
            if isinstance(section.get(name), dict):
                parts.append(section[name])
            elif name in section:
                self.fail('structure', f'{at}{name}: must be a dict')

        def stated(*keys):
            return [part[key] for part in parts for key in keys if key in part]

        ceilings = stated('limiter_ceiling_db')
        if not ceilings:
            self.fail('limiter_ceiling', f'{at}limiter_ceiling_db: is missing')
        for ceiling in ceilings:
            if not _is_cut(ceiling):
                self.fail('limiter_ceiling', f'{at}limiter_ceiling_db: must be a finite number of at most 0 dBFS')
            elif ceiling > NEAR_FULL_SCALE_DB:
                self.warnings.append(f'{at}limiter_ceiling_db: {ceiling:g} dBFS leaves no room for peaks between the '
                                     f'samples; use {SAFE_CEILING_DB:g} dBFS or less.')
        self.clipping(stated, at)

    def clipping(self, stated, at):
        """Of values that contradict each other, the worst one counts."""
        if any(flag is not False for flag in stated('clips_amp_before_0dbfs')):
            self.fail('amp_clipping', f'{at}clips_amp_before_0dbfs: must be false; use an analog pad or a digital trim')
        for key, sign in (('overdrive_db', 1), ('headroom_margin_db', -1), ('digital_clip_point_dbfs', -1)):
            for value in stated(key):
                if value is not None and not (_is_number(value) and sign * value <= STATED_TOLERANCE_DB):
                    self.fail('amp_clipping', f"{at}{key}: must be a number of at {'most' if sign > 0 else 'least'} "
                                              '0 dB; anything else means that the amplifier input clips')
        limits, levels = stated('amp_input_sensitivity_vrms'), stated('post_trim_vrms')
        limits_dbu = stated('amp_input_sensitivity_dbu')
        peaks = stated('dac_max_vrms', 'peak_0dbfs_vrms')
        peaks_dbu, levels_dbu = stated('dac_max_dbu', 'peak_0dbfs_dbu'), stated('post_trim_dbu')
        cuts = [stated(key) for key in ('digital_trim_db', 'analog_pad_db')]
        if not all(_is_number(volts) and volts > 0 for volts in limits + levels + peaks):
            self.fail('amp_clipping', f'{at}voltages: must be finite numbers above 0')
            return
        if not all(_within(level, DBU_RANGE) for level in limits_dbu + peaks_dbu + levels_dbu):
            self.fail('amp_clipping', '{}levels in dBu: must be numbers from {:g} to {:g}'.format(at, *DBU_RANGE))
            return
        limits += map(dbu_to_vrms, limits_dbu)
        peaks += map(dbu_to_vrms, peaks_dbu)
        levels += map(dbu_to_vrms, levels_dbu)
        if peaks and all(_is_cut(value) for values in cuts for value in values):
            levels.append(max(peaks) * _ratio(sum(max(values, default=0.0) for values in cuts)))
        if not limits or not levels:
            self.fail('amp_clipping', f'{at}amplifier input: cannot be checked without the DAC level and '
                                      'amp_input_sensitivity_vrms or amp_input_sensitivity_dbu')
        elif max(levels) > min(limits) * (1 + STATED_TOLERANCE):
            self.fail('amp_clipping', f'{at}amplifier input: the DAC delivers up to {max(levels):.4g} Vrms, but the '
                                      f'input takes {min(limits):.4g} Vrms; use an analog pad or a digital trim')

    # ---- matrix
    def matrix(self, section, at):
        self.applicable.update(MATRIX_CHECKS)
        self.not_applied(section, at)
        count = section.get('dac_channels')
        if type(count) is not int or not _within(count, DAC_CHANNELS):
            self.fail('channel_assignment', '{}dac_channels: must be a whole number from {} to {}'.format(
                at, *DAC_CHANNELS))
            count = DAC_CHANNELS[1]
        used = self.channels(section, at, count)
        preview = section.get('camilladsp_preview')
        if preview is None:
            self.warnings.append(f'{at}camilladsp_preview: is missing, so no mixer was checked.')
        elif not isinstance(preview, dict) or not isinstance(preview.get('mixers'), dict) or not preview['mixers']:
            self.fail('structure', f'{at}camilladsp_preview: must be a dict with mixers')
        else:
            self.not_applied(preview, f'{at}camilladsp_preview.')
            for name, mixer in preview['mixers'].items():
                self.mixer(mixer, _at(f'{at}camilladsp_preview.mixers', name), count, used)

    def channels(self, section, at, count):
        """The DAC channels in use, or None if they cannot be told."""
        channels = section.get('channels')
        if not isinstance(channels, (list, tuple)) or not channels:
            self.fail('structure', f'{at}channels: must be a list of channels')
            self.fail('tweeter_protection', f'{at}channels: without them, the tweeters are not known')
            return None
        used, roles, tweeters, floors, unknown, good = set(), set(), set(), [], False, True
        highpasses = []
        for index, entry in enumerate(channels):
            where = f'{at}channels[{index}]'
            if not isinstance(entry, dict):
                self.fail('structure', f'{where}: must be a dict')
                good = False
                continue
            role, channel = entry.get('role'), entry.get('dac_channel_0based')
            if not isinstance(role, str) or not role.strip() or role in roles:
                self.fail('structure', f'{where}.role: must be a name that is used once')
                role = ''
            roles.add(role)
            if self.destination(channel, f'{where}.dac_channel_0based', count, used):
                label = entry.get('dac_channel_1based', channel + 1)
                if type(label) is not int or label != channel + 1:
                    self.fail('channel_assignment', f'{where}.dac_channel_1based: does not match dac_channel_0based')
            else:
                good = False
            if entry.get('is_tweeter', False) is not False or _is_tweeter(role):
                tweeters.add(channel if _is_index(channel, count) else None)
                floors.append(entry.get('min_hpf_hz'))
                highpasses.append(entry.get('tweeter_hpf_hz'))
                if entry.get('tweeter_protection_required') is not True or not _is_tweeter_hpf(entry.get('min_hpf_hz')):
                    self.fail('tweeter_protection', f'{where}: a tweeter must have tweeter_protection_required and a '
                                                    'min_hpf_hz from {:g} to {:g}'.format(*TWEETER_HPF_HZ))
            elif role not in KNOWN_ROLES and not ZONE_ROLE.fullmatch(role):
                unknown = True
            if 'sources' in entry:
                self.sources(entry['sources'], f'{where}.sources', len(INPUTS))
        self.topology(section, at, roles, unknown)
        self.protection(section, at, tweeters, floors, highpasses)
        return used if good else None

    def topology(self, section, at, roles, unknown):
        topology = section.get('topology')
        if topology is None:
            if unknown:  # it could be a horn or another name for a tweeter
                self.fail('tweeter_protection', f'{at}channels: without a topology, every role must be one the planner '
                                                'uses, or be marked with is_tweeter')
            return
        if not isinstance(topology, str) or topology not in TOPOLOGIES:
            self.fail('structure', f"{at}topology: must be one of {', '.join(TOPOLOGIES)}")
        elif TOPOLOGY_ROLES[topology] and roles != set(TOPOLOGY_ROLES[topology]):
            self.fail('structure', f"{at}channels: {topology} has the roles {', '.join(TOPOLOGY_ROLES[topology])}")
        elif topology == 'multi_zone' and not all(map(ZONE_ROLE.fullmatch, roles)):
            self.fail('structure', f'{at}channels: multi_zone has the roles zone1_left, zone1_right and so on')

    def protection(self, section, at, tweeters, floors, highpasses):
        """``floors`` and ``highpasses`` are what the tweeter channels state themselves. The highest floor counts."""
        protection = section.get('tweeter_protection')
        floor = max(filter(_is_tweeter_hpf, floors), default=TWEETER_HPF_HZ[0])
        highpasses = [*highpasses, section.get('tweeter_hpf_hz')]
        if isinstance(protection, dict):
            stated = protection.get('min_hpf_hz')
            if _is_tweeter_hpf(stated):
                if stated < floor * (1 - STATED_TOLERANCE):
                    self.fail('tweeter_protection', f'{at}tweeter_protection.min_hpf_hz: {stated:g} Hz is below the '
                                                    f'{floor:g} Hz that a tweeter channel needs')
                floor = max(floor, stated)
            highpasses.append(protection.get('tweeter_hpf_hz'))
        for highpass in filter(_is_tweeter_hpf, highpasses):  # the sweep reports what is outside the range
            if highpass < floor * (1 - STATED_TOLERANCE):
                self.fail('tweeter_protection', f'{at}tweeter_hpf_hz: {highpass:g} Hz is below the min_hpf_hz of '
                                                f'{floor:g} Hz')
        if tweeters and protection is not None:
            listed = protection.get('tweeter_channels') if isinstance(protection, dict) else None
            if not isinstance(listed, (list, tuple)) or protection.get('required') is not True \
                    or not _is_tweeter_hpf(protection.get('min_hpf_hz')) \
                    or not tweeters <= {channel for channel in listed if _is_index(channel, DAC_CHANNELS[1])}:
                self.fail('tweeter_protection', f'{at}tweeter_protection: must be required for every tweeter channel, '
                                                'with a min_hpf_hz from {:g} to {:g}'.format(*TWEETER_HPF_HZ))
        if tweeters and section.get('tweeter_hpf_hz') is None:
            self.warnings.append(f'{at}tweeter_hpf_hz: is not stated. Set a high-pass of at least '
                                 f'{floor:g} Hz for the tweeters before anything is played.')

    def destination(self, channel, at, count, used):
        if not _is_index(channel, count):
            self.fail('channel_assignment', f'{at}: must be a whole number from 0 to {count - 1}')
            return False
        if channel in used:
            self.fail('channel_assignment', f'{at}: DAC channel {channel} is used twice')
            return False
        used.add(channel)
        return True

    def mixer(self, mixer, at, count, expected):
        mapping = mixer.get('mapping') if isinstance(mixer, dict) else None
        if not isinstance(mapping, (list, tuple)) or not mapping:
            self.fail('structure', f'{at}.mapping: must be a list of destinations')
            return
        size, used, good = mixer.get('channels'), set(), True
        if size != {'in': len(INPUTS), 'out': count} or any(type(number) is not int for number in size.values()):
            self.fail('channel_assignment', f'{at}.channels: must be {len(INPUTS)} in and {count} out')
        for index, entry in enumerate(mapping):
            where = f'{at}.mapping[{index}]'
            if not isinstance(entry, dict):
                self.fail('structure', f'{where}: must be a dict')
                good = False
                continue
            good = self.destination(entry.get('dest'), f'{where}.dest', count, used) and good
            self.sources(entry.get('sources'), f'{where}.sources', len(INPUTS))
        if good and expected is not None and used != expected:
            self.fail('channel_assignment', f'{at}.mapping: does not use the same DAC channels as the channel list')

    def sources(self, sources, at, inputs):
        """The inputs of one output. A sum must stay below full scale even if all of them are the same signal."""
        self.checked.add(id(sources))
        if not isinstance(sources, (list, tuple)) or not sources \
                or not all(isinstance(source, dict) and _is_index(source.get('channel'), inputs) for source in sources):
            self.fail('structure', f'{at}: must be a list of sources with a channel from 0 to {inputs - 1}')
            return
        gains = [source.get('gain', 0.0) for source in sources]  # CamillaDSP takes a missing gain as 0 dB
        if len(gains) < 2:
            return
        if not all(_is_number(gain) and gain <= MONO_SUM_LIMIT_DB for gain in gains):
            self.fail('mono_sum', f'{at}: every gain of a sum must be at most {MONO_SUM_LIMIT_DB:g} dB')
        elif math.fsum(map(_ratio, gains)) > 1 + SUM_TOLERANCE:
            self.fail('mono_sum', f'{at}: together the sources can exceed 0 dBFS; two equal ones need '
                                  f'{MONO_SUM_DB:g} dB each')

    def plan(self, plan):
        self.sweep(plan)
        found = []
        for name in SECTIONS:
            if isinstance(plan.get(name), dict):
                found.append((plan[name], f'{name}.'))
            elif name in plan:
                self.fail('structure', f'{name}: must be a dict')
        found.append((plan, ''))  # the plan itself, or what is next to its sections
        for section, at in found:
            is_analysis, is_matrix = (any(key in section for key in keys) for keys in (ANALYSIS_KEYS, MATRIX_KEYS))
            if is_analysis:
                self.analysis(section, at)
            if is_matrix:
                self.matrix(section, at)
            if not is_analysis and not is_matrix and (at or len(found) == 1):
                self.not_applied(section, at)
                self.fail('structure', f"{at or 'the plan'}: is neither a gain staging analysis nor a channel matrix")
        self.strays()


def audit_gain_staging_plan(plan):
    """Check a plan against the fixed limits: ``{'ok', 'applied', 'checks', 'violations', 'warnings'}``.

    The plan may be the result of ``analyze_gain_staging`` or ``plan_channel_matrix``, both as
    ``{'analysis': ..., 'matrix': ...}``, or come from anywhere else. Clipping is worked out again from the levels, and
    an analysis or a mixer is checked wherever it is in the plan.
    This never raises: what cannot be read is a violation. ``checks`` lists for each group of limits whether it passed;
    one with ``applicable`` false had nothing to look at.
    """
    audit = _Audit()
    try:
        if isinstance(plan, dict):
            audit.plan(plan)
        else:
            audit.failed.update(CHECKS)
            audit.violations.append('the plan must be a dict')
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        audit.failed.update(CHECKS)
        audit.violations.append(f'the plan could not be read completely ({type(error).__name__})')
    applicable = audit.applicable | audit.failed
    return {'ok': not audit.violations, 'applied': False,
            'checks': [{'name': name, 'ok': name not in audit.failed, 'applicable': name in applicable}
                       for name in CHECKS],
            'violations': list(dict.fromkeys(audit.violations))[:MAX_FINDINGS],
            'warnings': list(dict.fromkeys(audit.warnings))[:MAX_FINDINGS]}


# ---- command line --------------------------------------------------------------------------------
ANALYZE_OPTIONS = {
    'dac_preset': 'dac_preset', 'dac_vrms': 'dac_max_vrms', 'dac_dbu': 'dac_max_dbu',
    'dac_dynamic_range_db': 'dac_dynamic_range_db', 'digital_trim_db': 'digital_trim_db',
    'limiter_ceiling_db': 'limiter_ceiling_db', 'analog_pad_db': 'analog_pad_db',
    'amp_sensitivity': 'amp_input_sensitivity_vrms', 'amp_gain_db': 'amp_gain_db',
    'speaker_sensitivity': 'speaker_sensitivity_db_1w1m', 'speaker_impedance': 'speaker_impedance_ohm',
    'distance_m': 'distance_m'}
MATRIX_OPTIONS = ('topology', 'dac_channels', 'index_base', 'multi_zone_count')


def error_payload(error):
    """{'code', 'message'} of a GainStagingError."""
    return {'code': error.code, 'message': str(error)}


def _read(text, option):
    """The JSON value of an option: the text itself if it starts like an object or a list, otherwise a file."""
    if text.lstrip().startswith(('{', '[')):
        try:
            return json.loads(text)
        except (ValueError, RecursionError):
            raise GainStagingError(f'{option}: not valid JSON', 'invalid_json') from None
    try:
        return read_json_file(text, option, MAX_INPUT_BYTES)
    except TargetCurveError as error:
        raise GainStagingError(str(error), error.code) from None


def run_action(action, args):
    """The JSON-ready report of one ``garage-audio gain-staging`` action, or GainStagingError."""
    if action == 'audit':
        return audit_gain_staging_plan(_read(args.plan_json, '--plan-json'))
    names = ANALYZE_OPTIONS if action == 'analyze' else {name: name for name in MATRIX_OPTIONS}
    options = {field: getattr(args, name) for name, field in names.items() if getattr(args, name) is not None}
    if action == 'analyze':
        return {'ok': True, 'analysis': analyze_gain_staging(**options)}
    if args.map_json is not None:
        options['channel_map'] = _read(args.map_json, '--map-json')
    if args.trims_json is not None:
        options['channel_trims_db'] = _read(args.trims_json, '--trims-json')
    matrix = plan_channel_matrix(**options)
    return {'ok': audit_gain_staging_plan(matrix)['ok'], 'matrix': matrix}


def _format_analysis(report):
    given, dac, amp, noise = (report[key] for key in ('inputs', 'dac_output', 'amp_interface', 'noise_floor'))
    source = given['dac_preset'] if given['dac_level_source'] == 'dac_preset' else 'given level'
    margin = amp['headroom_margin_db']
    if amp['clips_amp_before_0dbfs']:
        verdict = f"CLIPS from {amp['digital_clip_point_dbfs']:.2f} dBFS up ({-margin:.2f} dB too much)"
    else:
        verdict = f'no clipping, {margin:.2f} dB of margin' + (' (under-driven)' if amp['under_drives_amp'] else '')
    yield 'Gain staging analysis. Nothing was applied.'
    yield f"  DAC at 0 dBFS    {dac['peak_0dbfs_vrms']:.3f} Vrms ({dac['peak_0dbfs_dbu']:+.2f} dBu), {source}"
    yield (f"  After trim, pad  {dac['post_trim_vrms']:.3f} Vrms ({dac['post_trim_dbu']:+.2f} dBu), digital trim "
           f"{given['digital_trim_db']:g} dB, analog pad {given['analog_pad_db']:g} dB")
    yield (f"  After limiter    {dac['post_limiter_vrms']:.3f} Vrms ({dac['post_limiter_dbu']:+.2f} dBu), ceiling "
           f"{given['limiter_ceiling_db']:g} dBFS")
    yield (f"  Amplifier input  {amp['amp_input_sensitivity_vrms']:.3f} Vrms "
           f"({amp['amp_input_sensitivity_dbu']:+.2f} dBu) for full power: {verdict}")
    yield (f"  DAC noise        {noise['idle_spl_1m_db']:.1f} dB SPL at 1 m, {noise['idle_spl_listening_db']:.1f} dB "
           f"SPL at {given['distance_m']:g} m: {noise['hiss_risk']}")
    advice = report['recommendations']
    yield (f"Recommended: digital trim {advice['recommended_digital_trim_db']:.2f} dB, limiter ceiling "
           f"{advice['recommended_limiter_ceiling_db']:.2f} dBFS")
    yield from (f'  - {step}' for step in advice['remediation_steps'])


def _format_matrix(report):
    yield (f"Channel matrix {report['topology']} on a DAC with {report['dac_channels']} channels. Nothing was "
           'applied.')
    width = max(len(entry['role']) for entry in report['channels'])
    for entry in report['channels']:
        inputs = ' + '.join(f"{INPUTS[source['channel']]} {source['gain']:.2f} dB" for source in entry['sources'])
        yield (f"  {entry['role']:<{width}}  DAC channel {entry['dac_channel_0based']} (output "
               f"{entry['dac_channel_1based']} counted from 1), from {inputs}"
               + (f", needs a high-pass of at least {entry['min_hpf_hz']:g} Hz" if entry['is_tweeter'] else ''))


def format_report(action, report):
    """The text the command line prints for a report of ``run_action``."""
    if action == 'audit':
        lines = [f"Safety audit: {'passed' if report['ok'] else 'FAILED'}",
                 *(f'  - {text}' for text in report['violations'])]
    elif action == 'analyze':
        report = report['analysis']
        lines = [*_format_analysis(report)]
    else:
        lines = [f"Safety audit: {'passed' if report['ok'] else 'FAILED'}"]
        report = report['matrix']
        lines = [*_format_matrix(report), *lines]
    return '\n'.join([*lines, *(f'Warning: {text}' for text in report['warnings']), SAFETY_RULE])
