"""Speaker and listening seat placement as ops tools, in both modes (stdlib only).

Like measurement_qa_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engine (``placement_advisor``) enforces every limit; this module translates
refusals and checks once more that no result is marked as applied and that every proposed placement passes the audit.
"""
import contextlib

from .. import placement_advisor
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

EVALUATE_OPTIONS = ('rt60_s', 'preferred_angle_deg')
OPTIMIZE_OPTIONS = ('min_wall_clearance_m', 'max_front_wall_m', 'ear_height_m', 'speaker_height_m', 'preferred_angle_deg',
                    'rt60_s', 'max_candidates', 'top_n')


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except placement_advisor.PlacementAdvisorError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _applied(result):
    return [] if result['applied'] is False else ['applied']


def evaluate(ctx, args):
    """A poor placement is a result here: the score, the warnings and the recommendations say so."""
    with _engine():
        evaluation = placement_advisor.evaluate_placement(args['room'], args['speakers'], args['listener'],
                                                          **_given(args, EVALUATE_OPTIONS))
    _refuse(_applied(evaluation))
    return {'ok': True, 'evaluation': evaluation, **PLAN_ONLY}


def optimize(ctx, args):
    """The audit runs on the result here. It fails only if the engine is wrong."""
    with _engine():
        optimization = placement_advisor.optimize_placement(args['room'], **_given(args, OPTIMIZE_OPTIONS))
    checks = placement_advisor.audit_placement_plan(optimization)['checks']
    _refuse(_applied(optimization) + [check['name'] for check in checks if not check['ok']])
    return {'ok': True, 'optimization': optimization, **PLAN_ONLY}


def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``audit.ok`` that of the plan."""
    report = placement_advisor.audit_placement_plan(args['plan'])
    _refuse(_applied(report))
    return {'ok': True, 'safe': report['ok'], 'audit': report, **PLAN_ONLY}
