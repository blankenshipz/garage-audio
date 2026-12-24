#!/usr/bin/env python3
"""Workshop PA Planner: can a podcast, talk radio or a shop announcement be followed in this garage?

Read-only and standard library only: no network, no file writes, no audio, and nothing is applied. The judge is
garage_audio.speech_clarity_advisor; every status and every computed value is the one of that module.

  python3 examples/speech-clarity/plan_workshop_pa.py
  python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --noise hvac_fan
  python3 examples/speech-clarity/plan_workshop_pa.py --length 7 --width 6 --height 2.8 --rt60 0.7 --distance 2
  python3 examples/speech-clarity/plan_workshop_pa.py --preset voice-ducking-music --ambient 50 --json

Presets, which are made-up examples and not your garage; replace their values with your own by the options:

* podcast-workbench (default): PASS. Podcasts from near speakers at the workbench of a quiet, treated garage.
* noisy-shop-pa: WARN. Announcements from a horn while a compressor runs. The advice is less noise, not more level.
* reverberant-garage-fail: FAIL. Bare concrete and drywall, a long RT60 and a listener at the far end.
* voice-ducking-music: WARN. Talk radio over background music. To the advisor, the music is just a steady noise.

An option replaces the value of the preset, and also the values that say the same in another way: --volume the three
sides, --q the speaker, --ambient the noise, and --speech-level-1m, --speech-spl and --snr each other. Two options that
contradict each other in this way are refused.

The what-if table asks the advisor again, with one value changed at a time. The judged STI takes all sound as
reverberant. So a more directional speaker improves the DRR, the D50 and the STI with direct sound, but not the STI.

Exit status: 0 for PASS or WARN; 1 for FAIL; 2 for an invalid option or value, with one line on stderr.
"""
import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.dont_write_bytecode = True
from garage_audio import speech_clarity_advisor as advisor  # noqa: E402

SCHEMA_VERSION = 1
KIND = 'workshop_pa_plan'
STATUS_OF = {'pass': 'PASS', 'warn': 'WARN', 'fail': 'FAIL'}    # any other status is a FAIL
DEFAULT_PRESET = 'podcast-workbench'

# Preset: what it is, its values by the name of the advisor's parameter, and what is special about it.
PRESETS = {
    'podcast-workbench': ('Podcasts at the workbench of a quiet, treated garage, from near speakers', {
        'length_m': 6.0, 'width_m': 4.0, 'height_m': 2.7, 'rt60_s': 0.4, 'speaker': 'coaxial_monitor',
        'distance_m': 1.0, 'noise': 'quiet_garage', 'speech_level_1m_dba': 65.0, 'target_snr_db': 15.0,
        'mode': 'podcast'}, ()),
    'noisy-shop-pa': ('Shop announcements from a PA horn while an air compressor or a saw runs', {
        'length_m': 12.0, 'width_m': 8.0, 'height_m': 4.0, 'rt60_s': 0.9, 'speaker': 'horn_pa', 'distance_m': 3.0,
        'noise': 'air_compressor', 'speech_level_1m_dba': 98.0, 'target_snr_db': 10.0, 'mode': 'pa'}, (
            'Do not use the PA to drown out a tool. Pause the machine for an announcement, or use a light or a headset '
            'for people with ear muffs.',)),
    'reverberant-garage-fail': ('What to avoid: a bare concrete and drywall garage with a listener at the far end', {
        'length_m': 12.0, 'width_m': 7.0, 'height_m': 3.5, 'rt60_s': 3.5, 'speaker': 'bookshelf_wide',
        'distance_m': 10.0, 'noise': 'hvac_fan', 'speech_level_1m_dba': 75.0, 'target_snr_db': 15.0,
        'mode': 'podcast'}, (
            'More level does not help against a long reverberation, because it rises with the speech. Absorption and a '
            'shorter distance do.',)),
    'voice-ducking-music': ('Talk radio or a podcast over background music, which counts as the noise', {
        'length_m': 7.0, 'width_m': 6.0, 'height_m': 2.8, 'rt60_s': 0.6, 'speaker': 'bookshelf_wide',
        'distance_m': 2.0, 'ambient_dba': 60.0, 'speech_level_1m_dba': 75.0, 'target_snr_db': 15.0,
        'mode': 'podcast'}, (
            'Ducking turns the music down while somebody speaks and brings it back slowly afterwards. The advisor does '
            'not model it: no threshold, attack, release or depth. To judge the moment of speech, give the level of '
            'the ducked music at the listener as --ambient.',
            'Music has its own rhythm and voices, so it can hide speech more than a steady noise of the same level.'))}

# Values that say the same in different ways. An option for one of them replaces the others of the preset.
ALTERNATIVES = (
    (('volume_m3',), ('length_m', 'width_m', 'height_m')), (('speaker',), ('q',)), (('noise',), ('ambient_dba',)),
    (('speech_level_1m_dba',), ('speech_spl_dba',), ('snr_db',)))

# Number: its option, which is the one of the advisor's own command line, and what it is.
NUMBERS = {
    'volume_m3': ('--volume', 'volume of the room, instead of the three sides'),
    'length_m': ('--length', 'length of the room'), 'width_m': ('--width', 'width of the room'),
    'height_m': ('--height', 'height of the room'), 'rt60_s': ('--rt60', 'midband RT60 of the room'),
    'q': ('--q', 'directivity factor on the axis, instead of --speaker'),
    'distance_m': ('--distance', 'from the speaker to the listener'),
    'ambient_dba': ('--ambient', 'noise at the listener, instead of --noise'),
    'target_snr_db': ('--target-snr', 'wanted speech over noise'),
    'speech_level_1m_dba': ('--speech-level-1m', 'speech at 1 m from the speaker'),
    'speech_spl_dba': ('--speech-spl', 'speech measured at the listener'),
    'snr_db': ('--snr', 'speech over noise at the listener')}

LIMIT_NOTES = (
    'The STI is a proxy from one RT60 and one SNR, and no certified IEC 60268-16 measurement.',
    'A diffuse sound field is assumed. A small, very dry or half-open garage does not have one.',
    'Q is for a listener on the axis of the speaker. Off the axis there is less direct sound.',
    'The noise is one steady level. Music, ducking, bangs and a noise that comes and goes are not modelled.',
    'Not for alarm or evacuation systems. Those need certified equipment and a qualified designer.')
DIRECT_ONLY_NOTE = ('The speech level and the SNR at the listener are calculated from direct sound only. The total '
                    'adds the reverberant field of the room, and it is the one that is judged for loudness.')

# The values of a report that the what-if table compares.
COMPARED = ('sti', 'iec_rating', 'sti_with_direct_sound', 'iec_rating_with_direct_sound', 'd50_pct', 'drr_db', 'snr_db')


# ---- options -------------------------------------------------------------------------------------
def finite(text):
    """A finite number. The advisor checks the range."""
    try:
        value = math.nan if '_' in text else float(text)
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f'must be a finite number, not {text[:40]!r}')
    return value


class InputError(ValueError):
    """An option that cannot be used here."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """One line and exit status 2, without the usage text."""
        self.exit(2, f"error: {' '.join(message.split())}\n")


def build_parser():
    parser = Parser(description=__doc__.split('\n\n')[0], allow_abbrev=False,
                    usage='%(prog)s [--preset PRESET] [options]    (see --help)',
                    epilog='Read-only: nothing is played, written or applied. Not for alarm or evacuation systems. '
                           'Exit status: 0 PASS or WARN, 1 FAIL, 2 invalid option or value.')
    parser.add_argument('--preset', choices=tuple(PRESETS), default=DEFAULT_PRESET,
                        help='the situation to start from (default: %(default)s)')
    parser.add_argument('--list-presets', action='store_true', help='list the presets and stop')
    parser.add_argument('--json', action='store_true', help='print JSON instead of text')
    # Without a default, only the options that were given are in the result.
    group = parser.add_argument_group('values that replace those of the preset', argument_default=argparse.SUPPRESS)
    for name, (option, text) in NUMBERS.items():
        low, high, unit = advisor.LIMITS[name]
        group.add_argument(option, dest=name, type=finite, metavar='N',
                           help=f'{text}, {low:.10g} to {high:.10g} {unit}'.rstrip())
    group.add_argument('--speaker', choices=tuple(advisor.SPEAKER_PRESETS), help='type of the speaker, for its Q')
    group.add_argument('--noise', choices=tuple(advisor.NOISE_PRESETS), help='typical noise, for its level')
    group.add_argument('--mode', choices=advisor.MODES, help='kind of speech, for the EQ')
    group.add_argument('--harsh-highs', action='store_true', help='also cut sibilance and hiss')
    return parser


# ---- plan ----------------------------------------------------------------------------------------
def replace(values, changes):
    """``values`` with ``changes``, without the old values that a change replaces."""
    kept = dict(values)
    for ways in ALTERNATIVES:
        changed = [way for way in ways if any(name in changes for name in way)]
        for way in ways:                    # with a conflict all go, so that its message names given options only
            if changed and changed != [way]:
                for name in way:
                    kept.pop(name, None)
    return {**kept, **changes}


def audit(values):
    """The report of the advisor. Its refusal names the option instead of the parameter."""
    try:
        return advisor.audit_speech_clarity(**values)
    except advisor.SpeechClarityAdvisorError as error:
        names = {name: option for name, (option, _) in NUMBERS.items()} | {'speaker': '--speaker', 'noise': '--noise'}
        if 'volume_m3' not in values:
            names['volume_m3'] = '--length, --width and --height: the volume'
        text = re.sub(r'\w+', lambda found: names.get(found[0], found[0]), error.message)
        raise InputError(text.replace('the volume:', 'the volume')) from None


def what_ifs(values, report):
    """[(what is changed, the changed values)] that are worth a comparison."""
    given = report['inputs']
    if given['q'] < advisor.SPEAKER_PRESETS['horn_pa']:
        yield 'horn speaker', {'speaker': 'horn_pa'}
    # A level or an SNR that was stated for the listener does not hold for another distance or another noise.
    half = given['distance_m'] / 2
    if given['speech_source'] == 'speech_level_1m_dba' and half >= advisor.LIMITS['distance_m'][0]:
        yield f'distance {half:.3g} m', {'distance_m': half}
    if given['rt60_s'] > advisor.TARGET_RT60_S:
        yield f'RT60 {advisor.TARGET_RT60_S:g} s', {'rt60_s': advisor.TARGET_RT60_S}
    if given['speech_source'] != 'snr_db' and given['ambient_dba'] > advisor.NOISE_PRESETS['quiet_garage']:
        yield f"noise {advisor.NOISE_PRESETS['quiet_garage']:g} dBA", {'noise': 'quiet_garage'}


def make_plan(preset, overrides):
    """The whole report, ready for JSON."""
    description, base, preset_notes = PRESETS[preset]
    values = replace(base, overrides)
    report = audit(values)
    comparison = []
    for change, changes in what_ifs(values, report):
        other = audit(replace(values, changes))
        comparison.append({'change': change, 'values': changes, 'status': STATUS_OF.get(other['status'], 'FAIL'),
                           **{name: other[name] for name in COMPARED}})
    notes = ['The values of the preset are examples. Replace them with your own, and measure the RT60 and the noise.',
             *preset_notes, *LIMIT_NOTES]
    if report['inputs']['speech_source'] == 'speech_level_1m_dba':
        notes.append(DIRECT_ONLY_NOTE)
    status = STATUS_OF.get(report['status'], 'FAIL')
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'preset': preset, 'description': description,
            'applied': False, 'status': status, 'exit_code': 1 if status == 'FAIL' else 0, 'overrides': overrides,
            'advisor_report': report, 'what_if': comparison, 'notes': notes}


# ---- text ----------------------------------------------------------------------------------------
def input_rows(given):
    """[(label, text)] of what was judged."""
    yield 'Room', f"{given['volume_m3']:.4g} m^3, RT60 {given['rt60_s']:g} s"
    yield 'Speaker', f"{given['speaker'] or 'stated'}, Q {given['q']:g}, {given['distance_m']:g} m from the listener"
    yield 'Noise', f"{given['noise'] or 'stated'}, {given['ambient_dba']:g} dBA at the listener"
    yield 'Target', f"speech {given['target_snr_db']:g} dB above the noise, mode {given['mode']}"


def figure_rows(report):
    """[(label, text)] of what the advisor worked out."""
    yield 'STI (proxy)', f"{report['sti']:.3f}, {report['iec_rating']}"
    yield 'STI with direct sound', (f"{report['sti_with_direct_sound']:.3f}, "
                                    f"{report['iec_rating_with_direct_sound']} (not judged)")
    yield 'D50', f"{report['d50_pct']:.1f} %"
    yield 'Critical distance', f"{report['critical_distance_m']:.2f} m"
    yield 'Direct to reverberant', f"{report['drr_db']:+.1f} dB"
    yield 'Speech at the listener', f"{report['speech_spl_dba']:.1f} dBA, SNR {report['snr_db']:+.1f} dB"
    added = report['total_speech_source'] == 'direct_plus_reverberant'
    yield 'Total at the listener', (f"{report['total_speech_spl_dba']:.1f} dBA "
                                    f"({'direct + reverberant' if added else 'as stated, room included'})")
    yield 'Level for the target', (f"{report['required_spl_dba']:.1f} dBA at the listener, "
                                   f"{report['required_level_1m_dba']:.1f} dBA at 1 m")


def eq_lines(eq):
    for name, entry in eq['filters'].items():
        values = entry['parameters']
        gain = f", {values['gain']:g} dB" if 'gain' in values else ''
        yield f"  {name}: {values['type']} {values['freq']:g} Hz, Q {values['q']:.4g}{gain}"
    yield from (f'  - {text}' for text in eq['notes'])


def what_if_lines(plan):
    row = '  {:<20}{:<7}{:>6}  {:<10}{:>12}{:>9}{:>9}{:>9}'.format
    yield row('Change', 'Status', 'STI', 'Rating', 'with direct', 'D50 %', 'DRR dB', 'SNR dB')
    now = {**plan['advisor_report'], 'change': 'as planned', 'status': plan['status']}
    for item in (now, *plan['what_if']):
        yield row(item['change'], item['status'], f"{item['sti']:.3f}", item['iec_rating'],
                  f"{item['sti_with_direct_sound']:.3f}", f"{item['d50_pct']:.1f}", f"{item['drr_db']:+.1f}",
                  f"{item['snr_db']:+.1f}")


def as_text(plan):
    report = plan['advisor_report']
    lines = [f"Workshop PA Plan: {plan['preset']}", plan['description'],
             'Example values: replace them with your own.' if not plan['overrides'] else
             'Example values, except for the options that were given: replace them with your own.', '',
             'Judged:', *(f'  {label:<24}{text}' for label, text in input_rows(report['inputs'])), '',
             'Key numbers:', *(f'  {label:<24}{text}' for label, text in figure_rows(report)), '',
             'Checks:', *(f"  [{STATUS_OF.get(check['status'], 'FAIL')}] {check['name']}: {check['message']}"
                          for check in report['checks']), '',
             'Voice EQ, which only cuts:', *eq_lines(report['eq'])]
    if report['recommendations']:
        lines += ['', 'Recommendations:', *(f'  - {text}' for text in report['recommendations'])]
    if plan['what_if']:
        lines += ['', 'What if, one change at a time:', *what_if_lines(plan)]
    return '\n'.join([*lines, '', 'Notes:', *(f'  - {text}' for text in plan['notes']), '',
                      f"Safety: {report['safety_note']}", f"Result: {plan['status']}"])


def preset_list(as_json):
    if as_json:
        return json.dumps({'default': DEFAULT_PRESET, 'presets': {name: item[0] for name, item in PRESETS.items()}},
                          indent=2, allow_nan=False)
    return '\n'.join(f"{name:<25}{item[0]}{' (default)' if name == DEFAULT_PRESET else ''}"
                     for name, item in PRESETS.items())


# ---- command line --------------------------------------------------------------------------------
def main(argv=None):
    parser = build_parser()
    overrides = vars(parser.parse_args(argv))
    preset, as_json, listing = (overrides.pop(name) for name in ('preset', 'json', 'list_presets'))
    if listing:
        print(preset_list(as_json))
        return 0
    try:
        plan = make_plan(preset, overrides)
    except InputError as error:
        parser.error(str(error))            # exits with 2
    print(json.dumps(plan, indent=2, allow_nan=False) if as_json else as_text(plan))
    return plan['exit_code']


if __name__ == '__main__':
    sys.exit(main())
