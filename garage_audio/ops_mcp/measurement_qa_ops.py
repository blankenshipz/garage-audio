"""Microphone calibration, sweep quality and session repeatability audits as ops tools, in both modes (stdlib only).

Like sync_gain_ops.py: no sound, no contact with the dashboard, CamillaDSP or a sound device, and nothing is stored:
everything is computed from the arguments. No file is opened, and a path in place of the text of a calibration file is
refused. The engine (``measurement_qa``) judges the values: what fails an audit is a result here, not a refusal, also a
sweep above the playback ceiling. This module translates refusals and checks that no report is marked as applied.
"""
import contextlib
import re

from .. import measurement_qa
from .acoustics_ops import PLAN_ONLY, _given, _invalid
from .errors import OpsError
from .loudness_ops import _refuse

SWEEP_FIELDS = (*measurement_qa.SWEEP_OPTIONS, 'bands', 'label')
STD_WARN_DB, STD_FAIL_DB = OUTLIER_WARN_DB, OUTLIER_FAIL_DB = measurement_qa.SPREAD_DB
LIMITS = {'std_warn_db': STD_WARN_DB, 'std_fail_db': STD_FAIL_DB,
          'outlier_warn_db': OUTLIER_WARN_DB, 'outlier_fail_db': OUTLIER_FAIL_DB}
# A single line that starts like a path, but not like a // comment, or is one word that ends like the name of a
# calibration file. Text of several lines never matches, whatever its line ends.
PATH = re.compile(r'(?:/(?!/\s)|[~\\]|\.\.?[/\\]|[a-z]:[/\\]|file:)[^\r\n]*|\S+\.(?:txt|cal)', re.IGNORECASE)


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the engine. Its code stays in the details, as ``reason``."""
    try:
        yield
    except measurement_qa.MeasurementQAError as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', error.message, **reason) from None


def _result(report, **extra):
    """``ok`` is that of the call, ``safe`` that of the report. The last check fails only if the engine is wrong."""
    _refuse([] if report['applied'] is False else ['applied'])
    return {'ok': True, 'safe': report['ok'], 'report': report, **extra, **PLAN_ONLY}


def _calibration_text(args):
    """The inline text. The refusals do not repeat it."""
    text = args['calibration_text']
    if PATH.fullmatch(text.strip()):
        raise _invalid('calibration_text: pass the text of the calibration file, not a path or file name')
    if len(text.encode()) > measurement_qa.MAX_INPUT_BYTES:
        raise _invalid(f'calibration_text: larger than {measurement_qa.MAX_INPUT_BYTES} bytes')
    return text


def calibration_audit(ctx, args):
    if ('calibration_text' in args) == ('points' in args):
        raise _invalid('give exactly one of calibration_text and points')
    if not args.get('source_name', '').isprintable():
        raise _invalid('source_name: must be printable text')
    calibration = args['points'] if 'points' in args else _calibration_text(args)
    with _engine():
        report = measurement_qa.audit_calibration_file(calibration, **_given(args, ('expected_orientation',)))
    return _result(report, **_given(args, ('source_name',)))


def sweep_audit(ctx, args):
    fields = _given(args, SWEEP_FIELDS)
    if ('sweep' in args) == bool(fields):
        raise _invalid('give either sweep or the single values (playback_level_dbfs, peak_input_dbfs and so on), not both')
    with _engine():
        report = measurement_qa.audit_sweep_quality(args.get('sweep', fields))
    return _result(report)


def session_audit(ctx, args):
    for name, limit in (('max_std_db', STD_FAIL_DB), ('outlier_db', OUTLIER_FAIL_DB)):
        if args.get(name, limit) != limit:
            raise _invalid(f'{name}: the limits are fixed by the engine and cannot be changed: standard deviation warning '
                           f'above {STD_WARN_DB} dB, failure above {STD_FAIL_DB} dB; distance from the median warning above '
                           f'{OUTLIER_WARN_DB} dB, failure above {OUTLIER_FAIL_DB} dB')
    if 'calibration_report' in args and 'calibration_text' in args:
        raise _invalid('give at most one of calibration_report and calibration_text')
    if 'expected_orientation' in args and 'calibration_text' not in args:
        raise _invalid('expected_orientation: needs calibration_text')
    calibration = args.get('calibration_report')
    if calibration is not None:
        calibration = calibration.get('report', calibration)  # the whole result of mic_calibration_audit, or its report
        # Reports of the other two audits have a verdict too, so the engine would take them for a calibration.
        if not isinstance(calibration, dict) or 'safety_violation' in calibration:
            raise _invalid('calibration_report: must be a result of mic_calibration_audit, or the report in it')
    with _engine():
        if 'calibration_text' in args:
            calibration = measurement_qa.audit_calibration_file(_calibration_text(args),
                                                                **_given(args, ('expected_orientation',)))
        report = measurement_qa.audit_measurement_session(args['sweeps'], calibration_report=calibration)
    return _result(report, limits=dict(LIMITS))
