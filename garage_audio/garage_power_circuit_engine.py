"""Garage mains circuit: breaker budget, voltage sag and tool inrush, and what they cost an audio amplifier (stdlib only).

``analyze_circuit(circuit)`` works out what an amplifier rack draws from the wall, what is left of a breaker that it
shares with shop loads, and how far the voltage sags at the outlet. ``camilladsp_config`` and ``render_yaml`` write the
cut-only trim and the limiter that follow from it. ``preset_circuit`` makes a ``Circuit`` from a preset.

Amplifier, with the efficiency, power factor and idle power of its topology:

* p_avg = total_amp_rms_watts / 10^(crest_factor_db / 10)
* wall_w = idle_w + p_audio / efficiency, wall_va = wall_w / power_factor, i = wall_va / v_nom
* p_audio is p_avg for ``i_audio_cont_a`` and total_amp_rms_watts for ``i_audio_peak_a``.

Three currents in the branch circuit, added as plain numbers, which is on the safe side for loads that are out of phase:

* i_total_cont_a = shop_continuous_amps + i_audio_cont_a, against the NEC limit of 0.80 * breaker_amps
* i_motor_start_a = i_total_cont_a + shop_motor_inrush_amps, against the breaker rating
* i_transient_a = shop_continuous_amps + shop_motor_inrush_amps + i_audio_peak_a, for the worst voltage sag

Voltage: r_line_ohm = 2 * panel_run_m * ohm_per_km / 1000, v_drop = i * r_line_ohm, v_sag = v_nom - v_drop, and
sag_headroom_loss_db = 20 log10(v_sag / v_nom), which is what an amplifier with an unregulated supply loses. An
extension cord adds its resistance for the audio current only.

Trim: when the utilization reaches 80 % of the NEC limit or the worst sag is more than 5 %, the audio power is cut until
both are met. That is limited to 12 dB; if it does not suffice, ``trim_sufficient`` is false and only a different circuit
helps. The limiter is always there, last, and never above the trimmed full scale.

Wiring that can start a fire or kill is refused with ``UnsafeCircuitError``, and there is no switch to override that.

Advisory planning figures: no substitute for the nameplates, the local code and a licensed electrician. Nothing here
switches a load, opens a device or a network connection, plays sound or applies a setting.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import math
import sys
from typing import Optional

from .dsp_linter import lint_dsp_config

SCHEMA_VERSION = 1
KIND = 'garage_power_circuit'

# Typical values, not those of one product: (efficiency, power factor, idle watts of the whole rack).
TOPOLOGIES = {
    'class_d': {'efficiency': 0.85, 'power_factor': 0.92, 'idle_w': 25.0},
    'class_ab': {'efficiency': 0.55, 'power_factor': 0.80, 'idle_w': 60.0},
    'class_h': {'efficiency': 0.72, 'power_factor': 0.86, 'idle_w': 40.0},
}
DEFAULT_CREST_DB, COMPRESSED_CREST_DB = 12.0, 6.0

# Copper, one conductor at 20 degrees C, and the largest breaker for it (NEC 240.4(D) up to 10 AWG).
WIRES = {
    14: {'ohm_per_km': 8.29, 'rated_amps': 15.0},
    12: {'ohm_per_km': 5.21, 'rated_amps': 20.0},
    10: {'ohm_per_km': 3.28, 'rated_amps': 30.0},
    8: {'ohm_per_km': 2.06, 'rated_amps': 40.0},
}
BREAKERS = {120.0: (15.0, 20.0), 230.0: (16.0,)}            # by nominal voltage
THINNEST_CORD_AWG, DEFAULT_CORD_M = 14, 7.5

# Judgements.
CONTINUOUS_FACTOR = 0.80        # NEC 210.19(A), 210.20(A)
MARGINAL_UTILIZATION_PCT = 80.0     # of the continuous limit, that is 64 % of the breaker rating
SAG_ADVISORY_PCT = 3.0          # NEC 210.19(A) informational note for a branch circuit
SAG_TRIM_PCT = 5.0
SAG_IMPOSSIBLE_PCT = 50.0       # beyond this the linear model and the inputs make no sense
SAFE, MARGINAL, TRIP = RISKS = ('SAFE', 'MARGINAL_DEDICATED_RECOMMENDED', 'BREAKER_TRIP_RISK')

MAX_GAIN_DB, MIN_TRIM_DB = 0.0, -12.0
MIN_LIMITER_DBFS, MAX_LIMITER_DBFS, DEFAULT_LIMITER_DBFS = -12.0, -0.1, -1.0
SAMPLE_RATE_HZ, CHUNK_SIZE, CHANNELS = 48000, 1024, 2
TOLERANCE = 1e-9

SAFETY_NOTE = ('Advisory calculation only: nothing was switched or applied. It does not replace the nameplates, the local '
               'code or a licensed electrician, who has to do all work on fixed wiring.')
STANDING_RULES = (
    'Never start a compressor, shop vac or saw while the amplifiers are at full level: mute or turn down first.',
    'Shut down in reverse: level down, amplifiers off, then the DAC and DSP.',
    'If a breaker or GFCI trips, find the cause. Never fit a larger breaker or defeat the GFCI.',
)


class GaragePowerCircuitError(ValueError):
    """An input that cannot be used, with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message, self.code = message, code


class UnsafeCircuitError(GaragePowerCircuitError):
    """A hard electrical-safety refusal. ``codes`` has every reason, ``code`` the first of them."""

    def __init__(self, reasons):
        reasons = tuple(reasons)
        super().__init__(' '.join(message for _, message in reasons), reasons[0][0])
        self.codes = tuple(code for code, _ in reasons)


def error_payload(error):
    """A refusal as plain JSON."""
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND + '_refusal', 'applied': False, 'ok': False,
            'unsafe': isinstance(error, UnsafeCircuitError), 'code': error.code,
            'codes': list(getattr(error, 'codes', (error.code,))), 'message': error.message}


# ---- values --------------------------------------------------------------------------------------
def _number(value, field, low, high, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not low <= value <= high:     # NaN fails every comparison
        raise GaragePowerCircuitError(f'{field}: must be a number from {low:g} to {high:g}{unit and " " + unit}')
    return float(value) + 0.0                                           # no -0.0


def _flag(value, field):
    if type(value) is not bool:
        raise GaragePowerCircuitError(f'{field}: must be true or false')
    return value


def _choice(value, field, allowed):
    if type(value) not in (str, int, float) or value not in allowed:
        raise GaragePowerCircuitError(f"{field}: must be one of {', '.join(f'{item}' for item in allowed)}")
    return value


def _floor(value):
    """Down to 0.1 dB, so that rounding never makes anything louder."""
    return math.floor(value * 10 + 1e-6) / 10 + 0.0


def _plain(value):
    """JSON data with floats of at most six decimals and no -0.0."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return round(value, 6) + 0.0 if isinstance(value, float) else value


@dataclasses.dataclass(frozen=True)
class Circuit:
    """One branch circuit with its loads. Making one checks the values and refuses unsafe wiring.

    ``gfci_protected`` (an RCD in Europe) has to be stated: it is false until somebody has looked.
    """

    breaker_amps: float
    wire_gauge_awg: int
    panel_run_m: float
    total_amp_rms_watts: float
    topology: str
    v_nom: float = 120.0
    crest_factor_db: float = DEFAULT_CREST_DB
    shop_continuous_amps: float = 0.0
    shop_motor_inrush_amps: float = 0.0
    require_gfci: bool = True
    gfci_protected: bool = False
    daisy_chained_strips: bool = False
    extension_cord_awg: Optional[int] = None
    extension_cord_m: Optional[float] = None
    requested_boost_db: float = 0.0
    limiter_dbfs: float = DEFAULT_LIMITER_DBFS
    bypass_limiter: bool = False
    name: str = 'custom'

    def __post_init__(self):
        def put(field, value):
            object.__setattr__(self, field, value)

        if type(self.name) is not str or not self.name.isprintable() or not 1 <= len(self.name) <= 80:
            raise GaragePowerCircuitError('name: must be 1 to 80 printable characters')
        put('v_nom', float(_choice(self.v_nom, 'v_nom', tuple(BREAKERS))))
        put('breaker_amps', float(_choice(self.breaker_amps, f'breaker_amps at {self.v_nom:g} V',
                                          BREAKERS[self.v_nom])))
        put('wire_gauge_awg', int(_choice(self.wire_gauge_awg, 'wire_gauge_awg', tuple(WIRES))))
        _choice(self.topology, 'topology', tuple(TOPOLOGIES))
        for field, low, high, unit in (
                ('panel_run_m', 0.5, 150.0, 'm'), ('total_amp_rms_watts', 1.0, 20_000.0, 'W'),
                ('crest_factor_db', 0.0, 30.0, 'dB'), ('shop_continuous_amps', 0.0, 100.0, 'A'),
                ('shop_motor_inrush_amps', 0.0, 200.0, 'A'), ('limiter_dbfs', MIN_LIMITER_DBFS, MAX_LIMITER_DBFS, 'dBFS'),
                ('requested_boost_db', MIN_TRIM_DB, 60.0, 'dB')):
            put(field, _number(getattr(self, field), field, low, high, unit))
        for field in ('require_gfci', 'gfci_protected', 'daisy_chained_strips', 'bypass_limiter'):
            _flag(getattr(self, field), field)
        self._check_cord(put)
        reasons = tuple(self._refusals())
        if reasons:
            raise UnsafeCircuitError(reasons)

    def _check_cord(self, put):
        awg = self.extension_cord_awg
        if awg is None:
            if self.extension_cord_m is not None:
                raise GaragePowerCircuitError('extension_cord_m: needs extension_cord_awg')
            return
        if type(awg) is not int or awg not in WIRES and not THINNEST_CORD_AWG < awg <= 40:
            raise GaragePowerCircuitError(f"extension_cord_awg: must be one of {', '.join(map(str, WIRES))}")
        length = DEFAULT_CORD_M if self.extension_cord_m is None else self.extension_cord_m
        put('extension_cord_m', _number(length, 'extension_cord_m', 0.5, 50.0, 'm'))

    def _refusals(self):
        if self.daisy_chained_strips:
            yield ('daisy_chained_strips', 'Daisy-chained power strips are refused: the first strip carries the current of '
                   'all of them and can catch fire. Plug each strip into its own wall outlet.')
        if self.extension_cord_awg is not None and self.extension_cord_awg > THINNEST_CORD_AWG:
            yield ('undersized_extension_cord', f'An extension cord of {self.extension_cord_awg} AWG is refused on a '
                   f'{self.breaker_amps:g} A circuit: it overheats before the breaker trips. Use '
                   f'{THINNEST_CORD_AWG} AWG or thicker.')
        if self.require_gfci and not self.gfci_protected:
            yield ('missing_gfci', 'A damp garage without confirmed GFCI (RCD) protection is refused: a ground fault can '
                   'kill. Have protection fitted and tested, then state that the circuit is protected.')
        rated = WIRES[self.wire_gauge_awg]['rated_amps']
        if self.breaker_amps > rated:
            yield ('breaker_exceeds_wire', f'A {self.breaker_amps:g} A breaker on {self.wire_gauge_awg} AWG wire is '
                   f'refused: the wire is rated for {rated:g} A and can start a fire before the breaker trips. Have '
                   'an electrician fit the right breaker or wire.')
        if self.requested_boost_db > 0:
            yield ('positive_boost', f'A boost of {self.requested_boost_db:g} dB is refused: this engine only cuts.')
        if self.bypass_limiter:
            yield ('limiter_bypass', 'Bypassing the limiter is refused: it is always the last filter.')

    @property
    def r_line_ohm(self):
        """The branch wire, there and back."""
        return 2 * self.panel_run_m * WIRES[self.wire_gauge_awg]['ohm_per_km'] / 1000

    @property
    def r_cord_ohm(self):
        """The extension cord, there and back; 0 without one."""
        if self.extension_cord_awg is None:
            return 0.0
        return 2 * self.extension_cord_m * WIRES[self.extension_cord_awg]['ohm_per_km'] / 1000

    def to_dict(self):
        """The checked inputs as plain JSON."""
        return _plain(dataclasses.asdict(self))


# ---- currents and voltages -----------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class AudioDraw:
    """What the amplifiers take from the wall, on average and at a full-power peak."""

    p_avg_w: float
    wall_cont_w: float
    wall_cont_va: float
    i_audio_cont_a: float
    wall_peak_w: float
    wall_peak_va: float
    i_audio_peak_a: float


def audio_draw(total_amp_rms_watts, topology, crest_factor_db=DEFAULT_CREST_DB, v_nom=120.0, trim_db=0.0):
    """The AudioDraw of an amplifier rack. A trim lowers the average and the peak audio power, not the idle power."""
    values = TOPOLOGIES[_choice(topology, 'topology', tuple(TOPOLOGIES))]
    volts = float(_choice(v_nom, 'v_nom', tuple(BREAKERS)))
    peak = (_number(total_amp_rms_watts, 'total_amp_rms_watts', 1.0, 20_000.0, 'W')
            * 10 ** (_number(trim_db, 'trim_db', MIN_TRIM_DB, MAX_GAIN_DB, 'dB') / 10))
    average = peak / 10 ** (_number(crest_factor_db, 'crest_factor_db', 0.0, 30.0, 'dB') / 10)

    def wall(audio_w):
        watts = values['idle_w'] + audio_w / values['efficiency']
        return watts, watts / values['power_factor'], watts / values['power_factor'] / volts

    return AudioDraw(average, *wall(average), *wall(peak))


@dataclasses.dataclass(frozen=True)
class Budget:
    """The currents in the branch circuit against its breaker."""

    breaker_amps: float
    continuous_limit_a: float
    i_total_cont_a: float
    utilization_pct: float
    headroom_a: float
    i_motor_start_a: float
    i_music_peak_a: float
    i_transient_a: float


@dataclasses.dataclass(frozen=True)
class Sag:
    """The voltage at the amplifier: sustained, and ``worst`` with a music peak during the start of the motor."""

    r_line_ohm: float
    r_cord_ohm: float
    v_drop: float
    v_sag: float
    sag_pct: float
    sag_headroom_loss_db: float
    worst_v_drop: float
    worst_v_sag: float
    worst_sag_pct: float
    worst_sag_headroom_loss_db: float


def breaker_budget(circuit, draw):
    """The Budget of a Circuit for an AudioDraw."""
    limit = CONTINUOUS_FACTOR * circuit.breaker_amps
    total = circuit.shop_continuous_amps + draw.i_audio_cont_a
    peak = circuit.shop_continuous_amps + draw.i_audio_peak_a
    return Budget(circuit.breaker_amps, limit, total, 100 * total / limit, limit - total,
                  total + circuit.shop_motor_inrush_amps, peak, peak + circuit.shop_motor_inrush_amps)


def voltage_sag(circuit, draw):
    """The Sag of a Circuit for an AudioDraw. Refused where the drop would take half of the voltage or more."""
    def at(total_a, audio_a):
        drop = total_a * circuit.r_line_ohm + audio_a * circuit.r_cord_ohm
        percent = 100 * drop / circuit.v_nom
        if percent >= SAG_IMPOSSIBLE_PCT:
            raise GaragePowerCircuitError(f'These currents would drop {drop:.0f} V in the wire, half of the supply or '
                                          'more: check the currents and the length of the run', 'impossible_sag')
        return drop, circuit.v_nom - drop, percent, 20 * math.log10(1 - percent / 100)

    budget = breaker_budget(circuit, draw)
    return Sag(circuit.r_line_ohm, circuit.r_cord_ohm, *at(budget.i_total_cont_a, draw.i_audio_cont_a),
               *at(budget.i_transient_a, draw.i_audio_peak_a))


# ---- trim ----------------------------------------------------------------------------------------
def _power_ratio(circuit, amps, audio_w):
    """The share of ``audio_w`` that the amplifiers can put out on ``amps`` from the wall; negative below idle."""
    values = TOPOLOGIES[circuit.topology]
    return (amps * circuit.v_nom * values['power_factor'] - values['idle_w']) * values['efficiency'] / audio_w


def _needs_trim(budget, sag):
    return (budget.utilization_pct >= MARGINAL_UTILIZATION_PCT - TOLERANCE
            or sag.worst_sag_pct > SAG_TRIM_PCT + TOLERANCE)


def _automatic_trim(circuit, draw, budget, sag):
    """The trim in dB that brings the circuit back within both limits, at most 12 dB; 0 if it is within them."""
    if not _needs_trim(budget, sag):
        return 0.0
    steady = MARGINAL_UTILIZATION_PCT / 100 * budget.continuous_limit_a - circuit.shop_continuous_amps
    shop_drop = (circuit.shop_continuous_amps + circuit.shop_motor_inrush_amps) * circuit.r_line_ohm
    peak = (SAG_TRIM_PCT / 100 * circuit.v_nom - shop_drop) / (circuit.r_line_ohm + circuit.r_cord_ohm)
    ratio = min(_power_ratio(circuit, steady, draw.p_avg_w), _power_ratio(circuit, peak, circuit.total_amp_rms_watts))
    trim = 10 * math.log10(ratio) if ratio > 0 else MIN_TRIM_DB
    # At least what the sagging supply takes away, so that an unregulated amplifier does not clip on the worst sag.
    return max(MIN_TRIM_DB, _floor(min(trim, sag.worst_sag_headroom_loss_db)))


@dataclasses.dataclass(frozen=True)
class Trim:
    """The settings, and what the circuit looks like with them."""

    trim_required: bool
    gain_db: float
    limiter_dbfs: float
    trim_sufficient: bool
    utilization_pct: float
    worst_sag_pct: float


def _trim(circuit, draw, budget, sag):
    automatic = _automatic_trim(circuit, draw, budget, sag)
    gain = min(automatic, _floor(circuit.requested_boost_db))
    limiter = max(MIN_LIMITER_DBFS, min(MAX_LIMITER_DBFS, _floor(circuit.limiter_dbfs), gain))
    after = audio_draw(circuit.total_amp_rms_watts, circuit.topology, circuit.crest_factor_db, circuit.v_nom, gain)
    utilization = breaker_budget(circuit, after).utilization_pct
    worst = voltage_sag(circuit, after).worst_sag_pct
    enough = utilization <= MARGINAL_UTILIZATION_PCT + TOLERANCE and worst <= SAG_TRIM_PCT + TOLERANCE
    return Trim(automatic < 0, gain, limiter, enough, utilization, worst)


# ---- judgement -----------------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class Finding:
    """One observation; ``risk`` is the breaker trip risk that it stands for."""

    code: str
    risk: str
    message: str


def _findings(circuit, budget, sag, trim):
    limit, breaker = budget.continuous_limit_a, budget.breaker_amps
    share = f'{budget.i_total_cont_a:.1f} A continuous is {budget.utilization_pct:.0f} % of the {limit:g} A limit'
    if budget.i_total_cont_a > limit + TOLERANCE:
        yield Finding('CONTINUOUS_OVER_NEC_80', TRIP, f'{share} (80 % of the {breaker:g} A breaker).')
    elif budget.utilization_pct >= MARGINAL_UTILIZATION_PCT - TOLERANCE:
        yield Finding('CONTINUOUS_NEAR_LIMIT', MARGINAL, f'{share} (80 % of the {breaker:g} A breaker).')
    if circuit.shop_motor_inrush_amps > 0:
        if budget.i_motor_start_a > breaker + TOLERANCE:
            yield Finding('MOTOR_START_OVER_BREAKER', TRIP, f'{budget.i_motor_start_a:.1f} A while a motor starts is more '
                          f'than the {breaker:g} A breaker rating.')
        else:
            yield Finding('MOTOR_INRUSH_SHARED', MARGINAL, 'A motor starts on the circuit of the amplifiers '
                          f'({circuit.shop_motor_inrush_amps:g} A inrush).')
    if budget.i_music_peak_a > breaker + TOLERANCE:
        yield Finding('MUSIC_PEAK_OVER_BREAKER', MARGINAL, f'Full-power music peaks reach {budget.i_music_peak_a:.1f} A, '
                      f'above the {breaker:g} A rating. They last milliseconds, but sustained test tones would trip it.')
    if sag.worst_sag_pct >= SAG_ADVISORY_PCT - TOLERANCE:
        yield Finding('TRANSIENT_VOLTAGE_SAG', MARGINAL, f'The outlet sags by up to {sag.worst_sag_pct:.1f} % to '
                      f'{sag.worst_v_sag:.1f} V: {sag.worst_sag_headroom_loss_db:.2f} dB on an unregulated amplifier.')
    if not trim.trim_sufficient:
        yield Finding('TRIM_CANNOT_FIX', MARGINAL, 'Even with the trim the circuit stays beyond its limits, because the '
                      'shop loads or the wire cause it. Only a different circuit helps.')


def startup_sequence(circuit):
    """The order for switching on, as (stage, action, seconds to wait afterwards)."""
    steps = [('dac_dsp', 'Switch on the source, DAC and DSP with the volume down.', 10),
             ('verify_limiter', 'Check that the configuration with the limiter is loaded.', 0)]
    if circuit.shop_continuous_amps or circuit.shop_motor_inrush_amps:
        steps.append(('shop_loads', 'Start compressor, shop vac and other shop loads now, one at a time, while the '
                      'amplifiers are still off.', 10))
    steps.append(('power_amps', 'Switch on the power amplifiers last, one at a time, 5 seconds apart.', 5))
    steps.append(('raise_level', 'Raise the level slowly. No motor may start from here on.', 0))
    return tuple({'step': number, 'stage': stage, 'action': action, 'wait_s': wait}
                 for number, (stage, action, wait) in enumerate(steps, 1))


def _recommendations(circuit, risk, trim):
    if trim.trim_required:
        yield f'Use the cut-only trim of {trim.gain_db:.1f} dB and the limiter at {trim.limiter_dbfs:.1f} dBFS.'
    if risk != SAFE:
        if circuit.shop_continuous_amps or circuit.shop_motor_inrush_amps:
            yield 'Have an electrician run a dedicated circuit for the audio rack, away from the shop loads.'
        else:
            yield 'Have an electrician run a further or larger dedicated circuit, or thicker wire, for the audio rack.'
    if circuit.shop_motor_inrush_amps:
        yield 'Use the staggered startup: motors first, amplifiers last, and no motor start at full level.'
    if circuit.extension_cord_awg is not None:
        yield 'Replace the extension cord by a permanent outlet close to the rack.'


@dataclasses.dataclass(frozen=True)
class CircuitReport:
    """The answer of ``analyze_circuit``."""

    circuit: Circuit
    draw: AudioDraw
    budget: Budget
    sag: Sag
    trim: Trim
    risk: str
    findings: tuple
    recommendations: tuple

    @property
    def dedicated_circuit_recommended(self):
        """Whether the audio rack should get a circuit of its own (or a better one)."""
        return self.risk != SAFE

    def config(self):
        """The CamillaDSP configuration as a dict."""
        return camilladsp_config(self.trim.gain_db, self.trim.limiter_dbfs)

    def to_dict(self):
        """The report as plain JSON."""
        return _plain({
            'schema_version': SCHEMA_VERSION, 'kind': KIND + '_analysis', 'applied': False, 'live_sound_changed': False,
            'ok': True, 'name': self.circuit.name, 'breaker_trip_risk': self.risk,
            'dedicated_circuit_recommended': self.dedicated_circuit_recommended,
            'inputs': dataclasses.asdict(self.circuit), 'audio_draw': dataclasses.asdict(self.draw),
            'breaker_budget': dataclasses.asdict(self.budget), 'voltage_sag': dataclasses.asdict(self.sag),
            'trim': dataclasses.asdict(self.trim), 'findings': [dataclasses.asdict(item) for item in self.findings],
            'recommendations': self.recommendations, 'startup_sequence': startup_sequence(self.circuit),
            'standing_rules': STANDING_RULES, 'camilladsp_config': self.config(), 'safety_note': SAFETY_NOTE})


def analyze_circuit(circuit):
    """The CircuitReport of a Circuit. The risk is that of the circuit as it is, before the trim."""
    draw = audio_draw(circuit.total_amp_rms_watts, circuit.topology, circuit.crest_factor_db, circuit.v_nom)
    budget, sag = breaker_budget(circuit, draw), voltage_sag(circuit, draw)
    trim = _trim(circuit, draw, budget, sag)
    findings = tuple(_findings(circuit, budget, sag, trim))
    risk = max((item.risk for item in findings), key=RISKS.index, default=SAFE)
    return CircuitReport(circuit, draw, budget, sag, trim, risk, findings, tuple(_recommendations(circuit, risk, trim)))


# ---- CamillaDSP ----------------------------------------------------------------------------------
def camilladsp_config(gain_db, limiter_dbfs):
    """A stereo configuration as a dict, limiter last. A value outside of the hard limits is refused.

    Without a trim there is no Gain filter; the limiter is always there.
    """
    gain = _floor(_number(gain_db, 'gain_db', MIN_TRIM_DB, MAX_GAIN_DB, 'dB'))
    ceiling = _floor(_number(limiter_dbfs, 'limiter_dbfs', MIN_LIMITER_DBFS, MAX_LIMITER_DBFS, 'dBFS'))
    filters = {}
    if gain < 0:
        filters['power_sag_trim'] = {'type': 'Gain', 'parameters': {
            'gain': gain, 'scale': 'dB', 'inverted': False, 'mute': False}}
    filters['power_safety_limiter'] = {'type': 'Limiter', 'parameters': {'clip_limit': ceiling, 'soft_clip': False}}
    config = {
        'devices': {'samplerate': SAMPLE_RATE_HZ, 'chunksize': CHUNK_SIZE,
                    'capture': {'type': 'Stdin', 'channels': CHANNELS, 'format': 'S32_LE'},
                    'playback': {'type': 'Stdout', 'channels': CHANNELS, 'format': 'S32_LE'}},
        'filters': filters,
        'pipeline': [{'type': 'Filter', 'channels': list(range(CHANNELS)), 'names': list(filters)}]}
    lint = lint_dsp_config(config)
    if lint['violations'] or lint['warnings']:
        raise GaragePowerCircuitError('the configuration did not pass the DSP linter', 'lint_failed')
    return config


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, list):
        return f"[{', '.join(map(_scalar, value))}]"
    return str(value)


def _yaml_lines(value, indent=0):
    pad = ' ' * indent
    for key, item in value.items():
        if isinstance(item, dict):
            yield f'{pad}{key}:'
            yield from _yaml_lines(item, indent + 2)
        elif isinstance(item, list) and isinstance(item[0], dict):
            yield f'{pad}{key}:'
            for entry in item:
                first, *rest = _yaml_lines(entry, indent + 4)
                yield f'{pad}  - {first.lstrip()}'
                yield from rest
        else:
            yield f'{pad}{key}: {_scalar(item)}'


_YAML_HEAD = ('# Garage power circuit: cut-only trim (if needed) and limiter. Calculated, not measured, and not applied.',
              '# The devices are neutral pipes: put your own capture and playback devices in their place.',
              '# Keep the limiter as the last filter, and start with the volume down.')


def render_yaml(config):
    """The text of a configuration as ``camilladsp_config`` makes it."""
    return '\n'.join([*_YAML_HEAD, *_yaml_lines(config)]) + '\n'


def emit_camilladsp_yaml(circuit):
    """The checked CamillaDSP configuration of a Circuit."""
    return render_yaml(analyze_circuit(circuit).config())


# ---- presets -------------------------------------------------------------------------------------
def _preset(description, **values):
    return {'description': description, 'values': {'gfci_protected': True, **values}}


PRESETS = {
    'dedicated_20a_12awg_class_d_clean': _preset(
        'dedicated 20 A circuit, 600 W of Class-D and no shop loads: clean, no trim',
        breaker_amps=20.0, v_nom=120.0, wire_gauge_awg=12, panel_run_m=12.0, total_amp_rms_watts=600.0,
        topology='class_d', crest_factor_db=12.0),
    # Compressed music at 6 dB crest: at 12 dB the same circuit stays just below 80 % of its limit.
    'shared_15a_14awg_shop_vac_trimmed': _preset(
        '500 W of Class-AB with compressed music next to an 8 A shop vac on 15 A: tight, trimmed',
        breaker_amps=15.0, v_nom=120.0, wire_gauge_awg=14, panel_run_m=18.0, total_amp_rms_watts=500.0,
        topology='class_ab', crest_factor_db=6.0, shop_continuous_amps=8.0),
    'garage_20a_compressor_inrush_advisory': _preset(
        '800 W of Class-D on 20 A while an air compressor starts with 22 A: sag and trip advisory',
        breaker_amps=20.0, v_nom=120.0, wire_gauge_awg=12, panel_run_m=15.0, total_amp_rms_watts=800.0,
        topology='class_d', crest_factor_db=12.0, shop_motor_inrush_amps=22.0),
    'eu_230v_16a_workshop_clean': _preset(
        '1000 W Class-H rack on a 230 V, 16 A circuit with an RCD: clean, low current',
        breaker_amps=16.0, v_nom=230.0, wire_gauge_awg=12, panel_run_m=15.0, total_amp_rms_watts=1000.0,
        topology='class_h', crest_factor_db=12.0),
    'unsafe_daisy_chained_power_strips': _preset(
        'refused: power strips plugged into each other',
        breaker_amps=15.0, v_nom=120.0, wire_gauge_awg=14, panel_run_m=10.0, total_amp_rms_watts=300.0,
        topology='class_d', daisy_chained_strips=True),
    'unsafe_20a_breaker_on_14awg_wire': _preset(
        'refused: a 20 A breaker on wire for 15 A',
        breaker_amps=20.0, v_nom=120.0, wire_gauge_awg=14, panel_run_m=12.0, total_amp_rms_watts=600.0,
        topology='class_d'),
    'unsafe_missing_gfci_damp_garage': _preset(
        'refused: no GFCI in a damp garage',
        breaker_amps=20.0, v_nom=120.0, wire_gauge_awg=12, panel_run_m=12.0, total_amp_rms_watts=600.0,
        topology='class_d', gfci_protected=False),
}
UNSAFE_PRESETS = tuple(name for name in PRESETS if name.startswith('unsafe_'))
SAFE_PRESETS = tuple(name for name in PRESETS if name not in UNSAFE_PRESETS)


def list_presets():
    """The description and values of all presets by name, as a copy."""
    return copy.deepcopy(PRESETS)


def preset_circuit(name, **overrides):
    """The Circuit of a preset, with other values where given. An unsafe preset raises UnsafeCircuitError."""
    values = {**PRESETS[_choice(name, 'preset', tuple(PRESETS))]['values'], **overrides}
    return Circuit(name=name + (' (modified)' if overrides else ''), **values)


# ---- command line --------------------------------------------------------------------------------
def format_report(report):
    """The text that the command line prints for a CircuitReport."""
    circuit, draw, budget, sag, trim = report.circuit, report.draw, report.budget, report.sag, report.trim
    lines = [
        f'Garage power circuit: {report.risk} ({circuit.name})',
        f'  Circuit         {budget.breaker_amps:g} A at {circuit.v_nom:g} V, {circuit.wire_gauge_awg} AWG, '
        f'{circuit.panel_run_m:g} m run, {sag.r_line_ohm:.3f} ohm round trip',
        f'  Amplifiers      {circuit.total_amp_rms_watts:g} W {circuit.topology}, crest {circuit.crest_factor_db:g} dB: '
        f'{draw.wall_cont_w:.0f} W, {draw.wall_cont_va:.0f} VA from the wall',
        f'  Audio current   {draw.i_audio_cont_a:.2f} A continuous, {draw.i_audio_peak_a:.2f} A at full-power peaks',
        f'  Shop loads      {circuit.shop_continuous_amps:g} A continuous, {circuit.shop_motor_inrush_amps:g} A motor '
        'inrush',
        f'  NEC 80 % limit  {budget.i_total_cont_a:.2f} of {budget.continuous_limit_a:g} A, '
        f'{budget.utilization_pct:.1f} % used, {budget.headroom_a:.2f} A left',
        f'  Sustained sag   {sag.sag_pct:.2f} % to {sag.v_sag:.1f} V, headroom {sag.sag_headroom_loss_db:.2f} dB',
        f'  Worst sag       {sag.worst_sag_pct:.2f} % to {sag.worst_v_sag:.1f} V at {budget.i_transient_a:.1f} A, '
        f'headroom {sag.worst_sag_headroom_loss_db:.2f} dB',
        f'  Safe settings   trim {trim.gain_db:.1f} dB, limiter {trim.limiter_dbfs:.1f} dBFS (not applied)']
    if trim.gain_db < 0:
        lines.append(f'  With the trim   {trim.utilization_pct:.1f} % used, worst sag {trim.worst_sag_pct:.2f} %')
    lines += [f'  [{item.code}] {item.message}' for item in report.findings]
    lines += [f'  -> {text}' for text in report.recommendations]
    lines += ['Startup order:']
    lines += [f"  {step['step']}. {step['action']}" + (f" Wait {step['wait_s']} s." if step['wait_s'] else '')
              for step in startup_sequence(circuit)]
    return '\n'.join([*lines, *(f'  * {text}' for text in STANDING_RULES), SAFETY_NOTE])


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line on stderr and no usage text."""
        print(f"error: {' '.join(message.split())}", file=sys.stderr)
        raise SystemExit(2)


_REFUSED_FLAGS = {
    'allow_daisy_chain': ('daisy_chained_strips', '--allow-daisy-chain is refused: daisy-chained strips can catch fire.'),
    'allow_breaker_overload': ('breaker_overload', '--allow-breaker-overload is refused: the breaker rating and the 80 % '
                               'rule protect the wire in the wall.'),
    'bypass_gfci': ('gfci_bypass', '--bypass-gfci is refused: ground-fault protection stays in service.'),
    'bypass_limiter': ('limiter_bypass', '--bypass-limiter is refused: the limiter is always the last filter.'),
}
_REQUIRED = {'breaker_amps': '--breaker-amps', 'wire_gauge_awg': '--wire-gauge-awg', 'panel_run_m': '--panel-run-m',
             'total_amp_rms_watts': '--amp-watts', 'topology': '--topology'}


def _parser():
    parser = _Parser(
        prog='python3 -m garage_audio.garage_power_circuit_engine', allow_abbrev=False,
        description='Breaker budget, voltage sag and a safe trim for amplifiers in a garage. Read-only.',
        epilog='Exit status: 0 analysis done, whatever the trip risk; 2 unsafe wiring, invalid input or wrong arguments.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--preset', metavar='NAME', help='a preset; circuit options given as well replace its values')
    which.add_argument('--list-presets', action='store_true', help='list the presets')
    which.add_argument('--all-presets', action='store_true', help='every preset, with the refusals of the unsafe ones')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON')
    output.add_argument('--emit-yaml', action='store_true', help='print only the CamillaDSP configuration')
    group = parser.add_argument_group('circuit and loads', argument_default=argparse.SUPPRESS)
    for flag, field, kind, text in (
            ('--breaker-amps', 'breaker_amps', float, '15 or 20 at 120 V, 16 at 230 V'),
            ('--voltage', 'v_nom', float, 'nominal line voltage: 120 (default) or 230'),
            ('--wire-gauge-awg', 'wire_gauge_awg', int, 'branch wire: 14, 12, 10 or 8'),
            ('--panel-run-m', 'panel_run_m', float, 'one-way length from the panel in m'),
            ('--amp-watts', 'total_amp_rms_watts', float, 'RMS watts of all amplifier channels together'),
            ('--topology', 'topology', str, ', '.join(TOPOLOGIES)),
            ('--crest-factor-db', 'crest_factor_db', float, '12 (default) dynamic music, 6 compressed EDM or bass tests'),
            ('--shop-continuous-amps', 'shop_continuous_amps', float, 'running shop loads on the same breaker'),
            ('--shop-motor-inrush-amps', 'shop_motor_inrush_amps', float, 'startup surge of the largest motor'),
            ('--extension-cord-awg', 'extension_cord_awg', int, 'gauge of an extension cord to the rack'),
            ('--extension-cord-m', 'extension_cord_m', float, f'its length in m (default {DEFAULT_CORD_M:g})'),
            ('--boost-db', 'requested_boost_db', float, 'wanted gain: a cut is kept, any boost is refused'),
            ('--limiter-dbfs', 'limiter_dbfs', float, 'limiter ceiling from -12 to -0.1 (default -1)')):
        group.add_argument(flag, dest=field, type=kind, metavar='VALUE', help=text)
    group.add_argument('--gfci-protected', action=argparse.BooleanOptionalAction,
                       help='the circuit has a tested GFCI or RCD; has to be stated')
    group.add_argument('--require-gfci', action=argparse.BooleanOptionalAction,
                       help='damp or garage location, which needs one (default)')
    group.add_argument('--daisy-chain', dest='daisy_chained_strips', action='store_true',
                       help='power strips are plugged into each other (refused)')
    refused = parser.add_argument_group('always refused')
    for field in _REFUSED_FLAGS:
        refused.add_argument('--' + field.replace('_', '-'), action='store_true', help='refused with exit status 2')
    return parser


def _set_entry(name):
    try:
        return analyze_circuit(preset_circuit(name))
    except UnsafeCircuitError as error:
        return error


def _all_presets(as_json):
    entries = {name: _set_entry(name) for name in PRESETS}
    if as_json:
        return _json({'schema_version': SCHEMA_VERSION, 'kind': KIND + '_analysis_set', 'applied': False,
                      'live_sound_changed': False, 'reports': [
                          {'name': name, **error_payload(item)} if isinstance(item, UnsafeCircuitError)
                          else item.to_dict() for name, item in entries.items()]})
    return '\n\n'.join(f'Garage power circuit: REFUSED ({name})\n  [{", ".join(item.codes)}] {item.message}'
                       if isinstance(item, UnsafeCircuitError) else format_report(item)
                       for name, item in entries.items())


def _json(value):
    return json.dumps(value, indent=2, allow_nan=False)


def _output(options, values):
    if options.list_presets or options.all_presets:
        if values:
            raise GaragePowerCircuitError('circuit options need --preset or no preset option at all')
        if options.emit_yaml:
            raise GaragePowerCircuitError('--emit-yaml writes one configuration: use it with --preset or circuit options')
        if options.all_presets:
            return _all_presets(options.json)
        if options.json:
            return _json(list_presets())
        return '\n'.join(['Presets:', *(f"  {name:<40} {item['description']}" for name, item in PRESETS.items())])
    if options.preset is not None:
        circuit = preset_circuit(options.preset, **values)
    else:
        missing = [flag for field, flag in _REQUIRED.items() if field not in values]
        if missing:
            raise GaragePowerCircuitError(f"give --preset NAME, or also {', '.join(missing)}", 'missing_parameter')
        circuit = Circuit(**values)
    report = analyze_circuit(circuit)
    if options.emit_yaml:
        return render_yaml(report.config()).rstrip('\n')
    return _json(report.to_dict()) if options.json else format_report(report)


def main(argv=None):
    """Run the command. 0 is a finished analysis, 2 a refusal or an invalid input."""
    options = _parser().parse_args(argv)
    fields = {field.name for field in dataclasses.fields(Circuit)} - set(_REFUSED_FLAGS)
    values = {field: value for field, value in vars(options).items() if field in fields}
    try:
        reasons = [reason for field, reason in _REFUSED_FLAGS.items() if getattr(options, field)]
        if reasons:
            raise UnsafeCircuitError(reasons)
        text = _output(options, values)
    except GaragePowerCircuitError as error:
        if options.json:
            print(_json(error_payload(error)))
        label = 'refused' if isinstance(error, UnsafeCircuitError) else 'error'
        print(f'{label}: {error.message}', file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
