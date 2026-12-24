"""Speaker coverage, stereo imaging and phase diagnostics as ops tools, in both modes (stdlib only).

Like field_advisor_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engines (``coverage_advisor``, ``imaging_advisor``, ``phase_advisor``)
enforce every limit; this module translates refusals and checks once more that no result is marked as applied and that
no trim or gain is a boost.

``safe`` follows the verdict of the engine. An audit has the ``safe`` of its engine: for coverage that includes the
layout itself, for imaging it means that the report is genuine, and for phase also that no cancellation is left.
"""
import contextlib

from .. import coverage_advisor, imaging_advisor, phase_advisor
from .acoustics_ops import PLAN_ONLY
from .errors import OpsError
from .field_advisor_ops import _same
from .loudness_ops import _refuse

ERRORS = (coverage_advisor.CoverageAdvisorError, imaging_advisor.ImagingAdvisorError)
MARKS = ('applied', 'live_sound_changed')


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engines. Their code stays in the details, as ``reason``."""
    try:
        yield
    except ERRORS as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _phase(function, args):
    """The phase engine never raises: it reports bad input as ``ok`` false with ``errors``, which is a refusal here."""
    result = function(args)
    if result['ok'] is not True:
        raise OpsError('invalid_argument', '; '.join(result['errors']))
    return result


def _is_gain(name):
    return isinstance(name, str) and (name.endswith('trim_db') or name.endswith('_db') and 'gain' in name.split('_'))


def _applied(result):
    """Both marks must be there, and must be False wherever they are. No trim or gain may be above 0, nor one in a map."""
    stack, broken = [(result, None)], [name for name in MARKS if name not in result]
    while stack:
        item, gain = stack.pop()
        if isinstance(item, dict):
            broken += [name for name in MARKS if item.get(name, False) is not False]
            stack.extend((value, name if _is_gain(name) else gain) for name, value in item.items())
        elif isinstance(item, (list, tuple)):
            stack.extend((value, gain) for value in item)
        elif gain and isinstance(item, (int, float)) and not item <= 0:  # NaN fails the comparison
            broken.append(gain)
    return broken


# ---- what counts as safe -------------------------------------------------------------------
def _coverage_safe(result):
    return result['ok'] is True and result['verdict'] in ('pass', 'warn')


def _reflections_safe(result):
    return result['verdict'] in ('well_controlled', 'early_reflections_present')


def _symmetry_safe(result):
    return result['verdict'] in ('symmetric', 'slightly_asymmetric')


def _summation_safe(result):
    """No cancellation, and no tweeter without a high-pass, which the engine only warns about."""
    given = result['inputs']
    unprotected = (given['pair'] == 'biamp' and given['crossover_topology'] == 'none'
                   and given['tweeter_hpf_hz'] is None)
    return result['ok'] is True and result['verdict'] in ('aligned', 'partial_loss') and not unprotected


def _group_delay_safe(result):
    """No audible group delay, and no measured dip that is a cancellation."""
    return (result['ok'] is True and result['verdict'] in ('below_threshold', 'not_evaluated')
            and all(dip['classification'] != 'non_minimum_phase' for dip in result['measured_dips'] or ()))


def _audit_safe(result):
    return result['ok'] is True and result.get('safe', True) is True


SAFE = {'coverage': _coverage_safe, 'map': _coverage_safe, 'reflections': _reflections_safe, 'symmetry': _symmetry_safe,
        'summation': _summation_safe, 'group_delay': _group_delay_safe, 'audit': _audit_safe}


def _answer(name, result):
    return {'ok': True, 'safe': SAFE[name](result), name: result, **PLAN_ONLY}


def _checked(name, result):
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


def _failed_audit(error, engine):
    """The report for an audit that broke off, with the checks in the form of the engine. Unchecked is not safe."""
    message = f'the result could not be audited ({type(error).__name__})'
    facts = {}
    if engine is coverage_advisor:
        facts = {'evaluation_verdict': None, 'checks': [
            {'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
            for name in engine.CHECKS]}
    elif engine is imaging_advisor:
        facts = {'checks': {name: {'ok': False, 'message': message} for name in engine.CHECKS}}
    return {'schema_version': engine.SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': False,
            'safe': False, 'status': 'fail', 'verdict': 'fail', **facts, 'violations': [message], 'warnings': [],
            'recommendations': ['Do not use this result; make a new one from the measured values.']}


def _audit(plan, names, engine, function):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``safe`` that of the plan."""
    try:
        try:
            plan = _unwrap(plan, names)
        except Exception:  # an answer nobody thought of: the engine says what is wrong with it
            pass
        report = getattr(engine, function)(plan)
        _audit_safe(report)
    except Exception as error:  # the engines never raise; if one does, fail closed
        report = _failed_audit(error, engine)
    return _checked('audit', report)


# ---- coverage ------------------------------------------------------------------------------
def coverage_evaluate(ctx, args):
    """A layout that fails is a result here: ``safe`` is false, and ``coverage.violations`` says why."""
    with _engine():
        result = coverage_advisor.evaluate_coverage(args)
    return _checked('coverage', result)


def coverage_map(ctx, args):
    """Dead spots are only warnings. ``safe`` is false for a speaker that is mounted dangerously."""
    with _engine():
        result = coverage_advisor.build_coverage_map(args)
    return _checked('map', result)


def coverage_audit(ctx, args):
    return _audit(args['plan'], ('coverage',), coverage_advisor, 'audit_coverage_plan')


# ---- stereo imaging ------------------------------------------------------------------------
def imaging_mirror_points(ctx, args):
    """Strong reflections within 5 ms are a result here: ``safe`` is false, and ``reflections.prioritized`` says where."""
    with _engine():
        result = imaging_advisor.analyze_early_reflections(args)
    return _checked('reflections', result)


def imaging_comb_filter(ctx, args):
    """Channels that differ much are a result here: ``safe`` is false, and ``symmetry.warnings`` says why."""
    with _engine():
        result = imaging_advisor.evaluate_stereo_symmetry(args)
    return _checked('symmetry', result)


def imaging_audit(ctx, args):
    return _audit(args['plan'], ('reflections', 'symmetry'), imaging_advisor, 'audit_imaging_plan')


# ---- phase ---------------------------------------------------------------------------------
def phase_crossover_align(ctx, args):
    """``safe`` is about the configuration as given, not about ``summation.recommended``."""
    return _checked('summation', _phase(phase_advisor.evaluate_polarity_and_summation, args))


def phase_group_delay(ctx, args):
    return _checked('group_delay', _phase(phase_advisor.analyze_group_delay, args))


def phase_audit(ctx, args):
    return _audit(args['plan'], ('summation', 'group_delay'), phase_advisor, 'audit_phase_plan')
