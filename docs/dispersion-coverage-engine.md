# Dispersion and coverage engine

**Aim your speakers before you buy more of them, and before you touch the treble control.** A speaker sends its treble where it points. Hang it high in a garage, and
the treble passes over the workbench and lights up the opposite wall. The bass still arrives everywhere, so it sounds dull, and the usual answer is a treble boost. That
feeds the tweeter many times the power and still misses the bench. Two brackets turned by 30 degrees fix it for free.

This engine calculates where the sound of 1 to 8 speakers lands in up to 16 places, finds the azimuth and tilt that make it even, and catches a woofer that beams
before the tweeter takes over. The code is in `garage_audio/dispersion_coverage_engine.py` (standard library only) and is used as a [command](#run-it-in-10-seconds) or
[from Python](#from-python).

It is read-only: it plays nothing, writes nothing and applies nothing. Every report is marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [limits of the model](#limits-of-the-model) too.

## Run it in 10 seconds

No installation, no dependencies, no hardware and no sound. In the root of the checkout, with Python 3.13 or newer:

```sh
python3 -m garage_audio.dispersion_coverage_engine coverage --preset two_car_garage_bookshelf_wall; echo "exit $?"
```

```text
Zone coverage: PASS (two_car_garage_bookshelf_wall)
  spread 3.6 dB, std dev 1.5 dB, 8 kHz spread 3.5 dB, worst HF roll-off 0.3 dB
  Zone              SPL dB  8k-1k dB     125    250    500   1000   2000   4000   8000  16000
  workbench           78.1      -0.3    78.4   78.4   78.3   78.3   78.2   78.2   78.0   77.1
    left              76.8 dB at 2.88 m, -4 H -2 V, 4 off the axis
    right             72.3 dB at 4.37 m, -39 H -0 V, 39 off the axis
  car_lift            77.1      -0.3    77.4   77.4   77.4   77.3   77.2   77.2   77.0   76.2
    left              72.6 dB at 4.36 m, +30 H +2 V, 30 off the axis
    right             75.3 dB at 3.43 m, -4 H +2 V, 4 off the axis
  tool_bench          75.0      -0.3    75.3   75.3   75.2   75.2   75.1   75.1   74.9   73.8
    left              70.4 dB at 5.64 m, +30 H +3 V, 30 off the axis
    right             73.2 dB at 4.34 m, +10 H +2 V, 10 off the axis
  couch               74.5      -0.1    74.6   74.6   74.6   74.6   74.6   74.6   74.5   74.1
    left              71.5 dB at 5.24 m, +10 H -2 V, 11 off the axis
    right             71.5 dB at 5.24 m, -10 H -2 V, 11 off the axis
Checks: nothing found
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

How to read it:

- **SPL dB** is the level in the zone from all speakers together, and **8k-1k dB** the level at 8 kHz less that at 1 kHz: the more negative, the duller. The columns on the right are the octave bands.
- **H** and **V** are the angles at which the speaker sees the listener: positive to the right of its axis and above it. From the tilt of -10 degrees all four zones are within
  3 degrees of the axis vertically.
- **spread** is the difference between the loudest and the quietest zone. Here it is mostly distance, and no aim can take that away.

**Now do it with your own garage.** Measure where your speakers hang and where you stand with a tape measure, and start from
[the first story](#1-two-car-garage-bookshelf-speakers-on-the-wall). Replace its numbers, run it, turn the brackets, listen.

| Your question | Command |
|---|---|
| Does everybody hear the same? | `coverage` |
| Where should I point the speakers? | `optimize-aim` |
| Do my woofer and tweeter fit together? | `directivity` |
| What can I start from? | `presets` |

## Four garages, before and after

These are worked examples, not customer reports: the rooms are made up, and every number comes out of the command shown with it. You can repeat all of them.

| Garage | Before | After | What it took |
|---|---|---|---|
| [Two-car garage](#1-two-car-garage-bookshelf-speakers-on-the-wall) | 3.7 dB spread | 3.3 dB | Two brackets. **And the news that no new speaker is needed** |
| [Workshop with PA horns](#2-elevated-pa-horns-the-dead-zone-under-the-ceiling) | 21.2 dB of treble missing at the bench, `WARN` | 2.0 dB, `PASS` | Tilting down by about 30 degrees |
| [Driveway and patio](#3-driveway-and-patio-with-the-door-open) | 10.2 dB of treble missing, `WARN` | 1.6 dB, `PASS` | Turning both speakers inwards |
| [8 inch two-way](#4-the-8-inch-woofer-that-beams) | 28.2 dB step at the crossover, `WARN` | 3.3 dB, `PASS` | A lower crossover, on paper, before anything was built |

### 1. Two-car garage: bookshelf speakers on the wall

**Before.** Two small speakers are screwed flat to the wall at 2.1 m and look straight ahead. The workbench, the car lift, the tool bench and the couch are at four different
distances. It sounds a little different everywhere, and the plan is to buy a second pair. First, the question of what better aim would bring:

```sh
python3 -m garage_audio.dispersion_coverage_engine optimize-aim --input - <<'EOF'; echo "exit $?"
{
  "speakers": [
    {"name": "left", "x": -1.8, "y": 0.2, "z": 2.1, "azimuth_deg": 0, "tilt_deg": 0,
     "woofer_diameter_mm": 110, "crossover_hz": 1800, "tweeter_diameter_mm": 25, "spl_1m_db": 86},
    {"name": "right", "x": 1.8, "y": 0.2, "z": 2.1, "azimuth_deg": 0, "tilt_deg": 0,
     "woofer_diameter_mm": 110, "crossover_hz": 1800, "tweeter_diameter_mm": 25, "spl_1m_db": 86}
  ],
  "zones": [
    {"name": "workbench", "x": -1.5, "y": 3.0, "z_ear": 1.5},
    {"name": "car_lift", "x": 1.0, "y": 3.5, "z_ear": 1.6},
    {"name": "tool_bench", "x": 1.8, "y": 4.5, "z_ear": 1.5},
    {"name": "couch", "x": 0.0, "y": 5.0, "z_ear": 1.0}
  ]
}
EOF
```

```text
Aiming: PASS
  baseline   PASS  spread 3.7 dB, std dev 1.5 dB, 8 kHz spread 3.6 dB, worst HF roll-off 0.5 dB
  optimized  PASS  spread 3.3 dB, std dev 1.4 dB, 8 kHz spread 3.1 dB, worst HF roll-off 0.5 dB
  left           azimuth 0 -> 28, tilt 0 -> -11.5 degrees
  right          azimuth 0 -> -16.5, tilt 0 -> -11.5 degrees
Trims on top (cut-only, not applied):
  left           0.0 dB
  right          0.0 dB
  spread 3.3 dB, std dev 1.4 dB, 8 kHz spread 3.1 dB, worst HF roll-off 0.5 dB
Checks: nothing found
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

**After.** Turned inwards and tilted down by 11.5 degrees, the spread falls from 3.7 to 3.3 dB. That is a small gain, and the honest result here: a 25 mm dome is wide
enough for this garage, and what is left is the distance. **So keep the money.** A second pair would solve a problem that is not there, and so would an equalizer.

The engine does not know that a car on the lift stands in the way. If it does, listen there with the car up.

### 2. Elevated PA horns: the dead zone under the ceiling

**Before.** Two PA speakers hang at 4.8 m, out of the way of the forklift, and look straight ahead. They are loud, and at the workbench everything sounds dull:

```sh
python3 -m garage_audio.dispersion_coverage_engine coverage --preset excessive_height_deadzone_warn; echo "exit $?"
```

```text
Zone coverage: WARN (excessive_height_deadzone_warn)
  spread 4.0 dB, std dev 1.7 dB, 8 kHz spread 17.6 dB, worst HF roll-off 21.2 dB
  Zone              SPL dB  8k-1k dB     125    250    500   1000   2000   4000   8000  16000
  workbench           81.1     -21.2    85.9   85.6   84.2   71.6   50.9   50.4   50.4   50.4
    left              79.1 dB at 4.00 m, +13 H -56 V, 57 off the axis
    right             76.7 dB at 5.29 m, -58 H -39 V, 65 off the axis
  car_lift            80.0     -13.0    84.5   84.3   83.4   74.3   61.5   61.3   61.3   61.3
    left              76.7 dB at 5.49 m, +34 H -36 V, 48 off the axis
    right             77.3 dB at 5.12 m, -22 H -39 V, 44 off the axis
  couch               77.1      -6.7    81.0   80.9   80.3   74.7   68.1   68.0   68.0   68.0
    left              74.1 dB at 7.96 m, +17 H -29 V, 33 off the axis
    right             74.1 dB at 7.96 m, -17 H -29 V, 33 off the axis
Checks:
  [WARN] EXCESSIVE_HEIGHT_DEADZONE_WARN (coverage): workbench, car_lift: up to 56 degrees above or below the axis (limit 35); workbench, car_lift: up to 21.2 dB less at 8 kHz than at 1 kHz (limit 8); 17.6 dB between the zones at 8 kHz (limit 10). Mount the speakers lower or tilt them down.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

Look at the workbench: 84.2 dB at 500 Hz and 50.4 dB at 8 kHz. It is 56 degrees below the axis of the left speaker, whose horn covers only 20 degrees downwards. The woofer
gets there, the horn does not.

**The wrong fix is a treble boost.** To add 21.2 dB, the horn driver would need 132 times the power. It would burn long before, and on the way there it would hurt everyone who
stands on the axis. The right fix is a wrench:

```sh
python3 -m garage_audio.dispersion_coverage_engine optimize-aim --preset excessive_height_deadzone_warn; echo "exit $?"
```

```text
Aiming: PASS (excessive_height_deadzone_warn)
  baseline   WARN  spread 4.0 dB, std dev 1.7 dB, 8 kHz spread 17.6 dB, worst HF roll-off 21.2 dB
  optimized  PASS  spread 2.9 dB, std dev 1.3 dB, 8 kHz spread 1.9 dB, worst HF roll-off 2.0 dB
  left           azimuth 0 -> 3, tilt 0 -> -27 degrees
  right          azimuth 0 -> -39, tilt 0 -> -32 degrees
Trims on top (cut-only, not applied):
  left           0.0 dB
  right          0.0 dB
  spread 2.9 dB, std dev 1.3 dB, 8 kHz spread 1.9 dB, worst HF roll-off 2.0 dB
Checks: nothing found
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

**After.** The worst roll-off falls from 21.2 to 2.0 dB, and the 8 kHz level is within 1.9 dB in all places instead of 17.6 dB. The verdict goes from `WARN` to `PASS` without a
single watt more. The speakers share the work: the left one covers the length of the room, and the right one turns across it to the workbench.

A heavy speaker that leans forward loads its bracket differently. Check it with the [mounting advisor](mounting-advisor.md) before you loosen a bolt, and use a safety cable.

### 3. Driveway and patio with the door open

**Before.** Two weatherproof waveguide speakers hang above the garage door. Somebody turned them outwards by 45 degrees "to fill the whole driveway":

```sh
python3 -m garage_audio.dispersion_coverage_engine optimize-aim --input - <<'EOF'; echo "exit $?"
{
  "speakers": [
    {"name": "left", "x": -2.4, "y": 0, "z": 2.6, "azimuth_deg": -45, "tilt_deg": 0, "woofer_diameter_mm": 135,
     "crossover_hz": 1500, "hf_type": "waveguide", "h_dispersion_deg": 110, "v_dispersion_deg": 80,
     "pattern_cutoff_hz": 2000, "spl_1m_db": 90, "trim_db": -2},
    {"name": "right", "x": 2.4, "y": 0, "z": 2.6, "azimuth_deg": 45, "tilt_deg": 0, "woofer_diameter_mm": 135,
     "crossover_hz": 1500, "hf_type": "waveguide", "h_dispersion_deg": 110, "v_dispersion_deg": 80,
     "pattern_cutoff_hz": 2000, "spl_1m_db": 90, "trim_db": -2}
  ],
  "zones": [
    {"name": "driveway_apron", "x": 0, "y": 4.0, "z_ear": 1.6},
    {"name": "patio", "x": 3.5, "y": 5.5, "z_ear": 1.2},
    {"name": "driveway_end", "x": -1.5, "y": 8.0, "z_ear": 1.6}
  ]
}
EOF
```

```text
Aiming: PASS
  baseline   WARN  spread 4.3 dB, std dev 1.8 dB, 8 kHz spread 4.4 dB, worst HF roll-off 10.2 dB
  optimized  PASS  spread 4.3 dB, std dev 1.8 dB, 8 kHz spread 3.6 dB, worst HF roll-off 1.6 dB
  left           azimuth -45 -> 0, tilt 0 -> -6 degrees
  right          azimuth 45 -> 0, tilt 0 -> -5 degrees
Trims on top (cut-only, not applied):
  left           -2.0 dB
  right          -4.5 dB
  spread 4.1 dB, std dev 1.8 dB, 8 kHz spread 3.3 dB, worst HF roll-off 1.6 dB
Checks: nothing found
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

**After.** Both look straight ahead and a few degrees down. The worst roll-off falls from 10.2 to 1.6 dB and the verdict from `WARN` to `PASS`. The treble goes to the people and not
into the hedges on both sides, and nobody has to boost anything.

This model fits outdoors better than indoors, because hardly any wall fills the gaps. For the level at the property line use the [open door advisor](open-door-advisor.md), and for
cables, 70 V lines and weather the [outdoor zone advisor](outdoor-zone-advisor.md).

### 4. The 8 inch woofer that beams

**Before.** An 8 inch woofer, 165 mm of effective cone, is planned with a 25 mm dome and a crossover at 2800 Hz. On the axis it measures flat. Check it before you order the parts:

```sh
python3 -m garage_audio.dispersion_coverage_engine directivity --diameter-mm 165 --xo-hz 2800; echo "exit $?"
```

```text
Directivity: WARN
  speaker: 165 mm woofer to dome at 2800 Hz, ka 4.23, largest step 28.2 dB
    30 degrees: woofer -5.4, dome -0.1, step +5.3 dB (vertical +5.3)
    45 degrees: woofer -12.8, dome -0.2, step +12.6 dB (vertical +12.6)
    60 degrees: woofer -28.5, dome -0.3, step +28.2 dB (vertical +28.2)
    Hz         0H    15H    30H    45H    60H    90H      0V    15V    30V    45V    60V    90V
    125       0.0   -0.0   -0.0   -0.0   -0.0   -0.0     0.0   -0.0   -0.0   -0.0   -0.0   -0.0
    250       0.0   -0.0   -0.0   -0.1   -0.1   -0.2     0.0   -0.0   -0.0   -0.1   -0.1   -0.2
    500       0.0   -0.0   -0.2   -0.3   -0.5   -0.6     0.0   -0.0   -0.2   -0.3   -0.5   -0.6
    1000      0.0   -0.2   -0.6   -1.2   -1.9   -2.6     0.0   -0.2   -0.6   -1.2   -1.9   -2.6
    2000      0.0   -0.5   -2.0   -4.1   -6.3   -8.5     0.0   -0.5   -2.0   -4.1   -6.3   -8.5
    4000      0.0   -0.5   -1.6   -2.2   -2.3   -2.6     0.0   -0.5   -1.6   -2.2   -2.3   -2.6
    8000      0.0   -0.3   -1.0   -2.0   -3.0   -4.1     0.0   -0.3   -1.0   -2.0   -3.0   -4.1
    16000     0.0   -1.0   -3.9   -8.8  -15.3  -28.5     0.0   -1.0   -3.9   -8.8  -15.3  -28.5
Checks:
  [WARN] DIRECTIVITY_MISMATCH_WARN (speaker): At 2800 Hz the woofer has ka 4.23 (limit 2) and the step to the dome is up to 28.2 dB from 30 to 60 degrees off the axis (limit 4 dB). Cross over lower, but never below what the tweeter allows, or use a smaller woofer or a matching waveguide.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

At 60 degrees the woofer has nearly nothing left at the crossover, and the dome is at full level: a step of 28.2 dB. Look at the 60H column, which falls to -6.3 dB at 2000 Hz and
comes back to -2.3 dB at 4000 Hz. Whoever stands to the side hears a hole in the voices with a bright edge above it. **No equalizer repairs that**, since it changes all directions alike.

**After.** The same drivers, crossed over at 1300 Hz:

```sh
python3 -m garage_audio.dispersion_coverage_engine directivity --diameter-mm 165 --xo-hz 1300; echo "exit $?"
```

```text
Directivity: PASS
  speaker: 165 mm woofer to dome at 1300 Hz, ka 1.96, largest step 3.3 dB
    30 degrees: woofer -1.1, dome -0.0, step +1.0 dB (vertical +1.0)
    45 degrees: woofer -2.2, dome -0.0, step +2.1 dB (vertical +2.1)
    60 degrees: woofer -3.4, dome -0.1, step +3.3 dB (vertical +3.3)
    Hz         0H    15H    30H    45H    60H    90H      0V    15V    30V    45V    60V    90V
    125       0.0   -0.0   -0.0   -0.0   -0.0   -0.0     0.0   -0.0   -0.0   -0.0   -0.0   -0.0
    250       0.0   -0.0   -0.0   -0.1   -0.1   -0.2     0.0   -0.0   -0.0   -0.1   -0.1   -0.2
    500       0.0   -0.0   -0.2   -0.3   -0.5   -0.6     0.0   -0.0   -0.2   -0.3   -0.5   -0.6
    1000      0.0   -0.1   -0.5   -0.9   -1.4   -1.9     0.0   -0.1   -0.5   -0.9   -1.4   -1.9
    2000      0.0   -0.1   -0.4   -0.7   -1.1   -1.3     0.0   -0.1   -0.4   -0.7   -1.1   -1.3
    4000      0.0   -0.1   -0.3   -0.5   -0.8   -1.0     0.0   -0.1   -0.3   -0.5   -0.8   -1.0
    8000      0.0   -0.3   -0.9   -1.9   -2.9   -3.9     0.0   -0.3   -0.9   -1.9   -2.9   -3.9
    16000     0.0   -1.0   -3.9   -8.7  -15.3  -28.5     0.0   -1.0   -3.9   -8.7  -15.3  -28.5
Checks: nothing found
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 0
```

The step falls to 3.3 dB. **But many 25 mm domes do not survive 1300 Hz.** The data sheet of the tweeter decides, and the engine does not know it. If the tweeter cannot go that low,
take a smaller woofer or a tweeter in a waveguide that is as narrow as the woofer at the crossover. The [crossover advisor](crossover-advisor.md) goes on from here.

## When it says FAIL

The boost from the stories above, entered as a plan: +6 dB at 10 kHz "to reach the couch".

```sh
python3 -m garage_audio.dispersion_coverage_engine coverage --preset positive_hf_boost_fail; echo "exit $?"
```

```text
Zone coverage: FAIL (positive_hf_boost_fail)
  spread 3.6 dB, std dev 1.5 dB, 8 kHz spread 3.5 dB, worst HF roll-off 0.3 dB
  Zone              SPL dB  8k-1k dB     125    250    500   1000   2000   4000   8000  16000
  workbench           78.1      -0.3    78.4   78.4   78.3   78.3   78.2   78.2   78.0   77.1
    left              76.8 dB at 2.88 m, -4 H -2 V, 4 off the axis
    right             72.3 dB at 4.37 m, -39 H -0 V, 39 off the axis
  car_lift            77.1      -0.3    77.4   77.4   77.4   77.3   77.2   77.2   77.0   76.2
    left              72.6 dB at 4.36 m, +30 H +2 V, 30 off the axis
    right             75.3 dB at 3.43 m, -4 H +2 V, 4 off the axis
  tool_bench          75.0      -0.3    75.3   75.3   75.2   75.2   75.1   75.1   74.9   73.8
    left              70.4 dB at 5.64 m, +30 H +3 V, 30 off the axis
    right             73.2 dB at 4.34 m, +10 H +2 V, 10 off the axis
  couch               74.5      -0.1    74.6   74.6   74.6   74.6   74.6   74.6   74.5   74.1
    left              71.5 dB at 5.24 m, +10 H -2 V, 11 off the axis
    right             71.5 dB at 5.24 m, -10 H -2 V, 11 off the axis
Checks:
  [FAIL] POSITIVE_GAIN_FORBIDDEN (left): EQ at 10000 Hz is +6 dB. Only cuts are allowed: a boost for places off the axis overloads the tweeter and is loudest on the axis. It is calculated as 0 dB here.
  [FAIL] POSITIVE_GAIN_FORBIDDEN (right): EQ at 10000 Hz is +6 dB. Only cuts are allowed: a boost for places off the axis overloads the tweeter and is loudest on the axis. It is calculated as 0 dB here.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. Never boost the treble to reach places off the axis: aim the speaker, or add one.
exit 1
```

The exit status is 1, and the boost is **calculated as 0 dB**: the levels are the same as in the [first example](#run-it-in-10-seconds). An unsafe value can never make a plan look better.

### Safety bounds

These bounds are fixed in the code. No option, field or preset loosens them.

| Rule | Allowed | Otherwise |
|---|---|---|
| **Cuts only**: trim and every EQ gain | At most 0.0 dB. However small, a boost is one | `POSITIVE_GAIN_FORBIDDEN` |
| **Tweeter high-pass**, required with `active_biamp` | 800 Hz or higher | `UNSAFE_TWEETER_HPF_FAIL` |
| **Limiter** | -12.0 to -0.1 dBFS | `LIMITER_RANGE_FAIL` |
| **Delay** | 0.0 to 20.0 ms | `DELAY_RANGE_FAIL` |
| **Play cap** | Above 0, at most 240 min | `PLAY_CAP_FAIL` |

- A tweeter high-pass that is stated is checked without `active_biamp` too. 800 Hz is the floor of the project and **not a promise that your tweeter takes it**.
- `optimize-aim` proposes only cuts, at most 6 dB on top of the present trim. It never leaves the swing and tilt that you state for the mount.
- **Values are checked, not enforced.** The engine sets no limiter and stops no music. See the [safety invariants](guides/safety-invariants.md) for what the player enforces, and the
  [bi-amp crossover guide](guides/active-biamp-crossover-guide.md) before you connect an amplifier directly to a tweeter.
- **Even sound is not a safe level.** For that there is the [hearing safety advisor](hearing-safety-advisor.md).

### Warnings

| Code | When |
|---|---|
| `DIRECTIVITY_MISMATCH_WARN` | The woofer has ka 2 or more at the crossover, or the step to the tweeter is 4 dB or more at 30, 45 or 60 degrees to the side. Each is enough alone, so a woofer at ka 2 warns with a well matched waveguide too: then look at the steps |
| `EXCESSIVE_HEIGHT_DEADZONE_WARN` | A zone is more than 35 degrees above or below the axis of its main speaker, or more than 8 dB duller at 8 kHz than at 1 kHz, or the zones are more than 10 dB apart, in total or at 8 kHz. The message says which, and whether the height is the cause |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

The status stays the same if the reader of the output leaves early, as with `head`. In a script, a plan that is not safe stops the next step:

```sh
python3 -m garage_audio.dispersion_coverage_engine coverage --input my-garage.json --json > report.json && echo "no FAIL"
```

## Presets

```sh
python3 -m garage_audio.dispersion_coverage_engine presets
```

```text
Presets:
  two_car_garage_bookshelf_wall          bookshelf speakers on the wall of a two-car garage, a little tilted down
  workshop_pa_horn_elevated              12 inch PA speakers with 90 x 60 horns, high up in a workshop and tilted down
  nearfield_workbench_monitors           small active monitors on a workbench, turned towards the ears
  driveway_outdoor_patio_coverage        weatherproof waveguide speakers above the garage door for the driveway and patio
  directivity_mismatch_8in_woofer_warn   8 inch woofers crossed over to a small dome far too high
  excessive_height_deadzone_warn         PA horns under a high ceiling that look straight ahead, over the heads
  positive_hf_boost_fail                 bookshelf speakers with +6 dB at 10 kHz to reach the places off the axis
  unsafe_tweeter_hpf_fail                active bi-amp speakers with the tweeter high-pass at only 500 Hz
```

`presets --json` prints their values in the format that `--input` reads, so each one is a template. `--all` instead of `--preset NAME` runs all of them and ends with a summary. Two presets are there
to fail, so its exit status is 1.

## Your own system

`--input FILE` reads JSON as in the stories above, and `--input -` reads standard input. The object has these fields:

| Field | Content |
|---|---|
| `speakers` | 1 to 8 speakers, with different names |
| `zones` | 1 to 16 zones: `name`, `x`, `y` and `z_ear`, the height of the ears. `directivity` does not need them |
| `play_cap_min` | Default 240 |
| `speed_of_sound_mps` | 300 to 400, default 343 |
| `description` | A text for yourself |

### Speaker

| Field | Range | Meaning |
|---|---|---|
| `name` | 1 to 64 characters | Required |
| `x`, `y`, `z` | -100 to 100 m | Required. [Position](#coordinates) |
| `woofer_diameter_mm` | 20 to 1000 | Required. Effective diameter: the cone with half of the surround, not the frame. An 8 inch woofer has about 165 |
| `crossover_hz` | 100 to 20000 | Required |
| `azimuth_deg`, `tilt_deg` | -180 to 180, -90 to 90 | Where it looks, default 0 and 0 |
| `hf_type` | `dome`, `piston`, `horn`, `waveguide` | Default `dome` |
| `tweeter_diameter_mm` | 5 to 200 | Required for a dome or piston, and only allowed there |
| `h_dispersion_deg`, `v_dispersion_deg` | 5 to 180 | Required for a horn or waveguide, and only allowed there: the included angles from the data sheet, such as 90 x 60 |
| `pattern_cutoff_hz` | 20 to 20000 | Horn only. Below it the pattern gets wider |
| `spl_1m_db` | 40 to 140 dB | Level at 1 m on the axis, default 90 |
| `trim_db` | -60 to 0 dB | Default 0. Above 0 is a `FAIL` |
| `eq_bands` | At most 16 | Peaking filters with `freq_hz`, `gain_db` (-60 to 0) and `q` (0.1 to 20, default 1) |
| `active_biamp`, `tweeter_hpf_hz` | `true` or `false`, 800 Hz or higher | Whether an amplifier drives the tweeter directly, and its high-pass |
| `limiter_dbfs`, `delay_ms` | [see above](#safety-bounds) | Default -1 and 0. Only checked, they do not change the result |
| `mount_azimuth_deg`, `azimuth_swing_deg` | -180 to 180, 0 to 90 | Middle of the bracket (default: the present azimuth) and its swing to both sides (default 45) |
| `tilt_min_deg`, `tilt_max_deg` | -90 to 45 | Stops of the bracket, default -45 and 10. For a fixed bracket set both to the present tilt, and the swing to 0 |

**State what your bracket can do**, or the best aim may be one that you cannot set.

The input may have at most 1 MiB and 32 levels. NaN, infinite numbers, `true` or a text in place of a number, unknown or repeated fields and impossible sizes are refused with exit status 2 and never
guessed. With `--json` the reason is on stdout as well:

```sh
python3 -m garage_audio.dispersion_coverage_engine coverage --json --input - <<'EOF' 2>/dev/null; echo "exit $?"
{"speakers": [], "zones": []}
EOF
```

```text
{
  "code": "invalid_argument",
  "message": "speakers: must be a list of 1 to 8 items"
}
exit 2
```

### Options

| Option | For | Meaning |
|---|---|---|
| `--preset NAME`, `--all`, `--input FILE` | All but `presets` | What to calculate. One of them is required, except for `directivity` |
| `--json` | All | Print JSON |
| `--no-trims` | `optimize-aim` | Only the aim, without cuts on top |
| `--diameter-mm`, `--xo-hz` | `directivity` | Woofer and crossover. Both are required without a preset or input, and otherwise replace its values |
| `--tweeter-mm` | `directivity` | Diameter of a dome, default 25 |
| `--h-disp-deg`, `--v-disp-deg` | `directivity` | Angles of a horn. One alone counts for both |

## JSON report

All three reports have these fields:

| Field | Content |
|---|---|
| `schema_version`, `kind` | 1, and `dispersion_coverage_coverage`, `dispersion_coverage_aim` or `dispersion_coverage_directivity` |
| `applied`, `live_sound_changed` | Always `false` |
| `status`, `ok` | The worst finding; `ok` is false only for `FAIL` |
| `preset` | Its name, or `null` |
| `findings` | `code`, `severity`, `subject` and `message` of each |
| `warnings`, `violations` | The codes of the `WARN` and `FAIL` findings |
| `assumptions`, `safety_note` | What the model takes for granted |

And these of their own:

| Report | Field | Content |
|---|---|---|
| `coverage` | `zones` | For each zone the level, `hf_tilt_db`, `band_spl_db`, `main_speaker`, and the distance, angles and levels of every speaker |
| | `metrics` | `spread_db`, `std_dev_db`, `hf_spread_db`, `worst_hf_rolloff_db`, `worst_vertical_deg` and others over all zones |
| | `crossovers` | `woofer_ka`, the `steps` at 30, 45 and 60 degrees, `max_step_db` and `mismatch` of each speaker |
| | `speakers`, `play_cap_min`, `speed_of_sound_mps` | The values used, with all defaults |
| `optimize-aim` | `baseline`, `optimized` | Status, metrics and findings before and after |
| | `improvement` | The differences, positive when better |
| | `speakers` | Old and new `azimuth_deg` and `tilt_deg`, and the changes |
| | `trims` | `extra_cut_db` and `recommended_trim_db`, never above 0, with the metrics; `null` with `--no-trims` |
| | `zones` | The zones after the aiming, without the trims |
| `directivity` | `speakers` | The crossover match and the `polar` table of each speaker |

`status` of `optimize-aim` is the one **after** the aiming. The one before is in `baseline`.

## From Python

```python
from garage_audio import dispersion_coverage_engine as dc

report = dc.optimize_speaker_aim(
    [{'name': 'horn', 'x': 0.0, 'y': 0.0, 'z': 4.0, 'woofer_diameter_mm': 200.0, 'crossover_hz': 1000.0,
      'hf_type': 'horn', 'h_dispersion_deg': 90.0, 'v_dispersion_deg': 60.0}],
    [{'name': 'bench', 'x': 0.0, 'y': 2.5, 'z_ear': 1.5}, {'name': 'couch', 'x': 1.0, 'y': 5.0, 'z_ear': 1.0}])
for speaker in report['speakers']:
    print(speaker['speaker'], speaker['azimuth_deg'], speaker['tilt_deg'])
print(report['baseline']['status'], '->', report['optimized']['status'])
```

```text
horn 17.0 -25.0
WARN -> WARN
```

`evaluate_zone_coverage(speakers, zones)` and `analyze_directivity(speakers)` are the other two reports. Refused values raise `DispersionCoverageError`, a `ValueError` with a `code`. A `FAIL` raises nothing, so check
`ok`.

## The physics

### Coordinates

Metres and degrees, seen from above with the front of the room at the top:

- **+X** is to the right, **+Y** forward into the depth of the room and **+Z** up. Put the zero point where it is easy to measure, such as the middle of the wall at the floor.
- **Azimuth** 0 looks along +Y and is positive clockwise: 90 looks to the right.
- **Tilt** 0 is horizontal, and **negative points down**.

The line from the speaker to the ear is split into the front, right and up direction of the speaker. That gives the angle `h` to the side and `v` above the axis, as the speaker sees them when it is turned and tilted.
The angle to the axis follows from both:

```text
front   = (sin(az) cos(tilt), cos(az) cos(tilt), sin(tilt))
h       = atan2(right, front)
v       = atan2(up, sqrt(front^2 + right^2))
cos(theta) = cos(h) * cos(v)
```

### Cones and domes: a piston

A round, flat piston of radius `a` gets narrower the shorter the wavelength is against its size:

```text
ka       = 2 pi f / c * a                    circumference in wavelengths
D(theta) = 2 J1(ka sin(theta)) / (ka sin(theta))
```

`J1` is the Bessel function of the first kind and first order. On the axis `D` is 1. At small `ka` it is nearly 1 everywhere: that is why bass goes around corners. The formula has nulls, and all levels here stop
at -40 dB. Behind the box up to 20 dB more are taken off, less in the bass.

### Horns and waveguides: constant directivity

A horn keeps its angle over the frequency. Its nominal angle is where the level is 6 dB down, so 90 x 60 means -6 dB at 45 degrees to the side and at 30 degrees up or down:

```text
L(h, v) = -6 dB * ((h / (H/2))^2 + (v / (V/2))^2)
```

Below `pattern_cutoff_hz` the horn is too small to hold the sound together, and both angles grow with the wavelength.

### The handover at the crossover

A woofer that beams hands over to a tweeter that radiates wide. On the axis the sum is flat, and to the side the level jumps up. The engine compares both drivers at the crossover frequency at 30, 45 and
60 degrees. At ka 2 a woofer is 3.5 dB down at 60 degrees, and from there it falls quickly. This is where each size reaches it:

| Woofer, effective diameter | Nominal | ka 2 at |
|---|---|---|
| 85 mm | 4 inch | 2569 Hz |
| 110 mm | 5 inch | 1985 Hz |
| 135 mm | 6.5 inch | 1617 Hz |
| 165 mm | 8 inch | 1323 Hz |
| 210 mm | 10 inch | 1040 Hz |
| 260 mm | 12 inch | 840 Hz |
| 330 mm | 15 inch | 662 Hz |

**The last row is a design rule in disguise.** A 15 inch woofer beams before the lowest high-pass that is allowed for a tweeter, so it needs a midrange driver or a large horn that is as narrow as the woofer.

### Levels

Woofer and tweeter are added in phase with the weights of a fourth-order Linkwitz-Riley crossover. The distance costs 6 dB each time it doubles. Several speakers are added by power. The level of a zone is the mean power of the
eight octave bands.

### How the aim is found

The search has nothing random in it: **the same input always gives the same aim.**

1. Each speaker in turn tries its whole bracket in steps of 10 degrees, while the others stand still.
2. From the best aim it goes on in steps of 5, 2, 1 and 0.5 degrees until nothing gets better.
3. The score adds up the spread, the spread at 8 kHz and the worst and mean treble roll-off. If your present aim is within the bracket, **neither the spread nor the worst roll-off may get worse than now**. A gain in one does not pay for a loss in
   the other.
4. Then come the trims, in steps of 0.5 dB and only downwards. One speaker alone gets none.

It moves one speaker at a time, so it finds a good aim and not always the best one. If it stays where you are, start it from another aim that you could imagine, and compare the metrics.

## Limits of the model

- **Only the direct sound.** Reflections make a real garage more even in the bass and mids. They do not bring back clarity. The [coverage advisor](coverage-advisor.md) estimates how much is reverberation.
- **Nothing stands in the way.** Cars, shelves and an open door are not known.
- **The air is not counted.** At 16 kHz it can cost more than 1 dB in 10 m.
- **No comb filtering.** Two speakers that arrive at different times cancel some frequencies. For stereo at one seat use the [placement](placement-advisor.md) and [imaging](imaging-advisor.md) advisors.
- **Ideal drivers.** Real cones break up and real horns have lobes. A measured polar plot comes first.
- **Read 1 dB as the same.** Turn the brackets, then listen or measure in every place.

## Your turn

1. Run the [10 second example](#run-it-in-10-seconds).
2. Copy the [first story](#1-two-car-garage-bookshelf-speakers-on-the-wall) and enter your own speakers, zones and bracket stops.
3. Run `optimize-aim`, turn the brackets, and walk through the garage with a voice playing.
4. Keep the file with your notes. When the workbench moves, the answer is one command away.
