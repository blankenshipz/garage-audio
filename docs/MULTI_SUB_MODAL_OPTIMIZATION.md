# Multi-sub modal cancellation

One sub booms at the workbench and disappears in the center bay. Two to four subs, each with the right delay, polarity and trim, can even that
out: where one sub drives a room mode, another one takes it down. This engine calculates those settings from the size of your garage, the places
of the subs and the places where you listen. It then cuts the peaks that all seats share, and writes a CamillaDSP configuration.

The code is `garage_audio/multi_sub_modal_engine.py`: standard library only, no measurement and no account. It is read-only: it plays nothing and
applies nothing.

**It is a calculation for an ideal room, not a measurement.** Take the result as a starting point, read the [limitations](#limitations), and
measure at the seats before you trust it.

## Quick start

From the root of the checkout:

```sh
python3 -m garage_audio.multi_sub_modal_engine --preset four_corner_bay
```

```text
four_corner_bay: 4 subs, 4 seats, 25 to 100 Hz
                              before   aligned     after
  Seat variance, dB^2          34.23      8.72      8.72
  Seat deviation, dB            5.85      2.95      2.95
  Ripple, dB                   19.68      5.55      5.42
  Ripple, worst seat, dB       41.86     17.34     17.43
  Mean level, dB                6.62      7.26      6.87
  Settings:                delay   polarity       trim   high-pass
    front_left          13.6 ms   normal     -11.0 dB     18.0 Hz
    front_right          0.0 ms   inverted     0.0 dB     18.0 Hz
    rear_left           16.7 ms   normal      -1.0 dB     18.0 Hz
    rear_right          18.2 ms   normal       0.0 dB     18.0 Hz
  Shared cuts:
     47.0 Hz   -1.0 dB  Q 2
  Room modes: 10 of 29 are driven less, 19 more.
    Largest reductions:              before     after
     114.3 Hz (0, 4, 0)  axial       -1.8 dB  -22.5 dB
     113.3 Hz (4, 0, 1)  tangential  -1.8 dB  -21.1 dB
     111.1 Hz (4, 2, 0)  tangential  -1.7 dB  -17.6 dB
      57.2 Hz (0, 2, 0)  axial       -0.4 dB  -13.2 dB
      61.2 Hz (0, 0, 1)  axial       -0.5 dB  -13.0 dB
      47.6 Hz (2, 0, 0)  axial       -0.3 dB   -7.0 dB
...
```

The CamillaDSP configuration follows below that. It takes about a second.

| Line | Field in JSON | Meaning |
|---|---|---|
| Seat variance | `seat_variance_db2` | How much the level differs from seat to seat, averaged over 25 to 100 Hz. Lower is better; this is what the search is for |
| Seat deviation | `seat_std_db` | The square root of it, in dB |
| Ripple | `ripple_db` | Highest minus lowest point of the average of all seats |
| Ripple, worst seat | `worst_seat_ripple_db` | The same at the seat where it is largest |
| Mean level | `mean_level_db` | How loud the array is; 0 dB is one sub in the free field at 1 m |

`before` has no delay, no trim and normal polarity, but the high-pass filters. `aligned` has the settings of each sub, and `after` also has the
shared cuts.

## Which tool to use

| You have | Use |
|---|---|
| Room and places only, and you want per-sub settings, shared cuts and the effect on each room mode | This engine |
| Room and places only, and you want a score, or up to 16 seats | The [spatial bass optimizer](multisub-optimizer-engine.md) |
| Measured responses of each sub at each seat | The [multi-subwoofer optimizer](multisub-optimizer.md). Measurements beat every model |
| One sub | [Room modes and placement](room-acoustics.md) |

## Placement presets

| Preset | Subs | Good for | Seat variance, before to after |
|---|---|---|---|
| `dual_opposed_midwall` | 2 sealed, halfway along the opposite side walls | A free wall on both sides of a two-car garage | 29.1 to 19.1 dB² |
| `front_corner_rear_diagonal` | 2 sealed, front corner and the rear corner diagonal to it | Corners are free, the walls are full of shelves | 27.7 to 18.8 dB² |
| `four_corner_bay` | 4 sealed, all corners | Workbench and vehicle bay in one room | 34.2 to 8.7 dB² |
| `ported_corners_sealed_rear` | 2 ported in the front corners, 1 sealed at the rear wall | A mix of what you own; shows the protection of ported subs | 34.2 to 9.4 dB² |

All of them have the workbench, the center bay and the patio doorway as seats, and `four_corner_bay` also has the vehicle bay. The numbers are for
these rooms and seats only, so do not compare the presets with each other: run your own room.

What the places do:

- **Opposite mid-walls:** both subs are in the node of the first mode along the garage, so they do not drive it. With the same polarity they also
  cancel the first mode across it. Inverting one of them brings that mode back.
- **Diagonal corners:** a corner drives every mode. With the same polarity, the two subs cancel the modes that are odd along just one of the length
  and the width, but not the others.
- **Four corners:** in phase, they cancel every mode that is odd along the length or the width. The settings give up a part of that where it makes
  the seats more alike.

Four subs give the search more to work with than two. If a sub ends up with a trim near -12 dB, like `front_left` above, it hardly contributes: try
the array without it before you buy the fourth one.

## Your own garage

Measure with a tape from one corner of the floor: x along the length, y along the width, z up, in meters. Use the middle of the cone for a sub
and the height of your ears for a seat. Save this as `garage.json`:

```json
{
  "name": "my garage",
  "dimensions_m": [6.8, 5.6, 2.5],
  "rt60_s": 0.6,
  "crossover_hz": 90,
  "limiter_dbfs": -3,
  "subs": [
    {"name": "beside the bench", "position_m": [6.4, 0.4, 0.4], "enclosure": "ported", "fb_hz": 34, "subsonic_hpf_hz": 20},
    {"name": "back wall", "position_m": [0.4, 3.0, 0.3], "enclosure": "sealed"}
  ],
  "seats": [
    {"name": "workbench", "position_m": [5.6, 1.4, 1.5]},
    {"name": "center bay", "position_m": [3.4, 2.8, 1.5]},
    {"name": "patio doorway", "position_m": [0.7, 4.6, 1.6]}
  ]
}
```

```sh
python3 -m garage_audio.multi_sub_modal_engine --layout garage.json
```

```text
my garage: 2 subs, 3 seats, 25 to 100 Hz
                              before   aligned     after
  Seat variance, dB^2          22.71     15.63     15.63
  Seat deviation, dB            4.77      3.95      3.95
  Ripple, dB                   16.48     13.97     12.84
  Ripple, worst seat, dB       32.42     29.39     26.78
  Mean level, dB                8.05      6.79      5.95
  Settings:                delay   polarity       trim   high-pass
    beside the bench     0.0 ms   normal      -1.0 dB     25.5 Hz
    back wall           14.5 ms   inverted     0.0 dB     18.0 Hz
  Shared cuts:
     40.0 Hz   -3.0 dB  Q 4
     61.0 Hz   -1.0 dB  Q 4
  Room modes: 16 of 25 are driven less, 9 more.
    Largest reductions:              before     after
      66.2 Hz (1, 2, 0)  tangential  -0.8 dB  -21.0 dB
      68.6 Hz (0, 0, 1)  axial       -1.0 dB  -17.4 dB
      25.2 Hz (1, 0, 0)  axial       -6.9 dB  -13.8 dB
      50.4 Hz (2, 0, 0)  axial       -0.8 dB   -5.7 dB
      85.1 Hz (2, 0, 1)  tangential  -1.6 dB   -4.4 dB
     114.7 Hz (0, 3, 1)  tangential  -6.1 dB   -8.2 dB
  Safety:
    [SUBSONIC_HPF_RAISED] The high-pass of beside the bench was raised from 20 to 25.5 Hz, the lowest that is safe.
    [OK] Cuts only, delays from 0 to 20 ms, limiter at -3 dBFS on every output.
    [OK] dsp_linter: no violation.
  Read-only: no sound was played and no setting was applied. Start with the amplifiers turned down.
...
```

The ported sub was stated with a high-pass at 20 Hz. Tuned to 34 Hz it needs 25.5 Hz, so the engine raised it and says so.

| Field | Values | Default |
|---|---|---|
| `dimensions_m` | Length and width 2 to 15 m, height 1.8 to 6 m | Required |
| `subs` | 2 to 4, each with `position_m` and `enclosure`, and maybe `name` | Required |
| `enclosure` | `sealed` or `ported`. It has no default, so that no ported sub loses its protection by accident | Required |
| `fb_hz` | Port tuning, 10 to 80 Hz. Only for a ported sub, and required there | |
| `subsonic_hpf_hz` | The high-pass you want, 5 to 80 Hz. Raised if it is too low | The lowest safe one |
| `seats` | 2 to 8, each with `position_m` and maybe `name` | Required |
| `rt60_s` | Decay time of the bass, 0.1 to 3 s | 0.5 |
| `crossover_hz` | Low-pass for all subs, 40 to 200 Hz, above every high-pass | None |
| `limiter_dbfs` | Limiter ceiling, -12 to -0.1 dBFS | -1 |

An unknown field is refused, and so is a field that is given twice in the file, so a typing error does not go unnoticed.

## Smoothing between seats, or EQ?

They solve different problems, and the order matters.

1. **Delay, polarity and trim per sub** change how the subs add up at each place. Only these, and moving a sub, can make the seats more alike.
2. **The shared EQ** is the same for all subs, so it changes every seat by the same amount. It lowers a peak that all seats have, and can never
   change the difference between two of them. That is why the seat variance is the same in `aligned` and `after`.

For the EQ, the engine takes the power average of all seats, smooths it over 1/6 octave, and puts a peaking cut on what is more than 1.5 dB above
the median. By default there are up to 3 cuts, with a Q of 4 at most, because the real peak is seldom exactly where the model has it. A cut that
raises the ripple of the average is left out. One seat can still get a little more ripple, as the worst seat of `four_corner_bay` does (17.34 to
17.43 dB).

**A null is never boosted.** At a null the direct sound and its reflections cancel, so a boost heats the voice coil and the null stays. Move the sub
or the seat, or let another sub fill it.

The search weighs evenness against ripple and level. Without that, it would find subs that cancel each other everywhere: very even, and silent.

## Safety bounds

No option relaxes these limits. They are checked in every public function, on the command line, and again in the finished configuration.

| What | Limit | Outside of it |
|---|---|---|
| Delay of a sub | 0 to 20 ms | Refused |
| Trim of a sub | -12 to 0 dB, never a boost | Refused |
| Gain of a shared cut | -12 to 0 dB, peaking only, no shelves, 5 cuts at most | Refused |
| Mixer sources of a sub | Each 0 dB or below, together -12 to 0 dB, never a linear gain | Refused by `verify_config` |
| Limiter | -12 to -0.1 dBFS, the last filter of every output | Refused |
| High-pass of a ported sub | At or above max(18 Hz, 0.75 × port tuning), fourth order | Raised, with a flag |
| High-pass of a sealed sub | At or above 18 Hz, fourth order; 18 Hz if you state none | Raised, with a flag |
| Ported sub without a valid `fb_hz` | | Refused |
| Compressor or another processor | Never made, and refused by `verify_config` | Refused |
| Volume of CamillaDSP | `volume_limit` is 0 dB | Refused by `verify_config` |
| NaN, infinity, true or false, a text for a number, a place outside the room | | Refused |

Below its tuning, a port no longer loads the cone, and the excursion grows quickly. That is why every ported sub gets its high-pass even if you did
not ask for one. If your manufacturer states a higher corner, set it: a higher one is kept.

| Flag | Meaning |
|---|---|
| `SUBSONIC_HPF_ADDED` | A ported sub was stated without a high-pass, and got one |
| `SUBSONIC_HPF_RAISED` | The stated high-pass was too low, and was raised |
| `NO_BETTER_ALIGNMENT` | No setting was better than none. Move a sub instead |
| `LEVEL_LOSS` | The bass is more than 3 dB quieter on average. Do not make up for it with a boost |

The limits protect against a wrong setting, not against too much power. The limiter works on the digital signal: it knows neither your amplifier
nor your driver.

## Use the result

1. Write the configuration to a file:

   `python3 -m garage_audio.multi_sub_modal_engine --layout garage.json --yaml > subs.yaml`
2. Replace the two device names, and set the format and the channel counts of your interface. Output 0 is the first sub of your file.
3. Check it with `verify_config`, as shown [below](#python), **before you add the main speakers**. It runs the [DSP linter](dsp-linter.md) and the
   stricter limits of this engine. It takes the configuration as a dict, so convert an edited YAML file to JSON first. It needs exactly one output
   per sub, so it refuses every configuration that has main speakers too.
4. Add your main speakers as further outputs after the subs, with their own crossover and limiter. **From here on, do not change anything that a sub
   passes**: its mixer sources, its filters, their order, the limiter and `volume_limit`. Nothing checks the limits of this engine any more. The
   DSP linter still checks the whole configuration, and you should run it, but it is less strict: it accepts a high-pass at 0.65 × port tuning
   where this engine needs 0.75, trims below -12 dB, and a boost in the mixer that a later trim takes back. To change a sub, go back to step 1.
5. All subs may be delayed against the mains, so align the mains to the subs with a delay on the mains, for example with the
   [phase advisor](phase-advisor.md).
6. Turn the amplifiers down, load it, and raise the level slowly.
7. Measure at every seat with and without the settings. Keep them only if the measurement is better too.

## Command line

```sh
python3 -m garage_audio.multi_sub_modal_engine --list-presets
```

```text
dual_opposed_midwall         2 subs, 3 seats. Two sealed subs halfway along the opposite side walls of a two-car garage
front_corner_rear_diagonal   2 subs, 3 seats. Two sealed subs in a front corner and the rear corner diagonal to it
four_corner_bay              4 subs, 4 seats. Four sealed subs in all corners around the workbench and the vehicle bay
ported_corners_sealed_rear   3 subs, 3 seats. Two ported subs in the front corners, tuned to 32 Hz, and a sealed one at the rear wall
```

| Option | Meaning |
|---|---|
| `--preset` NAME | One of the presets |
| `--layout` PATH | Your own layout as a JSON file, up to 256 KiB |
| `--list-presets` | List the presets |
| `--limiter-dbfs` DBFS | Limiter ceiling, in place of that of the layout |
| `--max-eq-bands` N | Shared cuts, 0 to 5; 3 by default, 0 for none |
| `--json` | The whole plan as JSON, with every mode, the configuration and the result of the linter |
| `--yaml` | Only the CamillaDSP configuration |

```sh
python3 -m garage_audio.multi_sub_modal_engine --preset dual_opposed_midwall --max-eq-bands 0 --limiter-dbfs -6 --json > plan.json
python3 -m garage_audio.multi_sub_modal_engine --preset dual_opposed_midwall --yaml > subs.yaml
```

The exit status is 0 for a plan, and 2 for values or arguments that were refused, with one line on stderr. With `--json`, refused values also give
`{"ok": false, "error": {"code": ..., "message": ...}}` on stdout. The same input always gives the same plan.

## Python

Optimize, and look at the settings:

```python
from garage_audio import multi_sub_modal_engine as engine

plan = engine.optimize_layout('dual_opposed_midwall')
for item in plan['settings']:
    print(item['name'], item['delay_ms'], 'ms', item['polarity'], item['trim_db'], 'dB')
for stage, values in plan['metrics'].items():
    print(stage, values['seat_variance_db2'], values['ripple_db'])
```

```text
left_wall 4.1 ms 1 -0.5 dB
right_wall 0.0 ms 1 0.0 dB
before 29.106 23.793
aligned 19.057 13.755
after 19.057 9.68
```

Try settings of your own, without a search. `modal_excitation` tells what they do to each mode:

```python
from garage_audio import multi_sub_modal_engine as engine

layout = engine.preset_layout('dual_opposed_midwall')
inverted = [{'delay_ms': 0, 'polarity': 1, 'trim_db': 0}, {'delay_ms': 0, 'polarity': -1, 'trim_db': 0}]
print(engine.evaluate_layout(layout)['seat_std_db'], engine.evaluate_layout(layout, inverted)['seat_std_db'])
for mode in engine.modal_excitation(layout, inverted)[:3]:
    print(mode['freq_hz'], mode['indices'], mode['before_db'], mode['after_db'])
```

```text
5.395 9.208
28.583 [1, 0, 0] -60.0 -60.0
31.182 [0, 1, 0] -60.0 -0.18
42.3 [1, 1, 0] -60.0 -60.0
```

Check a configuration after you edited it, and see what a refusal looks like:

```python
from garage_audio import multi_sub_modal_engine as engine

layout = engine.preset_layout('ported_corners_sealed_rear')
config = engine.optimize_layout(layout)['camilladsp']['config']
print(engine.verify_config(layout, config)['ok'])
config['filters']['sub_1_subsonic']['parameters']['freq'] = 22.0
print(engine.verify_config(layout, config)['violations'])

del layout['subs'][0]['fb_hz']
try:
    engine.optimize_layout(layout)
except engine.ModalEngineError as error:
    print(error.code, '-', error)
```

```text
True
['front_left: needs a high-pass at 24 Hz or above.']
missing_port_tuning - subs[0].fb_hz: a ported sub needs its port tuning, or its subsonic high-pass cannot be set
```

| Function | Gives |
|---|---|
| `optimize_layout(layout, max_eq_bands=3)` | The whole plan |
| `evaluate_layout(layout, settings=None, shared_eq=())` | The metrics of given settings |
| `seat_levels(layout, settings=None, shared_eq=(), freqs_hz=None)` | The level at every seat and frequency |
| `modal_excitation(layout, settings=None)` | How much the array drives each mode, before and after |
| `room_modes(dimensions_m)` | The axial and tangential modes from 20 to 120 Hz |
| `build_camilladsp_config(layout, settings, shared_eq=())`, `emit_camilladsp_yaml(...)` | The configuration as a dict or as YAML |
| `verify_config(layout, config)` | `ok`, `violations` and `warnings` of a configuration for this layout |
| `preset_layout(name)`, `list_presets()` | A preset to change, or all of them |

`layout` is a dict like the JSON above, or the name of a preset. Everything that is refused raises `ModalEngineError`, a `ValueError` with a `code`.

## How it calculates

The pressure at a seat is the sum of all modes of a box with rigid walls, for each sub with its delay, polarity, trim and high-pass. The report
lists the axial and tangential modes from 20 to 120 Hz, which matter most. The sum also has the oblique modes and everything up to 300 Hz, because
the levels between the modes would be wrong without them.

The search starts from every combination of polarities and from delays that follow the distances. It changes one sub at a time, first in steps of
1 ms and 3 dB, then down to 0.1 ms and 0.5 dB. It has no random part. It finds a good solution, but it does not prove that there is no better one.

## Limitations

- **Only rectangular rooms.** An L-shape, a sloped roof or an open garage door changes the modes, and a door that is open lets much of the lowest
  bass out. Calculate with the door closed, and measure with the door as you use it.
- **The room is empty and rigid.** A car, shelves, a thin metal door or drywall shift and damp the modes, often by several Hz. All modes have the same
  decay here.
- **The subs are equal, flat and small.** Their own roll-off and the phase of a port are not modeled. With ported and sealed subs in one array this
  matters most: around the port tuning their phases are far apart, so check those delays by measurement first.
- **The crossover low-pass is not in the metrics**, neither its level nor its phase, although it is in the configuration. It is the same for all
  subs, so the seat variance stays as it is. But the ripple, the mean level and `seat_levels` describe the subs without it: with `crossover_hz` at
  100, the subs alone are 6 dB lower at 100 Hz and 3 dB lower at 80 Hz than calculated. The main speakers should fill that in.
- **Trims are relative.** Set all subs to the same level, measured close to the cone, before you use the trims.
- **Seats are points.** The result holds near them, and less so elsewhere. Add seats where people really stand.
- **The numbers are more precise than the model.** Do not expect the improvement in dB from the table, only its direction, and even that needs a
  measurement.
- **The main speakers are not in the calculation.** Around the crossover they change the sum.
- **It has not been verified by a measurement in a real garage.** The tests check the calculation, the limits and the configuration, not the sound.
