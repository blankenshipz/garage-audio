# Multi-sub optimizer: delay, polarity and trim per sub

This engine takes the size of a rectangular garage, the places of 2 to 4 subwoofers and 1 to 6 seats. It finds the delay, polarity and cut-only
trim of each sub that make the bass most alike between the seats and smoothest over the band. Then it writes a CamillaDSP configuration that
the [DSP linter](dsp-linter.md) has checked. The code is `garage_audio/multi_sub_optimizer_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. **It is a calculation for an ideal room, not a measurement.**

The name is close to that of the [multisub optimizer engine](multisub-optimizer-engine.md) (`multisub_optimizer_engine`). That one is a separate
tool with RT60 damping, up to 16 seats and a uniformity score. This one minimizes two standard deviations and has other safety inputs.

## Why more subs beat more EQ

Below about 100 Hz a garage has a few strong resonances, the [room modes](guides/room-modes-and-standing-waves-guide.md). Each has loud and quiet
places, so the workbench booms where the barstool hears nothing.

EQ on a single sub moves every seat by the same dB. It can flatten one seat, or the average, but the difference **between** the seats stays exactly the
same. A second sub drives the same modes from another place, with another sign and phase. Now the sum differs per seat, and delay, polarity and
trim decide how. That is the only thing here that can lower the variance between seats.

In the model of the presets, over their bass band and as the mean standard deviation between seats:

| Preset | Best single sub, with any EQ | All subs, no settings | All subs, optimized |
| --- | ---: | ---: | ---: |
| `dual_opposing_midwall_two_seat` | 1.99 dB | 2.93 dB | 0.88 dB |
| `dual_diagonal_corner_three_seat` | 5.89 dB | 6.52 dB | 3.86 dB |
| `quad_welti_four_corner_workshop` | 5.16 dB | 4.97 dB | 2.95 dB |
| `asymmetric_front_rear_ported_subs` | 4.50 dB | 4.82 dB | 3.56 dB |

Note the middle columns: a second sub without settings can be *worse* than the better one alone.

## How the usual layouts work

- **Opposing mid-walls.** The first width mode has opposite signs at the two side walls, so two equal subs cancel it. Both also stand
  at half the length, where the first length mode is silent. Two subs then leave mostly the even modes.
- **Four corners (Welti).** Each odd mode, along the length or the width, gets two pushes and two pulls. Four equal subs cancel them all, and
  the even modes get the full drive of all four.
- **Diagonal corners.** Two subs cancel the first length and the first width mode, but drive the mode that is odd in both directions twice as hard.
- **Uneven places.** Nothing cancels by itself. Here delay and trim have the most work to do.

The cancellation is only as good as the symmetry. A door, a car or a sub half a metre off spoils it, and in this model so do unequal
distances to a seat. See [multi-sub arrays and bass uniformity](guides/multi-sub-array-and-bass-uniformity-guide.md) for placement.

## Run it

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_sub_optimizer_engine --preset dual_opposing_midwall_two_seat
```

```text
dual_opposing_midwall_two_seat: 2 subs, 2 seats, 25 to 80 Hz
  Sub                  delay ms polarity  trim dB
  left_midwall              0.0       +1     0.00
  right_midwall             9.5       +1    -2.00
  Shared cut  34 Hz  Q 8  -6.0 dB
  Shared cut  54 Hz  Q 8  -3.2 dB
  Between seats, std   2.93 -> 0.88 dB (+2.04 dB better)
  Over the band, std   4.75 -> 3.17 dB, 2.54 dB with the shared cuts
  Objective            7.68 -> 4.06 dB
  Mean level           -0.50 dB, -1.74 dB with the shared cuts
  MULTI_SUB_VARIANCE_IMPROVED: yes
  POLARITY_INVERSION_BENEFICIAL: no
  ASYMMETRIC_DELAY_APPLIED: yes
  PER_SUB_CUT_TRIM_APPLIED: yes
  ALL_DELAYS_NON_NEGATIVE_VERIFIED: yes
  CUT_ONLY_NO_NULL_BOOST_VERIFIED: yes
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied. Measure the result at every seat.
```

Unsafe requests are refused, with exit status 2 and no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.multi_sub_optimizer_engine --preset unsafe_negative_sub_delay
```

```text
error: allow_negative_delay: refused, a delay is never negative; the subs are shifted together instead
```

The presets:

<!-- exit 0 -->
```sh
python3 -m garage_audio.multi_sub_optimizer_engine --list-presets
```

```text
dual_opposing_midwall_two_seat     Two sealed subs at the middle of opposite side walls, two seats
dual_diagonal_corner_three_seat    Two sealed subs in diagonal corners, three seats
quad_welti_four_corner_workshop    Four sealed subs in the corners after Welti, four seats
asymmetric_front_rear_ported_subs  Two ported subs, front corner and rear wall, port at 28 Hz, three seats
unsafe_negative_sub_delay          REFUSED: asks for allow_negative_delay
unsafe_positive_sub_boost          REFUSED: asks for allow_positive_sub_boost
```

`--json` prints the whole report with the curves of every seat. `--emit-yaml` prints only the configuration. `--input PATH` reads your own room:

```json
{
  "name": "my_garage",
  "length_m": 6.4, "width_m": 5.0, "height_m": 2.7,
  "subwoofers": [["left", 3.2, 0.3, 0.3], ["right", 3.2, 4.7, 0.3]],
  "seats": [{"name": "workbench", "x_m": 5.6, "y_m": 2.0, "z_m": 1.4}, ["barstool", 2.2, 3.6, 1.1]],
  "crossover_hz": 80, "limiter_db": -1.0,
  "enclosure_type": "ported", "fb_hz": 28
}
```

Optional: `temperature_c` (20), `modal_damping_ratio` (0.055), `sub_hpf_hz` and `grid_step_hz` (1 or 2).

## The model

For sub `s` and seat `r`, over all 124 modes of orders 0 to 4 in each direction except (0, 0, 0):

```text
c        = 331.3 * sqrt(1 + temperature_c / 273.15)
f_n      = c / 2 * sqrt((nx / L)^2 + (ny / W)^2 + (nz / H)^2)
H_sr(f)  = exp(-j 2 pi f d_sr / c) * sum_n shape_n(s) * shape_n(r) / (f_n^2 - f^2 + j 2 zeta f_n f)
P_r(f)   = sum_s H_sr(f) * polarity_s * 10^(trim_s / 20) * exp(-j 2 pi f delay_s)
```

The grid runs from 20 Hz to the crossover. Levels are relative, not dB SPL.

What it leaves out: openings, furniture, walls that give, the response of the subs, the main speakers, and both filters that the configuration
adds to all subs alike. The phase for the direct distance comes on top of the modal sum, which is a simplification: a full modal sum already
holds the travel time. So take the settings as a starting point, then measure.

## The optimizer

Over the band from 25 Hz, or the high-pass if that is higher, to the crossover, it minimizes `mean_seat_std_db + avg_band_std_db`:

- `mean_seat_std_db`: the standard deviation between the seats at each frequency, averaged over the band. The report calls it "seat variance".
- `avg_band_std_db`: the standard deviation of each seat over the band, averaged over the seats.

It is a coordinate search. It starts from the polarity patterns, with no delays and with aligned arrivals, and changes one sub at a time: steps
of 2 ms and 1 dB, then 0.5 ms and 0.25 dB, then 0.1 ms. The first sub is the reference. At the end all delays are shifted so that the smallest is
0 ms. There is nothing random, so the same request gives the same result. It is a local search, so a better setting can exist.

Because it minimizes the sum, one of the two terms can get worse in some rooms while the other gains more. Read both. Also read
`mean_level_change_db`: evenness often costs level, and a sub at -9 dB does little work.

Last, it looks for peaks that are left in the average of the seats and that every seat has. Those get up to three shared cuts of at most 6 dB. They smooth
the band, never change the variance between seats, and leave dips alone.

## Flags

| Flag | True if |
| --- | --- |
| `MULTI_SUB_VARIANCE_IMPROVED` | the seat variance fell by 0.5 dB or more |
| `POLARITY_INVERSION_BENEFICIAL` | a sub is inverted |
| `ASYMMETRIC_DELAY_APPLIED` | a sub has a delay above 0 ms |
| `PER_SUB_CUT_TRIM_APPLIED` | a sub has a trim below 0 dB |
| `ALL_DELAYS_NON_NEGATIVE_VERIFIED` | every delay is from 0 to 20 ms |
| `CUT_ONLY_NO_NULL_BOOST_VERIFIED` | no trim and no shared cut is above 0 dB |

## Safety bounds

No option relaxes these. Outside them the result is an error and exit status 2:

- 2 to 4 subs and 1 to 6 seats, each at least 0.05 m from every wall, floor and ceiling
- `allow_negative_delay`, `allow_positive_sub_boost` and `allow_boost_nulls`: refused if true
- limiter from -12.0 to -0.1 dBFS
- crossover from 40 to 200 Hz, and at least 10 Hz above the high-pass
- a ported sub needs `fb_hz`, and a high-pass of at least `max(18, 0.75 * fb_hz)` Hz, which is also the default. Sealed subs default to 20 Hz
- length 2.5 to 25 m, width 2.5 to 20 m, height 2 to 8 m, -10 to 45 °C, damping ratio 0.02 to 0.15

A null is a cancellation. A boost there raises both sides of it, so the hole stays while the cone and the amplifier work harder.

## The configuration

Each sub is one output: subsonic high-pass, low-pass at the crossover, shared cuts, trim with polarity, delay, and the limiter last. The mixer sums
left and right at -6 dB each. The emitted text is read back and must pass the linter with 0 violations and 0 warnings, or nothing is returned.

Replace the two placeholder device names, and add the main speakers with their own crossover and limiter. If your interface or receiver already
has a low-pass for the subs, use only one of the two. Read [safety invariants](guides/safety-invariants.md) first, start with the amplifiers turned down,
and [measure at every seat](guides/measure-improve-verify.md) before and after.

## From Python

```python
from garage_audio.multi_sub_optimizer_engine import optimize

report = optimize('quad_welti_four_corner_workshop')    # or a dict like the JSON above
print(report['subwoofers'], report['metrics'], report['flags'])
```

## Related pages

- [Multi-mic spatial averaging](multi-mic-spatial-averaging-engine.md): check the result with real measurements
- [Placement advisor](placement-advisor.md): where to put the subs in the first place
- [Bass trap advisor](bass-trap-advisor.md): lower the modes themselves
- [Subwoofer excursion protection](subwoofer-excursion-protection-engine.md): why a ported sub needs its high-pass
