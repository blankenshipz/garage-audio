"""Speaker enclosures, port tuning and excursion as ops tools, in both modes (stdlib only).

Like amp_matching_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engine (``enclosure_advisor``) enforces every limit, also inside a driver,
a port or a candidate; this module translates refusals and checks once more that no result is marked as applied and that
no ported design comes back without its subsonic high-pass filter.
"""
import contextlib

from .. import enclosure_advisor
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

DESIGN_OPTIONS = enclosure_advisor.PLAN_FIELDS


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except enclosure_advisor.EnclosureAdvisorError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _applied(result):
    """Both marks must be there, and must be False."""
    return [name for name in ('applied', 'live_sound_changed') if result.get(name) is not False]


# ---- tools ---------------------------------------------------------------------------------
def design(ctx, args):
    """An unsafe cabinet is a result here: ``safe`` is false, and ``design.violations`` says why."""
    with _engine():
        result = enclosure_advisor.design_enclosure(**_given(args, DESIGN_OPTIONS))
    unprotected = result['alignment'] == 'ported' and result['subsonic_hpf_hz'] is None
    _refuse(_applied(result) + (['subsonic_filter'] if unprotected else []))
    return {'ok': True, 'safe': result['verdict'] != 'fail', 'design': result, **PLAN_ONLY}


def compare(ctx, args):
    """``safe`` is false only if no candidate is safe; an unsafe one is ranked last."""
    with _engine():
        result = enclosure_advisor.compare_enclosures(args['candidates'], **_given(args, ('goal',)))
    _refuse(_applied(result))
    return {'ok': True, 'safe': result['best'] is not None, 'comparison': result, **PLAN_ONLY}


def _failed_audit(error):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the plan could not be audited ({type(error).__name__})'
    return {'schema_version': enclosure_advisor.SCHEMA_VERSION, 'applied': False, 'live_sound_changed': False, 'ok': True,
            'safe': False, 'verdict': 'fail', 'recalculated': None,
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
                       for name in enclosure_advisor.CHECKS],
            'violations': [message], 'warnings': [],
            'recommendations': ['Correct the plan and audit it again before building anything.'],
            'safety_note': enclosure_advisor.SAFETY_NOTE}


def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``safe`` that of the plan."""
    try:
        report = enclosure_advisor.audit_enclosure_plan(args['plan'])
    except Exception as error:  # the engine never raises; if it does, fail closed
        report = _failed_audit(error)
    _refuse(_applied(report))
    return {'ok': True, 'safe': report['verdict'] != 'fail', 'audit': report, **PLAN_ONLY}
