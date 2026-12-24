# Loudness contour advisor

Turn the music down at night and it does not just get quieter: the bass goes first, and what is left sounds thin and lifeless. That is your
hearing and not the speaker. This advisor calculates how much is missing after ISO 226:2003 and makes filters that restore the balance
**only by cutting the midrange**, never by boosting the bass. The code is in `garage_audio/loudness_contour_advisor.py` (standard library
only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is an estimate from the levels you type in, not a measurement.** Read the [model limits](#model-limits--scope) too.

## When to use it

| Where | What you hear | What to look at |
|---|---|---|
| Late-night work in the garage | Kick and bass line are gone at 65 dB, although the same track was full at 80 dB | The [midrange cut](#cut-only-target) for your two levels |
| Bookshelf speakers on the workbench | Thin sound at conversation level | [f3](#speaker-limits): do not pay for bass the speaker cannot play |
| A ported subwoofer at low volume | You turn the bass up, and the cone flaps | The [subsonic high-pass](#ported-boxes) |
| Whisper level | Hiss as soon as the volume goes up | The [residual SNR](#noise) |
| A compressor or a heater running | Quiet passages disappear | The [ambient margin](#judgements). No equalizer brings them back |

**Bass is also what passes through walls and doors.** If neighbors are the reason for the low volume, read
[no loudness compensation late at night](guides/neighbor-noise-and-open-door.md#no-loudness-compensation-late-at-night) first.

Other pages look at the same problem from another side:

- The [loudness planner](loudness-planner.md) does cut-only compensation too, with an adjustable strength and a budget for amplifier power.
  It does not know f3 or the enclosure, which this advisor adds, so the two give different cuts.
- [Target curves](target-curves.md) are for the balance you prefer at a normal level.
- The [noise floor advisor](noise-floor-advisor.md) covers noise in the garage, and the [hearing safety advisor](hearing-safety-advisor.md) how
  loud and how long.

## Quickstart

Run every command from the root of the checkout. You need two levels: the **listening level**, and the **reference level** at which the sound
was balanced as you like it. This is the preset for quiet work with sealed speakers down to 55 Hz:

```sh
python3 -m garage_audio.loudness_contour_advisor --preset late-night-workshop-pass; echo "exit $?"
```

```text
Loudness contour: PASS
  Levels             65 dB, reference 80 dB
  Midrange cut       6.0 dB
  SNR                90.0 dB left of 96 dB
  Headroom           14.0 dB below the limiter
  Play cap           90 min, cap 240 min
  Band Hz    needed dB  target dB  filters dB
  31.5             7.1       -2.4        -2.3
  63               5.7       -0.3        -0.6
  125              4.1       -1.9        -1.9
  250              2.4       -3.6        -3.5
  1000             0.0       -6.0        -6.5
  4000            -0.5       -6.5        -6.5
  8000             0.2       -5.8        -5.8
  12500            2.4       -3.6        -4.1
Checks:
  [PASS] COMPENSATION_READY: At 65 dB instead of 80 dB, 55 Hz needs 6.0 dB more than 1000 Hz. It stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 6.0 dB, at most 12 dB.
  [PASS] SNR_OK: 90.0 dB of SNR are left, of 96 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 6.0 dB for the cut, peaks reach -15.0 dBFS, and the limiter is at -1 dBFS. 14.0 dB are left.
  [PASS] PLAY_CAP_OK: The session lasts 90 min, within the 4-hour play cap of 240 min.
Not judged:
  - ambient_noise_dba: not given, so it is not known if noise covers quiet passages.
Equalizer:
  - The filters only cut. Turn the volume up to get the midrange back to the listening level, and turn it down before you take the filters out: without them everything but the bass is louder at once.
  - They fit one listening level. For another one, calculate them again.
  - Never raise a gain above 0 dB. The headroom of the bass is what this design protects.
  - Put them before a crossover, on all channels alike, with the limiter last.
Assumptions:
  - ISO 226 holds for pure tones, a frontal free field and otologically normal listeners from 18 to 25 years. Music in a garage is none of that, so take the curve as a starting point and trust your ears.
  - The levels are taken as phon, so as the dB SPL of a 1000 Hz tone that is as loud.
  - The sound is balanced as wanted at the reference level.
  - Peaks reach -6 dBFS at the reference level.
  - The filter responses are calculated for a sample rate of 48000 Hz.
CamillaDSP:
  # Cut-only low-volume compensation. Merge it into your configuration, before any crossover.
  filters:
    loudness_taper:
      type: Biquad
      parameters:
        type: Lowshelf
        freq: 27.5
        q: 0.7
        gain: -6.0
    loudness_shelf_1:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 113.6
        q: 0.7
        gain: -2.9
    loudness_shelf_2:
      type: Biquad
      parameters:
        type: Highshelf
        freq: 418.9
        q: 0.7
        gain: -0.4
    loudness_mid:
      type: Biquad
      parameters:
        type: Peaking
        freq: 1000.0
        q: 0.5
        gain: -3.0
    loudness_presence:
      type: Biquad
      parameters:
        type: Peaking
        freq: 5500.0
        q: 0.7
        gain: -3.2
    loudness_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]
      names:
        - loudness_taper
        - loudness_shelf_1
        - loudness_shelf_2
        - loudness_mid
        - loudness_presence
        - loudness_limiter
Read-only: nothing was changed. This is an estimate from stated values and not a measurement. Turn the volume down before you load or remove the filters, and raise it slowly.
exit 0
```

From here on, the sections `Equalizer`, `Assumptions` and `CamillaDSP` and the safety note at the end of the output are left out.

- **needed dB** is how much more level a band needs than 1000 Hz to sound as at the reference level.
- **target dB** is the same curve moved down until its peak is at 0 dB, and lowered below f3.
- **filters dB** is what the filters really do, with the high-pass and without the limiter.

The table and the summary at the top are rounded to the nearest 0.1 dB. The checks round toward the limit that they judge, so that 74.96 dB does
not look like the 75 dB it misses. The same figure can therefore differ by 0.1 dB. The JSON report has six decimals.

For your own garage, state what you know:

```sh
python3 -m garage_audio.loudness_contour_advisor --listening-spl-db 62 --reference-spl-db 78 --f3-hz 48 --enclosure-type ported --subsonic-hpf-hz 38 --system-snr-db 100
```

## Presets

| Preset | Setup | Listening / reference | Midrange cut | Residual SNR | Headroom | Fit error | Status |
|---|---|---|---|---|---|---|---|
| `late-night-workshop-pass` | Quiet late-night work with sealed speakers down to 55 Hz | 65 / 80 dB | 6.00 dB | 90.00 dB | 14.00 dB | 0.60 dB | `PASS` |
| `reference-level-flat-pass` | Listening at the reference level, where nothing is to be compensated | 82 / 82 dB | 0.00 dB | 96.00 dB | 5.00 dB | 0.00 dB | `PASS` |
| `nearfield-workbench-bookshelf-pass` | Sealed bookshelf speakers close to the workbench | 68 / 80 dB | 4.52 dB | 95.48 dB | 12.48 dB | 0.48 dB | `PASS` |
| `garage-sub-low-volume-pass` | A ported garage subwoofer at low volume, with a subsonic high-pass | 65 / 80 dB | 7.06 dB | 97.94 dB | 12.94 dB | 0.60 dB | `PASS` |
| `midnight-whisper-deep-cut-warn` | Whisper level on a full-range system down to 30 Hz, which takes a deep midrange cut | 50 / 82 dB | 15.19 dB | 94.81 dB | 21.81 dB | 1.26 dB | `WARN` |
| `long-workshop-session-warn` | Five hours of quiet music, longer than the 4-hour play cap | 68 / 80 dB | 4.97 dB | 91.03 dB | 12.03 dB | 0.48 dB | `WARN` |
| `ported-sub-unprotected-warn` | A ported subwoofer without a subsonic high-pass | 60 / 80 dB | 9.17 dB | 90.83 dB | 15.83 dB | 0.78 dB | `WARN` |
| `noisy-dac-whisper-fail` | Whisper level through a noisy converter with only 72 dB of SNR | 45 / 85 dB | 17.48 dB | 54.52 dB | 27.52 dB | 1.54 dB | `FAIL` |
| `extreme-attenuation-fail` | Barely audible music, compensated down to 25 Hz | 35 / 85 dB | 24.55 dB | 85.45 dB | 30.45 dB | 2.07 dB | `FAIL` |

The figures are `midrange_cut_db`, `residual_snr_db`, `headroom_margin_db` and `eq.max_fit_error_db` of the JSON report, rounded to 0.01 dB.

```sh
python3 -m garage_audio.loudness_contour_advisor --list-presets; echo "exit $?"
```

```text
Presets:
  late-night-workshop-pass              quiet late-night work with sealed speakers down to 55 Hz
  reference-level-flat-pass             listening at the reference level, where nothing is to be compensated
  nearfield-workbench-bookshelf-pass    sealed bookshelf speakers close to the workbench
  garage-sub-low-volume-pass            a ported garage subwoofer at low volume, with a subsonic high-pass
  midnight-whisper-deep-cut-warn        whisper level on a full-range system down to 30 Hz, which takes a deep midrange cut
  long-workshop-session-warn            five hours of quiet music, longer than the 4-hour play cap
  ported-sub-unprotected-warn           a ported subwoofer without a subsonic high-pass
  noisy-dac-whisper-fail                whisper level through a noisy converter with only 72 dB of SNR
  extreme-attenuation-fail              barely audible music, compensated down to 25 Hz
exit 0
```

With `--json`, `--list-presets` prints the values too. Every other option replaces a value of the preset. A value of a preset cannot be taken
away, only replaced.

### A deep cut

```sh
python3 -m garage_audio.loudness_contour_advisor --preset midnight-whisper-deep-cut-warn; echo "exit $?"
```

```text
Loudness contour: WARN
  Levels             50 dB, reference 82 dB
  Midrange cut       15.2 dB
  SNR                94.8 dB left of 110 dB
  Headroom           21.8 dB below the limiter
  Play cap           60 min, cap 240 min
  Band Hz    needed dB  target dB  filters dB
  31.5            15.0       -0.2        -1.2
  63              12.0       -3.2        -3.0
  125              8.6       -6.6        -7.2
  250              5.1      -10.1        -9.4
  1000             0.0      -15.2       -16.2
  4000            -1.2      -16.4       -16.3
  8000             0.4      -14.8       -14.7
  12500            5.1      -10.1       -11.4
Checks:
  [PASS] COMPENSATION_READY: At 50 dB instead of 82 dB, 30 Hz needs 15.2 dB more than 1000 Hz. It stays at 0 dB, and the midrange is cut.
  [WARN] DEEP_CUT: The midrange is cut by 15.2 dB, more than 12 dB. That takes much volume and brings the noise of the electronics up.
  [PASS] SNR_OK: 94.8 dB of SNR are left, of 110 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 15.2 dB for the cut, peaks reach -22.8 dBFS, and the limiter is at -1 dBFS. 21.8 dB are left.
  [PASS] PLAY_CAP_OK: The session lasts 60 min, within the 4-hour play cap of 240 min.
Not judged:
  - ambient_noise_dba: not given, so it is not known if noise covers quiet passages.
  - treble: above 80 phon ISO 226 holds only up to 4000 Hz. What is above is extrapolated with the same formula.
Recommendations:
  - Listen a little louder, or give up the lowest bass with a higher f3_hz.
exit 0
```

32 dB below the reference, a speaker down to 30 Hz needs more than 15 dB. Giving up the lowest bass with `--f3-hz 60` is not enough here:
the cut is then 12.2 dB. Listening at 58 dB instead of 50 dB brings it to 11.5 dB.

### A ported subwoofer without protection

```sh
python3 -m garage_audio.loudness_contour_advisor --preset ported-sub-unprotected-warn; echo "exit $?"
```

```text
Loudness contour: WARN
  Levels             60 dB, reference 80 dB
  Midrange cut       9.2 dB
  SNR                90.8 dB left of 100 dB
  Headroom           15.8 dB below the limiter
  Play cap           90 min, cap 240 min
  Band Hz    needed dB  target dB  filters dB
  31.5             9.4       -0.7        -1.6
  63               7.6       -1.6        -1.3
  125              5.5       -3.7        -4.1
  250              3.2       -5.9        -5.6
  1000             0.0       -9.2        -9.7
  4000            -0.7       -9.9        -9.8
  8000             0.3       -8.9        -8.8
  12500            3.2       -5.9        -6.7
Checks:
  [PASS] COMPENSATION_READY: At 60 dB instead of 80 dB, 35 Hz needs 9.2 dB more than 1000 Hz. It stays at 0 dB, and the midrange is cut.
  [PASS] CUT_DEPTH_OK: The midrange is cut by 9.2 dB, at most 12 dB.
  [PASS] SNR_OK: 90.8 dB of SNR are left, of 100 dB, after the midrange cut.
  [PASS] HEADROOM_OK: With the volume turned up by 9.2 dB for the cut, peaks reach -16.8 dBFS, and the limiter is at -1 dBFS. 15.8 dB are left.
  [PASS] PLAY_CAP_OK: The session lasts 90 min, within the 4-hour play cap of 240 min.
  [WARN] SUBSONIC_MISSING: No subsonic high-pass is given for the ported box. With the bass left standing and the volume up, the cone moves freely below the tuning.
Not judged:
  - ambient_noise_dba: not given, so it is not known if noise covers quiet passages.
Recommendations:
  - Keep the high-pass at 28 Hz that is in the filters.
exit 0
```

The high-pass at 28 Hz is already in the filters. The warning stays until you state it, because only then do you say that it is really
in place: with `--subsonic-hpf-hz 28` this preset is a `PASS`.

### A noisy converter

```sh
python3 -m garage_audio.loudness_contour_advisor --preset noisy-dac-whisper-fail; echo "exit $?"
```

```text
Loudness contour: FAIL
  Levels             45 dB, reference 85 dB
  Midrange cut       17.5 dB
  SNR                54.5 dB left of 72 dB
  Headroom           27.5 dB below the limiter
  Play cap           60 min, cap 240 min
  Band Hz    needed dB  target dB  filters dB
  31.5            18.7       -2.1        -2.3
  63              14.9       -2.5        -2.2
  125             10.7       -6.8        -7.4
  250              6.3      -11.2       -10.7
  1000             0.0      -17.5       -18.8
  4000            -1.6      -19.1       -18.9
  8000             0.5      -17.0       -16.9
  12500            6.3      -11.2       -12.8
Checks:
  [PASS] COMPENSATION_READY: At 45 dB instead of 85 dB, 40 Hz needs 17.5 dB more than 1000 Hz. It stays at 0 dB, and the midrange is cut.
  [WARN] DEEP_CUT: The midrange is cut by 17.5 dB, more than 12 dB. That takes much volume and brings the noise of the electronics up.
  [FAIL] SNR_LOST: 54.5 dB of SNR are left, of 72 dB, after the midrange cut. That is below 60 dB, and noise is heard in quiet passages.
  [PASS] HEADROOM_OK: With the volume turned up by 17.5 dB for the cut, peaks reach -28.5 dBFS, and the limiter is at -1 dBFS. 27.5 dB are left.
  [PASS] PLAY_CAP_OK: The session lasts 60 min, within the 4-hour play cap of 240 min.
Not judged:
  - ambient_noise_dba: not given, so it is not known if noise covers quiet passages.
  - treble: above 80 phon ISO 226 holds only up to 4000 Hz. What is above is extrapolated with the same formula.
Recommendations:
  - Use a cleaner converter and amplifier chain, or less compensation.
  - Listen a little louder, or give up the lowest bass with a higher f3_hz.
exit 1
```

This converter is below 75 dB even without a cut, so it always warns. It fails as soon as the cut is above 12 dB.

### JSON

`--json` prints the whole [report](#report). This shows its key figures and one band:

```sh
python3 -m garage_audio.loudness_contour_advisor --preset garage-sub-low-volume-pass --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({**{key: report[key] for key in ("status", "peak_frequency_hz", "midrange_cut_db", "residual_snr_db", "peak_level_dbfs", "headroom_margin_db", "subsonic", "play_cap")}, "max_fit_error_db": report["eq"]["max_fit_error_db"], "first_band": report["bands"][0]}, indent=2))'
```

```json
{
  "status": "PASS",
  "peak_frequency_hz": 32.0,
  "midrange_cut_db": 7.062835,
  "residual_snr_db": 97.937165,
  "peak_level_dbfs": -13.937165,
  "headroom_margin_db": 12.937165,
  "subsonic": {
    "enclosure_type": "ported",
    "stated_hz": 26.0,
    "recommended_hz": 25.6,
    "used_hz": 26.0
  },
  "play_cap": {
    "session_minutes": 120.0,
    "play_cap_minutes": 240.0,
    "within_cap": true
  },
  "max_fit_error_db": 0.595657,
  "first_band": {
    "freq_hz": 31.5,
    "listening_contour_db": 101.737614,
    "reference_contour_db": 109.645683,
    "differential_db": 7.091931,
    "compensation_db": 6.9826,
    "target_db": -0.080234,
    "filter_db": -0.975019,
    "in_usable_band": false
  }
}
```

### A refused value

```sh
python3 -m garage_audio.loudness_contour_advisor --listening-spl-db 65 --reference-spl-db 80 --limiter-dbfs 0; echo "exit $?"
```

```text
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
exit 2
```

With `--json`, the refusal is also printed as an object with `code` and `message` on stdout. A wrong option is not: it only prints the line on
stderr.

### From Python

```python
from garage_audio.loudness_contour_advisor import audit_loudness_contour, camilladsp_yaml

report = audit_loudness_contour(listening_spl_db=62, reference_spl_db=78, f3_hz=48, enclosure_type='ported',
                                subsonic_hpf_hz=38, session_minutes=120)
print(report.status, round(report.levels.midrange_cut_db, 1), round(report.max_fit_error_db, 2))
snippet = camilladsp_yaml(report.filters(), channels=(0, 1))
print(snippet.splitlines()[1], len(report.filters()))
```

```text
PASS 6.7 0.6
filters: 6
```

An invalid value raises `LoudnessContourAdvisorError`, a `ValueError` with `code` and `message`. The parts can be used on their own:

| Function | Result |
|---|---|
| `audit_loudness_contour(preset=None, **values)` | The `LoudnessContourReport`; `to_dict()` is the JSON report, `filters()` the filters |
| `iso226_spl_db(freq_hz, phon)` | Level of a contour, 20 to 12500 Hz and 20 to 90 phon |
| `differential_contour_db(freq_hz, listening_spl_db, reference_spl_db)` | The needed dB at one frequency |
| `differential_curve(listening_spl_db, reference_spl_db, frequencies_hz=...)` | The same for a list of frequencies |
| `compensation_db(...)`, `target_db(...)` | The curve with f3, before and after it is moved to 0 dB |
| `midrange_cut_db(listening_spl_db, reference_spl_db, f3_hz=None)` | The cut at 1000 Hz |
| `recommended_subsonic_hpf_hz(f3_hz)` | High-pass for a ported box |
| `camilladsp_filters(...)`, `camilladsp_yaml(filters, channels=(0, 1))` | The filters as a dict and as YAML |
| `filter_response_db(filters, freq_hz, highpass=True)` | What the filters do at one frequency |
| `assert_cut_only(filters)` | The filters unchanged, or an error if one could boost |
| `list_presets()` | The values of all presets |

## Options

The two levels are required, from the options or a preset. The Python names are the same with underscores, for example `f3_hz`.

| Option | Range | Meaning |
|---|---|---|
| `--preset` | [see above](#presets) | Start from these values |
| `--listening-spl-db` | 20 to 90 dB | Level at which you listen |
| `--reference-spl-db` | 20 to 90 dB | Level at which the sound was balanced |
| `--f3-hz` | 20 to 200 Hz | Lowest usable frequency of the speaker or subwoofer. Without it, 31.5 Hz is used |
| `--enclosure-type` | `sealed`, `ported` | A ported box needs a subsonic high-pass |
| `--subsonic-hpf-hz` | 10 to 200 Hz | Corner of the high-pass that you have |
| `--system-snr-db` | 50 to 140 dB, default 96 | Signal-to-noise ratio of converter and amplifier |
| `--ambient-noise-dba` | 0 to 120 dBA | Noise in the garage |
| `--session-minutes` | 0.1 to 1440 min | Length of the session |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -1 | Limiter ceiling |
| `--json` | | Print JSON |
| `--list-presets` | | Print the presets and exit |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

## How it works

### Equal-loudness contours

The ear hears bass and the highest treble worse than the midrange, and the difference grows as the level falls. ISO 226:2003 describes this
with contours: all points on the contour of 60 phon sound as loud as a 1000 Hz tone at 60 dB SPL. For a loudness level `L_N` in phon:

```text
A_f = 4.47e-3 * (10^(0.025 L_N) - 1.15) + (0.4 * 10^((T_f + L_U) / 10 - 9))^alpha_f
L_p = (10 / alpha_f) * log10(A_f) - L_U + 94                                          dB SPL
```

`alpha_f`, `L_U` and `T_f` come from the table of the standard, for 29 third-octave frequencies from 20 Hz to 12.5 kHz. In between, the
level is interpolated over the logarithm of the frequency. At 1000 Hz, `L_p` is `L_N` by definition.

What matters is not a contour itself but how its shape changes between two levels:

```text
differential = (L_p(f, listening) - listening) - (L_p(f, reference) - reference)
```

It is 0 dB at 1000 Hz. The first columns are contours in dB SPL, the others the differential for a reference level of 80 dB:

| Frequency | 40 phon | 60 phon | 80 phon | Listening at 70 dB | At 60 dB | At 50 dB |
|---|---|---|---|---|---|---|
| 20 Hz | 99.9 | 109.5 | 119.0 | +5.3 dB | +10.5 dB | +15.7 dB |
| 31.5 Hz | 88.2 | 99.1 | 109.6 | +4.7 dB | +9.4 dB | +14.0 dB |
| 63 Hz | 73.1 | 85.9 | 98.4 | +3.8 dB | +7.6 dB | +11.2 dB |
| 125 Hz | 60.6 | 75.6 | 90.1 | +2.8 dB | +5.5 dB | +8.1 dB |
| 200 Hz | 53.4 | 69.9 | 85.9 | +2.0 dB | +3.9 dB | +5.8 dB |
| 500 Hz | 43.1 | 62.1 | 80.9 | +0.6 dB | +1.2 dB | +1.7 dB |
| 1000 Hz | 40.0 | 60.0 | 80.0 | 0.0 dB | 0.0 dB | 0.0 dB |
| 4000 Hz | 36.6 | 57.6 | 78.3 | -0.4 dB | -0.7 dB | -1.2 dB |
| 8000 Hz | 51.8 | 71.7 | 91.4 | +0.1 dB | +0.3 dB | +0.3 dB |
| 12500 Hz | 51.5 | 68.6 | 85.4 | +1.6 dB | +3.2 dB | +4.7 dB |

So 10 dB less volume costs about 5 dB of the lowest bass on top, 4 dB at 63 Hz and 2 dB at 200 Hz.

### Cut-only target

The target is the differential minus its largest value in the usable band. The peak, mostly the lowest bass, stays at 0 dB and everything
else comes down. The distance at 1000 Hz is the **midrange cut**. Then you turn the volume up by as much.

**Turning the volume up gives the bass that much more level again.** At the same loudness, the woofer moves as far as with a bass boost: no
filter can change that. What the cut-only way brings is that the limits are fixed:

| | Bass boost or dynamic EQ | Midrange cut |
|---|---|---|
| Gain of the filters | Positive, and largest at the lowest frequencies | 0 dB at most, everywhere |
| Digital clipping | A peak near 0 dBFS plus the boost clips | The filters cannot lift a steady tone above its input level |
| If someone turns the volume up | The boost comes on top, unless the EQ follows the level correctly | No more bass than without the filters at the same volume setting |
| Limiter | How often it works depends on boost and volume together | Sits last; the ceiling holds and nothing is added before it |
| Cost | Headroom, amplifier power and excursion | Volume range and [SNR](#noise) |

- **The bass stays below what it was at the reference level.** The differential is always smaller than the difference between the two levels.
  If the system plays cleanly at the reference level, the compensated bass at the listening level asks less of it. This holds at that
  listening level only.
- **It is no protection against excursion by itself.** Someone can turn the volume up to full. A limiter, a high-pass and a sane amplifier
  gain protect the woofer; see the [driver excursion advisor](driver-excursion-advisor.md).
- **Above the reference level nothing is compensated.** The curve would be inverted there. The report warns, and only the limiter and a
  high-pass, if any, are left in the filters.

This is the cut-only rule of the whole project: see [safety invariants](guides/safety-invariants.md) and
[what to do instead of a boost](guides/rew-and-autoeq-interop.md#what-to-do-instead-of-a-boost).

### Speaker limits

Without a limit, 20 Hz would set the peak, and the whole midrange would pay for bass that a bookshelf speaker does not play at all. So the usable
band begins at `f3_hz`, and what is below never sets the peak. The midrange cut for a reference level of 80 dB:

| f3 | At 70 dB | At 60 dB | At 50 dB | At 40 dB |
|---|---|---|---|---|
| Not given | 4.7 dB | 9.4 dB | 14.0 dB | 18.5 dB |
| 20 Hz | 5.3 dB | 10.5 dB | 15.7 dB | 20.9 dB |
| 30 Hz | 4.8 dB | 9.6 dB | 14.2 dB | 18.8 dB |
| 40 Hz | 4.4 dB | 8.8 dB | 13.1 dB | 17.3 dB |
| 55 Hz | 4.0 dB | 8.0 dB | 11.8 dB | 15.5 dB |
| 80 Hz | 3.5 dB | 6.9 dB | 10.2 dB | 13.3 dB |
| 120 Hz | 2.8 dB | 5.6 dB | 8.3 dB | 10.8 dB |

Below f3 the compensation falls over two octaves, by all of it but at most 12 dB. A low shelf one octave below f3 does this, or the high-pass if
there is one at 0.75 of f3 or higher. A lower high-pass is used together with the shelf.

#### Ported boxes

Below its tuning, a ported box no longer holds the cone, and the low notes that are left standing here move it freely. `f3_hz` stands for the
tuning in this model. If you know the tuning, type that in.

| High-pass / f3, ported | Status | In the filters |
|---|---|---|
| Below 0.5 | `FAIL` | 0.8 of f3 instead |
| 0.5 up to 0.75 | `WARN` | 0.8 of f3 instead |
| 0.75 to 1 | `PASS` | The stated one |
| Above 1 | `WARN`, it takes usable bass away | The stated one |
| None | `WARN`, or `PASS` if nothing is compensated | 0.8 of f3 |

It is a Butterworth high-pass of 24 dB per octave. For a sealed box one is optional and only judged if it is above f3. See
[subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md).

### Noise

The cut lowers the music in the digital part, while the noise of the converter and amplifier stays where it is:

```text
residual SNR = system SNR - midrange cut
```

This is the SNR of the midrange with full-scale input. Listening quietly with a digital volume costs more, which is not counted. If you hear
hiss, lower the gain of the amplifier and turn the digital volume up; see [gain staging](gain-staging.md).

### Headroom and limiter

```text
peak level = -6 dBFS + listening - reference + midrange cut
headroom   = limiter ceiling - peak level
```

The model takes 6 dB of headroom at the reference level for granted. The ceiling can be from -12.0 to -0.1 dBFS. Since the cut is smaller than the
difference between the levels, a ceiling of -6 dBFS or higher never warns up to the reference level. A lower one can:
`reference-level-flat-pass` with `--limiter-dbfs -12` has -6.0 dB and becomes a `WARN`.

The limiter is a clamp for peaks. It distorts when it works, and it stops neither sustained power nor heat. The [limiter advisor](limiter-advisor.md)
helps to find a ceiling for your driver.

### Judgements

| Check | `PASS` | `WARN` | `FAIL` |
|---|---|---|---|
| Midrange cut | Up to 12 dB | Above 12 dB | Above 20 dB |
| Residual SNR | 75 dB or more | Below 75 dB | Below 60 dB |
| Headroom below the limiter | 0 dB or more | Below 0 dB | |
| Listening level above ambient noise | 10 dB or more | Below 10 dB | |
| Session | Up to 240 min | Above 240 min | |
| Listening above the reference level | | Always | |
| High-pass | [see above](#ported-boxes) | | |

240 min is the 4-hour play cap of Garage Audio. The advisor only compares the number you type in. It stops no music, and staying below the cap
does not make a level safe for the ears.

## Use it in CamillaDSP

The snippet has one `filters:` and one `pipeline:` section. The `channels: [0, 1]` form is for CamillaDSP 3 and later; for other channels,
use `camilladsp_yaml(filters, channels=...)`. **Nothing here loads it.** It is meant for a CamillaDSP of your own: the worker of the Docker
stack builds its configuration itself and does not take a file.

1. **Turn the volume down** and keep a copy of the present configuration.
2. **Paste the filters** under the `filters:` that you already have. A second `filters:` or `pipeline:` key makes the file invalid.
3. **Paste the step** into your `pipeline:`, after the input and before any mixer with a crossover, on all channels alike.
4. **Keep one limiter, at the very end.** If the pipeline goes on after this step, take `loudness_limiter` out of it. Put it into the last step of
   every output, or keep the limiter that is there. If both have a ceiling, the lower one counts.
5. **Check the file** with `camilladsp --check config.yml`, and a JSON copy with the [DSP linter](dsp-linter.md).
6. **Load it, then raise the volume slowly**, by at most the midrange cut.

For stereo speakers without a crossover, the merged parts of a configuration look like this. Only the first two loudness filters are shown in
full; `devices` and the other filters stay as they are:

```yaml
filters:
  room_cut:                     # was here before
    type: Biquad
    parameters:
      type: Peaking
      freq: 48.0
      q: 4.0
      gain: -5.0
  loudness_taper:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 27.5
      q: 0.7
      gain: -6.0
  loudness_shelf_1:
    type: Biquad
    parameters:
      type: Highshelf
      freq: 113.6
      q: 0.7
      gain: -2.9
  # loudness_shelf_2, loudness_mid, loudness_presence and loudness_limiter as printed
pipeline:
  - type: Filter
    channels: [0, 1]
    names:
      - room_cut
      - loudness_taper
      - loudness_shelf_1
      - loudness_shelf_2
      - loudness_mid
      - loudness_presence
      - loudness_limiter        # last
```

- **Before you take the filters out, turn the volume down.** Without them the midrange is louder by the whole cut at once.
- **One set fits one level.** It does not follow the volume control. For another listening level, calculate it again.
- **Do not stack it** on another loudness function, such as the one in an amplifier or streamer.
- **Never raise a gain above 0 dB.** `assert_cut_only()` refuses that. It also refuses a value that is not finite, an unknown parameter or type of
  filter, a shelf with a Q above 0.7071, which would overshoot, a second high-pass, and a missing or second limiter.

## Report

| Field | Content |
|---|---|
| `status`, `ok` | The worst finding; `ok` is false only for `FAIL` |
| `inputs`, `preset` | The values used. Given again, `inputs` lead to the same judgement |
| `peak_gain_db`, `peak_frequency_hz` | The largest differential in the usable band, and where it is |
| `midrange_cut_db`, `volume_makeup_db` | The cut at 1000 Hz, and how far the volume goes up for it |
| `system_snr_db`, `residual_snr_db` | Before and after the cut |
| `limiter_dbfs`, `peak_level_dbfs`, `headroom_margin_db`, `ambient_margin_db` | The other margins |
| `bands` | 8 key bands with contours, differential, compensation, target and filter response |
| `subsonic` | Stated, recommended and used high-pass |
| `play_cap` | Session, cap and `within_cap` |
| `eq` | `camilladsp_filters`, `camilladsp_yaml`, `max_fit_error_db` and `warnings` |
| `findings` | `code`, `category`, `severity`, `message` and `recommendation` of each check |
| `recommendations`, `warnings`, `violations` | The same as lists of texts, the failures first in `recommendations` |
| `not_judged` | What was not given or is outside of the standard. **It never counts as passed** |
| `assumptions`, `safety_note` | What the model takes for granted |

## Model Limits & Scope

**Pure tones in a free field.** ISO 226 holds for single tones from straight ahead, without a room, and for listeners from 18 to 25 years with
normal hearing. Music in a garage is none of that. Take the curve as a starting point, and use less if it sounds boomy.

**No room.** Walls, corners and room modes can add far more bass than is compensated here, and dips can take it away. A speaker in a corner may need no
compensation at all. See [room acoustics](room-acoustics.md) and the [SBIR and reflection advisor](sbir-reflection-advisor.md).

**The levels are what you say they are.** They are taken as phon, so as the level of an equally loud 1000 Hz tone. A phone app can be wrong by several
dB, and an A-weighted reading hides most of the bass. The difference between the two levels matters most, so measure both with the same meter, at the
same place and with the same music.

**The filters only approximate the curve.** Four biquads and a shelf cannot follow it exactly. `max_fit_error_db` is the largest deviation in the usable
band, without the high-pass: up to 0.78 dB in the presets that need at most 12 dB, and 2.07 dB in `extreme-attenuation-fail`. The high-pass
takes a little more next to f3. The response is calculated for 48 kHz and differs slightly at other sample rates in the high treble.

**The standard ends.** It covers 20 Hz to 12.5 kHz, and above 80 phon only up to 4 kHz. For a higher level the treble is extrapolated, and
`not_judged` says so. This is the edition of 2003, not the one of 2023.

**f3 is not a safe level.** The model does not know how loud the speaker can play at f3, nor its excursion, distortion or port noise. A `PASS`
says nothing about them.

**One static setting.** It does not follow the volume or the music, and quiet passages get no more than loud ones.

**It does not protect hearing or neighbors.** A `PASS` is about the compensation, not about a safe dose or about what is heard next door.

**It does not replace a room measurement.** Correct the room first and at a normal level, then add this on top.
[Measure, improve, verify](guides/measure-improve-verify.md) shows the way through Garage Audio.

**Read-only, always.** The advisor has no option to apply, load or play anything. All it does is print.
