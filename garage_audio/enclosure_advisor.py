"""Design, compare and audit sealed and ported speaker cabinets (stdlib only).

``design_enclosure`` works out one cabinet for one driver, ``compare_enclosures`` ranks 2 to 6 of them for a goal, and
``audit_enclosure_plan`` checks a proposed one from its inputs alone and never raises.

The model is the small-signal circuit of Thiele and Small: a constant voltage drives the motor (Bl, Re), which moves
the cone (Mms, Cms, Rms) against the air in the cabinet and, if it is ported, the mass of the air in the port. A power
of P watts means the voltage that gives P watts in Re. The volume velocity of the port, over the area of the port, is
the air velocity; the velocity of the cone, over the angular frequency, is the excursion. A ported cabinet has leaks
with a Q of 7, a sealed one has none and no filling. Port compression, the rise of Re with heat, the room and baffle
step are left out, so real excursion and air velocity at high power are usually a little lower than stated. A port whose
length is stated tunes the cabinet, so everything is worked out for that tuning and not for a different ``fb_hz``.

A ported cabinet does not hold the cone below its tuning, so every ported design has a subsonic high-pass filter, and
a plan without one always fails.

Read-only: nothing here plays sound, reads a device or applies a setting.
"""
import math

SCHEMA_VERSION = 1
SOUND_SPEED_MPS, AIR_DENSITY = 343.0, 1.204     # dry air at 20 degrees C
AIR_STIFFNESS = AIR_DENSITY * SOUND_SPEED_MPS ** 2

# Limits of the input values.
VB_LITERS, FB_HZ, SUBSONIC_HPF_HZ = (0.5, 3000.0), (10.0, 200.0), (5.0, 200.0)
INPUT_POWER_W, TARGET_QTC = (0.1, 10_000.0), (0.5, 1.2)
PORT_OPENING_MM, PORT_LENGTH_MM, PORT_COUNT = (5.0, 1000.0), (1.0, 5000.0), (1, 8)
CANDIDATES, MAX_NAME = (2, 6), 64

ALIGNMENTS = ('sealed', 'ported')
DEFAULT_ALIGNMENT = 'sealed'
# Both fall by 24 dB per octave; at their frequency the first is 3 dB down and the second 6 dB.
HPF_TYPES = ('butterworth_24', 'linkwitz_riley_24')
GOALS = ('deepest_bass', 'compact', 'max_spl', 'balanced')

# What is assumed when it is not stated.
DEFAULT_QTC, DEFAULT_QMS, DEFAULT_POWER_RATIO = 0.707, 5.0, 0.25
LEAKAGE_Q = 7.0
STANDARD_PORTS_MM = (50.0, 75.0, 100.0, 125.0, 150.0, 200.0)
MAX_DEFAULT_PORTS = 2

# Judgements. A value exactly on a limit is still on the better side.
PORT_VELOCITY_MPS = (17.0, 25.0)            # (warn, fail)
SUBSONIC_FACTOR = 0.8                       # recommended filter over tuning
SUBSONIC_RANGE = (0.75, 0.85)               # good
SUBSONIC_FAIL_FACTOR = 0.65                 # below this the filter is as good as missing
MIN_PORT_LENGTH_MM = 20.0
TUNING_ERROR = (0.05, 0.15)                 # (warn, fail): of a stated port length
MAX_QTC, MAX_RESPONSE_PEAK_DB = 1.0, 3.0
MAX_SENSITIVITY_ERROR_DB = 4.0
TOLERANCE, CLAIM_TOLERANCE = 1e-9, 1e-3

END_CORRECTION = {False: 2 * 0.732, True: 2 * 0.85}     # both ends together, times the radius; by ``flared``
FRAME_RATIO = 1.2                           # outside of a driver over the diameter of its cone area
# Inside width, height and depth. The first that takes the driver and the port is used.
SHAPES = ((1.0, 2.6, 1.6), (1.25, 1.6, 1.0), (1.0, 1.25, 1.6), (1.6, 2.6, 1.0), (1.6, 1.8, 1.0), (1.0, 1.6, 2.6))
BANDS_HZ = (20.0, 25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0)
GRID_HZ, GRID_STEPS, LOWEST_GRID_HZ = (10.0, 500.0), 135, 1.0  # at least this range, in so many steps (24 per octave)
PEAK_FLATNESS, PEAK_STEPS = 0.98, 12        # a peak is found when the points beside it are at least this part of it

CHECKS = ('structure', 'driver', 'response', 'thermal_power', 'cone_excursion', 'subsonic_filter', 'port_velocity',
          'port_length', 'cabinet')
SAFETY_NOTE = ('Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet '
               'values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and '
               'measure the impedance to confirm the tuning.')

DRIVER_PRESETS = {
    'mini_workshop_5in': {
        'description': '5 inch full-range or midwoofer for a small workshop speaker', 'alignment': 'ported',
        'fs_hz': 70.0, 'qts': 0.40, 'qms': 4.5, 'vas_liters': 5.0, 'sd_cm2': 85.0, 'xmax_mm': 4.0, 'pe_watts': 40.0,
        're_ohm': 6.2, 'sensitivity_db_1w1m': 87.5},
    'compact_bookshelf_6in': {
        'description': '6 inch midwoofer for a bookshelf speaker', 'alignment': 'ported',
        'fs_hz': 50.0, 'qts': 0.38, 'qms': 4.5, 'vas_liters': 15.0, 'sd_cm2': 135.0, 'xmax_mm': 5.0, 'pe_watts': 60.0,
        're_ohm': 6.0, 'sensitivity_db_1w1m': 88.0},
    'garage_two_way_8in': {
        'description': '8 inch woofer for a two-way garage speaker', 'alignment': 'ported',
        'fs_hz': 35.0, 'qts': 0.35, 'qms': 4.5, 'vas_liters': 45.0, 'sd_cm2': 215.0, 'xmax_mm': 6.5, 'pe_watts': 100.0,
        're_ohm': 5.8, 'sensitivity_db_1w1m': 88.5},
    'pa_midbass_10in': {
        'description': '10 inch midbass driver for a compact PA', 'alignment': 'ported',
        'fs_hz': 40.0, 'qts': 0.32, 'qms': 6.0, 'vas_liters': 42.0, 'sd_cm2': 350.0, 'xmax_mm': 6.0, 'pe_watts': 200.0,
        're_ohm': 5.5, 'sensitivity_db_1w1m': 91.0},
    'sealed_sub_12in': {
        'description': '12 inch subwoofer for a sealed cabinet', 'alignment': 'sealed',
        'fs_hz': 28.0, 'qts': 0.45, 'qms': 6.0, 'vas_liters': 60.0, 'sd_cm2': 480.0, 'xmax_mm': 14.0, 'pe_watts': 300.0,
        're_ohm': 3.4, 'sensitivity_db_1w1m': 86.0},
    'ported_sub_15in': {
        'description': '15 inch subwoofer for a ported cabinet', 'alignment': 'ported',
        'fs_hz': 22.0, 'qts': 0.35, 'qms': 6.0, 'vas_liters': 200.0, 'sd_cm2': 855.0, 'xmax_mm': 14.0, 'pe_watts': 400.0,
        're_ohm': 3.5, 'sensitivity_db_1w1m': 89.0},
}


class EnclosureAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of an EnclosureAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise EnclosureAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value)


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise EnclosureAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not given; an unknown name is refused."""
    if not isinstance(value, dict):
        raise EnclosureAdvisorError(f'{field}: must be an object')
    for key in value:
        if not isinstance(key, str) or key not in allowed:
            raise EnclosureAdvisorError(f"{field}.{str(key)[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                        'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _tidy(value, digits=4):
    return round(value, digits) + 0.0  # no -0.0


def _round_down(value, digits=2):
    """For a power limit: rounded up, it would be above the limit and fail its own check."""
    return math.floor(value * 10 ** digits * (1 + TOLERANCE)) / 10 ** digits


class _Findings:
    """The checks of one report. A skipped check does not change the verdict."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            if advice not in self.recommendations:
                self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def verdict(self):
        verdict = 'fail' if self.violations else 'warn' if self.warnings else 'pass'
        return {'ok': True, 'safe': verdict != 'fail', 'verdict': verdict}

    def lists(self):
        return {'checks': self.checks, 'violations': self.violations, 'warnings': self.warnings,
                'recommendations': self.recommendations}


def _report(findings, **parts):
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, **findings.verdict(),
            **parts, **findings.lists(), 'safety_note': SAFETY_NOTE}


# ---- driver --------------------------------------------------------------------------------------
_DRIVER_NUMBERS = {
    'fs_hz': ((10.0, 500.0), ' Hz'), 'qts': ((0.1, 1.5),), 'vas_liters': ((0.1, 2000.0), ' liters'),
    'sd_cm2': ((10.0, 3000.0), ' cm2'), 'xmax_mm': ((0.1, 60.0), ' mm'), 'pe_watts': ((1.0, 5000.0), ' W'),
    're_ohm': ((0.5, 64.0), ' ohm'), 'sensitivity_db_1w1m': ((60.0, 115.0), ' dB'),
    'qes': ((0.1, 10.0),), 'qms': ((0.2, 50.0),), 'le_mh': ((0.0, 20.0), ' mH')}
REQUIRED_DRIVER_FIELDS = tuple(_DRIVER_NUMBERS)[:8]
DRIVER_FIELDS = ('name', *_DRIVER_NUMBERS)


def _driver(preset, driver):
    """The checked values of a preset with those of ``driver`` on top."""
    values = {}
    if preset is not None:
        chosen = DRIVER_PRESETS[_choice(preset, 'preset', DRIVER_PRESETS)]
        values = {name: chosen[name] for name in _DRIVER_NUMBERS if name in chosen}
    if driver is not None:
        given = _object(driver, 'driver', DRIVER_FIELDS)
        if preset is not None and {'qts', 'qes', 'qms'} & set(given):
            values.pop('qms', None)     # the Q values of a driver belong together
        values.update(given)
    elif preset is None:
        raise EnclosureAdvisorError('driver: needs a preset, a driver or both')
    missing = [name for name in REQUIRED_DRIVER_FIELDS if name not in values]
    if missing:
        raise EnclosureAdvisorError(f"driver: is missing {', '.join(missing)}")
    checked = {name: _number(values[name], f'driver.{name}', *limits) for name, limits in _DRIVER_NUMBERS.items()
               if name in values}
    if 'name' in values:
        checked = {'name': _name(values['name'], 'driver.name'), **checked}
    qts = checked['qts']
    for name in ('qes', 'qms'):
        if name in checked and checked[name] <= qts:
            raise EnclosureAdvisorError(f'driver.{name}: must be above qts')
    if 'qes' in checked and 'qms' in checked:
        total = checked['qes'] * checked['qms'] / (checked['qes'] + checked['qms'])
        if abs(total / qts - 1) > 0.1:
            raise EnclosureAdvisorError(f'driver.qts: does not match qes and qms, which give {total:.3f}')
    # One that is worked out has the same limits: a qms just above qts would mean a motor without any force.
    for name, value in zip(('qes', 'qms'), _q_values(checked)):
        limits = _DRIVER_NUMBERS[name][0]
        if name not in checked and not limits[0] <= value <= limits[1]:
            raise EnclosureAdvisorError(f'driver.{name}: must be a number from {limits[0]:g} to {limits[1]:g}, but the '
                                        f'other Q values give {value:g}')
    return checked


def _q_values(driver):
    """(qes, qms); one that is not given follows from the others."""
    qts, qes, qms = driver['qts'], driver.get('qes'), driver.get('qms')
    if qes is None:
        qms = qms or DEFAULT_QMS
        qes = qts * qms / (qms - qts)
    elif qms is None:
        qms = qts * qes / (qes - qts)
    return qes, qms


def _name(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_NAME or not value.isprintable():
        raise EnclosureAdvisorError(f'{field}: must be printable text of at most {MAX_NAME} characters')
    return value.strip()


def _motor(driver):
    """The mechanical values in SI units that follow from the Thiele-Small parameters."""
    qes, qms = _q_values(driver)
    area, omega = driver['sd_cm2'] * 1e-4, 2 * math.pi * driver['fs_hz']
    compliance = driver['vas_liters'] * 1e-3 / (AIR_STIFFNESS * area ** 2)
    mass = 1 / (omega ** 2 * compliance)
    efficiency = 4 * math.pi ** 2 / SOUND_SPEED_MPS ** 3 * driver['fs_hz'] ** 3 * driver['vas_liters'] * 1e-3 / qes
    return {'area': area, 'compliance': compliance, 'mass': mass, 'resistance': omega * mass / qms,
            'bl': math.sqrt(omega * mass * driver['re_ohm'] / qes), 're': driver['re_ohm'],
            'inductance': driver.get('le_mh', 0.0) * 1e-3, 'qes': qes, 'qms': qms,
            # Into half space: 1 acoustic watt is 112.1 dB SPL at 1 m.
            'sensitivity': 112.1 + 10 * math.log10(efficiency)}


# ---- the model -----------------------------------------------------------------------------------
def _respond(motor, vb_liters, fb_hz, frequency, inductance=True):
    """(response, peak excursion in m, peak volume velocity of the port in m3/s) for 1 W in Re at one frequency.

    The response is relative to the level far above the bass. ``fb_hz`` is None for a sealed cabinet.
    """
    omega = 2 * math.pi * frequency
    box = 1j * omega * vb_liters * 1e-3 / AIR_STIFFNESS     # acoustic admittance of the air in the cabinet
    port = leak = 0.0
    if fb_hz is not None:
        tuned = 2 * math.pi * fb_hz * vb_liters * 1e-3 / AIR_STIFFNESS
        port, leak = tuned * fb_hz / (1j * frequency), tuned / LEAKAGE_Q
    coil = motor['re'] + (1j * omega * motor['inductance'] if inductance else 0.0)
    load = (motor['resistance'] + 1j * omega * motor['mass'] + 1 / (1j * omega * motor['compliance'])
            + motor['bl'] ** 2 / coil + motor['area'] ** 2 / (box + port + leak))
    velocity = math.sqrt(motor['re']) * motor['bl'] / coil / load
    pressure = velocity * motor['area'] / (box + port + leak)
    # Cone minus port and leaks: only what squeezes the air in the cabinet is heard at a distance.
    heard = omega * abs(pressure * box) * motor['mass'] * math.sqrt(motor['re']) / (motor['bl'] * motor['area'])
    return heard, math.sqrt(2) * abs(velocity) / omega, math.sqrt(2) * abs(pressure * port)


def _filter_gain(hpf_hz, kind, frequency):
    """The gain of the subsonic high-pass filter; 1 without one."""
    if hpf_hz is None:
        return 1.0
    ratio = (frequency / hpf_hz) ** 4
    return ratio / math.sqrt(1 + ratio ** 2) if kind == 'butterworth_24' else ratio / (1 + ratio)


def _closed_box(driver, vb):
    """(resonance in Hz, Q) of the driver in a closed cabinet."""
    rise = math.sqrt(driver['vas_liters'] / vb + 1)
    return driver['fs_hz'] * rise, driver['qts'] * rise


def _grid(driver, vb, fb, hpf):
    """The frequencies at which a cabinet is worked out: from far below the filter and the tuning to far above every
    resonance, and close together around that of the closed cabinet if it is sharp."""
    fc, qtc = _closed_box(driver, vb)
    low = min(GRID_HZ[0], 0.3 * min(f for f in (hpf, fb, fc) if f is not None))
    if fb is not None:      # a ported cabinet has another resonance, never below this, where nothing holds the cone
        low = min(low, 0.7 * driver['fs_hz'] * fb / math.hypot(fc, fb))
    low = max(LOWEST_GRID_HZ, low)
    high = max(GRID_HZ[1], 2 * max(fc, fb or 0.0))
    ratio = GRID_HZ[1] / GRID_HZ[0]
    first, last = (GRID_STEPS * math.log(f / GRID_HZ[0], ratio) for f in (low, high))
    grid = {GRID_HZ[0] * ratio ** (step / GRID_STEPS) for step in range(math.floor(first), math.ceil(last) + 1)}
    around = [fc * (1 + step / (8 * qtc)) for step in range(-8, 9)] if qtc > 1 else []
    return sorted({*grid, *(f for f in around if f >= low), fc, *BANDS_HZ})


def _sample(point, grid, measures):
    """{frequency: point(frequency)} for the grid, with more frequencies at every sharp peak of a measure, up to its top.

    The voice coil inductance and a port move a resonance away from where the grid is dense."""
    points = {f: point(f) for f in grid}
    for measure in measures:
        for low, middle, high in zip(grid, grid[1:], grid[2:]):
            if measure(points[middle]) < max(measure(points[low]), measure(points[high])):
                continue
            for _ in range(PEAK_STEPS):
                if min(measure(points[low]), measure(points[high])) >= PEAK_FLATNESS * measure(points[middle]):
                    break
                near = [low, math.sqrt(low * middle), middle, math.sqrt(middle * high), high]
                points.update({f: point(f) for f in near if f not in points})
                top = max((1, 2, 3), key=lambda index: measure(points[near[index]]))
                low, middle, high = near[top - 1:top + 2]
    return points


def _sealed_f3(fc, qtc):
    half = (1 / qtc ** 2 - 2) / 2
    return fc * math.sqrt(half + math.sqrt(half ** 2 + 1))


def _ported_f3(motor, driver, vb, fb):
    """The highest frequency at which the response of the model, without voice coil inductance, is 3 dB down."""
    limit, high = math.sqrt(0.5), 20 * max(driver['fs_hz'], fb)
    step = 2 ** (1 / 24)
    while high > 1 and _respond(motor, vb, fb, high / step, False)[0] > limit:
        high /= step
    low = high / step
    for _ in range(30):
        middle = math.sqrt(low * high)
        if _respond(motor, vb, fb, middle, False)[0] > limit:
            high = middle
        else:
            low = middle
    return high


# ---- port and cabinet ----------------------------------------------------------------------------
_PORT_NUMBERS = {'port_diameter_mm': (PORT_OPENING_MM, ' mm'), 'port_width_mm': (PORT_OPENING_MM, ' mm'),
                 'port_height_mm': (PORT_OPENING_MM, ' mm'), 'port_length_mm': (PORT_LENGTH_MM, ' mm')}
PORT_FIELDS = (*_PORT_NUMBERS, 'port_count', 'flared')


def _port(value):
    """The checked values of a port: a tube or a slot, how many, flared or not, and maybe the length that is built."""
    given = _object(value, 'port', PORT_FIELDS)
    port = {name: _number(given[name], f'port.{name}', *limits) for name, limits in _PORT_NUMBERS.items()
            if name in given}
    slot = {'port_width_mm', 'port_height_mm'} & set(port)
    if ('port_diameter_mm' in port) == bool(slot) or len(slot) == 1:
        raise EnclosureAdvisorError('port: needs either port_diameter_mm, or port_width_mm and port_height_mm')
    count, flared = given.get('port_count', 1), given.get('flared', False)
    if type(count) is not int or not PORT_COUNT[0] <= count <= PORT_COUNT[1]:
        raise EnclosureAdvisorError(f'port.port_count: must be a whole number from {PORT_COUNT[0]} to {PORT_COUNT[1]}')
    if type(flared) is not bool:
        raise EnclosureAdvisorError('port.flared: must be true or false')
    return {**port, 'port_count': count, 'flared': flared}


def _port_area(port):
    """Of one port, in m2."""
    if 'port_diameter_mm' in port:
        return math.pi * (port['port_diameter_mm'] / 2000) ** 2
    return port['port_width_mm'] * port['port_height_mm'] * 1e-6


def _end_correction(port):
    """In m, for both ends together. A slot counts as a tube of the same area."""
    return END_CORRECTION[port['flared']] * math.sqrt(_port_area(port) / math.pi)


def _port_length(port, vb, fb):
    """The length in m that tunes the cabinet to ``fb``; zero or negative if the opening is too small for that."""
    return (_port_area(port) * port['port_count'] * SOUND_SPEED_MPS ** 2 / ((2 * math.pi * fb) ** 2 * vb * 1e-3)
            - _end_correction(port))


def _tuning(port, vb, length):
    """The tuning in Hz that a port of ``length`` m gives."""
    return SOUND_SPEED_MPS / (2 * math.pi) * math.sqrt(
        _port_area(port) * port['port_count'] / (vb * 1e-3 * (length + _end_correction(port))))


def _clearance(port):
    """Free space in mm behind the inner end of a port: the radius of a tube of the same area."""
    return 1000 * math.sqrt(_port_area(port) / math.pi)


def _cabinet(driver, vb, port=None, length_m=0.0):
    """Inside dimensions that leave ``vb`` free beside the driver and the port."""
    cone_mm = 20 * math.sqrt(driver['sd_cm2'] / math.pi)
    frame = cone_mm * FRAME_RATIO
    driver_liters = 0.2 * (cone_mm / 100) ** 3      # magnet, basket and cone, from the size alone
    # The walls of the port take about 15 % more room than the air in it.
    port_liters = 1.15e3 * _port_area(port) * port['port_count'] * max(length_m, 0.0) if port else 0.0
    gross = vb + driver_liters + port_liters
    needed = length_m * 1000 + _clearance(port) if port else 0.0
    options = []
    for shape in SHAPES:
        unit = (gross * 1e6 / math.prod(shape)) ** (1 / 3)
        width, height, depth = (part * unit for part in shape)
        options.append(((min(width, height) >= frame, depth >= needed), (width, height, depth)))
    # The first that takes both; otherwise the driver counts more, and then the depth for the port.
    size = next((size for fits, size in options if all(fits)), None)
    if size is None:
        size = max(options, key=lambda item: (item[0][0], item[1][2] if port else min(item[1][:2])))[1]
    return {'width_mm': _tidy(size[0], 1), 'height_mm': _tidy(size[1], 1), 'depth_mm': _tidy(size[2], 1),
            'net_volume_liters': _tidy(vb), 'driver_displacement_liters': _tidy(driver_liters),
            'port_displacement_liters': _tidy(port_liters), 'gross_volume_liters': _tidy(gross),
            'driver_frame_mm': _tidy(frame, 1)}


def _default_port(driver, motor, vb, fb, hpf, kind, watts):
    """The smallest standard tubes that stay quiet at ``watts`` and fit into the cabinet, or the best compromise."""
    flow = max(_respond(motor, vb, fb, f)[2] * _filter_gain(hpf, kind, f)
               for f in _grid(driver, vb, fb, hpf)) * math.sqrt(watts)
    options = []
    for count in range(1, MAX_DEFAULT_PORTS + 1):
        for diameter in STANDARD_PORTS_MM:
            port = {'port_diameter_mm': diameter, 'port_count': count, 'flared': False}
            area, length = _port_area(port) * count, _port_length(port, vb, fb)
            cabinet = _cabinet(driver, vb, port, length)
            fits = (length * 1000 >= MIN_PORT_LENGTH_MM and length * 1000 + _clearance(port) <= cabinet['depth_mm']
                    and diameter <= min(cabinet['width_mm'], cabinet['height_mm']))
            quiet = flow / area <= PORT_VELOCITY_MPS[0]
            options.append(((fits, quiet, -area if quiet or not fits else area, -count), port))
    return max(options, key=lambda item: item[0])[1]


# ---- the inputs ----------------------------------------------------------------------------------
PLAN_FIELDS = ('preset', 'driver', 'alignment', 'vb_liters', 'fb_hz', 'port', 'input_power_watts', 'subsonic_hpf_hz',
               'subsonic_hpf_type', 'target_qtc')
PORTED_ONLY = ('fb_hz', 'port')


def _resolve(given, complete=False):
    """(the checked inputs, the names of those that were filled in).

    With ``complete`` nothing that matters for safety is filled in: a missing value is refused, and a missing subsonic
    filter stays missing.
    """
    if complete:
        needed = ['alignment', 'vb_liters', 'input_power_watts']
        needed += PORTED_ONLY if given.get('alignment') == 'ported' else ()
        missing = [name for name in needed if name not in given]
        if 'preset' not in given and 'driver' not in given:
            missing.insert(0, 'driver or preset')
        if missing:
            raise EnclosureAdvisorError(f"the plan: is missing {', '.join(missing)}")
    driver = _driver(given.get('preset'), given.get('driver'))
    motor = _motor(driver)
    default = DRIVER_PRESETS[given['preset']]['alignment'] if 'preset' in given else DEFAULT_ALIGNMENT
    alignment = _choice(given.get('alignment', default), 'alignment', ALIGNMENTS)
    ported = alignment == 'ported'
    for name in ('target_qtc',) if ported else PORTED_ONLY:
        if name in given:
            raise EnclosureAdvisorError(f"{name}: is only for a {'sealed' if ported else 'ported'} cabinet")
    if 'target_qtc' in given and 'vb_liters' in given:
        raise EnclosureAdvisorError('target_qtc: not together with vb_liters, which decides it')

    if 'vb_liters' in given:
        vb = _number(given['vb_liters'], 'vb_liters', VB_LITERS, ' liters')
    else:
        vb = _default_volume(driver, None if ported else
                             _number(given.get('target_qtc', DEFAULT_QTC), 'target_qtc', TARGET_QTC))
    port = _port(given['port']) if 'port' in given else None
    fb = None
    if 'fb_hz' in given:
        fb = _number(given['fb_hz'], 'fb_hz', FB_HZ, ' Hz')
    elif ported and port and 'port_length_mm' in port:
        fb = round(_tuning(port, vb, port['port_length_mm'] / 1000), 1)
        if not FB_HZ[0] <= fb <= FB_HZ[1]:
            raise EnclosureAdvisorError(f'port: tunes the cabinet to {fb:g} Hz, outside {FB_HZ[0]:g} to {FB_HZ[1]:g} Hz')
    elif ported:
        fb = round(min(max(0.42 * driver['fs_hz'] * driver['qts'] ** -0.9, FB_HZ[0]), FB_HZ[1]), 1)
    watts = (_number(given['input_power_watts'], 'input_power_watts', INPUT_POWER_W, ' W')
             if 'input_power_watts' in given else round(driver['pe_watts'] * DEFAULT_POWER_RATIO, 2))
    hpf = None
    if 'subsonic_hpf_hz' in given:
        hpf = _number(given['subsonic_hpf_hz'], 'subsonic_hpf_hz', SUBSONIC_HPF_HZ, ' Hz')
    elif ported and not complete:   # for the tuning that a stated port length really gives, as everything else is
        tuned = _tuning(port, vb, port['port_length_mm'] / 1000) if port and 'port_length_mm' in port else fb
        hpf = round(min(max(SUBSONIC_FACTOR * tuned, SUBSONIC_HPF_HZ[0]), SUBSONIC_HPF_HZ[1]), 1)
    if 'subsonic_hpf_type' in given and hpf is None and not complete:
        raise EnclosureAdvisorError('subsonic_hpf_type: needs subsonic_hpf_hz')
    kind = _choice(given.get('subsonic_hpf_type', HPF_TYPES[0]), 'subsonic_hpf_type', HPF_TYPES)
    if ported and port is None:
        port = _default_port(driver, motor, vb, fb, hpf, kind, watts)
    inputs = {'preset': given.get('preset'), 'driver': driver, 'alignment': alignment, 'vb_liters': vb, 'fb_hz': fb,
              'port': port, 'input_power_watts': watts, 'subsonic_hpf_hz': hpf,
              'subsonic_hpf_type': None if hpf is None else kind}
    return inputs, [name for name, value in inputs.items() if value is not None and name not in given
                    and name != 'driver']


def _default_volume(driver, qtc):
    """The volume for a sealed cabinet with this Qtc, or for a flat ported one."""
    if qtc is None:
        volume = 15 * driver['vas_liters'] * driver['qts'] ** 2.87
    elif qtc <= driver['qts'] * (1 + TOLERANCE):
        raise EnclosureAdvisorError(f"target_qtc: {qtc:g} cannot be reached, because a cabinet only raises the qts of "
                                    f"{driver['qts']:g}; give vb_liters or a higher target_qtc", 'infeasible')
    else:
        volume = driver['vas_liters'] / ((qtc / driver['qts']) ** 2 - 1)
    volume = round(volume, 2)
    if not VB_LITERS[0] <= volume <= VB_LITERS[1]:
        raise EnclosureAdvisorError(f'vb_liters: the usual volume for this driver, {volume:g} liters, is outside '
                                    f'{VB_LITERS[0]:g} to {VB_LITERS[1]:g} liters; give vb_liters', 'infeasible')
    return volume


# ---- one cabinet ---------------------------------------------------------------------------------
def _qtc_label(qtc):
    return ('critically_damped' if qtc < 0.6 else 'bessel' if qtc < 0.68 else 'butterworth' if qtc <= 0.75
            else 'underdamped')


def _limit_power(peak_per_watt, limit):
    """The watts at which something that grows with the voltage reaches its limit."""
    return (limit / peak_per_watt) ** 2


def _real_tuning(inputs):
    """The tuning in Hz that a port of the stated length really gives, otherwise ``fb_hz``; None if sealed."""
    port = inputs['port']
    if port and 'port_length_mm' in port:
        return _tuning(port, inputs['vb_liters'], port['port_length_mm'] / 1000)
    return inputs['fb_hz']


def _evaluate(inputs, findings):
    """Everything about one cabinet, from checked inputs: the parts of a report."""
    driver, vb, port = inputs['driver'], inputs['vb_liters'], inputs['port']
    fb = _real_tuning(inputs)
    watts, hpf, kind = inputs['input_power_watts'], inputs['subsonic_hpf_hz'], inputs['subsonic_hpf_type']
    ported, motor = inputs['alignment'] == 'ported', _motor(driver)
    ebp = driver['fs_hz'] / motor['qes']

    found, error = [], driver['sensitivity_db_1w1m'] - motor['sensitivity']
    if abs(error) > MAX_SENSITIVITY_ERROR_DB:
        found.append(('warn', f"The stated sensitivity of {driver['sensitivity_db_1w1m']:g} dB does not fit the other "
                              f"driver values, which give {motor['sensitivity']:.1f} dB.",
                      'Check the driver values against the data sheet, or measure them.'))
    findings.add('driver', found, 'The driver values fit together.')

    # The response, without the filter.
    ratio = driver['vas_liters'] / vb
    fc = qtc = None
    found = []
    if ported:
        f3, usable = _ported_f3(motor, driver, vb, fb), fb
    else:
        fc, qtc = _closed_box(driver, vb)
        f3 = usable = _sealed_f3(fc, qtc)
        if qtc > MAX_QTC:
            found.append(('warn', f'A Qtc of {qtc:.2f} sounds boomy.', 'Use a larger cabinet.'))
    grid = _grid(driver, vb, fb, hpf)
    edge = min(max(usable, grid[0]), grid[-1])
    points = _sample(lambda f: (*_respond(motor, vb, fb, f), _filter_gain(hpf, kind, f)), sorted({*grid, edge}),
                     (lambda point: point[0], lambda point: point[1] * point[3], lambda point: point[2] * point[3]))
    peak_db = max(0.0, 20 * math.log10(max(point[0] for point in points.values())))
    if ported and peak_db > MAX_RESPONSE_PEAK_DB:
        found.append(('warn', f'The bass has a peak of {peak_db:.1f} dB.',
                      'Use a smaller cabinet or a lower tuning, or a sealed cabinet for this driver.'))
    findings.add('response', found, f'The response is 3 dB down at {f3:.1f} Hz.')

    # Heat.
    pe, drive = driver['pe_watts'], math.sqrt(watts)
    findings.add('thermal_power', [] if watts <= pe * (1 + TOLERANCE) else [
        ('fail', f'{watts:g} W is above the {pe:g} W that the voice coil can take.',
         f'Limit the input power to {pe:g} W.')], f'{watts:g} W is within the {pe:g} W rating.')

    # Excursion. ``usable`` starts at f3 of a sealed cabinet, and at the tuning of a ported one.
    xmax, found = driver['xmax_mm'], []
    travel = {f: point[1] * 1000 for f, point in points.items()}            # mm for 1 W, without the filter
    filtered = {f: travel[f] * point[3] for f, point in points.items()}
    worst = max(filtered, key=filtered.get)
    inside = max((f for f in points if f >= edge), key=filtered.get)
    excursion_watts = _limit_power(filtered[worst], xmax)
    where = ',' if worst >= edge else ', below its tuning,' if ported else ', below f3,'
    advice = f'Limit the input power to {_round_down(min(excursion_watts, pe), 1):.1f} W, or use a driver with more excursion.'
    if filtered[worst] * drive > xmax * (1 + TOLERANCE):     # at any frequency: bass goes below the tuning and f3 too
        found.append(('fail', f'At {watts:g} W the cone moves {filtered[worst] * drive:.1f} mm at {worst:.0f} Hz{where} '
                              f'above the {xmax:g} mm of xmax.', advice))
    findings.add('cone_excursion', found,
                 f'The cone moves at most {filtered[worst] * drive:.1f} mm of {xmax:g} mm at {watts:g} W.')

    recommended = round(min(max(SUBSONIC_FACTOR * fb, SUBSONIC_HPF_HZ[0]), SUBSONIC_HPF_HZ[1]), 1) if ported else None
    _check_subsonic(findings, fb, hpf, recommended)
    port_part, port_watts = None, math.inf
    if ported:
        flow = {f: point[2] * point[3] for f, point in points.items()}
        port_part, port_watts, length = _evaluate_port(findings, inputs, flow)
        cabinet = _cabinet(driver, vb, port, length)
        _check_length(findings, port, port_part, cabinet, inputs['fb_hz'])
    else:
        for name in ('port_velocity', 'port_length'):
            findings.skip(name, 'A sealed cabinet has no port.')
        cabinet = _cabinet(driver, vb)
    _check_cabinet(findings, port, cabinet)

    limits = {'thermal': pe, 'excursion': excursion_watts, 'port_velocity': port_watts}
    limited_by = min(limits, key=limits.get)
    sensitivity = driver['sensitivity_db_1w1m']
    curve = []
    for f in BANDS_HZ:
        heard, _, _, gain = points[f]
        bare, safe = (_limit_power(value[f], xmax) for value in (travel, filtered))
        level = 20 * math.log10(heard)
        with_filter = level + 20 * math.log10(gain)
        curve.append({
            'frequency_hz': f, 'response_db': _tidy(level, 2), 'response_with_hpf_db': _tidy(with_filter, 2),
            'spl_db': _tidy(sensitivity + with_filter + 10 * math.log10(watts), 2),
            'excursion_mm': _tidy(filtered[f] * drive), 'excursion_without_hpf_mm': _tidy(travel[f] * drive),
            'max_power_watts': _round_down(min(pe, safe)), 'max_power_without_hpf_watts': _round_down(min(pe, bare)),
            'limited_by': 'excursion' if safe < pe else 'thermal'})
    return {
        'alignment': inputs['alignment'], 'alignment_label': 'bass_reflex' if ported else _qtc_label(qtc),
        'vb_liters': vb, 'fb_hz': inputs['fb_hz'], 'alpha': _tidy(ratio), 'fc_hz': None if ported else _tidy(fc),
        'qtc': None if ported else _tidy(qtc), 'f3_hz': _tidy(f3, 2), 'response_peak_db': _tidy(peak_db, 2),
        'port': port_part, 'port_velocity_mps': port_part and port_part['peak_velocity_mps'],
        'subsonic_hpf_hz': hpf,
        'subsonic_filter': {'required': ported, 'frequency_hz': hpf, 'type': kind, 'slope_db_per_octave': 24,
                            'recommended_hz': recommended,
                            'recommended_range_hz': [_tidy(part * fb, 2) for part in SUBSONIC_RANGE] if ported else None},
        'excursion': {'xmax_mm': xmax, 'usable_from_hz': _tidy(usable, 2),
                      'peak_mm': _tidy(filtered[worst] * drive), 'peak_at_hz': _tidy(worst, 2),
                      'peak_in_usable_range_mm': _tidy(filtered[inside] * drive),
                      'peak_without_hpf_mm': _tidy(max(travel.values()) * drive)},
        'power': {'input_power_watts': watts, 'max_safe_power_watts': _round_down(limits[limited_by]),
                  'limited_by': limited_by, 'thermal_limit_watts': pe,
                  'excursion_limit_watts': _round_down(excursion_watts),
                  'port_limit_watts': _round_down(port_watts) if ported else None},
        'max_safe_power_watts': _round_down(limits[limited_by]),
        'max_spl_db': _tidy(sensitivity + 10 * math.log10(limits[limited_by]), 2),
        'driver': {**driver, 'qes': _tidy(motor['qes']), 'qms': _tidy(motor['qms']),
                   'efficiency_bandwidth_product': _tidy(ebp, 1),
                   'calculated_sensitivity_db': _tidy(motor['sensitivity'], 2)},
        'cabinet': cabinet, 'frequency_response': curve}


def _check_subsonic(findings, fb, hpf, recommended):
    if fb is None:
        findings.skip('subsonic_filter', 'A sealed cabinet does not need a subsonic high-pass filter.')
        return
    found, advice = [], f'Set a subsonic high-pass filter of 24 dB per octave at {recommended:g} Hz.'
    slack, tuning = TOLERANCE * fb, f'a tuning of {_tidy(fb, 2):g} Hz'
    if hpf is None:
        found.append(('fail', 'The ported cabinet has no subsonic high-pass filter, and below the tuning nothing holds '
                              'the cone.', advice))
    elif hpf < SUBSONIC_FAIL_FACTOR * fb - slack:
        found.append(('fail', f'The subsonic high-pass filter at {hpf:g} Hz is too low for {tuning}: it '
                              f'must be at least {SUBSONIC_FAIL_FACTOR * fb:.1f} Hz.', advice))
    elif hpf < SUBSONIC_RANGE[0] * fb - slack:
        found.append(('warn', f'The subsonic high-pass filter at {hpf:g} Hz is low for {tuning}.', advice))
    elif hpf > SUBSONIC_RANGE[1] * fb + slack:
        found.append(('warn', f'The subsonic high-pass filter at {hpf:g} Hz takes away bass that {tuning} can '
                              'play.', advice))
    findings.add('subsonic_filter', found, f'The subsonic high-pass filter at {hpf} Hz suits the tuning.')


def _evaluate_port(findings, inputs, flow):
    """(the ``port`` part of a report, the watts at which its air gets too fast, its length in m)."""
    port, vb, fb, watts = inputs['port'], inputs['vb_liters'], inputs['fb_hz'], inputs['input_power_watts']
    area = _port_area(port) * port['port_count']
    worst = max(flow, key=flow.get)
    per_watt = flow[worst] / area
    velocity, needed = per_watt * math.sqrt(watts), _port_length(port, vb, fb)
    quiet_watts, limit_watts = (_limit_power(per_watt, limit) for limit in PORT_VELOCITY_MPS)
    found = []
    if velocity > PORT_VELOCITY_MPS[0] * (1 + TOLERANCE):
        too_fast = velocity > PORT_VELOCITY_MPS[1] * (1 + TOLERANCE)
        quiet_area = area * velocity / PORT_VELOCITY_MPS[0]
        found.append(('fail' if too_fast else 'warn',
                      f'At {watts:g} W the air in the port reaches {velocity:.1f} m/s, above {PORT_VELOCITY_MPS[too_fast]:g} '
                      f"m/s: {'it chuffs loudly and compresses the bass' if too_fast else 'it can chuff'}.",
                      f'Use at least {quiet_area * 1e4:.0f} cm2 of port area, which needs a longer port, or at most '
                      f'{_round_down(quiet_watts, 1):.1f} W.'))
    findings.add('port_velocity', found, f'The air in the port reaches {velocity:.1f} m/s at {watts:g} W.')
    length = port.get('port_length_mm', needed * 1000) / 1000
    part = {**port, 'shape': 'circular' if 'port_diameter_mm' in port else 'slot',
            'total_area_cm2': _tidy(area * 1e4), 'length_mm': _tidy(length * 1000, 1),
            'required_length_mm': _tidy(needed * 1000, 1), 'end_correction_mm': _tidy(_end_correction(port) * 1000, 1),
            'actual_tuning_hz': _tidy(_tuning(port, vb, length), 2),
            'peak_velocity_mps': _tidy(velocity), 'peak_velocity_mach': _tidy(velocity / SOUND_SPEED_MPS, 5),
            'peak_velocity_at_hz': _tidy(worst, 2), 'quiet_power_watts': _round_down(quiet_watts),
            'warn_above_mps': PORT_VELOCITY_MPS[0], 'fail_above_mps': PORT_VELOCITY_MPS[1]}
    return part, limit_watts, length


def _check_length(findings, port, part, cabinet, goal):
    found, length, needed, depth = [], part['length_mm'], part['required_length_mm'], cabinet['depth_mm']
    clearance = _clearance(port)
    if min(length, needed) < MIN_PORT_LENGTH_MM:
        short = min(length, needed)
        reason = (f'The port would have to be only {short:.0f} mm long, too short to build (at least '
                  f'{MIN_PORT_LENGTH_MM:g} mm).' if short > 0 else
                  f'No port of this area can tune the cabinet to {goal:g} Hz: the opening alone tunes it lower.')
        found.append(('fail', reason,
                      'Use a larger port area, a smaller cabinet or a lower tuning.'))
    elif length > depth:
        found.append(('fail', f'The port is {length:.0f} mm long, but the cabinet is only {depth:.0f} mm deep inside.',
                      'Use a smaller port area, a larger cabinet or a higher tuning.'))
    elif length + clearance > depth:
        found.append(('warn', f'Only {depth - length:.0f} mm stay free behind the port, less than its radius of '
                              f'{clearance:.0f} mm, so the tuning gets lower than calculated.',
                      'Use a slightly smaller port area or a larger cabinet.'))
    if 'port_length_mm' in port and needed >= MIN_PORT_LENGTH_MM:
        tuned = part['actual_tuning_hz']
        error = abs(tuned / goal - 1)
        if error > TUNING_ERROR[0]:
            found.append(('fail' if error > TUNING_ERROR[1] else 'warn',
                          f'A port of {length:.0f} mm tunes the cabinet to {tuned:.1f} Hz, not to {goal:.1f} Hz.',
                          f'Build the port {needed:.0f} mm long.'))
    findings.add('port_length', found, f'The port is {length:.0f} mm long and fits.')


def _check_cabinet(findings, port, cabinet):
    found = []
    width, height, frame = cabinet['width_mm'], cabinet['height_mm'], cabinet['driver_frame_mm']
    if min(width, height) < frame:
        found.append(('warn', f'The driver is about {frame:.0f} mm wide and does not fit on a front of {width:.0f} by '
                              f'{height:.0f} mm.', 'Use a larger cabinet or a smaller driver.'))
    if port:
        opening = ([port['port_diameter_mm']] * 2 if 'port_diameter_mm' in port
                   else [port['port_width_mm'], port['port_height_mm']])
        if max(opening) > max(width, height) or min(opening) > min(width, height):
            found.append(('fail', f'A port opening of {opening[0]:g} by {opening[1]:g} mm does not fit on a front of '
                                  f'{width:.0f} by {height:.0f} mm.', 'Use a smaller port or a larger cabinet.'))
    findings.add('cabinet', found, 'The driver fits on the front of the cabinet.')


def design_enclosure(preset=None, driver=None, alignment=None, vb_liters=None, fb_hz=None, port=None,
                     input_power_watts=None, subsonic_hpf_hz=None, subsonic_hpf_type=None, target_qtc=None):
    """One sealed or ported cabinet: size, response, port, filter, excursion and power limits. Nothing is applied.

    The driver is a name in ``DRIVER_PRESETS``, a dict with ``REQUIRED_DRIVER_FIELDS`` (optional: name, qes, qms and
    le_mh), or both, and then the dict wins. ``alignment`` defaults to that of the preset, otherwise sealed. A sealed
    cabinet takes ``vb_liters`` or ``target_qtc`` (default 0.707). A ported one takes ``vb_liters``, ``fb_hz`` and
    ``port``: ``{'port_diameter_mm'}`` or ``{'port_width_mm', 'port_height_mm'}``, with ``port_count`` (default 1),
    ``flared`` (default False) and ``port_length_mm``, the length that is really built. Without ``fb_hz`` that length
    decides the tuning; with both, everything is worked out for the tuning that the length gives. A ported cabinet always
    gets a subsonic filter: 0.8 times the tuning unless stated. The input power defaults to a quarter of ``pe_watts``.

    An unsafe cabinet is a result with the verdict ``fail`` and ``safe`` False, not an error. ``inputs`` has every value
    that was used, and is a plan for ``audit_enclosure_plan``; ``defaults_used`` names those that were not stated.
    """
    given = {name: value for name, value in (
        ('preset', preset), ('driver', driver), ('alignment', alignment), ('vb_liters', vb_liters), ('fb_hz', fb_hz),
        ('port', port), ('input_power_watts', input_power_watts), ('subsonic_hpf_hz', subsonic_hpf_hz),
        ('subsonic_hpf_type', subsonic_hpf_type), ('target_qtc', target_qtc)) if value is not None}
    inputs, defaults = _resolve(given)
    findings = _Findings()
    findings.add('structure', [], 'The inputs are complete.')
    parts = _evaluate(inputs, findings)
    return _report(findings, inputs=inputs, defaults_used=defaults, **parts)


# ---- comparison ----------------------------------------------------------------------------------
COMPARED = ('alignment', 'verdict', 'safe', 'f3_hz', 'vb_liters', 'max_spl_db', 'max_safe_power_watts',
            'port_velocity_mps', 'subsonic_hpf_hz', 'fb_hz')


def _balance(row):
    """One octave deeper counts as much as 6 dB more level or a quarter of the volume."""
    return row['max_spl_db'] / 6 - math.log2(row['f3_hz']) - math.log2(row['vb_liters']) / 2


_RANK = {'deepest_bass': lambda row: row['f3_hz'], 'compact': lambda row: row['vb_liters'],
         'max_spl': lambda row: -row['max_spl_db'], 'balanced': lambda row: -_balance(row)}


def compare_enclosures(candidates, goal='balanced'):
    """2 to 6 cabinets side by side, ranked for a goal: deepest_bass, compact, max_spl or balanced.

    A candidate is a dict with the arguments of ``design_enclosure`` and, optionally, a unique ``name``. An unsafe one is
    ranked behind every safe one and is never ``best``, which is None if no candidate is safe.
    """
    _choice(goal, 'goal', GOALS)
    if not isinstance(candidates, (list, tuple)) or not CANDIDATES[0] <= len(candidates) <= CANDIDATES[1]:
        raise EnclosureAdvisorError(f'candidates: must be a list of {CANDIDATES[0]} to {CANDIDATES[1]} designs')
    rows = []
    for index, candidate in enumerate(candidates):
        field = f'candidates[{index}]'
        given = _object(candidate, field, ('name', *PLAN_FIELDS))
        name = _name(given.pop('name', f'candidate {index + 1}'), f'{field}.name')
        if any(row['name'] == name for row in rows):
            raise EnclosureAdvisorError(f'{field}.name: is used twice')
        try:
            design = design_enclosure(**given)
        except EnclosureAdvisorError as error:
            raise EnclosureAdvisorError(f'{field}: {error.message}', error.code) from None
        rows.append({'name': name, 'index': index, **{key: design[key] for key in COMPARED},
                     'input_power_watts': design['inputs']['input_power_watts'],
                     'balance_score': _tidy(_balance(design)), 'cabinet': design['cabinet'],
                     'violations': design['violations'], 'warnings': design['warnings']})
    order = sorted(rows, key=lambda row: (not row['safe'], _RANK[goal](row), -_balance(row), row['index']))
    for rank, row in enumerate(order, 1):
        row['rank'] = rank
    best = order[0] if order[0]['safe'] else None
    unsafe = [row['name'] for row in order if not row['safe']]
    advice = [f"{best['name']} is the best safe candidate for {goal}." if best else
              'No candidate is safe: correct the violations before building anything.']
    if unsafe:
        advice.append(f"Do not build as proposed: {', '.join(unsafe)}.")
    return {'schema_version': SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'safe': best is not None, 'goal': goal, 'best': best and best['name'],
            'ranking': [row['name'] for row in order], 'candidates': rows, 'recommendations': advice,
            'safety_note': SAFETY_NOTE}


# ---- audit ---------------------------------------------------------------------------------------
_MARKS = ('applied', 'live_sound_changed', 'playback_started')
RESULT_PARTS = ('safe', 'verdict', 'alignment', 'alignment_label', 'vb_liters', 'fb_hz', 'alpha', 'fc_hz', 'qtc',
                'f3_hz', 'response_peak_db', 'port', 'port_velocity_mps', 'subsonic_hpf_hz', 'subsonic_filter', 'excursion', 'power',
                'max_safe_power_watts', 'max_spl_db', 'driver', 'cabinet', 'frequency_response')
_TEXTS = ('ok', 'defaults_used', 'checks', 'violations', 'warnings', 'recommendations', 'safety_note')
REPORT_FIELDS = ('schema_version', *_MARKS, 'inputs', *RESULT_PARTS, *_TEXTS)
WRAPPER_FIELDS = ('ok', 'safe', 'design', *_MARKS)
SUMMARY = ('alignment', 'f3_hz', 'vb_liters', 'fb_hz', 'port_velocity_mps', 'subsonic_hpf_hz', 'max_safe_power_watts',
           'max_spl_db')


def _same(claim, value):
    """Whether a value in the plan is the calculated one. A number may be rounded."""
    if isinstance(value, dict):
        return isinstance(claim, dict) and set(claim) == set(value) and all(_same(claim[key], value[key]) for key in value)
    if isinstance(value, list):
        return isinstance(claim, (list, tuple)) and len(claim) == len(value) and all(map(_same, claim, value))
    if type(value) in (int, float):
        return type(claim) in (int, float) and abs(claim - value) <= max(CLAIM_TOLERANCE * abs(value), 0.01)
    return type(claim) is type(value) and claim == value


def _check_marks(plan):
    for name in _MARKS:
        if plan.get(name, False) is not False:
            raise EnclosureAdvisorError(f'{name}: must be false; a plan is only a proposal')
    version = plan.get('schema_version', SCHEMA_VERSION)
    if type(version) is not int or version != SCHEMA_VERSION:
        raise EnclosureAdvisorError(f'schema_version: must be {SCHEMA_VERSION}')


def _audit(plan):
    """(the findings about a plan, the calculated parts). EnclosureAdvisorError if it cannot be evaluated."""
    if not isinstance(plan, dict) or not plan:
        raise EnclosureAdvisorError('the plan: must be an object with the inputs of a design')
    claims = {}
    if 'design' in plan:        # the whole result of the tool
        _object(plan, 'the plan', WRAPPER_FIELDS)
        _check_marks(plan)
        claims = {'safe': plan['safe']} if 'safe' in plan else {}
        plan = plan['design']
    if isinstance(plan, dict) and 'inputs' in plan:
        _object(plan, 'the plan', REPORT_FIELDS)
        given = _object(plan['inputs'], 'inputs', PLAN_FIELDS)
        stated = [name for name in RESULT_PARTS if name in plan]
    else:
        _object(plan, 'the plan', tuple(dict.fromkeys((*PLAN_FIELDS, *REPORT_FIELDS))))
        given = {name: plan[name] for name in PLAN_FIELDS if plan.get(name) is not None}
        stated = [name for name in RESULT_PARTS if name in plan and name not in PLAN_FIELDS]
    _check_marks(plan)
    inputs, _ = _resolve(given, complete=True)

    findings = _Findings()
    parts = _evaluate(inputs, findings)
    actual = {**parts, **findings.verdict()}
    wrong = [name for name in stated if not _same(plan[name], actual[name])]
    wrong += [name for name in claims if name not in wrong and claims[name] is not actual[name]]
    result = _Findings()
    result.add('structure', [('fail', f"The plan states results that its own inputs do not give: {', '.join(wrong)}.",
                              'Design the cabinet again and use that result unchanged.')] if wrong else [],
               'The plan is complete, and its results match its inputs.')
    for name, items in result.lists().items():
        items += findings.lists()[name]
    return result, parts


def audit_enclosure_plan(plan):
    """Check a proposed cabinet: ``{'ok', 'safe', 'verdict', 'checks', 'violations', 'warnings', 'recommendations'}``.

    The plan is a dict with the arguments of ``design_enclosure``, its ``inputs`` or its whole result. Everything is
    worked out again from the inputs, and results in the plan that differ from that fail. Nothing is filled in: a plan
    needs a driver or preset, alignment, vb_liters and input_power_watts, and a ported one also fb_hz, port and
    subsonic_hpf_hz. This never raises: what cannot be read is a violation, and the checks that could not be made are
    ``skipped``. ``ok`` is always True, because the audit itself worked; ``safe`` is the answer.
    """
    try:
        findings, parts = _audit(plan)
        summary = {name: parts[name] for name in SUMMARY}
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, EnclosureAdvisorError)
                  else f'the plan could not be read completely ({type(error).__name__})')
        findings, summary = _Findings(), None
        findings.add('structure', [('fail', reason, 'Correct the plan and audit it again before building anything.')], '')
        for name in CHECKS[1:]:
            findings.skip(name, 'The plan could not be evaluated.')
    return _report(findings, recalculated=summary)
