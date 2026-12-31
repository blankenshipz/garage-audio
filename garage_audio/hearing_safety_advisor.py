"""Hearing conservation, noise dose and safe listening duration advisor for garages and workshops (stdlib).

``audit_hearing_safety(...)`` judges one day: either one session, or ``segments`` such as 30 min at the table saw and
180 min of music with a fan on. It returns a frozen ``HearingSafetyReport``; ``to_dict()`` is plain JSON. The parts are
also there on their own: ``niosh_allowed_hours``, ``niosh_dose_pct``, ``niosh_twa_dba``, the same for ``osha_pel_`` and
``osha_al_``, ``who_weekly_pct``, ``combine_spl_db``, ``derate_nrr``, ``plan_limiter``, ``clamp_limiter``,
``assert_cut_only`` and ``list_presets``.

Every invalid value raises ``HearingSafetyAdvisorError``, a ``ValueError`` whose message starts with the name of the
parameter. Bools, NaN, infinities and texts are no numbers.

Dose, with the level L in dBA at the ear and T in hours. Dose = 100 * T / T_max, and the segments add up:

* NIOSH REL: T_max = 8 / 2^((L - 85) / 3). TWA-8h = 85 + 3 log2(dose / 100), and never below
  0 dBA, which is also the value for no dose.
* OSHA PEL (29 CFR 1910.95): T_max = 8 / 2^((L - 90) / 5) from 90 dBA; below 90 dBA nothing counts.
* OSHA action level: T_max = 8 / 2^((L - 85) / 5) from 80 dBA; below 80 dBA nothing counts.
* WHO recreational listening: 80 dBA for 40 hours a week, 3 dB exchange rate. It is only reported, never judged.

Levels:

* Sum of sources = 10 log10(sum of 10^(L / 10)). Music and ambient noise of a segment are added like this.
* Level at the ear = that sum - attenuation of the hearing protection, and never below 0 dBA.
* An ambient preset also brings a typical peak level, which counts unless ``peak_spl_db`` is given.

Hearing protection, from the NRR of the label:

* ``osha``, the default: max(0, (NRR - 7) / 2).
* ``niosh``: NRR * 0.75 for an ``earmuff``, 0.50 for a ``formable_earplug``, 0.30 for a ``premolded_earplug``.
* ``dual``, an earplug under an earmuff: the higher derated value of the two + 5 dB. ``nrr`` is the earmuff and
  ``nrr_earplug`` the formable earplug, if it is known. The 5 dB do not count if both derate to 0 dB.
* The NIOSH factors are meant for dBC levels. For dBA levels NIOSH takes off another 7 dB, which this does not, so
  ``niosh`` can promise up to 7 dB too much. ``osha`` has the 7 dB in it.

Playback:

* The play cap of Garage Audio is 240 min. All advice on music is for the first 240 min of it; the ambient noise of
  the remaining time still counts.
* The highest safe music level is the one of the loudest playback segment, with all others turned up or down by the
  same dB, as one volume control does. It keeps the NIOSH dose of the whole day below 100 % (``dose_100``) or 50 %
  (``dose_50``) and the level at the ear at 100 dBA or less. ``exact_`` values are on the limit, and the others are
  rounded to 0.1 dB on the safe side of it.
* A change of volume is only ever a cut, 0 dB or less. The limiter ceiling goes down by the same dB, inside -12.0 to
  -0.1 dBFS. If that is not enough, ``remaining_cut_db`` is for the amplifier.

Judgement:

* ``fail``: NIOSH dose or OSHA PEL dose from 100 %, more than 100 dBA at the ear, or a peak from 140 dB.
* ``warn``: NIOSH dose from 50 %, OSHA action level dose from 100 %, more than 85 dBA at the ear, a peak from 130 dB,
  or more than 240 min of playback.
* Peaks are judged without credit for hearing protection.

Limits, all inclusive: music and ambient 0 to 140 dBA, peak 0 to 194 dB, NRR 0 to 40 dB, limiter -12.0 to -0.1 dBFS,
duration 0.01 to 1440 min, also for the whole day, and 1 to 100 segments.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
import argparse
import dataclasses
import json
import math
import sys

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed, and the unit.
LIMITS = {
    'music_spl_dba': (0.0, 140.0, 'dBA'), 'ambient_spl_dba': (0.0, 140.0, 'dBA'), 'peak_spl_db': (0.0, 194.0, 'dB'),
    'level_dba': (-300.0, 300.0, 'dBA'), 'duration_min': (0.01, 1440.0, 'min'), 'hours': (0.0, 168.0, 'h'),
    'dose_pct': (0.0, 1e100, '%'), 'nrr': (0.0, 40.0, 'dB'), 'nrr_earplug': (0.0, 40.0, 'dB'),
    'limiter_dbfs': (-12.0, -0.1, 'dBFS'), 'cut_db': (-300.0, 0.0, 'dB'), 'gain_db': (-140.0, 140.0, 'dB')}
MAX_SEGMENTS, MAX_DAY_MIN, MAX_LABEL = 100, 1440.0, 80

SHIFT_HOURS = 8.0
NIOSH_LEVEL_DBA, NIOSH_EXCHANGE_DB = 85.0, 3.0
OSHA_PEL_LEVEL_DBA, OSHA_AL_LEVEL_DBA, OSHA_EXCHANGE_DB = 90.0, 85.0, 5.0
OSHA_PEL_THRESHOLD_DBA, OSHA_AL_THRESHOLD_DBA = 90.0, 80.0
WHO_LEVEL_DBA, WHO_HOURS, WHO_EXCHANGE_DB = 80.0, 40.0, 3.0

# Judgements.
DOSE_FAIL_PCT, DOSE_WARN_PCT = 100.0, 50.0                  # exactly on it counts
LEVEL_FAIL_DBA, LEVEL_WARN_DBA = 100.0, 85.0                # exactly on it does not count
PEAK_FAIL_DB, PEAK_WARN_DB = 140.0, 130.0                   # exactly on it counts

# The hard bounds of Garage Audio; audio_device.LIMITER_DB is equal.
MAX_PLAYBACK_DURATION_MIN = 240.0
MAX_GAIN_DB = 0.0
LIMITER_MIN_DBFS, LIMITER_MAX_DBFS = -12.0, -0.1
DEFAULT_LIMITER_DBFS = -1.0

NIOSH_FACTORS = {'earmuff': 0.75, 'formable_earplug': 0.50, 'premolded_earplug': 0.30}
HPD_TYPES = (*NIOSH_FACTORS, 'dual')
DERATINGS, DEFAULT_DERATING = ('osha', 'niosh'), 'osha'
OSHA_NRR_OFFSET_DB, DUAL_BONUS_DB = 7.0, 5.0

# Typical values at the operator; a meter at the ear is better.
AMBIENT_PRESETS = {
    'quiet_garage': {'description': 'closed garage, nothing running', 'spl_dba': 45.0, 'peak_spl_db': 65.0},
    'fan_hvac': {'description': 'fan, heater or air conditioner', 'spl_dba': 62.0, 'peak_spl_db': 80.0},
    'shop_vac': {'description': 'shop vacuum', 'spl_dba': 82.0, 'peak_spl_db': 98.0},
    'dust_collector': {'description': 'dust collector', 'spl_dba': 85.0, 'peak_spl_db': 100.0},
    'air_compressor': {'description': 'piston air compressor', 'spl_dba': 88.0, 'peak_spl_db': 106.0},
    'drill_press': {'description': 'drill press', 'spl_dba': 86.0, 'peak_spl_db': 103.0},
    'random_orbit_sander': {'description': 'random orbit sander', 'spl_dba': 90.0, 'peak_spl_db': 105.0},
    'router': {'description': 'hand-held router', 'spl_dba': 97.0, 'peak_spl_db': 113.0},
    'table_saw': {'description': 'table saw while cutting', 'spl_dba': 98.0, 'peak_spl_db': 115.0},
    'miter_saw': {'description': 'miter saw while cutting', 'spl_dba': 100.0, 'peak_spl_db': 118.0},
    'planer': {'description': 'thickness planer while cutting', 'spl_dba': 101.0, 'peak_spl_db': 117.0},
    'impact_wrench': {'description': 'pneumatic impact wrench', 'spl_dba': 102.0, 'peak_spl_db': 125.0},
    'angle_grinder': {'description': 'angle grinder on steel', 'spl_dba': 104.0, 'peak_spl_db': 122.0},
    'framing_nailer': {'description': 'pneumatic framing nailer', 'spl_dba': 99.0, 'peak_spl_db': 133.0}}

ASSUMPTIONS = (
    'All levels are steady averages (LAeq) at the ear of the listener, and nothing else is loud during the rest of the '
    'day.',
    'Hearing protection is worn for the whole time of its segment. Even a few minutes without it undo most of the '
    'effect. Other people in the garage are not covered.',
    'The niosh derating multiplies the NRR, which is meant for dBC levels. For dBA levels NIOSH takes off 7 dB more, so '
    'the real attenuation can be up to 7 dB less. The osha derating includes these 7 dB.',
    'The levels of the ambient presets are typical values. Real tools differ by 5 dB and more.',
    'A lower limiter ceiling holds down the peaks and not the average, so the cut belongs on the volume first.')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. '
               'A dose below 100 % does not protect everyone. If your ears ring or sound feels dull, stop and rest '
               'them.')


class HearingSafetyAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a HearingSafetyAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, name, limits=None):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    low, high, unit = limits or LIMITS[name]
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise HearingSafetyAdvisorError(f'{name}: must be a finite number from {low:.10g} to {high:.10g} {unit}')
    return float(value) + 0.0               # no -0.0


def _optional(value, name):
    return None if value is None else _number(value, name)


def _choice(value, name, allowed):
    if type(value) is not str or value not in allowed:
        raise HearingSafetyAdvisorError(f"{name}: must be one of {', '.join(allowed)}")
    return value


def _missing(name, detail=''):
    raise HearingSafetyAdvisorError(f'{name}: is required{detail}', 'missing_field')


def _conflict(name, other):
    raise HearingSafetyAdvisorError(f'{name}: cannot be given together with {other}', 'conflict')


# ---- numbers -------------------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0       # no -0.0


def _shown(value, limit):
    """The value with 1 decimal, or with as many as it takes to be on the right side of the limit."""
    for digits in range(1, 7):
        text = f'{value:.{digits}f}'
        if (float(text) > limit) == (value > limit) and (float(text) < limit) == (value < limit):
            break
    return text


def _shown_dose(dose):
    """A NIOSH dose on the right side of the limit next to it."""
    return _shown(dose, DOSE_WARN_PCT if dose < 75 else DOSE_FAIL_PCT)


# ---- dose ----------------------------------------------------------------------------------------
def _allowed(level, criterion, exchange, hours=SHIFT_HOURS):
    return hours / 2.0 ** ((level - criterion) / exchange)


def niosh_allowed_hours(level_dba):
    """T_max = 8 / 2^((L - 85) / 3) in hours. It is longer than a day for low levels."""
    return _allowed(_number(level_dba, 'level_dba'), NIOSH_LEVEL_DBA, NIOSH_EXCHANGE_DB)


def osha_pel_allowed_hours(level_dba):
    """T_max = 8 / 2^((L - 90) / 5) in hours, or None for no limit below the threshold of 90 dBA."""
    level = _number(level_dba, 'level_dba')
    return None if level < OSHA_PEL_THRESHOLD_DBA else _allowed(level, OSHA_PEL_LEVEL_DBA, OSHA_EXCHANGE_DB)


def osha_al_allowed_hours(level_dba):
    """T_max = 8 / 2^((L - 85) / 5) in hours, or None for no limit below the threshold of 80 dBA."""
    level = _number(level_dba, 'level_dba')
    return None if level < OSHA_AL_THRESHOLD_DBA else _allowed(level, OSHA_AL_LEVEL_DBA, OSHA_EXCHANGE_DB)


def _dose(hours, allowed):
    hours = _number(hours, 'hours')
    return 0.0 if allowed is None else 100.0 * (hours / allowed)


def niosh_dose_pct(level_dba, hours):
    """The share in % of the daily NIOSH limit."""
    return _dose(hours, niosh_allowed_hours(level_dba))


def osha_pel_dose_pct(level_dba, hours):
    """The share in % of the OSHA permissible exposure, 0 below 90 dBA."""
    return _dose(hours, osha_pel_allowed_hours(level_dba))


def osha_al_dose_pct(level_dba, hours):
    """The share in % of the OSHA action level, 0 below 80 dBA."""
    return _dose(hours, osha_al_allowed_hours(level_dba))


def who_weekly_pct(level_dba, hours):
    """The share in % of the weekly WHO allowance, 80 dBA for 40 hours."""
    return _dose(hours, _allowed(_number(level_dba, 'level_dba'), WHO_LEVEL_DBA, WHO_EXCHANGE_DB, WHO_HOURS))


def _twa(dose_pct, criterion, exchange):
    share = _number(dose_pct, 'dose_pct') / 100.0       # 0 for the smallest floats too
    return max(0.0, criterion + exchange * math.log2(share)) if share > 0 else 0.0


def niosh_twa_dba(dose_pct):
    """The steady level over 8 hours with this NIOSH dose, 85 + 3 log2(dose / 100), at least 0."""
    return _twa(dose_pct, NIOSH_LEVEL_DBA, NIOSH_EXCHANGE_DB)


def osha_pel_twa_dba(dose_pct):
    """The steady level over 8 hours with this OSHA PEL dose, 90 + 5 log2(dose / 100), at least 0."""
    return _twa(dose_pct, OSHA_PEL_LEVEL_DBA, OSHA_EXCHANGE_DB)


def osha_al_twa_dba(dose_pct):
    """The steady level over 8 hours with this action level dose, 85 + 5 log2(dose / 100), at least 0."""
    return _twa(dose_pct, OSHA_AL_LEVEL_DBA, OSHA_EXCHANGE_DB)


# ---- levels and hearing protection ---------------------------------------------------------------
def combine_spl_db(*levels):
    """10 log10(sum of 10^(L / 10)) of the levels, or of one iterable of levels."""
    if len(levels) == 1 and type(levels[0]) not in (int, float, bool):
        try:
            levels = tuple(levels[0])
        except TypeError:
            raise HearingSafetyAdvisorError('levels: must be numbers or one list of numbers') from None
    if not levels:
        raise HearingSafetyAdvisorError('levels: needs at least one level')
    levels = [_number(level, 'levels', LIMITS['level_dba']) for level in levels]
    top = max(levels)                       # so that one level alone comes back unchanged
    return top + 10 * math.log10(math.fsum(10 ** ((level - top) / 10) for level in levels))


def derate_nrr(nrr, derating=DEFAULT_DERATING, hpd_type=None, nrr_earplug=None):
    """The attenuation in dB to expect in practice; see the top of the module. ``niosh`` needs ``hpd_type``."""
    nrr = _number(nrr, 'nrr')
    _choice(derating, 'derating', DERATINGS)
    if hpd_type is not None:
        _choice(hpd_type, 'hpd_type', HPD_TYPES)
    elif derating == 'niosh':
        _missing('hpd_type', ' for the niosh derating')
    if nrr_earplug is not None:
        nrr_earplug = _number(nrr_earplug, 'nrr_earplug')
        if hpd_type != 'dual':
            raise HearingSafetyAdvisorError('nrr_earplug: is only for hpd_type dual', 'conflict')

    def derated(value, kind):
        if derating == 'osha':
            return max(0.0, (value - OSHA_NRR_OFFSET_DB) / 2.0)
        return value * NIOSH_FACTORS[kind]

    if hpd_type != 'dual':
        return derated(nrr, hpd_type)
    best = max(derated(nrr, 'earmuff'), derated(nrr_earplug or 0.0, 'formable_earplug'))
    return best + DUAL_BONUS_DB if best > 0 else 0.0


@dataclasses.dataclass(frozen=True)
class HearingProtection:
    """An earmuff, an earplug or both, with the NRR of the label."""
    nrr: float
    hpd_type: str | None = None
    derating: str = DEFAULT_DERATING
    nrr_earplug: float | None = None

    def __post_init__(self):
        derate_nrr(self.nrr, self.derating, self.hpd_type, self.nrr_earplug)
        object.__setattr__(self, 'nrr', _number(self.nrr, 'nrr'))
        object.__setattr__(self, 'nrr_earplug', _optional(self.nrr_earplug, 'nrr_earplug'))

    @property
    def attenuation_db(self):
        """The derated attenuation in dB."""
        return derate_nrr(self.nrr, self.derating, self.hpd_type, self.nrr_earplug)

    def to_dict(self):
        """Plain JSON, with the attenuation."""
        return {**dataclasses.asdict(self), 'attenuation_db': _tidy(self.attenuation_db)}


@dataclasses.dataclass(frozen=True)
class NoiseSegment:
    """One part of the day: music, ambient noise or both, for some minutes."""
    duration_min: float
    label: str = 'session'
    music_spl_dba: float | None = None
    ambient_spl_dba: float | None = None
    ambient_preset: str | None = None
    peak_spl_db: float | None = None
    protection: HearingProtection | None = None

    def __post_init__(self):
        if self.duration_min is None:
            _missing('duration_min')
        for name in ('duration_min', 'music_spl_dba', 'ambient_spl_dba', 'peak_spl_db'):
            object.__setattr__(self, name, _optional(getattr(self, name), name))
        if type(self.label) is not str or not self.label.strip() or len(self.label) > MAX_LABEL \
                or not self.label.isprintable():
            raise HearingSafetyAdvisorError(f'label: must be 1 to {MAX_LABEL} printable characters')
        if self.ambient_preset is not None:
            _choice(self.ambient_preset, 'ambient_preset', AMBIENT_PRESETS)
            if self.ambient_spl_dba is not None:
                _conflict('ambient_preset', 'ambient_spl_dba')
        elif self.music_spl_dba is None and self.ambient_spl_dba is None:
            _missing('music_spl_dba', ', or ambient_spl_dba or ambient_preset')
        if self.protection is not None and type(self.protection) is not HearingProtection:
            raise HearingSafetyAdvisorError('protection: must be a HearingProtection')

    @property
    def ambient_dba(self):
        """The stated ambient level or the one of the preset, or None."""
        return self.ambient_spl_dba if self.ambient_preset is None else AMBIENT_PRESETS[self.ambient_preset]['spl_dba']

    @property
    def peak_db(self):
        """The stated peak level or the one of the preset, or None."""
        if self.peak_spl_db is not None or self.ambient_preset is None:
            return self.peak_spl_db
        return AMBIENT_PRESETS[self.ambient_preset]['peak_spl_db']

    def combined_dba(self, gain_db=0.0, music=True):
        """The level without protection if the music is changed by gain_db, or None for silence."""
        gain_db = _number(gain_db, 'gain_db')
        levels = [] if self.ambient_dba is None else [self.ambient_dba]
        if music and self.music_spl_dba is not None:
            levels.append(self.music_spl_dba + gain_db)
        return combine_spl_db(levels) if levels else None

    def ear_dba(self, gain_db=0.0, music=True):
        """The level at the ear, inside the protection and never below 0 dBA, or None for silence."""
        level = self.combined_dba(gain_db, music)
        if level is None:
            return None
        return _tidy(max(0.0, level - (self.protection.attenuation_db if self.protection else 0.0)))

    def to_dict(self):
        """Plain JSON with the levels and doses of this segment."""
        ear, hours = self.ear_dba(), self.duration_min / 60
        return {'label': self.label, 'duration_min': self.duration_min, 'music_spl_dba': self.music_spl_dba,
                'ambient_spl_dba': self.ambient_dba, 'ambient_preset': self.ambient_preset,
                'combined_spl_dba': _tidy(self.combined_dba()),
                'protection': None if self.protection is None else self.protection.to_dict(),
                'effective_spl_dba': ear, 'peak_spl_db': self.peak_db,
                'peak_source': (None if self.peak_db is None else 'stated' if self.peak_spl_db is not None else
                                'ambient_preset'),
                'niosh_allowed_hours': _tidy(niosh_allowed_hours(ear)),
                'niosh_dose_pct': _tidy(niosh_dose_pct(ear, hours)),
                'osha_pel_dose_pct': _tidy(osha_pel_dose_pct(ear, hours)),
                'osha_al_dose_pct': _tidy(osha_al_dose_pct(ear, hours)),
                'who_weekly_pct': _tidy(who_weekly_pct(ear, hours))}


SEGMENT_FIELDS = ('label', 'duration_min', 'music_spl_dba', 'ambient_spl_dba', 'ambient_preset', 'peak_spl_db', 'nrr',
                  'hpd_type', 'derating', 'nrr_earplug')


def make_segment(*, duration_min=None, label='session', music_spl_dba=None, ambient_spl_dba=None, ambient_preset=None,
                 peak_spl_db=None, nrr=None, hpd_type=None, derating=None, nrr_earplug=None):
    """A NoiseSegment from flat values, as the command line and JSON have them. None is a value that is not given."""
    label = 'session' if label is None else label
    protection = None
    if nrr is not None:
        protection = HearingProtection(nrr, hpd_type, DEFAULT_DERATING if derating is None else derating, nrr_earplug)
    elif (hpd_type, derating, nrr_earplug) != (None, None, None):
        _missing('nrr', ' for hearing protection')
    return NoiseSegment(duration_min, label, music_spl_dba, ambient_spl_dba, ambient_preset, peak_spl_db, protection)


def _segments(values):
    if type(values) not in (list, tuple) or not 1 <= len(values) <= MAX_SEGMENTS:
        raise HearingSafetyAdvisorError(f'segments: must be a list of 1 to {MAX_SEGMENTS} segments')
    found = []
    for index, value in enumerate(values):
        if type(value) is NoiseSegment:
            found.append(value)
            continue
        where = f'segments[{index}]'
        if type(value) is not dict:
            raise HearingSafetyAdvisorError(f'{where}: must be a NoiseSegment or a dict')
        if any(type(key) is not str or key not in SEGMENT_FIELDS for key in value):
            raise HearingSafetyAdvisorError(f"{where}: the fields must be of {', '.join(SEGMENT_FIELDS)}",
                                            'unknown_field')
        try:
            found.append(make_segment(**{
                'label': f'segment {index + 1}', **{name: item for name, item in value.items() if item is not None}}))
        except HearingSafetyAdvisorError as error:
            raise HearingSafetyAdvisorError(f'{where}.{error.message}', error.code) from None
    if math.fsum(segment.duration_min for segment in found) > MAX_DAY_MIN:
        raise HearingSafetyAdvisorError(f'segments: must not be longer than {MAX_DAY_MIN:g} min together')
    return tuple(found)


# ---- cut and limiter -----------------------------------------------------------------------------
def assert_cut_only(cut_db):
    """Return the change of volume, or raise if it is above 0 dB."""
    if type(cut_db) not in (int, float) or not LIMITS['cut_db'][0] <= cut_db <= MAX_GAIN_DB:
        raise HearingSafetyAdvisorError('cut_db: must be a finite cut of 0 dB or less', 'unsafe_gain')
    return float(cut_db) + 0.0


def clamp_limiter(limiter_dbfs):
    """The nearest ceiling from -12.0 to -0.1 dBFS."""
    value = _number(limiter_dbfs, 'limiter_dbfs', (-1000.0, 1000.0, 'dBFS'))
    return max(LIMITER_MIN_DBFS, min(LIMITER_MAX_DBFS, value))


def plan_limiter(limiter_dbfs, cut_db):
    """The ceiling that follows a cut. ``remaining_cut_db`` is the part that does not fit above -12.0 dBFS."""
    current = _number(limiter_dbfs, 'limiter_dbfs')
    wanted = min(current, _tidy(current + assert_cut_only(cut_db)))     # rounding must not raise it
    ceiling = clamp_limiter(wanted)
    return {'current_dbfs': current, 'wanted_dbfs': wanted, 'recommended_dbfs': ceiling,
            'sufficient': wanted >= LIMITER_MIN_DBFS, 'remaining_cut_db': _tidy(min(0.0, wanted - ceiling))}


# ---- playback ------------------------------------------------------------------------------------
class _Day:
    """The NIOSH dose of the segments if the music is changed by some dB and stops after some minutes."""

    def __init__(self, segments):
        self.segments = segments
        self.playing = [segment for segment in segments if segment.music_spl_dba is not None]
        self.play_min = _tidy(math.fsum(segment.duration_min for segment in self.playing))
        self.cap_min = min(self.play_min, MAX_PLAYBACK_DURATION_MIN)
        self.loudest = max((segment.music_spl_dba for segment in self.playing), default=None)

    def outcome(self, gain_db, play_min):
        """(dose in %, highest level at the ear while music plays)."""
        doses, highest, left = [], 0.0, play_min
        for segment in self.segments:
            played = min(segment.duration_min, left) if segment.music_spl_dba is not None else 0.0
            left -= played
            for minutes, music in ((played, True), (segment.duration_min - played, False)):
                level = segment.ear_dba(gain_db, music) if minutes > 0 else None
                if level is not None:
                    doses.append(niosh_dose_pct(level, minutes / 60))
                    if music:
                        highest = max(highest, level)
        return math.fsum(doses), highest

    def below(self, target_pct, gain_db, play_min):
        dose, highest = self.outcome(gain_db, play_min)
        return _tidy(dose) < target_pct and highest <= LEVEL_FAIL_DBA

    def highest_music(self, target_pct):
        """(exact, on a 0.1 dB step below the target) levels of the loudest playback segment, or (None, None)."""
        def reaches(level):
            dose, highest = self.outcome(level - self.loudest, self.cap_min)
            return dose <= target_pct * (1 + 1e-12) and highest <= LEVEL_FAIL_DBA

        low, high = LIMITS['music_spl_dba'][:2]
        if not self.below(target_pct, low - self.loudest, self.cap_min):
            return None, None
        for _ in range(60):
            middle = (low + high) / 2
            low, high = (middle, high) if reaches(middle) else (low, middle)
        step = math.floor(low * 10 + 1e-5)
        while step > 0 and not self.below(target_pct, step / 10 - self.loudest, self.cap_min):
            step -= 1
        return _tidy(low), step / 10

    def longest_play(self, target_pct):
        """Minutes of playback at the stated level that stay below the target, whole ones unless all of it fits."""
        if self.below(target_pct, 0.0, self.cap_min):
            return self.cap_min
        low, high = 0, math.ceil(self.cap_min)          # high is too long; so is low if noise alone is too much
        while high - low > 1:
            middle = (low + high) // 2
            low, high = (middle, high) if self.below(target_pct, 0.0, middle) else (low, middle)
        return float(low)

    def limit(self, target_pct, limiter_dbfs):
        exact, highest = self.highest_music(target_pct)
        result = {'target_dose_pct': target_pct, 'achievable': highest is not None, 'exact_max_music_spl_dba': exact,
                  'max_music_spl_dba': highest, 'exact_cut_db': None, 'cut_db': None, 'limiter': None,
                  'max_playback_min': self.longest_play(target_pct)}
        if highest is None:
            return result
        if self.below(target_pct, 0.0, self.cap_min):
            cut, result['max_music_spl_dba'] = 0.0, max(highest, self.loudest)
        else:
            cut = -max(1, math.ceil((self.loudest - highest) * 10 - 1e-6)) / 10
        result.update(exact_cut_db=assert_cut_only(_tidy(min(0.0, exact - self.loudest))), cut_db=assert_cut_only(cut),
                      limiter=plan_limiter(limiter_dbfs, cut))
        return result


# ---- audit ---------------------------------------------------------------------------------------
class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks = []

    def judge(self, name, level, message):
        self.checks.append({'name': name, 'status': level, 'message': message})

    def status(self):
        levels = {check['status'] for check in self.checks}
        return 'fail' if 'fail' in levels else 'warn' if 'warn' in levels else 'pass'


@dataclasses.dataclass(frozen=True)
class HearingSafetyReport:
    """The result of ``audit_hearing_safety``."""
    status: str
    limiter_dbfs: float
    segments: tuple
    totals: dict
    who: dict
    playback: dict | None
    checks: tuple
    recommendations: tuple

    @property
    def ok(self):
        """False for ``fail``."""
        return self.status != 'fail'

    def to_dict(self):
        """Plain JSON."""
        def messages(level):
            return [check['message'] for check in self.checks if check['status'] == level]

        # Through JSON, so that a caller who changes the result does not change the report.
        return json.loads(json.dumps({
            'schema_version': SCHEMA_VERSION, 'kind': 'hearing_safety_audit', 'applied': False,
            'live_sound_changed': False, 'ok': self.ok, 'status': self.status,
            'inputs': {'limiter_dbfs': self.limiter_dbfs}, 'segments': [item.to_dict() for item in self.segments],
            'totals': self.totals, 'who': self.who, 'playback': self.playback, 'checks': self.checks,
            'recommendations': self.recommendations, 'warnings': messages('warn'), 'violations': messages('fail'),
            'assumptions': ASSUMPTIONS, 'safety_note': SAFETY_NOTE}, allow_nan=False))


def _totals(segments):
    def total(dose):
        return math.fsum(dose(segment.ear_dba(), segment.duration_min / 60) for segment in segments)

    niosh, pel, action, weekly = map(total, (niosh_dose_pct, osha_pel_dose_pct, osha_al_dose_pct, who_weekly_pct))
    totals = {
        'duration_min': _tidy(math.fsum(segment.duration_min for segment in segments)),
        'max_effective_spl_dba': max(segment.ear_dba() for segment in segments),
        'max_peak_spl_db': max((segment.peak_db for segment in segments if segment.peak_db is not None), default=None),
        'niosh_dose_pct': _tidy(niosh), 'niosh_twa_dba': _tidy(niosh_twa_dba(niosh)),
        'osha_pel_dose_pct': _tidy(pel), 'osha_pel_twa_dba': _tidy(osha_pel_twa_dba(pel)),
        'osha_al_dose_pct': _tidy(action), 'osha_al_twa_dba': _tidy(osha_al_twa_dba(action))}
    # No dose is 0: the lowest level is 0 dBA and the shortest time 0.01 min.
    return totals, {'weekly_pct': _tidy(weekly), 'sessions_per_week': _tidy(100 / weekly)}


def _judge(findings, totals, day):
    """Judged as reported, so that a rounding error does not decide."""
    dose, pel, action = (totals[name] for name in ('niosh_dose_pct', 'osha_pel_dose_pct', 'osha_al_dose_pct'))
    level = 'fail' if dose >= DOSE_FAIL_PCT else 'warn' if dose >= DOSE_WARN_PCT else 'pass'
    findings.judge('niosh_dose', level, f"The NIOSH dose of the day is {_shown_dose(dose)} %, or "
                   f"{totals['niosh_twa_dba']:.1f} dBA over 8 hours.")
    findings.judge('osha_pel', 'fail' if pel >= DOSE_FAIL_PCT else 'pass',
                   f'The OSHA permissible exposure is used to {_shown(pel, DOSE_FAIL_PCT)} %.')
    findings.judge('osha_action_level', 'warn' if action >= DOSE_FAIL_PCT else 'pass',
                   f'The OSHA action level is used to {_shown(action, DOSE_FAIL_PCT)} %.')
    ear = totals['max_effective_spl_dba']
    text = _shown(ear, LEVEL_WARN_DBA if ear < 92 else LEVEL_FAIL_DBA)
    findings.judge('sustained_level', 'fail' if ear > LEVEL_FAIL_DBA else 'warn' if ear > LEVEL_WARN_DBA else 'pass',
                   f'The loudest segment has {text} dBA at the ear.')
    peak = totals['max_peak_spl_db']
    if peak is None:
        findings.judge('peak', 'pass', 'No peak level was given, so impulses are not judged.')
    else:
        level = 'fail' if peak >= PEAK_FAIL_DB else 'warn' if peak >= PEAK_WARN_DB else 'pass'
        relation = {'fail': 'at or above', 'warn': 'close to', 'pass': 'well below'}[level]
        text = _shown(peak, PEAK_WARN_DB if peak < 135 else PEAK_FAIL_DB)
        # A preset knows the peaks of its noise, not those of the music that plays along.
        unknown = any(segment.peak_spl_db is None for segment in day.playing)
        findings.judge('peak', level, f'The highest known peak is {text} dB, {relation} the impulse ceiling of '
                       f"{PEAK_FAIL_DB:g} dB.{' The peaks of the music were not given.' if unknown else ''}")
    if day.playing:
        over = day.play_min > MAX_PLAYBACK_DURATION_MIN
        findings.judge('play_cap', 'warn' if over else 'pass', f'{day.play_min:.10g} min of playback is '
                       f"{'over' if over else 'inside'} the 4-hour play cap of Garage Audio "
                       f'({MAX_PLAYBACK_DURATION_MIN:g} min).')


def _names(segments):
    return ', '.join(dict.fromkeys(segment.label for segment in segments))


def _noise_advice(segments, quiet_dose):
    """What to do about the noise that stays when the music is off."""
    advice = []
    loud = [item for item in segments if (item.ear_dba(music=False) or 0.0) > LEVEL_WARN_DBA]
    bare = [item for item in loud if item.protection is None]
    covered = [item for item in loud if item.protection is not None]
    if bare:
        advice.append(f'Wear hearing protection during: {_names(bare)}.')
    if covered:
        all_dual = all(item.protection.hpd_type == 'dual' for item in covered)
        advice.append(f'The protection still leaves more than {LEVEL_WARN_DBA:g} dBA during: {_names(covered)}. Check '
                      f"the fit{'' if all_dual else ', wear earplugs under earmuffs'}, or keep further away.")
    if quiet_dose >= DOSE_WARN_PCT:
        advice.append(f'The noise without any music already makes {_shown_dose(quiet_dose)} % of the daily NIOSH '
                      'dose. Shorten it, quieten its source or wear hearing protection; do not drown it out with music.')
    return advice


def _music_advice(status, dose, day, playback):
    """What to do about the music: only ever less of it."""
    advice, over = [], playback['play_cap_exceeded']
    full, half = playback['dose_100'], playback['dose_50']
    if over and full['achievable']:
        advice.append(f'Stop playback after {MAX_PLAYBACK_DURATION_MIN:g} min; that is the 4-hour play cap of Garage '
                      'Audio.')
    plan = full if full['cut_db'] != 0 else half
    if not full['achievable']:
        if playback['dose_without_music_pct'] >= DOSE_FAIL_PCT:
            reason = f'No volume cut brings the day below {DOSE_FAIL_PCT:g} %.'
        else:
            reason = (f'No volume cut brings the level at the ear down to {LEVEL_FAIL_DBA:g} dBA: the noise alone is '
                      'above that while the music plays.')
        advice.append(f'{reason} Less noise has to come first. Leave the music off until then, and never play for more '
                      f'than {MAX_PLAYBACK_DURATION_MIN:g} min.')
    elif not plan['achievable']:
        if dose >= plan['target_dose_pct']:
            advice.append(f"No volume cut brings the day below {plan['target_dose_pct']:g} %. Less noise has to come "
                          'first.')
    elif plan['cut_db'] < 0:
        when = f' and stop after {MAX_PLAYBACK_DURATION_MIN:g} min' if over else ''
        text = (f"Turn the volume or a DSP gain down by at least {-plan['cut_db']:.1f} dB, to "
                f"{plan['max_music_spl_dba']:.1f} dBA of music at the loudest{when}. Then the dose of the day is below "
                f"{plan['target_dose_pct']:g} % and the music is not above {LEVEL_FAIL_DBA:g} dBA at the ear.")
        if plan is full and half['achievable'] and half['cut_db'] < full['cut_db']:
            text += f" For the careful target of 50 % it takes {-half['cut_db']:.1f} dB."
        advice.append(text)
        if plan['max_playback_min'] >= 1:
            advice.append(f"Without a cut, stop the music after {plan['max_playback_min']:g} min instead.")
        limiter = plan['limiter']
        if limiter['recommended_dbfs'] < limiter['current_dbfs']:
            advice.append(f"With the cut, lower the limiter ceiling from {limiter['current_dbfs']:g} to "
                          f"{limiter['recommended_dbfs']:g} dBFS, so that peaks stay down too.")
        if not limiter['sufficient']:
            advice.append(f"The limiter cannot follow the whole cut: its floor is {LIMITER_MIN_DBFS:g} dBFS. Take at "
                          f"least {-limiter['remaining_cut_db']:.1f} dB of the cut at the amplifier or the system "
                          'volume, or shorten the session.')
    if any(item.ear_dba() > LEVEL_WARN_DBA and (item.ear_dba(music=False) or 0.0) <= LEVEL_WARN_DBA
           for item in day.playing):
        advice.append(f'For long listening keep music and noise together at or below {LEVEL_WARN_DBA:g} dBA at the ear.')
    if status == 'pass':
        advice.append('Keep the volume where it is. Unused dose is no reason to turn it up.')
    return advice


def audit_hearing_safety(*, segments=None, limiter_dbfs=DEFAULT_LIMITER_DBFS, **session):
    """Judge the noise of one day and return a HearingSafetyReport.

    Either ``segments``, a list of NoiseSegment or of dicts with the arguments of ``make_segment``, or these arguments
    themselves for a single session: ``duration_min`` and at least one of ``music_spl_dba``, ``ambient_spl_dba`` and
    ``ambient_preset``, and optionally ``label``, ``peak_spl_db``, ``nrr``, ``hpd_type``, ``derating`` and
    ``nrr_earplug``. Raises ValueError for invalid values.
    """
    unknown = [name for name in session if name not in SEGMENT_FIELDS]
    if unknown:
        raise HearingSafetyAdvisorError(f'{unknown[0]}: is not a known argument', 'unknown_field')
    session = {name: value for name, value in session.items() if value is not None}
    limiter = _number(limiter_dbfs, 'limiter_dbfs')
    if segments is None:
        segments = (make_segment(**session),)
    elif session:
        _conflict(next(iter(session)), 'segments')
    else:
        segments = _segments(segments)

    totals, who = _totals(segments)
    day, findings = _Day(segments), _Findings()
    _judge(findings, totals, day)
    status = findings.status()
    quiet_dose = _tidy(day.outcome(0.0, 0.0)[0])
    playback = None
    if day.playing:
        full, half = day.limit(DOSE_FAIL_PCT, limiter), day.limit(DOSE_WARN_PCT, limiter)
        # The time after the cut of dose_100. Without a cut that is enough, music has no place in this day.
        playback = {'duration_min': day.play_min,
                    'recommended_duration_min': day.cap_min if full['achievable'] else 0.0,
                    'play_cap_min': MAX_PLAYBACK_DURATION_MIN,
                    'play_cap_exceeded': day.play_min > MAX_PLAYBACK_DURATION_MIN,
                    'loudest_music_spl_dba': day.loudest, 'dose_without_music_pct': quiet_dose,
                    'dose_100': full, 'dose_50': half}

    advice = []
    if (totals['max_peak_spl_db'] or 0.0) >= PEAK_WARN_DB:
        loud = [item for item in segments if (item.peak_db or 0.0) >= PEAK_WARN_DB]
        action = 'Avoid' if totals['max_peak_spl_db'] >= PEAK_FAIL_DB else 'Reduce'
        advice.append(f'{action} the impulses during: {_names(loud)}. Use a quieter tool or method or keep further away, '
                      'and wear earplugs under earmuffs near them.')
    advice += _noise_advice(segments, quiet_dose)
    if playback is not None:
        advice += _music_advice(status, totals['niosh_dose_pct'], day, playback)
    elif status == 'pass':
        advice.append('Nothing has to change for this day.')
    return HearingSafetyReport(status, limiter, segments, totals, who, playback, tuple(findings.checks), tuple(advice))


def list_presets():
    """The values of all ambient presets by name."""
    return {name: dict(values) for name, values in AMBIENT_PRESETS.items()}


# ---- command line --------------------------------------------------------------------------------
# The keys of --segment, and the arguments of make_segment they stand for.
SEGMENT_KEYS = {'label': 'label', 'duration': 'duration_min', 'music': 'music_spl_dba', 'ambient': 'ambient_spl_dba',
                'preset': 'ambient_preset', 'peak': 'peak_spl_db', 'nrr': 'nrr', 'hpd': 'hpd_type',
                'derating': 'derating', 'earplug_nrr': 'nrr_earplug'}
_TEXT_KEYS = ('label', 'preset', 'hpd', 'derating')


def parse_segment(text):
    """The arguments of ``make_segment`` from ``key=value,key=value``."""
    if type(text) is not str:
        raise HearingSafetyAdvisorError('segment: must be a text')
    found = {}
    for part in text.split(','):
        key, equals, value = (piece.strip() for piece in part.partition('='))
        if not equals or key not in SEGMENT_KEYS:
            raise HearingSafetyAdvisorError(f"segment: must be key=value,... with the keys {', '.join(SEGMENT_KEYS)}")
        if SEGMENT_KEYS[key] in found:
            raise HearingSafetyAdvisorError(f'segment: {key} is given twice')
        if key not in _TEXT_KEYS:
            try:
                value = float(value)
            except ValueError:
                raise HearingSafetyAdvisorError(f'segment: {key} must be a number') from None
        found[SEGMENT_KEYS[key]] = value
    return found


def _presets_text():
    return '\n'.join(['Ambient presets:', *(
        f"  {name:<20} {values['spl_dba']:5.0f} dBA, peak {values['peak_spl_db']:3.0f} dB  {values['description']}"
        for name, values in AMBIENT_PRESETS.items())])


def _playback_lines(playback):
    lines = [f"  Playback           {playback['duration_min']:.10g} min, at most {playback['play_cap_min']:g} min"]
    for name in ('dose_100', 'dose_50'):
        part = playback[name]
        text = 'not possible, the noise alone is too much'
        if part['achievable']:
            text = (f"{part['max_music_spl_dba']:.1f} dBA, cut {part['cut_db']:.1f} dB, limiter "
                    f"{part['limiter']['recommended_dbfs']:g} dBFS")
        lines.append(f"  {'Music below ' + format(part['target_dose_pct'], 'g') + ' %':<18} {text}")
    return lines


def _report_text(report):
    totals, who = report['totals'], report['who']
    lines = [f"Hearing safety: {report['status'].upper()}", 'Segments:']
    for item in report['segments']:
        lines.append(f"  {item['label']}: {item['duration_min']:.10g} min, {item['combined_spl_dba']:.1f} dBA, "
                     f"{item['effective_spl_dba']:.1f} dBA at the ear, NIOSH dose "
                     f"{_shown_dose(item['niosh_dose_pct'])} %")
    lines += ['Day:',
              f"  NIOSH dose         {_shown_dose(totals['niosh_dose_pct'])} %, TWA-8h "
              f"{totals['niosh_twa_dba']:.1f} dBA",
              f"  OSHA PEL dose      {_shown(totals['osha_pel_dose_pct'], DOSE_FAIL_PCT)} %",
              f"  OSHA action level  {_shown(totals['osha_al_dose_pct'], DOSE_FAIL_PCT)} %",
              f"  WHO week           {who['weekly_pct']:.1f} % per day like this, {who['sessions_per_week']:.1f} of them "
              'fit into a week\'s allowance']
    if report['playback'] is not None:
        lines += _playback_lines(report['playback'])
    lines += ['Checks:', *(f"  [{check['status']}] {check['name']}: {check['message']}" for check in report['checks'])]
    for title, name in (('Recommendations:', 'recommendations'), ('Assumptions:', 'assumptions')):
        lines += [title, *(f'  - {text}' for text in report[name])]
    return '\n'.join([*lines, report['safety_note']])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.hearing_safety_advisor', allow_abbrev=False,
        description='Judge the NIOSH and OSHA noise dose of a day of music and tools in the garage. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail, 2 invalid values or wrong arguments.')
    for flag, name, text in (
            ('--music-spl', 'music_spl_dba', 'music level in dBA at the ear'),
            ('--ambient-spl', 'ambient_spl_dba', 'ambient noise in dBA at the ear'),
            ('--duration', 'duration_min', 'duration in minutes'),
            ('--peak', 'peak_spl_db', 'highest peak level in dBC or dBZ'),
            ('--nrr', 'nrr', 'noise reduction rating of the hearing protection in dB'),
            ('--nrr-earplug', 'nrr_earplug', 'rating of the earplug under an earmuff, for --hpd-type dual')):
        parser.add_argument(flag, dest=name, type=float, metavar='N', help=text)
    parser.add_argument('--limiter', dest='limiter_dbfs', type=float, metavar='N', default=DEFAULT_LIMITER_DBFS,
                        help=f'present limiter ceiling in dBFS, -12.0 to -0.1 (default {DEFAULT_LIMITER_DBFS:g})')
    parser.add_argument('--ambient-preset', help=f"instead of --ambient-spl: {', '.join(AMBIENT_PRESETS)}")
    parser.add_argument('--hpd-type', help=', '.join(HPD_TYPES))
    parser.add_argument('--derating', help=f"{', '.join(DERATINGS)} (default {DEFAULT_DERATING})")
    parser.add_argument('--segment', dest='segments', action='append', metavar='KEY=VALUE,...',
                        help='one part of the day, instead of the options for a single session; repeat it for more. '
                             f"Keys: {', '.join(SEGMENT_KEYS)}")
    parser.add_argument('--json', action='store_true', help='print JSON')
    parser.add_argument('--list-presets', action='store_true', help='print the ambient presets and exit')
    return parser


def main(argv=None):
    """Audit the given values and print the report. 0 is pass or warn, 1 fail, 2 invalid values."""
    options = vars(_parser().parse_args(argv))
    as_json, listing = options.pop('json'), options.pop('list_presets')
    if listing:
        print(json.dumps(list_presets(), indent=2, allow_nan=False) if as_json else _presets_text())
        return 0
    try:
        if options['segments'] is not None:
            options['segments'] = [parse_segment(text) for text in options['segments']]
        report = audit_hearing_safety(**options).to_dict()
    except HearingSafetyAdvisorError as error:
        if as_json:
            print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        print(f'error: {error.message}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False) if as_json else _report_text(report))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
