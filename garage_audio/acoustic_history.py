"""History of acoustic measurements, the difference between two of them, and room drift (stdlib only).

``AcousticHistoryStore`` keeps a bounded list of measured responses in one private JSON file. One
snapshot can be pinned as the golden reference; rotation never evicts it. ``compare`` and ``drift`` are
pure functions of snapshots. Nothing here plays sound, reads hardware or changes the DSP.

The file is read again for every operation, so several stores on one path agree. The lock covers the
threads of one store; callers in several processes need their own lock, as ``Application.locked`` is.
"""
from __future__ import annotations

import bisect
import copy
import json
import math
import os
import re
import stat
import tempfile
import threading
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import agent_guard

VERSION = 1
DEFAULT_FILENAME = 'acoustic-history.json'
DEFAULT_MAX_SNAPSHOTS = 64
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_LABEL_CHARS, MAX_NOTES_CHARS, MAX_FIELD_CHARS, MAX_SCENE_CHARS = 120, 2000, 40, 120
MAX_TAGS, MAX_TAG_CHARS = 16, 40
MAX_BANDS = 1024
MAX_FREQ_HZ = 1_000_000.0
MAX_ABS_DB = 1000.0             # sanity limit, so that no sum or square can overflow
MAX_SUMMARY_BYTES, MAX_SUMMARY_DEPTH = 8192, 6

DERIVED_METRICS = ('avg_spl_db', 'peak_db', 'dip_db', 'spread_db', 'variance_db2', 'worst_peak_hz', 'worst_dip_hz')
OPTIONAL_METRICS = ('channel_imbalance_db', 'sub_level_db', 'headroom_db')
METRICS = DERIVED_METRICS + OPTIONAL_METRICS
DEFAULT_THRESHOLDS = {
    'max_band_shift_db': 3.0,
    'channel_imbalance_db': 2.0,
    'sub_level_drop_db': 3.5,
    'headroom_drop_db': 3.0,
    'smoothness_regression_pct': 25.0,
}
CRITICAL_FACTOR = 2.0           # a finding this many times over its threshold is critical
# Smallest changes that count toward the verdict of a comparison.
VERDICT_SMOOTHNESS_PCT, VERDICT_IMBALANCE_DB, VERDICT_HEADROOM_DB = 10.0, 0.5, 1.0

_ID = re.compile(r'[a-f0-9]{32}')
_TIMESTAMP = re.compile(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ')
_SECRET_KEY = re.compile(r'(?:token|secret|passw(?:or)?d|passphrase|api[ _-]?key|authorization|credential)s?\Z',
                         re.IGNORECASE)
_SHORT_PROVIDER_KEY = re.compile(r'(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{4,}')  # agent_guard needs 16 characters
_SNAPSHOT_KEYS = frozenset({'id', 'recorded_at', 'label', 'tags', 'notes', 'source', 'topology', 'active_scene',
                            'dsp_summary', 'bands', 'metrics', 'pinned_reference'})


class AcousticHistoryError(ValueError):
    """A refused argument or an unusable history file."""


class SnapshotNotFound(AcousticHistoryError):
    """No snapshot has the requested id."""


# ---- validation and redaction --------------------------------------------------------------
def redact_text(text: str) -> str:
    """The text without credentials: the rules for tool results, and short ``sk-`` keys as well."""
    return _SHORT_PROVIDER_KEY.sub(agent_guard.REDACTED, agent_guard.redact(text))


def _text(value: Any, name: str, low: int, high: int, *, multiline: bool = False) -> str:
    """Cleaned and redacted. The limit applies to what the caller sent; a longer redaction is cut."""
    if not isinstance(value, str):
        raise AcousticHistoryError(f'{name} must be a string')
    if multiline:
        value = value.replace('\r\n', '\n').strip()
    else:
        value = ' '.join(value.split())
    value = ''.join(c for c in value if c in '\n\t' or unicodedata.category(c) not in ('Cc', 'Cf', 'Cs'))
    if not low <= len(value) <= high:
        raise AcousticHistoryError(f'{name} must have {low} to {high} characters')
    return redact_text(value)[:high]


def _finite(value: Any, name: str, limit: float = MAX_ABS_DB) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AcousticHistoryError(f'{name} must be a number')
    if not -limit <= value <= limit:  # also false for NaN
        raise AcousticHistoryError(f'{name} must be finite and within +/-{limit:g}')
    return float(value)


def _tidy(value: float) -> float:
    """Without binary noise, so that 83.1 - 80.1 reaches a threshold of 3.0. Never -0.0."""
    return round(value, 9) + 0.0


def _tags(value: Any) -> list[str]:
    """Redacted, lower case, in the given order, each one once."""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise AcousticHistoryError('tags must be a list of strings')
    tags = list(dict.fromkeys(_text(tag, 'each tag', 1, MAX_TAG_CHARS).lower() for tag in value))
    if len(tags) > MAX_TAGS:
        raise AcousticHistoryError(f'at most {MAX_TAGS} tags are allowed')
    return tags


def _summary_value(value: Any, depth: int = 0) -> Any:
    if depth > MAX_SUMMARY_DEPTH:
        raise AcousticHistoryError('dsp_summary is nested too deeply')
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise AcousticHistoryError('dsp_summary keys must be strings')
            item = _summary_value(item, depth + 1)
            if _SECRET_KEY.search(key.strip()) and item is not None and not isinstance(item, bool):
                item = agent_guard.REDACTED
            out[redact_text(key)] = item
        return out
    if isinstance(value, (list, tuple)):
        return [_summary_value(item, depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise AcousticHistoryError('dsp_summary numbers must be finite')
        return value
    raise AcousticHistoryError('dsp_summary may hold only JSON values')


def _dsp_summary(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise AcousticHistoryError('dsp_summary must be an object')
    out = _summary_value(value)
    try:
        size = len(json.dumps(out))
    except ValueError:  # an integer with too many digits to print
        raise AcousticHistoryError('dsp_summary holds a number that is too large') from None
    if size > MAX_SUMMARY_BYTES:
        raise AcousticHistoryError(f'dsp_summary must be at most {MAX_SUMMARY_BYTES} bytes of JSON')
    return out


def _timestamp(value: Any) -> str:
    """UTC with whole seconds, so that text order is time order. A time without an offset is UTC."""
    if value is None:
        moment = datetime.now(timezone.utc)
    else:
        if not isinstance(value, str):
            raise AcousticHistoryError('recorded_at must be an ISO-8601 string')
        try:
            moment = datetime.fromisoformat(value.strip())
            moment = (moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None
                      else moment.astimezone(timezone.utc))
        except (ValueError, OverflowError):
            raise AcousticHistoryError('recorded_at must be an ISO-8601 time') from None
    return moment.replace(microsecond=0, tzinfo=None).isoformat() + 'Z'


def normalize_bands(bands: Any) -> list[dict[str, float]]:
    """Ascending by frequency. The levels of a repeated frequency are averaged in dB."""
    if not isinstance(bands, (list, tuple)) or not bands:
        raise AcousticHistoryError('bands must be a list with at least one band')
    if len(bands) > MAX_BANDS:
        raise AcousticHistoryError(f'at most {MAX_BANDS} bands are allowed')
    levels: dict[float, list[float]] = {}
    for index, band in enumerate(bands):
        if not isinstance(band, dict) or set(band) != {'freq_hz', 'db'}:
            raise AcousticHistoryError(f'bands[{index}] must have exactly freq_hz and db')
        freq = _finite(band['freq_hz'], f'bands[{index}].freq_hz', MAX_FREQ_HZ)
        if freq <= 0:
            raise AcousticHistoryError(f'bands[{index}].freq_hz must be above 0')
        levels.setdefault(freq, []).append(_finite(band['db'], f'bands[{index}].db'))
    return [{'freq_hz': freq, 'db': dbs[0] if len(dbs) == 1 else _tidy(math.fsum(dbs) / len(dbs))}
            for freq, dbs in sorted(levels.items())]


def _variance(values: list[float]) -> float:
    mean = math.fsum(values) / len(values)
    return _tidy(math.fsum((value - mean) ** 2 for value in values) / len(values))


def derive_metrics(bands: list[dict[str, float]], given: dict[str, Any] | None = None) -> dict[str, float | None]:
    """Every metric of normalized bands. A given number wins; a missing or null one is derived, or stays null
    when the bands cannot tell it."""
    given = {} if given is None else given
    if not isinstance(given, dict):
        raise AcousticHistoryError('metrics must be an object')
    unknown = sorted(map(str, set(given) - set(METRICS)))
    if unknown:
        raise AcousticHistoryError(f'unknown metrics: {redact_text(", ".join(unknown))[:200]}')
    values: dict[str, float] = {}
    for name, value in given.items():
        if value is None:
            continue
        limit = {'variance_db2': MAX_ABS_DB ** 2, 'spread_db': 2 * MAX_ABS_DB,
                 'worst_peak_hz': MAX_FREQ_HZ, 'worst_dip_hz': MAX_FREQ_HZ}.get(name, MAX_ABS_DB)
        values[name] = _finite(value, f'metrics.{name}', limit)
        if name in ('variance_db2', 'spread_db') and values[name] < 0:
            raise AcousticHistoryError(f'metrics.{name} must not be negative')
        if name in ('worst_peak_hz', 'worst_dip_hz') and values[name] <= 0:
            raise AcousticHistoryError(f'metrics.{name} must be above 0')
    levels = [band['db'] for band in bands]
    peak, dip = max(bands, key=lambda band: band['db']), min(bands, key=lambda band: band['db'])
    out: dict[str, float | None] = {
        'avg_spl_db': _tidy(math.fsum(levels) / len(levels)), 'peak_db': peak['db'], 'dip_db': dip['db'],
        'spread_db': None, 'variance_db2': _variance(levels),
        'worst_peak_hz': peak['freq_hz'], 'worst_dip_hz': dip['freq_hz'], **dict.fromkeys(OPTIONAL_METRICS)}
    out.update(values)
    if out['peak_db'] < out['dip_db']:
        raise AcousticHistoryError('metrics.peak_db must not be below dip_db')
    if out['spread_db'] is None:
        out['spread_db'] = _tidy(out['peak_db'] - out['dip_db'])
    return out


# ---- comparison ----------------------------------------------------------------------------
def _level_at(freqs: list[float], levels: list[float], freq: float) -> float:
    """Linear in log frequency. ``freq`` lies within the measured range."""
    index = bisect.bisect_left(freqs, freq)
    if freqs[index] == freq:
        return levels[index]
    low, high = freqs[index - 1], freqs[index]
    share = (math.log(freq) - math.log(low)) / (math.log(high) - math.log(low))
    return levels[index - 1] + share * (levels[index] - levels[index - 1])


def _aligned(before: list[dict[str, float]], after: list[dict[str, float]]) -> list[tuple[float, float, float]]:
    """(frequency, level before, level after) at every measured frequency that both ranges cover."""
    freqs_b, freqs_a = [b['freq_hz'] for b in before], [b['freq_hz'] for b in after]
    levels_b, levels_a = [b['db'] for b in before], [b['db'] for b in after]
    low, high = max(freqs_b[0], freqs_a[0]), min(freqs_b[-1], freqs_a[-1])
    if low > high:
        raise AcousticHistoryError('the snapshots share no frequency range, so they cannot be compared')
    grid = sorted(freq for freq in {*freqs_b, *freqs_a} if low <= freq <= high)
    return [(freq, _level_at(freqs_b, levels_b, freq), _level_at(freqs_a, levels_a, freq)) for freq in grid]


def _smoothness_improvement(before: float, after: float) -> float:
    """Percent by which the variance fell; negative when it rose. A perfectly flat response has no
    percentage, so there the rise counts against 1 dB^2 and stops at -100."""
    if before > 0:
        return _tidy((before - after) / before * 100)
    return _tidy(-min(100.0, after * 100))


def _direction(change: float | None, step: float) -> int:
    """1 for a rise of at least ``step``, -1 for such a fall, 0 for less or for an unknown change."""
    return 0 if change is None or abs(change) < step else (1 if change > 0 else -1)


def compare(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """What changed from one snapshot to the other. Every delta is after minus before.

    Both variances are computed on the shared grid, so a different range or resolution does not look like
    a change of smoothness. The verdict adds up: smoothness by 10 % counts 2, the size of the channel
    imbalance by 0.5 dB and headroom by 1 dB count 1 each. Above 0 is improved, below 0 is regressed.
    """
    bands = [{'freq_hz': freq, 'before_db': _tidy(old), 'after_db': _tidy(new), 'delta_db': _tidy(new - old)}
             for freq, old, new in _aligned(before['bands'], after['bands'])]
    deltas = [band['delta_db'] for band in bands]
    largest = max(bands, key=lambda band: abs(band['delta_db']))
    variance_before = _variance([band['before_db'] for band in bands])
    variance_after = _variance([band['after_db'] for band in bands])
    smoothness = _smoothness_improvement(variance_before, variance_after)

    old, new = before['metrics'], after['metrics']

    def change(name: str) -> float | None:
        return None if old[name] is None or new[name] is None else _tidy(new[name] - old[name])

    imbalance, headroom = change('channel_imbalance_db'), change('headroom_db')
    imbalance_size = None if imbalance is None else _tidy(
        abs(new['channel_imbalance_db']) - abs(old['channel_imbalance_db']))
    score = (2 * _direction(smoothness, VERDICT_SMOOTHNESS_PCT) - _direction(imbalance_size, VERDICT_IMBALANCE_DB)
             + _direction(headroom, VERDICT_HEADROOM_DB))
    verdict = 'improved' if score > 0 else 'regressed' if score < 0 else 'neutral'

    result = {
        'before_id': before['id'], 'after_id': after['id'], 'bands': bands,
        'rms_delta_db': _tidy(math.sqrt(math.fsum(delta * delta for delta in deltas) / len(deltas))),
        'mean_delta_db': _tidy(math.fsum(deltas) / len(deltas)),
        'max_shift_hz': largest['freq_hz'], 'max_shift_db': largest['delta_db'],
        'max_abs_shift_db': abs(largest['delta_db']),
        'variance_before': variance_before, 'variance_after': variance_after,
        'smoothness_improvement_pct': smoothness,
        'channel_imbalance_delta_db': imbalance, 'sub_level_delta_db': change('sub_level_db'),
        'headroom_delta_db': headroom, 'verdict': verdict}
    if not result['max_abs_shift_db']:
        shift = 'No band changed level'
    else:
        shift = (f"The largest shift is {result['max_shift_db']:+.1f} dB at {result['max_shift_hz']:g} Hz "
                 f"({result['rms_delta_db']:.1f} dB RMS over {len(bands)} bands)")
    parts = [f'Overall {verdict}.', f'{shift}.',
             f'Response variance went from {variance_before:.2f} to {variance_after:.2f} dB^2 '
             f'({smoothness:+.0f}% smoothness).']
    for label, value in (('Channel imbalance', imbalance), ('Subwoofer level', result['sub_level_delta_db']),
                         ('Headroom', headroom)):
        if value:
            parts.append(f'{label} changed by {value:+.1f} dB.')
    result['summary'] = ' '.join(parts)
    return result


# ---- drift ---------------------------------------------------------------------------------
def _thresholds(given: Any) -> dict[str, float]:
    if given is None:
        return dict(DEFAULT_THRESHOLDS)
    if not isinstance(given, dict) or set(given) - set(DEFAULT_THRESHOLDS):
        raise AcousticHistoryError(f'thresholds may set only {", ".join(DEFAULT_THRESHOLDS)}')
    out = dict(DEFAULT_THRESHOLDS)
    for name, value in given.items():
        out[name] = _finite(value, f'thresholds.{name}')
        if out[name] <= 0:
            raise AcousticHistoryError(f'thresholds.{name} must be above 0')
    return out


def _findings(comparison: dict[str, Any], current: dict[str, Any], limits: dict[str, float]) -> list[dict[str, Any]]:
    findings = []

    def check(metric: str, amount: float | None, delta: float | None, explanation: str) -> None:
        """``amount`` is what the threshold applies to; ``delta`` is the signed change to report."""
        if amount is not None and amount >= limits[metric]:
            findings.append({'severity': 'critical' if amount >= CRITICAL_FACTOR * limits[metric] else 'warning',
                             'metric': metric, 'delta': delta, 'threshold': limits[metric],
                             'explanation': explanation})

    shift = comparison['max_shift_db']
    check('max_band_shift_db', abs(shift), shift,
          f"The level at {comparison['max_shift_hz']:g} Hz moved {shift:+.1f} dB from the reference")

    delta, level = comparison['channel_imbalance_delta_db'], current['metrics']['channel_imbalance_db']
    if delta is not None and abs(delta) >= abs(level):
        check('channel_imbalance_db', abs(delta), delta,
              f'The balance between left and right moved {delta:+.1f} dB from the reference')
    elif level is not None:  # also when the reference has no value: the imbalance itself is then the delta
        check('channel_imbalance_db', abs(level), level,
              f'Left and right now differ by {abs(level):.1f} dB')

    for metric, key, what in (('sub_level_drop_db', 'sub_level_delta_db', 'The subwoofer level'),
                              ('headroom_drop_db', 'headroom_delta_db', 'Headroom')):
        delta = comparison[key]
        if delta is not None:
            check(metric, -delta, delta, f'{what} dropped {-delta:.1f} dB from the reference')

    smoothness = comparison['smoothness_improvement_pct']
    check('smoothness_regression_pct', -smoothness, smoothness,
          f'The response is {-smoothness:.0f}% less smooth than the reference')
    return findings


_ACTIONS = {
    'max_band_shift_db': ('Run diagnostics_analyze to inspect room response',
                          'Check for moved speakers, furniture or microphone position, then measure again'),
    'channel_imbalance_db': ('Check speaker wiring, channel gains and left/right placement symmetry',),
    'sub_level_drop_db': ('Check speaker/subwoofer wiring and subwoofer level',),
    'headroom_drop_db': ('Review the gain structure and lower gains to restore headroom; keep the limiter on',),
    'smoothness_regression_pct': ('Run diagnostics_analyze to inspect room response',
                                  'Start guided_tuning to re-fit cut-only EQ'),
}


def drift(current: dict[str, Any] | None, reference: dict[str, Any] | None, *,
          thresholds: dict[str, Any] | None = None, reference_is_pinned: bool = False) -> dict[str, Any]:
    """Whether the room or the system moved away from the reference."""
    limits = _thresholds(thresholds)
    result = {'status': 'insufficient_data', 'snapshot_id': current and current['id'],
              'reference_id': reference and reference['id'], 'reference_is_pinned': reference_is_pinned,
              'comparison': None, 'thresholds': limits, 'findings': [], 'recommended_actions': [], 'summary': ''}
    if current is None or reference is None or current['id'] == reference['id']:
        result['recommended_actions'] = [
            'Measure the room and record the result with acoustic.record',
            'Pin a known good snapshot with acoustic.pin_reference']
        result['summary'] = ('Drift needs two different snapshots: a reference and a later measurement. '
                             'Record another measurement first.')
        return result
    comparison = compare(reference, current)
    findings = _findings(comparison, current, limits)
    against = 'the pinned reference' if reference_is_pinned else 'the reference snapshot'
    result.update(status='drift_detected' if findings else 'nominal', comparison=comparison, findings=findings)
    if not findings:
        result['recommended_actions'] = ['No correction is needed; measure again after any change to the room']
        result['summary'] = (f"No drift from {against}: the largest band shift is "
                             f"{comparison['max_abs_shift_db']:.1f} dB, and every check is within its threshold.")
        return result
    result['recommended_actions'] = list(dict.fromkeys(
        action for finding in findings for action in _ACTIONS[finding['metric']]))
    critical = sum(finding['severity'] == 'critical' for finding in findings)
    result['summary'] = (f"Drift from {against}: {len(findings)} finding(s), {critical} critical. "
                         + '. '.join(finding['explanation'] for finding in findings) + '.')
    return result


# ---- storage -------------------------------------------------------------------------------
def _check_document(document: Any) -> dict[str, Any]:
    """The document, or AcousticHistoryError when this module could not have written it."""
    def require(condition: bool) -> None:
        if not condition:
            raise AcousticHistoryError('The acoustic history file has an invalid structure')

    require(isinstance(document, dict) and set(document) == {'version', 'reference_id', 'snapshots'})
    require(type(document['version']) is int and document['version'] == VERSION)
    require(isinstance(document['snapshots'], list))
    ids, pinned = set(), []
    for snapshot in document['snapshots']:
        require(isinstance(snapshot, dict) and set(snapshot) == _SNAPSHOT_KEYS)
        identifier = snapshot['id']
        require(isinstance(identifier, str) and bool(_ID.fullmatch(identifier)) and identifier not in ids)
        ids.add(identifier)
        require(all(isinstance(snapshot[key], str) for key in ('recorded_at', 'label', 'notes', 'source', 'topology')))
        require(bool(_TIMESTAMP.fullmatch(snapshot['recorded_at'])))
        require(isinstance(snapshot['tags'], list) and all(isinstance(tag, str) for tag in snapshot['tags']))
        require(snapshot['active_scene'] is None or isinstance(snapshot['active_scene'], str))
        require(snapshot['dsp_summary'] is None or isinstance(snapshot['dsp_summary'], dict))
        require(isinstance(snapshot['metrics'], dict) and set(snapshot['metrics']) == set(METRICS))
        try:
            valid = (normalize_bands(snapshot['bands']) == snapshot['bands']
                     and derive_metrics(snapshot['bands'], snapshot['metrics']) == snapshot['metrics'])
        except AcousticHistoryError:
            valid = False
        require(valid)
        require(isinstance(snapshot['pinned_reference'], bool))
        if snapshot['pinned_reference']:
            pinned.append(identifier)
    require(pinned == ([] if document['reference_id'] is None else [document['reference_id']]))
    return document


class AcousticHistoryStore:
    """Snapshots in one JSON file, in the order they were recorded.

    ``path`` is a directory, or the file itself when it ends in ``.json``. Creating the store writes
    nothing. Methods raise AcousticHistoryError for bad arguments or a damaged file, which is never
    overwritten, and OSError when the file cannot be read or written.
    """

    def __init__(self, path: str | os.PathLike[str], max_snapshots: int = DEFAULT_MAX_SNAPSHOTS) -> None:
        if isinstance(max_snapshots, bool) or not isinstance(max_snapshots, int) or max_snapshots < 1:
            raise AcousticHistoryError('max_snapshots must be an integer of at least 1')
        target = Path(path)
        self.path = target if target.suffix == '.json' and not target.is_dir() else target / DEFAULT_FILENAME
        self.max_snapshots = max_snapshots
        self._lock = threading.RLock()

    # The caller of the private methods holds the lock.
    def _load(self) -> dict[str, Any]:
        try:
            handle = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            data = b''
        else:
            with os.fdopen(handle, 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise AcousticHistoryError('The acoustic history is not a regular file')
                data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise AcousticHistoryError('The acoustic history file is too large')
        if not data.strip():
            return {'version': VERSION, 'reference_id': None, 'snapshots': []}
        try:
            document = json.loads(data)
        except (ValueError, RecursionError):
            raise AcousticHistoryError('The acoustic history file is not valid JSON') from None
        return _check_document(document)

    def _save(self, document: dict[str, Any]) -> None:
        data = json.dumps(document, allow_nan=False).encode()
        if len(data) > MAX_FILE_BYTES:
            raise AcousticHistoryError('The acoustic history is full; delete a snapshot or record fewer bands')
        parent = self.path.parent
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=f'.{self.path.name}.', suffix='.tmp', dir=parent)
        try:
            with os.fdopen(handle, 'wb') as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)  # makes the rename itself durable
        finally:
            os.close(directory)

    @staticmethod
    def _find(document: dict[str, Any], snapshot_id: Any) -> dict[str, Any]:
        for snapshot in document['snapshots']:
            if snapshot['id'] == snapshot_id:
                return snapshot
        raise SnapshotNotFound('Acoustic snapshot not found')

    @staticmethod
    def _pin(document: dict[str, Any], snapshot_id: str) -> None:
        document['reference_id'] = snapshot_id
        for snapshot in document['snapshots']:
            snapshot['pinned_reference'] = snapshot['id'] == snapshot_id

    @staticmethod
    def _by_time(document: dict[str, Any]) -> list[dict[str, Any]]:
        """Oldest first. The sort is stable, so equal times keep the order of recording."""
        return sorted(document['snapshots'], key=lambda snapshot: snapshot['recorded_at'])

    def _rotate(self, document: dict[str, Any]) -> None:
        """Drop what was recorded first, but neither the reference nor the newest entry. This goes by the
        order of recording, so importing an old measurement into a full history does not lose it at once."""
        snapshots = document['snapshots']
        while len(snapshots) > self.max_snapshots:
            index = next((i for i, snapshot in enumerate(snapshots[:-1]) if not snapshot['pinned_reference']), None)
            if index is None:
                raise AcousticHistoryError('The pinned reference takes the only place in the history; '
                                           'raise max_snapshots or pin the new snapshot')
            del snapshots[index]

    def record_snapshot(self, label: str, bands: list[dict[str, float]], *, tags: list[str] | None = None,
                        notes: str = '', source: str = 'manual', topology: str = '2.0',
                        active_scene: str | None = None, dsp_summary: dict[str, Any] | None = None,
                        metrics: dict[str, Any] | None = None, recorded_at: str | None = None,
                        pin_as_reference: bool = False) -> dict[str, Any]:
        """Validate, redact and store one measurement; the stored snapshot."""
        if not isinstance(pin_as_reference, bool):
            raise AcousticHistoryError('pin_as_reference must be true or false')
        clean_bands = normalize_bands(bands)
        snapshot = {
            'id': uuid.uuid4().hex,
            'recorded_at': _timestamp(recorded_at),
            'label': _text(label, 'label', 1, MAX_LABEL_CHARS),
            'tags': _tags(tags),
            'notes': _text(notes, 'notes', 0, MAX_NOTES_CHARS, multiline=True),
            'source': _text(source, 'source', 1, MAX_FIELD_CHARS),
            'topology': _text(topology, 'topology', 1, MAX_FIELD_CHARS),
            'active_scene': None if active_scene is None else _text(active_scene, 'active_scene', 1, MAX_SCENE_CHARS),
            'dsp_summary': _dsp_summary(dsp_summary),
            'bands': clean_bands,
            'metrics': derive_metrics(clean_bands, metrics),
            'pinned_reference': False,
        }
        with self._lock:
            document = self._load()
            document['snapshots'].append(snapshot)
            if pin_as_reference:
                self._pin(document, snapshot['id'])
            self._rotate(document)
            self._save(document)
        return copy.deepcopy(snapshot)

    def list_snapshots(self, limit: int | None = None, tag: str | None = None,
                       include_bands: bool = False) -> dict[str, Any]:
        """Newest first. ``total`` counts the whole history, whatever the filter."""
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise AcousticHistoryError('limit must be an integer of at least 1')
        wanted = None if tag is None else _tags([tag])[0]
        with self._lock:
            document = self._load()
        found = [snapshot for snapshot in reversed(self._by_time(document))
                 if wanted is None or wanted in snapshot['tags']][:limit]
        return {'reference_id': document['reference_id'], 'total': len(document['snapshots']),
                'max_snapshots': self.max_snapshots,
                'snapshots': [{**{key: value for key, value in snapshot.items() if include_bands or key != 'bands'},
                               'band_count': len(snapshot['bands'])} for snapshot in found]}

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        with self._lock:
            return self._find(self._load(), snapshot_id)

    def delete_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        """Deleting the reference leaves the history without one."""
        with self._lock:
            document = self._load()
            document['snapshots'].remove(self._find(document, snapshot_id))
            if document['reference_id'] == snapshot_id:
                document['reference_id'] = None
            self._save(document)
        return {'deleted': True, 'id': snapshot_id, 'reference_id': document['reference_id']}

    def pin_reference(self, snapshot_id: str) -> dict[str, Any]:
        with self._lock:
            document = self._load()
            snapshot = self._find(document, snapshot_id)
            self._pin(document, snapshot_id)
            self._save(document)
        return {'reference_id': snapshot_id, 'snapshot': snapshot}

    def compare_snapshots(self, before_id: str, after_id: str) -> dict[str, Any]:
        with self._lock:
            document = self._load()
        return compare(self._find(document, before_id), self._find(document, after_id))

    def detect_drift(self, snapshot_id: str | None = None, reference_id: str | None = None,
                     thresholds: dict[str, Any] | None = None) -> dict[str, Any]:
        """The newest snapshot against the pinned reference, or against the earliest one if none is pinned."""
        with self._lock:
            document = self._load()
        ordered = self._by_time(document)
        current = self._find(document, snapshot_id) if snapshot_id is not None else ordered[-1] if ordered else None
        wanted = document['reference_id'] if reference_id is None else reference_id
        reference = self._find(document, wanted) if wanted is not None else ordered[0] if ordered else None
        return drift(current, reference, thresholds=thresholds,
                     reference_is_pinned=reference is not None and reference['pinned_reference'])
