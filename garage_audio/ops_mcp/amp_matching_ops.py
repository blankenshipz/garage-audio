"""Amplifier matching, speaker impedance and cable loss as ops tools, in both modes (stdlib only).

Like limiter_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. The engine (``amp_matching``) enforces every limit; this module translates
refusals, names the unknown field inside an amplifier, a speaker or a cable, and checks once more that no result is
marked as applied.
"""
import contextlib

from .. import amp_matching
from .acoustics_ops import PLAN_ONLY, _given
from .errors import OpsError
from .loudness_ops import _refuse

EVALUATE_OPTIONS = ('wiring', 'speakers_per_string', 'cable', 'distance_m', 'target_spl_db', 'crest_factor_db',
                    'room_gain_db')
CABLE_OPTIONS = ('length_unit', 'conductor_material', 'load_impedance_ohm', 'load_min_impedance_ohm',
                 'load_max_impedance_ohm', 'amp_damping_factor', 'damping_reference_ohm', 'amp_output_impedance_ohm',
                 'target_loss_db', 'target_resistance_pct')


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except amp_matching.AmpMatchingError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _applied(result):
    """``applied`` must be there, and must be False in every part of the result."""
    stack, marks = [result], [result.get('applied')]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            marks.append(item.get('applied', False))
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
    return [] if all(mark is False for mark in marks) else ['applied']


# ---- the open objects ----------------------------------------------------------------------
def _check_fields(value, names, path):
    """The schema leaves these objects open. The engine checks the values, and refuses a list or an object as one."""
    if not isinstance(value, dict):
        raise OpsError('invalid_argument', f'{path}: must be an object')
    for name, item in value.items():
        if name not in names:
            raise OpsError('invalid_argument', f"{path}.{str(name)[:40]}: unknown field; allowed: {', '.join(names)}",
                           reason='unknown_field')
        if isinstance(item, bool):
            raise OpsError('invalid_argument', f'{path}.{name}: must not be true or false')


def _check_system(args):
    _check_fields(args['amplifier'], amp_matching.AMPLIFIER_FIELDS, 'amplifier')
    speakers = args['speakers']
    if not isinstance(speakers, list) or not speakers:
        raise OpsError('invalid_argument', 'speakers: must be a list of at least one speaker')
    for index, speaker in enumerate(speakers):
        _check_fields(speaker, amp_matching.SPEAKER_FIELDS, f'speakers[{index}]')
    if 'cable' in args:
        _check_fields(args['cable'], amp_matching.CABLE_FIELDS, 'cable')


# ---- tools ---------------------------------------------------------------------------------
def evaluate(ctx, args):
    """An overload is a result here: ``safe`` is false, and ``evaluation.violations`` says why."""
    _check_system(args)
    with _engine():
        evaluation = amp_matching.evaluate_amp_matching(args['amplifier'], args['speakers'],
                                                        **_given(args, EVALUATE_OPTIONS))
    _refuse(_applied(evaluation))
    return {'ok': True, 'safe': evaluation['verdict'] != 'fail', 'evaluation': evaluation, **PLAN_ONLY}


def cable_loss(ctx, args):
    """A cable that is far too thin is a result here, with ``safe`` false."""
    with _engine():
        result = amp_matching.calculate_cable_loss(args['awg'], args['length'], **_given(args, CABLE_OPTIONS))
    _refuse(_applied(result))
    return {'ok': True, 'safe': result['verdict'] != 'fail', 'cable_loss': result, **PLAN_ONLY}


def _failed_audit(error):
    """The report for an audit that broke off, in the form of the engine. What was not checked is not safe."""
    message = f'the plan could not be audited ({type(error).__name__})'
    return {'schema_version': amp_matching.SCHEMA_VERSION, 'applied': False, 'ok': False, 'verdict': 'fail',
            'checks': [{'name': name, 'status': 'fail' if name == 'structure' else 'skipped', 'message': message}
                       for name in amp_matching.CHECKS],
            'violations': [message], 'warnings': [],
            'recommendations': ['Correct the plan and audit it again before connecting anything.']}


def audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``audit.ok`` that of the plan."""
    try:
        report = amp_matching.audit_amp_matching_plan(args['plan'])
    except Exception as error:  # the engine never raises; if it does, fail closed
        report = _failed_audit(error)
    _refuse(_applied(report))
    return {'ok': True, 'safe': report['ok'], 'audit': report, **PLAN_ONLY}
