"""Target curves, crossover plans and room acoustics as ops tools, in both modes (stdlib only).

Like automation_ops.py: no sound, no contact with the dashboard or CamillaDSP. Only the custom target curves are
stored, in the ``state_dir`` of this server; everything else is computed from the arguments. The engines
(``target_curves``, ``crossover_advisor``, ``room_acoustics``) enforce every limit; this module translates arguments
and errors, and holds the write lock of the ops server.
"""
import contextlib
from pathlib import Path

from .. import crossover_advisor, room_acoustics, target_curves
from . import bundles
from .errors import OpsError, SafetyError

SILENT = {'playback_started': False, 'live_sound_changed': False}
PLAN_ONLY = {'applied': False, **SILENT}
KINDS = ('all', 'builtin', 'custom')
# Codes of the engines that have a general name here. The code of the engine stays in the details, as ``reason``.
CODES = {'invalid_curve': 'invalid_argument', 'invalid_measurement': 'invalid_argument', 'unknown_target': 'not_found'}
ROOM = tuple(f'{name}_m' for name in room_acoustics.DIMENSIONS)
WALLS = ('front_wall_m', 'side_wall_m', 'floor_m', 'ceiling_m')
PLACEMENT = ('front_wall_m', 'side_wall_m', 'listener_from_front_m', 'sub_count')
PEQ_OPTIONS = ('max_bands', 'min_freq_hz', 'max_freq_hz', 'max_cut_db', 'min_peak_db', 'q_range', 'sample_rate_hz',
               'reference_level_db', 'tweeter_floor_hz')
CROSSOVER_OPTIONS = ('main_driver', 'tweeter_driver', 'sub_driver', 'requested_main_sub_hz', 'requested_tweeter_hz',
                     'slope', 'sample_rate_hz')
DISTANCES = ('main_distance_m', 'sub_distance_m')
ALIGNMENT_OPTIONS = ('speed_of_sound_mps', 'measured_phase_diff_deg')


def _state(ctx):
    return Path(ctx.config.state_dir)


def _invalid(message):
    return OpsError('invalid_argument', message)


def _unsafe(message, **limits):
    return SafetyError(message, safety_limit=True, **({'limits': limits} if limits else {}))


def _given(args, names):
    return {name: args[name] for name in names if name in args}


@contextlib.contextmanager
def _engine():
    """Translate the refusals of the three engines. No message has a path or repeats a private value."""
    try:
        yield
    except (target_curves.TargetCurveError, room_acoustics.RoomAcousticsError) as error:
        if error.code == 'safety_violation':
            raise _unsafe(str(error)) from None
        code = CODES.get(error.code, error.code)
        raise OpsError(code, str(error), **({} if code == error.code else {'reason': error.code})) from None
    except OSError as error:
        payload = target_curves.error_payload(error)
        raise OpsError(payload['code'], payload['message']) from None
    except ValueError as error:  # crossover_advisor has no class of its own
        raise _invalid(str(error)) from None


# ---- target curves -------------------------------------------------------------------------
def curves_list(ctx, args):
    kind = args.get('kind', 'all')
    with _engine():
        curves = target_curves.list_curves(_state(ctx))
    custom = sum(not curve['builtin'] for curve in curves)
    return {'ok': True, 'kind': kind, 'builtin_count': len(curves) - custom, 'custom_count': custom,
            'max_custom': target_curves.MAX_CURVES,
            'curves': [curve for curve in curves if kind == 'all' or curve['builtin'] == (kind == 'builtin')], **SILENT}


def curve_save(ctx, args):
    state = _state(ctx)
    with _engine():
        curve = target_curves.validate_curve(args['curve'])  # before the lock, which writes a file
        with bundles._exclusive(ctx):
            previous = next((old for old in target_curves.list_custom_curves(state) if old['id'] == curve['id']), None)
            saved = target_curves.save_curve(state, curve)
    return {'ok': True, 'created': previous is None, 'curve': saved, 'previous': previous, **SILENT}


def curve_delete(ctx, args):
    with _engine(), bundles._exclusive(ctx):
        return {'ok': True, 'deleted': target_curves.delete_curve(_state(ctx), args['curve_id']), **SILENT}


def _measurement(args):
    """The measurement object, given whole or as the two lists."""
    lists = _given(args, ('freqs_hz', 'db'))
    if ('measurement' in args) == bool(lists):
        raise _invalid('give either measurement, or freqs_hz and db')
    if lists and len(lists) != 2:
        raise _invalid('freqs_hz and db must be given together')
    return lists or args['measurement']


def peq_synthesize(ctx, args):
    if ('target_id' in args) == ('target_curve' in args):
        raise _invalid('give either target_id or target_curve')
    low, high = target_curves.GAIN_DB
    if not low <= args.get('max_cut_db', low) <= high:
        raise _unsafe(f'max_cut_db: must be below {high:g} and at least {low:g} dB; a band can only cut',
                      max_cut_db=[low, high])
    lowest = target_curves.TWEETER_FLOOR_HZ
    if args.get('tweeter_floor_hz', lowest) < lowest:
        raise _unsafe(f'tweeter_floor_hz: must be at least {lowest:g} Hz, the lowest tweeter protection floor',
                      tweeter_floor_hz=[lowest, target_curves.FREQ_HZ[1]])
    with _engine():
        freqs, levels = target_curves.load_measurement(_measurement(args))
        plan = target_curves.synthesize_cut_only_peq(
            freqs, levels, args.get('target_id', args.get('target_curve')), state_dir=_state(ctx),
            **_given(args, PEQ_OPTIONS))
    return {'ok': True, 'plan': plan, **PLAN_ONLY}


# ---- crossover -----------------------------------------------------------------------------
def _check_resonance(driver):
    """A tweeter that needs a higher floor than this system can set cannot be protected."""
    fs = driver.get('fs_hz') if isinstance(driver, dict) else None
    highest = crossover_advisor.TWEETER_HPF_MAX_HZ / crossover_advisor.TWEETER_FS_FACTOR
    if fs is not None and fs > highest:
        raise _unsafe(f'tweeter_driver.fs_hz: above {highest:g} Hz the high-pass would have to be above '
                      f'{crossover_advisor.TWEETER_HPF_MAX_HZ:g} Hz, the highest one allowed',
                      tweeter_highpass_hz=[crossover_advisor.TWEETER_HPF_FLOOR_HZ,
                                           crossover_advisor.TWEETER_HPF_MAX_HZ])


def crossover_generate(ctx, args):
    """A low tweeter request is raised to the floor by the engine, which says so in ``safety_enforced``."""
    distances, options = _given(args, DISTANCES), _given(args, ALIGNMENT_OPTIONS)
    if len(distances) == 1:
        raise _invalid('main_distance_m and sub_distance_m must be given together')
    if options and not distances:
        raise _invalid(f'{next(iter(options))}: only with main_distance_m and sub_distance_m')
    if distances and args['topology'] not in crossover_advisor.SUB_TOPOLOGIES:
        raise _invalid(f"main_distance_m and sub_distance_m: topology {args['topology']} has no subwoofer")
    _check_resonance(args.get('tweeter_driver'))
    alignment = None
    with _engine():
        plan = crossover_advisor.advise_crossover(args['topology'], **_given(args, CROSSOVER_OPTIONS))
        if distances:
            alignment = crossover_advisor.advise_subwoofer_alignment(
                *(distances[name] for name in DISTANCES), plan['crossovers']['main_sub_hz'], **options)
    audit = crossover_advisor.audit_crossover_plan(plan)
    # The last check. It fails only if the advisor is wrong.
    if not audit['safe'] or (alignment and min(alignment['total_delay_ms'].values()) < 0):
        raise _unsafe('The plan broke a safety limit, so it is not returned')
    return {'ok': True, 'plan': plan, 'audit': audit, 'subwoofer_alignment': alignment, **PLAN_ONLY}


def _inverted(plan, band):
    """Whether the Gain filters of a band invert it, or None if the plan does not show it."""
    filters, bands = plan.get('camilladsp_filters'), plan.get('bands')
    names = bands.get(band) if isinstance(bands, dict) else None
    if not isinstance(filters, dict) or not isinstance(names, list):
        return None
    count = 0
    for name in names:
        entry = filters.get(name) if isinstance(name, str) else None
        if isinstance(entry, dict) and entry.get('type') == 'Gain' and isinstance(entry.get('parameters'), dict):
            count += entry['parameters'].get('inverted') is True
    return count % 2 == 1


def _polarity(plan):
    """The filters against the polarity the plan itself recommends. The engine does not compare them."""
    junctions, found = plan.get('junctions'), []
    for junction in junctions.values() if isinstance(junctions, dict) else ():
        if not isinstance(junction, dict):
            continue
        band, advised = junction.get('polarity_band'), junction.get('recommended_polarity')
        if band not in ('tweeter', 'sub') or advised not in ('normal', 'inverted'):
            continue
        inverted = _inverted(plan, band)
        if inverted is not None:
            found.append({'band': band, 'recommended': advised, 'filters': 'inverted' if inverted else 'normal',
                          'matches': inverted == (advised == 'inverted')})
    return found


def crossover_audit(ctx, args):
    """An unsafe plan is a result here, not a refusal: ``safe`` is false and ``violations`` says why."""
    plan = args['plan']
    report = crossover_advisor.audit_crossover_plan(plan)
    polarity = _polarity(plan)
    warnings = report['warnings'] + [
        f"The {item['band']} polarity is {item['filters']}, but the plan recommends {item['recommended']}: expect a "
        'dip at the crossover unless a measurement says otherwise.' for item in polarity if not item['matches']]
    return {'ok': True, **report, 'warnings': warnings, 'polarity': polarity, **PLAN_ONLY}


# ---- room acoustics ------------------------------------------------------------------------
def _speed(args):
    return _given(args, ('speed_of_sound_mps',))


def modes_analyze(ctx, args):
    room, placement = [args[name] for name in ROOM], _given(args, PLACEMENT)
    with _engine():
        analysis = room_acoustics.analyze_room_modes(*room, **_given(args, ('max_freq_hz', 'rt60_s')), **_speed(args))
        advice = room_acoustics.recommend_placement(*room, **placement, **_speed(args)) if placement else None
    return {'ok': True, 'room_analysis': analysis, 'placement': advice, **SILENT}


def _never_boost():
    action, do_not_boost = room_acoustics.CLASSES['sbir_null']
    return {'null_action': action, 'do_not_boost': do_not_boost}


def sbir_analyze(ctx, args):
    with _engine():
        analysis = room_acoustics.analyze_sbir(**_given(args, WALLS), **_speed(args))
    return {'ok': True, 'sbir_analysis': analysis, **_never_boost(), **SILENT}


def _room_analysis(args):
    room, options = _given(args, ROOM), _given(args, ('rt60_s', 'max_freq_hz'))
    if 'room_analysis' in args:
        if room or options:
            raise _invalid('room_analysis: cannot be combined with room dimensions, rt60_s or max_freq_hz')
        if len(args['room_analysis']['modes']) > room_acoustics.MAX_LISTED_MODES:
            raise _invalid(f'room_analysis.modes: at most {room_acoustics.MAX_LISTED_MODES}')
        return args['room_analysis']
    if not room and not options:
        return None
    if len(room) != len(ROOM):
        raise _invalid('length_m, width_m and height_m must be given together, also for rt60_s and max_freq_hz')
    return room_acoustics.analyze_room_modes(*(room[name] for name in ROOM), **options, **_speed(args))


def _sbir_analysis(args):
    walls = _given(args, WALLS)
    if 'sbir_analysis' in args:
        if walls:
            raise _invalid('sbir_analysis: cannot be combined with boundary distances')
        return args['sbir_analysis']
    if not walls:
        return None
    if 'front_wall_m' not in walls:
        raise _invalid('side_wall_m, floor_m and ceiling_m need front_wall_m')
    return room_acoustics.analyze_sbir(**walls, **_speed(args))


def response_classify(ctx, args):
    if 'speed_of_sound_mps' in args and not _given(args, ROOM + WALLS):
        raise _invalid('speed_of_sound_mps: only with room dimensions or boundary distances')
    with _engine():
        result = room_acoustics.classify_measurement_features(
            _measurement(args), room_analysis=_room_analysis(args), sbir_analysis=_sbir_analysis(args),
            **_given(args, ('peak_threshold_db', 'dip_threshold_db')))
    features = result['features']
    return {'ok': True, 'classification': result,
            'cut_only_candidates_hz': [item['frequency_hz'] for item in features
                                       if item['action'] == 'cut_only_peq_candidate'],
            'do_not_boost_hz': [item['frequency_hz'] for item in features if item['do_not_boost']], **PLAN_ONLY}
