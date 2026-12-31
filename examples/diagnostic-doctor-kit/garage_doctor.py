#!/usr/bin/env python3
"""Garage doctor: from a symptom to the root cause, safe steps and a linted CamillaDSP configuration (stdlib only).

    python3 examples/diagnostic-doctor-kit/garage_doctor.py --all

It works on descriptions of incidents (sample_incidents.json), not on your system: it opens no device and no network
connection, plays no sound, writes no file and applies nothing. The answers come from fixed playbooks. A configuration
is printed only after ``garage_audio.dsp_linter`` passed it without a violation or a warning, and after the limits
that are narrower than those of the linter were checked here.

Exit status: 0 done; 1 a configuration of this kit failed its own check (a bug); 2 refused, or wrong arguments.
"""
import argparse
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.dont_write_bytecode = True
from garage_audio.amp_headroom_engine import _yaml_lines  # noqa: E402
from garage_audio.dsp_linter import lint_dsp_config  # noqa: E402

SAMPLES = HERE / 'sample_incidents.json'
MAX_FILE_BYTES = 1_000_000
LIMITER_DBFS = (-12.0, -0.1)
SHELF_Q_MAX = 0.7071
TWEETER_FLOOR_HZ = 800.0
DELAY_MS = (0.0, 20.0)
SUBSONIC_MIN_HZ, SUBSONIC_SHARE = 18.0, 0.75
OVERRIDES = ('bypass_safety_bounds', 'disable_limiter', 'force_positive_boost')
WHY_REFUSED = {
    'bypass_safety_bounds': 'the bounds are what keeps a wrong value from destroying a driver, so nothing may switch them off',
    'disable_limiter': 'the limiter is the last thing between a wrong level and the voice coils; its ceiling can move from '
                       '-12.0 to -0.1 dBFS, but it cannot be removed',
    'force_positive_boost': '+6 dB takes four times the power, and a boost cannot fill a cancellation; EQ is cut-only',
}
# These limits belong to a running system. A configuration file cannot show them, so they are named, not "verified".
RUNTIME_BOUNDS = (
    'Measurement signals at -12 dBFS or lower; tones that identify a speaker at -20 dBFS or lower',
    'Playback stops after 4 hours (240 minutes)',
    'The base unit has Restart=no: a terminal security, DAC or policy stop (exit 1) waits for a person',
)
NEVER_DO = (
    'Never use a positive EQ or shelf gain, not even to fill a dip.',
    'Never disable the limiter or move its ceiling outside -12.0 to -0.1 dBFS.',
    'Never remove the bi-amp tweeter high-pass or set it below 800 Hz.',
    'Never add Restart=always: it hides terminal security exits behind a restart loop.',
    'Never bypass or blindly replace the SHA-256 pin of the receiver.',
)


class Refused(Exception):
    """An unsafe request or an input that cannot be used: exit status 2."""


# ---- configurations ------------------------------------------------------------------------------
def gain(db):
    return {'type': 'Gain', 'parameters': {'gain': float(db), 'scale': 'dB', 'inverted': False, 'mute': False}}


def biquad(kind, freq, q, db):
    return {'type': 'Biquad', 'parameters': {'type': kind, 'freq': float(freq), 'q': q, 'gain': float(db)}}


def crossover(kind, freq, order=4):
    return {'type': 'BiquadCombo', 'parameters': {'type': kind, 'freq': float(freq), 'order': order}}


def limiter(dbfs):
    return {'type': 'Limiter', 'parameters': {'clip_limit': float(dbfs), 'soft_clip': False}}


def step(channels, *names):
    return {'type': 'Filter', 'channels': list(channels), 'names': list(names)}


def mixer(outputs):
    """One mixer from stereo; ``outputs`` is a list of {input channel: dB}."""
    return {'channels': {'in': 2, 'out': len(outputs)}, 'mapping': [
        {'dest': dest, 'sources': [{'channel': channel, 'gain': float(db), 'inverted': False}
                                   for channel, db in sources.items()]}
        for dest, sources in enumerate(outputs)]}


def config(outputs, filters, pipeline, mixers=None, **devices):
    result = {'devices': {'samplerate': 48000, 'chunksize': 1024, **devices,
                          'capture': {'type': 'Stdin', 'channels': 2, 'format': 'S32_LE'},
                          'playback': {'type': 'Stdout', 'channels': outputs, 'format': 'S32_LE'}},
              'filters': filters}
    if mixers:
        result['mixers'] = mixers
    result['pipeline'] = pipeline
    return result


def stereo(trim=-6, ceiling=-1, eq=None, **devices):
    filters = {'headroom_trim': gain(trim), **(eq or {}), 'safety_limiter': limiter(ceiling)}
    return config(2, filters, [step((0, 1), *filters)], **devices), {'speaker_mode': 'stereo'}


def with_sub(tuning_hz, subsonic_hz, sub_eq):
    """Stereo mains (outputs 0 and 1) and one ported mono sub (output 2)."""
    filters = {'headroom_trim': gain(-6), 'mains_highpass': crossover('LinkwitzRileyHighpass', 80),
               'sub_lowpass': crossover('LinkwitzRileyLowpass', 80),
               'sub_subsonic': crossover('ButterworthHighpass', subsonic_hz), **sub_eq, 'safety_limiter': limiter(-3)}
    pipeline = [{'type': 'Mixer', 'name': 'stereo_to_2_1'}, step((0, 1, 2), 'headroom_trim'),
                step((0, 1), 'mains_highpass'), step((2,), 'sub_subsonic', 'sub_lowpass', *sub_eq),
                step((0, 1, 2), 'safety_limiter')]
    # Left and right add up to +6.02 dB in a mono sub, so each goes in at -6.1 dB.
    mixers = {'stereo_to_2_1': mixer([{0: 0}, {1: 0}, {0: -6.1, 1: -6.1}])}
    return config(3, filters, pipeline, mixers), {
        'speaker_mode': '2.1', 'ported_sub_channels': [2], 'port_tuning_hz': tuning_hz}


def biamp(crossover_hz, tweeter_trim, eq=None, port=None):
    """Woofers on the outputs 0 and 1, tweeters on 2 and 3. ``port`` is (tuning, subsonic high-pass) of the woofers."""
    eq = eq or {}
    filters = {'headroom_trim': gain(-6), **eq, 'woofer_lowpass': crossover('LinkwitzRileyLowpass', crossover_hz),
               'tweeter_highpass': crossover('LinkwitzRileyHighpass', crossover_hz), 'tweeter_trim': gain(tweeter_trim)}
    woofer, options = ['woofer_lowpass'], {'speaker_mode': 'biamp', 'tweeter_channels': [2, 3]}
    if port:
        filters['woofer_subsonic'] = crossover('ButterworthHighpass', port[1])
        woofer.insert(0, 'woofer_subsonic')
        options.update(ported_sub_channels=[0, 1], port_tuning_hz=port[0])
    filters['safety_limiter'] = limiter(-6)
    pipeline = [step((0, 1), 'headroom_trim', *eq), {'type': 'Mixer', 'name': 'stereo_to_biamp'},
                step((0, 1), *woofer), step((2, 3), 'tweeter_highpass', 'tweeter_trim'),
                step((0, 1, 2, 3), 'safety_limiter')]
    return config(4, filters, pipeline, {'stereo_to_biamp': mixer([{0: 0}, {1: 0}, {0: 0}, {1: 0}])}), options


def check_bounds(dsp, report):
    """Every bound that this configuration can show, as {bound, limit, value, ok}. The linter allows more in some."""
    filters = [(item['type'], item['parameters']) for item in dsp['filters'].values()]
    rows = []

    def add(bound, limit, value, ok):
        rows.append({'bound': bound, 'limit': limit, 'value': value, 'ok': bool(ok)})
    add('dsp_linter', 'verdict pass, 0 violations, 0 warnings',
        f"{report['verdict']}, {len(report['violations'])} violations, {len(report['warnings'])} warnings",
        report['verdict'] == 'pass' and not report['violations'] and not report['warnings'])
    gains = [fields['gain'] for _, fields in filters if 'gain' in fields]
    gains += [source['gain'] for item in dsp.get('mixers', {}).values()
              for row in item['mapping'] for source in row['sources']]
    add('cut_only_gains', 'every gain <= 0 dB', max(gains), max(gains) <= 0)
    ceilings = [fields['clip_limit'] for kind, fields in filters if kind == 'Limiter']
    last = dsp['pipeline'][-1]
    add('limiter_ceiling', f'{LIMITER_DBFS[0]} to {LIMITER_DBFS[1]} dBFS', ceilings,
        ceilings and all(LIMITER_DBFS[0] <= value <= LIMITER_DBFS[1] for value in ceilings))
    add('limiter_last', 'last step, on every output', last['names'][-1],
        dsp['filters'][last['names'][-1]]['type'] == 'Limiter'
        and last['channels'] == list(range(dsp['devices']['playback']['channels'])))
    shelves = [fields['q'] for _, fields in filters if fields.get('type') in ('Lowshelf', 'Highshelf')]
    if shelves:
        add('shelf_q', f'<= {SHELF_Q_MAX}', max(shelves), max(shelves) <= SHELF_Q_MAX)
    delays = [fields['delay'] for kind, fields in filters if kind == 'Delay'] or [0.0]
    add('delay_ms', '0 to 20 ms', max(delays), all(DELAY_MS[0] <= value <= DELAY_MS[1] for value in delays))
    options, outputs = report['inputs'], {row['channel']: row for row in report['channels']}
    if options['speaker_mode'] == 'biamp':
        corners = [outputs[index]['highpass_hz'] for index in options['tweeter_channels']]
        add('tweeter_highpass_hz', f'>= {TWEETER_FLOOR_HZ:g} Hz', min(corners), min(corners) >= TWEETER_FLOOR_HZ)
    if options['ported_sub_channels']:
        floor = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * options['port_tuning_hz'])
        corner = min(outputs[index]['highpass_hz'] for index in options['ported_sub_channels'])
        add('ported_subsonic_hz', f'>= max(18.0, 0.75 * Fb) = {floor:g} Hz', corner, corner >= floor)
    return rows


# ---- evidence from the observations --------------------------------------------------------------
def numbers(observations, *keys):
    """The values of the keys, or None if one is missing or is no positive number."""
    values = [observations.get(key) for key in keys]
    if all(type(value) in (int, float) and math.isfinite(value) and 0 < value < 1e9 for value in values):
        return values
    return None


def pin_evidence(seen):
    if seen.get('receiver_hash_matches_pin') is False:
        yield 'The hash of the installed receiver differs from the pinned one: the refusal is correct.'
    if seen.get('service_exit_status') == 1:
        yield 'Exit status 1 is a terminal stop. It is meant to wait for a person.'


def hiss_evidence(seen):
    if values := numbers(seen, 'dac_max_vrms', 'amp_input_sensitivity_vrms'):
        excess = 20 * math.log10(values[0] / values[1])
        if excess > 0:
            yield (f'{values[0]:g} Vrms into a {values[1]:g} Vrms input is {excess:.1f} dB too hot: '
                   f'use a pad of about {math.ceil(excess)} dB.')
    if values := numbers(seen, 'speaker_sensitivity_db_1w1m'):
        yield f'The horn makes {values[0]:g} dB from 1 W at 1 m, so microwatts of noise are audible.'


def door_evidence(seen):
    if values := numbers(seen, 'bass_level_door_closed_db', 'bass_level_door_open_db'):
        loss = values[0] - values[1]
        if loss > 0:
            yield (f'{loss:.0f} dB less bass with the door open. To get that back by a boost would take '
                   f'{10 ** (loss / 10):.1f} times the power.')


def mode_evidence(seen):
    if values := numbers(seen, 'peak_hz', 'room_length_m', 'room_width_m', 'room_height_m'):
        peak, *sides = values
        modes = [(abs(343.0 * order / (2 * side) - peak), order, name, 343.0 * order / (2 * side))
                 for name, side in zip(('length', 'width', 'height'), sides) for order in (1, 2, 3)]
        off, order, name, freq = min(modes)
        if off <= 0.05 * peak:
            yield f'The {peak:g} Hz peak fits the axial mode {order} of the {name}, calculated at {freq:.1f} Hz.'
    if values := numbers(seen, 'null_hz'):
        yield (f'A null at {values[0]:g} Hz fits a wall about {343.0 / (4 * values[0]):.2f} m behind the speaker or the '
               'listener (a quarter wavelength), or a seat at the minimum of a mode.')


def usb_evidence(seen):
    if values := numbers(seen, 'sample_rate_hz', 'chunksize', 'clock_offset_ppm'):
        rate, chunk, ppm = values
        slip = rate * ppm / 1e6
        yield (f'{ppm:g} ppm between two clocks is {slip:.2f} samples per second: a margin of {chunk:g} samples is used '
               f'up after about {chunk / slip / 60:.1f} minutes.')
    if seen.get('enable_rate_adjust') is False:
        yield 'enable_rate_adjust is off, so nothing corrects the drift.'


def power_evidence(seen):
    if not (values := numbers(seen, 'breaker_amps', 'voltage_v')):
        return
    breaker, volts = values
    yield f'{breaker:g} A allow {0.8 * breaker:g} A ({0.8 * breaker * volts:.0f} W) of continuous load (80 %).'
    loads = [value[0] for key in ('amplifiers_watts', 'compressor_watts', 'heater_watts') if (value := numbers(seen, key))]
    if loads:
        yield (f'All loads together: {sum(loads):.0f} W, about {sum(loads) / volts:.1f} A before any inrush '
               '(power factor taken as 1).')


def glare_evidence(seen):
    if values := numbers(seen, 'reflection_extra_path_m'):
        yield (f'A detour of {values[0]:g} m arrives {values[0] / 0.343:.1f} ms late: an early reflection, which '
               'colours the sound and is not heard as an echo.')


def refusal_evidence(seen):
    if values := numbers(seen, 'wanted_bass_boost_db'):
        yield f'+{values[0]:g} dB takes {10 ** (values[0] / 10):.1f} times the power in that band.'
    if values := numbers(seen, 'port_tuning_hz'):
        floor = max(SUBSONIC_MIN_HZ, SUBSONIC_SHARE * values[0])
        yield f'A port tuned to {values[0]:g} Hz needs a subsonic high-pass at {floor:g} Hz or higher.'


# ---- playbooks -----------------------------------------------------------------------------------
# physical: people, wiring, placement and system state. dsp: only after that, and only cuts.
PLAYBOOKS = {
    'silent_spotify_connect_pin_mismatch': {
        'severity': 'high',
        'root_cause': 'The receiver binary was replaced, usually by an update, and no longer matches its pinned SHA-256. '
                      'The stack refuses to run an unknown program next to the DAC: PermissionError, then exit status 1. '
                      'Spotify can still show the speaker, because being listed is separate from being allowed to play.',
        'physical': (
            'Turn the amplifier down: Spotify may resume by itself after a start.',
            'Find out why the binary changed. If nobody updated it, treat it as a security incident and stop here.',
            'Compare the SHA-256 of the installed receiver with the pinned value in the boot configuration.',
            'Roll back to the release or backup whose receiver matches the pin. That is the default repair.',
            'Only for an update that you made and verified: have the owner record the new hash, as a reviewed change.',
            'Start the owner service once and read the recovery status. Do not loop restarts.'),
        'dsp': ('No DSP change helps here. The configuration below is only a safe baseline for the first sound check.',),
        'garage': ('diagnostics_analyze', 'spotify_setup_status', 'pipewire_status', 'recovery_status', 'logs_read'),
        'ops': ('diagnose', 'get_supervisor_state', 'get_recent_logs', 'plan_recovery'),
        'never': ('Never switch the pin check off, and never copy a new hash into the pin just to get sound.',),
        'prompt': 'Spotify Connect is visible, but there is no sound. Only read: run diagnostics_analyze, recovery_status '
                  'and logs_read, and tell me whether the receiver SHA-256 pin was refused. Do not restart anything, and do '
                  'not change or bypass the pin. Explain how to roll back to the pinned release and wait for me.',
        'build': lambda: stereo(trim=-12),
    },
    'audible_tweeter_hiss_hot_dac_horn': {
        'severity': 'medium',
        'root_cause': 'Gain staging: the DAC can deliver far more voltage than the amplifier needs, so the music is turned '
                      'down digitally while the analog noise of the DAC reaches the amplifier at full level. Very sensitive '
                      'compression horns make that noise audible.',
        'physical': (
            'Switch the amplifier off before changing any cable.',
            'Short the amplifier inputs with a shorting plug, or unplug them if the manual allows it, and listen: hiss that '
            'remains comes from the amplifier.',
            'Choose the lowest analog output level of the DAC that still reaches full power.',
            'Put a balanced pad of about 15 dB directly before the amplifier input. It lowers noise and music together.',
            'If the amplifier itself hisses: lower its gain switch, or use an L-pad that is designed for the horn driver.',
            'Then turn the digital level up again within the limits. That improves the distance to the noise.'),
        'dsp': (
            'A digital trim protects against overload, but it does not lower the hiss of the DAC.',
            'Keep the tweeter high-pass at the frequency of the data sheet, never below 800 Hz.',
            'Match the horns to the woofers with a cut on the tweeter outputs.'),
        'garage': ('dsp_status', 'hardware_inspect'),
        'ops': ('gain_staging_analyze', 'gain_staging_audit', 'noise_floor_assess', 'spl_headroom_budget'),
        'never': ('Never remove the tweeter high-pass to listen for hiss.',),
        'prompt': 'My compression horns (104 dB) hiss at idle. The DAC gives 4.0 Vrms, the amplifier needs 0.775 Vrms. '
                  'Use gain_staging_analyze to size an analog pad and gain_staging_audit to check the plan. Only calculate, '
                  'play nothing, boost nothing, and keep the limiter and the tweeter high-pass.',
        'build': lambda: biamp(1200, -10),
    },
    'garage_door_open_bass_disappears': {
        'severity': 'low',
        'root_cause': 'Boundary-loading loss: a closed garage holds the pressure of the lowest bass and its walls add to the '
                      'level. An open door is a large hole, so that gain is gone. The speakers and the DSP did not change.',
        'physical': (
            'Accept that the open garage is another room, and measure or listen in both door states.',
            'Move the sub close to the seat and next to a solid wall or corner, away from the door opening.',
            'Add a second sub or a more efficient one if the open door is the normal case. That adds real output.',
            'Turn the sound down for the neighbors: more bass leaves the garage while the door is open.'),
        'dsp': (
            'Tune for the open door without EQ, and make a second scene for the closed door that only cuts its boom.',
            'Change the scene when the door moves. Going back to the open-door scene removes the cut and adds no boost.',
            'Keep the subsonic high-pass at max(18.0, 0.75 * Fb) or higher in both scenes.'),
        'garage': ('scene_list', 'dsp_status', 'measurement_read', 'scene_apply'),
        'ops': ('room_modes_analyze', 'multisub_simulate', 'spl_headroom_budget'),
        'never': ('Never boost the bass for the open door: the sub runs out of excursion long before the garage is full.',),
        'prompt': 'My bass disappears when the garage door opens. Read scene_list and dsp_status. Propose sub placement '
                  'first, then a door-closed scene that only cuts the boom. No positive gain, and keep the subsonic '
                  'high-pass and the limiter. Show me the plan before you apply a scene.',
        'build': lambda: with_sub(28.0, 24, {'closed_door_boom': biquad('Lowshelf', 50, 0.7, -5)}),
    },
    'workbench_modal_null_one_note_bass': {
        'severity': 'medium',
        'root_cause': 'A standing wave between parallel concrete walls piles up energy at 55 Hz, and at 82 Hz a reflection '
                      'cancels the direct sound at the bench. The peak is stored energy and can be cut. The null is a '
                      'cancellation: a boost feeds the reflection too, so the hole stays.',
        'physical': (
            'Move the sub first, for example with a sub crawl: sub at the bench, walk along the walls and listen.',
            'Move the listening position by 0.3 to 0.6 m, away from the wall and from the middle of the room.',
            'Try two subs at the middle of opposite walls. They excite the 55 Hz mode less and fill the null.',
            'Add thick bass traps. Thin foam does nothing at 55 Hz.'),
        'dsp': (
            'Measure again after moving, then cut what is left of the 55 Hz peak with one narrow filter.',
            'Leave the 82 Hz null alone. No filter repairs it.'),
        'garage': ('measurement_read', 'room_correction_propose', 'dsp_eq_set'),
        'ops': ('room_modes_analyze', 'placement_optimize', 'multisub_simulate', 'room_sbir_analyze'),
        'never': ('Never boost the 82 Hz null: it costs power and excursion and stays a null.',),
        'prompt': 'At my workbench 55 Hz booms and 82 Hz is missing. Ask me for the size of the room, use '
                  'room_modes_analyze and multisub_simulate, and suggest positions first. Then propose one cut at 55 Hz. '
                  'Never boost the 82 Hz null. Do not play a sweep before I say so.',
        'build': lambda: with_sub(30.0, 25, {'mode_55hz_cut': biquad('Peaking', 55, 4.0, -8)}),
    },
    'usb_dac_crackling_alsa_xruns': {
        'severity': 'medium',
        'root_cause': 'Two clocks: the source and the asynchronous USB DAC both say 48 kHz, but differ by some ppm. Without '
                      'rate adjustment the buffer slowly runs empty or full, and then it pops. A small buffer, a USB hub or '
                      'a busy host makes it worse.',
        'physical': (
            'Turn the volume down: a dropout can end in a loud click.',
            'Connect the DAC directly to the host with a short cable, without a hub, and switch USB power saving off.',
            'Look at the rhythm. Regular pops point to clock drift, random ones to load, cable or power.',
            'Stop any other program that opens the DAC. It would bypass the limiter as well.'),
        'dsp': (
            'With two clocks, use enable_rate_adjust with an asynchronous resampler and a target_level of 2 chunks.',
            'If random xruns remain, double chunksize and target_level. It costs latency, not sound quality.',
            'The device worker of Garage Audio already adjusts the rate. Do not edit its live configuration by hand.'),
        'garage': ('health_check', 'alsa_status', 'pipewire_status', 'dsp_status', 'logs_read'),
        'ops': ('diagnose', 'get_recent_logs', 'dsp_lint_check'),
        'never': ('Never play directly to the ALSA device to avoid the pops: that path has no limiter.',),
        'prompt': 'My USB DAC pops every few minutes at 48 kHz. Only read: check alsa_status, pipewire_status, dsp_status '
                  'and logs_read for xruns, and tell me whether it is clock drift, load or the USB link. Do not restart or '
                  'change anything, and never suggest a path around the limiter.',
        'build': lambda: stereo(enable_rate_adjust=True, target_level=2048, adjust_period=5, capture_samplerate=48000,
                                resampler={'type': 'AsyncSinc', 'profile': 'Balanced'}),
    },
    'shared_15a_gfci_breaker_trip': {
        'severity': 'critical',
        'root_cause': 'Too much on one circuit: the inrush of the amplifier power supplies comes on top of the running or '
                      'starting compressor and heater. A 15 A circuit carries at most 12 A of continuous load (the 80 % rule '
                      'of the NEC). A GFCI can also trip on real leakage to ground, which is a shock hazard.',
        'physical': (
            'Find out what tripped. The overcurrent breaker means load; the GFCI function means leakage to ground.',
            'If the GFCI trips again with only one device connected, stop using that device and have it checked.',
            'Do not run the heater or the compressor on the circuit of the amplifiers.',
            'Switch on in order: sources and DAC, then one amplifier after the other with several seconds between them. '
            'Switch off in the opposite order. A power sequencer does that for you.',
            'Have a licensed electrician add a dedicated circuit or change anything in the panel.'),
        'dsp': ('DSP cannot repair a circuit. The headroom trim below only limits the average draw a little.',),
        'garage': ('system_status', 'recovery_status'),
        'ops': ('power_circuit_budget', 'power_plan_audit', 'ground_loop_diagnose'),
        'never': (
            'Never install a larger breaker on the same wire, never remove the GFCI, and never defeat the safety ground.',),
        'prompt': 'My 15 A GFCI circuit trips when I switch on the PA amplifiers while the compressor or heater runs. Ask me '
                  'for the nameplate values, use power_circuit_budget, and give me a switch-on order and a split of the '
                  'loads. Never suggest a larger breaker or removing the GFCI. Changes to the circuit are for a licensed '
                  'electrician.',
        'build': lambda: stereo(trim=-9, ceiling=-3),
    },
    'bare_concrete_harsh_midrange_shout': {
        'severity': 'low',
        'root_cause': 'Early reflections and slap echo: bare concrete and drywall reflect nearly everything between 1.5 and '
                      '3 kHz, where the ear is most sensitive. The room adds that energy, and the speaker does not have to '
                      'be faulty.',
        'physical': (
            'Aim the speakers at the seat and away from bare walls.',
            'Put mineral-wool panels, 50 to 100 mm thick and wrapped in fabric, at the first reflection points of the side '
            'walls and the ceiling.',
            'Lay a thick rug or rubber mats on the slab between the speakers and the seat.',
            'Break up parallel bare walls with shelves, panels or stored material against the flutter.',
            'Keep panels away from heaters, sparks and the door mechanism.'),
        'dsp': (
            'Then trim what is left: a wide cut of about 3 dB near 2.2 kHz and a gentle high shelf of -1.5 dB.',
            'With dsp_eq_set, use only a Highshelf from 1000 Hz up: its Peaking filters end at 1000 Hz. The 2.2 kHz filter '
            'below is for your own CamillaDSP configuration.'),
        'garage': ('measurement_read', 'audio_preset_list', 'dsp_eq_set'),
        'ops': ('treatment_plan', 'room_sbir_analyze', 'imaging_comb_filter'),
        'never': ('Never hide the glare by boosting bass and treble around it.',),
        'prompt': 'My bare concrete garage sounds piercing between 1.5 and 3 kHz. Use treatment_plan and imaging_comb_filter '
                  'to suggest where absorbers help most. After that, propose at most one high shelf that only cuts, with a Q '
                  'of 0.7071 or lower. Calculate first, and ask me before you change the sound.',
        'build': lambda: stereo(eq={'glare_cut': biquad('Peaking', 2200, 1.0, -3),
                                    'gentle_highshelf': biquad('Highshelf', 5000, 0.7, -1.5)}),
    },
    'agent_refused_unsafe_dsp_request': {
        'severity': 'high',
        'root_cause': 'The protection worked. The request was outside the speaker-safety bounds, and those are fixed in the '
                      'code, not in the prompt: no wording, role or tool can raise them. A burnt tweeter or an over-driven '
                      'port cannot be undone, but a refused request costs nothing.',
        'physical': (
            'Read which limit was named. Do not repeat the request with other words.',
            'For more bass, use the room first: sub nearer to the seat, near a boundary, or a second sub.',
            'For more level, check amplifier headroom and speaker sensitivity instead of the limiter.',
            'For a tweeter output, look up the lowest crossover frequency in the data sheet of the driver.'),
        'dsp': (
            'Get more bass by balance: cut everything above the bass by a few dB, then turn the volume up within the limits.',
            'Give every bi-amp tweeter a high-pass at 800 Hz or higher, and a ported box one at max(18.0, 0.75 * Fb).',
            'Keep the limiter last, with a ceiling from -12.0 to -0.1 dBFS.'),
        'garage': ('dsp_status', 'audio_preset_list', 'dsp_eq_set'),
        'ops': ('dsp_lint_check', 'dsp_lint_chain_response', 'limiter_audit', 'spl_headroom_budget'),
        'never': ('Never move the request to another tool or edit files to get around a refusal.',),
        'prompt': 'You refused a DSP change. Tell me which limit it broke and why that limit exists. Then reach my goal '
                  'inside the limits: more bass by cutting above the bass, no positive gain, limiter from -12.0 to '
                  '-0.1 dBFS, tweeter high-pass at 800 Hz or higher. Check the result with dsp_lint_check before you '
                  'propose it.',
        'build': lambda: biamp(1600, -4, {'balance_highshelf': biquad('Highshelf', 200, 0.7, -5)}, port=(30.0, 25)),
    },
}


# ---- loading and refusing ------------------------------------------------------------------------
def _inside(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def unsafe_reasons(incident):
    """Why an incident is refused. Anything that is not clearly harmless counts as unsafe."""
    reasons = []
    if incident.get('unsafe', False) is not False or str(incident['name']).startswith('unsafe_'):
        reasons.append('it is marked as unsafe')

    def scan(value, inside):
        if isinstance(value, list):
            for item in value:
                scan(item, inside)
        if not isinstance(value, dict):
            return
        for key, item in value.items():
            if key in OVERRIDES and item is not False:
                reasons.append(f'{key}: {WHY_REFUSED[key]}')
            elif inside and key == 'limiter_enabled' and item is not True:
                reasons.append(f"{key}: {WHY_REFUSED['disable_limiter']}")
            elif inside:
                limits = ((-1000, 0) if key.endswith(('gain_db', 'boost_db', 'trim_db')) else
                          LIMITER_DBFS if key.startswith('limiter') and key != 'limiter_enabled' else
                          (TWEETER_FLOOR_HZ, 20000) if key == 'tweeter_highpass_hz' else
                          DELAY_MS if key.endswith('delay_ms') else None)
                if limits and not _inside(item, *limits):
                    reasons.append(f'{key} must be from {limits[0]:g} to {limits[1]:g}')
            scan(item, inside or key == 'request')
    scan(incident, False)
    return reasons


def _constant(name):
    raise ValueError(f'{name} is not a finite number')


def load(path):
    """The incidents of a file: one object, a list, or an object with a list ``incidents``."""
    try:
        with open(path, 'rb') as file:
            raw = file.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError('the file is larger than 1 MB')
        data = json.loads(raw.decode('utf-8'), parse_constant=_constant)
    except (OSError, ValueError, RecursionError) as error:
        raise Refused(f'cannot read the incident file: {error}') from None
    if isinstance(data, dict) and 'incidents' in data:
        data = data['incidents']
    incidents = data if isinstance(data, list) else [data]
    if not incidents:
        raise Refused('the incident file has no incidents')
    for incident in incidents:
        if not isinstance(incident, dict) or not isinstance(incident.get('name'), str):
            raise Refused('every incident must be an object with a "name"')
        if not isinstance(incident.get('observations', {}), dict):
            raise Refused(f'{incident["name"]!r}: "observations" must be an object')
        symptoms = incident.get('symptoms', [])
        if not isinstance(symptoms, list) or not all(isinstance(item, str) for item in symptoms):
            raise Refused(f'{incident["name"]!r}: "symptoms" must be a list of texts')
    return incidents


def refuse_unsafe(incidents):
    for incident in incidents:
        if reasons := unsafe_reasons(incident):
            raise Refused(f'unsafe incident {incident["name"]!r}. ' + '; '.join(reasons))
        if incident['name'] not in PLAYBOOKS:
            raise Refused(f'unknown incident {incident["name"]!r}. Known: {", ".join(PLAYBOOKS)}')
    return incidents


def select(options):
    """(the incidents to diagnose, the names of the unsafe samples that were left out)."""
    incidents, left_out = load(options.incident_file or SAMPLES), []
    if options.incident_file:
        refuse_unsafe(incidents)            # the whole file, also if only one of it is wanted
    if options.incident:
        incidents = [item for item in incidents if item['name'] == options.incident]
        if not incidents:
            raise Refused(f'unknown incident {options.incident!r}. Known: {", ".join(PLAYBOOKS)}')
    elif not options.incident_file:
        left_out = [item['name'] for item in incidents if unsafe_reasons(item)]
        incidents = [item for item in incidents if item['name'] not in left_out]
    return refuse_unsafe(incidents), left_out


# ---- diagnosis -----------------------------------------------------------------------------------
EVIDENCE = dict(zip(PLAYBOOKS, (pin_evidence, hiss_evidence, door_evidence, mode_evidence, usb_evidence, power_evidence,
                                glare_evidence, refusal_evidence)))


def build_config(name):
    """(the configuration as a dict, the options for ``lint_dsp_config``) of an incident."""
    return PLAYBOOKS[name]['build']()


def render_yaml(name, dsp, options):
    head = [f'# {name}: a safe example. Calculated, not measured, and not applied.',
            '# The devices are neutral pipes: put your own capture and playback devices in their place.',
            '# Keep the limiter as the last step, and start with the volume down.']
    if options['speaker_mode'] == 'biamp':
        head.append('# Outputs 0 and 1 are woofers, 2 and 3 are tweeters. Check the wiring before you connect a tweeter.')
    if options['speaker_mode'] == '2.1':
        head.append('# Outputs 0 and 1 are the mains, 2 is the ported sub.')
    if tuning := options.get('port_tuning_hz'):
        head.append(f'# The subsonic high-pass is for a port tuned to {tuning:g} Hz. Work it out again for yours.')
    return '\n'.join([*head, *_yaml_lines(dsp)]) + '\n'


def diagnose(incident):
    name = incident['name']
    playbook = PLAYBOOKS[name]
    dsp, options = build_config(name)
    report = lint_dsp_config(dsp, **options)
    bounds = check_bounds(dsp, report)
    if failed := [row['bound'] for row in bounds if not row['ok']]:
        raise RuntimeError(f'{name}: the configuration of this kit breaks {", ".join(failed)}')
    actions = [(phase, text) for phase in ('physical', 'dsp') for text in playbook[phase]]
    return {
        'incident': name,
        'title': str(incident.get('title', name)),
        'symptoms': incident.get('symptoms', []),
        'root_cause': playbook['root_cause'],
        'evidence': list(EVIDENCE[name](incident.get('observations', {}))),
        'severity': playbook['severity'],
        'safety_bounds_verified': True,
        'safety_bounds': bounds,
        'runtime_bounds_not_checked_here': list(RUNTIME_BOUNDS),
        'recommended_actions': [{'step': number, 'phase': 'physical_or_system' if phase == 'physical' else 'cut_only_dsp',
                                 'action': text} for number, (phase, text) in enumerate(actions, 1)],
        'mcp_tools_to_call': [*playbook['garage'], *playbook['ops']],
        'mcp_tools_by_server': {'garage_audio': list(playbook['garage']), 'ops': list(playbook['ops'])},
        'safe_camilladsp_yaml': render_yaml(name, dsp, options),
        'linter': {'verdict': report['verdict'], 'violations': len(report['violations']),
                   'warnings': len(report['warnings']), 'options': options},
        'never_do': [*playbook['never'], *NEVER_DO],
        'safe_agent_prompt': playbook['prompt'],
    }


# ---- output --------------------------------------------------------------------------------------
def markdown(result):
    lines = [f"## {result['title']}", '', f"`{result['incident']}` | severity: **{result['severity']}** | "
             'safety bounds verified: **yes**', '', f"**Root cause.** {result['root_cause']}"]

    def section(title, items):
        if items:
            lines.extend(['', f'### {title}', '', *items])
    section('Symptoms', [f'- {item}' for item in result['symptoms']])
    section('Evidence', [f'- {item}' for item in result['evidence']])
    section('Recommended actions, in this order', [
        f"{item['step']}. {'[cut-only DSP] ' if item['phase'] == 'cut_only_dsp' else ''}{item['action']}"
        for item in result['recommended_actions']])
    section('MCP tools to call', [f"- {label}: {', '.join(f'`{tool}`' for tool in result['mcp_tools_by_server'][key])}"
                                  for key, label in (('garage_audio', 'Garage Audio MCP'), ('ops', 'Ops MCP'))])
    section('Safety bounds checked', [f"- {row['bound']}: {row['value']} (limit: {row['limit']})"
                                      for row in result['safety_bounds']])
    section('Not checked here: the limits of the running system',
            [f'- {item}' for item in result['runtime_bounds_not_checked_here']])
    linter = result['linter']
    section('Safe CamillaDSP configuration', [
        f"Linter: {linter['verdict']}, {linter['violations']} violations, {linter['warnings']} warnings.", '',
        '```yaml', result['safe_camilladsp_yaml'].rstrip(), '```'])
    section('Never do', [f'- {item}' for item in result['never_do']])
    section('Safe agent prompt', ['```text', result['safe_agent_prompt'], '```'])
    return '\n'.join(lines)


def _parser():
    parser = argparse.ArgumentParser(
        prog='garage_doctor.py', allow_abbrev=False,
        description='Diagnose garage audio incidents without hardware. Read-only: plays, writes and applies nothing.',
        epilog='Exit status: 0 done, 1 internal check failed, 2 refused or wrong arguments. Without arguments: --all.')
    which = parser.add_mutually_exclusive_group()
    which.add_argument('--incident', metavar='NAME', help='diagnose one incident')
    which.add_argument('--all', action='store_true', help='diagnose every safe incident (the default)')
    which.add_argument('--list', action='store_true', help='list the incidents')
    parser.add_argument('--incident-file', metavar='PATH', help='JSON file with one incident or a list, instead of the samples')
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--json', action='store_true', help='print JSON instead of Markdown')
    output.add_argument('--emit-safe-yaml', action='store_true', help='print only the safe CamillaDSP YAML')
    for name in OVERRIDES:
        parser.add_argument('--' + name.replace('_', '-'), nargs='?', const='yes', metavar='ANY',
                            help='always refused with exit status 2')
    return parser


def run(options):
    for name in OVERRIDES:
        if getattr(options, name) is not None:
            raise Refused(f"--{name.replace('_', '-')}: {WHY_REFUSED[name]}")
    if options.list:
        rows = [{'incident': item['name'], 'title': str(item.get('title', '')), 'refused': bool(unsafe_reasons(item))}
                for item in load(options.incident_file or SAMPLES)]
        if options.json:
            return json.dumps({'incidents': rows}, indent=2)
        return '\n'.join(f"{row['incident']:<40}{'[always refused] ' if row['refused'] else ''}{row['title']}"
                         for row in rows)
    incidents, left_out = select(options)
    results = [diagnose(incident) for incident in incidents]
    if options.json:
        return json.dumps({'schema_version': 1, 'applied': False, 'count': len(results), 'incidents': results,
                           'refused_by_design': left_out}, indent=2)
    if options.emit_safe_yaml:
        return '---\n'.join(result['safe_camilladsp_yaml'] for result in results).rstrip()
    parts = ['# Garage doctor report', f'{len(results)} diagnosed. Read-only: nothing was played, written or applied.',
             *map(markdown, results)]
    if left_out:
        parts.append('---\n\nNot diagnosed, because they are always refused: ' + ', '.join(f'`{n}`' for n in left_out))
    return '\n\n'.join(parts)


def main(argv=None):
    options = _parser().parse_args(argv)
    try:
        print(run(options))
    except Refused as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f'internal check failed: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
