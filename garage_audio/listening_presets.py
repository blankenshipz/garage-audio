"""Built-in listening presets: a few gentle, cut-only tone settings (standard library only, no I/O).

A preset is data: filters for the main speakers and for the subwoofer. Applying one replaces the
``correction`` of a configuration and nothing else: routing, levels, delays, crossover, headroom
and protection stay as they are. They are matters of taste, not a measured correction.

The conversion is ``dsp_model``'s, so the limits are the worker's own. Nothing is clamped: a preset
that a configuration cannot take is refused with ``PresetIncompatible``.
"""
import copy

from . import audio_config, dsp_model

FLAT, CUSTOM = 'flat', 'custom'
PRESETS = (
    {'id': FLAT, 'name': 'Reference / Flat',
     'summary': 'No correction EQ; crossover and levels stay as they are',
     'mains': [], 'sub': []},
    {'id': 'builtin:warm-garage', 'name': 'Warm Garage',
     'summary': 'Gentle upper-midrange cut for a warmer, more relaxed garage balance',
     'mains': [{'freq': 1000, 'q': 0.5, 'gain': -3}], 'sub': []},
    {'id': 'builtin:late-night', 'name': 'Late Night (Reduced Bass)',
     'summary': 'Trims deep bass and sub output for lower-volume late-night listening',
     'mains': [{'freq': 60, 'q': 0.7, 'gain': -6}, {'freq': 120, 'q': 0.7, 'gain': -3}],
     'sub': [{'freq': 35, 'q': 0.7, 'gain': -9}, {'freq': 70, 'q': 0.7, 'gain': -6}]},
    {'id': 'builtin:vocal-clarity', 'name': 'Vocal Clarity',
     'summary': 'Reduces low-mid warmth so voices and acoustic instruments stand out',
     'mains': [{'freq': 250, 'q': 0.9, 'gain': -3}, {'freq': 120, 'q': 0.7, 'gain': -2}],
     'sub': [{'freq': 80, 'q': 0.7, 'gain': -3}]},
    {'id': 'builtin:soft-treble', 'name': 'Soft Treble',
     'summary': 'Gently lowers the treble for bright rooms and recordings',
     'mains': [{'type': 'Highshelf', 'freq': 4000, 'q': 0.7, 'gain': -3}], 'sub': []},
)
# One configuration per layout, for the import check only; the output numbers and corner are arbitrary.
CHECK_SPECS = (
    audio_config.default_configuration([1, 2]),
    audio_config.default_configuration([1, 2, 3]),
    audio_config.default_configuration([1, 2, 3, 4], '2.2'),
    {'schema': 2, 'layout': 'bi-amp', 'headroom_db': audio_config.DEFAULT['headroom_db'],
     'outputs': dict(zip(audio_config.LAYOUTS['bi-amp'], (1, 2, 3, 4))),
     'crossover': {'tweeter_highpass_hz': audio_config.TWEETER_HIGHPASS_MAX_HZ}},
)


class PresetIncompatible(ValueError):
    """The configuration cannot take this preset; ``problems`` has one reason per incompatibility."""

    def __init__(self, problems):
        super().__init__('; '.join(problems))
        self.problems = problems


def get(preset_id):
    """The built-in preset with this id, or None."""
    return next((preset for preset in PRESETS if preset['id'] == preset_id), None)


def public(preset):
    """The JSON form for tools and the dashboard; a copy, safe to change."""
    return {'id': preset['id'], 'name': preset['name'], 'summary': preset['summary'],
            'filters': copy.deepcopy({'mains': preset['mains'], 'sub': preset['sub']})}


def list_public():
    return [public(preset) for preset in PRESETS]


def apply(preset, spec, protection=None):
    """(``spec`` with its correction replaced by the preset's, notes). ``spec`` is not modified."""
    notes = []
    spec = copy.deepcopy({key: value for key, value in spec.items() if key != 'correction'})
    for channel, filters in (('left', preset['mains']), ('right', preset['mains']), ('sub', preset['sub'])):
        if not filters: continue
        if channel == 'sub' and not dsp_model.speakers(spec, 'sub'):
            notes.append(f"no subwoofer is routed: the sub filters of {preset['name']} are not used")
            continue
        result = dsp_model.peq_to_worker_spec(channel, filters, spec, protection)
        if not result['ok']: raise PresetIncompatible([p['reason'] for p in result['incompatibilities']])
        spec = result['spec']
    return spec, notes


def _filters(spec):
    """The correction by speaker, without the speakers that have none."""
    return {name: filters for name, filters in spec.get('correction', {}).items() if filters}


def identify(spec):
    """'flat', the id of the built-in preset whose correction ``spec`` has, or 'custom'."""
    try:
        spec = audio_config.validate_spec(spec, audio_config.MAX_CHANNELS)
    except (ValueError, KeyError, TypeError):
        return CUSTOM
    for preset in PRESETS:
        try:
            if _filters(apply(preset, spec)[0]) == _filters(spec): return preset['id']
        except PresetIncompatible:
            continue
    return CUSTOM


def _self_check():
    """A preset the worker would refuse is a programming error: fail at import, not at Play.

    Every preset must be inside the limits and, on every layout, compile and be recognised again.
    """
    if len({preset['id'] for preset in PRESETS}) != len(PRESETS): raise ValueError('preset ids must be unique')
    for preset in PRESETS:
        for channel, name in (('left', 'mains'), ('sub', 'sub')):
            problems = dsp_model.check_filters(channel, preset[name])[1]
            if problems: raise ValueError(f"{preset['id']}: " + '; '.join(p['reason'] for p in problems))
        for base in CHECK_SPECS:
            try:
                spec = apply(preset, base)[0]
                audio_config.compile_graph(spec, '/dev/null')
            except ValueError as error:
                raise ValueError(f"{preset['id']}: {base['layout']}: {error}") from error
            found = identify(spec)
            if found != preset['id']: raise ValueError(f"{preset['id']}: {base['layout']}: identified as {found}")


_self_check()
