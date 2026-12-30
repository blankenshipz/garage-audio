# Distortion diagnostics engine

**Find the speaker that is about to fail while it can still be saved.** A frequency response can look perfect while a voice coil already scrapes
in its gap. The harmonics show it: this engine reads the distortion of a measured sweep and tells you what is probably wrong, where, and what to do next.

- **Catch rub and buzz early.** Workshop sawdust in the gap or a coil that starts to rub shows up in H4 to H9, before the driver burns out.
- **Do not replace a good subwoofer.** A buzz at 62 Hz only is more likely the garage-door track than the cone.
- **See the limits before you hear them.** Odd harmonics give away a subwoofer at Xmax or a clipping amplifier, and THD a tweeter under stress.
- **Track the drift over months.** Keep one sweep as a baseline. `compare` warns of wear even while every value is still within its limit.

Try it now, without a microphone, from the root of the checkout:

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset garage_door_rattle_62hz_warn
```

Then **[measure your own speakers](#your-own-measurement) while they are healthy**. That baseline is what you will want when something sounds
wrong next year.

The code is in `garage_audio/distortion_diagnostics_engine.py` (standard library only), and works as a command and [from Python](#from-python). It is
read-only: it opens no audio device or network connection, plays nothing and applies nothing. It does not record either: the harmonics come from your
measurement software. **A finding names the likely cause and is no proof.** Read the [limits of the method](#limits-of-the-method) too.

## When to use it

| Where | What you hear or plan | What to look at |
|---|---|---|
| Garage with a metal door | A buzz on some bass notes only | [Garage door at 62 Hz](#a-buzz-at-62-hz-the-garage-door) |
| Workshop with a table saw | Vocals and bass scrape, even at low level | [Sawdust and rub and buzz](#workshop-sawdust-rub-and-buzz) |
| Subwoofer at a party | Deep bass turns into a hard knock | [Subwoofer at Xmax](#a-subwoofer-at-xmax) |
| Bi-amped tops | Treble gets harsh after an hour | [Tweeter stress](#a-tweeter-under-stress) |
| Any system that worked last spring | Something is different | [Baseline against current](#has-it-got-worse-baseline-against-current) |

Related pages:

- The [sweep advisor](sweep-advisor.md) and the [measurement workflow](measurement-workflow.md) cover a safe and clean measurement.
- The [driver excursion advisor](driver-excursion-advisor.md) calculates how close to Xmax a woofer gets, and the
  [thermal compression advisor](thermal-compression-advisor.md) how hot its voice coil gets.
- The [vibration advisor](vibration-advisor.md) helps against rattles, the [limiter advisor](limiter-advisor.md) with the ceiling, and the
  [active bi-amp crossover guide](guides/active-biamp-crossover-guide.md) with the tweeter high-pass.

## Quickstart

The outputs on this page are complete and unchanged. `echo "exit $?"` shows the exit status: 0 for `PASS` and `WARN`, 1 for `FAIL`, 2 for
[invalid input](#exit-status-and-error-codes).

### List the presets

```sh
python3 -m garage_audio.distortion_diagnostics_engine presets; echo "exit $?"
```

```text
Presets:
  healthy_garage_2_1_clean             PASS  2.1 system with a healthy subwoofer and healthy mains
  sub_xmax_odd_harmonic_warn           WARN  subwoofer close to Xmax: H3 and H5 rise steeply below 32 Hz
  voice_coil_rub_buzz_fail             FAIL  midwoofer with a rubbing voice coil: high orders from 100 to 250 Hz
  garage_door_rattle_62hz_warn         WARN  garage door track that rattles at 62 Hz only
  tweeter_stress_distortion_fail       FAIL  bi-amped tweeter that is driven far too hard
  amp_clipping_imd_fail                FAIL  amplifier that clips: odd harmonics and strong intermodulation
  unsafe_sweep_level_fail              FAIL  healthy system that was swept at -6 dBFS
  positive_gain_fail                   FAIL  healthy system with an EQ boost of 3 dB
  asymmetrical_suspension_offset_warn  WARN  subwoofer with a sagging suspension: dominant H2
  biamp_tweeter_hpf_missing_fail       FAIL  bi-amped tweeter without a stated high-pass
exit 0
```

### A healthy system: PASS

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset healthy_garage_2_1_clean; echo "exit $?"
```

```text
Distortion diagnosis: PASS (healthy_garage_2_1_clean)
  Sweep level -18 dBFS, 18 points
  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB
  subwoofer        2.17        25         0.44          91.6        1.6
  midwoofer        0.70       100         0.14          93.8        3.8
  tweeter          0.45      3150         0.08          88.4        3.4
  IMD         SMPTE 0.40 %, CCIF 0.23 %
       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %
       25    88.0    2.17   -33.3    1.58    1.41    0.25     0.44
     31.5    90.0    1.72   -35.3    1.26    1.12    0.20     0.35
       40    92.0    1.31   -37.7    1.00    0.79    0.14     0.27
       50    92.0    1.04   -39.7    0.79    0.63    0.11     0.21
       62    92.0    0.89   -41.0    0.71    0.50    0.10     0.19
       80    91.0    0.79   -42.0    0.63    0.45    0.09     0.17
      100    90.0    0.70   -43.1    0.56    0.40    0.08     0.14
      125    90.0    0.63   -44.1    0.50    0.35    0.07     0.13
      160    89.0    0.60   -44.4    0.50    0.32    0.06     0.11
      200    89.0    0.54   -45.4    0.45    0.28    0.06     0.10
      250    89.0    0.48   -46.4    0.40    0.25    0.05     0.09
      500    88.0    0.38   -48.4    0.32    0.20    0.04     0.07
     1000    88.0    0.37   -48.6    0.32    0.18    0.04     0.07
     2000    87.0    0.41   -47.7    0.35    0.20    0.04     0.08
     3150    87.0    0.45   -46.9    0.40    0.20    0.04     0.07
     5000    86.0    0.40   -47.9    0.35    0.18    0.03     0.06
     8000    85.0    0.36   -48.9    0.32    0.16    0.03     0.05
    12500    83.0    0.32   -49.9    0.28    0.14    0.03     0.05
Findings:
  [PASS] SAFETY_BOUNDS_OK: The stated levels and settings are safe.
  [PASS] DISTORTION_OK: The measured distortion is within all limits.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 0
```

- **THD max** is the highest total harmonic distortion in the band, and **at Hz** its frequency.
- **H4-H9 max** is the highest rub and buzz.
- **clean SPL** is the estimated level at which the weakest point of the band reaches the THD warn limit. **margin** is how far that is above your target.
- **Not judged**, if it is there, lists what you did not state. It never counts as passed.

### Compare two sweeps

```sh
python3 -m garage_audio.distortion_diagnostics_engine compare --baseline-preset healthy_garage_2_1_clean --current-preset healthy_garage_2_1_clean; echo "exit $?"
```

```text
Distortion comparison: PASS, regression PASS
  Baseline  PASS (healthy_garage_2_1_clean)
  Current   PASS (healthy_garage_2_1_clean)
  18 matched points; the largest rise in percentage points and dB:
  Band           THD  THD dB  H4-H9      H2   H3+H5  clean SPL dB
  subwoofer    +0.00    +0.0  +0.00   +0.00   +0.00          +0.0
  midwoofer    +0.00    +0.0  +0.00   +0.00   +0.00          +0.0
  tweeter      +0.00    +0.0  +0.00   +0.00   +0.00          +0.0
  IMD         SMPTE +0.00, CCIF +0.00
Findings:
  [PASS] REGRESSION_OK: Nothing got notably worse.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 0
```

### JSON for scripts

Every command takes `--json`. The report has `status`, `ok`, `findings`, `bands`, `points`, `imd`, `settings` and `not_judged`:

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset voice_coil_rub_buzz_fail --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
print(report["status"], report["ok"])
for item in report["findings"]:
    print(item["severity"], item["code"], item["band"], item["freq_hz"], item["value"])'
```

```text
FAIL False
FAIL RUB_BUZZ_MECHANICAL_FAULT midwoofer 160.0 4.309488
WARN CLEAN_HEADROOM_LOW midwoofer 160.0 -4.467217
PASS SAFETY_BOUNDS_OK None None None
```

### All limits

```sh
python3 -m garage_audio.distortion_diagnostics_engine thresholds; echo "exit $?"
```

```text
Thresholds:
  schema_version: 1
  bands_hz:
    subwoofer: 20 to 100
    midwoofer: 100 to 2000
    tweeter: 2000 to 20000
  distortion:
    thd_percent:
      subwoofer:
        warn_above: 5
        fail_above: 15
      midwoofer:
        warn_above: 3
        fail_above: 10
      tweeter:
        warn_above: 1.5
        fail_above: 5
    rub_buzz_percent:
      subwoofer:
        warn_above: 1
        fail_above: 3
      midwoofer:
        warn_above: 0.5
        fail_above: 1.5
      tweeter:
        warn_above: 0.5
        fail_above: 1.5
    h2_percent:
      subwoofer:
        warn_above: 4
        fail_above: 12
      midwoofer:
        warn_above: 2.5
        fail_above: 8
      tweeter:
        warn_above: 1.2
        fail_above: 4
    h3_h5_percent:
      subwoofer:
        warn_above: 3
        fail_above: 10
      midwoofer:
        warn_above: 2
        fail_above: 6
      tweeter:
        warn_above: 1
        fail_above: 3
  imd_percent:
    smpte:
      warn_above: 1
      fail_above: 3
    ccif:
      warn_above: 1
      fail_above: 3
  classification:
    odd_over_even_min: 1.5
    h2_over_h3_min: 2
    rattle_hz: 40 to 300
    rattle_half_width_octaves: 0.4
    steep_db_per_octave: 6
  headroom_margin_db:
    warn_below: 0
    fail_below: -6
    max_extrapolation_db: 12
  regression:
    rise_db:
      warn_above: 3
      fail_above: 6
    rise_share_of_warn_limit:
      warn_above: 0.25
      fail_above: 1
    clean_spl_loss_db:
      warn_above: 3
      fail_above: 6
    spl_shift_db: 3
    sweep_level_mismatch_db: 0.5
    match_octaves: 0.020833
  safety:
    max_sweep_level_dbfs: -12
    max_identify_level_dbfs: -20
    max_eq_gain_db: 0
    limiter_dbfs: -12 to -0.1
    min_tweeter_hpf_hz: 800
    delay_ms: 0 to 20
    max_play_cap_min: 240
  input:
    max_bytes: 2097152
    max_depth: 32
    max_points: 2000
exit 0
```

`diagnose --all` judges all presets at once. Its exit status is 1, as some of them are meant to fail.

## Your own measurement

1. Measure with a level at or below **-12 dBFS**. Wear ear protection, and stop at once if a driver scrapes or smells.
2. Read the level of the fundamental and H2 to H9 at some frequencies from your measurement software. Third octaves are enough, and
   20 to 30 points are plenty.
3. Write them into a JSON file. State the `unit`, `percent` or `dBc`. It is never guessed. H2 and H3 are required; without H4 to H9 there is no rub and buzz.

Here three points of a midwoofer, measured in March. Do not commit such files to the repository.

```sh
cat > march.json <<'EOF'
{
  "name": "left midwoofer, March",
  "unit": "percent",
  "sweep_level_dbfs": -18,
  "target_spl_db": 90,
  "points": [
    {"freq_hz": 100, "spl_db": 90, "harmonics": {"H2": 0.60, "H3": 0.40, "H4": 0.08, "H5": 0.07, "H6": 0.04, "H7": 0.03, "H8": 0.02, "H9": 0.02}},
    {"freq_hz": 160, "spl_db": 90, "harmonics": {"H2": 0.50, "H3": 0.35, "H4": 0.07, "H5": 0.06, "H6": 0.04, "H7": 0.03, "H8": 0.02, "H9": 0.02}},
    {"freq_hz": 250, "spl_db": 90, "harmonics": {"H2": 0.40, "H3": 0.30, "H4": 0.06, "H5": 0.05, "H6": 0.03, "H7": 0.03, "H8": 0.02, "H9": 0.02}}
  ]
}
EOF
python3 -m garage_audio.distortion_diagnostics_engine diagnose --input march.json; echo "exit $?"
```

```text
Distortion diagnosis: PASS (left midwoofer, March)
  Sweep level -18 dBFS, 3 points
  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB
  subwoofer           -         -            -             -          -
  midwoofer        0.73       100         0.12          94.9        4.9
  tweeter             -         -            -             -          -
  IMD         SMPTE - %, CCIF - %
       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %
      100    90.0    0.73   -42.7    0.60    0.40    0.07     0.12
      160    90.0    0.62   -44.2    0.50    0.35    0.06     0.11
      250    90.0    0.51   -45.9    0.40    0.30    0.05     0.09
Findings:
  [PASS] SAFETY_BOUNDS_OK: The stated levels and settings are safe.
  [PASS] DISTORTION_OK: The measured distortion is within all limits.
Not judged:
  - subwoofer: no point was measured
  - tweeter: no point was measured
  - smpte: intermodulation is not given
  - ccif: intermodulation is not given
  - identify_level_dbfs: is not given
  - eq: is not given
  - limiter_dbfs: is not given
  - play_cap_min: is not given
  - delays_ms: is not given
  - tweeter_hpf_hz: is required if the tweeter has its own amplifier; state active_tweeter
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 0
```

`--input -` reads from stdin. `presets --json` prints the measurements of all presets, which are good templates.

| Field | Meaning |
|---|---|
| `sweep_level_dbfs` | Required. Level of the sweep |
| `points` | Required. 1 to 2000 points with `freq_hz` (20 to 20000), `spl_db` (0 to 160), `harmonics` and an optional `unit` |
| `unit` | `dBc` or `percent`. A harmonic can also be `{"value": -52, "unit": "dBc"}`. The closest unit counts |
| `target_spl_db` | Level you want to reach, as one number or as an object with a number per band |
| `imd` | `smpte_percent` or `smpte_sidebands_dbc`, and `ccif_percent` or `ccif_sidebands_dbc` |
| `identify_level_dbfs`, `eq`, `limiter_dbfs`, `active_tweeter`, `tweeter_hpf_hz`, `delays_ms`, `play_cap_min` | Settings to check against the [safety bounds](#safety-bounds) |
| `name` | Up to 120 printable ASCII characters |

An unknown field is refused, because a misspelled limit must not go unnoticed.

## Troubleshooting walkthroughs

### A buzz at 62 Hz: the garage door

Something buzzes on a few bass notes, and the subwoofer is the first suspect:

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset garage_door_rattle_62hz_warn; echo "exit $?"
```

```text
Distortion diagnosis: WARN (garage_door_rattle_62hz_warn)
  Sweep level -18 dBFS, 18 points
  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB
  subwoofer        2.17        25         1.75          91.6        1.6
  midwoofer        0.70       100         0.14          93.8        3.8
  tweeter          0.45      3150         0.08          88.4        3.4
  IMD         SMPTE 0.40 %, CCIF 0.23 %
       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %
       25    88.0    2.17   -33.3    1.58    1.41    0.25     0.44
     31.5    90.0    1.72   -35.3    1.26    1.12    0.20     0.35
       40    92.0    1.31   -37.7    1.00    0.79    0.14     0.27
       50    92.0    1.04   -39.7    0.79    0.63    0.11     0.21
       62    92.0    2.05   -33.8    0.79    0.71    0.89     1.75
       80    91.0    0.79   -42.0    0.63    0.45    0.09     0.17
      100    90.0    0.70   -43.1    0.56    0.40    0.08     0.14
      125    90.0    0.63   -44.1    0.50    0.35    0.07     0.13
      160    89.0    0.60   -44.4    0.50    0.32    0.06     0.11
      200    89.0    0.54   -45.4    0.45    0.28    0.06     0.10
      250    89.0    0.48   -46.4    0.40    0.25    0.05     0.09
      500    88.0    0.38   -48.4    0.32    0.20    0.04     0.07
     1000    88.0    0.37   -48.6    0.32    0.18    0.04     0.07
     2000    87.0    0.41   -47.7    0.35    0.20    0.04     0.08
     3150    87.0    0.45   -46.9    0.40    0.20    0.04     0.07
     5000    86.0    0.40   -47.9    0.35    0.18    0.03     0.06
     8000    85.0    0.36   -48.9    0.32    0.16    0.03     0.05
    12500    83.0    0.32   -49.9    0.28    0.14    0.03     0.05
Findings:
  [WARN] ENCLOSURE_OR_GARAGE_RATTLE, subwoofer: H4 to H9 at 62 Hz: 1.75 %, above the limit of 1 %.
      Cause: A sharp peak of the harmonics at one bass frequency points to something that rattles along: the garage door track, a tool drawer or a loose cabinet screw.
      - Play a quiet tone at this frequency, at or below -20 dBFS, and hold the door track, drawers and shelves one after another until the noise stops.
      - Tighten the cabinet and driver screws evenly and by hand.
      - Put felt or foam tape on the part that rattles, and move loose tools away from the speaker.
      - Repeat the sweep with the microphone close to the cone. If the peak stays, treat it as a driver fault.
  [PASS] SAFETY_BOUNDS_OK: The stated levels and settings are safe.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 0
```

H4 to H9 are at 1.75 % at 62 Hz, but near 0.2 % at 50 and 80 Hz. A damaged driver is rarely that selective; a door track with a resonance is. So:

1. Play a tone of 62 Hz at or below -20 dBFS and hold the track, the drawers and the shelves one after another.
2. When it stops, put felt or foam tape there and tighten the screws.
3. Still there? Repeat the sweep with the microphone close to the cone. **If the peak stays, treat it as a driver fault.**

The peak counts as sharp only if H4 to H9 fall to half or less on both sides within 0.4 octaves. If you did not measure close enough to the peak on both
sides, the engine assumes the worse case, a driver fault.

### Workshop sawdust: rub and buzz

After a winter of sawing, the midwoofer scrapes:

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset voice_coil_rub_buzz_fail; echo "exit $?"
```

```text
Distortion diagnosis: FAIL (voice_coil_rub_buzz_fail)
  Sweep level -18 dBFS, 18 points
  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB
  subwoofer        2.17        25         0.44          91.6        1.6
  midwoofer        4.47       160         4.31          85.5       -4.5
  tweeter          0.45      3150         0.08          88.4        3.4
  IMD         SMPTE 0.40 %, CCIF 0.23 %
       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %
       25    88.0    2.17   -33.3    1.58    1.41    0.25     0.44
     31.5    90.0    1.72   -35.3    1.26    1.12    0.20     0.35
       40    92.0    1.31   -37.7    1.00    0.79    0.14     0.27
       50    92.0    1.04   -39.7    0.79    0.63    0.11     0.21
       62    92.0    0.89   -41.0    0.71    0.50    0.10     0.19
       80    91.0    0.79   -42.0    0.63    0.45    0.09     0.17
      100    90.0    2.04   -33.8    0.79    0.63    0.89     1.77
      125    90.0    3.70   -28.6    0.89    0.79    1.78     3.50
      160    89.0    4.47   -27.0    0.89    0.79    2.24     4.31
      200    89.0    3.37   -29.4    0.79    0.71    1.58     3.20
      250    89.0    1.51   -36.4    0.63    0.50    0.63     1.27
      500    88.0    0.38   -48.4    0.32    0.20    0.04     0.07
     1000    88.0    0.37   -48.6    0.32    0.18    0.04     0.07
     2000    87.0    0.41   -47.7    0.35    0.20    0.04     0.08
     3150    87.0    0.45   -46.9    0.40    0.20    0.04     0.07
     5000    86.0    0.40   -47.9    0.35    0.18    0.03     0.06
     8000    85.0    0.36   -48.9    0.32    0.16    0.03     0.05
    12500    83.0    0.32   -49.9    0.28    0.14    0.03     0.05
Findings:
  [FAIL] RUB_BUZZ_MECHANICAL_FAULT, midwoofer: H4 to H9 at 160 Hz: 4.31 %, above the limit of 1.5 %.
      Cause: High-order harmonics H4 to H9 point to a mechanical fault in the driver: a rubbing voice coil, a torn surround, a loose dust cap or workshop sawdust in the gap.
      - Stop loud playback on this driver until it is checked.
      - With the amplifier off, push the cone evenly with spread fingers: scraping means a rubbing voice coil.
      - Look at the surround and the dust cap for tears and loose glue; re-glue them or have the driver reconed.
      - Vacuum sawdust from around the driver with a soft brush, never with compressed air, and keep the grille on.
      - Repeat the same sweep at the same level and compare.
  [WARN] CLEAN_HEADROOM_LOW, midwoofer: Clean up to 85.5 dB at 160 Hz, 4.5 dB below the target of 90 dB.
      Cause: The band cannot reach the target level with clean sound.
      - Lower the target level or sit closer to the speakers.
      - Move the crossover so that the weaker driver gets less of the band.
      - Use a driver with more output. Do not raise the EQ.
  [PASS] SAFETY_BOUNDS_OK: The stated levels and settings are safe.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 1
```

H4 to H9 are high over more than an octave, and not at one frequency. That speaks against a rattle and for the driver. H2 and H3 alone stay below 1 %.

1. Stop loud playback on this driver, and switch the amplifier off before you touch it.
2. Vacuum with a soft brush. **Never use compressed air:** it blows the dust into the gap.
3. Push the cone in evenly. If you feel or hear scraping, the driver needs a recone or a replacement.
4. Repeat the same sweep at the same level.

### A subwoofer at Xmax

The bass is fine down to 40 Hz, and below that it knocks:

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset sub_xmax_odd_harmonic_warn; echo "exit $?"
```

```text
Distortion diagnosis: WARN (sub_xmax_odd_harmonic_warn)
  Sweep level -18 dBFS, 18 points
  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB
  subwoofer        7.19        25         1.75          90.8        0.8
  midwoofer        0.70       100         0.14          93.8        3.8
  tweeter          0.45      3150         0.08          88.4        3.4
  IMD         SMPTE 0.40 %, CCIF 0.23 %
       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %
       25    94.0    7.19   -22.9    2.00    6.68    1.58     1.75
     31.5    95.0    3.99   -28.0    1.58    3.55    0.79     0.91
       40    92.0    1.31   -37.7    1.00    0.79    0.14     0.27
       50    92.0    1.04   -39.7    0.79    0.63    0.11     0.21
       62    92.0    0.89   -41.0    0.71    0.50    0.10     0.19
       80    91.0    0.79   -42.0    0.63    0.45    0.09     0.17
      100    90.0    0.70   -43.1    0.56    0.40    0.08     0.14
      125    90.0    0.63   -44.1    0.50    0.35    0.07     0.13
      160    89.0    0.60   -44.4    0.50    0.32    0.06     0.11
      200    89.0    0.54   -45.4    0.45    0.28    0.06     0.10
      250    89.0    0.48   -46.4    0.40    0.25    0.05     0.09
      500    88.0    0.38   -48.4    0.32    0.20    0.04     0.07
     1000    88.0    0.37   -48.6    0.32    0.18    0.04     0.07
     2000    87.0    0.41   -47.7    0.35    0.20    0.04     0.08
     3150    87.0    0.45   -46.9    0.40    0.20    0.04     0.07
     5000    86.0    0.40   -47.9    0.35    0.18    0.03     0.06
     8000    85.0    0.36   -48.9    0.32    0.16    0.03     0.05
    12500    83.0    0.32   -49.9    0.28    0.14    0.03     0.05
Findings:
  [WARN] SYMMETRICAL_CLIPPING_OR_XMAX, subwoofer: H3 and H5 at 25 Hz: 6.87 %, above the limit of 3 %. The odd harmonics rise steeply towards this frequency.
      Cause: Dominant odd harmonics H3 and H5 point to symmetrical limiting: the amplifier clips or the driver reaches its excursion limit Xmax.
      - Lower the level by 3 to 6 dB and repeat the sweep: a steep fall of H3 confirms it.
      - Look for the clip light of the amplifier and check its supply voltage and gain setting.
      - Below the tuning of a ported box, add a subsonic high-pass; cut the bass instead of raising it.
      - Lower the limiter ceiling so that the amplifier stays out of clipping.
  [PASS] SAFETY_BOUNDS_OK: The stated levels and settings are safe.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 0
```

H3 and H5 dominate and rise steeply towards 25 Hz. That is symmetrical limiting: the cone runs into its stops on both sides, or the amplifier clips. To
tell them apart, look at the clip light, and see whether H3 is also high at higher frequencies: a clipping amplifier is not limited to the deep bass.

1. Turn the level down by 3 to 6 dB and repeat the sweep. A steep fall of H3 confirms the limit.
2. Add a subsonic high-pass, above all on a ported box, or cut the deep bass. **Never boost it.**
3. Set the limiter lower.

### A tweeter under stress

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset tweeter_stress_distortion_fail; echo "exit $?"
```

```text
Distortion diagnosis: FAIL (tweeter_stress_distortion_fail)
  Sweep level -18 dBFS, 18 points
  Band        THD max %     at Hz  H4-H9 max %  clean SPL dB  margin dB
  subwoofer        2.17        25         0.44          91.6        1.6
  midwoofer        0.70       100         0.14          93.8        3.8
  tweeter          8.48      5000         0.63          82.0       -3.0
  IMD         SMPTE 0.40 %, CCIF 0.23 %
       Hz  SPL dB   THD %  THD dB    H2 %    H3 %    H5 %  H4-H9 %
       25    88.0    2.17   -33.3    1.58    1.41    0.25     0.44
     31.5    90.0    1.72   -35.3    1.26    1.12    0.20     0.35
       40    92.0    1.31   -37.7    1.00    0.79    0.14     0.27
       50    92.0    1.04   -39.7    0.79    0.63    0.11     0.21
       62    92.0    0.89   -41.0    0.71    0.50    0.10     0.19
       80    91.0    0.79   -42.0    0.63    0.45    0.09     0.17
      100    90.0    0.70   -43.1    0.56    0.40    0.08     0.14
      125    90.0    0.63   -44.1    0.50    0.35    0.07     0.13
      160    89.0    0.60   -44.4    0.50    0.32    0.06     0.11
      200    89.0    0.54   -45.4    0.45    0.28    0.06     0.10
      250    89.0    0.48   -46.4    0.40    0.25    0.05     0.09
      500    88.0    0.38   -48.4    0.32    0.20    0.04     0.07
     1000    88.0    0.37   -48.6    0.32    0.18    0.04     0.07
     2000    95.0    3.47   -29.2    2.82    2.00    0.18     0.33
     3150    97.0    7.20   -22.9    5.62    4.47    0.32     0.54
     5000    97.0    8.48   -21.4    6.31    5.62    0.40     0.63
     8000    96.0    4.55   -26.8    3.55    2.82    0.20     0.37
    12500    83.0    0.32   -49.9    0.28    0.14    0.03     0.05
Findings:
  [FAIL] TWEETER_THERMAL_STRESS_FAIL, tweeter: THD at 5000 Hz: 8.48 %, above the limit of 5 %.
      Cause: High distortion above 2 kHz points to a tweeter under thermal or excursion stress.
      - Lower the tweeter level now and let the voice coil cool down.
      - Check that the tweeter high-pass is at 800 Hz or above, and better one octave above the resonance of the tweeter.
      - Check that the limiter ceiling is from -12.0 to -0.1 dBFS and lower it if the tweeter runs loud for long.
      - If the distortion stays at a low level, replace the diaphragm or the tweeter.
  [WARN] RUB_BUZZ_MECHANICAL_FAULT, tweeter: H4 to H9 at 5000 Hz: 0.63 %, above the limit of 0.5 %.
      Cause: High-order harmonics H4 to H9 point to a mechanical fault in the driver: a rubbing voice coil, a torn surround, a loose dust cap or workshop sawdust in the gap.
      - Stop loud playback on this driver until it is checked.
      - With the amplifier off, push the cone evenly with spread fingers: scraping means a rubbing voice coil.
      - Look at the surround and the dust cap for tears and loose glue; re-glue them or have the driver reconed.
      - Vacuum sawdust from around the driver with a soft brush, never with compressed air, and keep the grille on.
      - Repeat the same sweep at the same level and compare.
  [WARN] CLEAN_HEADROOM_LOW, tweeter: Clean up to 82.0 dB at 5000 Hz, 3.0 dB below the target of 85 dB.
      Cause: The band cannot reach the target level with clean sound.
      - Lower the target level or sit closer to the speakers.
      - Move the crossover so that the weaker driver gets less of the band.
      - Use a driver with more output. Do not raise the EQ.
  [PASS] SAFETY_BOUNDS_OK: The stated levels and settings are safe.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 1
```

Two things come together: far too much level and a high-pass at 1800 Hz that is within the bounds, but may still be too low for this tweeter. 800 Hz is the
hard lower bound and not a recommendation. Turn the tweeter down first, then check the data sheet.

### Has it got worse? Baseline against current

In September the midwoofer from [above](#your-own-measurement) is measured again, with the same microphone position and the same level:

```sh
cat > september.json <<'EOF'
{
  "name": "left midwoofer, September",
  "unit": "percent",
  "sweep_level_dbfs": -18,
  "target_spl_db": 90,
  "points": [
    {"freq_hz": 100, "spl_db": 90, "harmonics": {"H2": 0.62, "H3": 0.42, "H4": 0.10, "H5": 0.09, "H6": 0.06, "H7": 0.05, "H8": 0.04, "H9": 0.04}},
    {"freq_hz": 160, "spl_db": 90, "harmonics": {"H2": 0.53, "H3": 0.38, "H4": 0.18, "H5": 0.17, "H6": 0.15, "H7": 0.14, "H8": 0.12, "H9": 0.11}},
    {"freq_hz": 250, "spl_db": 90, "harmonics": {"H2": 0.42, "H3": 0.31, "H4": 0.09, "H5": 0.08, "H6": 0.06, "H7": 0.05, "H8": 0.04, "H9": 0.04}}
  ]
}
EOF
python3 -m garage_audio.distortion_diagnostics_engine compare --baseline march.json --current september.json; echo "exit $?"
```

```text
Distortion comparison: WARN, regression WARN
  Baseline  PASS (left midwoofer, March)
  Current   PASS (left midwoofer, September)
  3 matched points; the largest rise in percentage points and dB:
  Band           THD  THD dB  H4-H9      H2   H3+H5  clean SPL dB
  subwoofer        -       -      -       -       -             -
  midwoofer    +0.13    +1.6  +0.25   +0.03   +0.06          -1.9
  tweeter          -       -      -       -       -             -
  IMD         SMPTE -, CCIF -
Findings:
  [WARN] RUB_BUZZ_REGRESSION, midwoofer: H4 to H9 at 160 Hz rose from 0.11 % to 0.36 %.
      Cause: Rub and buzz has risen since the baseline: beginning wear, a loose part or sawdust in the gap.
      - Vacuum the driver with a soft brush and check the surround and the dust cap.
      - Tighten the cabinet screws and look for new rattles in the garage.
      - Measure again within a week and replace the driver if it rises further.
Not compared:
  - smpte: intermodulation is not given in both
  - ccif: intermodulation is not given in both
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 0
```

**The current sweep alone would be a `PASS`**, as 0.36 % is within the limit of 0.5 %. Only the comparison shows that rub and buzz has more than
tripled. Now is the time for the soft brush, not for a new driver.

- **regression** is about the change alone. The status before it also includes the faults of the current sweep and unsafe settings in either file, so an
  old fault stays a `FAIL` even if nothing changed.
- Use the same frequencies. Points match within 1/48 octave, and what has no match is listed under **Not compared**.
- Use the same level. Distortion depends on it, so a difference of more than 0.5 dB is a `WARN`. A quieter sweep can hide a fault.
- A current sweep that is too quiet to reach the THD limit is never taken as proof of lost clean SPL. That is listed under **Not compared**, too.

A full-blown failure against a healthy baseline looks like this:

```sh
python3 -m garage_audio.distortion_diagnostics_engine compare --baseline-preset healthy_garage_2_1_clean --current-preset voice_coil_rub_buzz_fail; echo "exit $?"
```

```text
Distortion comparison: FAIL, regression FAIL
  Baseline  PASS (healthy_garage_2_1_clean)
  Current   FAIL (voice_coil_rub_buzz_fail)
  18 matched points; the largest rise in percentage points and dB:
  Band           THD  THD dB  H4-H9      H2   H3+H5  clean SPL dB
  subwoofer    +0.00    +0.0  +0.00   +0.00   +0.00          +0.0
  midwoofer    +3.87   +17.4  +4.20   +0.39   +2.05          -8.2
  tweeter      +0.00    +0.0  +0.00   +0.00   +0.00          +0.0
  IMD         SMPTE +0.00, CCIF +0.00
Findings:
  [FAIL] THD_REGRESSION, midwoofer: THD at 160 Hz rose from 0.60 % to 4.47 %.
      Cause: The total harmonic distortion has risen since the baseline: wear of the driver or a weaker amplifier.
      - Repeat both measurements with the same microphone position and level to confirm the change.
      - Exchange the amplifier channels: if the rise moves along, it is the amplifier, otherwise the driver.
  [FAIL] RUB_BUZZ_REGRESSION, midwoofer: H4 to H9 at 160 Hz rose from 0.11 % to 4.31 %.
      Cause: Rub and buzz has risen since the baseline: beginning wear, a loose part or sawdust in the gap.
      - Vacuum the driver with a soft brush and check the surround and the dust cap.
      - Tighten the cabinet screws and look for new rattles in the garage.
      - Measure again within a week and replace the driver if it rises further.
  [FAIL] ODD_ORDER_REGRESSION, midwoofer: H3 and H5 at 160 Hz rose from 0.32 % to 2.38 %.
      Cause: H3 and H5 have risen since the baseline: less excursion reserve or an amplifier that clips earlier.
      - Check the supply voltage and the gain settings of the amplifier.
      - Check that the subsonic high-pass and the limiter are still active.
  [FAIL] HEADROOM_REGRESSION, midwoofer: The clean SPL fell from 93.8 dB to 85.5 dB.
      Cause: The clean SPL of the band has fallen since the baseline.
      - Lower the target level until the cause is found.
      - Check the driver and the amplifier of this band.
  [FAIL] RUB_BUZZ_MECHANICAL_FAULT (current), midwoofer: H4 to H9 at 160 Hz: 4.31 %, above the limit of 1.5 %.
      Cause: High-order harmonics H4 to H9 point to a mechanical fault in the driver: a rubbing voice coil, a torn surround, a loose dust cap or workshop sawdust in the gap.
      - Stop loud playback on this driver until it is checked.
      - With the amplifier off, push the cone evenly with spread fingers: scraping means a rubbing voice coil.
      - Look at the surround and the dust cap for tears and loose glue; re-glue them or have the driver reconed.
      - Vacuum sawdust from around the driver with a soft brush, never with compressed air, and keep the grille on.
      - Repeat the same sweep at the same level and compare.
  [WARN] CLEAN_HEADROOM_LOW (current), midwoofer: Clean up to 85.5 dB at 160 Hz, 4.5 dB below the target of 90 dB.
      Cause: The band cannot reach the target level with clean sound.
      - Lower the target level or sit closer to the speakers.
      - Move the crossover so that the weaker driver gets less of the band.
      - Use a driver with more output. Do not raise the EQ.
Nothing was played or changed. Never raise the level to search for a fault: sweeps stay at or below -12 dBFS, identify tones at or below -20 dBFS, and EQ only cuts.
exit 1
```

## Safety bounds

These bounds are fixed. No option raises them, and they are compared exactly, without tolerance or rounding. A value outside is a finding with the severity
`FAIL` and exit status 1, however clean the sound is. A value that is no finite number, such as `NaN`, `true` or `"-18"`, is refused with exit status 2.

| Field | Allowed | Code if outside | Exit |
|---|---|---|---|
| `sweep_level_dbfs` | At or below -12.0 dBFS | `UNSAFE_SWEEP_LEVEL` | 1 |
| `identify_level_dbfs` | At or below -20.0 dBFS | `UNSAFE_IDENTIFY_LEVEL` | 1 |
| `gain_db` of every filter in `eq` | At or below 0.0 dB, cuts only | `POSITIVE_EQ_GAIN` | 1 |
| `limiter_dbfs` | -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_RANGE` | 1 |
| `tweeter_hpf_hz` | At or above 800.0 Hz | `TWEETER_HPF_TOO_LOW` | 1 |
| `tweeter_hpf_hz` with `active_tweeter: true` | Must be stated | `TWEETER_HPF_MISSING` | 1 |
| Every delay in `delays_ms` | 0.0 to 20.0 ms | `DELAY_OUT_OF_RANGE` | 1 |
| `play_cap_min` | Above 0 and up to 240 minutes | `PLAY_CAP_OUT_OF_RANGE` | 1 |

A setting that you do not state is listed under **Not judged**. Only `sweep_level_dbfs` is always required. State `active_tweeter` if the tweeter has its own
amplifier, as the engine cannot know that.

```sh
python3 -m garage_audio.distortion_diagnostics_engine diagnose --preset unsafe_sweep_level_fail | grep -A 4 -F '[FAIL]'
```

```text
  [FAIL] UNSAFE_SWEEP_LEVEL: -6.0 dBFS is above the ceiling of -12 dBFS.
      Cause: The measurement sweep is louder than the ceiling of -12 dBFS and can destroy a driver.
      - Set the sweep to -12 dBFS or lower and measure again.
      - If the result is too noisy, use a longer sweep or a closer microphone, not a louder sweep.
  [PASS] DISTORTION_OK: The measured distortion is within all limits.
```

### Exit status and error codes

| Exit | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. **A script that must react to `WARN` has to read `status`** |
| 1 | `FAIL` |
| 2 | Invalid input, wrong arguments, or a report that could not be written, for example to a full disk |

A reader that stops early, such as `| head`, does not change the status and causes no message. With exit status 2 there is one line on stderr. With `--json`,
invalid input also gives an object with `code` and `message` on stdout:

```sh
echo '{"sweep_level_dbfs": NaN}' | python3 -m garage_audio.distortion_diagnostics_engine diagnose --input - --json 2>/dev/null; echo "exit $?"
```

```text
{
  "code": "invalid_json",
  "message": "input: NaN is not a finite number"
}
exit 2
```

| Error code | Reason |
|---|---|
| `invalid_argument` | A value is missing, of the wrong type, not finite or outside of what can be measured |
| `unknown_field` | A field that the engine does not know |
| `invalid_json` | No valid JSON or UTF-8, `NaN` or `Infinity`, or a field that is there twice |
| `too_large` | More than 2 MiB (2097152 bytes) or nested deeper than 32 levels |
| `unreadable` | The file cannot be read |
| `not_comparable` | Both sweeps have no frequency in common |

## Fault codes

### Faults in one sweep

| Code | Acoustic signature | Likely cause | What to do |
|---|---|---|---|
| `RUB_BUZZ_MECHANICAL_FAULT` | H4 to H9 high, over a wide range or above 300 Hz | Rubbing voice coil, torn surround, loose dust cap, sawdust in the gap | Stop loud playback, vacuum with a soft brush, check cone and surround, recone |
| `ENCLOSURE_OR_GARAGE_RATTLE` | H4 to H9 high in one sharp peak from 40 to 300 Hz | Door track, tool drawer, cabinet screw | Find it with a quiet tone, then felt, foam tape and tight screws |
| `SYMMETRICAL_CLIPPING_OR_XMAX` | H3 and H5 high, H3 at least as high as H2, odd harmonics at least 1.5 times the even ones | Excursion at Xmax or a clipping amplifier | 3 to 6 dB less level, subsonic high-pass, lower limiter ceiling |
| `ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET` | H2 high and at least twice H3 | Voice-coil offset, sagging suspension, DC at the amplifier output | Let it cool down, turn a woofer that faces up or down by 180 degrees, measure DC |
| `TWEETER_THERMAL_STRESS_WARN` | THD above 1.5 % at or above 2 kHz | Heat or excursion | Less tweeter level, check high-pass and limiter |
| `TWEETER_THERMAL_STRESS_FAIL` | THD above 5 % at or above 2 kHz | The same, close to damage | Turn it down now, then check or replace the diaphragm |
| `IMD_CLIPPING_WARN` | SMPTE or CCIF intermodulation above 1 % | Clipping, or bass that modulates the treble | 3 dB less level, check the gain stages |
| `IMD_CLIPPING_FAIL` | SMPTE or CCIF intermodulation above 3 % | The same, clearly audible | Also take the bass away from small speakers with a high-pass |
| `THD_HIGH` | THD high without one of these patterns | Unknown, also noise or the room | Repeat quieter and closer, compare left with right |
| `CLEAN_HEADROOM_LOW` | Clean SPL below the target; `FAIL` if by more than 6 dB | Too small a driver for the target | Lower the target, move the crossover, never boost |

Several can apply at once. Only the two tweeter codes and the two IMD codes have the severity in their name; the others are `WARN` or `FAIL` by the
[limits](#limits-of-each-band). If clipping explains the high orders, they are not reported as rub and buzz as well, but their severity is kept.

### Changes between two sweeps

| Code | Meaning | What to do |
|---|---|---|
| `THD_REGRESSION` | THD has risen | Repeat, then swap the amplifier channels to tell amplifier from driver |
| `RUB_BUZZ_REGRESSION` | H4 to H9 have risen | Vacuum, check the surround and the screws, measure again within a week |
| `H2_REGRESSION` | H2 has risen | Measure cold, check the suspension and DC |
| `ODD_ORDER_REGRESSION` | H3 and H5 have risen | Check supply voltage, gain, subsonic high-pass and limiter |
| `IMD_REGRESSION` | Intermodulation has risen | Try another amplifier channel, check its temperature |
| `HEADROOM_REGRESSION` | Clean SPL has fallen by more than 3 dB (`WARN`) or 6 dB (`FAIL`) | Lower the target until the cause is found |
| `SPL_SHIFT` | The fundamental changed by more than 3 dB (`WARN`) | Check microphone position, gains and wiring |
| `SWEEP_LEVEL_MISMATCH` | The levels differ by more than 0.5 dB (`WARN`) | Repeat at the level of the baseline |
| `BAND_NOT_COMPARED` | A band of the baseline has no matching point (`WARN`) | Repeat with the frequencies of the baseline |

The first five are a `WARN` if the value rises by more than 3 dB and by more than a quarter of the warn limit, and a `FAIL` if by more than 6 dB
and by more than the whole warn limit. Both must be exceeded, so that noise in a tiny value raises no alarm.

`DISTORTION_OK`, `SAFETY_BOUNDS_OK` and `REGRESSION_OK` mean that nothing was found in what you stated.

## Bands and presets

### Limits of each band

A value above the first number is a `WARN`, above the second a `FAIL`. A value exactly at the limit is still on the better side.

| Band | Range | THD | Rub and buzz, H4 to H9 | H2 | H3 and H5 |
|---|---|---|---|---|---|
| Subwoofer | 20 to 100 Hz | 5 / 15 % | 1 / 3 % | 4 / 12 % | 3 / 10 % |
| Midwoofer | 100 to 2000 Hz | 3 / 10 % | 0.5 / 1.5 % | 2.5 / 8 % | 2 / 6 % |
| Tweeter | 2000 to 20000 Hz | 1.5 / 5 % | 0.5 / 1.5 % | 1.2 / 4 % | 1 / 3 % |

100 Hz belongs to the midwoofer and 2000 Hz to the tweeter. For SMPTE and CCIF intermodulation the limits are 1 / 3 %. The bands are fixed and do not follow your
crossover. The limits of H2 apply only if it dominates, and those of H3 and H5 only if the odd harmonics do.

### Preset catalog

| Preset | Setup | Status | Main finding |
|---|---|---|---|
| `healthy_garage_2_1_clean` | Healthy 2.1 system | `PASS` | None |
| `sub_xmax_odd_harmonic_warn` | Subwoofer close to Xmax | `WARN` | `SYMMETRICAL_CLIPPING_OR_XMAX` |
| `voice_coil_rub_buzz_fail` | Midwoofer with a rubbing voice coil | `FAIL` | `RUB_BUZZ_MECHANICAL_FAULT` |
| `garage_door_rattle_62hz_warn` | Garage door track that rattles at 62 Hz | `WARN` | `ENCLOSURE_OR_GARAGE_RATTLE` |
| `tweeter_stress_distortion_fail` | Bi-amped tweeter that is driven too hard | `FAIL` | `TWEETER_THERMAL_STRESS_FAIL` |
| `amp_clipping_imd_fail` | Clipping amplifier | `FAIL` | `IMD_CLIPPING_FAIL` |
| `unsafe_sweep_level_fail` | Healthy system, swept at -6 dBFS | `FAIL` | `UNSAFE_SWEEP_LEVEL` |
| `positive_gain_fail` | Healthy system with a boost of 3 dB | `FAIL` | `POSITIVE_EQ_GAIN` |
| `asymmetrical_suspension_offset_warn` | Subwoofer with a sagging suspension | `WARN` | `ASYMMETRICAL_BL_OR_SUSPENSION_OFFSET` |
| `biamp_tweeter_hpf_missing_fail` | Bi-amped tweeter without a stated high-pass | `FAIL` | `TWEETER_HPF_MISSING` |

All presets are made up and no measurements of real products.

## From Python

```sh
python3 -c '
from garage_audio import distortion_diagnostics_engine as engine
report = engine.diagnose(engine.preset_measurement("garage_door_rattle_62hz_warn"))
print(report["status"], report["findings"][0]["code"], report["findings"][0]["freq_hz"])
print(engine.dbc_to_percent(-40), engine.percent_to_dbc(10))'
```

```text
WARN ENCLOSURE_OR_GARAGE_RATTLE 62.0
1.0 -20.0
```

`diagnose(data)`, `compare(baseline, current)`, `parse_measurement(text)`, `thresholds()` and `list_presets()` do what the commands do. Invalid input raises
`DistortionDiagnosticsError` with a `code` and a `message`.

## Formulas

```text
percent       = 100 * 10^(dBc / 20)                     -40 dBc is 1 %
THD           = sqrt(H2^2 + H3^2 + ... + H9^2)          of the harmonics that were measured
rub and buzz  = sqrt(H4^2 + H5^2 + ... + H9^2)
IMD           = sqrt(sum of the squared sidebands)
margin        = clean SPL - target SPL
```

- **Everything is relative to the fundamental**, for SMPTE to the 7 kHz tone and for CCIF to one of the two equal tones. An analyzer that refers CCIF to the sum of both
  tones shows 6 dB less.
- **Clean SPL** is an estimate from one sweep. Upwards, the harmonic of order n is taken to grow by n - 1 dB per dB, and at most 12 dB are extrapolated.
  Downwards, only 1 dB per dB is credited. A sweep that is too quiet to tell more gives a `WARN` at most, unless another point proves the `FAIL`.

## Limits of the method

- **The limits are conventions of this engine for garage speakers and no standard.** A driver can be fine above them and faulty below them.
- **Noise looks like distortion.** A compressor, a fan or the microphone itself raises H4 to H9. Repeat a surprising result in silence.
- **The room counts.** A dip at the fundamental raises all percentages there. Measure close to the driver to rule that out.
- **Nothing is measured above the range of the microphone.** The harmonics of a tone of 10 kHz start at 20 kHz, so H2 to H9 of the upper treble are mostly not usable.
- **Missing harmonics make THD and rub and buzz lower bounds.** The report says so.
- **It cannot see heat, smoke or a smell.** If you notice one of them, switch off, whatever the report says.
