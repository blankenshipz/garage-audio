"""AC circuit budget, power-on order and hum diagnosis as ops tools, in both modes (stdlib only).

Like treatment_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, nothing is switched and
nothing is stored: everything is computed from the arguments. The engine (``power_grounding_advisor``) enforces every
limit, also inside a load or a proposed fix; this module translates refusals and checks once more that no result is
marked as applied and that none recommends an action against the safety earth or ground-fault protection.
"""
import contextlib

from .. import power_grounding_advisor
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

BUDGET_OPTIONS = tuple(name for name in power_grounding_advisor.BUDGET_FIELDS if name != 'loads')
DIAGNOSE_OPTIONS = tuple(name for name in power_grounding_advisor.GROUND_LOOP_FIELDS if name != 'interconnect')


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except power_grounding_advisor.PowerGroundingError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _applied(result):
    """Both marks must be there, and must be False wherever they are."""
    stack, broken = [result], [name for name in ('applied', 'live_sound_changed') if name not in result]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            broken += [name for name in ('applied', 'live_sound_changed') if item.get(name, False) is not False]
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return broken


def _hazardous(result):
    """Whatever was asked, the advice itself must be safe."""
    return ['recommendations'] if any(map(power_grounding_advisor.screen_action, result['recommendations'])) else []


# ---- tools ---------------------------------------------------------------------------------
def budget(ctx, args):
    """An overloaded circuit is a result here: ``safe`` is false, and ``budget.violations`` says why."""
    with _engine():
        result = power_grounding_advisor.evaluate_circuit_budget(args['loads'], **_given(args, BUDGET_OPTIONS))
    _refuse(_applied(result) + _hazardous(result))
    return {'ok': True, 'safe': result['verdict'] != 'fail', 'budget': result, **PLAN_ONLY}


def diagnose(ctx, args):
    """A dangerous proposed fix is a result here: ``safe`` is false, and ``diagnosis.critical_violations`` says why."""
    with _engine():
        result = power_grounding_advisor.diagnose_ground_loop(args['interconnect'], **_given(args, DIAGNOSE_OPTIONS))
    _refuse(_applied(result) + _hazardous(result))
    return {'ok': True, 'safe': result['verdict'] != 'fail', 'diagnosis': result, **PLAN_ONLY}


def _failed_audit(error):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the plan could not be audited ({type(error).__name__})'
    return {'schema_version': power_grounding_advisor.SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False,
            'ok': True, 'safe': False, 'verdict': 'fail', 'recalculated': None,
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
                       for name in power_grounding_advisor.CHECKS],
            'violations': [message], 'warnings': [],
            'recommendations': ['Correct the plan and audit it again before plugging anything in.'],
            'safety_note': power_grounding_advisor.SAFETY_NOTE}


def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``safe`` that of the plan."""
    try:
        report = power_grounding_advisor.audit_power_plan(args['plan'])
    except Exception as error:  # the engine never raises; if it does, fail closed
        report = _failed_audit(error)
    _refuse(_applied(report) + _hazardous(report))
    return {'ok': True, 'safe': report['verdict'] != 'fail', 'audit': report, **PLAN_ONLY}
