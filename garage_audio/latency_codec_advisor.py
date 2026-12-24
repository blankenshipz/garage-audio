"""Audio chain latency, A/V lip-sync and transport/codec advisor (stdlib only).

``budget_chain_latency(spec)`` adds up the delay from the transport to the ear and judges it for a use case.
``evaluate_codec_quality(spec)`` rates a codec: bitrate, resampling and how well it copes with a busy radio band.
``plan_av_lip_sync_delay(spec)`` compares the audio chain with the picture delay of a TV and gives the delay to set.
``audit_latency_codec_plan(spec)`` runs these three on one whole plan and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

Latency, all stages in ms:

* ``transport`` = a typical nominal value, not a measurement: ``wired_pcm`` 0, ``spotify_connect`` 200, ``airplay2``
  250, ``airplay2_buffered`` 2000, ``snapcast`` 1000 (its default buffer), ``bt_aptx_ll`` 40, ``bt_aac`` 200,
  ``bt_sbc`` 220, ``bt_ldac`` 200. Real devices differ, Bluetooth ones by 100 ms and more. A wired PCM input adds no
  transport buffer of its own: the ALSA, DSP and DAC delays are stages of their own.
* ``alsa_buffer`` = 1000 * period frames * periods / sample rate, for a full buffer.
* ``camilladsp`` = 1000 * 2 * chunk size / sample rate.
* ``fir`` = 1000 * (taps - 1) / (2 * sample rate), the group delay of a linear-phase filter, and 0 below 2 taps. A
  minimum-phase filter delays less.
* ``dac_group_delay`` and ``extra_buffer`` as given.
* ``acoustic_flight`` = 1000 * distance / 343 m/s.
* ``total_ms`` = the sum. Up to the first bound it passes, up to the second it warns, above that it fails:
  ``live_monitor`` 10 and 20, ``tv_video`` 45 and 125, ``music`` 500 and 2500.
* The bounds of ``tv_video`` are the detectability thresholds of ITU-R BT.1359: 45 ms for early and 125 ms for late
  sound. Audio latency makes sound late, so 45 ms is a strict target here. The delay of the picture is left out;
  plan_av_lip_sync_delay takes it into account.
* ``live_monitor`` needs a wired input, small periods and chunks, and headphones or near speakers. The default buffers
  are too large for it.

Codecs, nominal or typical values as bitrate, kind and source sample rate:

* ``pcm_48k_24`` 2304 kbps, lossless, 48000 Hz. ``flac_44k_16`` and ``alac_airplay`` about 900 kbps, lossless, 44100 Hz.
* ``spotify_320_ogg`` 320 kbps and ``aac_256`` 256 kbps, lossy, 44100 Hz.
* ``bt_ldac_990`` 990 kbps, lossy, 96000 Hz. ``bt_ldac_330`` 330, ``bt_aptx_hd`` 576 and ``bt_aptx_ll`` 352 kbps, lossy,
  48000 Hz. ``bt_aac`` 256 and ``bt_sbc`` 328 kbps, lossy, 44100 Hz.
* A pipeline at another sample rate than the source warns, because it has to resample.
* Only Bluetooth codecs are judged for the radio band. Congested: ``bt_ldac_990`` fails and the others warn. Moderate:
  ``bt_ldac_990`` warns. Clean: all pass. For the rest Wi-Fi trouble is only advised about.

Lip-sync:

* Offset = audio chain - picture delay. Positive is late audio and negative is early audio.
* Audio that is earlier than the picture passes, and gets a DSP delay of the whole difference, however small or large that is, so that it lines up exactly.
* Audio that is later warns up to 125 ms and fails above, and the recommended delay is 0: a delay cannot advance audio.
* ``direction`` is the sign of the offset, and ``aligned`` only at 0. ``within_tolerance`` compares it with the
  tolerance.
* ``bt1359_status`` compares the offset, before any correction, with ITU-R BT.1359: ``undetectable`` from 45 ms early to
  125 ms late, ``acceptable`` from 90 ms early to 185 ms late, else ``unacceptable``. It is only reported.

Limits, all inclusive:

* Latency: ``sample_rate_hz`` 8000 to 384000, ``alsa_period_frames`` 1 to 65536, ``alsa_periods`` 1 to 64,
  ``dsp_chunksize`` 1 to 65536, ``fir_taps`` 0 to 1048576 (all whole numbers), ``dac_group_delay_ms`` 0 to 100,
  ``listener_distance_m`` 0 to 1000, ``extra_buffer_ms`` 0 to 60000.
* Codec: ``pipeline_sample_rate_hz`` 8000 to 384000 (a whole number).
* Lip-sync: ``tv_video_delay_ms`` 0 to 5000, ``audio_chain_ms`` 0 to 10000, ``tolerance_ms`` 0.001 to 500.

Computed values are judged as reported, rounded to 6 decimals, so that a rounding error of the arithmetic does not
decide.

What it cannot know: the buffers that a device really uses, the codec a Bluetooth link settled on, clock drift, the
radio band at the time, and the true picture delay of a TV. Measure those.

Read-only: nothing here opens a file, a device or a network connection, plays or applies a setting. The values are taken
as stated.
"""
import json
import math

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed.
LATENCY_LIMITS = {
    'sample_rate_hz': (8000, 384000), 'alsa_period_frames': (1, 65536), 'alsa_periods': (1, 64),
    'dsp_chunksize': (1, 65536), 'fir_taps': (0, 1048576), 'dac_group_delay_ms': (0.0, 100.0),
    'listener_distance_m': (0.0, 1000.0), 'extra_buffer_ms': (0.0, 60000.0)}
CODEC_LIMITS = {'pipeline_sample_rate_hz': (8000, 384000)}
LIP_SYNC_LIMITS = {'tv_video_delay_ms': (0.0, 5000.0), 'audio_chain_ms': (0.0, 10000.0), 'tolerance_ms': (0.001, 500.0)}

# Latency. The transports are typical nominal values, not measurements.
TRANSPORT_LATENCY_MS = {
    'wired_pcm': 0.0, 'spotify_connect': 200.0, 'airplay2': 250.0, 'airplay2_buffered': 2000.0, 'snapcast': 1000.0,
    'bt_aptx_ll': 40.0, 'bt_aac': 200.0, 'bt_sbc': 220.0, 'bt_ldac': 200.0}
TRANSPORTS = tuple(TRANSPORT_LATENCY_MS)
USE_CASE_LIMITS_MS = {'music': (500.0, 2500.0), 'tv_video': (45.0, 125.0), 'live_monitor': (10.0, 20.0)}
USE_CASES = tuple(USE_CASE_LIMITS_MS)
DEFAULT_SAMPLE_RATE_HZ, DEFAULT_PERIOD_FRAMES, DEFAULT_PERIODS = 48000, 256, 3
DEFAULT_CHUNKSIZE, DEFAULT_FIR_TAPS = 512, 0
DEFAULT_DAC_DELAY_MS, DEFAULT_DISTANCE_M, DEFAULT_EXTRA_BUFFER_MS = 1.0, 3.0, 0.0
SPEED_OF_SOUND_M_S = 343.0
ADVISED_SHARE = 0.1                         # a stage with less of the total is not worth advice

# Codecs, nominal: kbps, lossless, sample rate of the source, quality tier.
CODECS = {
    'pcm_48k_24': (2304, True, 48000, 'lossless'), 'flac_44k_16': (900, True, 44100, 'lossless'),
    'alac_airplay': (900, True, 44100, 'lossless'), 'spotify_320_ogg': (320, False, 44100, 'high'),
    'aac_256': (256, False, 44100, 'high'), 'bt_ldac_990': (990, False, 96000, 'high'),
    'bt_ldac_330': (330, False, 48000, 'standard'), 'bt_aptx_hd': (576, False, 48000, 'high'),
    'bt_aptx_ll': (352, False, 48000, 'standard'), 'bt_aac': (256, False, 44100, 'standard'),
    'bt_sbc': (328, False, 44100, 'basic')}
RF_ENVIRONMENTS = ('clean', 'moderate', 'congested')
DEFAULT_RF_ENVIRONMENT = 'moderate'

# Lip-sync, from ITU-R BT.1359: early and late sound in ms.
DEFAULT_TOLERANCE_MS = 15.0
DETECTABLE_EARLY_MS, DETECTABLE_LATE_MS = 45.0, 125.0
ACCEPTABLE_EARLY_MS, ACCEPTABLE_LATE_MS = 90.0, 185.0

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_BYTES = 1000, 1024 * 1024
MAX_LISTED = 5                              # unknown fields of an audit

AUDIT_CHECKS = ('structure', 'latency', 'codec', 'lip_sync')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated and nominal values and is no measurement. Turn the '
               'volume down before you change a buffer, a sample rate or a filter: an underrun or a wrong rate can '
               'click or play loudly. Change one setting at a time, then measure the delay and check the lip-sync.')


class LatencyCodecAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a LatencyCodecAdvisorError, and that nothing was changed."""
    return {'code': error.code, 'message': error.message, 'applied': False, 'live_sound_changed': False}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name):
    """Refuses what is too large, too deep, endless or not plain JSON."""
    seen, stack = 0, [(name, root, 1)]
    while stack:
        path, value, depth = stack.pop()
        seen += 1
        kind = type(value)                  # compared with ``is``: a metaclass can define its own ==
        if kind is dict or kind is list or kind is tuple:
            if depth > MAX_DEPTH:
                raise LatencyCodecAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if seen + len(stack) + len(value) > MAX_INPUT_NODES:
                raise LatencyCodecAdvisorError(f'{name}: has more than {MAX_INPUT_NODES} values', 'too_large')
            if kind is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise LatencyCodecAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', item, depth + 1) for index, item in enumerate(value))
        elif kind is str:
            if len(value) > MAX_TEXT:
                raise LatencyCodecAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif kind is float:
            if not math.isfinite(value):
                raise LatencyCodecAdvisorError(f'{path}: is a NaN or an infinity')
        elif kind is int:
            if value.bit_length() > MAX_INT_BITS:
                raise LatencyCodecAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and kind is not bool:
            raise LatencyCodecAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise LatencyCodecAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise LatencyCodecAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _integer(value, field, limits):
    """A whole number; a bool and a float such as 2.0 are refused."""
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise LatencyCodecAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise LatencyCodecAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    _walk(value, field)
    if type(value) is not dict:
        raise LatencyCodecAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise LatencyCodecAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                           'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='spec'):
    if name not in given:
        raise LatencyCodecAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _required_number(given, name, limits, unit=''):
    return _number(_required(given, name), f'spec.{name}', limits[name], unit)


def _optional_number(given, name, default, limits, unit=''):
    return _number(given.get(name, default), f'spec.{name}', limits[name], unit)


def _optional_integer(given, name, default, limits):
    return _integer(given.get(name, default), f'spec.{name}', limits[name])


# ---- numbers and reports -------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


def _ms(value):
    """The number for a message, rounded up: 45.001 must not read as 45.00."""
    return f'{math.ceil(_tidy(value * 100)) / 100 + 0.0:.2f} ms'    # 1.1 * 100 is just above 110


def _plain(value):
    """A reported number for a message, with all of its decimals and no exponent."""
    return f'{value:.6f}'.rstrip('0').rstrip('.')


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.issues, self.recommendations = [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            self.issues.append({'check': name, 'severity': level, 'message': text, 'recommendation': advice})
            self.advise(advice)

    def judge(self, name, level, message, advice=None):
        """One check with one message, whatever its status is."""
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def texts(self, level):
        return [issue['message'] for issue in self.issues if issue['severity'] == level]

    def status(self):
        return 'fail' if self.texts('fail') else 'warn' if self.issues else 'pass'


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, 'verdict': status, **parts,
            'checks': findings.checks, 'issues': findings.issues, 'recommendations': findings.recommendations,
            'warnings': findings.texts('warn'), 'violations': findings.texts('fail'), 'safety_note': SAFETY_NOTE}


# ---- latency -------------------------------------------------------------------------------------
_LATENCY_FIELDS = ('transport', *LATENCY_LIMITS, 'use_case')
_TRANSPORT_ADVICE = {                       # wired_pcm takes no time, so there is nothing to advise
    'spotify_connect': 'Spotify Connect buffers on its own: use a wired input where delay matters.',
    'airplay2': 'Lower the AirPlay buffer if the receiver allows that, or use a wired input.',
    'airplay2_buffered': 'Use AirPlay in its realtime mode instead of the buffered one, or a wired input.',
    'snapcast': 'Lower the Snapcast buffer in steps while the network plays without dropouts, or use a wired input.',
    'bt_aptx_ll': 'aptX Low Latency is already the quickest Bluetooth codec here: use a wired input.',
    'bt_aac': 'Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.',
    'bt_sbc': 'Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.',
    'bt_ldac': 'Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.'}
_STAGES = {
    'alsa_buffer': ('ALSA buffer', 'Lower the ALSA period size or the number of periods in steps, and watch for '
                                   'underruns.'),
    'camilladsp': ('CamillaDSP', 'Lower the CamillaDSP chunk size in steps, and watch the load and for underruns.'),
    'fir': ('FIR filter', 'Use fewer FIR taps, a minimum-phase FIR filter, or IIR filters.'),
    'dac_group_delay': ('DAC', 'Choose a low-latency (short or minimum-phase) filter in the DAC, if it has one.'),
    'acoustic_flight': ('way through the air', 'Move the speakers closer to the listener.'),
    'extra_buffer': ('extra buffer', 'Lower the extra buffer or take it out.')}


def _latency_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given, limits = _object(spec, 'spec', _LATENCY_FIELDS), LATENCY_LIMITS
    return {
        'transport': _choice(_required(given, 'transport'), 'spec.transport', TRANSPORTS),
        'sample_rate_hz': _optional_integer(given, 'sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ, limits),
        'alsa_period_frames': _optional_integer(given, 'alsa_period_frames', DEFAULT_PERIOD_FRAMES, limits),
        'alsa_periods': _optional_integer(given, 'alsa_periods', DEFAULT_PERIODS, limits),
        'dsp_chunksize': _optional_integer(given, 'dsp_chunksize', DEFAULT_CHUNKSIZE, limits),
        'fir_taps': _optional_integer(given, 'fir_taps', DEFAULT_FIR_TAPS, limits),
        'dac_group_delay_ms': _optional_number(given, 'dac_group_delay_ms', DEFAULT_DAC_DELAY_MS, limits, ' ms'),
        'listener_distance_m': _optional_number(given, 'listener_distance_m', DEFAULT_DISTANCE_M, limits, ' m'),
        'extra_buffer_ms': _optional_number(given, 'extra_buffer_ms', DEFAULT_EXTRA_BUFFER_MS, limits, ' ms'),
        'use_case': _choice(given.get('use_case', USE_CASES[0]), 'spec.use_case', USE_CASES)}


def _latency_advice(stages, total, transport):
    """What to do about each stage that matters, the largest one first."""
    advice = []
    for name in sorted(stages, key=stages.get, reverse=True):
        if stages[name] >= ADVISED_SHARE * total:
            what, how = (f'{transport} transport', _TRANSPORT_ADVICE[transport]) if name == 'transport' else (
                _STAGES[name])
            advice.append(f'The {what} takes {_ms(stages[name])}. {how}')
    return advice


def budget_chain_latency(spec):
    """budget_chain_latency(spec: dict) -> dict: the delay from the transport to the ear, stage by stage.

    Required is ``transport``: ``wired_pcm``, ``spotify_connect``, ``airplay2``, ``airplay2_buffered``, ``snapcast``,
    ``bt_aptx_ll``, ``bt_aac``, ``bt_sbc`` or ``bt_ldac``.

    Optional are ``sample_rate_hz`` (48000), ``alsa_period_frames`` (256), ``alsa_periods`` (3), ``dsp_chunksize``
    (512), ``fir_taps`` (0), ``dac_group_delay_ms`` (1), ``listener_distance_m`` (3), ``extra_buffer_ms`` (0) and
    ``use_case`` (``music``, ``tv_video`` or ``live_monitor``).

    ``stages`` holds every stage in ms, and ``total_ms`` their sum, which is judged by the ``thresholds``.
    """
    inputs, findings = _latency_inputs(spec), _Findings()
    transport, rate, frames, periods, chunk, taps, dac, distance, extra, use_case = inputs.values()
    exact = {
        'transport': TRANSPORT_LATENCY_MS[transport], 'alsa_buffer': 1000 * frames * periods / rate,
        'camilladsp': 1000 * 2 * chunk / rate, 'fir': 1000 * (taps - 1) / (2 * rate) if taps > 1 else 0.0,
        'dac_group_delay': dac, 'acoustic_flight': 1000 * distance / SPEED_OF_SOUND_M_S, 'extra_buffer': extra}
    total = _tidy(math.fsum(exact.values()))
    stages = {name: _tidy(value) for name, value in exact.items()}
    good, most = USE_CASE_LIMITS_MS[use_case]

    message = f'The chain takes {_ms(total)}'
    if total <= good:
        findings.judge('total_latency', 'pass', f'{message}, within the {good:g} ms for {use_case}.')
    else:
        first, *others = _latency_advice(stages, total, transport)
        if total <= most:
            findings.judge('total_latency', 'warn', f'{message}; at most {good:g} ms is recommended for {use_case}.',
                           first)
        else:
            findings.judge('total_latency', 'fail', f'{message}, more than the maximum of {most:g} ms for {use_case}.',
                           first)
        for advice in others:
            findings.advise(advice)
        if use_case == 'live_monitor':
            findings.advise('If the chain cannot be made quick enough, monitor in hardware instead, with the direct '
                            'monitoring of the interface or a mixer.')
    if use_case == 'tv_video' and total <= LIP_SYNC_LIMITS['audio_chain_ms'][1]:    # else that plan refuses it
        findings.advise(f'The picture is late too. Give {_plain(total)} ms as audio_chain_ms to the lip-sync plan, '
                        'together with the picture delay of the TV, to see what is left.')
    return _report('chain_latency', findings, stages=stages, total_ms=total, use_case=use_case,
                   thresholds={'pass_ms': good, 'warn_ms': most}, inputs=inputs)


# ---- codec ---------------------------------------------------------------------------------------
_CODEC_FIELDS = ('codec', 'pipeline_sample_rate_hz', 'rf_environment')
_UPGRADES = {
    'pcm_48k_24': 'No better codec is needed: this is lossless.',
    'flac_44k_16': 'No better codec is needed: this is lossless.',
    'alac_airplay': 'No better codec is needed: this is lossless.',
    'spotify_320_ogg': 'Use a lossless source such as FLAC if you can hear a difference; 320 kbps is already good.',
    'aac_256': 'Use a lossless source such as FLAC or ALAC if you can hear a difference; 256 kbps AAC is already good.',
    'bt_ldac_990': 'Use a wired or lossless network input for critical listening; LDAC is still lossy.',
    'bt_ldac_330': 'Use LDAC at 660 or 990 kbps where the radio band is clean, aptX HD, or a wired input.',
    'bt_aptx_hd': 'Use a wired or lossless network input for critical listening.',
    'bt_aptx_ll': 'Keep it for video. For music use aptX HD, LDAC or a wired input.',
    'bt_aac': 'Use aptX HD or LDAC if both ends support it, or a wired input.',
    'bt_sbc': 'Prefer aptX or LDAC if both ends support it, or a wired input.'}


def _codec_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given = _object(spec, 'spec', _CODEC_FIELDS)
    return {
        'codec': _choice(_required(given, 'codec'), 'spec.codec', tuple(CODECS)),
        'pipeline_sample_rate_hz': _optional_integer(given, 'pipeline_sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ,
                                                     CODEC_LIMITS),
        'rf_environment': _choice(given.get('rf_environment', DEFAULT_RF_ENVIRONMENT), 'spec.rf_environment',
                                  RF_ENVIRONMENTS)}


def _judge_rf(findings, codec, environment):
    """Judges the radio link and returns its risk."""
    if not codec.startswith('bt_'):
        findings.judge('rf_stability', 'pass', f'{codec} does not use Bluetooth.')
        findings.advise('If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz '
                        'with a strong signal.')
        return 'none'
    closer = 'Move the two ends closer together, in line of sight and away from 2.4 GHz Wi-Fi and USB 3 devices.'
    if codec == 'bt_ldac_990':
        advice = f'Use the 660 or 330 kbps mode of LDAC, aptX, or a wired input. {closer}'
        if environment == 'congested':
            findings.judge('rf_stability', 'fail', 'LDAC at 990 kbps does not hold in a congested radio band: it drops '
                           'to a lower rate or drops out.', advice)
            return 'high'
        if environment == 'moderate':
            findings.judge('rf_stability', 'warn', 'LDAC at 990 kbps needs a clean radio band and may drop to a lower '
                           'rate or drop out in a moderate one.', advice)
            return 'medium'
    elif environment == 'congested':
        findings.judge('rf_stability', 'warn', f'{codec} may drop out in a congested radio band.',
                       f'{closer} A wired input avoids the problem.')
        return 'medium'
    findings.judge('rf_stability', 'pass', f'{codec} should hold in a {environment} radio band.')
    return 'low'


def evaluate_codec_quality(spec):
    """evaluate_codec_quality(spec: dict) -> dict: bitrate, resampling and radio stability of a codec.

    Required is ``codec``: ``pcm_48k_24``, ``flac_44k_16``, ``alac_airplay``, ``spotify_320_ogg``, ``aac_256``,
    ``bt_ldac_990``, ``bt_ldac_330``, ``bt_aptx_hd``, ``bt_aptx_ll``, ``bt_aac`` or ``bt_sbc``.

    Optional are ``pipeline_sample_rate_hz`` (48000) and ``rf_environment`` (``moderate``, or ``clean`` or
    ``congested``).

    ``rf_risk`` is ``none``, ``low``, ``medium`` or ``high``, and ``quality_tier`` is ``lossless``, ``high``,
    ``standard`` or ``basic``. A lossy codec alone does not warn.
    """
    inputs, findings = _codec_inputs(spec), _Findings()
    codec, rate, environment = inputs.values()
    bitrate, lossless, source_rate, tier = CODECS[codec]
    resampling = source_rate != rate

    risk = _judge_rf(findings, codec, environment)
    if resampling:
        findings.judge('resampling', 'warn', f'The source runs at {source_rate} Hz and the pipeline at {rate} Hz, so '
                       'it has to be resampled.',
                       f'Set the pipeline to {source_rate} Hz, if the DAC and all filters support that rate, or use a '
                       'high-quality resampler.')
    else:
        findings.judge('resampling', 'pass', f'The source and the pipeline both run at {rate} Hz.')
    if not lossless:
        findings.advise(_UPGRADES[codec])
    return _report('codec_quality', findings, codec=codec, bitrate_kbps=bitrate, lossless=lossless, quality_tier=tier,
                   source_sample_rate_hz=source_rate, resampling_required=resampling, rf_risk=risk,
                   upgrade_recommendation=_UPGRADES[codec], inputs=inputs)


# ---- lip-sync ------------------------------------------------------------------------------------
_LIP_SYNC_FIELDS = tuple(LIP_SYNC_LIMITS)


def _lip_sync_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given, limits = _object(spec, 'spec', _LIP_SYNC_FIELDS), LIP_SYNC_LIMITS
    return {
        'tv_video_delay_ms': _required_number(given, 'tv_video_delay_ms', limits, ' ms'),
        'audio_chain_ms': _required_number(given, 'audio_chain_ms', limits, ' ms'),
        'tolerance_ms': _optional_number(given, 'tolerance_ms', DEFAULT_TOLERANCE_MS, limits, ' ms')}


def _bt1359_status(offset):
    if -DETECTABLE_EARLY_MS <= offset <= DETECTABLE_LATE_MS:
        return 'undetectable'
    return 'acceptable' if -ACCEPTABLE_EARLY_MS <= offset <= ACCEPTABLE_LATE_MS else 'unacceptable'


def plan_av_lip_sync_delay(spec):
    """plan_av_lip_sync_delay(spec: dict) -> dict: the DSP delay that lines the sound up with the picture of a TV.

    Required are ``tv_video_delay_ms``, such as 25 in a game mode or 85 in a cinema mode, and ``audio_chain_ms``, such
    as ``total_ms`` of budget_chain_latency. Optional is ``tolerance_ms`` (15).

    ``offset_ms`` is positive if the audio is late. Audio that is early gets a ``recommended_dsp_delay_ms`` of the difference.
    Late or aligned audio gets 0. Late audio cannot be helped by a delay: beyond the tolerance it warns
    or, above 125 ms, fails.
    ``residual_offset_ms`` is what is left with the recommended delay.
    """
    inputs, findings = _lip_sync_inputs(spec), _Findings()
    video, audio, tolerance = inputs.values()
    offset, tolerance = _tidy(audio - video), _tidy(tolerance)     # rounded alike, so that equal values stay equal
    within = abs(offset) <= tolerance
    delay = -offset if offset < 0 else 0.0
    direction = 'audio_early' if offset < 0 else 'audio_late' if offset > 0 else 'aligned'
    apart = f"The audio is {_plain(abs(offset))} ms {'early' if offset < 0 else 'late'}"

    if offset < 0:
        findings.judge('lip_sync', 'pass', f'{apart}, which a DSP delay can correct.')
        findings.advise(f'Set a delay of {_plain(delay)} ms on all speaker channels, for example in CamillaDSP, and '
                        'take it out again for other sources. Then check the lip-sync by eye and ear.')
        if within:
            findings.advise(f'The audio is within the tolerance of {_plain(tolerance)} ms, so leaving the delay at 0 '
                            'is acceptable too.')
        if offset < -DETECTABLE_EARLY_MS and within:
            findings.advise('The tolerance is wider than ITU-R BT.1359, which calls sound detectable from '
                            f'{DETECTABLE_EARLY_MS:g} ms early. Use a smaller tolerance.')
    elif within:
        findings.judge('lip_sync', 'pass', 'The audio and the picture are aligned.' if not offset else
                       f'{apart}, within the tolerance of {_plain(tolerance)} ms.')
        if not -DETECTABLE_EARLY_MS <= offset <= DETECTABLE_LATE_MS:
            findings.advise('The tolerance is wider than ITU-R BT.1359, which calls sound detectable from '
                            f'{DETECTABLE_EARLY_MS:g} ms early or {DETECTABLE_LATE_MS:g} ms late. Use a smaller '
                            'tolerance.')
    else:
        message = f'{apart}, more than the tolerance of {_plain(tolerance)} ms'
        advice = ('A DSP delay cannot advance audio. Reduce the buffering: replace Bluetooth with a wired input or '
                  'aptX Low Latency, or lower the AirPlay or Snapcast buffer. Use fewer FIR taps, or an output with '
                  'less latency.')
        if offset > DETECTABLE_LATE_MS:
            findings.judge('lip_sync', 'fail', f'{message} and than the {DETECTABLE_LATE_MS:g} ms at which ITU-R '
                           'BT.1359 calls it detectable.', advice)
        else:
            findings.judge('lip_sync', 'warn', f'{message}.', advice)
        findings.advise('Or use the A/V sync setting of the TV or player, if it can delay the picture by '
                        f'{_plain(offset)} ms. A setting that delays the audio makes it worse: set that one to 0.')
    return _report('av_lip_sync', findings, offset_ms=offset, direction=direction,
                   within_tolerance=within, recommended_dsp_delay_ms=delay,
                   residual_offset_ms=_tidy(offset + delay), bt1359_status=_bt1359_status(offset), inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_SECTIONS = {'latency': budget_chain_latency, 'codec': evaluate_codec_quality, 'lip_sync': plan_av_lip_sync_delay}
_FIX_INPUTS = 'Correct the inputs and run the audit again; do not rely on this plan until then.'


def _reason(error):
    """What to say about an exception. An unexpected one may hold anything, so only its type is named."""
    return (error.message if isinstance(error, LatencyCodecAdvisorError)
            else f'could not be evaluated ({type(error).__name__})')


def _audit_top(spec, findings):
    """The given sections. What is wrong with the top level is reported, and the rest is still judged."""
    if type(spec) is not dict:
        raise LatencyCodecAdvisorError('the plan: must be an object')
    troubles = []
    unknown = [key for key in spec if type(key) is not str or key not in _SECTIONS]
    for key in unknown[:MAX_LISTED]:
        name = key[:40] if type(key) is str and key.isprintable() else 'a field name that is no short text'
        troubles.append(f"{name}: unknown field; allowed: {', '.join(_SECTIONS)}")
    if len(unknown) > MAX_LISTED:
        troubles.append(f'{len(unknown) - MAX_LISTED} more unknown fields')
    # No lookup by name: it could run the __eq__ of a hostile key with the same hash.
    given = {key: item for key, item in spec.items() if type(key) is str and key in _SECTIONS and item is not None}
    if not given:
        troubles.append(f"the plan: needs at least one of {', '.join(_SECTIONS)}")
    findings.add('structure', [('fail', text, _FIX_INPUTS) for text in troubles], 'The plan can be read.')
    return given


def _audit_section(name, section, findings):
    """The report of one section, or None if it is refused."""
    try:
        report = _SECTIONS[name](section)
        found = [(issue['severity'], f"{name}.{issue['check']}: {issue['message']}", issue['recommendation'])
                 for issue in report['issues']]
    except Exception as error:
        findings.add(name, [('fail', f'{name}: the section is refused: {_reason(error)}', _FIX_INPUTS)], '')
        return None
    findings.add(name, found, f'The {name} section passes.')
    return report


def _audit(spec, findings, sections):
    given = _audit_top(spec, findings)
    for name in _SECTIONS:
        if name in given:
            sections[name] = _audit_section(name, given[name], findings)
        else:
            findings.skip(name, 'This section is not given.')
    for report in sections.values():
        for advice in report['recommendations'] if report else ():
            findings.advise(advice)


def audit_latency_codec_plan(spec):
    """audit_latency_codec_plan(spec: dict) -> dict: judge a whole latency and codec plan; never raises.

    ``spec`` is {``latency``: a spec for budget_chain_latency, ``codec``: one for evaluate_codec_quality, ``lip_sync``:
    one for plan_av_lip_sync_delay}. At least one is required.

    It fails if a section fails, and if a section or the plan itself is refused.

    ``sections`` holds the reports of the sections, or None for one that is not given or refused. ``issues`` lists
    every trouble with its severity and advice. The advice for failures comes first in ``recommendations``.
    """
    findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
    try:
        _audit(spec, findings, sections)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
        findings.add('structure', [('fail', f'The plan is refused: {_reason(error)}', _FIX_INPUTS)], '')
        for name in AUDIT_CHECKS[1:]:
            findings.skip(name, 'Not checked, because the plan could not be read.')
    urgent = [issue['recommendation'] for issue in findings.issues if issue['severity'] == 'fail']
    findings.recommendations = list(dict.fromkeys(
        advice for advice in (*urgent, *findings.recommendations) if advice))
    return _report('latency_codec_audit', findings, sections=sections)
