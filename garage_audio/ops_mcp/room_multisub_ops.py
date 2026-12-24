"""Room decay, treatment advice and multi-subwoofer alignment as ops tools, in both modes (stdlib only).

Like acoustics_ops.py: no sound, no contact with the dashboard or CamillaDSP. Nothing is stored either: everything is
computed from the arguments. The engines (``room_decay``, ``multisub_optimizer``) enforce every limit; this module picks
the kind of input, translates refusals and checks once more that no advice or plan leaves it with a boost.
"""
import contextlib

from .. import multisub_optimizer, room_decay
from .acoustics_ops import PLAN_ONLY, ROOM, _given, _invalid
from .errors import OpsError
from .history_ops import EQ_POLICY

DECAY_POLICY = {**EQ_POLICY, 'max_recommended_eq_gain_db': room_decay.MAX_RECOMMENDED_EQ_GAIN_DB}
# The three kinds of input of room_decay_analyze: name, required arguments, optional ones.
DECAY_INPUTS = (('impulse_response', ('samples', 'sample_rate_hz'), ()), ('octave_bands', ('bands',), ('broadband',)),
                ('room_dimensions', ROOM, ('surface',)))
SYNTHETIC = ('preset', 'dimensions_m', 'subs_m', 'seats_m', 'rt60_s', 'freqs_hz')


def _unsafe(message, **details):
    return OpsError('unsafe_parameter', message, safety_limit=True, **details)


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the two engines. The code of the engine stays in the details, as ``reason``."""
    try:
        yield
    except (room_decay.RoomDecayError, multisub_optimizer.MultisubError) as error:
        if error.code == 'unsafe_plan':
            raise _unsafe(str(error)) from None
        reason = {} if error.code == 'invalid_argument' else {'reason': error.code}
        raise OpsError('invalid_argument', str(error), **reason) from None


# ---- room decay ----------------------------------------------------------------------------
def _decay_input(args):
    """The one kind of input that the arguments describe."""
    given = [kind for kind in DECAY_INPUTS if _given(args, kind[1] + kind[2])]
    if len(given) != 1:
        raise _invalid('give exactly one kind of input: samples with sample_rate_hz, or bands, or length_m, width_m and '
                       'height_m')
    name, required, _ = given[0]
    missing = [key for key in required if key not in args]
    if missing:
        raise _invalid(f"{', '.join(missing)}: required for this kind of input")
    return name


def decay_analyze(ctx, args):
    kind, options = _decay_input(args), _given(args, ('room_type',))
    with _engine():
        if kind == 'impulse_response':
            profile = room_decay.analyze_decay(args['samples'], args['sample_rate_hz'], **options)
        elif kind == 'octave_bands':
            profile = room_decay.analyze_band_rt60(args['bands'], **_given(args, ('broadband',)), **options)
        else:
            profile = room_decay.estimate_room_decay(*(args[name] for name in ROOM), **_given(args, ('surface',)),
                                                     **options)
    return {'ok': True, 'input': kind, 'profile': profile, **DECAY_POLICY, **PLAN_ONLY}


def _estimated(data, where, room_type):
    """One side of a comparison. Room dimensions become an estimate; the engine reads everything else itself."""
    if not _given(data, ROOM):
        return data
    unknown = set(data) - {*ROOM, 'surface', 'room_type'}
    if unknown:
        raise _invalid(f'{where}: room dimensions can only be combined with surface and room_type')
    return room_decay.estimate_room_decay(*(data.get(name) for name in ROOM), surface=data.get('surface'),
                                          room_type=room_type)


def decay_compare(ctx, args):
    before, after = args['before'], args['after']
    # As in the engine, both sides are judged for one room type: the given one, or else that of before.
    inner = before['profile'] if isinstance(before.get('profile'), dict) else before
    room_type = next((value for value in (args.get('room_type'), inner.get('room_type')) if value is not None),
                     room_decay.DEFAULT_ROOM_TYPE)
    with _engine():
        comparison = room_decay.compare_decay_profiles(
            _estimated(before, 'before', room_type), _estimated(after, 'after', room_type), room_type=room_type)
    return {'ok': True, 'comparison': comparison, **DECAY_POLICY, **PLAN_ONLY}


def decay_treatment(ctx, args):
    with _engine():
        advice = room_decay.recommend_treatments(args.get('profile'), **_given(args, (*ROOM, 'surface', 'room_type')))
    gains = [advice['max_recommended_eq_gain_db'], DECAY_POLICY['max_recommended_eq_gain_db']]
    for item in advice['dsp_cut_only_candidates']:
        gains += [item['max_gain_db'], *item['suggested_gain_db']]
    # The last check. It fails only if the advisor is wrong.
    if gains[0] != 0 or max(gains) > 0:
        raise _unsafe('The advice contained an EQ boost, so it is not returned')
    return {'ok': True, 'advice': advice, **DECAY_POLICY, **PLAN_ONLY}


# ---- subwoofers ----------------------------------------------------------------------------
def _responses(args):
    """The responses of every sub at every seat, given or calculated for a room."""
    room = _given(args, SYNTHETIC)
    if ('responses' in args) == bool(room):
        raise _invalid('give either responses, or a room: preset, or dimensions_m with subs_m and seats_m')
    return args['responses'] if 'responses' in args else multisub_optimizer.generate_synthetic_room_responses(**room)


def _broken_limits(plan):
    """What in a calculated plan is outside the speaker-safety limits. The engine has its own audit; this one does not
    depend on it."""
    low, high = multisub_optimizer.DELAY_MS
    found = []
    for sub in plan['subwoofers']:
        highpass = sub['subsonic_hpf']
        if not low <= sub['delay_ms'] <= high:
            found.append('delay_ms')
        if not sub['trim_db'] <= 0:
            found.append('trim_db')
        if sub['port_tuning_hz'] is not None and not (
                highpass and highpass['freq_hz'] >= multisub_optimizer.SUBSONIC_MIN_HZ):
            found.append('subsonic_hpf')
    if not all(band['gain_db'] <= 0 for bands in (plan['shared_peq'], *(sub['peq'] for sub in plan['subwoofers']))
               for band in bands):
        found.append('gain_db')
    if plan['applied'] is not False or plan['camilladsp']['applied'] is not False:
        found.append('applied')
    return found


def multisub_optimize(ctx, args):
    with _engine():
        plan = multisub_optimizer.optimize_multisub(
            _responses(args), **_given(args, ('max_peq', 'ported_tuning_hz', 'sample_rate_hz')))
    broken = _broken_limits(plan)
    if broken or not plan['safety']['safe']:
        raise _unsafe('The plan broke a safety limit, so it is not returned', broken_limits=broken)
    return {'ok': True, 'plan': plan, **EQ_POLICY, **PLAN_ONLY}


def multisub_simulate(ctx, args):
    """The engine audits the alignment first; one outside the limits is refused, not simulated."""
    with _engine():
        simulation = multisub_optimizer.simulate_multisub_response(
            _responses(args), args.get('alignment'), **_given(args, ('shared_peq', 'sample_rate_hz')))
    return {'ok': True, 'aligned': 'alignment' in args or bool(args.get('shared_peq')), 'simulation': simulation,
            **EQ_POLICY, **PLAN_ONLY}


def multisub_audit(ctx, args):
    """An unsafe plan is a result here, not a refusal: ``safe`` is false and ``violations`` says why."""
    report = multisub_optimizer.audit_multisub_plan(args['plan'], ported_tuning_hz=args.get('ported_tuning_hz'))
    return {**report, 'ok': True, **PLAN_ONLY}
