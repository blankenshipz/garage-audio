"""Cut-only loudness compensation and the SPL and headroom budget as ops tools, in both modes (stdlib only).

Like room_multisub_ops.py: no sound, no contact with the dashboard or CamillaDSP, and nothing is stored: everything is
computed from the arguments. The engine (``loudness_planner``) enforces every limit; this module translates refusals and
checks once more that no plan leaves it with a boost, a filter outside the limits or a ceiling above full scale.
"""
import contextlib

from .. import loudness_planner
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .history_ops import EQ_POLICY

CONTOUR_FIELDS, BUDGET_FIELDS = loudness_planner.CONTOUR_FIELDS, loudness_planner.BUDGET_FIELDS
# Checks of the engine's audit that fail when the system cannot play the target cleanly. That is a result, with advice in
# the guidance of the budget. Any other failed check means that the plan itself is wrong.
SYSTEM_CHECKS = ('headroom', 'clipping', 'thermal')


def _unsafe(message, **details):
    return OpsError('unsafe_parameter', message, safety_limit=True, **details)


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except loudness_planner.LoudnessError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', str(error), **reason) from None


# ---- the last check ------------------------------------------------------------------------
# It fails only if the engine is wrong, and does not depend on the engine's own audit. The comparisons are written so that
# NaN fails them.
def _broken_contour(contour):
    """What in a calculated contour is outside the speaker-safety limits."""
    preview, (low, high) = contour['camilladsp_preview'], loudness_planner.FILTER_Q
    shown = [item['parameters'] for item in preview['filters'].values()]
    found = []
    if not all(level <= 0 for level in (*contour['curve_db'], *contour['predicted_db'], contour['max_gain_db'],
                                        *(band['gain_db'] for band in contour['filters']),
                                        *(band['gain'] for band in shown))):
        found.append('gain_db')
    if not all(low <= band['q'] <= (high if band['type'] == 'Peaking' else loudness_planner.SHELF_MAX_Q)
               for band in (*contour['filters'], *shown)):
        found.append('q')
    if contour['applied'] is not False or preview['applied'] is not False:
        found.append('applied')
    return found


def _broken_budget(budget):
    return [name for name in ('limiter_threshold_dbfs', 'safe_volume_trim_dbfs') if not budget[name] <= 0]


def _refuse(broken):
    if broken:
        raise _unsafe('The plan broke a safety limit, so it is not returned', broken_limits=list(dict.fromkeys(broken)))


# ---- tools ---------------------------------------------------------------------------------
def contour_plan(ctx, args):
    with _engine():
        contour = loudness_planner.compute_cut_only_loudness_curve(
            **{'listening_spl_db': loudness_planner.DEFAULT_LISTENING_SPL_DB, **_given(args, CONTOUR_FIELDS)})
    _refuse(_broken_contour(contour))
    return {'ok': True, 'contour': contour, **EQ_POLICY, **PLAN_ONLY}


def headroom_budget(ctx, args):
    """A target that the system cannot reach is a result here: the risk flags and the guidance say so."""
    with _engine():
        budget = loudness_planner.compute_spl_budget(**_given(args, BUDGET_FIELDS))
    _refuse(_broken_budget(budget))
    return {'ok': True, 'budget': budget, **EQ_POLICY, **PLAN_ONLY}


def listening_plan(ctx, args):
    """``safe`` is false if the system cannot play the target cleanly. A plan that is wrong in itself is refused."""
    with _engine():
        plan = loudness_planner.plan_safe_listening(args.get('preset'), **_given(args, CONTOUR_FIELDS + BUDGET_FIELDS))
    broken = _broken_contour(plan['loudness']) + _broken_budget(plan['budget'])
    if plan['applied'] is not False:
        broken.append('applied')
    _refuse(broken + [name for name, passed in plan['safety']['checks'].items()
                      if not passed and name not in SYSTEM_CHECKS])
    return {'ok': True, 'safe': plan['safety']['safe'], 'plan': plan, **EQ_POLICY, **PLAN_ONLY}


def plan_audit(ctx, args):
    """An unsafe plan is a result here, not a refusal: ``safe`` is false and ``violations`` says why."""
    return {**loudness_planner.audit_loudness_plan(args['plan']), 'ok': True, **PLAN_ONLY}
