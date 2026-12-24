"""Speaker topology, bi-amp crossover and subwoofer alignment advice inside fixed safety bounds.

Standard library only, and pure: nothing here reads a file, opens a device, plays or applies anything.
``advise_crossover`` proposes corner frequencies, cut-only trims and polarity and returns CamillaDSP filters to
preview; ``advise_subwoofer_alignment`` turns two distances into delay and polarity; ``audit_crossover_plan``
checks any plan, also a hand-made one, and never raises.

Everything is computed from analog prototypes of ideal drivers: flat, level-matched and equally far away.
The result is a starting point for a measurement, never a replacement for one.

Bands are named after the arguments: ``main`` (the woofer or the whole passive speaker), ``tweeter``, ``sub``.
"""
import math

TOPOLOGIES = ('2.0', '2.1', '2.2', 'biamp-2way', 'biamp-2way-sub')
BIAMP_TOPOLOGIES = ('biamp-2way', 'biamp-2way-sub')
SUB_TOPOLOGIES = ('2.1', '2.2', 'biamp-2way-sub')
# Output channels per band. Both subs of a 2.2 system use the same filters.
CHANNELS = {'2.0': {'main': ['left', 'right']},
            '2.1': {'main': ['left', 'right'], 'sub': ['mono']},
            '2.2': {'main': ['left', 'right'], 'sub': ['left', 'right']},
            'biamp-2way': {'main': ['left', 'right'], 'tweeter': ['left', 'right']},
            'biamp-2way-sub': {'main': ['left', 'right'], 'tweeter': ['left', 'right'], 'sub': ['mono']}}

# The policy floor: equal to audio_config.TWEETER_HIGHPASS_MIN_HZ (tests/crossover_advisor.py compares them).
TWEETER_HPF_FLOOR_HZ = 800.0
TWEETER_HPF_MAX_HZ = 8000.0
TWEETER_FS_FACTOR = 2.0
MIN_TWEETER_SLOPE_DB = 12
DEFAULT_MAIN_SUB_HZ = 80.0
SUBSONIC_FACTOR, SUBSONIC_ORDER = 0.7, 4
TRIM_FLOOR_DB = -24.0  # audio_config.ALIGNMENT_LIMITS['trim_db']: a larger cut cannot be stored there
MAX_STORED_DELAY_MS = 20.0  # audio_config.ALIGNMENT_LIMITS['delay_ms']
MEASUREMENT_CEILING_DBFS, IDENTIFY_CEILING_DBFS, MAX_PLAY_MINUTES = -12, -20, 240

SLOPES = {'LR2': ('LinkwitzRiley', 2), 'LR4': ('LinkwitzRiley', 4), 'LR8': ('LinkwitzRiley', 8),
          'BW2': ('Butterworth', 2), 'BW4': ('Butterworth', 4)}  # 6 dB/oct per order

DEFAULT_SAMPLE_RATE_HZ = 48000
SAMPLE_RATE_RANGE_HZ = (8000, 768000)
GRID_LOW_HZ, GRID_HIGH_HZ, GRID_POINTS = 20.0, 20000.0, 200
JUNCTION_POINTS = 97  # odd: the middle point is the crossover itself, where a null is deepest
SILENCE_DB = -80.0  # a perfect null is minus infinity, which JSON cannot hold

# Generic archetypes, not products. A real data sheet always wins over them.
DRIVER_PRESETS = {
    'bookshelf-6.5': {'name': 'bookshelf-6.5', 'kind': 'woofer', 'fs_hz': 45.0, 'sensitivity_db': 86.0,
                      'f_low_hz': 50.0, 'f_high_hz': 3000.0},
    'garage-pa-10': {'name': 'garage-pa-10', 'kind': 'woofer', 'fs_hz': 55.0, 'sensitivity_db': 95.0,
                     'f_low_hz': 60.0, 'f_high_hz': 2500.0},
    'dome-tweeter-1in': {'name': 'dome-tweeter-1in', 'kind': 'tweeter', 'fs_hz': 900.0, 'sensitivity_db': 90.0,
                         'f_low_hz': 1800.0, 'f_high_hz': 20000.0},
    'compression-driver-1in': {'name': 'compression-driver-1in', 'kind': 'tweeter', 'fs_hz': 500.0,
                               'sensitivity_db': 107.0, 'f_low_hz': 1200.0, 'f_high_hz': 18000.0},
    'sealed-sub-12': {'name': 'sealed-sub-12', 'kind': 'sub', 'fs_hz': 28.0, 'sensitivity_db': 87.0,
                      'f_low_hz': 28.0, 'f_high_hz': 150.0, 'enclosure': 'sealed'},
    'ported-sub-15': {'name': 'ported-sub-15', 'kind': 'sub', 'fs_hz': 32.0, 'sensitivity_db': 95.0,
                      'f_low_hz': 35.0, 'f_high_hz': 120.0, 'enclosure': 'ported', 'port_tuning_hz': 35.0},
}
ROLE_KIND = {'main': 'woofer', 'tweeter': 'tweeter', 'sub': 'sub'}
ROLE_DEFAULT = {'main': 'bookshelf-6.5', 'tweeter': 'dome-tweeter-1in', 'sub': 'sealed-sub-12'}
DRIVER_LIMITS = {'fs_hz': (5.0, 20000.0), 'sensitivity_db': (50.0, 130.0), 'f_low_hz': (5.0, 20000.0),
                 'f_high_hz': (20.0, 100000.0), 'port_tuning_hz': (10.0, 120.0)}
MAX_NAME = 64


# ---- input ---------------------------------------------------------------------------------------
def _is_number(value):
    """A finite int or float; a bool is not a number, and an int too large for a float is not finite."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _number(value, label, low=None, high=None):
    """``value`` as a finite float above zero, or inside low..high when these are given."""
    if not _is_number(value):
        raise ValueError(f'{label} must be a finite number')
    if low is None:
        if value <= 0:
            raise ValueError(f'{label} must be greater than 0')
    elif not low <= value <= high:
        raise ValueError(f'{label} must be from {low:g} to {high:g}')
    return float(value)


def _choice(value, label, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f'{label} must be one of: ' + ', '.join(choices))
    return value


def resolve_driver(driver, role):
    """The complete specs for ``role`` ('main', 'tweeter' or 'sub').

    ``driver`` is None (the default archetype), the name of a preset, or a dict of specs. A missing value of a
    dict comes from the default archetype and is listed under ``assumed``; a missing ``fs_hz`` stays None,
    because a guessed resonance must never set a protection limit. An unknown key is an error: a misspelled
    ``fs_hz`` would otherwise silently lower the tweeter protection.
    """
    _choice(role, 'driver role', tuple(ROLE_KIND))
    kind = ROLE_KIND[role]
    if driver is None or isinstance(driver, str):
        name = ROLE_DEFAULT[role] if driver is None else _choice(driver, f'{role} driver preset', tuple(DRIVER_PRESETS))
        if DRIVER_PRESETS[name]['kind'] != kind:
            raise ValueError(f"{role} driver must be a {kind}; preset {name} is a {DRIVER_PRESETS[name]['kind']}")
        return {**DRIVER_PRESETS[name], 'assumed': []}
    if not isinstance(driver, dict):
        raise ValueError(f'{role} driver must be a preset name, a dict of specs or None')
    allowed = {'name', 'kind', 'fs_hz', 'sensitivity_db', 'f_low_hz', 'f_high_hz', 'assumed'}
    if role == 'sub':
        allowed |= {'enclosure', 'port_tuning_hz'}
    if any(not isinstance(key, str) or key not in allowed for key in driver):
        raise ValueError(f'{role} driver has an unknown key; allowed: ' + ', '.join(sorted(allowed - {'assumed'})))
    if driver.get('kind', kind) != kind:
        raise ValueError(f'{role} driver must have kind {kind}')
    name = driver.get('name', 'custom-' + role)
    if not isinstance(name, str) or not name.strip() or len(name) > MAX_NAME or not name.isprintable():
        raise ValueError(f'{role} driver name must be 1 to {MAX_NAME} printable characters')
    default = DRIVER_PRESETS[ROLE_DEFAULT[role]]
    specs, assumed = {'name': name, 'kind': kind}, []
    for key in ('fs_hz', 'sensitivity_db', 'f_low_hz', 'f_high_hz'):
        if driver.get(key) is not None:
            specs[key] = _number(driver[key], f'{role} driver {key}', *DRIVER_LIMITS[key])
        else:
            specs[key] = None if key == 'fs_hz' else default[key]
            assumed.append(key)
    if specs['f_low_hz'] >= specs['f_high_hz']:
        raise ValueError(f'{role} driver f_low_hz must be below f_high_hz')
    if role == 'sub':
        specs['enclosure'] = _choice(driver.get('enclosure'), 'sub driver enclosure', ('sealed', 'ported'))
        tuning = driver.get('port_tuning_hz')
        if specs['enclosure'] == 'ported':
            specs['port_tuning_hz'] = _number(tuning, 'sub driver port_tuning_hz (needed for a ported sub)',
                                              *DRIVER_LIMITS['port_tuning_hz'])
        elif tuning is not None:
            raise ValueError('sub driver port_tuning_hz is only for a ported enclosure')
    specs['assumed'] = assumed
    return specs


# ---- transfer functions --------------------------------------------------------------------------
def _butterworth(order, s, highpass):
    value = complex(1.0)
    numerator = s if highpass else 1.0
    if order % 2:
        value *= numerator / (s + 1)
    for index in range(order // 2):
        damping = 2 * math.sin(math.pi * (2 * index + 1) / (2 * order))
        value *= numerator * (numerator / (s * s + damping * s + 1))
    return value


def filter_response(slope, kind, corner_hz, freq_hz):
    """The complex response of one 'highpass' or 'lowpass' at ``freq_hz``, with s = j*f/fc."""
    family, order = SLOPES[_choice(slope, 'slope', tuple(SLOPES))]
    highpass = _choice(kind, 'filter kind', ('highpass', 'lowpass')) == 'highpass'
    s = 1j * _number(freq_hz, 'freq_hz') / _number(corner_hz, 'corner_hz')
    if family == 'LinkwitzRiley':  # two equal Butterworth filters of half the order, one after the other
        return _butterworth(order // 2, s, highpass) ** 2
    return _butterworth(order, s, highpass)


def _db(value):
    size = abs(value)
    return max(SILENCE_DB, 20 * math.log10(size)) if size > 0 else SILENCE_DB


def _round(value, digits=2):
    return round(value, digits) + 0.0  # + 0.0 turns -0.0 into 0.0


def _log_grid(low, high, points):
    return [low * (high / low) ** (index / (points - 1)) for index in range(points)]


def _band_responses(stages, freq):
    """Complex response of every band: the product of its (slope, kind, corner) stages."""
    result = {}
    for band, filters in stages.items():
        result[band] = complex(1.0)
        for slope, kind, corner in filters:
            result[band] *= filter_response(slope, kind, corner, freq)
    return result


def _sum(stages, freq, inverted):
    return sum(-value if band in inverted else value for band, value in _band_responses(stages, freq).items())


def _evaluate_sum(stages, corner, inverted):
    """Shape of the summed magnitude from one octave below ``corner`` to one above; 0 dB is a band alone."""
    levels = [_db(_sum(stages, freq, inverted)) for freq in _log_grid(corner / 2, corner * 2, JUNCTION_POINTS)]
    return {'summed_ripple_db': _round(max(levels) - min(levels)),
            'max_phase_dip_db': _round(max(0.0, -min(levels))),
            'max_peak_db': _round(max(0.0, max(levels))),
            'sum_at_crossover_db': _round(_db(_sum(stages, corner, inverted)))}


def _junction(stages, corner, band, inverted):
    """Compare both polarities of ``band``; ``inverted`` holds the bands already decided."""
    others = set(inverted) - {band}
    result = {'normal': _evaluate_sum(stages, corner, others),
              'inverted': _evaluate_sum(stages, corner, others | {band})}
    # The smaller departure from flat wins, whether up or down; normal polarity wins a tie.
    error = {name: max(value['max_phase_dip_db'], value['max_peak_db']) for name, value in result.items()}
    best = 'inverted' if error['inverted'] < error['normal'] else 'normal'
    return {'frequency_hz': corner, 'polarity_band': band, 'recommended_polarity': best,
            'summed_ripple_db': result[best]['summed_ripple_db'],
            'max_phase_dip_db': result[best]['max_phase_dip_db'], **result}


# ---- crossover advice ----------------------------------------------------------------------------
def _combo(slope, kind, freq):
    family, order = SLOPES[slope]
    return {'type': 'BiquadCombo', 'parameters': {'type': family + kind.capitalize(), 'freq': freq, 'order': order}}


def _gain(gain, inverted):
    return {'type': 'Gain', 'parameters': {'gain': gain, 'inverted': inverted, 'mute': False}}


def _delay(milliseconds):
    return {'type': 'Delay', 'parameters': {'delay': milliseconds, 'unit': 'ms', 'subsample': True}}


def _choose_tweeter(requested, main, tweeter, warnings, enforced):
    """(floor, corner). The corner is never below the floor, whatever is asked."""
    fs = tweeter['fs_hz']
    # Without a resonance the start of the usable range takes its place: less data must never mean less protection.
    floor = max(TWEETER_HPF_FLOOR_HZ, tweeter['f_low_hz'] if fs is None else TWEETER_FS_FACTOR * fs)
    if fs is None:
        warnings.append(f'The tweeter resonance (fs_hz) is not known, so the floor is {floor:g} Hz: the higher of the '
                        f'{TWEETER_HPF_FLOOR_HZ:g} Hz policy floor and the start of the usable range (f_low_hz). '
                        'Look it up: the high-pass must be at least twice that frequency.')
    if floor > TWEETER_HPF_MAX_HZ:
        raise ValueError(f'the tweeter needs a high-pass of {floor:g} Hz, above the {TWEETER_HPF_MAX_HZ:g} Hz limit')
    low, high = max(floor, tweeter['f_low_hz']), min(main['f_high_hz'], tweeter['f_high_hz'], TWEETER_HPF_MAX_HZ)
    if low > high:
        raise ValueError(f'impossible overlap: the tweeter can start at {low:g} Hz, but the usable range ends at '
                         f'{high:g} Hz')
    if requested is None:
        return floor, min(high, max(low, float(round(math.sqrt(low * high), -1))))
    if requested > min(TWEETER_HPF_MAX_HZ, tweeter['f_high_hz']):
        raise ValueError(f"requested_tweeter_hz must be at most {min(TWEETER_HPF_MAX_HZ, tweeter['f_high_hz']):g}")
    corner = requested
    if corner < floor:
        corner = floor
        message = (f'Tweeter high-pass raised from the requested {requested:g} Hz to the protection floor of '
                   f'{floor:g} Hz.')
        enforced.append(message)
        warnings.append(message)
    if corner < tweeter['f_low_hz']:
        warnings.append(f"The tweeter crossover of {corner:g} Hz is below the tweeter's usable range, which starts at "
                        f"{tweeter['f_low_hz']:g} Hz.")
    if corner > main['f_high_hz']:
        warnings.append(f"The tweeter crossover of {corner:g} Hz is above the woofer's usable range, which ends at "
                        f"{main['f_high_hz']:g} Hz: expect a gap or narrow dispersion.")
    return floor, corner


def _choose_main_sub(requested, main, sub, warnings):
    low = max(main['f_low_hz'], sub['f_low_hz'], sub.get('port_tuning_hz', 0.0))
    high = min(main['f_high_hz'], sub['f_high_hz'])
    if low > high:
        raise ValueError(f'impossible overlap: main and sub cannot meet; the main or sub starts at {low:g} Hz and the '
                         f'usable range ends at {high:g} Hz')
    corner = min(high, max(low, DEFAULT_MAIN_SUB_HZ if requested is None else requested))
    if requested is not None and corner != requested:
        warnings.append(f'Main/sub crossover moved from the requested {requested:g} Hz to {corner:g} Hz, the nearest '
                        f'value both drivers can play ({low:g} to {high:g} Hz).')
    return corner


def _polarity_note(name, slope, junction):
    normal, inverted = (junction[key] for key in ('normal', 'inverted'))
    return (f"{name} at {junction['frequency_hz']:g} Hz with {slope}: ripple is {normal['summed_ripple_db']:g} dB with "
            f"normal and {inverted['summed_ripple_db']:g} dB with inverted {junction['polarity_band']} polarity; "
            f"{junction['recommended_polarity']} is recommended.")


def advise_crossover(topology, *, main_driver=None, tweeter_driver=None, sub_driver=None,
                     requested_main_sub_hz=None, requested_tweeter_hz=None, slope='LR4',
                     sample_rate_hz=DEFAULT_SAMPLE_RATE_HZ):
    """Crossovers, cut-only trims, polarity and CamillaDSP filters for one topology.

    Invalid input raises ValueError. A tweeter corner that is only too low is raised to the floor instead and
    recorded in ``safety_enforced`` and ``warnings``. Returns a JSON-ready dict; nothing is applied.
    """
    _choice(topology, 'topology', TOPOLOGIES)
    _choice(slope, 'slope', tuple(SLOPES))
    rate = _number(sample_rate_hz, 'sample_rate_hz', *SAMPLE_RATE_RANGE_HZ)
    if rate != int(rate):
        raise ValueError('sample_rate_hz must be a whole number')
    biamp, has_sub = topology in BIAMP_TOPOLOGIES, topology in SUB_TOPOLOGIES
    for present, label, *values in ((biamp, 'tweeter', tweeter_driver, requested_tweeter_hz),
                                    (has_sub, 'sub', sub_driver, requested_main_sub_hz)):
        if not present and any(value is not None for value in values):
            raise ValueError(f'topology {topology} has no separate {label} output; leave out the {label} arguments')
    requests = {}
    for label, value in (('requested_tweeter_hz', requested_tweeter_hz),
                         ('requested_main_sub_hz', requested_main_sub_hz)):
        requests[label] = None if value is None else _number(value, label)
        if value is not None and value >= rate / 2:
            raise ValueError(f'{label} must be below half the sample rate ({rate / 2:g} Hz)')

    drivers = {'main': resolve_driver(main_driver, 'main')}
    if biamp:
        drivers['tweeter'] = resolve_driver(tweeter_driver, 'tweeter')
    if has_sub:
        drivers['sub'] = resolve_driver(sub_driver, 'sub')
    warnings, enforced, notes, crossovers = [], [], [], {}
    for band, driver in drivers.items():
        guessed = [key for key in driver['assumed'] if key != 'fs_hz']
        if guessed:
            warnings.append(f'No {", ".join(guessed)} given for the {band} driver: values of the generic '
                            f'{ROLE_DEFAULT[band]} archetype are used. Check the data sheet.')

    # Stages per band, as (filter name, slope, kind, corner). The tweeter high-pass comes first in its band.
    stages = {band: [] for band in CHANNELS[topology]}
    floor, subsonic = TWEETER_HPF_FLOOR_HZ, None
    if has_sub:
        corner = crossovers['main_sub_hz'] = _choose_main_sub(requests['requested_main_sub_hz'], drivers['main'],
                                                              drivers['sub'], warnings)
        stages['main'].append(('main_highpass', slope, 'highpass', corner))
        if drivers['sub']['enclosure'] == 'ported':
            tuning = drivers['sub']['port_tuning_hz']
            subsonic = math.floor(SUBSONIC_FACTOR * tuning * 10) / 10
            stages['sub'].append(('sub_subsonic', f'BW{SUBSONIC_ORDER}', 'highpass', subsonic))
            notes.append(f'A subsonic high-pass at {subsonic:g} Hz (BW{SUBSONIC_ORDER}) protects the ported sub: below '
                         f'the port tuning of {tuning:g} Hz the air no longer loads the cone, and it moves too far.')
        else:
            notes.append('No subsonic filter for the sealed sub: the air in the box limits the cone. A gentle '
                         'high-pass near 20 Hz is optional if the sub is played close to its limit.')
        stages['sub'].append(('sub_lowpass', slope, 'lowpass', corner))
    if biamp:
        floor, corner = _choose_tweeter(requests['requested_tweeter_hz'], drivers['main'], drivers['tweeter'],
                                        warnings, enforced)
        crossovers['tweeter_hz'] = corner
        if has_sub and corner < 2 * crossovers['main_sub_hz']:
            raise ValueError(f"impossible overlap: the woofer band from {crossovers['main_sub_hz']:g} to {corner:g} Hz "
                             'is less than one octave')
        stages['tweeter'].append(('tweeter_highpass', slope, 'highpass', corner))
        stages['main'].append(('main_lowpass', slope, 'lowpass', corner))
        limit = 'the start of its usable range' if drivers['tweeter']['fs_hz'] is None else 'twice the tweeter resonance'
        notes.append(f'The tweeter high-pass may not go below {floor:g} Hz: the higher of the '
                     f'{TWEETER_HPF_FLOOR_HZ:g} Hz policy floor and {limit}.')
        if 6 * SLOPES[slope][1] < 24:
            warnings.append(f'{slope} is only {6 * SLOPES[slope][1]} dB/octave, the least allowed for a tweeter. LR4 '
                            '(24 dB/octave) keeps much more bass away from it.')
    for name, value in crossovers.items():
        if value >= rate / 2:
            raise ValueError(f'the crossover {name} of {value:g} Hz must be below half the sample rate ({rate / 2:g} Hz)')

    # Cut only: the least sensitive driver stays at 0 dB, the others come down to it.
    quietest = min(driver['sensitivity_db'] for driver in drivers.values())
    trims = {band: min(0.0, _round(quietest - drivers[band]['sensitivity_db'], 1)) for band in stages}
    for band, trim in trims.items():
        if trim < TRIM_FLOOR_DB:
            warnings.append(f'The {band} trim of {trim:g} dB is below the {TRIM_FLOOR_DB:g} dB a stored configuration '
                            'accepts. Lower the amplifier gain of that band instead.')
    if len(trims) > 1:
        notes.append('Trims only cut: louder drivers come down to the least sensitive one. They assume equal '
                     'amplifier gain on every band; correct them with a measurement.')

    plain = {band: [stage[1:] for stage in band_stages] for band, band_stages in stages.items()}
    junctions, inverted = {}, set()
    for key, name, band in (('tweeter_hz', 'main_tweeter', 'tweeter'), ('main_sub_hz', 'main_sub', 'sub')):
        if key not in crossovers:
            continue
        junction = junctions[name] = _junction(plain, crossovers[key], band, inverted)
        if junction['recommended_polarity'] == 'inverted':
            inverted.add(band)
        notes.append(_polarity_note(name, slope, junction))
        if junction['summed_ripple_db'] > 1.0:
            cause = (f'{slope} filters add up to a bump at the crossover; LR4 sums flat.' if slope.startswith('BW') else
                     'The phase of the subsonic filter causes it; a higher main/sub crossover helps.')
            warnings.append(f"The {name} sum is not flat even with the better polarity: "
                            f"{junction['summed_ripple_db']:g} dB of ripple. {cause}")
    if not junctions:
        notes.append('Topology 2.0 has no active crossover: the passive speaker does the splitting.')
    else:
        notes.append('The sums assume ideal drivers at equal distance. Real drivers add their own phase: check the '
                     'polarity with a measurement at the listening position.')
    notes.append('Keep the protection limiter as the last filter of every output. This plan is a preview; nothing '
                 'has been applied.')

    filters, bands = {}, {}
    for band, band_stages in stages.items():
        bands[band] = []
        for name, stage_slope, kind, corner in band_stages:
            filters[name] = _combo(stage_slope, kind, corner)
            bands[band].append(name)
        filters[band + '_trim'] = _gain(trims[band], band in inverted)
        bands[band].append(band + '_trim')

    grid = _log_grid(GRID_LOW_HZ, GRID_HIGH_HZ, GRID_POINTS)
    points = [_band_responses(plain, freq) for freq in grid]
    response = {'freq_hz': [_round(freq) for freq in grid],
                'bands_db': {band: [_round(_db(point[band])) for point in points] for band in stages},
                'sum_db': [_round(_db(_sum(plain, freq, inverted))) for freq in grid]}
    return {
        'topology': topology, 'slope': slope, 'sample_rate_hz': int(rate), 'drivers': drivers,
        'channels': {band: list(names) for band, names in CHANNELS[topology].items()},
        'crossovers': crossovers, 'subsonic_hpf_hz': subsonic, 'trims_db': trims, 'junctions': junctions,
        'camilladsp_filters': filters, 'bands': bands,
        'safety_checks': {'tweeter_hpf_floor_hz': floor, 'tweeter_hpf_hz': crossovers.get('tweeter_hz'),
                          'cut_only_trims': True, 'limiter_required': True,
                          'measurement_ceiling_dbfs': MEASUREMENT_CEILING_DBFS,
                          'identify_ceiling_dbfs': IDENTIFY_CEILING_DBFS, 'max_play_minutes': MAX_PLAY_MINUTES},
        'safety_enforced': enforced, 'warnings': warnings, 'notes': notes, 'response': response}


# ---- subwoofer alignment -------------------------------------------------------------------------
def _wrap(degrees):
    """The same angle in (-180, 180]."""
    wrapped = math.fmod(degrees, 360.0)
    if wrapped > 180:
        wrapped -= 360
    elif wrapped <= -180:
        wrapped += 360
    return wrapped


def _summation_loss_db(error_deg):
    """Level of two equal sources ``error_deg`` apart, relative to a perfect sum: 0 or negative."""
    return _round(min(0.0, _db(math.cos(math.radians(error_deg) / 2))))


def advise_subwoofer_alignment(main_distance_m, sub_distance_m, crossover_hz, *, speed_of_sound_mps=343.0,
                               measured_phase_diff_deg=None):
    """Delay and polarity that make main and sub arrive in phase at ``crossover_hz``.

    Phase angles are sub relative to main: positive means that the sub leads. ``measured_phase_diff_deg`` is the
    phase difference that is left when flight time is taken out (drivers, enclosures, filters, electronics).

    The closer source gets the flight-time delay. What is left of the phase error is at most 90 degrees after
    choosing the polarity, and the source that still leads gets a small fine delay for it. No delay is negative.
    """
    main_m = _number(main_distance_m, 'main_distance_m')
    sub_m = _number(sub_distance_m, 'sub_distance_m')
    if max(main_m, sub_m) > 100:
        raise ValueError('main_distance_m and sub_distance_m must be at most 100 m')
    crossover = _number(crossover_hz, 'crossover_hz', 20, 500)
    speed = _number(speed_of_sound_mps, 'speed_of_sound_mps', 300, 400)
    measured = 0.0
    if measured_phase_diff_deg is not None:
        if not _is_number(measured_phase_diff_deg):
            raise ValueError('measured_phase_diff_deg must be a finite number')
        measured = float(measured_phase_diff_deg)

    main_ms, sub_ms = main_m / speed * 1000, sub_m / speed * 1000
    degrees_per_ms = 0.36 * crossover
    path_deg = (main_ms - sub_ms) * degrees_per_ms  # a closer sub arrives early, so it leads
    before = _wrap(path_deg + _wrap(measured))

    base = round(abs(main_ms - sub_ms), 4)
    source = 'none' if base == 0 else 'sub' if sub_m < main_m else 'main'
    delays = {'main': 0.0, 'sub': 0.0}
    if source != 'none':
        delays[source] = base
    after_flight = _wrap(measured)
    polarity = 'inverted' if abs(after_flight) > 90 else 'normal'
    residual = _wrap(after_flight - 180) if polarity == 'inverted' else after_flight
    fine = round(abs(residual) / degrees_per_ms, 4)
    fine_source = 'none' if fine == 0 else 'sub' if residual > 0 else 'main'
    if fine_source != 'none':
        delays[fine_source] = round(delays[fine_source] + fine, 4)
    after = _wrap(path_deg + _wrap(measured) + (delays['main'] - delays['sub']) * degrees_per_ms
                  - (180 if polarity == 'inverted' else 0))

    filters = {f'{name}_delay': _delay(value) for name, value in delays.items() if value > 0}
    if polarity == 'inverted':
        filters['sub_polarity'] = _gain(0.0, True)
    wavelength = speed / crossover
    explanation = [
        f'Sound needs {main_ms:.2f} ms from the main speaker and {sub_ms:.2f} ms from the sub.',
        'Both arrive together, so no flight-time delay is needed.' if source == 'none' else
        f'The {source} is closer and gets {base:g} ms of delay, so that both arrive together. A delay is never '
        'negative: the farther source cannot be sent earlier.',
        f'The wavelength at {crossover:g} Hz is {wavelength:.2f} m, so the path difference of '
        f'{abs(main_m - sub_m):.2f} m is {abs(path_deg):.1f} degrees of phase.']
    if measured_phase_diff_deg is None:
        explanation.append('No measured phase was given: normal polarity is correct only if both sources have the same '
                           'phase at the crossover. Measure it to be sure.')
    else:
        explanation.append(f'The measured difference of {_wrap(measured):.1f} degrees remains after the flight-time '
                           f'delay; {polarity} sub polarity leaves {abs(residual):.1f} degrees.')
        if fine_source != 'none':
            explanation.append(f'The {fine_source} still leads, so it gets {fine:g} ms more delay.')
    explanation.append('This polarity comes on top of the one the crossover needs: with an LR2 crossover that already '
                       'inverts the sub, two inversions cancel out, unless the phase was measured with it active.')
    if max(delays.values()) > MAX_STORED_DELAY_MS:
        explanation.append(f'A stored configuration accepts at most {MAX_STORED_DELAY_MS:g} ms of delay; this needs more. '
                           'Check the distances or move a speaker.')
    return {
        'main_distance_m': main_m, 'sub_distance_m': sub_m, 'crossover_hz': crossover, 'speed_of_sound_mps': speed,
        'main_time_of_flight_ms': _round(main_ms, 4), 'sub_time_of_flight_ms': _round(sub_ms, 4),
        'delay_source': source, 'delay_ms': base, 'fine_delay_source': fine_source, 'fine_delay_trim_ms': fine,
        'total_delay_ms': delays, 'wavelength_m': _round(wavelength, 4),
        'path_phase_shift_deg': _round(path_deg), 'measured_phase_diff_deg': measured_phase_diff_deg,
        'phase_error_before_deg': _round(before), 'phase_error_after_deg': _round(after),
        'summation_loss_before_db': _summation_loss_db(before), 'summation_loss_after_db': _summation_loss_db(after),
        'recommended_polarity': polarity, 'camilladsp_filters': filters, 'explanation': explanation}


# ---- audit ---------------------------------------------------------------------------------------
MAX_DEPTH, MAX_VIOLATIONS = 32, 100
GAIN_KEYS = frozenset({'gain', 'gains', 'gain_db', 'trim_db', 'trims_db'})
DELAY_KEYS = frozenset({'delay', 'delay_ms', 'fine_delay_trim_ms', 'total_delay_ms'})
# The only filters the audit can show to be cut-only, with their subtypes. Everything else is a violation.
AUDITABLE_FILTERS = {
    'Gain': None, 'Delay': None,
    'Biquad': ('Highpass', 'Lowpass', 'HighpassFO', 'LowpassFO', 'Peaking'),
    'BiquadCombo': tuple(family + kind for family in ('LinkwitzRiley', 'Butterworth') for kind in ('Highpass', 'Lowpass'))}
MAX_PASS_Q = 1.5  # the steepest section of BW4 and LR8 has a Q of 1.3066; a higher Q is a resonant boost
SUBSONIC_TOLERANCE, MIN_SUBSONIC_ORDER = 0.95, 2  # as in multisub_optimizer


def _leaves(value, path, depth=0):
    """Every (path, value) below ``value`` that is not a container."""
    if depth > MAX_DEPTH:
        raise ValueError('nested too deeply')
    if isinstance(value, (dict, list, tuple)):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for key, item in items:
            yield from _leaves(item, f'{path}.{str(key)[:40]}', depth + 1)
    else:
        yield path, value


def _dicts(value, path='plan', depth=0):
    """Every (path, dict) in ``value``, itself included."""
    if depth > MAX_DEPTH:
        raise ValueError('nested too deeply')
    if isinstance(value, dict):
        yield path, value
    if isinstance(value, (dict, list, tuple)):
        items = value.items() if isinstance(value, dict) else enumerate(value)
        for key, item in items:
            yield from _dicts(item, f'{path}.{str(key)[:40]}', depth + 1)


def _section(plan, key, violations, required=True):
    value = plan.get(key)
    if isinstance(value, dict):
        return value
    if value is not None or required:
        violations.append(f'{key} must be a dict')
    return {}


def _highpass_order(entry):
    """(corner, order) of a filter that is a high-pass, with None for what cannot be read; else None."""
    parameters = entry.get('parameters') if isinstance(entry, dict) else None
    if not isinstance(parameters, dict) or not isinstance(parameters.get('type'), str) \
            or 'highpass' not in parameters['type'].lower():
        return None
    kind, order = parameters['type'], parameters.get('order')
    if entry.get('type') == 'Biquad':
        order = {'Highpass': 2, 'HighpassFO': 1}.get(kind)
    elif entry.get('type') != 'BiquadCombo' or kind not in ('LinkwitzRileyHighpass', 'ButterworthHighpass') \
            or type(order) is not int or order < 1 or (kind.startswith('Linkwitz') and order % 2):
        order = None
    freq = parameters.get('freq')
    return (freq if _is_number(freq) else None), order


def _tweeter_floor(plan, drivers, violations, warnings):
    tweeter = drivers.get('tweeter')
    known = [source[key] for source, key in ((plan, 'tweeter_fs_hz'), (tweeter, 'fs_hz'))
             if isinstance(source, dict) and source.get(key) is not None]
    floor = TWEETER_HPF_FLOOR_HZ
    for fs in known:
        if _is_number(fs) and fs > 0:
            floor = max(floor, TWEETER_FS_FACTOR * fs)
        else:
            violations.append('the tweeter fs_hz must be a finite number above 0')
    if not known:
        warnings.append(f'The tweeter fs_hz is not known: only the {TWEETER_HPF_FLOOR_HZ:g} Hz policy floor was checked.')
    return floor


def _check_tweeter(filters, bands, crossovers, checks, floor, violations):
    """A bi-amp plan must state a safe corner and hold a real high-pass filter in the tweeter band."""
    for label, value in (('crossovers.tweeter_hz', crossovers.get('tweeter_hz')),
                         ('safety_checks.tweeter_hpf_hz', checks.get('tweeter_hpf_hz'))):
        if _is_number(value) and value < floor:
            violations.append(f'{label} of {value:g} Hz is below the tweeter protection floor of {floor:g} Hz')
        elif value is not None and not _is_number(value):
            violations.append(f'{label} must be a finite number')
    names = bands.get('tweeter')
    found = False
    for name in names if isinstance(names, (list, tuple)) else ():
        corner_order = _highpass_order(filters.get(name)) if isinstance(name, str) else None
        if corner_order is None:
            continue
        found, (corner, order) = True, corner_order
        if corner is None or corner < floor:
            violations.append(f'filter {name[:40]}: the tweeter high-pass is not at or above {floor:g} Hz')
        if order is None or 6 * order < MIN_TWEETER_SLOPE_DB:
            violations.append(f'filter {name[:40]}: the tweeter high-pass is not a known type of at least '
                              f'{MIN_TWEETER_SLOPE_DB} dB/octave')
    if not found:
        violations.append('the tweeter band has no high-pass filter: list it in bands.tweeter and camilladsp_filters')


def _check_gains_and_delays(plan, violations):
    for path, item in _dicts(plan):
        for key, value in item.items():
            if key in GAIN_KEYS:
                for place, gain in _leaves(value, f'{path}.{key}'):
                    if not _is_number(gain):
                        violations.append(f'{place} must be a finite number')
                    elif gain > 0:
                        violations.append(f'{place} is a boost; only cuts (0 dB or less) are allowed')
            elif key in DELAY_KEYS:
                for place, delay in _leaves(value, f'{path}.{key}'):
                    if not _is_number(delay) or delay < 0:
                        violations.append(f'{place} must be a finite delay of 0 or more')
        parameters = item.get('parameters')
        if item.get('type') in ('Gain', 'Delay'):
            needed = item['type'].lower()
            if not isinstance(parameters, dict) or needed not in parameters:
                violations.append(f'{path} is a {item["type"]} filter without a {needed}')
            elif needed == 'gain' and parameters.get('scale') not in (None, 'dB'):
                violations.append(f'{path} must give its gain in dB')


def _check_filter_types(plan, violations):
    """Every filter, also of a nested section such as an alignment, is of a kind that the audit understands."""
    for path, item in _dicts(plan):
        filters = item.get('camilladsp_filters')
        for name, entry in filters.items() if isinstance(filters, dict) else ():
            if not isinstance(entry, dict):
                continue  # _check_filters reports the ones of the plan itself
            where, kind = f'{path}.camilladsp_filters.{str(name)[:40]}', entry.get('type')
            if not isinstance(kind, str) or kind not in AUDITABLE_FILTERS:
                violations.append(f'{where}: filter type {str(kind)[:40]} cannot be verified as cut-only; allowed: '
                                  + ', '.join(AUDITABLE_FILTERS))
                continue
            subtypes, parameters = AUDITABLE_FILTERS[kind], entry.get('parameters')
            if subtypes is None or not isinstance(parameters, dict):
                continue  # gains, delays and missing parameters are checked elsewhere
            subtype, q = parameters.get('type'), parameters.get('q')
            if not isinstance(subtype, str) or subtype not in subtypes:
                violations.append(f'{where}: {kind} type {str(subtype)[:40]} cannot be verified as cut-only; allowed: '
                                  + ', '.join(subtypes))
            elif kind == 'Biquad' and subtype in ('Highpass', 'Lowpass'):
                if not _is_number(q) or not 0 < q <= MAX_PASS_Q:
                    violations.append(f'{where}.parameters.q must be above 0 and at most {MAX_PASS_Q:g}: a higher Q '
                                      'boosts at the corner')
            elif subtype == 'Peaking':
                if 'gain' not in parameters:
                    violations.append(f'{where} is a Peaking filter without a gain')
                if any(key in parameters and not (_is_number(parameters[key]) and parameters[key] > 0)
                       for key in ('q', 'bandwidth')):
                    violations.append(f'{where}: the q or bandwidth of a Peaking filter must be above 0')


def _check_ported_sub(sub, filters, bands, violations, warnings):
    """A ported sub needs one real high-pass that is steep enough and high enough for its port."""
    tuning = sub.get('port_tuning_hz')
    if tuning is not None and not (_is_number(tuning) and tuning > 0):
        violations.append('drivers.sub.port_tuning_hz must be a finite number above 0')
        tuning = None
    # Without a tuning, only what even the lowest tuning would need can be asked for.
    floor = SUBSONIC_TOLERANCE * SUBSONIC_FACTOR * (tuning or DRIVER_LIMITS['port_tuning_hz'][0])
    names = bands.get('sub')
    found = [corner_order for corner_order in (_highpass_order(filters.get(name)) for name in (
        names if isinstance(names, (list, tuple)) else ()) if isinstance(name, str)) if corner_order]
    if not found:
        violations.append('the ported sub has no subsonic high-pass: below its port tuning the cone is not protected')
    elif not any(corner is not None and corner >= floor and order is not None and order >= MIN_SUBSONIC_ORDER
                 for corner, order in found):
        violations.append(f'the ported sub has no subsonic high-pass of order {MIN_SUBSONIC_ORDER} or more at or above '
                          f'{floor:.1f} Hz')
    if tuning is None:
        warnings.append('The port tuning of the ported sub is not known: its subsonic high-pass was only checked '
                        f'against {floor:.1f} Hz.')


def _check_filters(filters, bands, nyquist, violations):
    for path, item in _dicts(filters, 'camilladsp_filters'):
        if 'freq' in item and not (_is_number(item['freq']) and 0 < item['freq'] < nyquist):
            violations.append(f'{path}.freq must be above 0 and below {nyquist:g} Hz')
        corner_order = _highpass_order(item)
        if corner_order and 'tweeter' in path.lower() and corner_order[0] is not None \
                and corner_order[0] < TWEETER_HPF_FLOOR_HZ:
            violations.append(f'{path}: a tweeter high-pass below {TWEETER_HPF_FLOOR_HZ:g} Hz')
    for name, entry in filters.items():
        if not isinstance(entry, dict) or not isinstance(entry.get('type'), str) \
                or not isinstance(entry.get('parameters'), dict):
            violations.append(f'camilladsp_filters.{str(name)[:40]} must have a type and parameters')
    for band, names in bands.items():
        if not isinstance(names, (list, tuple)) or any(not isinstance(name, str) or name not in filters
                                                       for name in names):
            violations.append(f'bands.{str(band)[:40]} must be a list of names from camilladsp_filters')


def _check_limits(checks, violations):
    for key in ('cut_only_trims', 'limiter_required'):
        if key in checks and checks[key] is not True:
            violations.append(f'safety_checks.{key} must be true')
    for key, limit in (('measurement_ceiling_dbfs', MEASUREMENT_CEILING_DBFS),
                       ('identify_ceiling_dbfs', IDENTIFY_CEILING_DBFS), ('max_play_minutes', MAX_PLAY_MINUTES)):
        if key in checks and not (_is_number(checks[key]) and checks[key] <= limit):
            violations.append(f'safety_checks.{key} must be at most {limit}')
    floor = checks.get('tweeter_hpf_floor_hz', TWEETER_HPF_FLOOR_HZ)
    if not _is_number(floor) or floor < TWEETER_HPF_FLOOR_HZ:
        violations.append(f'safety_checks.tweeter_hpf_floor_hz must be at least {TWEETER_HPF_FLOOR_HZ:g}')


def _audit(plan, violations, warnings):
    topology, slope = plan.get('topology'), plan.get('slope')
    if not isinstance(topology, str) or topology not in TOPOLOGIES:
        violations.append('topology must be one of: ' + ', '.join(TOPOLOGIES))
        topology = None
    if not isinstance(slope, str) or slope not in SLOPES:
        violations.append('slope must be one of: ' + ', '.join(SLOPES))
    rate = plan.get('sample_rate_hz', DEFAULT_SAMPLE_RATE_HZ)
    if not _is_number(rate) or not SAMPLE_RATE_RANGE_HZ[0] <= rate <= SAMPLE_RATE_RANGE_HZ[1]:
        violations.append('sample_rate_hz must be from {} to {}'.format(*SAMPLE_RATE_RANGE_HZ))
        rate = DEFAULT_SAMPLE_RATE_HZ
    nyquist = rate / 2
    biamp, has_sub = topology in BIAMP_TOPOLOGIES, topology in SUB_TOPOLOGIES

    crossovers = _section(plan, 'crossovers', violations)
    filters = _section(plan, 'camilladsp_filters', violations, required=biamp)
    bands = _section(plan, 'bands', violations, required=biamp)
    checks = _section(plan, 'safety_checks', violations, required=False)
    drivers = _section(plan, 'drivers', violations, required=False)
    _section(plan, 'trims_db', violations, required=False)

    for name, value in crossovers.items():
        if not _is_number(value) or not 0 < value < nyquist:
            violations.append(f'crossovers.{str(name)[:40]} must be above 0 and below {nyquist:g} Hz')
    for needed, key in ((biamp, 'tweeter_hz'), (has_sub, 'main_sub_hz')):
        if needed and key not in crossovers:
            violations.append(f'crossovers.{key} is missing for topology {topology}')
    if has_sub and biamp and all(_is_number(crossovers.get(key)) for key in ('main_sub_hz', 'tweeter_hz')) \
            and crossovers['main_sub_hz'] >= crossovers['tweeter_hz']:
        violations.append('crossovers.main_sub_hz must be below crossovers.tweeter_hz')
    if biamp:
        floor = _tweeter_floor(plan, drivers, violations, warnings)
        _check_tweeter(filters, bands, crossovers, checks, floor, violations)
    _check_filters(filters, bands, nyquist, violations)
    _check_filter_types(plan, violations)
    _check_gains_and_delays(plan, violations)
    _check_limits(checks, violations)

    if not checks:
        warnings.append('The plan has no safety_checks: its limiter and level limits were not checked.')
    sub = drivers.get('sub')
    if has_sub and isinstance(sub, dict) and sub.get('enclosure') == 'ported':
        _check_ported_sub(sub, filters, bands, violations, warnings)


def audit_crossover_plan(plan):
    """Check a plan against the fixed limits: ``{'safe': bool, 'violations': [...], 'warnings': [...]}``.

    The plan may come from ``advise_crossover`` or from anywhere else. This never raises: what cannot be read is
    a violation, so a plan is safe only when every check could be made and passed.
    """
    violations, warnings = [], []
    if isinstance(plan, dict):
        try:
            _audit(plan, violations, warnings)
        except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
            violations.append(f'the plan could not be read completely ({type(error).__name__})')
    else:
        violations.append('the plan must be a dict')
    violations = list(dict.fromkeys(violations))
    return {'safe': not violations, 'violations': violations[:MAX_VIOLATIONS], 'warnings': warnings}
