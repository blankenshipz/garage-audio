"""Plain facts about an analysed room measurement, and text exports. Standard library only.

    python3 -m garage_audio.measurement_diagnostics FILE [--format text|json|csv|rew] [--channel NAME]

FILE is a saved result of calibration.get or measurement_read. Reads that file, prints, writes nothing.

The functions are pure: they never change their input. Nothing here proposes a filter, and no
finding is a reason to boost. The levels are magnitudes normalized by measurement.analyze(), not SPL.
"""
import argparse
import csv
from decimal import Decimal
import io
import json
import math
import statistics
import sys

from . import measurement, rew, target_curve

MINIMUM_PEAK_DB = 2  # This and MAXIMUM_SPREAD_DB are the candidate rules of measurement.propose().
MAXIMUM_SPREAD_DB = 6
NULL_DEPTH_DB = 6
NULL_WIDTH_OCTAVES = .5
ROLLOFF_DROP_DB = 6
ROLLOFF_FALL_DB_PER_OCTAVE = 6
FILTER_LIMITS = {'freq': (20, 20000), 'gain': (-20, 0), 'q': (.1, 20)}  # The bounds of profile.validate().
NULL_ADVICE = 'do not equalise'
WRAPPERS = ('result', 'session', 'structuredContent')
REASONS = {
    'stable_peak': 'stable, can be cut',
    'positions_disagree': 'the positions differ too much',
    'not_at_every_position': 'not present at every position',
    'width_unresolved': 'too narrow or too close to the edge of the range to measure its width',
}


# ---- Input checks ----------------------------------------------------------------------------
def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)): return False
    try: return math.isfinite(value)
    except OverflowError: return False


def check_analysis(analysis):
    """ValueError unless this has the parts of a measurement.analyze() result that are used here."""
    channels = analysis.get('channels') if isinstance(analysis, dict) else None
    if not isinstance(channels, dict) or not channels: raise ValueError('the analysis has no channels')
    for name, curve in channels.items():
        points = curve.get('points') if isinstance(curve, dict) else None
        if not isinstance(points, list) or len(points) < 3 or not all(
                isinstance(p, dict) and all(number(p.get(key)) for key in ('frequency_hz', 'db', 'minimum_db', 'spread_db'))
                and number(p.get('maximum_db', 0))  # Optional, but a target moves it with db.
                for p in points):
            raise ValueError(f'channel {name}: the curve points are missing or malformed')
        frequencies = [p['frequency_hz'] for p in points]
        if frequencies[0] <= 0 or any(b <= a for a, b in zip(frequencies, frequencies[1:])):
            raise ValueError(f'channel {name}: the frequencies must be positive and increasing')
        if not isinstance(curve.get('positions'), list) or not curve['positions']:
            raise ValueError(f'channel {name}: the positions are missing')


def check_peq(peq):
    """ValueError unless every item is a peaking cut {freq, gain, q}. Shelves are not peaking filters."""
    if not isinstance(peq, list): raise ValueError('the filters are not a list')
    for eq in peq:
        if not isinstance(eq, dict) or set(eq) != {'freq', 'gain', 'q'} or not all(map(number, eq.values())):
            raise ValueError('each filter needs exactly the numbers freq, gain and q')
        if eq['gain'] > 0: raise ValueError('only cuts are supported: filter gain must not be above 0')
        for key, (low, high) in FILTER_LIMITS.items():
            if not low <= eq[key] <= high: raise ValueError(f'filter {key} must be from {low} to {high}')


def check_proposal(proposal):
    channels = proposal.get('channels') if isinstance(proposal, dict) else None
    if not isinstance(channels, dict): raise ValueError('the proposal has no channels')
    if not number(proposal.get('sample_rate')) or proposal['sample_rate'] <= 0:
        raise ValueError('the proposal has no valid sample rate')
    for name, channel in channels.items():
        if not isinstance(channel, dict): raise ValueError(f'channel {name}: malformed proposal')
        check_peq(channel.get('peq'))


# ---- Findings --------------------------------------------------------------------------------
def octaves(low, high):
    return math.log2(high/low)


def find_peaks(points, response=None):
    """Local peaks more than 2 dB above the reference level, judged by the rules of propose().

    correctable means that propose() would consider a cut here. It may still leave the peak alone,
    for example within half an octave of a stronger one. q is None unless the width is resolved.
    """
    result = []
    for index in range(1, len(points)-1):
        point = points[index]
        if not (point['db'] >= points[index-1]['db'] and point['db'] > points[index+1]['db']
                and point['db'] > MINIMUM_PEAK_DB): continue
        shared = point['minimum_db'] > MINIMUM_PEAK_DB
        q = measurement.peak_q(points, index) if shared else None
        if point['spread_db'] > MAXIMUM_SPREAD_DB: reason = 'positions_disagree'
        elif not shared: reason = 'not_at_every_position'
        elif q is None: reason = 'width_unresolved'
        else: reason = 'stable_peak'
        result.append({'frequency_hz': round(point['frequency_hz'], 3), 'height_db': round(point['db'], 3),
                       'q': None if q is None else round(q, 3), 'spread_db': round(point['spread_db'], 3),
                       'correctable': reason == 'stable_peak', 'reason': reason,
                       'proposed_change_db': None if response is None else round(response(point['frequency_hz']), 3)})
    return result


def find_nulls(points):
    """Dips more than 6 dB below the median level within an octave either side, under half an octave wide.

    The width is taken at half the depth. A dip that is still open at the edge of the range is not
    a null: it may be the roll-off.
    """
    found = []
    for index in range(1, len(points)-1):
        point = points[index]
        if not (point['db'] <= points[index-1]['db'] and point['db'] < points[index+1]['db']): continue
        level = statistics.median(p['db'] for p in points
                                  if abs(octaves(point['frequency_hz'], p['frequency_hz'])) <= 1)
        depth = level-point['db']
        if depth <= NULL_DEPTH_DB: continue
        left = right = index
        while left >= 0 and points[left]['db'] < level-depth/2: left -= 1
        while right < len(points) and points[right]['db'] < level-depth/2: right += 1
        if left < 0 or right == len(points): continue
        width = octaves(points[left]['frequency_hz'], points[right]['frequency_hz'])
        if width < NULL_WIDTH_OCTAVES: found.append((depth, left, right, width, point))
    # Ripple at the bottom of one null gives several minima: keep the deepest.
    kept = []
    for item in sorted(found, key=lambda item: -item[0]):
        if all(item[2] <= other[1] or item[1] >= other[2] for other in kept): kept.append(item)
    return [{'frequency_hz': round(point['frequency_hz'], 3), 'depth_db': round(depth, 3),
             'width_octaves': round(width, 3), 'spread_db': round(point['spread_db'], 3), 'advice': NULL_ADVICE}
            for depth, _, _, width, point in sorted(kept, key=lambda item: item[1])]


def find_high_spread(points):
    """Ranges where the positions differ by more than 6 dB."""
    result, run = [], []
    for point in [*points, None]:
        if point is not None and point['spread_db'] > MAXIMUM_SPREAD_DB: run.append(point)
        elif run:
            result.append({'low_hz': round(run[0]['frequency_hz'], 3), 'high_hz': round(run[-1]['frequency_hz'], 3),
                           'maximum_spread_db': round(max(p['spread_db'] for p in run), 3)})
            run = []
    return result


def rising_crossing(points, below):
    """Where the curve, followed up from its lowest frequency, first reaches a level.

    below(point) is the distance under that level. None if the curve starts at or above it, or
    never reaches it.
    """
    previous = below(points[0])
    if previous <= 0: return None
    for a, b in zip(points, points[1:]):
        current = below(b)
        if current <= 0:
            return a['frequency_hz']*(b['frequency_hz']/a['frequency_hz'])**(previous/(previous-current))
        previous = current
    return None


def low_end_falls(points):
    """Whether the lowest frequencies are really down, and not only lower than a mode above them.

    The low end must be 6 dB below the median of the whole curve, or below it and still falling by
    6 dB per octave or more. The second case is a roll-off that starts close to the edge of the range.
    """
    lowest = points[0]
    drop = statistics.median(p['db'] for p in points)-lowest['db']
    fall = 6*(measurement.interpolate(points, lowest['frequency_hz']*2**(1/6))-lowest['db'])
    return drop >= ROLLOFF_DROP_DB or (drop > 0 and fall >= ROLLOFF_FALL_DB_PER_OCTAVE)


def find_rolloff(points):
    """The low corners, 3 and 10 dB below the median level of the two octaves above the 3 dB corner.

    None for a corner that is below the analysed range, and for both if the low end does not fall.
    """
    def level(hz):
        return statistics.median(p['db'] for p in points if hz <= p['frequency_hz'] <= 4*hz)

    corner = rising_crossing(points, lambda p: level(p['frequency_hz'])-3-p['db'])
    if corner is None or not low_end_falls(points): return {'minus_3_db_hz': None, 'minus_10_db_hz': None}
    # The corner can lie just above the last point by rounding, never by more.
    reference = level(min(corner, points[-1]['frequency_hz']))
    deep = rising_crossing(points, lambda p: reference-10-p['db'])
    return {'minus_3_db_hz': round(corner, 3), 'minus_10_db_hz': None if deep is None else round(deep, 3)}


def slope(points):
    """The least-squares slope of db against log2(frequency)."""
    x = [math.log2(p['frequency_hz']) for p in points]
    middle, level = statistics.fmean(x), statistics.fmean(p['db'] for p in points)
    return round(sum((a-middle)*(p['db']-level) for a, p in zip(x, points))/sum((a-middle)**2 for a in x), 3)


def left_right_mismatch(channels):
    """RMS difference in shape between left and right over their common band, or None.

    A constant level difference is not counted: analyze() already removed the level of each channel.
    """
    if 'left' not in channels or 'right' not in channels: return None
    left, right = channels['left']['points'], channels['right']['points']
    differences = [p['db']-measurement.interpolate(right, p['frequency_hz']) for p in left
                   if right[0]['frequency_hz'] <= p['frequency_hz'] <= right[-1]['frequency_hz']]
    if len(differences) < 2: return None
    centre = statistics.median(differences)
    return round(math.sqrt(statistics.fmean((d-centre)**2 for d in differences)), 3)


def predicted_response(proposal, name):
    """frequency -> dB of the proposed filters of one channel; None if there is no proposal for it."""
    if proposal is None or name not in proposal['channels']: return None
    peq, rate = proposal['channels'][name]['peq'], proposal['sample_rate']
    return lambda hz: measurement.peq_db(peq, hz, rate)


def diagnose(analysis, proposal=None, target=None):
    """Findings for each channel of a measurement.analyze() result, as JSON-serialisable data.

    With a target (see target_curve) peaks are judged on the curve minus the target, inside its
    band, as propose() does; ValueError if a channel has under one octave in the band. Everything
    else always describes the measured curve over the whole analysed range. With a proposal each
    peak also gets proposed_change_db, the response of all proposed filters at that frequency.
    Give the target the proposal was made with; it is not read from the proposal here.
    """
    check_analysis(analysis)
    if proposal is not None: check_proposal(proposal)
    if target is not None: target = target_curve.validate(target)
    warnings = analysis.get('warnings', [])
    if not isinstance(warnings, list): raise ValueError('the analysis warnings are not a list')
    channels = {}
    for name, curve in analysis['channels'].items():
        points = judged = curve['points']
        if target is not None:
            low, high = target_curve.band(target, points[0]['frequency_hz'], points[-1]['frequency_hz'])
            judged = [p for p in target_curve.residual(points, target) if low <= p['frequency_hz'] <= high]
        peaks = find_peaks(judged, predicted_response(proposal, name))
        nulls, high_spread, rolloff = find_nulls(points), find_high_spread(points), find_rolloff(points)
        single = len(curve['positions']) == 1
        correctable = any(peak['correctable'] for peak in peaks)
        codes = [code for code, present in (
            ('single_position', single), ('null_detected', nulls), ('high_spread', high_spread),
            ('rolloff_detected', rolloff['minus_3_db_hz'] is not None),
            ('correctable_peaks', correctable), ('no_correctable_peaks', not correctable)) if present]
        channels[name] = {'positions': len(curve['positions']), 'single_position': single,
                          'peaks': peaks, 'nulls': nulls, 'high_spread': high_spread, 'rolloff': rolloff,
                          'slope_db_per_octave': slope(points), 'codes': codes}
    return {'kind': 'room-measurement-diagnostics', 'source': analysis.get('source'), 'target': target,
            'channels': channels, 'left_right_mismatch_db': left_right_mismatch(analysis['channels']),
            'warnings': list(warnings), 'verified_acoustically': False}


# ---- Exports ---------------------------------------------------------------------------------
def to_csv(analysis, proposal=None):
    """The curves as CSV text: frequency_hz, NAME_db for each channel, then NAME_predicted_db.

    Channels can have different grids (a sub ends at 300 Hz). There is one row for each frequency of
    any grid, to 0.001 Hz. A channel is interpolated at the frequencies of the others, and its cell
    is empty outside its own range. The predicted columns, for the channels in the proposal, add the
    response of the proposed filters; they are a calculation, not a measurement.
    """
    check_analysis(analysis)
    if proposal is not None: check_proposal(proposal)
    curves = {name: curve['points'] for name, curve in analysis['channels'].items()}
    responses = {name: response for name in curves if (response := predicted_response(proposal, name))}
    grid = {}
    for points in curves.values():
        for point in points: grid.setdefault(round(point['frequency_hz'], 3), point['frequency_hz'])

    def cell(level):
        if not math.isfinite(level): raise ValueError('a level is too large to export')
        return f'{level:.3f}'

    output = io.StringIO()
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(['frequency_hz', *(f'{name}_db' for name in curves), *(f'{name}_predicted_db' for name in responses)])
    for key, hz in sorted(grid.items()):
        levels = {name: measurement.interpolate(points, hz) for name, points in curves.items()
                  if round(points[0]['frequency_hz'], 3) <= key <= round(points[-1]['frequency_hz'], 3)}
        writer.writerow([f'{key:.3f}', *(cell(levels[name]) if name in levels else '' for name in curves),
                         *(cell(levels[name]+response(hz)) if name in levels else ''
                           for name, response in responses.items())])
    return output.getvalue()


def filters_to_rew(peq):
    """The filters of one channel as REW text that garage_audio.rew.parse can read.

    Numbers are rounded to six decimals, the most that rew.parse accepts, so it reads back exactly
    those rounded values. The filters of measurement.propose() have three decimals and are unchanged.
    ValueError for a gain above 0, for anything but peaking filters, and for what rew.parse would
    refuse or skip: more than rew.MAX_FILTERS filters, or a gain that is 0 dB after rounding.
    An empty list gives an empty string; rew.parse refuses that, as it does any text without filters.
    """
    check_peq(peq)
    if len(peq) > rew.MAX_FILTERS:
        raise ValueError(f'{len(peq)} filters; REW text for import can hold at most {rew.MAX_FILTERS}')
    # Rounding cannot leave FILTER_LIMITS, because the limits themselves have fewer than six decimals.
    peq = [{key: round(float(value), 6) for key, value in eq.items()} for eq in peq]
    for index, eq in enumerate(peq, 1):
        if eq['gain'] == 0:
            raise ValueError(f'filter {index}: the gain is 0 dB to six decimals; the REW import would skip it')

    def text(value):  # Never an exponent, which the REW format does not have.
        return format(Decimal(repr(value)), 'f')

    return ''.join(f"Filter {index:2d}: ON  PK  Fc {text(eq['freq'])} Hz  Gain {text(eq['gain'])} dB  Q {text(eq['q'])}\n"
                   for index, eq in enumerate(peq, 1))


def to_text(report):
    """The report of diagnose() for people."""
    lines = []
    if report['target']:
        lines += ['Peaks are relative to a target: {tilt_db:+g} dB from {low_hz:g} to {high_hz:g} Hz.'.format(
            **report['target']), '']
    for name, channel in report['channels'].items():
        lines.append(f"{name}: {channel['positions']} position{'' if channel['single_position'] else 's'}")
        if channel['single_position']:
            lines.append('  Warning: one position cannot show which peaks are stable. Measure more positions.')
        for peak in channel['peaks']:
            change = peak['proposed_change_db']
            lines.append(f"  Peak {peak['frequency_hz']:.1f} Hz, {peak['height_db']:+.1f} dB: {REASONS[peak['reason']]}"
                         + ('' if change is None else f' (proposed filters: {change:+.1f} dB)'))
        if not channel['peaks']: lines.append(f'  No peak above {MINIMUM_PEAK_DB} dB')
        for null in channel['nulls']:
            lines.append(f"  Null {null['frequency_hz']:.1f} Hz, {null['depth_db']:.1f} dB deep: {null['advice']}")
        for spread in channel['high_spread']:
            lines.append(f"  Positions differ by up to {spread['maximum_spread_db']:.1f} dB from "
                         f"{spread['low_hz']:.1f} to {spread['high_hz']:.1f} Hz")
        for key, label in (('minus_3_db_hz', '-3 dB'), ('minus_10_db_hz', '-10 dB')):
            if channel['rolloff'][key] is not None:
                lines.append(f"  Low roll-off: {label} at {channel['rolloff'][key]:.1f} Hz")
        lines += [f"  Slope {channel['slope_db_per_octave']:+.2f} dB per octave",
                  '  Codes: ' + ', '.join(channel['codes']), '']
    if report['left_right_mismatch_db'] is not None:
        lines += [f"Left and right differ by {report['left_right_mismatch_db']:.1f} dB RMS in shape.", '']
    lines += [f'Note: {warning}' for warning in report['warnings']]
    lines.append('Calculated from the imported curves only; not acoustic proof.')
    return '\n'.join(lines)+'\n'


# ---- Command ---------------------------------------------------------------------------------
def find_analysis(document):
    """(analysis, proposal or None) from a saved result, a session or a bare analysis."""
    while isinstance(document, dict):
        if document.get('ok') is False: raise ValueError('the saved result is an error, not a measurement')
        if isinstance(document.get('analysis'), dict): return document['analysis'], document.get('proposal')
        if 'channels' in document and 'plan' not in document: return document, None
        document = next((document[key] for key in WRAPPERS if isinstance(document.get(key), dict)), None)
    raise ValueError('no current analysis in this file; run calibration.analyze and save calibration.get again')


def proposal_target(proposal):
    """The target the proposal was made with, the same for all its channels, or None."""
    for channel in (proposal or {}).get('channels', {}).values():
        fit = channel.get('target_fit')
        if isinstance(fit, dict) and fit.get('target') is not None: return fit['target']
    return None


def only(result, channel):
    """The same result with one channel, or with all of them if channel is None."""
    if result is None or channel is None: return result
    return {**result, 'channels': {name: value for name, value in result['channels'].items() if name == channel}}


def render(document, style, channel):
    analysis, proposal = find_analysis(document)
    check_analysis(analysis)
    if proposal is not None: check_proposal(proposal)
    if channel is not None and channel not in analysis['channels']:
        raise ValueError(f"unknown channel {channel!r}; this file has {', '.join(analysis['channels'])}")
    if style == 'csv': return to_csv(only(analysis, channel), proposal)
    if style == 'rew':
        if proposal is None: raise ValueError('no proposal in this file; run calibration.propose first')
        names = [name for name in proposal['channels'] if channel in (None, name)]
        # rew.parse would read the filters of two channels as those of one.
        if len(names) > 1: raise ValueError(f"REW text holds one channel; add --channel ({', '.join(names)})")
        text = ''.join(filters_to_rew(proposal['channels'][name]['peq']) for name in names)
        if not text: raise ValueError('no filters to export; the proposal leaves this channel unchanged')
        return text
    report = only(diagnose(analysis, proposal, proposal_target(proposal)), channel)
    if style == 'json': return json.dumps(report, indent=2, allow_nan=False)+'\n'
    return to_text(report)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='python3 -m garage_audio.measurement_diagnostics',
        description='Describe a saved room measurement. Reads one file, prints, and writes nothing.',
        epilog='Exit status: 0 on success, 2 if the file or an argument cannot be used.')
    parser.add_argument('file', metavar='FILE', help='saved JSON result of calibration.get or measurement_read')
    parser.add_argument('--format', choices=('text', 'json', 'csv', 'rew'), default='text',
                        help='text or json: findings; csv: curves; rew: proposed filters of one channel')
    parser.add_argument('--channel', metavar='NAME', help='only this channel, for example left')
    args = parser.parse_args(argv)
    try:
        with open(args.file, encoding='utf-8') as file: document = json.load(file)
        text = render(document, args.format, args.channel)
    except OSError as error: problem = f'cannot read {args.file}: {error.strerror or error}'
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError): problem = f'{args.file} is not valid JSON'
    except (ValueError, ArithmeticError) as error: problem = str(error)
    else:
        sys.stdout.write(text)
        return 0
    print(f'error: {problem}', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
