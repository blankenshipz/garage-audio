"""Room treatment and acoustic panels as ops tools, in both modes (stdlib only).

Like enclosure_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engine (``treatment_planner``) enforces every limit, also inside the room,
a panel or a bass trap; this module translates refusals and checks once more that no result is marked as applied.
"""
import contextlib

from .. import treatment_planner
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

POROUS_OPTIONS = ('flow_resistivity_pa_s_m2', 'preset', 'air_gap_mm', 'frequencies_hz')
PLAN_OPTIONS = tuple(name for name in treatment_planner.PLAN_FIELDS if name != 'room_dimensions_m')


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except treatment_planner.TreatmentPlannerError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _applied(result):
    """``applied`` must be there, and both marks must be False wherever they are. The engine has no other mark."""
    stack, broken = [result], [] if 'applied' in result else ['applied']
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            broken += [name for name in ('applied', 'live_sound_changed') if item.get(name, False) is not False]
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return broken


# ---- tools ---------------------------------------------------------------------------------
def porous(ctx, args):
    """A panel alone has no check that fails, only warnings; ``safe`` follows the verdict like that of the other tools."""
    with _engine():
        result = treatment_planner.calculate_porous_absorption(args['thickness_mm'], **_given(args, POROUS_OPTIONS))
    _refuse(_applied(result))
    return {'ok': True, 'safe': result['verdict'] != 'fail', 'porous': result, **PLAN_ONLY}


def plan(ctx, args):
    """An unsafe treatment is a result here: ``safe`` is false, and ``plan.violations`` says why."""
    with _engine():
        result = treatment_planner.plan_room_treatment(args['room_dimensions_m'], **_given(args, PLAN_OPTIONS))
    _refuse(_applied(result))
    return {'ok': True, 'safe': result['verdict'] != 'fail', 'plan': result, **PLAN_ONLY}


def _failed_audit(error):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the plan could not be audited ({type(error).__name__})'
    return {'schema_version': treatment_planner.SCHEMA_VERSION, 'applied': False, 'ok': False, 'verdict': 'fail',
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
                       for name in treatment_planner.CHECKS],
            'violations': [message], 'warnings': [],
            'recommendations': ['Correct the plan and audit it again before building anything.']}


def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``audit.ok`` that of the plan."""
    try:
        report = treatment_planner.audit_treatment_plan(args['plan'])
    except Exception as error:  # the engine never raises; if it does, fail closed
        report = _failed_audit(error)
    _refuse(_applied(report))
    return {'ok': True, 'safe': report['verdict'] != 'fail', 'audit': report, **PLAN_ONLY}
