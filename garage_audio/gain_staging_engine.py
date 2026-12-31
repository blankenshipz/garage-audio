"""End-to-end gain staging and noise-floor budget, from the digital source to the listener's ear (stdlib only).

``evaluate_chain(chain)`` takes a ``ChainSetup`` (or a mapping of its fields) and returns a frozen
``GainStagingReport``; ``to_dict()`` is plain JSON. Nothing here opens a device or changes live sound.

An invalid value raises ``GainStagingError``, a ``ValueError`` whose message starts with the name of the field. A valid
value that breaks a safety rule is no error: the physics are still calculated and the report says FAIL.

Safety rules (each one is a FAIL):

* ``POSITIVE_DIGITAL_GAIN_FORBIDDEN``: ``digital_trim_db`` or ``eq_max_cut_db`` above 0 dB.
* ``UNSAFE_LIMITER_CEILING``: ``limiter_ceiling_dbfs`` outside -12.0 .. -0.1 dBFS. The field has no default, because a
  chain without a stated limiter must not pass.
* ``UNSAFE_MEASUREMENT_LEVEL``: ``sweep_level_dbfs`` above -12 dBFS or ``identify_level_dbfs`` above -20 dBFS.
* ``PLAY_CAP_EXCEEDED``: ``play_cap_minutes`` above 240.

Levels. Every voltage is the RMS voltage of a sine whose peak has the stated level, so 0 dBFS is ``dac_max_vrms``:

* effective peak = min(source_peak_dbfs + digital_trim_db, limiter_ceiling_dbfs). EQ cuts are checked but not counted,
  because a cut only lowers its own band.
* dBu = 20 log10(V / sqrt(0.6)), dBV = 20 log10(V).
* Signal voltages are passed on *unclamped* from stage to stage, so a margin says how many dB too hot a stage is driven.
  Only ``amp_peak_vrms`` and the levels calculated from it stop at the clip voltage of the amplifier.

Noise. The sources are uncorrelated and add as the root of the sum of squares (RSS):

* quantization floor = -(6.020599913279624 * bits + 1.7609125905568124) dBFS, the exact 20 log10(2) and 10 log10(1.5):
  -98.09, -146.26 and -194.42 dBFS for 16, 24 and 32 bit. It is relative to a full-scale sine and without dither.
* DAC noise = hypot(own noise from the dynamic range, quantization noise).
* preamp output noise = hypot(DAC noise, equivalent input noise) * gain.
* amplifier output noise = hypot(noise at its input * gain, own noise). ``amp_snr_db`` is relative to rated power. If
  ``amp_output_noise_uv`` is given too, both describe the same noise, so the larger one counts and they are not added.

Acoustics: P = V^2 / Z, SPL = sensitivity(1 W, 1 m) + 10 log10(P) - 20 log10(distance) + 10 log10(speakers) + room gain.
A 2.83 V sensitivity is read as sqrt(8) V: S(1 W) = S(2.83 V) - 10 log10(8 / Z).
The clean maximum is the lowest of three levels: the output clip and the input clip of the amplifier, and the continuous
rating of the speaker.

Recommendation. A digital cut lowers the signal but not the noise of the DAC and the preamp; an attenuator at the input
of the power amplifier lowers both. So the least hiss at a given level needs the smallest digital cut that avoids
limiting and clipping up to the preamp, and the rest of the cut as attenuation at the amplifier. Neither is ever above
0 dB. ``recommendation.digital_trim_db`` replaces the present trim; ``recommendation.analog_attenuator_db`` comes on top
of the present chain. Both are rounded down to 0.1 dB. Put the attenuator in place before raising the trim.

Command line: ``python3 -m garage_audio.gain_staging_engine --preset balanced-pro-21-garage``. Exit status: 0 PASS or
WARN, 1 FAIL, 2 invalid input or wrong arguments. A reader that leaves early (``| head``) does not change it.
"""
import argparse
import dataclasses
import json
import math
import os
import sys
from collections.abc import Mapping

SCHEMA_VERSION = 1
KIND = 'gain_staging_engine'

DBU_REFERENCE_VRMS = math.sqrt(0.6)
DB_PER_BIT = 6.020599913279624             # 20 log10(2)
SINE_TO_QUANTIZATION_DB = 1.7609125905568124  # 10 log10(1.5)

LIMITER_RANGE_DBFS = (-12.0, -0.1)
MAX_SWEEP_DBFS = -12.0
MAX_IDENTIFY_DBFS = -20.0
MAX_PLAY_MINUTES = 240.0
FAINT_FROM_DB, AUDIBLE_ABOVE_DB, EXCESSIVE_ABOVE_DB = 18.0, 25.0, 32.0
EXCESSIVE_TRIM_BELOW_DB, HIGH_AMP_GAIN_DB = -24.0, 26.0

DEFAULT_AMP_SNR_DB = 105.0
DEFAULT_ACTIVE_PREAMP_EIN_DBU = -120.0
RECOMMENDATION_STEP_DB = 0.1

BIT_DEPTHS = (16, 24, 32)
TOPOLOGIES = ('balanced_trs_xlr', 'unbalanced_rca')
HISS_CLASSES = ('INAUDIBLE', 'FAINT', 'AUDIBLE_HISS_WARN', 'EXCESSIVE_HISS_FAIL')
STAGES = ('dac', 'preamp_in', 'preamp_out', 'amp_clip', 'speaker_thermal')

MAX_INPUT_BYTES = 1_048_576
MAX_NESTING_DEPTH = 16

_ROUNDOFF_DB = 1e-9  # a margin this close to 0 dB is floating-point noise

# Lowest and highest accepted value. The digital levels are wide on purpose: an unsafe value has to reach its safety
# rule, and only one that the arithmetic cannot carry is an input error.
LIMITS = {
    'source_peak_dbfs': (-1000.0, 0.0),
    'digital_trim_db': (-1000.0, 1000.0),
    'eq_max_cut_db': (-1000.0, 1000.0),
    'limiter_ceiling_dbfs': (-1000.0, 1000.0),
    'sweep_level_dbfs': (-1000.0, 1000.0),
    'identify_level_dbfs': (-1000.0, 1000.0),
    'dac_dynamic_range_db': (1.0, 200.0),
    'preamp_gain_db': (-120.0, 80.0),
    'preamp_ein_dbu': (-200.0, 20.0),
    'amp_gain_db': (-40.0, 80.0),
    'amp_snr_db': (1.0, 200.0),
    'amp_output_noise_uv': (0.0, 1e6),
    'speaker_sensitivity_db_1w1m': (40.0, 130.0),
    'speaker_sensitivity_db_283v1m': (40.0, 130.0),
    'room_gain_db': (-30.0, 30.0),
}
# These have to be above zero; the number is the highest accepted value.
POSITIVE_LIMITS = {
    'play_cap_minutes': 1e6,
    'dac_max_vrms': 1000.0,
    'preamp_max_input_vrms': 1000.0,
    'preamp_max_output_vrms': 1000.0,
    'amp_rated_watts': 1e6,
    'load_impedance_ohm': 10000.0,
    'amp_input_sensitivity_vrms': 1000.0,
    'speaker_max_continuous_watts': 1e6,
    'listening_distance_m': 1000.0,
    'target_spl_db': 200.0,
}
_SMALLEST_POSITIVE = 1e-6
MAX_SPEAKERS = 1000

ASSUMPTIONS = (
    'Peak levels are taken as continuous sine levels, so the thermal margin is on the safe side for music.',
    'Noise is wideband and unweighted, and the speaker is taken as flat; the ear also needs a quiet room to hear it.',
    'Every speaker has its own amplifier channel, so signal and noise of the speakers add as power.',
    'The recommendation holds for programme that peaks at source_peak_dbfs.',
)
NOT_JUDGED = ('ground-loop hum', 'cable and output-impedance loss', 'thermal power compression',
              'hearing exposure', 'speaker excursion')


class GainStagingError(ValueError):
    """An input that cannot be evaluated: wrong type, not finite, out of range, unknown or contradictory."""


# --- Conversions ------------------------------------------------------------------------------------------------------

def _number(value, name):
    """A finite float. Bools and texts are no numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GainStagingError(f'{name}: must be a number, not {type(value).__name__}')
    try:
        number = float(value)
    except OverflowError:
        raise GainStagingError(f'{name}: is too large') from None
    if not math.isfinite(number):
        raise GainStagingError(f'{name}: must be finite')
    return number


def _positive(value, name):
    number = _number(value, name)
    if number <= 0:
        raise GainStagingError(f'{name}: must be above 0')
    return number


def db_to_ratio(db):
    """Voltage ratio of a level in dB."""
    db = _number(db, 'db')
    try:
        return 10.0 ** (db / 20.0)
    except OverflowError:
        raise GainStagingError('db: is too large') from None


def ratio_to_db(ratio):
    """Level in dB of a voltage ratio."""
    return 20.0 * math.log10(_positive(ratio, 'ratio'))


def vrms_to_dbu(vrms):
    """dBu of an RMS voltage (0 dBu is sqrt(0.6) V)."""
    return 20.0 * math.log10(_positive(vrms, 'vrms') / DBU_REFERENCE_VRMS)


def dbu_to_vrms(dbu):
    """RMS voltage of a level in dBu."""
    return DBU_REFERENCE_VRMS * db_to_ratio(dbu)


def vrms_to_dbv(vrms):
    """dBV of an RMS voltage (0 dBV is 1 V)."""
    return ratio_to_db(vrms)


def dbv_to_vrms(dbv):
    """RMS voltage of a level in dBV."""
    return db_to_ratio(dbv)


def power_watts(vrms, load_ohm):
    """Power of an RMS voltage across a resistive load."""
    return _positive(vrms, 'vrms') ** 2 / _positive(load_ohm, 'load_ohm')


def clip_vrms(rated_watts, load_ohm):
    """RMS voltage at which an amplifier delivers its rated power."""
    return math.sqrt(_positive(rated_watts, 'rated_watts') * _positive(load_ohm, 'load_ohm'))


def sensitivity_1w_from_283v(sensitivity_db, load_ohm):
    """Sensitivity at 1 W / 1 m from the one at 2.83 V / 1 m. Both are the same at 8 ohm."""
    return _number(sensitivity_db, 'sensitivity_db') - 10.0 * math.log10(8.0 / _positive(load_ohm, 'load_ohm'))


def quantization_noise_dbfs(bit_depth):
    """Quantization noise below a full-scale sine: -(6.0206 * bits + 1.7609) dBFS with exact constants."""
    if type(bit_depth) is not int or bit_depth not in BIT_DEPTHS:
        raise GainStagingError('bit_depth: must be one of 16, 24, 32')
    return -(DB_PER_BIT * bit_depth + SINE_TO_QUANTIZATION_DB)


def spl_at_ear(vrms, load_ohm, sensitivity_db_1w1m, distance_m, num_speakers=1, room_gain_db=0.0):
    """SPL at the listening position from one RMS voltage across each of the speakers."""
    return (_number(sensitivity_db_1w1m, 'sensitivity_db_1w1m') + 10.0 * math.log10(power_watts(vrms, load_ohm))
            - 20.0 * math.log10(_positive(distance_m, 'distance_m'))
            + 10.0 * math.log10(_positive(num_speakers, 'num_speakers')) + _number(room_gain_db, 'room_gain_db'))


def classify_hiss(spl_db):
    """Class of a noise floor at the ear: below 18, up to 25, up to 32 and above 32 dB SPL."""
    spl_db = _number(spl_db, 'spl_db')
    if spl_db < FAINT_FROM_DB:
        return 'INAUDIBLE'
    if spl_db <= AUDIBLE_ABOVE_DB:
        return 'FAINT'
    return 'AUDIBLE_HISS_WARN' if spl_db <= EXCESSIVE_ABOVE_DB else 'EXCESSIVE_HISS_FAIL'


def _margin_db(limit, value):
    margin = 20.0 * math.log10(limit / value)
    return 0.0 if abs(margin) < _ROUNDOFF_DB else margin


# --- Input ------------------------------------------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True, kw_only=True)
class ChainSetup:
    """One playback chain. Every field is checked on creation, and numbers become floats."""
    limiter_ceiling_dbfs: float
    dac_max_vrms: float
    dac_dynamic_range_db: float
    output_topology: str
    amp_gain_db: float
    amp_rated_watts: float
    load_impedance_ohm: float
    speaker_max_continuous_watts: float
    listening_distance_m: float
    speaker_sensitivity_db_1w1m: float | None = None    # exactly one of the two sensitivities
    speaker_sensitivity_db_283v1m: float | None = None
    source_peak_dbfs: float = 0.0
    digital_trim_db: float = 0.0
    eq_max_cut_db: float = 0.0
    bit_depth: int = 24
    sweep_level_dbfs: float | None = None
    identify_level_dbfs: float | None = None
    play_cap_minutes: float | None = None
    preamp_enabled: bool = False
    preamp_gain_db: float | None = None                 # 0 dB if the stage is enabled without it
    preamp_max_input_vrms: float | None = None
    preamp_max_output_vrms: float | None = None
    preamp_ein_dbu: float | None = None
    amp_input_sensitivity_vrms: float | None = None
    amp_snr_db: float | None = None
    amp_output_noise_uv: float | None = None
    room_gain_db: float = 0.0
    num_speakers: int = 2
    target_spl_db: float | None = None

    def __post_init__(self):
        for field in dataclasses.fields(self):
            name, value = field.name, getattr(self, field.name)
            if name not in LIMITS and name not in POSITIVE_LIMITS:
                continue
            if value is None and field.default is None:
                continue
            number = _number(value, name)
            if name in POSITIVE_LIMITS:
                if number <= 0:
                    raise GainStagingError(f'{name}: must be above 0')
                low, high = _SMALLEST_POSITIVE, POSITIVE_LIMITS[name]
            else:
                low, high = LIMITS[name]
            if not low <= number <= high:
                raise GainStagingError(f'{name}: must be from {low:g} to {high:g}')
            object.__setattr__(self, name, number)
        quantization_noise_dbfs(self.bit_depth)
        if not isinstance(self.output_topology, str) or self.output_topology not in TOPOLOGIES:
            raise GainStagingError(f"output_topology: must be one of {', '.join(TOPOLOGIES)}")
        if type(self.num_speakers) is not int or not 1 <= self.num_speakers <= MAX_SPEAKERS:
            raise GainStagingError(f'num_speakers: must be a whole number from 1 to {MAX_SPEAKERS}')
        if not isinstance(self.preamp_enabled, bool):
            raise GainStagingError('preamp_enabled: must be true or false')
        if (self.speaker_sensitivity_db_1w1m is None) == (self.speaker_sensitivity_db_283v1m is None):
            raise GainStagingError('speaker_sensitivity_db_1w1m: give exactly one of speaker_sensitivity_db_1w1m '
                                   'and speaker_sensitivity_db_283v1m')
        if not self.preamp_enabled:
            for name in ('preamp_gain_db', 'preamp_max_input_vrms', 'preamp_max_output_vrms', 'preamp_ein_dbu'):
                if getattr(self, name) is not None:
                    raise GainStagingError(f'{name}: needs preamp_enabled to be true')

    @classmethod
    def from_mapping(cls, values):
        """A setup from a mapping of field names. Unknown and missing fields are errors."""
        if not isinstance(values, Mapping):
            raise GainStagingError('input: must be an object of chain fields')
        fields = {field.name: field for field in dataclasses.fields(cls)}
        for name in values:
            if name not in fields:
                raise GainStagingError(f'{ascii(name)}: unknown field')
        missing = [name for name, field in fields.items()
                   if field.default is dataclasses.MISSING and name not in values]
        if missing:
            raise GainStagingError(f"{missing[0]}: is required (missing: {', '.join(missing)})")
        return cls(**values)

    @property
    def sensitivity_db_1w1m(self):
        """The sensitivity at 1 W / 1 m, whichever one was given."""
        if self.speaker_sensitivity_db_1w1m is not None:
            return self.speaker_sensitivity_db_1w1m
        return sensitivity_1w_from_283v(self.speaker_sensitivity_db_283v1m, self.load_impedance_ohm)

    def to_dict(self):
        """The fields as JSON types."""
        return dataclasses.asdict(self)


# --- Report -----------------------------------------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Finding:
    """One rule that was not met."""
    code: str
    severity: str
    message: str


@dataclasses.dataclass(frozen=True)
class DigitalStage:
    """The level that reaches the DAC, and the quantization floor."""
    effective_peak_dbfs: float
    limiter_reduction_db: float
    quant_noise_dbfs: float


@dataclasses.dataclass(frozen=True)
class DacStage:
    """The analog output of the DAC."""
    output_topology: str
    dac_peak_vrms: float
    dac_peak_dbu: float
    dac_peak_dbv: float
    dac_clip_margin_db: float
    dac_self_noise_vrms: float
    digital_quant_noise_vrms: float
    dac_noise_vrms: float
    dac_noise_dbu: float


@dataclasses.dataclass(frozen=True)
class PreampStage:
    """The optional preamp or attenuator. A margin is None if its limit is not stated."""
    preamp_gain_db: float
    preamp_input_vrms: float
    preamp_input_clip_margin_db: float | None
    preamp_output_vrms: float
    preamp_output_clip_margin_db: float | None
    preamp_ein_vrms: float
    preamp_output_noise_vrms: float


@dataclasses.dataclass(frozen=True)
class AmpStage:
    """The power amplifier. ``amp_clip_margin_db`` is the tighter one of input margin and output headroom."""
    amp_gain_linear: float
    amp_clip_vrms: float
    amp_input_clip_vrms: float
    amp_input_vrms: float
    amp_input_clip_margin_db: float
    amp_peak_vrms_unclamped: float
    amp_peak_vrms: float
    amp_headroom_db: float
    amp_clip_margin_db: float
    amp_self_noise_vrms: float
    amp_self_noise_source: str
    amp_upstream_noise_vrms: float
    amp_output_noise_vrms: float
    amp_output_noise_uv: float
    dominant_noise_source: str


@dataclasses.dataclass(frozen=True)
class AcousticStage:
    """The speaker and the listening position. ``peak_spl_at_0dbfs_db`` stops at the clip voltage of the amplifier."""
    speaker_sensitivity_db_1w1m: float
    speaker_peak_watts: float
    speaker_thermal_margin_db: float
    amp_clip_spl_db: float
    speaker_thermal_spl_db: float
    max_clean_spl_db: float
    peak_spl_at_0dbfs_db: float
    hiss_spl_at_listening_pos_db: float
    acoustic_hiss_class: str
    system_snr_db: float


@dataclasses.dataclass(frozen=True)
class Recommendation:
    """The cut-only settings with the least hiss at the wanted level, and what they give."""
    digital_trim_db: float
    analog_attenuator_db: float
    limiter_ceiling_dbfs: float
    goal_spl_db: float
    goal_reachable: bool
    predicted_peak_spl_db: float
    predicted_hiss_spl_db: float
    predicted_hiss_class: str
    hiss_reduction_db: float
    predicted_amp_input_clip_margin_db: float
    predicted_amp_headroom_db: float
    summary: str


@dataclasses.dataclass(frozen=True)
class GainStagingReport:
    """Everything about one chain. ``status`` is PASS, WARN or FAIL."""
    name: str
    status: str
    findings: tuple
    clip_bottleneck_stage: str
    clip_margins_db: dict
    inputs: ChainSetup
    digital: DigitalStage
    dac: DacStage
    preamp: PreampStage | None
    amp: AmpStage
    acoustic: AcousticStage
    recommendation: Recommendation

    @property
    def exit_code(self):
        """1 for FAIL, 0 for PASS and WARN."""
        return 1 if self.status == 'FAIL' else 0

    @property
    def finding_codes(self):
        """The codes of the findings, in order."""
        return tuple(finding.code for finding in self.findings)

    def to_dict(self):
        """The report as JSON types."""
        body = dataclasses.asdict(self)
        body['findings'] = list(body['findings'])
        return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'applied': False, 'live_sound_changed': False,
                'ok': self.status != 'FAIL', **body,
                'assumptions': list(ASSUMPTIONS), 'not_judged': list(NOT_JUDGED)}


# --- Physics ----------------------------------------------------------------------------------------------------------

def _dac_stage(setup, peak_dbfs):
    peak = setup.dac_max_vrms * db_to_ratio(peak_dbfs)
    self_noise = setup.dac_max_vrms * db_to_ratio(-setup.dac_dynamic_range_db)
    quant_noise = setup.dac_max_vrms * db_to_ratio(quantization_noise_dbfs(setup.bit_depth))
    noise = math.hypot(self_noise, quant_noise)
    return DacStage(
        output_topology=setup.output_topology, dac_peak_vrms=peak, dac_peak_dbu=vrms_to_dbu(peak),
        dac_peak_dbv=vrms_to_dbv(peak), dac_clip_margin_db=0.0 - peak_dbfs, dac_self_noise_vrms=self_noise,
        digital_quant_noise_vrms=quant_noise, dac_noise_vrms=noise, dac_noise_dbu=vrms_to_dbu(noise))


def _preamp_stage(setup, dac):
    if not setup.preamp_enabled:
        return None
    gain_db = 0.0 if setup.preamp_gain_db is None else setup.preamp_gain_db
    if setup.preamp_ein_dbu is not None:
        ein = dbu_to_vrms(setup.preamp_ein_dbu)
    else:  # a passive attenuator adds next to nothing; something with gain is active and does
        ein = dbu_to_vrms(DEFAULT_ACTIVE_PREAMP_EIN_DBU) if gain_db > 0 else 0.0
    gain = db_to_ratio(gain_db)
    output = dac.dac_peak_vrms * gain
    max_in, max_out = setup.preamp_max_input_vrms, setup.preamp_max_output_vrms
    return PreampStage(
        preamp_gain_db=gain_db, preamp_input_vrms=dac.dac_peak_vrms,
        preamp_input_clip_margin_db=None if max_in is None else _margin_db(max_in, dac.dac_peak_vrms),
        preamp_output_vrms=output,
        preamp_output_clip_margin_db=None if max_out is None else _margin_db(max_out, output),
        preamp_ein_vrms=ein, preamp_output_noise_vrms=math.hypot(dac.dac_noise_vrms, ein) * gain)


def _amp_self_noise(setup, clip):
    """Own output noise in V and the field it came from. Two figures for the same noise: the larger one counts."""
    snr, microvolts = setup.amp_snr_db, setup.amp_output_noise_uv
    if snr is None and microvolts is None:
        return clip * db_to_ratio(-DEFAULT_AMP_SNR_DB), 'default_amp_snr_db'
    figures = []
    if snr is not None:
        figures.append((clip * db_to_ratio(-snr), 'amp_snr_db'))
    if microvolts is not None:
        figures.append((microvolts * 1e-6, 'amp_output_noise_uv'))
    return max(figures)


def _amp_stage(setup, input_vrms, input_noise_vrms):
    clip = clip_vrms(setup.amp_rated_watts, setup.load_impedance_ohm)
    gain = db_to_ratio(setup.amp_gain_db)
    input_clip = clip / gain
    if setup.amp_input_sensitivity_vrms is not None:
        input_clip = min(input_clip, setup.amp_input_sensitivity_vrms)
    demand = input_vrms * gain
    input_margin, headroom = _margin_db(input_clip, input_vrms), _margin_db(clip, demand)
    self_noise, source = _amp_self_noise(setup, clip)
    upstream = input_noise_vrms * gain
    noise = math.hypot(upstream, self_noise)
    return AmpStage(
        amp_gain_linear=gain, amp_clip_vrms=clip, amp_input_clip_vrms=input_clip, amp_input_vrms=input_vrms,
        amp_input_clip_margin_db=input_margin, amp_peak_vrms_unclamped=demand, amp_peak_vrms=min(demand, clip),
        amp_headroom_db=headroom, amp_clip_margin_db=min(input_margin, headroom), amp_self_noise_vrms=self_noise,
        amp_self_noise_source=source, amp_upstream_noise_vrms=upstream, amp_output_noise_vrms=noise,
        amp_output_noise_uv=noise * 1e6, dominant_noise_source='upstream' if upstream > self_noise else 'amp_self')


def _spl(setup, vrms):
    return spl_at_ear(vrms, setup.load_impedance_ohm, setup.sensitivity_db_1w1m, setup.listening_distance_m,
                      setup.num_speakers, setup.room_gain_db)


def _electrical(setup, peak_dbfs, attenuator_db=0.0):
    """DAC, preamp and amplifier at one digital peak, with an extra attenuator at the input of the amplifier."""
    dac = _dac_stage(setup, peak_dbfs)
    preamp = _preamp_stage(setup, dac)
    signal = preamp.preamp_output_vrms if preamp else dac.dac_peak_vrms
    noise = preamp.preamp_output_noise_vrms if preamp else dac.dac_noise_vrms
    ratio = db_to_ratio(attenuator_db)
    return dac, preamp, _amp_stage(setup, signal * ratio, noise * ratio)


def _acoustic_stage(setup, amp):
    clip_spl = _spl(setup, amp.amp_clip_vrms)
    thermal_vrms = clip_vrms(setup.speaker_max_continuous_watts, setup.load_impedance_ohm)
    thermal_spl = _spl(setup, thermal_vrms)
    clean = min(clip_spl, thermal_spl)
    if amp.amp_input_clip_vrms < amp.amp_clip_vrms / amp.amp_gain_linear:  # the input stage clips before the output
        clean = min(clean, _spl(setup, amp.amp_input_clip_vrms * amp.amp_gain_linear))
    full_scale = min(setup.digital_trim_db, setup.limiter_ceiling_dbfs)  # a source at 0 dBFS
    hiss = _spl(setup, amp.amp_output_noise_vrms)
    return AcousticStage(
        speaker_sensitivity_db_1w1m=setup.sensitivity_db_1w1m,
        speaker_peak_watts=power_watts(amp.amp_peak_vrms, setup.load_impedance_ohm),
        speaker_thermal_margin_db=_margin_db(thermal_vrms, amp.amp_peak_vrms_unclamped),
        amp_clip_spl_db=clip_spl, speaker_thermal_spl_db=thermal_spl, max_clean_spl_db=clean,
        peak_spl_at_0dbfs_db=_spl(setup, _electrical(setup, full_scale)[2].amp_peak_vrms),
        hiss_spl_at_listening_pos_db=hiss, acoustic_hiss_class=classify_hiss(hiss), system_snr_db=clean - hiss)


def _cut(db):
    """Round a cut down to the step, so that rounding never adds level. Never above 0 dB."""
    steps = math.floor(min(db, 0.0) / RECOMMENDATION_STEP_DB + _ROUNDOFF_DB)
    return round(steps * RECOMMENDATION_STEP_DB, 1) + 0.0  # + 0.0 turns -0.0 into 0.0


def _recommend(setup, acoustic):
    low, high = LIMITER_RANGE_DBFS
    limiter = min(max(setup.limiter_ceiling_dbfs, low), high)
    # As little digital cut as possible: only what keeps the source below the limiter and the preamp from clipping.
    trim = _cut(limiter - setup.source_peak_dbfs)
    preamp = _electrical(setup, setup.source_peak_dbfs + trim)[1]
    if preamp:
        margins = [margin for margin in (preamp.preamp_input_clip_margin_db, preamp.preamp_output_clip_margin_db)
                   if margin is not None]
        trim = _cut(trim + min([0.0, *margins]))
    peak = setup.source_peak_dbfs + trim
    # The rest at the input of the amplifier, where it lowers the noise of everything before it too.
    amp = _electrical(setup, peak)[2]
    ceiling = acoustic.max_clean_spl_db
    goal = ceiling if setup.target_spl_db is None else setup.target_spl_db
    needed = min(goal, ceiling) - _spl(setup, amp.amp_peak_vrms_unclamped)
    attenuator = _cut(needed)
    reachable = goal <= ceiling + _ROUNDOFF_DB and needed <= RECOMMENDATION_STEP_DB + _ROUNDOFF_DB

    after = _electrical(setup, peak, attenuator)[2]
    peak_spl, hiss = _spl(setup, after.amp_peak_vrms), _spl(setup, after.amp_output_noise_vrms)
    reduction = acoustic.hiss_spl_at_listening_pos_db - hiss
    # The attenuator comes first: raising the trim before it is in place would make the system louder.
    text = (f'First attenuate by {-attenuator:.1f} dB with a pad or the input control of the power amplifier, then set '
            f'the digital trim to {trim:.1f} dB' if attenuator < 0 else
            f'Set the digital trim to {trim:.1f} dB and add no attenuation')
    text += f': {peak_spl:.1f} dB SPL peak with {hiss:.1f} dB SPL hiss ({reduction:.1f} dB less).'
    if not reachable:
        text += (f' The goal of {goal:.1f} dB SPL is above what this chain can do cleanly.' if goal > ceiling
                 else f' The source is too low to reach {goal:.1f} dB SPL without gain.')
    if classify_hiss(hiss) in HISS_CLASSES[2:]:
        text += (' The hiss left is the noise of the amplifier itself: only a quieter amplifier or a less sensitive '
                 'speaker helps.' if after.dominant_noise_source == 'amp_self' else
                 ' The hiss left comes from before the amplifier: use a quieter source or an amplifier with less gain.')
    return Recommendation(
        digital_trim_db=trim, analog_attenuator_db=attenuator, limiter_ceiling_dbfs=limiter, goal_spl_db=goal,
        goal_reachable=reachable, predicted_peak_spl_db=peak_spl, predicted_hiss_spl_db=hiss,
        predicted_hiss_class=classify_hiss(hiss), hiss_reduction_db=reduction,
        predicted_amp_input_clip_margin_db=after.amp_input_clip_margin_db,
        predicted_amp_headroom_db=after.amp_headroom_db, summary=text)


# --- Findings ---------------------------------------------------------------------------------------------------------

def _safety_findings(setup):
    fail = []
    for name in ('digital_trim_db', 'eq_max_cut_db'):
        value = getattr(setup, name)
        if value > 0:
            fail.append(('POSITIVE_DIGITAL_GAIN_FORBIDDEN',
                         f'{name} is {value:+g} dB; digital trim and EQ may only cut.'))
    low, high = LIMITER_RANGE_DBFS
    if not low <= setup.limiter_ceiling_dbfs <= high:
        fail.append(('UNSAFE_LIMITER_CEILING', f'limiter_ceiling_dbfs is {setup.limiter_ceiling_dbfs:g} dBFS; '
                                               f'it has to be from {low:g} to {high:g} dBFS.'))
    for name, limit in (('sweep_level_dbfs', MAX_SWEEP_DBFS), ('identify_level_dbfs', MAX_IDENTIFY_DBFS)):
        value = getattr(setup, name)
        if value is not None and value > limit:
            fail.append(('UNSAFE_MEASUREMENT_LEVEL', f'{name} is {value:g} dBFS; the highest is {limit:g} dBFS.'))
    if setup.play_cap_minutes is not None and setup.play_cap_minutes > MAX_PLAY_MINUTES:
        fail.append(('PLAY_CAP_EXCEEDED', f'play_cap_minutes is {setup.play_cap_minutes:g}; '
                                          f'the longest is {MAX_PLAY_MINUTES:g} minutes.'))
    return [Finding(code, 'FAIL', message) for code, message in fail]


def _chain_findings(setup, dac, preamp, amp, acoustic):
    found = []

    def add(code, severity, message):
        found.append(Finding(code, severity, message))

    if dac.dac_clip_margin_db < 0:
        add('DAC_CLIP_FAIL', 'FAIL', f'The signal is {-dac.dac_clip_margin_db:.1f} dB above digital full scale.')
    if preamp:
        if (preamp.preamp_input_clip_margin_db or 0.0) < 0:
            add('PREAMP_INPUT_CLIP_FAIL', 'FAIL',
                f'The preamp input is driven {-preamp.preamp_input_clip_margin_db:.1f} dB above its limit.')
        if (preamp.preamp_output_clip_margin_db or 0.0) < 0:
            add('PREAMP_OUTPUT_CLIP_FAIL', 'FAIL',
                f'The preamp output has to deliver {-preamp.preamp_output_clip_margin_db:.1f} dB above its limit.')
    if amp.amp_input_clip_margin_db < 0:
        add('AMP_INPUT_CLIP_FAIL', 'FAIL',
            f'The amplifier gets {amp.amp_input_vrms:.3g} Vrms and clips from {amp.amp_input_clip_vrms:.3g} Vrms, '
            f'{-amp.amp_input_clip_margin_db:.1f} dB too hot.')
    if amp.amp_headroom_db < 0:
        add('AMP_CLIP_WARN', 'WARN',
            f'The output would need {amp.amp_peak_vrms_unclamped:.3g} Vrms and clips at {amp.amp_clip_vrms:.3g} Vrms. '
            'A clipped amplifier can put more than its rated power into a tweeter.')
    if acoustic.speaker_thermal_margin_db < 0 and acoustic.speaker_thermal_spl_db < acoustic.amp_clip_spl_db:
        add('SPEAKER_THERMAL_WARN', 'WARN',
            f'Up to {acoustic.speaker_peak_watts:.3g} W reach a speaker rated for '
            f'{setup.speaker_max_continuous_watts:g} W continuous.')
    if setup.digital_trim_db < EXCESSIVE_TRIM_BELOW_DB and setup.amp_gain_db >= HIGH_AMP_GAIN_DB:
        add('EXCESSIVE_DIGITAL_ATTENUATION_WARN', 'WARN',
            f'{setup.digital_trim_db:g} dB digital trim in front of {setup.amp_gain_db:g} dB amplifier gain gives away '
            'signal-to-noise ratio. Attenuate at the amplifier instead.')
    if acoustic.acoustic_hiss_class in HISS_CLASSES[2:]:
        excessive = acoustic.acoustic_hiss_class == 'EXCESSIVE_HISS_FAIL'
        origin = ('the stages before the amplifier' if amp.dominant_noise_source == 'upstream'
                  else 'the amplifier itself')
        add(acoustic.acoustic_hiss_class, 'FAIL' if excessive else 'WARN',
            f'{acoustic.hiss_spl_at_listening_pos_db:.1f} dB SPL of hiss at the listening position, mostly from '
            f'{origin}.')
    return found


def _clip_margins(dac, preamp, amp, acoustic):
    margins = {'dac': dac.dac_clip_margin_db,
               'preamp_in': preamp.preamp_input_clip_margin_db if preamp else None,
               'preamp_out': preamp.preamp_output_clip_margin_db if preamp else None,
               'amp_clip': amp.amp_clip_margin_db, 'speaker_thermal': acoustic.speaker_thermal_margin_db}
    return {stage: margin for stage, margin in margins.items() if margin is not None}


def _bottleneck(margins):
    """The stage with the smallest margin. Of stages that clip together, the first one, whatever the roundoff is."""
    tightest = min(margins.values())
    return next(stage for stage, margin in margins.items() if margin - tightest < _ROUNDOFF_DB)


def evaluate_chain(chain, name='custom'):
    """Evaluate a ``ChainSetup`` or a mapping of its fields and return a ``GainStagingReport``."""
    setup = chain if isinstance(chain, ChainSetup) else ChainSetup.from_mapping(chain)
    wanted = setup.source_peak_dbfs + setup.digital_trim_db
    peak = min(wanted, setup.limiter_ceiling_dbfs)
    dac, preamp, amp = _electrical(setup, peak)
    acoustic = _acoustic_stage(setup, amp)
    findings = tuple(_safety_findings(setup) + _chain_findings(setup, dac, preamp, amp, acoustic))
    severities = {finding.severity for finding in findings}
    margins = _clip_margins(dac, preamp, amp, acoustic)
    return GainStagingReport(
        name=name, status='FAIL' if 'FAIL' in severities else 'WARN' if 'WARN' in severities else 'PASS',
        findings=findings, clip_bottleneck_stage=_bottleneck(margins), clip_margins_db=margins, inputs=setup,
        digital=DigitalStage(effective_peak_dbfs=peak, limiter_reduction_db=wanted - peak,
                             quant_noise_dbfs=quantization_noise_dbfs(setup.bit_depth)),
        dac=dac, preamp=preamp, amp=amp, acoustic=acoustic, recommendation=_recommend(setup, acoustic))


# --- Presets ----------------------------------------------------------------------------------------------------------

_GARAGE_PRO = {
    'digital_trim_db': -12.0, 'eq_max_cut_db': -6.0, 'limiter_ceiling_dbfs': -1.0, 'bit_depth': 24,
    'sweep_level_dbfs': -18.0, 'identify_level_dbfs': -30.0, 'play_cap_minutes': 240.0,
    'dac_max_vrms': 4.9, 'dac_dynamic_range_db': 120.0, 'output_topology': 'balanced_trs_xlr',
    'amp_gain_db': 26.0, 'amp_rated_watts': 100.0, 'load_impedance_ohm': 8.0, 'amp_snr_db': 110.0,
    'speaker_sensitivity_db_1w1m': 89.0, 'speaker_max_continuous_watts': 150.0, 'listening_distance_m': 3.0,
}

PRESETS = {
    'balanced-pro-21-garage': (
        'Balanced 4.9 Vrms interface, 26 dB amplifier and 89 dB mains of a 2.1 garage system', _GARAGE_PRO),
    'consumer-rca-bookshelf': (
        '2.0 Vrms RCA DAC, integrated amplifier and garage bookshelf speakers', {
            'digital_trim_db': -9.0, 'eq_max_cut_db': -4.0, 'limiter_ceiling_dbfs': -1.0, 'bit_depth': 16,
            'play_cap_minutes': 180.0, 'dac_max_vrms': 2.0, 'dac_dynamic_range_db': 108.0,
            'output_topology': 'unbalanced_rca', 'amp_gain_db': 29.0, 'amp_rated_watts': 60.0,
            'load_impedance_ohm': 8.0, 'amp_snr_db': 100.0, 'speaker_sensitivity_db_283v1m': 87.0,
            'speaker_max_continuous_watts': 80.0, 'listening_distance_m': 2.5}),
    'wide-open-pa-amp-hiss': (
        '36 dB PA amplifier at full gain behind -28 dB of digital trim', {
            'digital_trim_db': -28.0, 'limiter_ceiling_dbfs': -1.0, 'bit_depth': 24,
            'dac_max_vrms': 4.0, 'dac_dynamic_range_db': 108.0, 'output_topology': 'balanced_trs_xlr',
            'amp_gain_db': 36.0, 'amp_rated_watts': 400.0, 'load_impedance_ohm': 8.0, 'amp_snr_db': 104.0,
            'speaker_sensitivity_db_1w1m': 98.0, 'speaker_max_continuous_watts': 300.0,
            'listening_distance_m': 2.0, 'target_spl_db': 105.0}),
    'hot-dac-clips-amp-input': (
        '+18 dBu interface straight into a 0.775 Vrms consumer amplifier input', {
            'limiter_ceiling_dbfs': -0.1, 'bit_depth': 24, 'dac_max_vrms': 6.153, 'dac_dynamic_range_db': 118.0,
            'output_topology': 'balanced_trs_xlr', 'amp_gain_db': 31.0, 'amp_rated_watts': 100.0,
            'load_impedance_ohm': 8.0, 'amp_input_sensitivity_vrms': 0.775, 'amp_snr_db': 100.0,
            'speaker_sensitivity_db_1w1m': 88.0, 'speaker_max_continuous_watts': 120.0,
            'listening_distance_m': 3.0}),
    'high-eff-horn-tweeter-hiss': (
        '104 dB compression driver on a noisy 32 dB amplifier', {
            'digital_trim_db': -12.0, 'limiter_ceiling_dbfs': -3.0, 'bit_depth': 24, 'dac_max_vrms': 2.0,
            'dac_dynamic_range_db': 110.0, 'output_topology': 'unbalanced_rca', 'amp_gain_db': 32.0,
            'amp_rated_watts': 100.0, 'load_impedance_ohm': 8.0, 'amp_output_noise_uv': 1500.0,
            'speaker_sensitivity_db_1w1m': 104.0, 'speaker_max_continuous_watts': 80.0,
            'listening_distance_m': 2.0}),
    'positive-digital-boost-refused': (
        'The balanced garage chain at low amplifier gain with a +4 dB digital boost', {
            **_GARAGE_PRO, 'digital_trim_db': 4.0, 'amp_gain_db': 14.0}),
    'unsafe-limiter-0dbfs': (
        'The balanced garage chain with a limiter that does nothing', {**_GARAGE_PRO, 'limiter_ceiling_dbfs': 0.0}),
    'play-cap-exceeded-300m': (
        'The balanced garage chain with a play cap of 5 hours', {**_GARAGE_PRO, 'play_cap_minutes': 300.0}),
}


def preset_setup(name):
    """The ``ChainSetup`` of a built-in preset."""
    if not isinstance(name, str) or name not in PRESETS:
        raise GainStagingError(f"preset: unknown {ascii(name)}; use one of {', '.join(PRESETS)}")
    return ChainSetup.from_mapping(PRESETS[name][1])


def evaluate_preset(name):
    """The report of a built-in preset."""
    return evaluate_chain(preset_setup(name), name)


# --- JSON input -------------------------------------------------------------------------------------------------------

def _check_depth(text):
    """Refuse deep nesting before the recursive JSON parser sees it."""
    depth, in_text, escaped = 0, False, False
    for char in text:
        if in_text:
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_text = False
        elif char == '"':
            in_text = True
        elif char in '[{':
            depth += 1
            if depth > MAX_NESTING_DEPTH:
                raise GainStagingError(f'input: is nested deeper than {MAX_NESTING_DEPTH} levels')
        elif char in ']}':
            depth -= 1


def _no_constant(token):
    raise GainStagingError(f'input: {token} is not allowed')


def _unique_object(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise GainStagingError('input: has the same field twice')
    return values


def parse_chain_json(data):
    """A ``ChainSetup`` from JSON bytes, within the size and nesting limits."""
    if len(data) > MAX_INPUT_BYTES:
        raise GainStagingError(f'input: is larger than {MAX_INPUT_BYTES} bytes')
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise GainStagingError('input: is not UTF-8') from None
    _check_depth(text)
    try:
        values = json.loads(text, parse_constant=_no_constant, object_pairs_hook=_unique_object)
    except GainStagingError:
        raise
    except json.JSONDecodeError as error:
        raise GainStagingError(f'input: is not valid JSON ({error.msg}, line {error.lineno})') from None
    except ValueError:  # an integer with thousands of digits
        raise GainStagingError('input: has a number that is too long') from None
    if not isinstance(values, dict):
        raise GainStagingError('input: must be a JSON object')
    return ChainSetup.from_mapping(values)


def _read_input(path):
    """At most one byte more than allowed, from a file or from standard input for ``-``."""
    try:
        if path == '-':
            if sys.stdin is None:
                raise GainStagingError('input: standard input is closed')
            return sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        with open(path, 'rb') as file:
            return file.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise GainStagingError(f'input: cannot be read ({error.strerror or type(error).__name__})') from None


# --- Command line -----------------------------------------------------------------------------------------------------

def _report_text(report):
    digital, dac, preamp, amp, ear = report.digital, report.dac, report.preamp, report.amp, report.acoustic
    rows = [
        ('Digital peak', f'{digital.effective_peak_dbfs:.1f} dBFS',
         f'quantization floor {digital.quant_noise_dbfs:.1f} dBFS'),
        ('DAC output', f'{dac.dac_peak_vrms:.3g} Vrms',
         f'{dac.dac_peak_dbu:+.1f} dBu, noise {dac.dac_noise_dbu:.1f} dBu')]
    if preamp:
        rows.append(('Preamp output', f'{preamp.preamp_output_vrms:.3g} Vrms',
                     f'{preamp.preamp_gain_db:+.1f} dB, noise {preamp.preamp_output_noise_vrms * 1e6:.3g} uV'))
    rows += [
        ('Amp input', f'{amp.amp_input_vrms:.3g} Vrms',
         f'clips at {amp.amp_input_clip_vrms:.3g} Vrms, margin {amp.amp_input_clip_margin_db:+.1f} dB'),
        ('Amp output', f'{amp.amp_peak_vrms_unclamped:.3g} Vrms',
         f'clips at {amp.amp_clip_vrms:.3g} Vrms, headroom {amp.amp_headroom_db:+.1f} dB'),
        ('Amp noise', f'{amp.amp_output_noise_uv:.0f} uV', f'mostly {amp.dominant_noise_source}'),
        ('Speaker', f'{ear.speaker_peak_watts:.3g} W',
         f'thermal margin {ear.speaker_thermal_margin_db:+.1f} dB'),
        ('Clean maximum', f'{ear.max_clean_spl_db:.1f} dB SPL', f'at 0 dBFS now {ear.peak_spl_at_0dbfs_db:.1f} dB SPL'),
        ('Hiss at the ear', f'{ear.hiss_spl_at_listening_pos_db:.1f} dB SPL',
         f'{ear.acoustic_hiss_class}, system SNR {ear.system_snr_db:.1f} dB'),
        ('Tightest stage', report.clip_bottleneck_stage,
         f'{report.clip_margins_db[report.clip_bottleneck_stage]:+.1f} dB')]
    lines = [f'{report.status}  {report.name}']
    lines += [f'  {label:<16} {value:<16} {note}' for label, value, note in rows]
    lines += [f'  [{finding.severity}] {finding.code}: {finding.message}' for finding in report.findings]
    lines.append(f'  Recommendation: {report.recommendation.summary}')
    return '\n'.join(lines)


def _json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _all_presets(as_json):
    reports = [evaluate_preset(name) for name in PRESETS]
    severity = ('PASS', 'WARN', 'FAIL')
    status = max((report.status for report in reports), key=severity.index)
    code = max(report.exit_code for report in reports)
    if as_json:
        return code, _json_text({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_set', 'applied': False,
                                 'live_sound_changed': False, 'ok': code == 0, 'status': status,
                                 'reports': [report.to_dict() for report in reports]})
    summary = [f'  {report.status}  {report.name:<32} '
               f'{report.acoustic.hiss_spl_at_listening_pos_db:>6.1f} dB SPL hiss  {report.clip_bottleneck_stage}'
               for report in reports]
    return code, '\n\n'.join([*map(_report_text, reports), '\n'.join(['Summary:', *summary])])


def _run(options):
    """Exit status and output text of parsed options."""
    if options.list_presets:
        if options.json:
            return 0, _json_text([{'name': name, 'description': text} for name, (text, _) in PRESETS.items()])
        return 0, '\n'.join(f'{name:<32} {text}' for name, (text, _) in PRESETS.items())
    if options.all:
        return _all_presets(options.json)
    if options.preset is not None:
        report = evaluate_preset(options.preset)
    else:
        report = evaluate_chain(parse_chain_json(_read_input(options.input)))
    return report.exit_code, _json_text(report.to_dict()) if options.json else _report_text(report)


def _write(stream, text=''):
    """Write and flush. If the reader left, drop the rest, so that the exit status stays the verdict."""
    if stream is None:  # closed before the start
        return
    try:
        stream.write(text)
        stream.flush()
    except BrokenPipeError:
        try:  # keep the flush at exit from failing again
            descriptor = stream.fileno()
        except (OSError, ValueError):  # not a real file
            return
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, descriptor)
        os.close(null)


def _parser():
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.gain_staging_engine', allow_abbrev=False,
        description='Calculate levels, clip margins and hiss of a playback chain from DAC to ear. Read-only.',
        epilog='Exit status: 0 PASS or WARN, 1 FAIL (with --all: any FAIL), 2 invalid input or wrong arguments.')
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--preset', metavar='NAME', help='evaluate one built-in preset')
    which.add_argument('--all', action='store_true', help='evaluate every preset')
    which.add_argument('--list-presets', action='store_true', help='print the presets and exit')
    which.add_argument('--input', metavar='PATH', help='evaluate a JSON object of chain fields; - is standard input')
    parser.add_argument('--json', action='store_true', help='print JSON')
    return parser


def main(argv=None):
    """Run the command line and return the exit status: 0 PASS or WARN, 1 FAIL, 2 invalid input."""
    try:
        options = _parser().parse_args(argv)
    except SystemExit as stop:  # --help or wrong arguments; argparse has printed, but not flushed
        _write(sys.stdout)
        _write(sys.stderr)
        return stop.code
    try:
        code, text = _run(options)
    except GainStagingError as error:
        if options.json:
            _write(sys.stdout, _json_text({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False,
                                           'status': 'ERROR', 'error': str(error)}) + '\n')
        _write(sys.stderr, f'error: {error}\n')
        return 2
    _write(sys.stdout, text + '\n')
    return code


if __name__ == '__main__':
    sys.exit(main())
