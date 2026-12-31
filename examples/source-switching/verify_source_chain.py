#!/usr/bin/env python3
"""Verify a chain with several sources: sample rates, buffers, loudness, limiter and routing up to the USB DAC.

Read-only and standard library only: nothing uses the network, opens a sound device, plays sound, writes a file or
applies a setting. It judges stated values and measures nothing.

  python3 examples/source-switching/verify_source_chain.py
  python3 examples/source-switching/verify_source_chain.py --list-presets
  python3 examples/source-switching/verify_source_chain.py --all
  python3 examples/source-switching/verify_source_chain.py --preset bluetooth-hot-dj-input-trim --input-trim-db -6
  python3 examples/source-switching/verify_source_chain.py --source optical --use-case tv --chunksize 512 --json
  python3 examples/source-switching/verify_source_chain.py --other-source airplay:44100:-16:-2 --reference-lufs -16

From other modules of Garage Audio:
  * source_routing: the source names, the range of a cut-only trim (-24 to 0 dB) and the 4-hour play cap;
  * audio_device: the range of the limiter ceiling (-12.0 to -0.1 dBFS);
  * sample_rate_advisor: the kind of a rate conversion, whether it needs a resampler, and the clocks (rate adjust);
  * latency_codec_advisor: the delay of an ALSA buffer (1000 * period * periods / rate) and of CamillaDSP
    (1000 * 2 * chunk size / rate), and nominal transport delays;
  * smart_diagnostics: the names of the root causes of silence, and the level that counts as silent.

DERIVED here, because no module has it:
  * capture rate: without --capture-rate-hz, CamillaDSP opens its input at the rate of the source that plays;
  * pipeline delay = capture buffer + CamillaDSP + resampler + target level + playback buffer. The resampler takes half
    of its filter length, estimated as 128, 192 and 256 frames for Fast, Balanced and Accurate. The target level only
    adds what is above the playback buffer, because it is the fill level of that same buffer. The transport delay of a
    wireless source is reported on its own and never counted;
  * xrun margin = playback buffer - one chunk: how late a chunk may come. Without any margin it fails. Below 5 ms, or
    10 ms on a USB hub, it warns. Chunks of 256 frames or less warn, and of 64 or less on a hub fail;
  * delay limits: tv warns above 150 ms and fails above 185 ms, the late bound for acceptable sound in ITU-R BT.1359.
    karaoke warns above 50 ms, a rule of thumb for hearing your own voice, and fails above 150 ms. music warns above
    500 ms. These are limits of the pipeline alone; latency_codec_advisor judges the whole chain, and more strictly;
  * trim = the smallest cut that brings a source down to the reference loudness and leaves 10 dB, a rule of thumb for
    the peaks of music, between its loudness and the limiter ceiling. It is never above 0 dB: a quiet source is not
    boosted, the others come down to it. More than 1 dB above that warns, and so do sources over 3 dB apart;
  * routing: outputs are counted from 1 as on the interface, and camilladsp_mapping has them from 0 as in CamillaDSP;
  * the worst finding decides the status, and with --all the worst preset.

How the inputs are put together: an option replaces that one value of the preset, or of the default preset. --source
also brings the typical rate, loudness and rate adjust of that source, with no trim, unless they are given too.
--other-source replaces all other sources of the preset. The report says what was changed that way.

The values of the presets and of the typical sources are ILLUSTRATIVE and not measurements. Replace them with your own.

Exit status: 0 for PASS and WARN, 1 for FAIL, 2 on invalid input, with one line "error: ..." on stderr and nothing on
stdout, also with --json. A positive trim, a limiter outside its range and a play cap over 240 min are invalid input.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import textwrap

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import latency_codec_advisor as latency  # noqa: E402
from garage_audio import sample_rate_advisor as rates  # noqa: E402
from garage_audio.audio_device import LIMITER_DB  # noqa: E402
from garage_audio.smart_diagnostics import ROOT_CAUSES, SILENT_DBFS  # noqa: E402
from garage_audio.source_routing import PLAY_MINUTES, SPECIFIC_SOURCES, TRIM_DB  # noqa: E402

SCHEMA_VERSION = 1
WIDTH = 100
SEVERITIES = ('PASS', 'WARN', 'FAIL')
CHECKS = {'sample_rate': 'Sample rate and resampling', 'buffer_latency': 'Buffer latency and xrun margin',
          'loudness_limiter': 'Source loudness and limiter headroom', 'output_routing': 'Output routing and "no sound"'}
ILLUSTRATIVE_NOTE = 'The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.'
SAFETY_NOTE = ('Read-only: nothing was changed. Turn the amplifier down before you change a sample rate, a buffer or '
               'a route, and raise it slowly afterwards.')

# Name: (section for CamillaDSP, frames of delay). The delay is an estimate: half the filter length.
RESAMPLERS = {
    'AsyncSinc': ({'type': 'AsyncSinc', 'profile': 'Balanced'}, 96),    # without a profile it is judged as Balanced
    'AsyncSinc/Fast': ({'type': 'AsyncSinc', 'profile': 'Fast'}, 64),
    'AsyncSinc/Balanced': ({'type': 'AsyncSinc', 'profile': 'Balanced'}, 96),
    'AsyncSinc/Accurate': ({'type': 'AsyncSinc', 'profile': 'Accurate'}, 128),
    'AsyncPoly': ({'type': 'AsyncPoly', 'interpolation': rates.POLY_INTERPOLATION}, 2),
    'disabled': (None, 0)}
RESAMPLER_NAMES = {**{name.lower(): name for name in RESAMPLERS}, 'none': 'disabled', 'off': 'disabled'}

SMALL_CHUNK, TINY_CHUNK = 256, 64
MIN_MARGIN_MS, MIN_HUB_MARGIN_MS = 5.0, 10.0
# Use case: (warns above, fails above) in ms, see above.
LATENCY_BOUNDS_MS = {'music': (latency.USE_CASE_LIMITS_MS['music'][0], None), 'tv': (150.0, 185.0),
                     'karaoke': (50.0, 150.0)}
PEAK_ROOM_DB, TRIM_TOLERANCE_DB, MAX_SPREAD_DB = 10.0, 1.0, 3.0
DSP_STATES, SINKS = ('running', 'stalled', 'stopped'), ('camilladsp', 'other', 'none')

# ILLUSTRATIVE typical values. capture_type and clock are for sample_rate_advisor.plan_clock_domains, transport is for
# latency_codec_advisor and None where it depends on the player.
SOURCES = {
    'spotify': {'rate_hz': 44100, 'lufs': -14.0, 'rate_adjust': False, 'capture_type': 'streamer', 'clock': 'auto',
                'transport': 'spotify_connect'},
    'airplay': {'rate_hz': 44100, 'lufs': -16.0, 'rate_adjust': False, 'capture_type': 'streamer', 'clock': 'auto',
                'transport': 'airplay2'},
    'music_assistant': {'rate_hz': 48000, 'lufs': -14.0, 'rate_adjust': False, 'capture_type': 'streamer',
                        'clock': 'auto', 'transport': None},
    'line_in': {'rate_hz': 48000, 'lufs': -18.0, 'rate_adjust': True, 'capture_type': 'adc', 'clock': 'auto',
                'transport': 'wired_pcm'},
    'optical': {'rate_hz': 48000, 'lufs': -23.0, 'rate_adjust': True, 'capture_type': 'toslink', 'clock': 'auto',
                'transport': 'wired_pcm'},
    'bluetooth': {'rate_hz': 48000, 'lufs': -8.0, 'rate_adjust': True, 'capture_type': 'pipe', 'clock': 'independent',
                  'transport': 'bt_sbc'}}

BASE = {
    'source': 'spotify', 'source_rate_hz': 44100, 'capture_rate_hz': None, 'dac_rate_hz': 48000,
    'resampler': 'AsyncSinc/Balanced', 'rate_adjust': False, 'clock': 'auto', 'other_sources': [],
    'chunksize': 1024, 'period_size': 1024, 'capture_periods': 2, 'playback_periods': 3, 'target_level': None,
    'usb_hub': False, 'use_case': 'music',
    'source_lufs': -14.0, 'reference_lufs': -14.0, 'input_trim_db': 0.0, 'limiter_dbfs': -1.0, 'play_cap_min': 240,
    'capture_channels': 2, 'playback_channels': 8, 'channel_map': [[1, 1], [2, 2]], 'speaker_outputs': [1, 2],
    'sink': 'camilladsp', 'muted': False, 'dsp_state': 'running', 'signal_dbfs': None}


def _preset(description, **values):
    return {'description': description, 'inputs': {**BASE, **values}}


_MA = {'source': 'music_assistant', 'source_rate_hz': 48000, 'resampler': 'disabled'}
DEFAULT_PRESET = 'spotify-connect-44k1-to-48k-asyncsinc'
# ILLUSTRATIVE values, not measurements.
PRESETS = {
    'spotify-connect-44k1-to-48k-asyncsinc': _preset(
        'Spotify Connect at 44.1 kHz into a DAC at 48 kHz, resampled once by CamillaDSP.', signal_dbfs=-12.0),
    'music-assistant-48k-native': _preset(
        'Music Assistant plays 48 kHz into a DAC at 48 kHz. Nothing is resampled.', **_MA, signal_dbfs=-10.0),
    'airplay-tv-optical-switching': _preset(
        'A TV on the optical input and AirPlay for music. AirPlay is cut down to the level of the TV; the change of '
        'the capture rate has to be handled.',
        source='optical', source_rate_hz=48000, rate_adjust=True, source_lufs=-23.0, reference_lufs=-23.0,
        chunksize=512, period_size=512, use_case='tv', signal_dbfs=-20.0,
        other_sources=[{'source': 'airplay', 'rate_hz': 44100, 'lufs': -16.0, 'trim_db': -7.0}]),
    'bluetooth-hot-dj-input-trim': _preset(
        'A DJ phone on Bluetooth at -8 LUFS without normalization. It needs a cut-only input trim.',
        source='bluetooth', source_rate_hz=48000, rate_adjust=True, source_lufs=-8.0, signal_dbfs=-0.5),
    'usb-hub-small-buffer-xrun-risk': _preset(
        'Chunks of 128 frames and two short periods through a USB hub. One late transfer is a dropout.',
        **_MA, chunksize=128, period_size=128, playback_periods=2, usb_hub=True, signal_dbfs=-12.0),
    'tv-karaoke-high-latency': _preset(
        'Karaoke with the microphones on the line input and chunks of 4096 frames. The voice comes back far too late.',
        source='line_in', source_rate_hz=48000, rate_adjust=True, source_lufs=-18.0, reference_lufs=-18.0,
        chunksize=4096, period_size=4096, use_case='karaoke', signal_dbfs=-18.0),
    'resample-disabled-rate-mismatch': _preset(
        'AirPlay at 44.1 kHz into a DAC at 48 kHz with the resampler switched off.',
        source='airplay', source_lufs=-16.0, reference_lufs=-16.0, resampler='disabled', signal_dbfs=-14.0),
    'visible-in-spotify-muted-sink': _preset(
        'Garage Speakers is visible in Spotify and plays, but the ALSA mixer control of the DAC is muted.',
        muted=True, signal_dbfs=-12.0),
    'wrong-channel-map-no-sound': _preset(
        'The music goes to outputs 1 and 2, but the amplifier is connected to outputs 3 and 4.',
        **_MA, speaker_outputs=[3, 4], signal_dbfs=-12.0),
    'dsp-stalled-no-sound': _preset(
        'AirPlay is connected and plays, but the CamillaDSP process is stalled and moves no audio.',
        source='airplay', source_lufs=-16.0, reference_lufs=-16.0, dsp_state='stalled', signal_dbfs=-14.0),
}

_RATE = (8000, 384000)                              # the range that both advisors take
_LUFS = (-70.0, 0.0)
WHOLE = {
    'source_rate_hz': (*_RATE, 'Hz'), 'capture_rate_hz': (*_RATE, 'Hz'), 'dac_rate_hz': (*_RATE, 'Hz'),
    'chunksize': (*latency.LATENCY_LIMITS['dsp_chunksize'], 'frames'),
    'period_size': (*latency.LATENCY_LIMITS['alsa_period_frames'], 'frames'),
    'capture_periods': (*latency.LATENCY_LIMITS['alsa_periods'], ''),
    'playback_periods': (*latency.LATENCY_LIMITS['alsa_periods'], ''), 'target_level': (1, 131072, 'frames'),
    'play_cap_min': (*PLAY_MINUTES, 'min'),
    'capture_channels': (1, rates.USB_LIMITS['capture_channels'][1], ''),
    'playback_channels': (*rates.USB_LIMITS['playback_channels'], '')}
NUMBERS = {
    'source_lufs': (*_LUFS, 'LUFS'), 'reference_lufs': (*_LUFS, 'LUFS'), 'input_trim_db': (*TRIM_DB, 'dB'),
    'limiter_dbfs': (*LIMITER_DB, 'dBFS'), 'signal_dbfs': (-200.0, 0.0, 'dBFS')}
CHOICES = {'source': SPECIFIC_SOURCES, 'resampler': tuple(RESAMPLERS), 'clock': rates.CLOCK_RELATIONS,
           'use_case': tuple(LATENCY_BOUNDS_MS), 'dsp_state': DSP_STATES, 'sink': SINKS}
FLAGS = ('rate_adjust', 'usb_hub', 'muted')
OPTIONAL = ('capture_rate_hz', 'target_level', 'signal_dbfs')
MAX_CHANNEL = rates.USB_LIMITS['playback_channels'][1]


class SourceChainError(ValueError):
    """An invalid input. ``field`` is the name in the inputs."""

    def __init__(self, field, message):
        super().__init__(f'{field}: {message}')
        self.field, self.message = field, message


# ---- inputs --------------------------------------------------------------------------------------
def _check_number(field, value, limits, whole=False):
    low, high, unit = limits
    kinds = (int,) if whole else (int, float)
    if type(value) not in kinds or not low <= value <= high:        # the comparison also refuses NaN
        only_cuts = '; a trim can only cut, never boost' if field in ('input_trim_db', 'trim_db') else ''
        raise SourceChainError(field, f"must be a {'whole' if whole else 'finite'} number from {low:.10g} to "
                                      f'{high:.10g} {unit}'.rstrip() + only_cuts)


def _check_list(field, value, size):
    """A list of channels, or of groups of ``size`` channels, without repeats."""
    def is_channel(item):
        return type(item) is int and 1 <= item <= MAX_CHANNEL
    if type(value) is not list or not all(
            type(item) is list and len(item) == size and all(map(is_channel, item)) if size else is_channel(item)
            for item in value):
        raise SourceChainError(field, f'channels are whole numbers from 1 to {MAX_CHANNEL}')
    if any(item in value[:index] for index, item in enumerate(value)):
        raise SourceChainError(field, 'names the same one twice')


def validate(inputs):
    """Raises a SourceChainError unless ``inputs`` has exactly the fields of BASE with valid values."""
    if type(inputs) is not dict or set(inputs) != set(BASE):
        raise SourceChainError('inputs', 'must have exactly the fields ' + ', '.join(BASE))
    for field, value in inputs.items():
        if value is None and field in OPTIONAL:
            continue
        if field in WHOLE:
            _check_number(field, value, WHOLE[field], whole=True)
        elif field in NUMBERS:
            _check_number(field, value, NUMBERS[field])
        elif field in CHOICES and (type(value) is not str or value not in CHOICES[field]):
            raise SourceChainError(field, 'must be one of ' + ', '.join(CHOICES[field]))
        elif field in FLAGS and type(value) is not bool:
            raise SourceChainError(field, 'must be true or false')
    _check_list('channel_map', inputs['channel_map'], 2)
    _check_list('speaker_outputs', inputs['speaker_outputs'], 0)
    if not inputs['speaker_outputs']:
        raise SourceChainError('speaker_outputs', 'needs at least one output')
    others, seen = inputs['other_sources'], {inputs['source']}
    if type(others) is not list:
        raise SourceChainError('other_sources', 'must be a list')
    for item in others:
        if type(item) is not dict or set(item) != {'source', 'rate_hz', 'lufs', 'trim_db'}:
            raise SourceChainError('other_sources', 'each one has source, rate_hz, lufs and trim_db')
        if type(item['source']) is not str or item['source'] not in SPECIFIC_SOURCES:
            raise SourceChainError('other_sources', 'source must be one of ' + ', '.join(SPECIFIC_SOURCES))
        if item['source'] in seen:
            raise SourceChainError('other_sources', f"{item['source']} is there twice")
        seen.add(item['source'])
        for name, limits, whole in (('rate_hz', WHOLE['source_rate_hz'], True), ('lufs', NUMBERS['source_lufs'], False),
                                    ('trim_db', NUMBERS['input_trim_db'], False)):
            try:
                _check_number(name, item[name], limits, whole)
            except SourceChainError as error:
                raise SourceChainError('other_sources', f"{item['source']}: {error}") from None


def merge(preset, overrides):
    """(inputs, notes on the values that changed along with an override). The preset itself is not changed."""
    inputs, notes = json.loads(json.dumps(PRESETS[preset]['inputs'])), []
    name = overrides.get('source')
    if name in SOURCES and name != inputs['source']:
        typical = SOURCES[name]
        brought = {'source_rate_hz': typical['rate_hz'], 'source_lufs': typical['lufs'],
                   'rate_adjust': typical['rate_adjust'], 'input_trim_db': 0.0, 'clock': 'auto', 'signal_dbfs': None}
        brought = {field: value for field, value in brought.items()
                   if field not in overrides and inputs[field] != value}
        inputs.update(brought)
        if brought:
            notes.append(f'--source {name} also sets ' + ', '.join(
                f"{option(field)} {'unknown' if value is None else _plain(value)}" for field, value in brought.items())
                + ' (typical values, not measured).')
        kept = [item for item in inputs['other_sources'] if item['source'] != name]
        if 'other_sources' not in overrides and kept != inputs['other_sources']:
            inputs['other_sources'] = kept
            notes.append(f'{name} is the source now and no longer one of the other sources of the preset.')
    return {**inputs, **overrides}, notes


# ---- the four checks -----------------------------------------------------------------------------
class _Findings:
    def __init__(self):
        self.items = []

    def add(self, severity, code, message, remedy=None, source=None):
        self.items.append({'severity': severity, 'code': code, 'source': source, 'message': message, 'remedy': remedy})


def _tidy(value):
    return round(value, 6) + 0.0                    # no -0.0


def _sources(inputs):
    """Every source with its values, the one that plays first."""
    return [{'source': inputs['source'], 'rate_hz': inputs['source_rate_hz'], 'lufs': inputs['source_lufs'],
             'trim_db': inputs['input_trim_db']}, *inputs['other_sources']]


def _clock(name, inputs):
    playing = name == inputs['source']
    given = inputs['clock'] if playing else 'auto'
    return rates.plan_clock_domains({
        'capture_type': SOURCES[name]['capture_type'], 'dac_rate_hz': inputs['dac_rate_hz'],
        'clock_relation': SOURCES[name]['clock'] if given == 'auto' else given,
        'current_enable_rate_adjust': inputs['rate_adjust']})


def _judge_resampler(found, name, capture, inputs, conversion, needed):
    """What a working, but needless or weak, resampler choice costs."""
    dac, chosen = inputs['dac_rate_hz'], inputs['resampler']
    text = f'{name}: {capture} to {dac} Hz with {chosen}'
    better = f"Use {needed['type']}/{needed['profile']}." if needed else None
    if chosen == 'AsyncPoly' and (conversion == 'non_integer' or capture > dac):
        found.add('WARN', 'RESAMPLER_NO_ANTIALIASING', f'{text}, which has no anti-aliasing filter.', better, name)
    elif chosen == 'AsyncSinc/Fast' and conversion == 'non_integer':
        found.add('WARN', 'RESAMPLER_WEAK', f'{text}. The ratio is no whole number, where the Fast profile is least '
                  'exact and takes off a little treble.', better, name)
    elif chosen != 'disabled' and needed is None:
        found.add('WARN', 'RESAMPLER_NEEDLESS', f'{text}. The rates are equal and no second clock has to be followed.',
                  'Take the resampler out; it only costs processing time and delay.', name)
    elif chosen == 'disabled' and needed:
        found.add('WARN', 'RESAMPLER_NEEDED_FOR_CLOCK', f'{name}: rate adjust is on, but without a resampler it has '
                  'nothing to follow the second clock with.', better, name)
    elif chosen == 'disabled':
        found.add('PASS', 'RATE_NATIVE', f'{name}: {capture} Hz from the source to the DAC, without a resampler.',
                  source=name)
    else:
        why = {'exact': 'only to follow the clock of the source', 'non_integer': 'not a whole-number ratio'}.get(
            conversion, 'a whole-number ratio')
        found.add('PASS', 'RESAMPLER_OK', f'{text} ({why}).', source=name)


def check_sample_rate(inputs):
    found, chains, dac = _Findings(), [], inputs['dac_rate_hz']
    for item in _sources(inputs):
        name, rate = item['source'], item['rate_hz']
        playing = name == inputs['source']
        capture = inputs['capture_rate_hz'] or rate
        clock = _clock(name, inputs)
        advice = rates.recommend_resampler({'capture_rate_hz': capture, 'dac_rate_hz': dac,
                                            'rate_adjust': inputs['rate_adjust'] and clock['clock_domains'] == 2,
                                            'clock_tunable': clock['clock_tunable']})
        if rate != dac and inputs['resampler'] == 'disabled':
            found.add('FAIL', 'RATE_MISMATCH_NO_RESAMPLER', f'{name} delivers {rate} Hz, the DAC runs at {dac} Hz and '
                      'the resampler is disabled: the device refuses to open, or the pitch is wrong.',
                      f'Set capture_samplerate {rate} with the resampler AsyncSinc/Balanced, or run the DAC at {rate} '
                      'Hz. If another program converts before CamillaDSP, give its output rate as --source-rate-hz.',
                      name)
        elif capture != rate:
            found.add('FAIL', 'CAPTURE_RATE_MISMATCH', f'{name} delivers {rate} Hz, but CamillaDSP opens its input at '
                      f'{capture} Hz: the input stays closed, or the pitch is wrong.',
                      f'Set capture_samplerate to {rate}.', name)
        else:
            needed = advice['resampler']
            if needed is None and clock['clock_domains'] == 2 and not clock['clock_tunable']:                # Two clocks: the asynchronous resampler is needed once rate adjust follows the source clock.
                needed = rates.recommend_resampler({'capture_rate_hz': capture, 'dac_rate_hz': dac,
                                                    'rate_adjust': True, 'clock_tunable': False})['resampler']
            _judge_resampler(found, name, capture, inputs, advice['conversion'], needed)
        judged = clock['checks'][0]
        if judged['status'] == 'fail':
            found.add('FAIL', 'CLOCK_DRIFT', f"{name}: {judged['message']}", clock['issues'][0]['recommendation'], name)
        elif judged['status'] == 'warn' and playing:
            found.add('WARN', 'RATE_ADJUST_NEEDLESS', f"{name}: {judged['message']}",
                      clock['issues'][0]['recommendation'], name)
        chains.append({'source': name, 'source_rate_hz': rate, 'capture_rate_hz': capture, 'dac_rate_hz': dac,
                       'conversion': advice['conversion'], 'recommended_resampler': advice['resampler'],
                       'clock_domains': clock['clock_domains']})
    if inputs['capture_rate_hz'] is None and len({item['capture_rate_hz'] for item in chains}) > 1:
        found.add('WARN', 'CAPTURE_RATE_CHANGES', 'The sources have different rates, so the capture rate changes when '
                  'you switch. CamillaDSP does not follow by itself and stops or stays silent.',
                  'Load a configuration with the right capture_samplerate when you switch, or have the sources '
                  'converted to one rate before CamillaDSP.')
    resampler = RESAMPLERS[inputs['resampler']][0]
    devices = {'samplerate': dac, 'capture_samplerate': chains[0]['capture_rate_hz'], 'chunksize': inputs['chunksize'],
               'enable_rate_adjust': inputs['rate_adjust'], 'resampler': dict(resampler) if resampler else None}
    if inputs['target_level'] is not None:
        devices['target_level'] = inputs['target_level']
    return found, {'chains': chains, 'camilladsp_devices': devices}


def _stages(rate, period, periods, chunk):
    """The stages of latency_codec_advisor for one device, without transport, DAC and air."""
    return latency.budget_chain_latency({
        'transport': 'wired_pcm', 'sample_rate_hz': rate, 'alsa_period_frames': period, 'alsa_periods': periods,
        'dsp_chunksize': chunk, 'dac_group_delay_ms': 0, 'listener_distance_m': 0})['stages']


def _judge_delay(found, inputs, total):
    use, name = inputs['use_case'], inputs['source']
    warns, fails = LATENCY_BOUNDS_MS[use]
    text = f'The pipeline takes {total:.2f} ms'
    remedy = 'Use a smaller chunksize and shorter periods, one step at a time, and listen for dropouts.'
    if fails is not None and total > fails:
        found.add('FAIL', 'LATENCY_TOO_HIGH', f'{text}, more than the {fails:g} ms for {use}.', remedy)
    elif total > warns:
        found.add('WARN', 'LATENCY_HIGH', f'{text}, more than the recommended {warns:g} ms for {use}.', remedy)
    else:
        found.add('PASS', 'LATENCY_OK', f'{text}, within the {warns:g} ms for {use}.',
                  None if use == 'music' else 'A delay setting can only make sound later. If the sound is late, make the buffers '
                  'smaller instead.')
    transport = SOURCES[name]['transport']
    nominal = latency.TRANSPORT_LATENCY_MS[transport] if transport else None
    if use != 'music' and nominal:
        found.add('WARN', 'TRANSPORT_DELAY', f'{name} adds about {nominal:g} ms of its own (nominal), which is not '
                  'counted above.', f'Use a wired input for {use}, or a player that delays the picture by as much.',
                  name)
    return nominal


def check_buffer_latency(inputs):
    found = _Findings()
    capture, dac = inputs['capture_rate_hz'] or inputs['source_rate_hz'], inputs['dac_rate_hz']
    chunk, period, hub = inputs['chunksize'], inputs['period_size'], inputs['usb_hub']
    playback = _stages(dac, period, inputs['playback_periods'], chunk)
    buffer = period * inputs['playback_periods']
    target = inputs['target_level'] or 0
    stages = {
        'capture_buffer_ms': _stages(capture, period, inputs['capture_periods'], chunk)['alsa_buffer'],
        'camilladsp_ms': playback['camilladsp'],
        'resampler_ms': _tidy(1000 * RESAMPLERS[inputs['resampler']][1] / capture),
        'target_level_extra_ms': _tidy(1000 * max(0, target - buffer) / dac),
        'playback_buffer_ms': playback['alsa_buffer']}
    total, margin = _tidy(math.fsum(stages.values())), _tidy(1000 * (buffer - chunk) / dac)

    where = ' on a USB hub' if hub else ''
    if chunk <= TINY_CHUNK and hub:
        found.add('FAIL', 'CHUNK_TINY_ON_HUB', f'Chunks of {chunk} frames{where} leave no time for a late transfer: '
                  'expect xruns.', 'Use a chunksize of at least 512, or 1024 on a hub.')
    elif chunk <= SMALL_CHUNK:
        found.add('WARN', 'CHUNK_SMALL', f'Chunks of {chunk} frames{where} risk ALSA xruns, heard as clicks and '
                  'dropouts.', 'Use a chunksize of at least 512, or 1024 on a hub, and connect the DAC directly.')
    least = MIN_HUB_MARGIN_MS if hub else MIN_MARGIN_MS
    bigger = 'Use more playback periods or a larger period size, so that the buffer holds at least two chunks.'
    if margin <= 0:
        found.add('FAIL', 'PLAYBACK_BUFFER_TOO_SMALL', f'The playback buffer of {buffer} frames holds no more than one '
                  f'chunk of {chunk}, so it runs empty before the next one comes.', bigger)
    elif margin < least:
        found.add('WARN', 'XRUN_MARGIN_LOW', f'A chunk may only come {margin:.2f} ms late before an xrun; at least '
                  f'{least:g} ms is recommended{where}.', bigger)
    else:
        found.add('PASS', 'XRUN_MARGIN_OK', f'A chunk may come {margin:.2f} ms late before an xrun.')
    few = [name for name in ('capture', 'playback') if inputs[f'{name}_periods'] < 2]
    if few:
        found.add('FAIL', 'PERIODS_TOO_FEW', f"One period for {' and '.join(few)}: the device and the program would "
                  'need the same memory at the same time.', 'Use at least 2 periods, and 3 or more on a USB hub.')
    elif hub and inputs['playback_periods'] == 2:
        found.add('WARN', 'PERIODS_FEW_ON_HUB', 'Two playback periods are the bare minimum on a USB hub.',
                  'Use 3 or 4 playback periods.')
    if period * inputs['capture_periods'] < chunk:
        found.add('WARN', 'CAPTURE_BUFFER_SMALL', 'The capture buffer holds less than one chunk and can overrun while '
                  'CamillaDSP is busy.', 'Use more capture periods or a larger period size.')
    if target > buffer:
        found.add('WARN', 'TARGET_LEVEL_TOO_HIGH', f'A target level of {target} frames does not fit into the playback '
                  f'buffer of {buffer}.', 'Lower target_level, or make the playback buffer larger.')
    nominal = _judge_delay(found, inputs, total)
    warns, fails = LATENCY_BOUNDS_MS[inputs['use_case']]
    return found, {'use_case': inputs['use_case'], 'stages': stages, 'total_ms': total, 'xrun_margin_ms': margin,
                   'playback_buffer_frames': buffer, 'warn_above_ms': warns, 'fail_above_ms': fails,
                   'transport_nominal_ms': nominal}


def recommended_trim(lufs, reference, limiter):
    """The smallest cut in steps of 0.1 dB for the reference and the limiter, from TRIM_DB[0] to 0 dB."""
    wanted = math.floor(round((min(reference, limiter - PEAK_ROOM_DB) - lufs) * 10, 6)) / 10
    return max(TRIM_DB[0], min(TRIM_DB[1], wanted)) + 0.0


def check_loudness_limiter(inputs):
    found, levels = _Findings(), []
    reference, limiter = inputs['reference_lufs'], inputs['limiter_dbfs']
    ceiling = min(reference, limiter - PEAK_ROOM_DB)
    for item in _sources(inputs):
        name, trim = item['source'], item['trim_db']
        after, wanted = _tidy(item['lufs'] + trim), recommended_trim(item['lufs'], reference, limiter)
        room = _tidy(limiter - after)
        text = f'{name}: {after:.1f} LUFS after a trim of {trim:.1f} dB'
        excess = _tidy(after - ceiling)
        if excess <= TRIM_TOLERANCE_DB:
            quiet = '; it is quieter than the reference and is not boosted' if after < reference - TRIM_TOLERANCE_DB \
                else ''
            found.add('PASS', 'SOURCE_LEVEL_OK', f'{text}, {room:.1f} dB below the limiter ceiling{quiet}.',
                      source=name)
        elif item['lufs'] + TRIM_DB[0] > ceiling + TRIM_TOLERANCE_DB:
            found.add('WARN', 'TRIM_RANGE_EXCEEDED', f'{text}. Even the largest cut of {TRIM_DB[0]:g} dB does not '
                      f'bring it down to {ceiling:.1f} LUFS.', 'Turn the source itself down as well.', name)
        else:
            slam = room < PEAK_ROOM_DB
            why = (f'only {room:.1f} dB below the limiter ceiling of {limiter:g} dBFS, so its peaks are slammed into '
                   'the limiter') if slam else f'{after - reference:.1f} dB above the reference of {reference:g} LUFS'
            found.add('WARN', 'HOT_SOURCE_LIMITING' if slam else 'HOT_SOURCE', f'{text}, {why}.',
                      f'Set the input trim of {name} to {wanted:.1f} dB (cut-only).', name)
        levels.append({'source': name, 'lufs': item['lufs'], 'trim_db': trim, 'after_trim_lufs': after,
                       'recommended_trim_db': wanted, 'after_recommended_trim_lufs': _tidy(item['lufs'] + wanted),
                       'limiter_room_db': room})
    after = [item['after_trim_lufs'] for item in levels]
    spread = _tidy(max(after) - min(after))
    if spread > MAX_SPREAD_DB:
        found.add('WARN', 'SOURCE_LEVEL_JUMP', f'The loudness jumps by {spread:.1f} dB when you switch the source.',
                  f'Use the quietest source as the reference (--reference-lufs {min(after):.10g}) and cut the others '
                  'down to it. Never boost the quiet one.')
    found.add('PASS', 'LIMITER_AND_PLAY_CAP_OK', f'The limiter ceiling of {limiter:g} dBFS is within {LIMITER_DB[0]:g} '
              f"to {LIMITER_DB[1]:g} dBFS, and {inputs['play_cap_min']} min is within the play cap of "
              f'{PLAY_MINUTES[1]} min.')
    return found, {'reference_lufs': reference, 'limiter_dbfs': limiter, 'spread_db': spread, 'levels': levels,
                   'play_cap_min': inputs['play_cap_min'], 'play_cap_max_min': PLAY_MINUTES[1]}


def _map_text(pairs):
    return ', '.join(f'{source}:{output}' for source, output in pairs) or 'none'


def _judge_map(found, inputs):
    """The route from the input channels to the loudspeakers. True if no sound can come through it."""
    pairs, speakers = inputs['channel_map'], set(inputs['speaker_outputs'])
    inside, outside = inputs['capture_channels'], inputs['playback_channels']
    if not pairs:
        found.add('FAIL', 'CHANNEL_MAP_EMPTY', 'The mixer has no mapping, so no input reaches an output.',
                  'Map each input to an output with an amplifier, such as --channel-map 1:1,2:2.')
        return True
    bad = [pair for pair in pairs if pair[0] > inside or pair[1] > outside]
    if bad:
        found.add('FAIL', 'CHANNEL_MAP_OUT_OF_RANGE', f'{_map_text(bad)} names a channel that does not exist; there '
                  f'are {inside} inputs and {outside} outputs. CamillaDSP refuses such a configuration.',
                  'Correct the mapping, or the number of channels.')
        return True
    outputs = {output for _, output in pairs}
    if not outputs & speakers:
        found.add('FAIL', 'WRONG_OUTPUT_CHANNELS', f"The music goes to output {', '.join(map(str, sorted(outputs)))}, "
                  f"but the amplifier is on output {', '.join(map(str, sorted(speakers)))}.",
                  'Map the inputs to the outputs of the amplifier, or move the cables with the amplifier off.')
        return True
    problems = False
    if speakers - outputs:
        problems = True
        found.add('WARN', 'SPEAKER_OUTPUT_SILENT', f"Nothing is mapped to output "
                  f"{', '.join(map(str, sorted(speakers - outputs)))}, which has a loudspeaker.",
                  'Map an input to every output with a loudspeaker.')
    unused = sorted(set(range(1, inside + 1)) - {source for source, output in pairs if output in speakers})
    if unused:
        problems = True
        found.add('WARN', 'INPUT_NOT_HEARD', f"Input {', '.join(map(str, unused))} reaches no loudspeaker, so a part "
                  'of the music is missing.', 'Map every input that carries music.')
    summed = sorted(output for output in outputs if sum(pair[1] == output for pair in pairs) > 1)
    if summed:
        problems = True
        found.add('WARN', 'INPUTS_SUMMED', f"Several inputs are added up on output {', '.join(map(str, summed))}, "
                  'which can be up to 6 dB louder for two.', 'Cut each input in the mixer, by 6 dB for two of them.')
    if not problems:
        found.add('PASS', 'CHANNEL_MAP_OK', f'The mapping {_map_text(pairs)} reaches every loudspeaker output.')
    return False


# Cause: (what to look at, root cause in smart_diagnostics.ROOT_CAUSES), from the receiver to the DAC.
TRIAGE = {
    'receiver_not_connected': ('Does the receiver play into the input of CamillaDSP and not into another device? '
                               'Garage Speakers can be visible either way.', 'capture_connect_failed'),
    'source_silent': ('Is there a level at the input? Unpause, and turn up the volume in the app.', 'silent_signal'),
    'dsp_not_running': ('Does CamillaDSP run, and does it move audio?', 'owned_child_exited'),
    'sample_rate_mismatch': ('Do source, capture_samplerate and DAC agree? A device that is held at another rate does '
                             'not open.', 'output_fault'),
    'wrong_channel_map': ('Does the mixer send the music to the outputs with the amplifier?', 'layout_unconfigured'),
    'sink_muted': ('Is the ALSA mixer control of the DAC unmuted and above zero?', 'muted_or_zero_volume')}


def check_output_routing(inputs, rates_fail):
    found, causes = _Findings(), set()
    if inputs['sink'] != 'camilladsp':
        causes.add('receiver_not_connected')
        to = 'to another device' if inputs['sink'] == 'other' else 'nowhere'
        found.add('FAIL', 'RECEIVER_NOT_CONNECTED', f"{inputs['source']} plays {to}, not into the input of CamillaDSP.",
                  'Set the output device of the receiver to the input that CamillaDSP captures.')
    signal = inputs['signal_dbfs']
    if signal is not None and signal <= SILENT_DBFS:
        causes.add('source_silent')
        found.add('FAIL', 'SOURCE_SILENT', f"{inputs['source']} peaks at {signal:g} dBFS, which is silence.",
                  'Start playback, and turn up the volume in the app or on the source. Keep the amplifier low.')
    if inputs['dsp_state'] != 'running':
        causes.add('dsp_not_running')
        found.add('FAIL', f"DSP_{inputs['dsp_state'].upper()}", f"The CamillaDSP process is {inputs['dsp_state']}, so "
                  'no audio reaches the DAC. The receiver stays visible all the same.',
                  'Read the log of CamillaDSP for the cause, turn the amplifier down and start it again.')
    if rates_fail:
        causes.add('sample_rate_mismatch')          # the finding itself is in the check of the rates
    if _judge_map(found, inputs):
        causes.add('wrong_channel_map')
    if inputs['muted']:
        causes.add('sink_muted')
        found.add('FAIL', 'SINK_MUTED', 'The ALSA mixer control of the DAC is muted.',
                  'Turn the amplifier down, then unmute the control in alsamixer.')
    if not causes:
        found.add('PASS', 'SIGNAL_PATH_OK', 'The path from the receiver through CamillaDSP to the loudspeakers is '
                  'complete.' + (' The level of the source is not given and was not judged.' if signal is None else ''))
    triage = [{'cause': cause, 'state': 'problem' if cause in causes else
               'not_checked' if cause == 'source_silent' and signal is None else 'ok', 'question': question,
               'related_root_cause': related, 'related_summary': ROOT_CAUSES[related]}
              for cause, (question, related) in TRIAGE.items()]
    return found, {'sound_expected': not causes, 'triage': triage, 'camilladsp_mapping': [
        {'dest': output - 1, 'sources': [source - 1 for source, other in inputs['channel_map'] if other == output]}
        for output in sorted({output for _, output in inputs['channel_map']})]}


# ---- verification --------------------------------------------------------------------------------
def worst(severities):
    return max(severities, key=SEVERITIES.index, default='PASS')


def evaluate(inputs):
    """{'checks', 'findings', 'recommended_trims', 'status'} for a full set of inputs, see BASE."""
    validate(inputs)
    results = {'sample_rate': check_sample_rate(inputs), 'buffer_latency': check_buffer_latency(inputs),
               'loudness_limiter': check_loudness_limiter(inputs)}
    # Only what stops or detunes the source that plays now is a reason for silence. Drift only drops out.
    stopped = any(item['code'] in ('RATE_MISMATCH_NO_RESAMPLER', 'CAPTURE_RATE_MISMATCH')
                  and item['source'] == inputs['source'] for item in results['sample_rate'][0].items)
    results['output_routing'] = check_output_routing(inputs, stopped)
    checks = {name: {'title': CHECKS[name], 'status': worst(item['severity'] for item in found.items), **figures}
              for name, (found, figures) in results.items()}
    findings = [{'check': name, **item} for name, (found, _) in results.items() for item in found.items]
    trims = {item['source']: item['recommended_trim_db'] for item in checks['loudness_limiter']['levels']}
    return {'checks': checks, 'findings': findings, 'recommended_trims_db': trims,
            'status': worst(check['status'] for check in checks.values())}


def verify(preset=DEFAULT_PRESET, overrides=None):
    """The whole result as plain JSON data."""
    overrides = dict(overrides or {})
    inputs, changes = merge(preset, overrides)
    result = evaluate(inputs)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'source_chain_verification', 'read_only': True, 'applied': False,
            'preset': preset, 'description': PRESETS[preset]['description'], 'status': result['status'],
            'exit_status': int(result['status'] == 'FAIL'), 'overrides': overrides, 'inputs': inputs,
            'checks': result['checks'], 'findings': result['findings'],
            'recommended_trims_db': result['recommended_trims_db'],
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'changes': changes, 'safety': SAFETY_NOTE}}


def verify_all():
    results = [verify(name) for name in PRESETS]
    status = worst(result['status'] for result in results)
    return {'schema_version': SCHEMA_VERSION, 'kind': 'source_chain_verifications', 'read_only': True,
            'applied': False, 'status': status, 'exit_status': int(status == 'FAIL'),
            'notes': {'illustrative': ILLUSTRATIVE_NOTE, 'safety': SAFETY_NOTE}, 'verifications': results}


# ---- text ----------------------------------------------------------------------------------------
def option(name):
    return {'other_sources': '--other-source'}.get(name, '--' + name.replace('_', '-'))


def _wrap(text, first='', rest=None):
    return textwrap.wrap(text, WIDTH, initial_indent=first, subsequent_indent=first if rest is None else rest,
                         break_on_hyphens=False)


def _row(label, text):
    return _wrap(text, f'  {label:<18}', ' ' * 20)


def _plain(value):
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, list):
        if not value:
            return 'none'
        if isinstance(value[0], dict):
            return ', '.join(':'.join(_plain(part) for part in item.values()) for item in value)
        return _map_text(value) if isinstance(value[0], list) else ','.join(map(str, value))
    return f'{value:.10g}' if isinstance(value, float) else str(value)


def _resampler_text(section):
    return 'none' if section is None else '/'.join(section.values())


def _rate_lines(check, inputs):
    lines = []
    for item in check['chains']:
        lines += _row(item['source'], f"source {item['source_rate_hz']} Hz, capture {item['capture_rate_hz']} Hz, DAC "
                      f"{item['dac_rate_hz']} Hz; recommended resampler: "
                      f"{_resampler_text(item['recommended_resampler'])}")
    return lines + _row('Resampler', f"{inputs['resampler']}, rate adjust {'on' if inputs['rate_adjust'] else 'off'}")


def _latency_lines(check, inputs):
    names = {'capture_buffer_ms': 'Capture buffer', 'camilladsp_ms': 'CamillaDSP', 'resampler_ms': 'Resampler',
             'target_level_extra_ms': 'Target level', 'playback_buffer_ms': 'Playback buffer'}
    period = inputs['period_size']
    notes = {'capture_buffer_ms': f"{inputs['capture_periods']} periods of {period} frames",
             'camilladsp_ms': f"2 chunks of {inputs['chunksize']} frames", 'resampler_ms': 'estimate',
             'target_level_extra_ms': 'above the playback buffer',
             'playback_buffer_ms': f"{inputs['playback_periods']} periods of {period} frames"}
    lines = [f'  {names[name]:<18}{value:>8.2f} ms  ({notes[name]})' for name, value in check['stages'].items()]
    return [*lines, f"  {'Total':<18}{check['total_ms']:>8.2f} ms  (use case {check['use_case']})",
            f"  {'Xrun margin':<18}{check['xrun_margin_ms']:>8.2f} ms{'  (on a USB hub)' if inputs['usb_hub'] else ''}"]


def _loudness_lines(check, _):
    lines = _row('Limits', f"reference {check['reference_lufs']:g} LUFS, limiter {check['limiter_dbfs']:g} dBFS, play "
                 f"cap {check['play_cap_min']} of at most {check['play_cap_max_min']} min")
    for item in check['levels']:
        lines += _row(item['source'], f"{item['lufs']:.1f} LUFS, trim {item['trim_db']:.1f} dB, so "
                      f"{item['after_trim_lufs']:.1f} LUFS and {item['limiter_room_db']:.1f} dB below the limiter")
    return lines


def _routing_lines(check, inputs):
    signal = 'not given' if inputs['signal_dbfs'] is None else f"{inputs['signal_dbfs']:g} dBFS"
    lines = [*_row('Channel map', f"{_map_text(inputs['channel_map'])} (input:output), {inputs['capture_channels']} "
                   f"inputs, {inputs['playback_channels']} outputs, loudspeakers on "
                   f"{_plain(inputs['speaker_outputs'])}"),
             *_row('State', f"sink {inputs['sink']}, CamillaDSP {inputs['dsp_state']}, muted "
                   f"{_plain(inputs['muted'])}, source peak {signal}"),
             *_row('Sound expected', _plain(check['sound_expected'])),
             '  "I see Garage Speakers, but hear no sound", in this order:']
    marks = {'ok': '[ok]', 'problem': '[PROBLEM]', 'not_checked': '[not given]'}
    for number, item in enumerate(check['triage'], 1):
        lines += _wrap(item['question'], f"    {number}. {marks[item['state']]:<12}", ' ' * 19)
    return lines


_LINES = {'sample_rate': _rate_lines, 'buffer_latency': _latency_lines, 'loudness_limiter': _loudness_lines,
          'output_routing': _routing_lines}


def render_text(result):
    lines = ['Source chain', '', f"Preset: {result['preset']}", *_wrap(result['description'], '  '),
             *_wrap(ILLUSTRATIVE_NOTE, '  ')]
    if result['overrides']:
        lines.append('Overrides:')
        for name, value in result['overrides'].items():
            lines += _wrap(f'{option(name)} {_plain(value)}', '  ')
    for note in result['notes']['changes']:
        lines += _wrap(note, '  Note: ', '    ')
    for number, (name, check) in enumerate(result['checks'].items(), 1):
        lines += ['', f"{number}. {check['title']}: {check['status']}", *_LINES[name](check, result['inputs'])]
    lines += ['', 'Findings:']
    for item in result['findings']:
        lines += _wrap(f"[{item['severity']}] {item['code']}: {item['message']}", '  ', '    ')
        if item['remedy']:
            lines += _wrap(item['remedy'], '    -> ', '       ')
    lines += ['', 'Recommended input trim (cut-only, not applied):']
    lines += [f'  {name:<18}{trim:>6.1f} dB' for name, trim in result['recommended_trims_db'].items()]
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"STATUS: {result['status']}"])


def render_all(result):
    lines = ['Source chains of all presets', '', *_wrap(ILLUSTRATIVE_NOTE), '',
             f"{'Status':<8}{'Preset':<40}{'Rates':<7}{'Buffers':<9}{'Loudness':<10}{'Routing':<9}{'Delay':>10}"]
    for item in result['verifications']:
        rate, buffers, loudness, routing = (check['status'] for check in item['checks'].values())
        lines.append(f"{item['status']:<8}{item['preset']:<40}{rate:<7}{buffers:<9}{loudness:<10}{routing:<9}"
                     f"{item['checks']['buffer_latency']['total_ms']:>7.1f} ms")
    return '\n'.join([*lines, '', *_wrap(SAFETY_NOTE), '', f"WORST STATUS: {result['status']}"])


def as_json_text(value):
    return json.dumps(value, indent=2, allow_nan=False)


def list_presets(as_json):
    results = [verify(name) for name in PRESETS]
    if as_json:
        return as_json_text({
            'schema_version': SCHEMA_VERSION, 'kind': 'source_chain_presets', 'illustrative': ILLUSTRATIVE_NOTE,
            'default': DEFAULT_PRESET,
            'presets': [{name: result[name] for name in ('preset', 'description', 'status', 'exit_status', 'inputs')}
                        for result in results]})
    lines = _wrap(ILLUSTRATIVE_NOTE)
    for result in results:
        default = ' (default)' if result['preset'] == DEFAULT_PRESET else ''
        lines += _wrap(f"{result['preset']} [{result['status']}]{default}: {result['description']}", '  ', '      ')
    return '\n'.join(lines)


# ---- command line --------------------------------------------------------------------------------
def number(text):
    """An argparse type: a decimal number. The range is checked later, which also refuses 1e999, an infinity."""
    if not re.fullmatch(r'[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a finite number')
    return float(text) + 0.0                        # no -0.0


def whole(text):
    if not re.fullmatch(r'[+-]?[0-9]{1,9}', text):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not a whole number of at most 9 digits')
    return int(text)


def yes_no(text):
    if text.lower() not in ('yes', 'no'):
        raise argparse.ArgumentTypeError(f'{text[:20]!r} is not yes or no')
    return text.lower() == 'yes'


def resampler(text):
    if text.lower() not in RESAMPLER_NAMES:
        raise argparse.ArgumentTypeError(f"unknown resampler {text[:40]!r}; choose from {', '.join(RESAMPLERS)}")
    return RESAMPLER_NAMES[text.lower()]


def channels(text):
    return [whole(part) for part in text.split(',')]


def channel_map(text):
    """An argparse type: IN:OUT,IN:OUT, or none."""
    if text.lower() == 'none':
        return []
    pairs = [part.split(':') for part in text.split(',')]
    if any(len(pair) != 2 for pair in pairs):
        raise argparse.ArgumentTypeError(f'{text[:40]!r} is not IN:OUT[,IN:OUT...], such as 1:3,2:4, or none')
    return [[whole(part) for part in pair] for pair in pairs]


def other_source(text):
    """An argparse type: NAME[:RATE[:LUFS[:TRIM]]] with the typical values of that source, or none."""
    name, *parts = text.split(':')
    if text == 'none':
        return None
    if name not in SOURCES:
        raise argparse.ArgumentTypeError(f"unknown source {name[:40]!r}; choose from {', '.join(SOURCES)}")
    if len(parts) > 3:
        raise argparse.ArgumentTypeError(f'{text[:40]!r} is not NAME[:RATE[:LUFS[:TRIM]]]')
    values = {'rate_hz': SOURCES[name]['rate_hz'], 'lufs': SOURCES[name]['lufs'], 'trim_db': 0.0}
    for field, kind, part in zip(values, (whole, number, number), parts):
        values[field] = kind(part)
    return {'source': name, **values}


class Parser(argparse.ArgumentParser):
    """Errors are one line on stderr, without the long usage text."""

    def error(self, message):
        line = ''.join(char if char.isprintable() else '?' for char in ' '.join(message.split()))
        self.exit(2, f'error: {line}\n')

    def print_help(self, file=None):
        emit(self.format_help().rstrip('\n'))


_YES = {'type': yes_no, 'nargs': '?', 'const': True, 'metavar': 'yes|no'}
# Group: {input: (help, arguments for argparse)}. Limits are added to the help of numbers.
OPTIONS = {
    'sample rates': {
        'source': ('the source that plays, with its typical values', {'choices': SPECIFIC_SOURCES}),
        'source_rate_hz': ('rate of the source', {}),
        'capture_rate_hz': ('capture_samplerate of CamillaDSP (default: the rate of the source)', {}),
        'dac_rate_hz': ('samplerate of CamillaDSP and of the DAC', {}),
        'resampler': (f"{', '.join(RESAMPLERS)}", {'type': resampler, 'metavar': 'NAME'}),
        'rate_adjust': ('enable_rate_adjust of CamillaDSP', _YES),
        'clock': ('clocks of the source and the DAC, such as shared for a line input of the same interface',
                  {'choices': rates.CLOCK_RELATIONS}),
        'other_sources': ('another source to switch to; can be repeated; none removes those of the preset',
                          {'type': other_source, 'action': 'append', 'metavar': 'NAME[:RATE[:LUFS[:TRIM]]]'})},
    'buffers': {
        'chunksize': ('chunksize of CamillaDSP', {}), 'period_size': ('ALSA period of capture and playback', {}),
        'capture_periods': ('ALSA periods of the capture buffer', {}),
        'playback_periods': ('ALSA periods of the playback buffer', {}),
        'target_level': ('target_level of CamillaDSP', {}), 'usb_hub': ('the DAC is on a USB hub', _YES),
        'use_case': ('what the delay is judged for', {'choices': tuple(LATENCY_BOUNDS_MS)})},
    'loudness and limits': {
        'source_lufs': ('integrated loudness of the source', {}),
        'reference_lufs': ('loudness that louder sources are cut down to', {}),
        'input_trim_db': ('trim of the source, cut-only', {}), 'limiter_dbfs': ('ceiling of the limiter', {}),
        'play_cap_min': ('play time', {})},
    'routing': {
        'capture_channels': ('inputs of CamillaDSP', {}), 'playback_channels': ('outputs of the DAC', {}),
        'channel_map': ('mixer mapping, counted from 1, or none', {'type': channel_map, 'metavar': 'IN:OUT[,...]'}),
        'speaker_outputs': ('outputs with an amplifier, counted from 1', {'type': channels, 'metavar': 'OUT[,...]'}),
        'sink': ('where the receiver plays to', {'choices': SINKS}), 'muted': ('the DAC is muted in ALSA', _YES),
        'dsp_state': ('state of the CamillaDSP process', {'choices': DSP_STATES}),
        'signal_dbfs': (f'peak level of the source; {SILENT_DBFS} or less is silence', {})},
}
FIELDS = tuple(name for group in OPTIONS.values() for name in group)


def build_parser():
    presets = '\n'.join('\n'.join(_wrap(f"{name}: {preset['description']}", '  ', '      '))
                        for name, preset in PRESETS.items())
    parser = Parser(
        allow_abbrev=False, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage='%(prog)s [--preset NAME] [value options] [--json] | --all | --list-presets',
        description='Verify a chain with several sources up to the USB DAC.\n'
                    'Read-only: uses no network, opens no device, writes no file, applies nothing.',
        epilog=f'presets (illustrative values, not measurements):\n{presets}\n\n'
               'exit status:\n  0  PASS or WARN\n  1  FAIL\n  2  invalid input')
    start = parser.add_mutually_exclusive_group()
    start.add_argument('--preset', choices=tuple(PRESETS), metavar='NAME',
                       help=f'the starting values, see below (default: {DEFAULT_PRESET})')
    start.add_argument('--all', action='store_true', help='judge every preset; the worst status decides')
    start.add_argument('--list-presets', action='store_true', help='list the presets with their status and exit')
    parser.add_argument('--json', action='store_true', help='the same as --format json')
    parser.add_argument('--format', choices=('text', 'json'), help='default: text')
    for title, options in OPTIONS.items():
        group = parser.add_argument_group(title)
        for name, (text, arguments) in options.items():
            if name in WHOLE or name in NUMBERS:
                low, high, unit = WHOLE.get(name) or NUMBERS[name]
                text = f'{text}; {low:.10g} to {high:.10g} {unit}'.rstrip()
                arguments = {'type': whole if name in WHOLE else number, 'metavar': 'N'}
            names = [option(name)] + (['--output-channels'] if name == 'playback_channels' else [])
            # Without a default, only the options that were given are in the result.
            group.add_argument(*names, dest=name, default=argparse.SUPPRESS, help=text, **arguments)
            if name == 'dsp_state':
                group.add_argument('--dsp-running', default=argparse.SUPPRESS, **_YES,
                                   help='yes is --dsp-state running, no is --dsp-state stopped')
    return parser


def emit(text):
    try:
        print(text, flush=True)
    except BrokenPipeError:                 # the reader, like head, has stopped; the verdict still counts
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv=None):
    parser = build_parser()
    args = vars(parser.parse_args(argv))
    if args['json'] and args['format'] == 'text':
        parser.error('--json: cannot be combined with --format text')
    as_json = args['json'] or args['format'] == 'json'
    if 'dsp_running' in args:
        if 'dsp_state' in args:
            parser.error('--dsp-running: cannot be combined with --dsp-state')
        args['dsp_state'] = 'running' if args['dsp_running'] else 'stopped'
    if None in args.get('other_sources', ()):
        if len(args['other_sources']) > 1:
            parser.error('--other-source: none cannot be combined with a source')
        args['other_sources'] = []
    overrides = {name: args[name] for name in FIELDS if name in args}
    if args['all'] or args['list_presets']:
        if overrides:
            parser.error(f"{'--all' if args['all'] else '--list-presets'}: cannot be combined with options for values")
        if args['list_presets']:
            emit(list_presets(as_json))
            return 0
        result = verify_all()
        emit(as_json_text(result) if as_json else render_all(result))
        return result['exit_status']
    try:
        result = verify(args['preset'] or DEFAULT_PRESET, overrides)
    except SourceChainError as error:
        parser.error(f'{option(error.field)}: {error.message}')         # exits with 2
    emit(as_json_text(result) if as_json else render_text(result))
    return result['exit_status']


if __name__ == '__main__':
    sys.exit(main())
