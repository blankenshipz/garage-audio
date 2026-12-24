# Crossover advisor

The crossover advisor answers three questions: where to cross over between drivers, which polarity sums best, and how
much delay a subwoofer needs. It also checks any crossover plan against the safety limits.

The code is in `garage_audio/crossover_advisor.py`. It is a Python API that uses only the standard library. The ops MCP
server offers it to agents as `crossover_plan_generate` and `crossover_plan_audit`
([details](guides/mcp.md#target-curves-crossover-plans-and-room-acoustics)). There is no command.

What it does not do:

- **It changes nothing.** It reads no files, opens no device and plays nothing. Every filter it returns is a preview.
- **It does not replace a measurement.** It assumes ideal drivers: flat, level-matched and equally far away. Real
  drivers add their own phase and roll-off. Check the result at the listening position.
- **It is not the enforcement.** The device worker checks its own limits when a configuration is applied.

## Quick start

```python
from garage_audio.crossover_advisor import advise_crossover, audit_crossover_plan

plan = advise_crossover('biamp-2way-sub', main_driver='garage-pa-10',
                        tweeter_driver='compression-driver-1in', sub_driver='ported-sub-15')
print(plan['crossovers'])          # {'main_sub_hz': 80.0, 'tweeter_hz': 1730.0}
print(plan['trims_db'])            # {'main': 0.0, 'tweeter': -12.0, 'sub': 0.0}
for line in plan['warnings'] + plan['notes']:
    print(line)

assert audit_crossover_plan(plan)['safe']
```

Invalid input raises `ValueError`. The result can always be written as JSON.

## Topologies

| Topology | Bands | Crossovers |
|---|---|---|
| `2.0` | main | none; the passive speaker does the splitting |
| `2.1` | main, sub (mono) | `main_sub_hz` |
| `2.2` | main, sub (left and right, same filters) | `main_sub_hz` |
| `biamp-2way` | main (the woofer), tweeter | `tweeter_hz` |
| `biamp-2way-sub` | main (the woofer), tweeter, sub (mono) | `main_sub_hz`, `tweeter_hz` |

An argument for a driver that the topology does not have is an error.

## Driver archetypes

These are generic values, not products. Use the data sheet of your driver when you have it.

| Preset | Kind | Resonance (Hz) | Sensitivity (dB, 1 W/1 m) | Usable range (Hz) | Enclosure and port tuning |
|---|---|---|---|---|---|
| `bookshelf-6.5` | woofer | 45 | 86 | 50 to 3000 | - |
| `garage-pa-10` | woofer | 55 | 95 | 60 to 2500 | - |
| `dome-tweeter-1in` | tweeter | 900 | 90 | 1800 to 20000 | - |
| `compression-driver-1in` | tweeter | 500 | 107 | 1200 to 18000 | - |
| `sealed-sub-12` | sub | 28 | 87 | 28 to 150 | sealed |
| `ported-sub-15` | sub | 32 | 95 | 35 to 120 | ported, 35 Hz |

A driver argument is a preset name, a dict of specs, or `None` for the default (`bookshelf-6.5`, `dome-tweeter-1in`,
`sealed-sub-12`).

```python
from garage_audio.crossover_advisor import advise_crossover

plan = advise_crossover(
    'biamp-2way-sub',
    tweeter_driver={'name': 'my dome', 'fs_hz': 800, 'sensitivity_db': 91, 'f_low_hz': 1600, 'f_high_hz': 20000},
    sub_driver={'sensitivity_db': 90, 'f_low_hz': 25, 'f_high_hz': 140, 'enclosure': 'ported', 'port_tuning_hz': 28},
    requested_tweeter_hz=1200)
print(plan['safety_enforced'])     # raised from 1200 Hz to 1600 Hz
```

- A missing value comes from the default archetype, and a warning says so.
- A missing `fs_hz` is never guessed.
- An unknown key is an error, so that a misspelled `fs_hz` cannot silently lower the protection.
- A custom sub must state its `enclosure`, and a ported one its `port_tuning_hz`.

## Tweeter protection

Bass destroys a tweeter. In both bi-amp topologies the tweeter high-pass is at least

> the higher of **800 Hz** and **twice the tweeter's resonance** (`fs_hz`).

- A lower `requested_tweeter_hz` is raised to this floor. `safety_enforced` and `warnings` record the change.
- If `fs_hz` is not known, the floor is the higher of 800 Hz and `f_low_hz`, the start of the tweeter's usable range,
  with a warning. If `f_low_hz` is missing too, the 1800 Hz of the default archetype counts. The
  [audit](#checking-a-plan) is less strict here.
- The default slope is LR4, 24 dB/octave. LR2 and BW2, 12 dB/octave, are the least allowed and give a warning.
- A corner above 8000 Hz is refused, and so are drivers whose usable ranges do not meet.

Without a request, the corner is the geometric middle of the range that both drivers can play.

A ported sub gets a subsonic high-pass at 0.7 times its port tuning (BW4). Below the tuning the air no longer loads the
cone, and it moves too far. A sealed sub gets none, because the air in the box limits the cone.

## Slopes and polarity

At the crossover both drivers play the same tone. Their filters shift its phase, so polarity decides whether they add up
or cancel.

| Slope | Phase between the filters at the corner | Normal polarity | Inverted polarity |
|---|---|---|---|
| LR2 | 180° | deep null | **flat** |
| LR4 | 0° (360°) | **flat** | deep null |
| LR8 | 0° (720°) | **flat** | deep null |
| BW2 | 180° | deep null | **+3 dB bump** |
| BW4 | 0° (360°) | **+3 dB bump** | deep null |

Bold is the recommended polarity. BW2 behaves like LR2: its bump of 3 dB appears with inverted polarity, not with normal.

`plan['junctions']` holds one entry per crossover, `main_tweeter` and `main_sub`. The inverted band is the tweeter or the
sub, never the main.

| Key | Meaning |
|---|---|
| `recommended_polarity` | `normal` or `inverted`: the one with the smaller departure from flat |
| `summed_ripple_db` | highest minus lowest level of the sum, from one octave below the crossover to one above |
| `max_phase_dip_db` | how far the sum falls below the level of a band alone, as a positive number |
| `normal`, `inverted` | the same values for each polarity, with `max_peak_db` and `sum_at_crossover_db` |

The subsonic filter of a ported sub also shifts the phase near the main/sub crossover. The sum includes it, so a small
ripple is normal there. A perfect null is reported as -80 dB.

`plan['response']` has the level of every band and of the sum at 200 frequencies from 20 Hz to 20 kHz.

## Trims only cut

The least sensitive driver stays at 0 dB and the others come down to it. No gain is ever positive. The trims assume the
same amplifier gain on every band; correct them with a measurement.

## Subwoofer delay

```python
from garage_audio.crossover_advisor import advise_subwoofer_alignment

result = advise_subwoofer_alignment(3.0, 2.0, 80, measured_phase_diff_deg=30)
print(result['delay_source'], result['delay_ms'])                  # sub 2.9155
print(result['fine_delay_source'], result['fine_delay_trim_ms'])   # sub 1.0417
print(result['recommended_polarity'], result['total_delay_ms'])
```

1. The closer source gets a delay, so that both sounds arrive together. A delay is never negative.
2. `measured_phase_diff_deg` is optional. It is the phase of the sub relative to the main at the crossover **after flight
   time is taken out**; a positive value means that the sub leads. If your measurement still contains the flight time,
   set the delay of step 1 first and measure again.
3. Polarity brings that phase error to 90 degrees or less. The source that still leads gets the fine delay. This can be
   the farther source; then both have a delay, and `total_delay_ms` lists them.

The result also has the flight times, the wavelength, the phase error and the summation loss before and after.

The recommended polarity comes on top of the one the crossover needs. If the crossover plan already inverts the sub, two
inversions cancel out, unless you measured the phase with that plan active.

Distances are up to 100 m, the crossover is from 20 to 500 Hz, and the speed of sound from 300 to 400 m/s.

## CamillaDSP preview

`camilladsp_filters` holds named filters, and `bands` lists their order for each band:

```json
{
  "camilladsp_filters": {
    "tweeter_highpass": {
      "type": "BiquadCombo",
      "parameters": {"type": "LinkwitzRileyHighpass", "freq": 2320.0, "order": 4}
    },
    "tweeter_trim": {
      "type": "Gain",
      "parameters": {"gain": -4.0, "inverted": false, "mute": false}
    }
  },
  "bands": {"tweeter": ["tweeter_highpass", "tweeter_trim"]}
}
```

The alignment result has `Delay` filters and, for inverted polarity, a `Gain` filter named `sub_polarity`. This is not a
complete configuration: it has no mixer, devices or limiter. Every output still needs the protection limiter as its last
filter.

`safety_checks` repeats the limits that belong to the plan: the tweeter floor and corner, cut-only trims, the limiter,
the ceilings of -12 dBFS for a measurement and -20 dBFS for speaker identification, and 240 minutes of play.

## Checking a plan

`audit_crossover_plan(plan)` takes a plan from the advisor or a hand-made one and returns `safe`, `violations` and
`warnings`. It never raises: what it cannot read is a violation.

```python
from garage_audio.crossover_advisor import advise_crossover, audit_crossover_plan

plan = advise_crossover('biamp-2way')
plan['camilladsp_filters']['tweeter_highpass']['parameters']['freq'] = 500
result = audit_crossover_plan(plan)
print(result['safe'])              # False
print(result['violations'])
```

It reports a violation for:

- an unknown topology or slope;
- a crossover that is missing, not a number, or not between 0 and half the sample rate;
- a tweeter corner below 800 Hz or twice `fs_hz`, taken from `drivers.tweeter.fs_hz` or `tweeter_fs_hz` (the higher one
  if both are given);
- a bi-amp plan whose tweeter band has no high-pass filter of at least 12 dB/octave. The corner alone is not enough;
- a ported sub (`drivers.sub.enclosure` is `ported`) without a [sufficient subsonic high-pass](#ported-subs);
- a filter of a type that is [not on the list](#filter-types), or with a `q` that is not allowed there;
- a positive gain anywhere, also in nested filters, or a gain that is not in dB;
- a negative or unreadable delay;
- a band that lists a filter that does not exist;
- `safety_checks` that weaken a limit.

It warns when:

- the tweeter resonance is not known;
- the port tuning of a ported sub is not known;
- the plan has no `safety_checks`.

A warning alone leaves `safe` true.

### Unknown tweeter resonance

Without `fs_hz`, the audit checks the tweeter corner against **800 Hz only**. Unlike the advisor, it does not use
`f_low_hz`. If you lower the corner of an advisor plan by hand, for example from 1600 to 900 Hz for a tweeter that starts
at 1600 Hz, the audit still calls it safe, with a warning. State `fs_hz` to have the real limit checked.

### Filter types

The audit accepts only filters that it can show to be cut-only. Any other type in a `camilladsp_filters` section is a
violation, also one that only cuts, such as a shelf with a negative gain.

| `type` | Allowed `parameters.type` | Conditions |
|---|---|---|
| `Gain` | - | A gain of 0 dB or less, in dB |
| `Delay` | - | A delay of 0 or more |
| `Biquad` | `Highpass`, `Lowpass` | `q` is required, above 0 and at most 1.5: a higher Q boosts at the corner |
| `Biquad` | `HighpassFO`, `LowpassFO` | - |
| `Biquad` | `Peaking` | A gain is required, 0 dB or less. `q` or `bandwidth`, if given, must be above 0 |
| `BiquadCombo` | `LinkwitzRileyHighpass`, `LinkwitzRileyLowpass`, `ButterworthHighpass`, `ButterworthLowpass` | - |

### Ported subs

At least one high-pass in `bands.sub` must have an order of 2 or more **and** a corner of at least 0.95 x 0.7 x
`port_tuning_hz`: 23.3 Hz for a port tuned to 35 Hz. Otherwise the plan is not safe.

If `port_tuning_hz` is not known, the high-pass is still required, but its corner is only checked against the minimum for
the lowest accepted tuning of 10 Hz, 6.65 Hz. A warning says so. That does not show that the sub is protected: state
the tuning.

A plan that does not say that its sub is ported gets neither this check nor a warning.
