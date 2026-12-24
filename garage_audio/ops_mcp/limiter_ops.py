"""Speaker protection and limiter calibration as ops tools, in both modes (stdlib only).

Like placement_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engine (``limiter_advisor``) enforces every limit; this module translates
refusals, reads a plan for the simulation more strictly than the engine, and checks once more that no result is marked as
applied and that every designed plan passes the audit.
"""
import contextlib

from .. import limiter_advisor
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

DESIGN_OPTIONS = tuple(limiter_advisor.DESIGN_OPTIONS.values())
# What may stand next to the plan in a result of ``limiter_design`` or of the command line.
WRAPPER = {'ok', 'plan', 'audit', 'presets', *PLAN_ONLY}
# A complete plan, for the names of its fields and which of them are true or false. The filters of the preview have names
# of their own, and the simulation does not use them: that part is left to the audit.
SHAPE = {**limiter_advisor.design_limiter_plan(driver_preset='garage_pa_10', amp_power_w=400, amp_gain_db=32),
         'camilladsp_preview': None}


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except limiter_advisor.LimiterAdvisorError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', str(error), **reason) from None


def _applied(*results):
    return [] if all(result['applied'] is False for result in results) else ['applied']


# ---- a plan for the simulation -------------------------------------------------------------
# The engine reads the fields it needs and ignores the others, so a misspelled one would go unnoticed.
def _invalid_plan(path, message):
    return OpsError('invalid_argument', f'{path}: {message}', reason='invalid_plan')


def _known(value, names, path):
    unknown = sorted(str(name)[:40] for name in set(value) - set(names))
    if unknown:
        raise _invalid_plan(path, f'unknown field(s) {unknown[:10]}')


def _check_fields(value, shape, path='plan'):
    if isinstance(value, dict) and isinstance(shape, dict):
        _known(value, shape, path)
        for name, item in value.items():
            _check_fields(item, shape[name], f'{path}.{name}')
    elif isinstance(value, list) and isinstance(shape, list):
        for index, item in enumerate(value):
            _check_fields(item, shape[0], f'{path}[{index}]')
    elif isinstance(value, bool) and not isinstance(shape, bool):
        raise _invalid_plan(path, 'must not be true or false')


def _check_plan(plan):
    """Refuse what cannot be read reliably. A plan that is only unsafe passes: the simulation shows what it does."""
    inner = plan
    if isinstance(plan.get('plan'), dict) and 'parameters' not in plan:  # as the engine unwraps it
        _known(plan, WRAPPER, 'plan')
        inner = plan['plan']
    _check_fields(inner, SHAPE)
    checks = {check['name']: check['ok'] for check in limiter_advisor.audit_limiter_plan(plan)['checks']}
    if not checks['finite_numbers']:
        raise _invalid_plan('plan', 'has a value that is not a finite number, or is too large or nested too deeply')


# ---- tools ---------------------------------------------------------------------------------
def design(ctx, args):
    """The audit runs on the result here. It fails only if the engine is wrong."""
    presets = {}
    if args.get('list_presets'):
        presets = {'presets': {name: dict(preset) for name, preset in limiter_advisor.DRIVER_PRESETS.items()}}
        if len(args) == 1:
            return {'ok': True, **presets, **PLAN_ONLY}
    with _engine():
        plan = limiter_advisor.design_limiter_plan(**_given(args, DESIGN_OPTIONS))
    report = limiter_advisor.audit_limiter_plan(plan)
    _refuse(_applied(plan, plan['camilladsp_preview'], report)
            + [check['name'] for check in report['checks'] if not check['ok']])
    return {'ok': True, 'plan': plan, 'audit': report, **presets, **PLAN_ONLY}


def simulate(ctx, args):
    """An overloaded driver is a result here: ``safe`` is false, and ``safety_checks`` says which limit is broken."""
    if 'plan' in args:
        _check_plan(args['plan'])
    with _engine():
        simulation = limiter_advisor.simulate_protection_margin(**args)
    _refuse(_applied(simulation, simulation['plan_audit']))
    checks = {'thermal': simulation['thermal']['within_rating'], 'peak': simulation['peak']['within_limit'],
              'amplifier': not simulation['amplifier']['clips'], 'excursion': simulation['excursion']['protected'],
              'plan_audit': simulation['plan_audit']['ok']}
    return {'ok': True, 'safe': all(checks.values()), 'safety_checks': checks, 'simulation': simulation, **PLAN_ONLY}


def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``audit.ok`` that of the plan."""
    report = limiter_advisor.audit_limiter_plan(args['plan'], args.get('digital_drive_dbfs'))
    _refuse(_applied(report))
    return {'ok': True, 'safe': report['ok'], 'audit': report, **PLAN_ONLY}
