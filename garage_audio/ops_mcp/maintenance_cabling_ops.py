"""Maintenance, cabling and profile comparison as ops tools, in both modes (stdlib only).

Like bom_linter_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engines (``maintenance_advisor``, ``cabling_advisor``,
``profile_diff_advisor``) enforce every limit; this module translates refusals and checks once more that no result is
marked as applied.

``safe`` follows the verdict of the engine: it is false if action is required or a migration is blocked, and true for a
warning. The engines pass an honest report of a bad plan as genuine; ``safe`` of an audit also needs the plan in it to be
safe.
"""
import contextlib
import math

from .. import cabling_advisor, maintenance_advisor, profile_diff_advisor
from .acoustics_ops import PLAN_ONLY
from .errors import OpsError
from .field_advisor_ops import _applied, _same
from .loudness_ops import _refuse

ERRORS = (maintenance_advisor.MaintenanceAdvisorError, cabling_advisor.CablingAdvisorError,
          profile_diff_advisor.ProfileDiffAdvisorError)
NOT_COMPUTABLE = 'the values are too extreme to calculate with'


def _finite(value):
    """Whether a result has no NaN or infinity in it, which JSON cannot hold."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, float) and not math.isfinite(item):
            return False
    return True


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engines. Their code stays in the details, as ``reason``."""
    try:
        yield
    except ERRORS as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None
    except (ArithmeticError, ValueError):  # such as the logarithm of a frequency next to 0
        raise OpsError('invalid_argument', NOT_COMPUTABLE, reason='not_computable') from None


# ---- what counts as safe -------------------------------------------------------------------
def _passed(result):
    return result['ok'] is True and result['status'] in ('pass', 'warn')


def _severity_safe(result):
    """Drift, schedule and cables. The verdict must be one that the engine gives for a severity that is no failure."""
    return _passed(result) and result['severity'] in ('ok', 'warn') and result['verdict'] in (
        'healthy', 'monitor', 'maintenance_due', 'maintenance_due_soon', 'up_to_date', 'suitable', 'improve')


def _diff_safe(result):
    return _passed(result) and result['migration_verdict'] in ('safe_upgrade', 'review_changes')


def _migration_safe(result):
    return _diff_safe(result) and result['blocked'] is False and result['verdict'] in ('pass', 'review')


SAFE = {'drift': _severity_safe, 'schedule': _severity_safe, 'speaker_run': _severity_safe,
        'interconnect_run': _severity_safe, 'diff': _diff_safe, 'migration': _migration_safe}


def _answer(name, result):
    return {'ok': True, 'safe': SAFE[name](result), name: result, **PLAN_ONLY}


def _run(name, function, args):
    with _engine():
        result = function(args)
        if not _finite(result):
            raise OpsError('invalid_argument', NOT_COMPUTABLE, reason='not_computable')
    _refuse(_applied(result))
    return _answer(name, result)


# ---- audits --------------------------------------------------------------------------------
def _unwrap(plan, names):
    """The engine result in the whole answer of a tool. A changed answer stays as it is, and fails the audit."""
    for name in names:
        inner = plan.get(name)
        if isinstance(inner, dict) and _same(plan, _answer(name, inner)):
            return inner
    return plan


def _claim(plan):
    """What the engines audit: inputs and result. A result has its inputs in it."""
    if 'result' in plan or 'kind' not in plan:
        return plan
    return {'inputs': plan.get('inputs'), 'result': plan}


def _failed_audit(error, engine, facts):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the result could not be audited ({type(error).__name__})'
    return {'schema_version': engine.SCHEMA_VERSION, 'kind': 'audit', 'applied': False, 'live_sound_changed': False,
            'ok': False, 'status': 'fail', 'audited_kind': None, **dict.fromkeys(facts),
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
                       for name in engine.AUDIT_CHECKS],
            'recommendations': ['Do not use this result; make a new one from the inputs.'],
            'warnings': [], 'violations': [message], 'safety_note': engine.SAFETY_NOTE}


def _audit(plan, kinds, engine, function, facts):
    """An unsafe plan is a result here, not a refusal. ``kinds`` has the name in SAFE for each kind of the engine."""
    try:
        try:
            plan = _claim(_unwrap(plan, kinds.values()))
        except Exception:  # an answer nobody thought of: the engine says what is wrong with it
            pass
        report = getattr(engine, function)(plan)
        # Only a genuine result is looked at: its verdict is then the one that the inputs give.
        safe = _passed(report) and SAFE[kinds[report['audited_kind']]](plan['result'])
    except Exception as error:  # the engines never raise; if one does, fail closed
        report, safe = _failed_audit(error, engine, facts), False
    _refuse(_applied(report))
    return {'ok': True, 'safe': safe, 'audit': report, **PLAN_ONLY}


# ---- maintenance ---------------------------------------------------------------------------
def maintenance_drift(ctx, args):
    """A drift that needs action is a result here: ``safe`` is false, and ``drift.violations`` says why."""
    return _run('drift', maintenance_advisor.assess_acoustic_drift, args)


def maintenance_schedule(ctx, args):
    """A safety task that is due is a result here: ``safe`` is false, and ``schedule.violations`` says why."""
    return _run('schedule', maintenance_advisor.plan_maintenance_schedule, args)


def maintenance_audit(ctx, args):
    return _audit(args['plan'], {'acoustic_drift': 'drift', 'maintenance_schedule': 'schedule'}, maintenance_advisor,
                  'audit_maintenance_plan', ('recomputed_severity', 'recomputed_verdict'))


# ---- cabling -------------------------------------------------------------------------------
def cabling_speaker_run(ctx, args):
    """A cable that must not be used is a result here: ``safe`` is false, and ``speaker_run.violations`` says why."""
    return _run('speaker_run', cabling_advisor.evaluate_speaker_run, args)


def cabling_interconnect_run(ctx, args):
    """Too much treble loss or hum risk is a result here: ``safe`` is false, and ``interconnect_run.violations`` says why."""
    return _run('interconnect_run', cabling_advisor.evaluate_interconnect_run, args)


def cabling_audit(ctx, args):
    return _audit(args['plan'], {'speaker_run': 'speaker_run', 'interconnect_run': 'interconnect_run'}, cabling_advisor,
                  'audit_cabling_plan', ('recomputed_severity', 'recomputed_verdict'))


# ---- profiles ------------------------------------------------------------------------------
def profile_diff_compare(ctx, args):
    """A lost protection is a result here: ``safe`` is false, and ``diff.blocking_regressions`` says why."""
    return _run('diff', profile_diff_advisor.diff_audio_profiles, args)


def profile_diff_migration_plan(ctx, args):
    """A blocked migration is a result here: ``safe`` is false, and ``migration.steps`` is empty."""
    return _run('migration', profile_diff_advisor.plan_safe_migration, args)


def profile_diff_audit(ctx, args):
    return _audit(args['plan'], {'profile_diff': 'diff', 'migration_plan': 'migration'}, profile_diff_advisor,
                  'audit_profile_diff', ('recomputed_status', 'recomputed_migration_verdict'))
