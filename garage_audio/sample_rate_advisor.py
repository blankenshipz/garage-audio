"""Audio sample-rate, bit-depth, resampling and clock-domain advisor for CamillaDSP, ALSA and USB DACs (stdlib only).

``analyze_sample_rates(spec)`` classifies every rate conversion of a chain and finds the needless ones.
``recommend_resampler(spec)`` names the CamillaDSP resampler for one conversion.
``plan_clock_domains(spec)`` tells one clock from two and gives rate adjust, chunk size and target level.
``budget_usb_bandwidth(spec)`` compares the PCM throughput with what USB Audio Class 1 or 2 can carry.
``evaluate_bit_depth(spec)`` works out noise floors, digital volume losses and the need for dither.
``audit_sample_rate_chain(spec)`` runs all of these on one flat spec and never raises.
``main(argv)`` is the command line: ``python3 -m garage_audio.sample_rate_advisor [file.json|-]``.

Every function but ``main`` takes one dict. ``None`` stands for a value that is not given, and an unknown field is
refused. All but the audit raise a SampleRateAdvisorError, a ValueError, for an invalid spec; the audit fails instead.

Sample rates:

* The chain is source, ``stage_rates_hz`` (what comes before CamillaDSP, in order), CamillaDSP and DAC.
* Each step is ``exact``, ``integer_multiple`` (44100 to 88200), ``integer_divisor`` (96000 to 48000) or ``non_integer``
  (44100 to 48000). A step that is ``non_integer`` warns.
* One conversion is needed if source and DAC differ, and none if they are equal. More than that warns, such as 44100 to
  48000 to 44100 or 44100 to 88200 to 176400.
* A rate in between that is lower than both source and DAC warns: it cuts off high frequencies for good.
* CamillaDSP opens the DAC at its own ``samplerate``. A processing rate other than the DAC rate therefore means a second
  converter behind CamillaDSP and warns. The recommended ``samplerate`` is always the DAC rate.

Resampler, by what CamillaDSP 4.1 documents:

* None if the rates are equal and rate adjust is off, or if rate adjust can tune the clock of the capture device, which
  works for the ALSA loopback and the USB gadget. The samples then pass unchanged.
* ``AsyncSinc`` filters out aliases. Profile ``Fast``, ``Balanced`` or ``Accurate`` follows ``quality``, but
  ``non_integer`` gets at least ``Balanced``: between the two rate families the output samples fall in between the input
  samples nearly always, so the interpolation matters most there. ``Fast`` also rolls off a little more treble.
  ``Balanced`` has its artefacts near -170 dB and is enough for any DAC.
* ``AsyncPoly`` (``Cubic``) is much lighter but has no anti-aliasing filter and is less exact in the treble. It is only
  chosen for ``quality`` ``fast``, and only for equal rates or an integer multiple. It is never chosen for a lower rate,
  where it would fold high frequencies back into the audible range.
* ``Synchronous`` is quick and as good as ``Accurate`` for a fixed ratio, but it cannot follow a clock. It is mentioned
  as an alternative when rate adjust is off.

Clock domains:

* ``capture_type`` says where CamillaDSP gets its sound from.
* One clock: ``loopback``, ``streamer``, ``pipe`` and ``file``, which are read at the pace of the DAC, and any input
  with ``same_device``, so on the interface that also plays. Rate adjust is off.
* Two clocks: ``spdif``, ``toslink``, ``aes``, ``adc``, ``hdmi``, ``usb_capture`` and ``usb_gadget``. Rate adjust is on,
  or the buffer runs empty or full sooner or later.
* ``clock_relation`` ``shared`` or ``independent`` overrides that, for example for a word clock. The ALSA loopback takes
  its pace from a system timer unless it is tied to the DAC, and a pipe from a live recorder has the clock of that
  recorder: use ``independent`` for those.
* ``current_enable_rate_adjust`` off with two clocks fails. On with one clock warns, except for a capture device whose
  clock can be tuned, where it does no harm.
* ``chunksize`` = the power of two nearest, by ratio, to ``base_chunksize`` * DAC rate / 48000. With the default of 1024
  that is 1024 at 44100 and 48000 Hz, 2048 at 88200 and 96000 Hz and 4096 at 176400 and 192000 Hz, so 21 to 23 ms.
* ``target_level`` = 2 * chunk size with rate adjust and 1 * without. ``adjust_period`` = 5 s with it, and without it
  the CamillaDSP default of 10 s, which has no effect then.

USB bandwidth:

* Throughput = channels * sample rate * container bytes * 8 bit/s, for playback plus capture, both at the DAC rate.
  ``S16_LE`` takes 2 bytes, ``S24_3_LE`` takes 3, ``S24_4_LE``, ``S32_LE`` and ``F32_LE`` take 4.
* ``uac1`` is Full Speed: 12 Mbit/s on the bus, 8.5 Mbit/s usable for audio, 1023 bytes per direction in a 1 ms frame.
* ``uac2`` is High Speed: 480 Mbit/s on the bus, 300 Mbit/s usable for audio (a cautious number; hubs and other devices
  need their share), 3 * 1024 = 3072 bytes per direction in a 0.125 ms microframe.
* The largest packet counts, with the samples per frame rounded up: 45 at 44100 Hz.
* Above the usable rate or a packet limit fails. Above 80 % of either warns.
* ``auto`` judges ``uac1`` if that passes, else ``uac2``. ``none`` is for a DAC without USB and judges nothing.

Bit depth:

* SNR = 6.02 * bits + 1.76 dB: 98.08 dB for 16, 146.24 dB for 24 and 194.4 dB for 32 bits. ``F32_LE`` counts as the 24
  bits and ``F64_LE`` as the 53 bits of its significand. No real DAC reaches more than about 21 bits.
* DSP headroom = SNR of the internal format - SNR of the playback format. Below 0 dB warns: ``F32_LE`` inside does not
  fill 32 bits.
* Effective SNR = the smallest of source, internal format, and playback format + digital volume. -30 dB of volume into
  16 bits leaves 68.08 dB. Below 90 dB warns.
* 16-bit playback without dither warns if the source has more bits, or if anything was processed or turned down, because
  the DSP result is a float and gets cut. The noise of the dither itself, some 5 dB, is not taken off.
* Nothing here fails: it costs quality, but the chain plays.

Limits, all inclusive, whole numbers but for the volume:

* ``source_rate_hz``, ``processing_rate_hz``, ``dac_rate_hz``, ``capture_rate_hz`` and each of at most 8
  ``stage_rates_hz`` 8000 to 768000.
* ``base_chunksize`` 64 to 8192, ``playback_channels`` 1 to 64, ``capture_channels`` 0 to 64, ``digital_volume_db`` -150
  to 0.

Exit status of the command line: 0 for pass and warn, 1 for fail, which includes a spec with invalid values, and 2 for a
file that cannot be read or is not JSON, and for wrong arguments.

What it cannot know: the rates and formats a DAC really supports, how far two clocks are apart, what else is on the USB
bus, and the analogue noise of a DAC.

Read-only: nothing here opens a device or a network connection, writes a file, plays or applies a setting. Only the
command line reads the one file it is given.
"""
import argparse
import json
import math
import sys

SCHEMA_VERSION = 1

# The smallest and the largest value of each number, both allowed.
_RATE = (8000, 768000)
RATE_LIMITS = {'source_rate_hz': _RATE, 'stage_rates_hz': _RATE, 'processing_rate_hz': _RATE, 'dac_rate_hz': _RATE,
               'capture_rate_hz': _RATE}
CLOCK_LIMITS = {'dac_rate_hz': _RATE, 'base_chunksize': (64, 8192)}
USB_LIMITS = {'dac_rate_hz': _RATE, 'playback_channels': (1, 64), 'capture_channels': (0, 64)}
BIT_DEPTH_LIMITS = {'digital_volume_db': (-150.0, 0.0)}
MAX_STAGES = 8

# Resampler.
QUALITIES = {'fast': 'Fast', 'balanced': 'Balanced', 'accurate': 'Accurate'}    # AsyncSinc profiles
DEFAULT_QUALITY = 'balanced'
POLY_INTERPOLATION = 'Cubic'

# Clock domains.
SHARED_CAPTURE_TYPES = ('loopback', 'streamer', 'pipe', 'file')
INDEPENDENT_CAPTURE_TYPES = ('spdif', 'toslink', 'aes', 'adc', 'hdmi', 'usb_capture', 'usb_gadget')
CAPTURE_TYPES = SHARED_CAPTURE_TYPES + INDEPENDENT_CAPTURE_TYPES
TUNABLE_CAPTURE_TYPES = ('loopback', 'usb_gadget')      # CamillaDSP can adjust their clock
CLOCK_RELATIONS = ('auto', 'shared', 'independent')
BASE_RATE_HZ, DEFAULT_BASE_CHUNKSIZE = 48000, 1024
ADJUST_PERIOD_S, DEFAULT_ADJUST_PERIOD_S = 5, 10

# USB: bus and usable bit/s, frames per second, bytes per direction and frame.
USB_CLASSES = {'uac1': (12_000_000, 8_500_000, 1000, 1023), 'uac2': (480_000_000, 300_000_000, 8000, 3072)}
USB_MODES = ('auto', *USB_CLASSES, 'none')
USB_WARN_PCT = 80
DEFAULT_PLAYBACK_CHANNELS = 2

# Formats in the spelling of CamillaDSP for ALSA: significant bits and container bytes.
FORMATS = {'S16_LE': (16, 2), 'S24_3_LE': (24, 3), 'S24_4_LE': (24, 4), 'S32_LE': (32, 4), 'F32_LE': (24, 4),
           'F64_LE': (53, 8)}
DEVICE_FORMATS = ('S16_LE', 'S24_3_LE', 'S24_4_LE', 'S32_LE', 'F32_LE')
INTERNAL_FORMATS = ('F32_LE', 'F64_LE')
DEFAULT_INTERNAL_FORMAT = 'F64_LE'
SNR_DB_PER_BIT, SNR_OFFSET_DB = 6.02, 1.76
MIN_EFFECTIVE_SNR_DB = 90.0
DITHER_BITS = 16
DITHER_FILTER = {'type': 'Flat', 'bits': DITHER_BITS, 'amplitude': 2.0}

MAX_DEPTH, MAX_KEY, MAX_INT_BITS, MAX_TEXT = 12, 64, 64, 10000
MAX_INPUT_NODES, MAX_BYTES = 1000, 1024 * 1024

AUDIT_CHECKS = ('structure', 'sample_rates', 'clock_domains', 'resampler', 'usb_bandwidth', 'bit_depth')
SAFETY_NOTE = ('Read-only: nothing was changed. This judges stated values and is no measurement. Turn the amplifier '
               'down before you change a sample rate, a format or a buffer: a wrong one can play loud noise. Change '
               'one setting at a time and listen for dropouts.')


class SampleRateAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a SampleRateAdvisorError, and that nothing was changed."""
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
                raise SampleRateAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if seen + len(stack) + len(value) > MAX_INPUT_NODES:
                raise SampleRateAdvisorError(f'{name}: has more than {MAX_INPUT_NODES} values', 'too_large')
            if kind is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY or not field.isprintable():
                        raise SampleRateAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', item, depth + 1) for index, item in enumerate(value))
        elif kind is str:
            if len(value) > MAX_TEXT:
                raise SampleRateAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif kind is float:
            if not math.isfinite(value):
                raise SampleRateAdvisorError(f'{path}: is a NaN or an infinity')
        elif kind is int:
            if value.bit_length() > MAX_INT_BITS:
                raise SampleRateAdvisorError(f'{path}: is a number of more than {MAX_INT_BITS} bits', 'too_large')
        elif value is not None and kind is not bool:
            raise SampleRateAdvisorError(f'{path}: is not plain JSON')
    if len(json.dumps(root)) > MAX_BYTES:   # the walk has bounded the work; the output is ASCII
        raise SampleRateAdvisorError(f'{name}: is larger than {MAX_BYTES} bytes', 'too_large')


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise SampleRateAdvisorError(f'{field}: must be a number from {limits[0]:.10g} to {limits[1]:.10g}{unit}')
    return float(value) + 0.0  # no -0.0


def _integer(value, field, limits):
    """A whole number; a bool and a float such as 2.0 are refused."""
    if type(value) is not int or not limits[0] <= value <= limits[1]:
        raise SampleRateAdvisorError(f'{field}: must be a whole number from {limits[0]} to {limits[1]}')
    return value


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise SampleRateAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    _walk(value, field)
    if type(value) is not dict:
        raise SampleRateAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise SampleRateAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                         'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field='spec'):
    if name not in given:
        raise SampleRateAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _optional_number(given, name, default, limits, unit=''):
    return _number(given.get(name, default), f'spec.{name}', limits[name], unit)


def _required_integer(given, name, limits):
    return _integer(_required(given, name), f'spec.{name}', limits[name])


def _optional_integer(given, name, default, limits):
    return _integer(given.get(name, default), f'spec.{name}', limits[name])


def _flag(given, name, default):
    """True or False; 0, 1 and texts are refused. The default may be None for "not stated"."""
    value = given.get(name, default)
    if value is not default and type(value) is not bool:
        raise SampleRateAdvisorError(f'spec.{name}: must be true or false')
    return value


# ---- numbers and reports -------------------------------------------------------------------------
def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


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


# ---- sample rates --------------------------------------------------------------------------------
_RATE_FIELDS = ('source_rate_hz', 'stage_rates_hz', 'processing_rate_hz', 'dac_rate_hz')


def _rate_inputs(spec):
    """The validated spec with every field; giving it to the function again changes nothing."""
    given, limits = _object(spec, 'spec', _RATE_FIELDS), RATE_LIMITS
    source = _required_integer(given, 'source_rate_hz', limits)
    stages = given.get('stage_rates_hz', [])
    if type(stages) not in (list, tuple) or len(stages) > MAX_STAGES:
        raise SampleRateAdvisorError(f'spec.stage_rates_hz: must be a list of at most {MAX_STAGES} rates')
    stages = [_integer(rate, f'spec.stage_rates_hz[{index}]', limits['stage_rates_hz'])
              for index, rate in enumerate(stages)]
    dac = _required_integer(given, 'dac_rate_hz', limits)
    return {'source_rate_hz': source, 'stage_rates_hz': stages,
            'processing_rate_hz': _optional_integer(given, 'processing_rate_hz', dac, limits), 'dac_rate_hz': dac}


def _conversion_kind(first, second):
    if first == second:
        return 'exact'
    if second % first == 0:
        return 'integer_multiple'
    return 'integer_divisor' if first % second == 0 else 'non_integer'


def _conversion(names, first, second):
    shared = math.gcd(first, second)
    return {'from': names[0], 'to': names[1], 'from_hz': first, 'to_hz': second,
            'kind': _conversion_kind(first, second), 'ratio': f'{second // shared}/{first // shared}'}


def _judge_steps(findings, path, source, dac, conversions, needed):
    if conversions > needed:
        findings.judge('multi_stage', 'warn', f'The chain {path} converts the rate {conversions} times, but '
                       f'{needed or "no"} conversion is needed.',
                       f'Run every stage at {source} Hz up to CamillaDSP and let CamillaDSP go to {dac} Hz in one step.'
                       if needed else f'Run every stage at {source} Hz, so that nothing has to be resampled.')
    else:
        findings.judge('multi_stage', 'pass', f'The chain {path} has no needless conversion.')


def _judge_ratio(findings, steps, source, dac):
    odd = [f"{step['from_hz']} to {step['to_hz']} Hz" for step in steps if step['kind'] == 'non_integer']
    if not odd:
        findings.judge('conversion_ratio', 'pass', 'Every step keeps the rate or changes it by a whole factor.')
        return
    if _conversion_kind(source, dac) == 'non_integer':
        advice = (f'If the DAC supports {source} Hz or a multiple of it, run it at that rate for this source. '
                  'Otherwise convert once, with an AsyncSinc resampler of at least the Balanced profile.')
    else:
        advice = f'Take out the stages at other rates: {source} to {dac} Hz needs no such ratio.'
    findings.judge('conversion_ratio', 'warn', f"The ratio is no whole number for {', '.join(odd)}.", advice)


def analyze_sample_rates(spec):
    """analyze_sample_rates(spec: dict) -> dict: every rate conversion from the source to the DAC.

    Required are ``source_rate_hz`` and ``dac_rate_hz``. Optional are ``processing_rate_hz``, the ``samplerate`` of
    CamillaDSP (the DAC rate), and ``stage_rates_hz``, a list of rates between the source and CamillaDSP.

    ``steps`` holds each step with its ``kind`` and ``ratio``. ``capture_rate_hz`` is what arrives at CamillaDSP.
    """
    inputs, findings = _rate_inputs(spec), _Findings()
    source, stages, processing, dac = inputs.values()
    rates = [source, *stages, processing, dac]
    names = ['source', *(f'stage_{index}' for index in range(1, len(stages) + 1)), 'processing', 'dac']
    steps = [_conversion(names[index:index + 2], *rates[index:index + 2]) for index in range(len(rates) - 1)]
    conversions, needed = sum(step['kind'] != 'exact' for step in steps), int(source != dac)

    _judge_steps(findings, ' > '.join(map(str, rates)), source, dac, conversions, needed)
    _judge_ratio(findings, steps, source, dac)
    lowest = min(rates)
    if lowest < min(source, dac):
        findings.judge('audio_bandwidth', 'warn', f'A stage at {lowest} Hz cuts off everything above {lowest // 2} Hz, '
                       'and a higher rate behind it does not bring that back.',
                       f'Run no stage below {min(source, dac)} Hz.')
    else:
        findings.judge('audio_bandwidth', 'pass', 'No stage in between has a lower rate than both ends.')
    if processing != dac:
        findings.judge('processing_rate', 'warn', f'CamillaDSP runs at {processing} Hz and the DAC at {dac} Hz. '
                       'CamillaDSP opens its playback device at its own rate, so something behind it converts again.',
                       f'Set the samplerate of CamillaDSP to {dac} Hz and open the DAC directly.')
    else:
        findings.judge('processing_rate', 'pass', 'CamillaDSP runs at the rate of the DAC.')
    return _report('sample_rates', findings, inputs=inputs, steps=steps, conversions=conversions,
                   conversions_needed=needed, end_to_end=_conversion(('source', 'dac'), source, dac),
                   capture_rate_hz=stages[-1] if stages else source, recommended_samplerate_hz=dac)


# ---- resampler -----------------------------------------------------------------------------------
_RESAMPLER_FIELDS = ('capture_rate_hz', 'dac_rate_hz', 'quality', 'rate_adjust', 'clock_tunable')


def _resampler_inputs(spec):
    given = _object(spec, 'spec', _RESAMPLER_FIELDS)
    return {'capture_rate_hz': _required_integer(given, 'capture_rate_hz', RATE_LIMITS),
            'dac_rate_hz': _required_integer(given, 'dac_rate_hz', RATE_LIMITS),
            'quality': _choice(given.get('quality', DEFAULT_QUALITY), 'spec.quality', QUALITIES),
            'rate_adjust': _flag(given, 'rate_adjust', False), 'clock_tunable': _flag(given, 'clock_tunable', False)}


def recommend_resampler(spec):
    """recommend_resampler(spec: dict) -> dict: the CamillaDSP resampler for one conversion.

    Required are ``capture_rate_hz`` and ``dac_rate_hz``. Optional are ``quality`` (``fast``, ``balanced`` or
    ``accurate``), ``rate_adjust`` (False) and ``clock_tunable`` (False), whether CamillaDSP can tune the clock of the
    capture device.

    ``resampler`` is None or the ``resampler`` section for CamillaDSP. This is advice and always passes.
    """
    inputs, findings = _resampler_inputs(spec), _Findings()
    capture, dac, quality, adjust, tunable = inputs.values()
    kind = _conversion_kind(capture, dac)
    if kind == 'exact' and not adjust:
        resampler, reason = None, 'The rates are equal and rate adjust is off, so no resampler is needed.'
    elif kind == 'exact' and tunable:
        resampler, reason = None, ('The rates are equal and rate adjust tunes the clock of the capture device, so no '
                                   'resampler is needed.')
    elif quality == 'fast' and kind in ('exact', 'integer_multiple'):
        resampler = {'type': 'AsyncPoly', 'interpolation': POLY_INTERPOLATION}
        reason = ('AsyncPoly is the lightest type. It has no anti-aliasing filter, but the rate does not get lower '
                  'here. It is less exact in the treble than AsyncSinc.')
    else:
        raised = quality == 'fast' and kind == 'non_integer'
        profile = QUALITIES['balanced' if raised else quality]
        resampler = {'type': 'AsyncSinc', 'profile': profile}
        reason = f'AsyncSinc with the {profile} profile filters out aliases.'
        if raised:
            reason += ' The ratio is no whole number, so Fast was raised to Balanced.'
    findings.judge('resampler', 'pass', reason)
    if resampler and not adjust:
        findings.advise('Rate adjust is off, so the Synchronous resampler would do as well: it is quicker and about as '
                        'good as the Accurate profile, but it cannot follow a second clock.')
    return _report('resampler', findings, inputs=inputs, conversion=kind, resampler=resampler, reason=reason)


# ---- clock domains -------------------------------------------------------------------------------
_CLOCK_FIELDS = ('capture_type', 'dac_rate_hz', 'same_device', 'clock_relation', 'base_chunksize',
                 'current_enable_rate_adjust')


def _clock_inputs(spec):
    given = _object(spec, 'spec', _CLOCK_FIELDS)
    inputs = {
        'capture_type': _choice(_required(given, 'capture_type'), 'spec.capture_type', CAPTURE_TYPES),
        'dac_rate_hz': _required_integer(given, 'dac_rate_hz', CLOCK_LIMITS),
        'same_device': _flag(given, 'same_device', False),
        'clock_relation': _choice(given.get('clock_relation', CLOCK_RELATIONS[0]), 'spec.clock_relation',
                                  CLOCK_RELATIONS),
        'base_chunksize': _optional_integer(given, 'base_chunksize', DEFAULT_BASE_CHUNKSIZE, CLOCK_LIMITS),
        'current_enable_rate_adjust': _flag(given, 'current_enable_rate_adjust', None)}
    if inputs['same_device'] and inputs['clock_relation'] == 'independent':
        raise SampleRateAdvisorError('spec.clock_relation: independent contradicts same_device')
    return inputs


def _chunksize(base, rate):
    return 2 ** round(math.log2(base * rate / BASE_RATE_HZ))


def _judge_clocks(findings, capture, independent, tunable, current):
    if independent:
        message = f'{capture} and the DAC have two independent clocks'
        advice = 'Set enable_rate_adjust to true.' if tunable else (
            'Set enable_rate_adjust to true together with an asynchronous resampler, which has to follow the clock.')
        if current is False:
            findings.judge('clock_domains', 'fail', f'{message} and rate adjust is off: the buffer runs empty or full '
                           'sooner or later, which drops out.', advice)
        else:
            findings.judge('clock_domains', 'pass', f'{message}, which rate adjust keeps together.')
            findings.advise(advice)
        return
    message = f'{capture} and the DAC share one clock'
    if current and not tunable:
        findings.judge('clock_domains', 'warn', f'{message}, but rate adjust is on and has nothing to correct.',
                       'Set enable_rate_adjust to false, and take out the resampler if the rates are equal.')
    else:
        findings.judge('clock_domains', 'pass', f'{message}, so rate adjust is not needed.')


def plan_clock_domains(spec):
    """plan_clock_domains(spec: dict) -> dict: rate adjust and the buffer settings of CamillaDSP.

    Required are ``capture_type``, where CamillaDSP gets its sound from (``loopback``, ``streamer``, ``pipe``, ``file``,
    ``spdif``, ``toslink``, ``aes``, ``adc``, ``hdmi``, ``usb_capture`` or ``usb_gadget``), and ``dac_rate_hz``.

    Optional:

    * ``same_device`` (False): the input is on the interface that also plays.
    * ``clock_relation``: ``auto`` (the default), ``shared`` or ``independent``.
    * ``base_chunksize`` (1024): the chunk size at 48000 Hz.
    * ``current_enable_rate_adjust``: the setting in use, to have it judged.

    ``chunk_ms`` and ``target_level_ms`` are the durations of ``chunksize`` and ``target_level``.
    """
    inputs, findings = _clock_inputs(spec), _Findings()
    capture, rate, same, relation, base, current = inputs.values()
    independent = relation == 'independent' or (
        relation == 'auto' and not same and capture in INDEPENDENT_CAPTURE_TYPES)
    tunable = capture in TUNABLE_CAPTURE_TYPES
    _judge_clocks(findings, capture, independent, tunable, current)
    if relation == 'auto' and capture == 'loopback' and not independent:
        findings.advise('An ALSA loopback takes its pace from a system timer unless it is tied to the DAC. If the '
                        'buffer level drifts or it drops out, give clock_relation as independent: rate adjust then '
                        'tunes the loopback without a resampler.')
    if relation == 'auto' and capture == 'pipe':
        findings.advise('This expects a program that writes as fast as CamillaDSP reads. For a live recorder give '
                        'clock_relation as independent.')
    chunk = _chunksize(base, rate)
    target = chunk * (2 if independent else 1)
    findings.judge('chunksize', 'pass', f'{chunk} frames take {_plain(_tidy(1000 * chunk / rate))} ms at {rate} Hz.')
    return _report('clock_domains', findings, inputs=inputs, clock_domains=2 if independent else 1,
                   clock_tunable=tunable, enable_rate_adjust=independent, chunksize=chunk,
                   chunk_ms=_tidy(1000 * chunk / rate), target_level=target,
                   target_level_ms=_tidy(1000 * target / rate),
                   adjust_period=ADJUST_PERIOD_S if independent else DEFAULT_ADJUST_PERIOD_S)


# ---- USB bandwidth -------------------------------------------------------------------------------
_USB_FIELDS = ('usb_mode', 'dac_rate_hz', 'playback_channels', 'playback_format', 'capture_channels', 'capture_format')


def _usb_inputs(spec):
    given = _object(spec, 'spec', _USB_FIELDS)
    playback = _choice(_required(given, 'playback_format'), 'spec.playback_format', DEVICE_FORMATS)
    return {
        'usb_mode': _choice(given.get('usb_mode', USB_MODES[0]), 'spec.usb_mode', USB_MODES),
        'dac_rate_hz': _required_integer(given, 'dac_rate_hz', USB_LIMITS),
        'playback_channels': _optional_integer(given, 'playback_channels', DEFAULT_PLAYBACK_CHANNELS, USB_LIMITS),
        'playback_format': playback,
        'capture_channels': _optional_integer(given, 'capture_channels', 0, USB_LIMITS),
        'capture_format': _choice(given.get('capture_format', playback), 'spec.capture_format', DEVICE_FORMATS)}


def _usb_load(mode, rate, playback, capture):
    """How one USB class copes; ``playback`` and ``capture`` are the bytes of one sample of all channels."""
    bus, usable, frames, most = USB_CLASSES[mode]
    total, packet = (playback + capture) * rate * 8, max(playback, capture) * -(-rate // frames)
    # Whole numbers, so that no rounding error decides at a limit.
    status = 'fail' if total > usable or packet > most else 'warn' if (
        total * 100 > usable * USB_WARN_PCT or packet * 100 > most * USB_WARN_PCT) else 'pass'
    return {'status': status, 'bus_mbps': bus / 1e6, 'usable_mbps': usable / 1e6,
            'utilization_pct': _tidy(100 * total / usable), 'packet_bytes': packet, 'max_packet_bytes': most,
            'packet_utilization_pct': _tidy(100 * packet / most)}


def budget_usb_bandwidth(spec):
    """budget_usb_bandwidth(spec: dict) -> dict: PCM throughput against the limits of USB Audio Class 1 and 2.

    Required are ``dac_rate_hz`` and ``playback_format`` (``S16_LE``, ``S24_3_LE``, ``S24_4_LE``, ``S32_LE`` or
    ``F32_LE``). Optional are ``usb_mode`` (``auto``, ``uac1``, ``uac2`` or ``none``), ``playback_channels`` (2),
    ``capture_channels`` (0) and ``capture_format`` (that of the playback).

    ``classes`` holds the load for both classes, and ``judged_mode`` the one that decides, or None.
    """
    inputs, findings = _usb_inputs(spec), _Findings()
    mode, rate, outputs, playback, recorded, capture = inputs.values()
    playing, recording = outputs * FORMATS[playback][1], recorded * FORMATS[capture][1]
    classes = {name: _usb_load(name, rate, playing, recording) for name in USB_CLASSES}
    judged = None if mode == 'none' else mode if mode != 'auto' else (
        'uac1' if classes['uac1']['status'] == 'pass' else 'uac2')
    total = _tidy((playing + recording) * rate * 8 / 1e6)
    if judged is None:
        findings.judge('usb_bandwidth', 'pass', f'{_plain(total)} Mbit/s do not go over USB.')
    else:
        load = classes[judged]
        message = (f"{_plain(total)} Mbit/s take {_plain(load['utilization_pct'])} % of the {load['usable_mbps']:g} "
                   f"Mbit/s that {judged} can use, and packets of {load['packet_bytes']} of {load['max_packet_bytes']} "
                   'bytes')
        advice = 'Use fewer channels, a lower sample rate or a smaller format such as S24_3_LE'
        if judged == 'uac1' and classes['uac2']['status'] != 'fail':
            advice += ', or an interface with USB Audio Class 2 on a High Speed port'
        text = {'pass': f'{message}.', 'warn': f'{message}: more than {USB_WARN_PCT} %, which leaves little room.',
                'fail': f'{message}: that does not fit.'}[load['status']]
        findings.judge('usb_bandwidth', load['status'], text, f'{advice}.')
    return _report('usb_bandwidth', findings, inputs=inputs, judged_mode=judged,
                   playback_mbps=_tidy(playing * rate * 8 / 1e6), capture_mbps=_tidy(recording * rate * 8 / 1e6),
                   total_mbps=total, classes=classes)


# ---- bit depth -----------------------------------------------------------------------------------
_BIT_DEPTH_FIELDS = ('source_format', 'internal_format', 'playback_format', 'processed', 'dither', 'digital_volume_db')


def _bit_depth_inputs(spec):
    given = _object(spec, 'spec', _BIT_DEPTH_FIELDS)
    return {
        'source_format': _choice(_required(given, 'source_format'), 'spec.source_format', FORMATS),
        'internal_format': _choice(given.get('internal_format', DEFAULT_INTERNAL_FORMAT), 'spec.internal_format',
                                   INTERNAL_FORMATS),
        'playback_format': _choice(_required(given, 'playback_format'), 'spec.playback_format', DEVICE_FORMATS),
        'processed': _flag(given, 'processed', True), 'dither': _flag(given, 'dither', False),
        'digital_volume_db': _optional_number(given, 'digital_volume_db', 0.0, BIT_DEPTH_LIMITS, ' dB')}


def _snr_db(name):
    return _tidy(SNR_DB_PER_BIT * FORMATS[name][0] + SNR_OFFSET_DB)


def evaluate_bit_depth(spec):
    """evaluate_bit_depth(spec: dict) -> dict: noise floor, digital volume and dither.

    Required are ``source_format`` (``S16_LE``, ``S24_3_LE``, ``S24_4_LE``, ``S32_LE``, ``F32_LE`` or ``F64_LE``) and
    ``playback_format`` (the same without ``F64_LE``).

    Optional are ``internal_format`` (``F64_LE``, or ``F32_LE``), ``processed`` (True: the DSP changes the samples),
    ``dither`` (False: whether the DSP adds it) and ``digital_volume_db`` (0, else negative).

    ``recommended_dither`` is None, or the parameters of a CamillaDSP Dither filter for the end of the pipeline.
    """
    inputs, findings = _bit_depth_inputs(spec), _Findings()
    source, internal, playback, processed, dither, volume = inputs.values()
    transport = _snr_db(playback)
    headroom = _tidy(_snr_db(internal) - transport)
    if headroom < 0:
        findings.judge('dsp_headroom', 'warn', f'{internal} inside the DSP is {_plain(-headroom)} dB coarser than '
                       f'{playback}. That is hardly audible, but the lowest bits carry no signal.',
                       'Use a 64-bit build of CamillaDSP, or a 24-bit playback format.')
    else:
        findings.judge('dsp_headroom', 'pass', f'{internal} inside the DSP is at least as fine as {playback}.')

    bits = FORMATS[playback][0]
    needs_dither = bits <= DITHER_BITS and (FORMATS[source][0] > bits or processed or volume < 0)
    if needs_dither and not dither:
        findings.judge('dither', 'warn', f'More than {bits} bits are cut to {bits} without dither, which distorts '
                       'quiet passages.', f'Add a Dither filter of {bits} bits at the very end of the pipeline of each '
                       'channel, or play in a 24-bit format.')
    else:
        findings.judge('dither', 'pass', 'The cut to 16 bits is dithered.' if needs_dither else 'No dither is needed.')

    parts = {'source': _snr_db(source), 'internal': _snr_db(internal), 'playback': _tidy(transport + volume)}
    limited = min(parts, key=parts.get)
    effective = parts[limited]
    message = f'The effective SNR is {_plain(effective)} dB, limited by the {limited} format'
    if volume < 0 and limited == 'playback':    # the volume lowers no other part
        message += f' with {_plain(-volume)} dB of digital attenuation'
    if effective < MIN_EFFECTIVE_SNR_DB:
        advice = 'Play in a 24-bit format.' if bits <= DITHER_BITS else 'Attenuate less in the digital domain.'
        findings.judge('effective_snr', 'warn', f'{message}; at least {MIN_EFFECTIVE_SNR_DB:g} dB is recommended.',
                       f'{advice} To raise the digital volume safely, turn down the analogue gain of the amplifier '
                       'first.')
    else:
        findings.judge('effective_snr', 'pass', f'{message}.')
    return _report('bit_depth', findings, inputs=inputs, playback_bits=bits, theoretical_snr_db=transport,
                   noise_floor_dbfs=_tidy(-transport), internal_snr_db=parts['internal'], source_snr_db=parts['source'],
                   dsp_headroom_db=headroom, effective_snr_db=effective, limited_by=limited, dither_needed=needs_dither,
                   recommended_dither=dict(DITHER_FILTER) if needs_dither else None)


# ---- audit ---------------------------------------------------------------------------------------
_SECTIONS = {'sample_rates': (analyze_sample_rates, _RATE_FIELDS), 'clock_domains': (plan_clock_domains, _CLOCK_FIELDS),
             'resampler': (recommend_resampler, ('dac_rate_hz', 'quality')),
             'usb_bandwidth': (budget_usb_bandwidth, _USB_FIELDS), 'bit_depth': (evaluate_bit_depth, _BIT_DEPTH_FIELDS)}
_AUDIT_FIELDS = tuple(dict.fromkeys(field for _, fields in _SECTIONS.values() for field in fields))
_FIX_INPUTS = 'Correct the inputs and run the audit again; do not rely on this plan until then.'


def _reason(error):
    """Why something was refused; the text of an unexpected error stays out of the report."""
    return error.message if isinstance(error, SampleRateAdvisorError) else f'unexpected {type(error).__name__}'


def _audit_section(name, given, findings, **derived):
    """The report of one section, or None if it is refused."""
    function, fields = _SECTIONS[name]
    try:
        report = function({**{field: given[field] for field in fields if field in given}, **derived})
        found = [(issue['severity'], f"{name}.{issue['check']}: {issue['message']}", issue['recommendation'])
                 for issue in report['issues']]
    except Exception as error:
        findings.add(name, [('fail', f'{name}: the section is refused: {_reason(error)}', _FIX_INPUTS)], '')
        return None
    findings.add(name, found, f'The {name} section passes.')
    return report


def _audit(spec, findings, sections):
    given = _object(spec, 'spec', _AUDIT_FIELDS)
    if not given:
        raise SampleRateAdvisorError('spec: is empty', 'missing_field')
    findings.judge('structure', 'pass', 'The spec can be read.')
    rates = sections['sample_rates'] = _audit_section('sample_rates', given, findings)
    clocks = sections['clock_domains'] = _audit_section('clock_domains', given, findings)
    if rates and clocks:
        sections['resampler'] = _audit_section(
            'resampler', given, findings, capture_rate_hz=rates['capture_rate_hz'],
            rate_adjust=clocks['enable_rate_adjust'], clock_tunable=clocks['clock_tunable'])
    else:
        findings.skip('resampler', 'Not checked, because the rates or the clocks were refused.')
    sections['usb_bandwidth'] = _audit_section('usb_bandwidth', given, findings)
    # A resampler changes every sample, whatever the spec says about the DSP.
    resampled = given.get('processed') is False and (
        (rates and rates['conversions']) or (sections['resampler'] and sections['resampler']['resampler']))
    sections['bit_depth'] = _audit_section('bit_depth', given, findings, **({'processed': True} if resampled else {}))
    for report in sections.values():
        for advice in report['recommendations'] if report else ():
            findings.advise(advice)


def _recommended(sections):
    """The settings for CamillaDSP, or None if a section is refused or the DAC cannot carry them."""
    if None in sections.values() or sections['usb_bandwidth']['status'] == 'fail':
        return None
    rates, clocks, resampler, usb, depth = (sections[name] for name in _SECTIONS)
    return {'samplerate': rates['recommended_samplerate_hz'], 'capture_samplerate': rates['capture_rate_hz'],
            'chunksize': clocks['chunksize'], 'resampler': resampler['resampler'],
            'enable_rate_adjust': clocks['enable_rate_adjust'], 'target_level': clocks['target_level'],
            'adjust_period': clocks['adjust_period'], 'format': usb['inputs']['playback_format'],
            'dither': depth['recommended_dither']}


def _bandwidth_summary(report):
    if report is None:
        return None
    load = report['classes'].get(report['judged_mode'], {})
    return {'usb_mode': report['judged_mode'], 'total_mbps': report['total_mbps'],
            'usable_mbps': load.get('usable_mbps'), 'utilization_pct': load.get('utilization_pct')}


def _dynamic_range_summary(report):
    names = ('playback_bits', 'theoretical_snr_db', 'noise_floor_dbfs', 'effective_snr_db', 'dsp_headroom_db')
    return None if report is None else {name: report[name] for name in names}


def audit_sample_rate_chain(spec):
    """audit_sample_rate_chain(spec: dict) -> dict: judge a whole chain from the source to the DAC; never raises.

    ``spec`` is flat and has the fields of the other functions, each once. Required are ``source_rate_hz``,
    ``dac_rate_hz``, ``capture_type``, ``source_format`` and ``playback_format``. The capture rate, rate adjust and the
    tunable clock of the resampler are worked out and are not given. ``processed`` counts as True if anything resamples.

    It fails if a section fails, and if a section or the spec itself is refused.

    ``sections`` holds the reports of the functions, or None for one that is refused or was not reached.
    ``recommended_camilladsp`` has the settings for the chain as it arrives at CamillaDSP now, so if stages before it
    are changed, run the audit again. It is None if anything is refused or the USB bandwidth fails. ``dither`` in it is
    for a filter at the end of the pipeline, and the rest belongs to ``devices``, with ``format`` in its ``playback``.
    ``bandwidth`` and ``dynamic_range`` sum up their sections. The advice for failures comes first in
    ``recommendations``.
    """
    findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
    try:
        _audit(spec, findings, sections)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        findings, sections = _Findings(), dict.fromkeys(_SECTIONS)
        findings.add('structure', [('fail', f'The spec is refused: {_reason(error)}', _FIX_INPUTS)], '')
        for name in AUDIT_CHECKS[1:]:
            findings.skip(name, 'Not checked, because the spec could not be read.')
    urgent = [issue['recommendation'] for issue in findings.issues if issue['severity'] == 'fail']
    findings.recommendations = list(dict.fromkeys(
        advice for advice in (*urgent, *findings.recommendations) if advice))
    return _report('sample_rate_audit', findings, recommended_camilladsp=_recommended(sections),
                   bandwidth=_bandwidth_summary(sections['usb_bandwidth']),
                   dynamic_range=_dynamic_range_summary(sections['bit_depth']), sections=sections)


# ---- command line --------------------------------------------------------------------------------
def _unique(pairs):
    """An object without a field given twice, of which json would silently keep the last."""
    found = dict(pairs)
    if len(found) != len(pairs):
        raise SampleRateAdvisorError('the input has a field twice', 'invalid_json')
    return found


def _load(path):
    try:
        if path == '-':
            text = sys.stdin.read(MAX_BYTES + 1)
        else:
            with open(path, encoding='utf-8') as file:
                text = file.read(MAX_BYTES + 1)
    except (OSError, ValueError) as error:
        raise SampleRateAdvisorError(f'the input cannot be read: {type(error).__name__}', 'unreadable') from None
    if len(text) > MAX_BYTES:
        raise SampleRateAdvisorError(f'the input is larger than {MAX_BYTES} characters', 'too_large')
    try:
        return json.loads(text, object_pairs_hook=_unique)
    except SampleRateAdvisorError:
        raise
    except (ValueError, RecursionError):
        raise SampleRateAdvisorError('the input is not valid JSON', 'invalid_json') from None


def main(argv=None):
    """Audit a JSON spec from a file or stdin and print the report. 0 is pass or warn, 1 fail, 2 unreadable input."""
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.sample_rate_advisor',
        description='Audit the sample rates, clocks, USB bandwidth and bit depth of an audio chain. Read-only.',
        epilog='Exit status: 0 pass or warn, 1 fail or invalid values, 2 unreadable input or wrong arguments.')
    parser.add_argument('spec', nargs='?', default='-', help='a JSON file, or - for stdin (the default)')
    path = parser.parse_args(argv).spec
    try:
        spec = _load(path)
    except SampleRateAdvisorError as error:
        print(json.dumps(error_payload(error), indent=2, allow_nan=False))
        return 2
    report = audit_sample_rate_chain(spec)
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
