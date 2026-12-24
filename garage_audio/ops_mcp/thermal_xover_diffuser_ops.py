"""Rack heat, passive crossovers and diffusers as ops tools, in both modes (stdlib only).

Like maintenance_cabling_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is
stored: everything is computed from the arguments. The engines (``rack_thermal_advisor``, ``passive_crossover_advisor``,
``diffuser_advisor``) enforce every limit; this module translates refusals and checks once more that no result is marked
as applied.

``safe`` follows the verdict of the engine: it is false if action is required, and true for a warning, which can also mean
that something is not known, such as the size of a cabinet. The engines pass an honest report of a bad plan as genuine;
``safe`` of an audit also needs the plan in it to be safe.
"""
import contextlib

from .. import diffuser_advisor, passive_crossover_advisor, rack_thermal_advisor
from .acoustics_ops import PLAN_ONLY
from .errors import OpsError
from .field_advisor_ops import _applied, _same
from .loudness_ops import _refuse
from .maintenance_cabling_ops import NOT_COMPUTABLE, _claim, _failed_audit, _finite, _passed

ERRORS = (rack_thermal_advisor.RackThermalAdvisorError, passive_crossover_advisor.PassiveCrossoverAdvisorError,
          diffuser_advisor.DiffuserAdvisorError)
FACTS = ('recomputed_severity', 'recomputed_verdict')


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engines. Their code stays in the details, as ``reason``."""
    try:
        yield
    except ERRORS as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None
    except (ArithmeticError, ValueError):  # such as the logarithm of a value that was rounded to 0
        raise OpsError('invalid_argument', NOT_COMPUTABLE, reason='not_computable') from None


# ---- what counts as safe -------------------------------------------------------------------
def _safe(result):
    """All three engines use one scale. Severity and verdict must both be those of a result that is no failure."""
    return _passed(result) and (result['severity'], result['verdict']) in (('ok', 'suitable'), ('warn', 'improve'))


def _panel_safe(result):
    """A panel that could fall from the ceiling is never safe, whatever else the result says."""
    return _safe(result) and result['ceiling_mounting_unsafe'] is False


SAFE = {'heat_load': _safe, 'ventilation': _safe, 'tweeter_cap': _safe, 'network': _safe, 'qrd': _panel_safe,
        'skyline': _panel_safe}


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


def _audit(plan, kinds, engine, function):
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
        report, safe = _failed_audit(error, engine, FACTS), False
    _refuse(_applied(report))
    return {'ok': True, 'safe': safe, 'audit': report, **PLAN_ONLY}


# ---- rack heat -----------------------------------------------------------------------------
def rack_thermal_heat_load(ctx, args):
    """A cabinet that overheats when closed is a result here: ``safe`` is false, and ``heat_load.violations`` says why."""
    return _run('heat_load', rack_thermal_advisor.evaluate_rack_heat_load, args)


def rack_thermal_ventilation(ctx, args):
    """Too little air is a result here: ``safe`` is false, and ``ventilation.violations`` says why."""
    return _run('ventilation', rack_thermal_advisor.plan_cabinet_ventilation, args)


def rack_thermal_audit(ctx, args):
    return _audit(args['plan'], {'rack_heat_load': 'heat_load', 'cabinet_ventilation': 'ventilation'},
                  rack_thermal_advisor, 'audit_rack_thermal_plan')


# ---- passive crossover ---------------------------------------------------------------------
def passive_crossover_tweeter_cap(ctx, args):
    """A capacitor that does not protect is a result here: ``safe`` is false, and ``tweeter_cap.violations`` says why."""
    return _run('tweeter_cap', passive_crossover_advisor.size_tweeter_protection_cap, args)


def passive_crossover_network(ctx, args):
    """A crossover below the tweeter floor or a boost is a result here: ``safe`` is false, and there are no parts."""
    return _run('network', passive_crossover_advisor.design_passive_network, args)


def passive_crossover_audit(ctx, args):
    return _audit(args['plan'], {'tweeter_protection_cap': 'tweeter_cap', 'passive_network': 'network'},
                  passive_crossover_advisor, 'audit_passive_network')


# ---- diffusers -----------------------------------------------------------------------------
def diffuser_qrd_design(ctx, args):
    """A panel that must not be built or hung so is a result here: ``safe`` is false, and ``qrd.violations`` says why."""
    return _run('qrd', diffuser_advisor.design_qrd_diffuser, args)


def diffuser_skyline_design(ctx, args):
    """A panel that must not be built or hung so is a result here: ``safe`` is false, and ``skyline.violations`` says why."""
    return _run('skyline', diffuser_advisor.design_skyline_diffuser, args)


def diffuser_audit(ctx, args):
    return _audit(args['plan'], {'qrd_diffuser': 'qrd', 'skyline_diffuser': 'skyline'}, diffuser_advisor,
                  'audit_diffuser_plan')
