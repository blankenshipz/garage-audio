"""Multi-zone sync, zone calibration, gain staging and the DAC channel matrix as ops tools, in both modes (stdlib only).

Like loudness_ops.py: no sound, no contact with the dashboard, CamillaDSP or Snapcast, and nothing is stored: everything
is computed from the arguments. The engines (``zone_sync``, ``gain_staging``) enforce every limit; this module translates
refusals and checks once more that no plan leaves it marked as applied or against the safety audit of its engine.
"""
import contextlib

from .. import gain_staging, zone_sync
from .acoustics_ops import PLAN_ONLY, _given, _invalid
from .errors import OpsError
from .history_ops import EQ_POLICY
from .loudness_ops import _refuse

ANALYSIS_FIELDS = ('dac_preset', 'dac_max_vrms', 'dac_max_dbu', 'dac_dynamic_range_db', 'digital_trim_db',
                   'limiter_ceiling_db', 'analog_pad_db', 'amp_input_sensitivity_vrms', 'amp_gain_db',
                   'speaker_sensitivity_db_1w1m', 'speaker_impedance_ohm', 'distance_m')
MATRIX_FIELDS = ('topology', 'dac_channels', 'channel_map', 'channel_trims_db', 'index_base', 'multi_zone_count',
                 'tweeter_hpf_hz')
# The check of the gain staging audit that fails when the DAC overdrives the amplifier. That is a result, with advice in
# the recommendations. Any other failed check means that the analysis itself is wrong.
SYSTEM_CHECKS = ('amp_clipping',)


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the two engines. The code of the engine stays in the details, as ``reason``."""
    try:
        yield
    except (zone_sync.ZoneSyncError, gain_staging.GainStagingError) as error:
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', str(error), **reason) from None


# ---- the last check ------------------------------------------------------------------------
# It fails only if an engine is wrong. The audit runs again here: what a plan says about its own safety does not count.
def _applied(plan):
    return [] if plan['applied'] is False else ['applied']


def _checked_sync(plan):
    checks = zone_sync.audit_zone_sync_plan(plan)['checks']
    _refuse(_applied(plan) + [name for name, passed in checks.items() if not passed])
    return plan


def _checked_gain(plan, results=()):
    checks = gain_staging.audit_gain_staging_plan(plan)['checks']
    _refuse(_applied(plan) + [check['name'] for check in checks if not check['ok'] and check['name'] not in results])
    return plan


# ---- zone sync -----------------------------------------------------------------------------
def sync_plan(ctx, args):
    demo = args.get('preset_demo', False)
    if demo == ('zones' in args):
        raise _invalid('give exactly one of zones and preset_demo (true)')
    with _engine():
        plan = zone_sync.plan_zone_sync(zone_sync.demo_zone_sync_zones() if demo else args['zones'],
                                        **_given(args, ('mode', 'adjacent_pairs', 'sample_rate_hz')))
    return {'ok': True, 'plan': _checked_sync(plan), **EQ_POLICY, **PLAN_ONLY}


def sync_calibrate(ctx, args):
    """Drift and too few trials are warnings of the calibration, not refusals."""
    with _engine():
        calibration = zone_sync.calibrate_zone_offsets(args['reference_zone'], args['measurements'],
                                                       **_given(args, ('unit', 'sample_rate_hz')))
    return {'ok': True, 'calibration': _checked_sync(calibration), **EQ_POLICY, **PLAN_ONLY}


def sync_audit(ctx, args):
    """An unsafe plan is a result here, not a refusal. ``ok`` is that of the call, ``audit.ok`` that of the plan."""
    audit = zone_sync.audit_zone_sync_plan(args['plan'])
    return {'ok': True, 'safe': audit['ok'], 'audit': audit, **PLAN_ONLY}


# ---- gain staging --------------------------------------------------------------------------
def gain_analyze(ctx, args):
    """A DAC that overdrives the amplifier is a result here: the warnings and the recommendations say so."""
    with _engine():
        analysis = gain_staging.analyze_gain_staging(**_given(args, ANALYSIS_FIELDS))
    return {'ok': True, 'analysis': _checked_gain(analysis, SYSTEM_CHECKS), **EQ_POLICY, **PLAN_ONLY}


def channel_matrix(ctx, args):
    """``ok`` is always true: a matrix that does not pass the audit is refused, not returned."""
    with _engine():
        matrix = gain_staging.plan_channel_matrix(**_given(args, MATRIX_FIELDS))
    return {'ok': True, 'matrix': _checked_gain(matrix), **EQ_POLICY, **PLAN_ONLY}


def gain_audit(ctx, args):
    """An unsafe plan is a result here, as in ``sync_audit``."""
    audit = gain_staging.audit_gain_staging_plan(args['plan'])
    return {'ok': True, 'safe': audit['ok'], 'audit': audit, **PLAN_ONLY}
