"""Hardware shopping lists and CamillaDSP configuration checks as ops tools, in both modes (stdlib only).

Like spatial_advisor_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, nothing is bought and
nothing is stored: everything is computed from the arguments. The engines (``bom_advisor``, ``dsp_linter``) enforce every
limit; this module translates refusals and checks once more that no result is marked as applied.

``safe`` follows the verdict of the engine, and is stricter in two places. A hardware plan with a warning about tweeter
protection or ground-fault protection is not safe, although the parts fit together. The response of a chain has no
verdict, so it is safe only if everything in it was evaluated and no output is above 0 dB.
"""
import contextlib

from .. import bom_advisor, dsp_linter
from .acoustics_ops import PLAN_ONLY
from .errors import OpsError
from .field_advisor_ops import _applied, _same
from .loudness_ops import _refuse

ERRORS = (bom_advisor.BomAdvisorError, dsp_linter.DspLinterError)
PROTECTION_CHECKS = ('tweeter_protection', 'electrical_safety')     # a warning of these is not safe


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engines. Their code stays in the details, as ``reason``."""
    try:
        yield
    except ERRORS as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


# ---- what counts as safe -------------------------------------------------------------------
def _bom_safe(result):
    return result['ok'] is True and result['status'] in ('pass', 'warn') and all(
        check['status'] in ('pass', 'skipped') for check in result['checks'] if check['name'] in PROTECTION_CHECKS)


def _lint_safe(result):
    return result['ok'] is True and result['safe'] is True and result['verdict'] in ('pass', 'warn')


def _response_safe(result):
    return result['ok'] is True and result['complete'] is True and all(
        channel['peak_gain_db'] <= dsp_linter.GAIN_TOLERANCE_DB for channel in result['channels'])


def _diff_safe(result):
    """About the new configuration. Whether it is louder than the old one is ``diff.safer_or_equal``."""
    return result['ok'] is True and result['verdict'] in ('pass', 'warn') and result['after_verdict'] in ('pass', 'warn')


SAFE = {'compatibility': _bom_safe, 'budget': _bom_safe, 'lint': _lint_safe, 'response': _response_safe, 'diff': _diff_safe}


def _answer(name, result):
    return {'ok': True, 'safe': SAFE[name](result), name: result, **PLAN_ONLY}


def _checked(name, result):
    _refuse(_applied(result))
    return _answer(name, result)


# ---- hardware ------------------------------------------------------------------------------
def bom_compatibility(ctx, args):
    """Parts that do not fit are a result here: ``safe`` is false, and ``compatibility.violations`` says why."""
    with _engine():
        result = bom_advisor.validate_signal_chain(args)
    return _checked('compatibility', result)


def bom_budget(ctx, args):
    """A list that is too dear or incomplete is a result here: ``safe`` is false, and ``budget.violations`` says why."""
    with _engine():
        result = bom_advisor.evaluate_bom_budget(args)
    return _checked('budget', result)


def _unwrap(plan):
    """The engine result in the whole answer of a tool. A changed answer stays as it is, and fails the audit."""
    for name in ('compatibility', 'budget'):
        inner = plan.get(name)
        if isinstance(inner, dict) and _same(plan, _answer(name, inner)):
            return inner
    return plan


def _claim(plan):
    """What the engine audits: kind, inputs and result. A result has the first two in it."""
    if 'result' in plan or 'kind' not in plan:
        return plan
    return {'kind': plan['kind'], 'inputs': plan.get('inputs'), 'result': plan}


def _failed_audit(error):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the plan could not be audited ({type(error).__name__})'
    return {'schema_version': bom_advisor.SCHEMA_VERSION, 'kind': 'audit', 'applied': False, 'live_sound_changed': False,
            'ok': False, 'status': 'fail', 'audited_kind': None, 'recomputed_status': None,
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'reason': message}
                       for name in bom_advisor.AUDIT_CHECKS],
            'recommendations': ['Do not use this result; make a new one from the real inputs.'],
            'warnings': [], 'violations': [message], 'safety_note': bom_advisor.SAFETY_NOTE}


def bom_audit(ctx, args):
    """The engine passes an honest report of a bad plan, as genuine. ``safe`` also needs the plan itself to be safe."""
    plan = args['plan']
    try:
        try:
            plan = _claim(_unwrap(plan))
        except Exception:  # an answer nobody thought of: the engine says what is wrong with it
            pass
        report = bom_advisor.audit_bom_plan(plan)
        # Only a genuine result is looked at: its checks are then those that the inputs give.
        safe = (report['ok'] is True and report['status'] in ('pass', 'warn')
                and report['recomputed_status'] in ('pass', 'warn') and _bom_safe(plan['result']))
    except Exception as error:  # the engine never raises; if it does, fail closed
        report, safe = _failed_audit(error), False
    _refuse(_applied(report))
    return {'ok': True, 'safe': safe, 'audit': report, **PLAN_ONLY}


# ---- DSP configurations --------------------------------------------------------------------
def _options(args, *names):
    return {name: value for name, value in args.items() if name not in names}


def dsp_lint(ctx, args):
    """A dangerous or unreadable configuration is a result here: ``safe`` is false, and ``lint.violations`` says why."""
    with _engine():
        result = dsp_linter.lint_dsp_config(args['config'], **_options(args, 'config'))
    return _checked('lint', result)


def dsp_response(ctx, args):
    """Without a verdict of the engine. An unreadable configuration has no response, so it is refused."""
    with _engine():
        result = dsp_linter.analyze_chain_response(args['config'], **_options(args, 'config'))
    return _checked('response', result)


def dsp_diff(ctx, args):
    with _engine():
        result = dsp_linter.diff_dsp_configs(args['before_config'], args['after_config'],
                                             **_options(args, 'before_config', 'after_config'))
    return _checked('diff', result)
