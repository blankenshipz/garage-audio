"""Blind listening tests, garage climate and shop noise as ops tools, in both modes (stdlib only).

Like power_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engines (``listening_test_advisor``, ``environment_advisor``,
``noise_floor_advisor``) enforce every limit; this module translates refusals and checks once more that no result is
marked as applied and that no trim is a boost.

An audit of the last two engines passes an honest report of a dangerous garage, as genuine. ``safe`` is stricter here:
it is true only if the audited result is genuine and what it describes has no failed check either.
"""
import contextlib

from .. import environment_advisor, listening_test_advisor, noise_floor_advisor
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

ERRORS = (listening_test_advisor.ListeningTestAdvisorError, environment_advisor.EnvironmentAdvisorError,
          noise_floor_advisor.NoiseFloorAdvisorError)
PLAN_OPTIONS = ('test_type', 'trials', 'alpha', 'target_power', 'expected_accuracy', 'seed', 'listening_spl_dba',
                'clip_seconds', 'rest_seconds', 'configs')
MATCH_OPTIONS = ('tolerance_db', 'max_cut_db')
SCORE_OPTIONS = ('test_type', 'trials', 'correct', 'prefer_a', 'prefer_b', 'alpha')
CLIMATES = ('winter', 'summer', 'baseline', 'current')
EXPLANATIONS = {
    'air_acoustics': 'One climate against a baseline (compute_air_acoustics): what the air does to the sound. The equipment '
                     'was not assessed, so safe says nothing about switching it on; use environment_endurance_assess.',
    'season_comparison': 'Two climates against each other (compare_seasons), because two were given: the drift from the '
                         'first to the second, and whether the equipment may be switched on in each.'}


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engines. Their code stays in the details, as ``reason``."""
    try:
        yield
    except ERRORS as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _applied(result):
    """Both marks must be there, and must be False wherever they are. No trim may be above 0."""
    stack, broken = [result], [name for name in ('applied', 'live_sound_changed') if name not in result]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            broken += [name for name in ('applied', 'live_sound_changed') if item.get(name, False) is not False]
            broken += [name for name, value in item.items()
                       if name.endswith('trim_db') and isinstance(value, (int, float)) and not value <= 0]
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return broken


def _safe(result):
    """No failed check, and for an audit that recomputes the status of the garage, none there either."""
    return result['status'] in ('pass', 'warn') and result.get('recomputed_status', 'pass') in ('pass', 'warn')


def _answer(name, result):
    explanation = {'explanation': EXPLANATIONS[result['kind']]} if name == 'drift' else {}
    return {'ok': True, 'safe': _safe(result), name: result, **explanation, **PLAN_ONLY}


def _checked(name, result):
    _refuse(_applied(result))
    return _answer(name, result)


# ---- audits --------------------------------------------------------------------------------
def _same(left, right):
    """Equality that tells false from 0 and true from 1, also deeper down, unlike ``==``."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(map(_same, left, right))
    return left == right


def _unwrap(plan, names):
    """The engine result in the whole answer of a tool. A changed answer stays as it is, and fails the audit."""
    for name in names:
        inner = plan.get(name)
        if 'kind' not in plan and isinstance(inner, dict) and _same(plan, _answer(name, inner)):
            return inner
    return plan


def _failed_audit(error, engine, checks):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the result could not be audited ({type(error).__name__})'
    facts = {} if engine is listening_test_advisor else {
        'audited_kind': None, 'recomputed_status': None, 'safety_note': engine.SAFETY_NOTE}
    if engine is environment_advisor:
        facts['power_on_allowed'] = False
    return {'schema_version': engine.SCHEMA_VERSION, 'kind': 'audit', 'applied': False, 'live_sound_changed': False,
            'ok': False, 'status': 'fail', **facts,
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
                       for name in checks],
            'recommendations': ['Do not use this result; make a new one from the measured values.'],
            'warnings': [], 'violations': [message]}


def _audit(plan, names, engine, function, checks):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``safe`` that of the plan."""
    try:
        try:
            plan = _unwrap(plan, names)
        except Exception:  # an answer nobody thought of: the engine says what is wrong with it
            pass
        report = getattr(engine, function)(plan)
        _safe(report)
    except Exception as error:  # the engines never raise; if one does, fail closed
        report = _failed_audit(error, engine, checks)
    return _checked('audit', report)


# ---- blind listening tests -----------------------------------------------------------------
def abx_plan(ctx, args):
    """A session that is too loud or too long is a result here: ``safe`` is false, and ``plan.violations`` says why."""
    with _engine():
        result = listening_test_advisor.plan_listening_test(**_given(args, PLAN_OPTIONS))
    return _checked('plan', result)


def abx_score(ctx, args):
    """``safe`` only means that no check failed; what the answers show is ``evaluation.verdict``."""
    with _engine():
        result = listening_test_advisor.evaluate_listening_results(**_given(args, SCORE_OPTIONS))
    return _checked('evaluation', result)


def abx_level_match(ctx, args):
    """Levels that are too far apart are a result here: ``safe`` is false, and ``level_match.violations`` says why."""
    with _engine():
        result = listening_test_advisor.compute_level_match(args['configs'], **_given(args, MATCH_OPTIONS))
    return _checked('level_match', result)


def abx_audit(ctx, args):
    return _audit(args['plan'], ('plan', 'evaluation', 'level_match'), listening_test_advisor, 'audit_listening_test',
                  listening_test_advisor.CHECKS)


# ---- climate and endurance -----------------------------------------------------------------
def environment_drift(ctx, args):
    """Two climates are compared as seasons; one is compared with the baseline. ``explanation`` says which was done."""
    seasons = any(name in args for name in CLIMATES)
    with _engine():
        result = (environment_advisor.compare_seasons if seasons else environment_advisor.compute_air_acoustics)(args)
    return _checked('drift', result)


def environment_endurance(ctx, args):
    """Equipment that must stay off is a result here: ``safe`` and ``environment.power_on_allowed`` are false."""
    with _engine():
        result = environment_advisor.evaluate_environment(args)
    return _checked('environment', result)


def environment_audit(ctx, args):
    return _audit(args['plan'], ('drift', 'environment'), environment_advisor, 'audit_environment_plan',
                  environment_advisor.AUDIT_CHECKS)


# ---- noise and hearing ---------------------------------------------------------------------
def noise_floor(ctx, args):
    """Loud tools or too high a dose are a result here: ``safe`` is false, and ``noise.violations`` says why."""
    with _engine():
        result = noise_floor_advisor.evaluate_noise_floor(args)
    return _checked('noise', result)


def noise_exposure(ctx, args):
    """Too high a dose is a result here: ``safe`` is false, and ``exposure.violations`` says why."""
    with _engine():
        result = noise_floor_advisor.compute_session_exposure(args)
    return _checked('exposure', result)


def noise_audit(ctx, args):
    return _audit(args['plan'], ('noise', 'exposure'), noise_floor_advisor, 'audit_noise_plan',
                  noise_floor_advisor.AUDIT_CHECKS)
