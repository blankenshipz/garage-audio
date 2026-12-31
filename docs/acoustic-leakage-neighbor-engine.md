# Acoustic leakage and neighbor engine

How loud is the garage next door, which part of the envelope lets the sound out, and how loud may you play? This engine predicts the level
at the neighbor from the level inside, the doors and walls, and the distance. It judges the level in dBA **and** in dBC, names the weakest
element, and can write a cut-only CamillaDSP night mode that brings the prediction below the limits. The code is in
`garage_audio/acoustic_leakage_neighbor_engine.py` (standard library only) and is used as a [command](#quick-start) or
[from Python](#from-python).

It is read-only: it plays nothing, opens no audio device, uses no network and applies nothing. The night mode is only printed.

**It is a prediction, not a measurement.** Read [the model and its limits](#the-model-and-its-limits) before you rely on a number, and
measure at the property line.

| You want to | Go to |
|---|---|
| Try it | [Quick start](#quick-start) |
| Know what closing the door brings | [Closed or open door](#closed-or-open-door) |
| Decide if a new weatherstrip is worth it | [What a weatherstrip is worth](#what-a-weatherstrip-is-worth) |
| Understand a complaint although the dBA value is fine | [Late-night bass](#late-night-bass-passes-dba-fails-dbc) |
| Get a night mode | [Night-mode DSP](#night-mode-dsp) |
| Describe your own garage | [Your own garage](#your-own-garage) |

Related pages: the [neighbor noise guide](guides/neighbor-noise-and-open-door.md) covers etiquette, scenes and measuring your own door, the
[open door advisor](open-door-advisor.md) the level on the driveway and the effect of a fence, and the
[outdoor zone advisor](outdoor-zone-advisor.md) speakers outside.

## Quick start

Run every command from the root of the checkout. Nothing has to be installed. All outputs on this page are complete, and
`tests/acoustic_leakage_neighbor_engine.py` compares them with what the engine prints.

All built-in garages, the one with the most headroom first:

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine compare --all; echo "exit $?"
```

```text
preset                            verdict      dBA    dBC  headroom
closed-insulated-quiet-hours      PASS        16.8   34.4      25.6
cmu-detached-workshop             PASS        32.2   37.3      22.8
closed-insulated-daytime          PASS        32.7   49.6      20.4
night-mode-dsp-subwoofer          PASS        38.3   55.9       9.1
open-garage-driveway-hangout      PASS        46.0   53.3       9.0
weatherstrip-sealed               PASS        42.2   59.2       5.8
weatherstrip-gap-leakage          WARN        47.9   60.2       2.1
uninsulated-steel-door-subwoofer  FAIL        45.1   67.2      -2.2
shared-wall-sleeping-bedroom      FAIL        26.4   47.9      -2.9
unsafe-night-ordinance-violation  FAIL        74.1   88.9     -29.1
exit 1
```

- **headroom** is what is left to the nearer of the two limits. A negative value is the reduction that is needed.
- The **exit code** is 0 for PASS and WARN, 1 for FAIL and 2 for invalid input, so a script can use it. `compare --all` contains
  garages that fail on purpose, so it ends with 1. `dsp-config` judges the garage with the night mode, so it ends with 0 if it finds one
  and with 2 if no volume is low enough.
- In the texts, levels at the neighbor and reductions are **rounded up** to 0.1 dB, and margins, headroom and permitted levels **rounded
  down**, so following a text is always enough. `--json` has 6 decimals.

The commands are `analyze`, `compare`, `dsp-config`, `presets` and `thresholds`. Each has `--help` and `--json`.

| Preset | Verdict | What it is |
|---|---|---|
| `closed-insulated-daytime` | PASS | Closed insulated door, music in the daytime |
| `closed-insulated-quiet-hours` | PASS | Closed insulated door, quiet music at night |
| `uninsulated-steel-door-subwoofer` | FAIL | Subwoofer behind a thin steel door in the evening |
| `night-mode-dsp-subwoofer` | PASS | The same subwoofer with a bass cut and less volume |
| `open-garage-driveway-hangout` | PASS | Open garage, hangout in the driveway |
| `weatherstrip-gap-leakage` | WARN | Insulated door with a worn weatherstrip |
| `weatherstrip-sealed` | PASS | The same door with a new weatherstrip |
| `shared-wall-sleeping-bedroom` | FAIL | Bedroom behind the garage wall at night |
| `cmu-detached-workshop` | PASS | Detached block workshop with power tools |
| `unsafe-night-ordinance-violation` | FAIL | Party with an open door in quiet hours |

`analyze` and `dsp-config` take a preset or your own file, and options such as `--distance-m 25`, `--period quiet_hours`, `--limit-dba 42` or
`--volume-db -6` on top of it.

## Walkthroughs

### Closed or open door

The same garage and the same music, 80 dBA inside in the evening, with the neighbor at 15 m. First with the door open, then with an insulated
door closed. Save this as `garage.json`:

```json
{
  "before": {
    "label": "Door open", "period": "evening", "distance_m": 15,
    "interior": {"level_db": 80, "weighting": "dBA", "shape": "music"},
    "surfaces": [{"type": "open_garage_door", "area_m2": 10.3}, {"type": "insulated_drywall_wall", "area_m2": 6}]
  },
  "after": {
    "label": "Door closed", "period": "evening", "distance_m": 15,
    "interior": {"level_db": 80, "weighting": "dBA", "shape": "music"},
    "surfaces": [{"type": "insulated_steel_door_r9", "area_m2": 10.3}, {"type": "insulated_drywall_wall", "area_m2": 6}]
  }
}
```

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine compare --input garage.json; echo "exit $?"
```

```text
PASS: Door open -> Door closed
Result: better (FAIL -> PASS)
  interior_dba          80.0 ->   80.0  (+0.0)
  tl_63_hz_db            1.9 ->   12.3  (+10.4)
  tl_1000_hz_db          2.0 ->   27.0  (+25.0)
  neighbor_dba          52.5 ->   30.6  (-21.9)
  neighbor_dbc          59.8 ->   47.5  (-12.3)
  headroom_db           -2.5 ->   17.5  (+20.0)
  max_interior_dba      77.5 ->   97.5  (+20.0)
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
exit 0
```

Closing the door brings 21.9 dBA, but only 12.3 dBC: the steel keeps 25 dB more of the voices inside, and only about 10 dB more of the bass.
The garage may be 20 dB louder with the door closed.

### What a weatherstrip is worth

A worn seal leaves 20 mm open along the bottom and the sides of a door. That is 0.18 m², or 1 % of the front:

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine analyze --preset weatherstrip-gap-leakage; echo "exit $?"
```

```text
WARN: Insulated door with a worn weatherstrip
Inside 88.0 dBA, 95.0 dBC; at 10 m, evening:
  WARN   47.9 dBA, limit 50, margin +2.1 dB
  PASS   60.2 dBC, limit 65, margin +4.8 dB
      Hz   inside     TL  neighbor  weakest element
    31.5     87.2    9.1      56.5  garage door (61 %)
      63     91.2   11.8      57.8  garage door (56 %)
     125     89.2   14.4      53.2  garage door (51 %)
     250     86.2   16.9      47.8  weatherstrip gap (50 %)
     500     84.2   18.2      44.4  weatherstrip gap (68 %)
    1000     83.2   19.1      42.5  weatherstrip gap (85 %)
    2000     80.2   19.7      38.8  weatherstrip gap (96 %)
    4000     77.2   19.8      35.5  weatherstrip gap (98 %)
    8000     72.2   19.8      29.6  weatherstrip gap (99 %)
Highest compliant level inside: 90.1 dBA, 97.1 dBC; reduction needed: 0.0 dB
Advice: Only 2.1 dB below the limit: measure at the neighbor.
Advice: Seal weatherstrip gap: a leak passes sound without any loss.
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
exit 0
```

A leak has no transmission loss at all. One percent of open area limits **any** wall to 20 dB, so from 250 Hz up the gap passes more sound
than the whole door. In the bass the door itself is the weak element. So the seal is a cheap repair for voices, guitars and cymbals, and does
little for a subwoofer:

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine compare --preset weatherstrip-gap-leakage --preset weatherstrip-sealed; echo "exit $?"
```

```text
PASS: Insulated door with a worn weatherstrip -> The same door with a new weatherstrip
Result: better (WARN -> PASS)
  interior_dba          88.0 ->   88.0  (+0.0)
  tl_63_hz_db           11.8 ->   12.5  (+0.7)
  tl_1000_hz_db         19.1 ->   27.2  (+8.1)
  neighbor_dba          47.9 ->   42.2  (-5.7)
  neighbor_dbc          60.2 ->   59.2  (-1.0)
  headroom_db            2.1 ->    5.8  (+3.7)
  max_interior_dba      90.1 ->   93.8  (+3.7)
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
exit 0
```

The seal brings 5.7 dBA, and just 1 dBC. Repair the seal before you buy a better door: a better panel behind the same gap is money lost.

### Late-night bass: passes dBA, fails dBC

A subwoofer behind a thin steel door. By the usual dBA limit all is well, and the neighbor still complains:

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine analyze --preset uninsulated-steel-door-subwoofer; echo "exit $?"
```

```text
FAIL: Subwoofer behind a thin steel door in the evening
Inside 87.0 dBA, 101.5 dBC; at 12 m, evening:
  PASS   45.1 dBA, limit 50, margin +4.9 dB
  FAIL   67.2 dBC, limit 65, margin -2.2 dB
      Hz   inside     TL  neighbor  weakest element
    31.5     96.2    8.8      64.3  garage door (72 %)
      63    100.2   11.1      66.0  garage door (76 %)
     125     94.2   14.3      56.8  garage door (80 %)
     250     86.2   18.0      45.1  garage door (94 %)
     500     82.2   21.2      37.9  garage door (98 %)
    1000     81.2   25.2      32.8  garage door (99 %)
    2000     78.2   28.2      26.8  garage door (98 %)
    4000     75.2   30.0      21.7  garage door (94 %)
    8000     70.2   31.2      14.5  garage door (98 %)
Highest compliant level inside: 84.8 dBA, 99.4 dBC; reduction needed: 2.2 dB
Advice: Turn the music down by 2.2 dB, or use dsp-config for a night mode.
Advice: Or cut only the bass up to 125 Hz by 2.2 dB.
Advice: garage door: a thin steel door hardly stops bass. An insulated door helps mostly at mids and highs, so move or turn down the subwoofer too.
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
exit 1
```

A-weighting takes 26.2 dB off the 63 Hz band and C-weighting only 0.8 dB. The steel door takes 10 dB off the bass and 23 dB off the
mids, so what arrives is a rumble. **If dBC is more than about 15 dB above dBA at the neighbor, look at the bass first.** Here a cut of the bass
alone is enough, and voices and guitars can stay as loud as they are.

If your ordinance has no dBC limit, keep the check anyway: complaints are about what people hear and feel, not about dBA.

### Night-mode DSP

`dsp-config` looks for a small cut of bass and volume that brings the prediction to PASS, so at least 3 dB below both limits. It
adds one low shelf at 150 Hz if the garage has none, and prints a CamillaDSP configuration:

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine dsp-config --preset uninsulated-steel-door-subwoofer; echo "exit $?"
```

```text
# Neighbor-safe night mode, cut-only, by garage_audio.acoustic_leakage_neighbor_engine.
# Replace the device placeholders. Start with the volume down.
# Limits of this session: playback 240 min, sweeps -20 dBFS, direct identify -30 dBFS.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  neighbor_eq_1:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 150.0
      q: 0.7
      gain: -6.0
  main_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 80.0
      order: 4
  sub_subsonic:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 25.0
      order: 4
  sub_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 80.0
      order: 4
  sub_delay:
    type: "Delay"
    parameters:
      delay: 4.0
      unit: "ms"
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
mixers:
  outputs:
    channels:
      in: 2
      out: 3
    labels: ["main_left", "main_right", "sub"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: -6.03
          - channel: 1
            gain: -6.03
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["neighbor_eq_1"]
  - type: "Mixer"
    name: "outputs"
  - type: "Filter"
    channels: [0, 1]
    names: ["main_highpass", "output_limiter"]
  - type: "Filter"
    channels: [2]
    names: ["sub_subsonic", "sub_lowpass", "sub_delay", "output_limiter"]
exit 0
```

- Every EQ gain is 0 dB or a cut, and every output ends in a limiter. If the volume is lowered, the limiter goes down with it, to -12 dBFS at the
  lowest.
- The result has passed the [DSP linter](dsp-linter.md) without a warning, or nothing is printed. The tests also run `camilladsp --check` 4.1.3
  on every preset and layout.
- **Before use**, replace both `PLACEHOLDER` devices, compare the crossover with your speakers, and start with the volume down.
- The layouts are `stereo`, `2.1` and `biamp`. For the crossover of an active speaker see the
  [bi-amp guide](guides/active-biamp-crossover-guide.md), for the subwoofer the [crossover advisor](crossover-advisor.md).
- The prediction does not count the crossover, the subsonic filter and the limiter. They only lower the level.

To try a change yourself, put it on top of a preset. A bedroom behind the garage wall is judged with the much lower indoor limits, and fails
with 56 dBA in the garage. With 6 dB less volume it passes:

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine analyze --preset shared-wall-sleeping-bedroom --volume-db -6; echo "exit $?"
```

```text
PASS: Bedroom behind the garage wall at night
Inside 50.0 dBA, 57.0 dBC; in the next room, quiet_hours:
  PASS   20.4 dBA, limit 30, margin +9.6 dB
  PASS   41.9 dBC, limit 45, margin +3.1 dB
      Hz   inside     TL  neighbor  weakest element
    31.5     49.2   10.0      39.2  shared wall (100 %)
      63     53.2   13.0      40.2  shared wall (100 %)
     125     51.2   17.0      34.2  shared wall (100 %)
     250     48.2   29.0      19.2  shared wall (100 %)
     500     46.2   38.0       8.2  shared wall (100 %)
    1000     45.2   45.0       0.2  shared wall (100 %)
    2000     42.2   43.0      -0.8  shared wall (100 %)
    4000     39.2   42.0      -2.8  shared wall (100 %)
    8000     34.2   47.0     -12.8  shared wall (100 %)
Highest compliant level inside: 53.1 dBA, 60.1 dBC; reduction needed: 0.0 dB
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
exit 0
```

A gap or a door can be repaired. A finished shared wall can not easily, so here less level is what helps.

## Your own garage

Measure the areas of the parts that face the neighbor: door, wall, windows and gaps. A gap of 5 mm along 5 m is 0.025 m². Save this as
`garage.json` and change the values:

```json
{
  "label": "My garage",
  "period": "quiet_hours",
  "distance_m": 18,
  "interior": {"level_db": 72, "weighting": "dBA", "shape": "bass_heavy_music"},
  "surfaces": [
    {"type": "insulated_steel_door_r16", "area_m2": 10.3, "label": "garage door"},
    {"type": "air_gap", "area_m2": 0.025, "label": "gap under the door"},
    {"type": "single_pane_window", "area_m2": 1.2, "label": "window"},
    {"type": "insulated_drywall_wall", "area_m2": 7.5, "label": "front wall"}
  ],
  "limits": {"dba": 45, "dbc": 60},
  "dsp": {"layout": "2.1", "sub_delay_ms": 4}
}
```

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine analyze --input garage.json; echo "exit $?"
```

```text
PASS: My garage
Inside 72.0 dBA, 86.5 dBC; at 18 m, quiet_hours:
  PASS   24.6 dBA, limit 45, margin +20.4 dB
  PASS   46.8 dBC, limit 60, margin +13.2 dB
      Hz   inside     TL  neighbor  weakest element
    31.5     81.2   10.6      44.4  garage door (49 %)
      63     85.2   13.5      45.4  garage door (48 %)
     125     79.2   16.8      36.2  garage door (51 %)
     250     71.2   21.2      23.8  garage door (71 %)
     500     67.2   23.7      17.2  garage door (64 %)
    1000     66.2   26.5      13.4  gap under the door (58 %)
    2000     63.2   28.2       8.6  gap under the door (86 %)
    4000     60.2   28.2       5.1  gap under the door (87 %)
    8000     55.2   28.6      -1.8  gap under the door (95 %)
Highest compliant level inside: 85.2 dBA, 99.8 dBC; reduction needed: 0.0 dB
Prediction only: nothing was played or applied. Measure at the property line, check the local ordinance and replace the device placeholders before use.
exit 0
```

| Name | Meaning |
|---|---|
| `interior` | `level_db` with a `weighting` (`dBA`, `dBC`, `dBZ`) and a `shape`, or a measured `spectrum` with all nine bands, such as `{"31.5": 80, "63": 84, ...}` |
| `surfaces` | 1 to 50 elements with `type`, `area_m2` and an optional `label` |
| `path` | `outdoor` (default) with `distance_m`, or `shared_wall` with `receiver_absorption_m2` (10 m² is a furnished bedroom) |
| `period` | `daytime` (default), `evening` or `quiet_hours` |
| `limits` | `dba` and `dbc`, instead of the defaults |
| `playback_min` | Length of a session, up to 240 minutes |
| `dsp` | `layout`, `sample_rate_hz`, `eq` and the fields in [Safety bounds](#safety-bounds) |

The shapes are `flat`, `music`, `bass_heavy_music`, `acoustic_music`, `speech` and `power_tools`. A measured spectrum is better than any of
them. `--input -` reads from stdin. A file may have up to 256 KiB and 16 levels, and unknown or repeated names are errors: a mistyped limit is
never ignored.

```sh
python3 -m garage_audio.acoustic_leakage_neighbor_engine analyze --preset closed-insulated-quiet-hours --distance-m nan; echo "exit $?"
```

```text
error: distance_m: must be a number from 0.01 to 10000 m
exit 2
```

## Reference

### Envelope transmission loss

In dB per octave band in Hz. These are rounded, typical figures in the style of handbook tables, **not the data of a product**:

| Element | What it is | 31.5 | 63 | 125 | 250 | 500 | 1000 | 2000 | 4000 | 8000 |
|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| `uninsulated_steel_door` | Uninsulated steel sectional door | 8 | 10 | 13 | 16 | 19 | 23 | 26 | 28 | 29 |
| `insulated_steel_door_r9` | Insulated polyurethane steel door, R-9 | 9 | 12 | 15 | 18 | 21 | 25 | 32 | 37 | 39 |
| `insulated_steel_door_r16` | Insulated polyurethane steel door, R-16 | 11 | 14 | 17 | 20 | 23 | 28 | 36 | 41 | 43 |
| `solid_core_door` | Solid-core exterior man-door | 14 | 17 | 21 | 25 | 28 | 30 | 32 | 35 | 37 |
| `air_gap` | Unsealed weatherstrip gap or air leak | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `single_pane_window` | Single-pane window | 12 | 15 | 18 | 22 | 26 | 30 | 31 | 27 | 33 |
| `double_pane_window` | Double-pane window | 13 | 17 | 20 | 20 | 29 | 36 | 38 | 32 | 40 |
| `insulated_drywall_wall` | 2x4 insulated drywall wall | 10 | 13 | 17 | 29 | 38 | 45 | 43 | 42 | 47 |
| `cmu_wall` | Concrete block (CMU) wall | 28 | 31 | 35 | 39 | 44 | 50 | 55 | 59 | 61 |
| `open_garage_door` | Open garage door | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

The doors are the panels only. Add the leak around them as an `air_gap`, or the prediction is too good.

### Ordinance thresholds

Default limits at the neighbor, outdoors at the property line or inside the next room:

| Path | Period | dBA | dBC |
|---|---|--:|--:|
| `outdoor` | `daytime` | 55 | 70 |
| `outdoor` | `evening` | 50 | 65 |
| `outdoor` | `quiet_hours` | 45 | 60 |
| `shared_wall` | `daytime` | 40 | 55 |
| `shared_wall` | `evening` | 35 | 50 |
| `shared_wall` | `quiet_hours` | 30 | 45 |

**Replace them with the limits of your town** (`limits`, `--limit-dba`, `--limit-dbc`). The dBA values are common in residential ordinances. The
dBC values are a convention of this engine, 15 dB above dBA, as many towns have none.

FAIL is above a limit. WARN is from 3 dB below a limit up to the limit itself, and PASS is below that. The worse of dBA and dBC counts.

### Weightings

IEC 61672-1, in dB per octave band in Hz:

| Weighting | 31.5 | 63 | 125 | 250 | 500 | 1000 | 2000 | 4000 | 8000 |
|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| A | -39.4 | -26.2 | -16.1 | -8.6 | -3.2 | 0 | 1.2 | 1 | -1.1 |
| C | -3 | -0.8 | -0.2 | 0 | 0 | 0 | -0.2 | -0.8 | -3 |

### Safety bounds

Values outside are refused with exit code 2, never corrected silently. Both ends are allowed:

| Field | Lowest | Highest | Unit and meaning |
|---|--:|--:|---|
| `gain_db` | -24 | 0 | dB, each EQ filter: cut only |
| `volume_db` | -100 | 0 | dB: cut only |
| `q` | 0.1 | 0.7071 | of a shelf: above 0.7071 (1/√2) a cut overshoots into a boost |
| `limiter_dbfs` | -12 | -0.1 | dBFS, on every output |
| `sweep_dbfs` | -60 | -12 | dBFS, test sweeps |
| `identify_dbfs` | -60 | -20 | dBFS, a signal straight to one driver |
| `tweeter_hpf_hz` | 800 | 10000 | Hz, `biamp`: the high-pass that protects the tweeter |
| `sub_delay_ms` | 0 | 20 | ms, `2.1` |
| `sub_lpf_hz` | 40 | 200 | Hz, `2.1` |
| `subsonic_hz` | 10 | 35 | Hz, `2.1`: the high-pass that protects the subwoofer |
| `playback_min` | 0 | 240 | min, one session |

The response of every shelf and of the whole EQ is also calculated and refused if it rises above 0 dB anywhere. `NaN`, infinities, texts and
`true` are not numbers. The [safety invariants](guides/safety-invariants.md) explain the bounds that the whole project shares.

## The model and its limits

1. **Envelope.** `TL_comp = -10 log10(sum(S_i × 10^(-TL_i / 10)) / S_total)` in every octave band. The share of an element is its part of
   that sum, and the shares add up to 100 %.
2. **Outside the wall.** `L_facade = L_in - TL_comp - 6 dB`, for a diffuse field inside (EN 12354-4).
3. **Outdoors.** The front is a point source above hard ground and spreads over a hemisphere: 6 dB less for each doubling of the distance.
   Air absorption is that of ISO 9613 at 10 °C and 70 % humidity.
4. **Shared wall.** `L = L_in - TL_comp + 10 log10(S_total / A)`, with the absorption area `A` of the next room.
5. **Everything is linear**, so the highest permitted level inside is the present level plus the headroom, for the same music.

What it does not know:

- **Your building.** Real doors vary by several dB, and by more below 100 Hz, where laboratories rarely test.
- **Reflections, wind and barriers are not modeled.** Facades and other houses can add about 3 dB, a wind towards the neighbor can add more
  at a distance, and a fence can take some of it away. The WARN margin of 3 dB is meant for this and does not cover everything.
- **Room modes, structure-borne sound and flanking paths.** A subwoofer on the slab of an attached house can be louder in the bedroom
  than calculated.
- **Close to the door** the point source is a rough guess. Trust it from a few door widths away.
- **Tonal or impulse penalties and the background noise** that some ordinances count.

To check the prediction, play your usual music, measure dBA and dBC inside and at the property line, and compare the differences. The
[neighbor noise guide](guides/neighbor-noise-and-open-door.md#4-measure-your-own-door) shows how.

## From Python

```python
from garage_audio import acoustic_leakage_neighbor_engine as engine

garage = engine.get_preset('uninsulated-steel-door-subwoofer')
report = engine.analyze(garage)
print(report['verdict'], report['compliance']['limited_by'], report['compliance']['required_reduction_db'])
print(report['leakage']['dominant']['63']['label'])
night = engine.dsp_config(garage)
print(night['after']['verdict'], night['night_mode']['eq'][0]['gain_db'], night['lint']['warnings'])
```

```text
FAIL dbc 2.104244
garage door
PASS -6.0 0
```

An invalid value raises `LeakageEngineError`. Its `message` starts with the name of the field, and its `code` is stable.

## Problems and ideas

Better transmission loss data, measured garages and bugs are welcome in the [issues](https://github.com/blankenshipz/garage-audio/issues).
Leave addresses and other details of your neighbors out.
