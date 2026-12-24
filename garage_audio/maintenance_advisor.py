"""Audio system health, baseline drift and preventive maintenance advisor (stdlib only).

``assess_acoustic_drift`` compares a checkup of today with the baseline and says what drifted, what may be the cause
and what to look at. ``plan_maintenance_schedule`` says which maintenance task is due. ``audit_maintenance_plan`` checks
a result of these two against its inputs and never raises.

Every function takes one dict. ``None`` stands for a value that is not given, and an unknown field is refused.

The drift of each metric is ``current`` minus ``baseline``. A change that reaches a limit counts as over it:

=============================  ==========================  ==========================================================
metric                         warn                        action_required
=============================  ==========================  ==========================================================
``spl_db``                     1.5 dB lower, 3 dB higher   3 dB lower
``thd_pct``                    0.5 points higher           2 points higher
``noise_floor_dbfs``           3 dB higher                 6 dB higher
``channel_balance_db``         1 dB either way             2.5 dB either way
``crossover_phase_shift_deg``  10 degrees either way       30 degrees either way
``usb_xruns_per_hour``         1 per hour more             10 per hour more
=============================  ==========================  ==========================================================

* THD that more than doubled is a warning too, if it rose by at least 0.05 points; less than that is measurement noise.
* Any xruns where the baseline had none are a warning.
* A louder reference tone is no improvement: somebody changed a gain, and the speakers get more power.
* Phase is judged around the circle, so from 179 to -179 degrees is a change of 2 degrees. ``delta`` stays the plain
  difference.
* Less distortion, less noise and fewer xruns are fine.

A metric that is missing on one side is not judged, and it is listed as not compared.

The intervals of the maintenance tasks in days:

=================  ===========  ==================  =========================
task               conditioned  unconditioned_mild  unconditioned_dusty_humid
=================  ===========  ==================  =========================
``gfci_test``      30           30                  30
``config_backup``  90           90                  90
``terminal_check`` 180          135                 90
``amp_dust_clean`` 180          135                 90
``baseline_sweep`` 365          273.75              182.5
=================  ===========  ==================  =========================

A task is due at its interval and due soon from 80 % of it. A task without a record is due now: nobody may assume that
it was done. The GFCI test and the config backup are safety tasks.

Read-only: nothing here reads a device, plays sound, writes a file or applies a setting. The values are taken as stated;
the causes are likely ones and not a diagnosis.
"""
import math

SCHEMA_VERSION = 1
SEVERITIES = ('ok', 'warn', 'action_required')
ENVIRONMENTS = ('conditioned', 'unconditioned_mild', 'unconditioned_dusty_humid')

# Judgements. A change that reaches a limit is over it.
SPL_DROP_WARN_DB, SPL_DROP_ACTION_DB, SPL_RISE_WARN_DB = 1.5, 3.0, 3.0
THD_RISE_WARN_POINTS, THD_RISE_ACTION_POINTS = 0.5, 2.0
THD_RATIO_WARN, THD_RATIO_MIN_RISE_POINTS = 2.0, 0.05
NOISE_RISE_WARN_DB, NOISE_RISE_ACTION_DB = 3.0, 6.0
BALANCE_WARN_DB, BALANCE_ACTION_DB = 1.0, 2.5
PHASE_WARN_DEG, PHASE_ACTION_DEG = 10.0, 30.0
XRUNS_WARN_PER_HOUR, XRUNS_ACTION_PER_HOUR = 1.0, 10.0
DUE_SOON_FACTOR = 0.8
MARGIN = 1e-9                               # for rounding in a comparison

MAX_DAYS = 36_500.0
RELATIVE_TOLERANCE = 1e-9                   # for a number that went through JSON
MAX_DEPTH, MAX_INPUT_NODES, MAX_NODES, MAX_TEXT, MAX_KEY = 12, 100, 2000, 8192, 64
MAX_LISTED = 5                              # per check

AUDIT_CHECKS = ('structure', 'read_only', 'figures', 'verdict')
DRIFT_VERDICTS = {'ok': 'healthy', 'warn': 'monitor', 'action_required': 'inspect_now'}
SAFETY_NOTE = ('Read-only: nothing was changed and no sound was played. This judges stated values only; a person has '
               'to inspect the system, with the power off and the plug pulled before any wiring is touched.')


class MaintenanceAdvisorError(ValueError):
    """A refusal with a stable ``code``."""

    def __init__(self, message, code='invalid_argument'):
        super().__init__(message)
        self.message = message
        self.code = code


def error_payload(error):
    """{'code', 'message'} of a MaintenanceAdvisorError."""
    return {'code': error.code, 'message': error.message}


# ---- validation ----------------------------------------------------------------------------------
def _walk(root, name, max_nodes):
    """[(path, key, value)] of everything inside. Refuses what is too large, too deep, endless or not plain JSON."""
    found, stack = [], [(name, None, root, 1)]
    while stack:
        path, key, value, depth = stack.pop()
        found.append((path, key, value))
        if type(value) in (dict, list, tuple):
            if depth > MAX_DEPTH:
                raise MaintenanceAdvisorError(f'{name}: is nested deeper than {MAX_DEPTH} levels', 'too_large')
            if len(found) + len(stack) + len(value) > max_nodes:
                raise MaintenanceAdvisorError(f'{name}: has more than {max_nodes} values', 'too_large')
            if type(value) is dict:
                for field, item in value.items():
                    if type(field) is not str or len(field) > MAX_KEY:
                        raise MaintenanceAdvisorError(f'{name}: has a field name that is no short text')
                    stack.append((f'{path}.{field}', field, item, depth + 1))
            else:
                stack.extend((f'{path}[{index}]', key, item, depth + 1) for index, item in enumerate(value))
        elif type(value) is str:
            if len(value) > MAX_TEXT:
                raise MaintenanceAdvisorError(f'{name}: has a text of more than {MAX_TEXT} characters', 'too_large')
        elif type(value) is float:
            if not math.isfinite(value):
                raise MaintenanceAdvisorError(f'{path}: is a NaN or an infinity')
        elif value is not None and type(value) not in (int, bool):
            raise MaintenanceAdvisorError(f'{path}: is not plain JSON')
    return found


def _number(value, field, limits, unit=''):
    """A finite float; a bool, NaN, an infinity or anything that is not a number is refused."""
    if type(value) not in (int, float) or not limits[0] <= value <= limits[1]:  # NaN fails every comparison
        raise MaintenanceAdvisorError(f'{field}: must be a number from {limits[0]:g} to {limits[1]:g}{unit}')
    return float(value) + 0.0  # no -0.0


def _choice(value, field, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise MaintenanceAdvisorError(f"{field}: must be one of {', '.join(allowed)}")
    return value


def _object(value, field, allowed):
    """The given values of a dict. None stands for a value that is not known; an unknown name is refused."""
    if not isinstance(value, dict):
        raise MaintenanceAdvisorError(f'{field}: must be an object')
    for key in value:
        if key not in allowed:
            raise MaintenanceAdvisorError(f"{field}.{key[:40]}: unknown field; allowed: {', '.join(allowed)}",
                                          'unknown_field')
    return {key: item for key, item in value.items() if item is not None}


def _required(given, name, field):
    if name not in given:
        raise MaintenanceAdvisorError(f'{field}.{name}: is required', 'missing_field')
    return given[name]


def _tidy(value, digits=6):
    return round(value, digits) + 0.0  # no -0.0


class _Findings:
    """The checks of one report."""

    def __init__(self):
        self.checks, self.violations, self.warnings, self.recommendations = [], [], [], []

    def add(self, name, found, message):
        """One check. ``found`` lists its troubles as (status, message, recommendation); ``message`` is for none."""
        status = 'fail' if any(item[0] == 'fail' for item in found) else 'warn' if found else 'pass'
        self.checks.append({'name': name, 'status': status,
                            'message': ' '.join(item[1] for item in found) or message})
        for level, text, advice in found:
            (self.violations if level == 'fail' else self.warnings).append(text)
            self.advise(advice)

    def judge(self, name, severity, message, advice=None):
        """One check from a severity."""
        level = _STATUS[severity]
        self.add(name, [] if level == 'pass' else [(level, message, advice)], message)

    def advise(self, advice):
        if advice and advice not in self.recommendations:
            self.recommendations.append(advice)

    def skip(self, name, message):
        self.checks.append({'name': name, 'status': 'skipped', 'message': message})

    def status(self):
        return 'fail' if self.violations else 'warn' if self.warnings else 'pass'


_STATUS = {'ok': 'pass', 'warn': 'warn', 'action_required': 'fail'}


def _worst(severities):
    return max(severities, key=SEVERITIES.index, default='ok')


def _report(kind, findings, **parts):
    status = findings.status()
    return {'schema_version': SCHEMA_VERSION, 'kind': kind, 'applied': False, 'live_sound_changed': False,
            'ok': status != 'fail', 'status': status, **parts, 'checks': findings.checks,
            'recommendations': findings.recommendations, 'warnings': findings.warnings,
            'violations': findings.violations, 'safety_note': SAFETY_NOTE}


# ---- acoustic drift ------------------------------------------------------------------------------
# Limits, unit and name in a sentence, in the order of the report.
_METRICS = {
    'spl_db': ((0.0, 160.0), ' dB', 'level of the reference tone'),
    'thd_pct': ((0.0, 100.0), ' %', 'harmonic distortion'),
    'noise_floor_dbfs': ((-200.0, 0.0), ' dBFS', 'noise floor'),
    'channel_balance_db': ((-60.0, 60.0), ' dB', 'channel balance'),
    'crossover_phase_shift_deg': ((-360.0, 360.0), ' degrees', 'phase at the crossover'),
    'usb_xruns_per_hour': ((0.0, 1e6), ' per hour', 'number of USB xruns'),
}


def _checkup(value, field):
    given = _object(value, field, tuple(_METRICS))
    return {name: _number(given[name], f'{field}.{name}', limits, unit) if name in given else None
            for name, (limits, unit, _) in _METRICS.items()}


def _drift_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', ('baseline', 'current'))
    inputs = {name: _checkup(_required(given, name, 'payload'), name) for name in ('baseline', 'current')}
    if not any(inputs['baseline'][name] is not None and inputs['current'][name] is not None for name in _METRICS):
        raise MaintenanceAdvisorError('payload: at least one metric must be given in both baseline and current',
                                      'missing_field')
    return inputs


def _over(change, warn, action):
    return 'action_required' if change >= action else 'warn' if change >= warn else 'ok'


def _around(degrees):
    """The size of a phase change around the circle, 0 to 180 degrees."""
    rest = abs(degrees) % 360.0
    return _tidy(min(rest, 360.0 - rest))


def _drift_severity(name, baseline, current, delta):
    if name == 'spl_db':
        return 'warn' if delta >= SPL_RISE_WARN_DB else _over(-delta, SPL_DROP_WARN_DB, SPL_DROP_ACTION_DB)
    if name == 'thd_pct':
        severity = _over(delta, THD_RISE_WARN_POINTS, THD_RISE_ACTION_POINTS)
        doubled = delta >= THD_RATIO_MIN_RISE_POINTS and current > THD_RATIO_WARN * baseline + MARGIN
        return 'warn' if doubled and severity == 'ok' else severity
    if name == 'noise_floor_dbfs':
        return _over(delta, NOISE_RISE_WARN_DB, NOISE_RISE_ACTION_DB)
    if name == 'channel_balance_db':
        return _over(abs(delta), BALANCE_WARN_DB, BALANCE_ACTION_DB)
    if name == 'crossover_phase_shift_deg':
        return _over(_around(delta), PHASE_WARN_DEG, PHASE_ACTION_DEG)
    severity = _over(delta, XRUNS_WARN_PER_HOUR, XRUNS_ACTION_PER_HOUR)
    return 'warn' if severity == 'ok' and baseline == 0 and current > 0 else severity


def _causes(metrics):
    """The likely root causes, from the combination of what drifted. The most dangerous ones come first."""
    drifted = {name for name, row in metrics.items() if row['severity'] in ('warn', 'action_required')}
    level, thd = 'spl_db' in drifted, 'thd_pct' in drifted
    quieter = level and metrics['spl_db']['delta'] < 0
    causes = []
    if thd and quieter:
        causes.append('Voice-coil rub, a damaged surround or spider, a loose cone or debris in the magnet gap: '
                      'distortion rose while the level fell.')
    elif thd:
        causes.append('A clipping or failing amplifier, a worn driver suspension or a loose, rattling part of the box: '
                      'distortion rose without a loss of level.')
    if 'channel_balance_db' in drifted:
        side = 'left' if metrics['channel_balance_db']['delta'] < 0 else 'right'
        causes.append('Oxidized binding posts or corroded connectors, a loose speaker cable or a failed driver on one '
                      f'side: the {side} channel lost level against the other one.')
    if quieter and not thd:
        causes.append('Loose connections, a changed amplifier gain or a driver that degrades: the level fell without '
                      'more distortion.')
    if level and not quieter:
        causes.append('A raised amplifier gain, volume or DSP level, or a microphone that is closer than before: the '
                      'reference tone got louder.')
    if 'crossover_phase_shift_deg' in drifted:
        causes.append('A replaced driver or a swapped polarity, changed crossover settings or another DSP profile, or '
                      'a loose tweeter connection: the phase at the crossover moved.')
    if 'noise_floor_dbfs' in drifted:
        causes.append('A ground loop, noise from HVAC, a compressor or other equipment nearby, or a failing power '
                      'supply of the DAC or amplifier: the noise floor rose.')
    if 'usb_xruns_per_hour' in drifted:
        causes.append('An unstable USB DAC buffer or clock, a bad USB cable or hub, or too much load on the audio '
                      'host: there are more xruns.')
    return causes


# (metrics it is for, whether the power stays off, action), in the order of the work. The first one is for all.
_INSPECTIONS = (
    (tuple(_METRICS), True, 'Turn the whole system off, unplug it from the outlet and wait a few minutes before any '
                            'wiring is touched.'),
    (('spl_db', 'thd_pct', 'channel_balance_db', 'crossover_phase_shift_deg'), True,
     'Check every speaker cable and binding post for looseness, corrosion and stray strands, at the amplifier and at '
     'the speaker.'),
    (('crossover_phase_shift_deg',), True,
     'Check the polarity of every driver, red to red and black to black, and the connection of the tweeter.'),
    (('thd_pct', 'spl_db', 'channel_balance_db'), True,
     'Look at every cone, dust cap and surround for tears, debris and loose glue, and press the woofer cone in evenly '
     'and gently: it must not scrape.'),
    (('noise_floor_dbfs',), True,
     'Check that all audio devices share one outlet circuit and that signal cables keep away from power cables; never '
     'lift a safety ground.'),
    (('usb_xruns_per_hour',), True,
     'Reseat or replace the USB cable of the DAC, and connect it directly instead of through a hub.'),
    (('spl_db', 'channel_balance_db', 'crossover_phase_shift_deg'), False,
     'Before any sound, compare the amplifier gain, the crossover, the tweeter high-pass and the DSP profile with the '
     'saved configuration.'),
    (('noise_floor_dbfs',), False,
     'Switch HVAC, the compressor, chargers and dimmers off one at a time and see which one takes the noise away.'),
    (('usb_xruns_per_hour',), False, 'Look at the load, the buffer size and the USB errors in the log of the host.'),
    (tuple(_METRICS), False,
     'Repeat the checkup at a low level with the microphone in the baseline position, and stop at any scraping or '
     'burnt smell.'),
)


def _inspections(metrics):
    drifted = {name for name, row in metrics.items() if row['severity'] in ('warn', 'action_required')}
    rows = [(off, action, [name for name in _METRICS if name in drifted and name in names])
            for names, off, action in _INSPECTIONS if drifted.intersection(names)]
    return [{'priority': index, 'action': action, 'power_off': off, 'metrics': names}
            for index, (off, action, names) in enumerate(rows, 1)]


def assess_acoustic_drift(payload):
    """How far the checkup ``current`` drifted from the checkup ``baseline``.

    Both are required and nothing else is allowed. A checkup may have ``spl_db``, ``thd_pct``, ``noise_floor_dbfs``,
    ``channel_balance_db`` (left minus right), ``crossover_phase_shift_deg`` and ``usb_xruns_per_hour``. At least one
    metric must be given in both.

    ``metrics`` has ``baseline``, ``current``, ``delta``, ``severity`` and ``compared`` for every metric. One that is
    missing on either side has ``compared`` false and no severity, and is listed in ``metrics_not_compared``.

    ``severity`` is the worst of the metrics, and ``verdict`` is ``healthy``, ``monitor`` or ``inspect_now``.
    ``likely_causes`` is a list of sentences. ``inspection_checklist`` is in the order of the work, with the power off
    first; both are empty if nothing drifted. ``ok`` is false if action is required.
    """
    inputs, findings, metrics = _drift_inputs(payload), _Findings(), {}
    for name, (_, unit, words) in _METRICS.items():
        old, new = inputs['baseline'][name], inputs['current'][name]
        compared = old is not None and new is not None
        delta = _tidy(new - old) if compared else None
        severity = _drift_severity(name, old, new, delta) if compared else None
        metrics[name] = {'baseline': old, 'current': new, 'delta': delta, 'severity': severity, 'compared': compared}
        if not compared:
            findings.skip(name, f'The {words} is not given in both checkups.')
        elif delta == 0:
            findings.judge(name, severity, f'The {words} is the same, {new:g}{unit}.')
        else:
            findings.judge(name, severity, f'The {words} went from {old:g} to {new:g}{unit}, a change of {delta:+g}'
                           + ('.' if severity == 'ok' else ', which needs action.' if severity == 'action_required'
                              else ', which is worth watching.'))
    missing = [name for name, row in metrics.items() if not row['compared']]
    severity = _worst(row['severity'] for row in metrics.values() if row['compared'])
    if severity == 'action_required':
        findings.advise('Do not play the system at a normal volume until the inspection is done.')
    if severity == 'ok':
        findings.advise('Keep the baseline, and repeat the checkup when the maintenance schedule asks for it.')
    else:
        findings.advise('Work through the inspection checklist in its order, with the power off first.')
        findings.advise('Repeat the checkup with the same microphone position and level, to rule out the measurement '
                        'itself.')
        findings.advise('Do not take the drifted values as a new baseline, and do not make up for them with EQ or '
                        'gain.')
    if missing:
        findings.advise(f"Measure these too, in the baseline and now: {', '.join(missing)}.")
    return _report('acoustic_drift', findings, severity=severity, verdict=DRIFT_VERDICTS[severity], metrics=metrics,
                   metrics_not_compared=missing, likely_causes=_causes(metrics),
                   inspection_checklist=_inspections(metrics), inputs=inputs)


# ---- maintenance schedule ------------------------------------------------------------------------
# Input field, base interval in days, whether it is a safety task, whether the environment matters, name in a sentence
# and advice. The order is that of the priority among tasks that are equally due.
_TASKS = {
    'gfci_test': ('days_since_gfci_test', 30.0, True, False, 'GFCI test',
                  "Test the GFCI outlet with its TEST and RESET buttons, after a clean shutdown of the system because "
                  'the test cuts the power. If it does not trip, stop using the outlet and call an electrician.'),
    'config_backup': ('days_since_config_backup', 90.0, True, False, 'backup of the configuration',
                      'Back up the configuration, keep the copy outside the audio host and check that it can be read: '
                      'it holds the crossover and limiter settings that protect the speakers.'),
    'terminal_check': ('days_since_terminal_check', 180.0, False, True, 'check of the terminals',
                       'Check the speaker terminals and cables for looseness, corrosion and stray strands.'),
    'amp_dust_clean': ('days_since_amp_dust_clean', 180.0, False, True, 'cleaning of the amplifier',
                       'Clear the dust from the vents of the amplifier from outside, dry and without opening it.'),
    'baseline_sweep': ('days_since_baseline_sweep', 365.0, False, True, 'baseline sweep',
                       'Repeat the baseline sweep at a low level with the microphone in the same position.'),
}
_POWER_OFF_TASKS = ('terminal_check', 'amp_dust_clean')
_POWER_OFF_ADVICE = ('Switch the system off, unplug it and wait a few minutes before cleaning the amplifier or '
                     'checking the terminals.')
_ENVIRONMENT_FACTORS = dict(zip(ENVIRONMENTS, (1.0, 0.75, 0.5), strict=True))
_DUE_STATES = ('due_now', 'due_soon', 'up_to_date')
_SCHEDULE_FIELDS = ('days_since_amp_dust_clean', 'days_since_terminal_check', 'days_since_gfci_test',
                    'days_since_baseline_sweep', 'days_since_config_backup', 'environment_class')


def _schedule_inputs(payload):
    """The validated payload with every field; giving it to the function again changes nothing."""
    _walk(payload, 'payload', MAX_INPUT_NODES)
    given = _object(payload, 'payload', _SCHEDULE_FIELDS)
    if not given:
        raise MaintenanceAdvisorError('payload: gives no value at all', 'missing_field')
    inputs = {name: _number(given[name], f'payload.{name}', (0.0, MAX_DAYS), ' days') if name in given else None
              for name in _SCHEDULE_FIELDS[:-1]}
    inputs['environment_class'] = _choice(given.get('environment_class', ENVIRONMENTS[0]), 'payload.environment_class',
                                          ENVIRONMENTS)
    return inputs


def _task_state(days, interval):
    """(status, reason) of one task."""
    if days is None:
        return 'due_now', 'not_recorded'
    if days >= interval:
        return 'due_now', 'interval_reached'
    if days >= _tidy(DUE_SOON_FACTOR * interval):
        return 'due_soon', 'interval_almost_reached'
    return 'up_to_date', 'within_interval'


def plan_maintenance_schedule(payload):
    """Which maintenance task is due, from the days since each was done last.

    The fields are ``days_since_amp_dust_clean``, ``days_since_terminal_check``, ``days_since_gfci_test``,
    ``days_since_baseline_sweep`` and ``days_since_config_backup``, 0 to 36500 days, and ``environment_class``, which is
    ``conditioned`` unless given. At least one field is required.

    ``due_now``, ``due_soon`` and ``up_to_date`` list the tasks with ``task``, ``days_since``, ``interval_days``,
    ``safety``, ``status``, ``reason`` and ``priority``, where 1 comes first. A task without a record is in ``due_now``
    with the reason ``not_recorded``, and its name is in ``not_recorded``.

    ``severity`` is ``action_required`` if a safety task is due now, ``warn`` if anything else is due now or soon, and
    otherwise ``ok``. ``verdict`` is ``safety_task_due``, ``maintenance_due``, ``maintenance_due_soon`` or
    ``up_to_date``. ``ok`` is false if action is required.
    """
    inputs, findings, rows = _schedule_inputs(payload), _Findings(), []
    factor = _ENVIRONMENT_FACTORS[inputs['environment_class']]
    for task, (field, base, safety, scaled, _, _) in _TASKS.items():
        interval = _tidy(base * factor) if scaled else base
        status, reason = _task_state(inputs[field], interval)
        rows.append({'task': task, 'days_since': inputs[field], 'interval_days': interval, 'safety': safety,
                     'status': status, 'reason': reason})
    rows.sort(key=lambda row: (_DUE_STATES.index(row['status']), not row['safety']))  # stable: keeps the task order
    rows = [{**row, 'priority': index} for index, row in enumerate(rows, 1)]

    needed = [row for row in rows if row['status'] != 'up_to_date']
    if any(row['task'] in _POWER_OFF_TASKS for row in needed):
        findings.advise(_POWER_OFF_ADVICE)
    severities = []
    for row in rows:
        words, advice = _TASKS[row['task']][4:]
        severity = ('ok' if row['status'] == 'up_to_date'
                    else 'action_required' if row['safety'] and row['status'] == 'due_now' else 'warn')
        severities.append(severity)
        if row['reason'] == 'not_recorded':
            message = f'The {words} has no record, so it counts as due now.'
        else:
            state = {'due_now': 'is due now', 'due_soon': 'is due soon', 'up_to_date': 'is up to date'}[row['status']]
            message = (f"The {words} {state}: {row['days_since']:g} days ago, with an interval of "
                       f"{row['interval_days']:g} days.")
        findings.judge(row['task'], severity, message, advice)
    missing = [row['task'] for row in rows if row['reason'] == 'not_recorded']
    if missing:
        findings.advise('Write down the date of every task when it is done.')
    if not needed:
        findings.advise('Nothing is due. Keep the GFCI test monthly, and the backups outside the audio host.')
    severity = _worst(severities)
    lists = {state: [row for row in rows if row['status'] == state] for state in _DUE_STATES}
    verdict = ('safety_task_due' if severity == 'action_required' else 'maintenance_due' if lists['due_now']
               else 'maintenance_due_soon' if lists['due_soon'] else 'up_to_date')
    return _report('maintenance_schedule', findings, severity=severity, verdict=verdict, **lists, not_recorded=missing,
                   inputs=inputs)


# ---- audit ---------------------------------------------------------------------------------------
_KINDS = {'acoustic_drift': assess_acoustic_drift, 'maintenance_schedule': plan_maintenance_schedule}
_FLAGS = ('applied', 'live_sound_changed')
_STRUCTURE_FIELDS = ('schema_version', 'kind', 'inputs', 'safety_note')
_FIGURE_FIELDS = ('metrics', 'metrics_not_compared', *_DUE_STATES, 'not_recorded')
_REDO = 'Do not use this result; make a new one from the inputs.'


def _differences(expected, claimed, path):
    """Yields what is wrong with ``claimed``."""
    if isinstance(expected, dict):
        if not isinstance(claimed, dict):
            yield f'{path}: is not an object.'
            return
        if any(key not in expected for key in claimed):
            yield f'{path}: has an unknown field.'
        for key, value in expected.items():
            if key in claimed:
                yield from _differences(value, claimed[key], f'{path}.{key}')
            else:
                yield f'{path}.{key}: is missing.'
    elif isinstance(expected, list):
        if not isinstance(claimed, (list, tuple)) or len(claimed) != len(expected):
            yield f'{path}: is not a list of {len(expected)} entries.'
            return
        for index, (value, item) in enumerate(zip(expected, claimed)):
            yield from _differences(value, item, f'{path}[{index}]')
    elif type(expected) is float:           # JSON writers can turn 85.0 into 85
        if type(claimed) not in (int, float) or not math.isclose(expected, claimed, rel_tol=RELATIVE_TOLERANCE):
            yield f'{path}: does not match the recomputed {expected:.6g}.'
    elif type(claimed) is not type(expected) or claimed != expected:
        yield f'{path}: does not match what the inputs give.'


def _hidden_risks(expected, claimed):
    """A claimed severity that is better than what the inputs give."""
    severity = claimed.get('severity')
    rank = SEVERITIES.index(severity) if isinstance(severity, str) and severity in SEVERITIES else -1
    if rank < SEVERITIES.index(expected['severity']):
        risks = ' '.join(expected['violations'] or expected['warnings'])
        yield f"the inputs give the severity {expected['severity']}, which the result does not state. {risks}".rstrip()


def _audit(payload, findings, facts):
    if type(payload) is not dict:
        raise MaintenanceAdvisorError("the audit payload: must be an object with 'inputs' and 'result'")
    _walk(payload, 'payload', MAX_NODES)
    given = _object(payload, 'payload', ('inputs', 'result'))
    inputs, result = (_required(given, name, 'payload') for name in ('inputs', 'result'))
    if type(result) is not dict or not result:
        raise MaintenanceAdvisorError('the result: must be an object from one of the functions of this module')
    nodes = _walk(result, 'result', MAX_NODES)
    findings.add('read_only', [
        ('fail', f'{path[:200]}: must be false; this advisor never changes anything.',
         'Find out what was changed, and go back to the last safe configuration.')
        for path in dict.fromkeys([*(f'result.{flag}' for flag in _FLAGS if flag not in result),
                                   *(path for path, key, value in nodes if key in _FLAGS and value is not False)])
    ][:MAX_LISTED], 'The result states that nothing was applied.')

    kind = _choice(result.get('kind'), 'kind', tuple(_KINDS))
    facts['audited_kind'] = kind
    expected = _KINDS[kind](inputs)
    facts['recomputed_severity'], facts['recomputed_verdict'] = expected['severity'], expected['verdict']

    texts = {'structure': [], 'figures': [], 'verdict': list(_hidden_risks(expected, result))}
    if any(key not in expected for key in result):
        texts['structure'].append('result: has an unknown field.')
    for key, value in expected.items():
        if key in _FLAGS:
            continue
        name = 'structure' if key in _STRUCTURE_FIELDS else 'figures' if key in _FIGURE_FIELDS else 'verdict'
        texts[name] += _differences(value, result[key], key) if key in result else [f'{key}: is missing.']
    found = {}
    for name, items in texts.items():
        found[name] = [('fail', text, _REDO) for text in items[:MAX_LISTED]]
        if len(items) > MAX_LISTED:
            found[name].append(('fail', f'{name}: {len(items) - MAX_LISTED} more differences.', _REDO))
    # A stated risk is an honest result, so it is passed on as a warning.
    found['verdict'] += [('warn', f'Stated risk: {text}', None)
                         for text in (*expected['violations'], *expected['warnings'])]
    for name, message in (('structure', 'The result is complete and belongs to its inputs.'),
                          ('figures', 'The figures agree with the inputs.'),
                          ('verdict', 'The verdict and the advice agree with the inputs.')):
        findings.add(name, found[name], message)
    for advice in expected['recommendations']:
        findings.advise(advice)


def audit_maintenance_plan(payload):
    """Check a result of ``assess_acoustic_drift`` or ``plan_maintenance_schedule``.

    The payload is ``{'inputs': <the payload of that function>, 'result': <its result>}`` and nothing else. The whole
    result is worked out again from ``inputs``. A field that is missing, unknown or different fails, and so does a
    result that says anywhere that something was applied.

    ``ok`` says that the result is genuine, **not** that the system is healthy: an honest result that requires action is
    ``ok`` with warnings. ``recomputed_severity`` and ``recomputed_verdict`` are those of the drift or the schedule
    itself, or None if they could not be worked out.

    This never raises: what cannot be read is a violation, and the checks that could not be made are ``skipped``.
    """
    findings = _Findings()
    facts = {'audited_kind': None, 'recomputed_severity': None, 'recomputed_verdict': None}
    try:
        _audit(payload, findings, facts)
    except Exception as error:  # fail closed: an input nobody thought of is unsafe, not a crash
        reason = (error.message if isinstance(error, MaintenanceAdvisorError)
                  else f'the result could not be read completely ({type(error).__name__})')
        done = {check['name'] for check in findings.checks}
        if 'structure' in done:             # a check broke off halfway; start again with the reason alone
            findings, done = _Findings(), set()
        findings.add('structure', [('fail', reason, _REDO)], '')
        for name in AUDIT_CHECKS[1:]:
            if name not in done:
                findings.skip(name, 'The result could not be evaluated.')
    findings.checks.sort(key=lambda check: AUDIT_CHECKS.index(check['name']))
    return _report('audit', findings, **facts)
