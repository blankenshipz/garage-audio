# Multi-subwoofer optimizer

`garage-audio multisub` works out the delay, polarity and trim of 2 to 4 subwoofers so that the bass from 20 to 120 Hz
is as alike as possible at 1 to 6 seats. It also simulates a plan and checks one against fixed safety limits. The code
is in `garage_audio/multisub_optimizer.py` (standard library only).

**The safety rule: only cut, never boost.** Trims and EQ gains stay at or below 0 dB, delays stay between 0 and 25 ms,
and a sub declared as ported always gets a subsonic high-pass. A null is not boosted: move a sub or a seat.

It is read-only: it plays nothing, writes nothing and applies nothing. It does not measure either: you supply the
responses as a file, or a room to calculate them for. The CamillaDSP filters in a plan are a preview, marked
`"applied": false`.

For room modes and where to put a sub, see [room modes, boundary nulls and placement](room-acoustics.md). For how long
the bass rings, see [room decay](room-decay.md).

## Quick start

```sh
garage-audio multisub optimize --preset garage_dual_corners
garage-audio multisub optimize --file ./responses.json --ported-tuning-hz 30 --json > plan.json
garage-audio multisub simulate --file ./responses.json --plan plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 30
```

The first is a dry run for a calculated room. The others use [your own measurements](#measured-responses).

## Why more than one sub

Room modes make the bass loud at one seat and weak at another. EQ changes all seats alike, so it cannot remove a
difference between them. Two or more subs excite the modes differently, and their relative delay, polarity and level
decide how they add up at each seat. That is what can make the seats more alike.

| Setting | Changes the difference between seats | Changes the average response |
|---|---|---|
| Delay, polarity and trim per sub | Yes | Yes |
| EQ shared by all subs | No | Yes: it lowers modal peaks |

So the optimizer aligns the subs first. Only then, and only if you allow it with `--max-peq`, does it add cuts that are
the same for all subs.

## How it works

1. **Complex summation.** At every frequency and seat, the responses of the subs are added as complex numbers, with
   level and phase. This shows where they add up and where they cancel. Levels alone cannot show that.
2. **Rough search.** With two subs, every delay in 1 ms steps is tried with both polarities and with trims in 2 dB
   steps. With three or four, a rough search starts from every combination of polarities.
3. **Fine search.** The best starting points are refined by changing one sub at a time (with four subs also pairs), in
   ever smaller steps down to 0.05 ms and 0.25 dB.
4. **Shared cuts.** With `--max-peq`, cuts are fitted one by one to the peaks of the mean curve. A cut that flattens
   too little for the level it costs is left out, so there may be fewer than you allowed.
5. **Audit.** The finished plan goes through the same check as `multisub audit`. A plan that fails is not returned.

The search has no random numbers: the same input gives the same plan. It finds a good alignment, not provably the best
one. If nothing beats the subs as they are, the plan leaves them unaligned and a note says so.

It mainly minimizes `seat_std_db`. Flatness and the range between the highest and lowest level count for less. Lost
level and long delays count against an alignment. One of the lesser goals can therefore get worse; a note then says
which.

### Metrics

| Field | Meaning | Better |
|---|---|---|
| `seat_std_db` | Standard deviation between the seats, averaged over the frequencies: the seat-to-seat variance | Lower |
| `flatness_std_db` | Standard deviation of the mean curve over frequency | Lower |
| `spread_db` | Highest minus lowest level of all seats and frequencies | Lower |
| `seat_spread_db` | Difference between the loudest and quietest seat, averaged over the frequencies | Lower |
| `headroom_delta_db` | Mean level compared with the unaligned subs | Near 0 |
| `summation_loss_db` | Mean level compared with subs that add up perfectly everywhere; at most 0 | Near 0 |

"Unaligned" means no delay, trim, polarity change or EQ, but with the subsonic high-pass already in place. With a
single seat, `seat_std_db` is always 0 and only the other goals count.

## Safety limits

The limits are fixed in the code; no option changes them. `optimize` stays within them, `simulate` refuses a plan
outside them, and `audit` reports every violation.

| Setting | Limit |
|---|---|
| Number of subs and seats | 2 to 4 subs, 1 to 6 seats |
| `delay_ms` per sub | `0.0 <= delay_ms <= 25.0`, never negative |
| `trim_db` per sub | `-12.0 <= trim_db <= 0.0`, cut-only |
| `polarity` per sub | `"normal"` or `"inverted"`, nothing else |
| EQ bands, shared and per sub | At most 6 in each list, type `Peaking` only |
| `gain_db` of a band | `-12.0 <= gain_db <= 0.0`, cut-only |
| `q` of a band | `0.5 <= q <= 10.0` |
| `freq_hz` of a band | 10 to 500 Hz |
| `subsonic_hpf` of a ported sub | Required, see [below](#subsonic-protection) |
| `applied` | Must be `false`, in the plan and in its CamillaDSP preview |

`optimize` only creates shared bands. The `peq` list of a sub is for plans made by hand.

**Delays above 20 ms:** a [stored configuration](audio-configuration.md) accepts at most 20 ms. A plan with a delay
above 20 and up to 25 ms is still safe, but the audit warns that it cannot be stored as it is.

### Subsonic protection

Below its port tuning, a ported sub loses the air load on its cone. The cone then moves much further for the same
signal and can be damaged. Every sub declared as ported therefore gets a high-pass:

- Type: `ButterworthHighpass`, order 4 (24 dB per octave).
- Corner: 0.7 x `port_tuning_hz`, but never below 15 Hz. A port tuned to 30 Hz gives 21 Hz; one tuned to 20 Hz
  gives 15 Hz.
- Port tunings from 10 to 80 Hz are accepted.

The search takes the phase of this filter into account. The audit accepts Butterworth and Linkwitz-Riley high-passes
(`ButterworthHighpass`, `LinkwitzRileyHighpass`) of order 2 or 4. The corner must be from 15 to 120 Hz and no more than
5% below 0.7 x the tuning. A corner above the port tuning gives a warning, because it removes usable bass.

> **State the port tuning of every ported sub.** The optimizer cannot tell from a response whether a sub is ported.
> Without `--ported-tuning-hz` it adds **no** high-pass, and the plan still passes the audit, with a warning for each
> sub. Do not use such a plan with a ported sub.

The value is one number for all subs, or one per sub in the order of the subs, with `none` for a sub without a port:
`--ported-tuning-hz 35,none`.

## Commands

| Action | What it does |
|---|---|
| `optimize` | Finds the alignment and shows it as a plan. Needs `--file`, `--preset` or `--room` |
| `simulate` | Shows how even the bass is at the seats, with a plan or without one |
| `audit` | Checks a plan against the safety limits. Needs `--file` |

| Option | Actions | Meaning |
|---|---|---|
| `--file PATH` | `optimize`, `simulate` | JSON file with [measured responses](#measured-responses) or [a room](#a-room), at most 32 MiB. Not together with `--preset` or `--room` |
| `--file PATH` | `audit` | JSON file with the plan, also as printed by `optimize --json`. Required |
| `--preset NAME` | `optimize`, `simulate` | Calculate a room with one of the [presets](#presets) |
| `--room LxWxH` | `optimize`, `simulate` | Room size in metres, such as `6x5.4x2.6`. The placement of the preset is scaled to it. Default placement: `garage_dual_corners` |
| `--ported-tuning-hz HZ` | `optimize`, `audit` | Port tuning: one value for all subs, or one per sub such as `35,none` |
| `--max-peq COUNT` | `optimize` | Allow up to this many EQ cuts for all subs, 0 to 6. Default: 0 |
| `--plan PATH` | `simulate` | JSON file with a plan, or a [list of sub settings](#a-plan-made-by-hand). Default: nothing aligned |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

### Presets

| `--preset` | Subs | Seats | Default room (L x W x H) |
|---|---|---|---|
| `garage_dual_corners` | 2, in the front corners | 3 | 6.0 x 5.4 x 2.6 m |
| `living_room_opposing` | 2, halfway along opposite walls | 4 | 5.4 x 4.2 x 2.5 m |
| `theater_quad_midpoints` | 4, halfway along the walls | 6 | 7.0 x 5.0 x 2.7 m |

### Exit status

| Exit status | Codes | Meaning |
|---|---|---|
| 0 | | Success. For `audit`: the plan is safe, possibly with warnings |
| 1 | `file_unreadable`, `invalid_file` | An input file cannot be opened, is too large or is not JSON |
| 1 | | `audit` found at least one violation |
| 2 | `invalid_argument`, `invalid_responses`, `invalid_room`, `unknown_preset`, `plan_mismatch`, `unsafe_plan` | A usage error or a refused value. `unsafe_plan` also means that `simulate` got a plan outside the limits |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`. An `audit` that finds violations prints its
[report](#audit-report) instead.

## Examples

### Optimize

A preset, a preset in a room of another size, and a room size with the default placement:

```sh
garage-audio multisub optimize --preset living_room_opposing
garage-audio multisub optimize --preset theater_quad_midpoints --room 8x5.5x2.8
garage-audio multisub optimize --room 6x5.4x2.6 --max-peq 3 --ported-tuning-hz 30
```

The start of the output of the third:

```text
Alignment of 2 subs for 3 seats, from a calculated room. Nothing was applied.
Room 6.00 m x 5.40 m x 2.60 m, placement garage_dual_corners
  sub_1: delay 0.00 ms, normal polarity, trim -5.00 dB, subsonic high-pass 21 Hz
  sub_2: delay 12.95 ms, inverted polarity, trim 0.00 dB, subsonic high-pass 21 Hz
  EQ for all subs: 28.1 Hz, -10.5 dB, Q 6
  EQ for all subs: 64.2 Hz, -6 dB, Q 10
  EQ for all subs: 24.4 Hz, -5.5 dB, Q 6
Between seats: 3.96 dB -> 3.02 dB
Flatness: 4.80 dB -> 2.99 dB
Highest to lowest: 28.27 dB -> 24.91 dB
Level: -7.45 dB relative to the unaligned subs
Safety audit: passed
```

The cuts make the bass flatter, but they also cost about half of the 7.45 dB. Do not make up for that with a boost; lower
the main speakers instead.

From a file with measurements or a room, where only the first sub is ported, saved as a plan:

```sh
garage-audio multisub optimize --file ./responses.json --ported-tuning-hz 35,none --max-peq 2 --json > plan.json
```

### Simulate

```sh
garage-audio multisub simulate --preset garage_dual_corners
garage-audio multisub simulate --file ./responses.json
garage-audio multisub simulate --file ./responses.json --plan plan.json
garage-audio multisub simulate --plan plan.json
```

Without `--plan`, the subs are simulated unaligned. The last form works only for a plan from a calculated room, because
such a plan contains the room. For the plan from the third `optimize` example it prints:

```text
2 subs, aligned as planned, at 3 seats from 20 to 120 Hz
Between seats: 3.02 dB (standard deviation), 6.94 dB from loudest to quietest
Flatness: 2.99 dB. Highest to lowest: 24.91 dB
Level: -7.45 dB relative to the unaligned subs, -4.86 dB relative to a perfect sum
  seat_1: -14.7 dB at 90 Hz to 9.1 dB at 96 Hz
  seat_2: -11.7 dB at 33 Hz to 10.2 dB at 57 Hz
  seat_3: -10.7 dB at 35 Hz to 7.2 dB at 31 Hz
```

The subs in the plan and in the input must have the same names in the same order. To see whether a plan holds at other
seats, simulate it with responses measured there.

### Audit

```sh
garage-audio multisub audit --file plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 35,none --json
```

`--ported-tuning-hz` says which subs are ported whatever the plan claims. **Use it for every plan with a ported sub**:
otherwise a plan that does not mention the port gets only a warning.

A plan made by hand, with several mistakes:

```json
{
  "subwoofers": [
    {"name": "left", "delay_ms": 22, "polarity": "normal", "trim_db": 0},
    {"name": "right", "delay_ms": -1, "polarity": "flipped", "trim_db": 3}
  ],
  "shared_peq": [{"freq_hz": 45, "gain_db": 4, "q": 3}]
}
```

With `--ported-tuning-hz 35,none`, the audit prints this and ends with exit status 1:

```text
Plan is NOT SAFE: checked 2 subs and 1 EQ bands
  - shared_peq[0].gain_db: must be a finite number from -12 to 0 dB, not 4 (a boost)
  - subwoofers[0]: a ported sub without its subsonic high-pass (subsonic_hpf)
  - subwoofers[1].delay_ms: must be a finite number from 0 to 25 ms, not -1
  - subwoofers[1].trim_db: must be a finite number from -12 to 0 dB, not 3 (a boost)
  - subwoofers[1].polarity: must be normal or inverted
Warning: subwoofers[0].delay_ms: a stored configuration accepts at most 20 ms.
Warning: subwoofers[1]: it is not stated whether this sub is ported; a ported one needs a subsonic high-pass.
```

So a script can stop at an unsafe plan:

```sh
garage-audio multisub audit --file plan.json --ported-tuning-hz 35,none || exit 1
```

The audit ignores what a plan says about its own safety. It fails closed: an unknown setting or a part that cannot be
read is a violation. The CamillaDSP preview must match the settings, so a filter edited by hand is found too.

## Input files

### Measured responses

One curve for every sub at every seat, each sub measured **alone**:

```json
{
  "freqs_hz": [20, 40, 60, 80, 100, 120],
  "sub_names": ["left", "right"],
  "seat_names": ["sofa", "chair"],
  "responses": [
    [
      {"mag_db": [70, 78, 81, 76, 74, 72], "phase_deg": [-40, -75, -120, -160, -205, -240]},
      {"mag_db": [71, 74, 77, 79, 73, 70], "phase_deg": [-45, -90, -130, -185, -220, -270]}
    ],
    [
      {"mag_db": [69, 75, 78, 80, 72, 71], "phase_deg": [-50, -95, -140, -190, -235, -285]},
      {"mag_db": [70, 79, 80, 75, 75, 73], "phase_deg": [-38, -70, -115, -155, -200, -235]}
    ]
  ]
}
```

| Field | Value |
|---|---|
| `freqs_hz` | 3 to 4096 frequencies in increasing order, at least 3 of them from 20 to 120 Hz. Points outside that range are left out |
| `responses` | `responses[sub][seat]`: 2 to 4 subs, each with the same 1 to 6 seats |
| A curve | `{"mag_db": [...], "phase_deg": [...]}` or `{"re": [...], "im": [...]}`, one value per frequency |
| `sub_names`, `seat_names` | May be left out: then `sub_1`, `seat_1` and so on. Different names of at most 64 characters |

This example is too coarse for real use. With points more than 10 Hz apart, narrow peaks and nulls are missed, and a
note says so.

**Phase is required and must keep the arrival time.** Measure all subs at all seats with one shared timing reference,
such as a loopback or an acoustic reference. Do not use minimum phase, and do not shift each measurement to its own
start: both remove the time differences that the alignment is about.

### A room

A preset, with other dimensions if you like:

```json
{"preset": "garage_dual_corners", "dimensions_m": [6.5, 5.0, 2.7]}
```

Or a custom room with your own positions:

```json
{
  "dimensions_m": [6.0, 5.0, 2.6],
  "subs_m": [[0.4, 0.4, 0.3], [5.6, 4.6, 0.3]],
  "seats_m": [[3.2, 1.8, 1.1], [3.2, 3.2, 1.1]],
  "rt60_s": 0.5
}
```

| Field | Value |
|---|---|
| `dimensions_m` | Length and width 1.5 to 20 m, height 1.5 to 8 m |
| `subs_m` | 2 to 4 positions `[x, y, z]` in metres from one corner on the floor, along length, width and height |
| `seats_m` | 1 to 6 positions, in the same way, at ear height |
| `rt60_s` | Decay time of the bass, 0.05 to 10 s. Default: 0.5 |
| `preset` | Not together with `subs_m` or `seats_m` |

### A plan made by hand

`simulate --plan` also takes a list with one object per sub. What is missing is neutral:

```json
[{"delay_ms": 4.5, "trim_db": -2}, {"polarity": "inverted"}]
```

`audit` needs an object with `subwoofers`, and `delay_ms`, `polarity` and `trim_db` for every sub. A sub may also have:

| Field | Value |
|---|---|
| `name` | As in the input |
| `enclosure` | `ported`, `sealed` or `unspecified`. `sealed` stops the warning about a missing high-pass |
| `port_tuning_hz` | 10 to 80 Hz, for a ported sub |
| `subsonic_hpf` | `{"type": "ButterworthHighpass", "freq_hz": 21, "order": 4}` |
| `peq` | A list of `{"freq_hz", "gain_db", "q"}` for this sub alone |

## JSON output

`optimize` prints `{"ok": true, "plan": {...}}` and `simulate` prints
`{"ok": true, "aligned": true, "simulation": {...}}`. `audit` prints its report without a wrapper.

### Plan

| Field | Content |
|---|---|
| `applied` | Always `false` |
| `sample_rate_hz` | Sample rate the filters are calculated for, 48000 from the command line |
| `source` | `kind` (`synthetic` or `measurement`), `room` (`null` for measurements), `seat_names`, `points` |
| `subwoofers` | The alignment, per sub: `name`, `delay_ms`, `polarity`, `trim_db`, `enclosure`, `port_tuning_hz`, `subsonic_hpf`, `peq` |
| `shared_peq` | The cuts for all subs: `type`, `freq_hz`, `gain_db`, `q` |
| `subsonic_filters` | The high-passes again, as a list: `subwoofer` (counted from 1), `type`, `freq_hz`, `order` |
| `before`, `after` | All [metrics](#metrics), unaligned and with the plan |
| `improvement` | `seat_std_db_reduction`, `flatness_std_db_reduction`, `spread_db_reduction`, `seat_std_pct`, `headroom_delta_db`. A negative reduction means it got worse |
| `camilladsp` | The [preview](#camilladsp-preview) |
| `notes`, `safety_rule` | Read the notes: they say what got worse and what is still to be done |
| `safety` | The [audit report](#audit-report) of this plan |

### Simulation

All [metrics](#metrics), `sub_names`, `freqs_hz`, `mean_db` (the mean level of the seats), `seats` (each with `name` and
`level_db`, one value per frequency) and `notes`.

### Audit report

| Field | Content |
|---|---|
| `ok`, `safe` | `true` only if there is no violation |
| `violations` | What breaks a limit or could not be checked, at most 100 |
| `warnings` | What is allowed but needs attention, at most 100 |
| `checked_subwoofers`, `checked_peq_bands` | How much was checked |

### CamillaDSP preview

`camilladsp` has `applied`, `filters` and `pipeline`. Here for a plan with two ported subs and no shared cuts:

```json
{
  "applied": false,
  "filters": {
    "multisub_1_subsonic": {"type": "BiquadCombo",
      "parameters": {"type": "ButterworthHighpass", "freq": 21.0, "order": 4}},
    "multisub_1_trim": {"type": "Gain", "parameters": {"gain": -5.0, "inverted": false, "scale": "dB"}},
    "multisub_2_subsonic": {"type": "BiquadCombo",
      "parameters": {"type": "ButterworthHighpass", "freq": 21.0, "order": 4}},
    "multisub_2_trim": {"type": "Gain", "parameters": {"gain": 0.0, "inverted": true, "scale": "dB"}},
    "multisub_2_delay": {"type": "Delay", "parameters": {"delay": 12.95, "unit": "ms", "subsample": true}}
  },
  "pipeline": [
    {"type": "Filter", "channels": [0], "names": ["multisub_1_subsonic", "multisub_1_trim"]},
    {"type": "Filter", "channels": [1], "names": ["multisub_2_subsonic", "multisub_2_trim", "multisub_2_delay"]}
  ]
}
```

- The order for each sub is subsonic high-pass, own EQ (`multisub_1_peq_1`), trim with polarity, delay, then the shared
  cuts (`multisub_shared_peq_1`).
- A sub without a delay has no delay filter, and one not declared as ported has no subsonic filter.
- It is a fragment, not a complete configuration: no devices, mixer, crossover or limiter.

## From a plan to your system

**A calculated room is a dry run, not a measurement.** The presets assume an empty rectangular room with rigid walls
and identical subs that are flat down to 20 Hz. Use them to learn the tool or to compare placements. Do not copy their
delays and trims to a real system: doors, furniture, walls that give way and the subs themselves change the phase.

1. **Measure every sub alone at every seat**, with one timing reference and without changing any level in between. With
   three subs and four seats that is twelve measurements. Keep the level moderate.
2. **Optimize** with the port tuning of every ported sub. Start without `--max-peq`.
3. **Read the notes and compare `before` with `after`.** If the gain is small or `summation_loss_db` stays below -6 dB,
   moving a sub helps more than settings.
4. **Audit** the plan with `--ported-tuning-hz`, and again after every change by hand.
5. **Map the channels.** Channels 0, 1 and so on in the preview are the subs in the order of the input, **not** the
   outputs of your DAC. On a stereo system, channels 0 and 1 are often the main speakers. Without mapping, their signal
   would be delayed, inverted and high-passed. Check which output drives which sub at a low level first.
6. **Keep the protection limiter as the last filter** of every output, and keep the crossover.
7. **Align the subs with the main speakers as a group.** The delays are relative to each other. Add the same extra
   delay to all subs, or delay the main speakers.
8. **Measure again** at all seats with all subs playing, starting at a low volume. Compare with `simulate`: a large
   difference points to a wrong channel, a swapped polarity or a lost timing reference.

This tool does not store or apply a plan. The speaker layouts and limits of this project are in
[audio configuration](audio-configuration.md).

## From Python

```python
from garage_audio import multisub_optimizer as multisub

responses = multisub.generate_synthetic_room_responses(preset='garage_dual_corners')
plan = multisub.optimize_multisub(responses, max_peq=2, ported_tuning_hz=[30, None])
result = multisub.simulate_multisub_response(responses, plan)
report = multisub.audit_multisub_plan(plan, ported_tuning_hz=[30, None])
```

`ported_tuning_hz` may also be one number or a dict by sub name. `optimize_multisub` takes a `sample_rate_hz` from 8000
to 384000. Refusals are `MultisubError`, a `ValueError` with a `code`. `audit_multisub_plan` never raises: what it
cannot read is a violation.

## Limitations

- **It only knows the seats you give it.** Between and beyond them the bass may be worse.
- It cannot fill a null that all subs share at a seat. Move a sub or the seat.
- It works on level, not on decay: a cut makes a mode quieter, but the room rings as long as before.
- It knows nothing about the output limits of the subs. A plan that is safe by the audit can still be played too loud.
- The main speakers and the crossover are not part of the calculation.
