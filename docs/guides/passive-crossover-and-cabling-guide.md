# Speaker cabling and passive crossover guide

How to choose the wire between amplifier and speaker in a garage, and how to work out the parts of a passive two-way crossover for a speaker
that you build or repair. A small script judges the cable and lists the parts before you buy anything.

> **The one rule: amplifier off and unplugged before you touch a speaker wire or a crossover part.** A short circuit at a binding post can
> destroy the amplifier, and a high-power amplifier puts out enough voltage to hurt you.

> **Status:** every figure on this page is calculated. **No cable, crossover or speaker was measured for it.** The presets are examples, and
> a `PASS` says nothing about your garage until you enter your own values.

| You want to | Go to |
|---|---|
| Work safely, in a wall or outdoors too | [Safety first](#safety-first) |
| Pick a wire gauge | [Choose the wire gauge](#choose-the-wire-gauge) |
| Know why cheap CCA cable is a poor deal | [Copper or CCA](#copper-or-cca) |
| Calculate a two-way crossover | [Passive two-way crossover](#passive-two-way-crossover) |
| Decide between passive and active | [When to go active instead](#when-to-go-active-instead) |
| Check your plan | [Run the planner](#run-the-planner) |
| Find out what went wrong | [Troubleshooting](#troubleshooting) |

Files: [`plan_speaker_wiring.py`](../../examples/cabling-crossover/plan_speaker_wiring.py), standard library only, and [its
tests](../../examples/cabling-crossover/test_speaker_wiring.py). The script plays nothing, uses no network, writes nothing and applies
nothing. These modules make the judgements:

| Module | Functions the script calls | Judges |
|---|---|---|
| [`garage_audio.cabling_advisor`](../cabling-advisor.md) | `evaluate_speaker_run`, `audit_cabling_plan` | Material, gauge and jacket of the speaker cable |
| [`garage_audio.passive_crossover_advisor`](../passive-crossover-advisor.md) | `design_passive_network`, `audit_passive_network` | Crossover frequency, tweeter level, part ratings and inductor loss |

Each module has one more function that the script does not use: `evaluate_interconnect_run` for line cables, and
`size_tweeter_protection_cap` for the capacitor of an [actively driven tweeter](#when-to-go-active-instead).

## Safety first

- **Switch everything off and unplug it**, then wait a few minutes. Leave the amplifier closed: its supply capacitors stay charged.
- **Speaker cable is not mains cable, and mains cable is not speaker cable.** Never use speaker wire for 120 or 240 V, and never use a
  connector that fits a mains outlet for a speaker.
- **In a wall or overhead in the garage, use CL2 or CL3 rated cable.** The advisor counts both as concealed and refers to NEC Articles 725
  and 640. It accepts CMR and plenum as well. Never put lamp cord or zip cord in a wall: its jacket can carry a fire.
- **Keep it away from mains wiring.** Never share a conduit or box with it. Leave at least 30 cm (1 ft) alongside, and cross at 90 degrees.
- **Outdoors and between buildings, use a conduit**, with cable rated for wet locations: water collects in a conduit. CL2 or CL3 alone does
  not mean wet-rated. Buried cable without a conduit needs a direct burial rating. Have buried utilities marked before you dig, and make a
  [drip loop](outdoor-patio-and-70v-guide.md#make-a-drip-loop) where the cable enters.
- **Relieve the strain at both ends.** A clamp or a tie on a fixed point takes the pull, not the terminal. The wire never holds a speaker:
  that is the job of a [safety cable](speaker-mounting-and-vibration-safety.md#safety-cable-checklist).
- **Keep it clear of the garage door**, its tracks, springs and opener, and of hot, sharp and moving things.
- **Plus to plus, minus to minus**, with no loose strands. Do not connect a minus terminal to ground or to that of another channel, unless
  the manual of the amplifier allows it.
- **Discharge crossover capacitors** before you work on them: a resistor of about 100 ohm, 5 W across the terminals for a few seconds, then
  check with a meter. No screwdriver.

**Your local code has the last word**, whatever the script prints. Leave mains wiring to an electrician.

> A 70 V or 100 V line is not an ordinary speaker cable. It can give a shock, and its losses are calculated differently. See
> [8 ohm or 70 V](outdoor-patio-and-70v-guide.md#8-ohm-or-70-v).

## Choose the wire gauge

A **smaller AWG number is a thicker wire**. The current flows there and back, so the resistance is that of twice the length. The advisor
calculates, as for a solid conductor at 20 °C:

```text
d_mm     = 0.127 * 92 ^ ((36 - AWG) / 39)
area     = pi * d^2 / 4
R_cable  = 2 * rho * length / area              length is one way; rho is 1.724e-8 ohm m for copper
loss     = 20 * log10((Z + R_cable) / Z)        in dB
damping  = Z_nominal / (Z_nominal / DF_amp + R_cable)
```

`DF_amp` is the damping factor of the amplifier. It is quoted for a stated load; the advisor applies it to the nominal impedance you give.

### The limits

| Result for the gauge | When |
|---|---|
| Fine | Loss at most 0.5 dB **and** `R_cable` at most 5 % of the impedance |
| `WARN` | Over one of the two |
| `FAIL`, action required | Loss over 1 dB |

The 5 % are the stricter limit: they correspond to 0.42 dB. The advisor has **no limit for the damping factor**; it only reports it.

### Copper, by distance

Length is one way, **along the path of the cable**: up the wall, across the ceiling and down again, not through the air. The damping factor
is for an amplifier with 200. No minimum impedance was given here, so 8 and 4 ohm themselves decide:

| Run | AWG | `R_cable` | Loss, 8 ohm | Loss, 4 ohm | Damping, 8 ohm | Damping, 4 ohm |
|---|---|---|---|---|---|---|
| 6 m (20 ft), one-car | 16 | 0.158 ohm | 0.17 dB | 0.34 dB | 40.4 | 22.5 |
| 6 m (20 ft), one-car | 14 | 0.099 ohm | 0.11 dB | 0.21 dB | 57.4 | 33.5 |
| 6 m (20 ft), one-car | 12 | 0.063 ohm | 0.07 dB | 0.13 dB | 78.0 | 48.5 |
| 6 m (20 ft), one-car | 10 | 0.039 ohm | 0.04 dB | 0.08 dB | 100.9 | 67.4 |
| 10 m (33 ft), one-car, long way | 16 | 0.263 ohm | 0.28 dB | 0.55 dB (w) | 26.4 | 14.1 |
| 10 m (33 ft), one-car, long way | 14 | 0.166 ohm | 0.18 dB | 0.35 dB | 38.9 | 21.5 |
| 10 m (33 ft), one-car, long way | 12 | 0.104 ohm | 0.11 dB | 0.22 dB | 55.5 | 32.2 |
| 10 m (33 ft), one-car, long way | 10 | 0.066 ohm | 0.07 dB | 0.14 dB | 75.8 | 46.8 |
| 20 m (66 ft), two-car | 16 | 0.527 ohm | 0.55 dB (w) | 1.07 dB (F) | 14.1 | 7.3 |
| 20 m (66 ft), two-car | 14 | 0.331 ohm | 0.35 dB | 0.69 dB (w) | 21.5 | 11.4 |
| 20 m (66 ft), two-car | 12 | 0.208 ohm | 0.22 dB | 0.44 dB (w) | 32.2 | 17.5 |
| 20 m (66 ft), two-car | 10 | 0.131 ohm | 0.14 dB | 0.28 dB | 46.8 | 26.5 |
| 30 m (98 ft), detached bay | 16 | 0.790 ohm | 0.82 dB (w) | 1.57 dB (F) | 9.6 | 4.9 |
| 30 m (98 ft), detached bay | 14 | 0.497 ohm | 0.52 dB (w) | 1.02 dB (F) | 14.9 | 7.7 |
| 30 m (98 ft), detached bay | 12 | 0.313 ohm | 0.33 dB | 0.65 dB (w) | 22.7 | 12.0 |
| 30 m (98 ft), detached bay | 10 | 0.197 ohm | 0.21 dB | 0.42 dB | 33.8 | 18.5 |

(w) is a `WARN`, (F) a `FAIL`. What this means in practice:

- **One-car garage, up to about 10 m:** 14 AWG suits 8 and 4 ohm. 16 AWG is enough for 8 ohm.
- **Two-car garage, up to about 20 m:** 14 AWG for 8 ohm, 10 AWG for 4 ohm.
- **Detached bay, about 30 m:** 12 AWG for 8 ohm. 10 AWG just holds for 4 ohm, but only if the speaker never goes below that. Better: put
  the amplifier in the bay and send it a balanced line signal.
- **Doubling the length doubles the resistance.** Three AWG numbers less halve it again.

The table is calculated with the real function. Run this from the root of the checkout for other lengths:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.cabling_advisor import evaluate_speaker_run

for awg in (16, 14, 12, 10):
    for ohm in (8, 4):
        run = evaluate_speaker_run({'awg': awg, 'length_m': 20, 'nominal_impedance_ohm': ohm})
        print(awg, ohm, f"{run['round_trip_resistance_ohm']:.3f} ohm", f"{run['loss_db_nominal']:.2f} dB",
              f"damping {run['damping_factor_speaker']:.1f}", run['status'])
PY
```

```text
16 8 0.527 ohm 0.55 dB damping 14.1 warn
16 4 0.527 ohm 1.07 dB damping 7.3 fail
14 8 0.331 ohm 0.35 dB damping 21.5 pass
14 4 0.331 ohm 0.69 dB damping 11.4 warn
12 8 0.208 ohm 0.22 dB damping 32.2 pass
12 4 0.208 ohm 0.44 dB damping 17.5 warn
10 8 0.131 ohm 0.14 dB damping 46.8 pass
10 4 0.131 ohm 0.28 dB damping 26.5 pass
```

### Minimum impedance, not only nominal

"8 ohm" is a label. The real impedance changes with frequency, and many 8 ohm speakers fall below 6 ohm somewhere. The cable loses most
there, so **the minimum decides if you give it**. Take it from the data sheet or an impedance plot.

The longest run of copper within the limits, one way:

| AWG | Minimum 8 ohm | 6 ohm | 4 ohm | 3.2 ohm |
|---|---|---|---|---|
| 16 | 15.1 m | 11.3 m | 7.5 m | 6.0 m |
| 14 | 24.1 m | 18.1 m | 12.0 m | 9.6 m |
| 12 | 38.3 m | 28.7 m | 19.1 m | 15.3 m |
| 10 | 61.0 m | 45.7 m | 30.5 m | 24.4 m |

A 4 ohm subwoofer that dips to 3.2 ohm may therefore have 15.3 m of 12 AWG, not 19.1 m. That is why the 20 m preset below is a `WARN`.

The minimum also decides whether the **amplifier** stands the load, and cable resistance does not count as protection. The planner does not
know your amplifier: check that with [amplifier matching](../amp-matching.md#minimum-impedance).

### What the loss does to the sound

- **Level:** 0.5 dB is hardly audible, 1 dB is a small step that you pay for with amplifier power.
- **Frequency response:** the loss is largest where the impedance is lowest, so the cable tilts the response a little. An EQ would only
  repair that for this one cable.
- **Damping:** below about 10 at the speaker, the amplifier controls the bass less well. Even a perfect amplifier cannot undo the
  resistance of the wire.
- **Heat:** the loss heats the cable. In the 300 W preset that is nearly 15 W, spread over 20 m.

### Copper or CCA

CCA is aluminum with a thin copper skin. It is sold as "speaker wire", often with the copper color in the title and "CCA" in small print.

- **It has 1.58 times the resistance of copper**, which is like copper about 2 AWG thinner. "14 AWG" CCA is worth about 16 AWG copper.
- **It costs headroom.** 10 m to an 8 ohm speaker with 16 AWG CCA has 0.416 ohm instead of 0.263 and loses 0.44 dB instead of 0.28. That is
  over the 5 % limit, which the same copper keeps.
- **It is always a `WARN`**, even if the gauge is thick enough.
- **It breaks and corrodes more easily** at clamps and in damp places, and it is harder to solder. The advisor does not judge that.

**Buy cable marked OFC or pure copper.** If you already have CCA in the wall, enter it as `--conductor cca` and see what is left.

### Connect it

1. Cut both conductors to the same length, and label both ends with channel and speaker.
2. Find the marked conductor (stripe, rib or print) and use it for plus **at both ends**.
3. Strip only as much as the terminal covers. Twist the strands, or use ferrules or insulated plugs. Do not tin wire for a screw clamp:
   solder creeps, and the connection gets loose.
4. Pull gently at every wire. Then measure at the amplifier end, **with the amplifier disconnected**: a value near 0 ohm is a short circuit,
   an open line is a broken connection. A passive 8 ohm speaker usually shows 5 to 7 ohm.
5. Go through the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) before you switch on.

If a gauge such as 13 or 17 AWG is recommended and nobody sells it, take the next **thicker** one.

## Passive two-way crossover

A passive crossover sits between amplifier and drivers. The low-pass keeps treble from the woofer. The high-pass keeps bass from the tweeter,
which would destroy it.

> **Know what you are doing it for.** A textbook crossover is a starting point for a design, or a check of a repair. It is no replacement for
> the crossover of a finished speaker: the maker tuned that to the drivers and the cabinet. When you repair one, copy the original values.

### Choose the topology

These are the three that the advisor designs:

| `--topology` | Name | Slope | Level of each leg at the crossover | Parts per leg |
|---|---|---|---|---|
| `bw1_6db` | Butterworth, 1st order | 6 dB per octave | -3 dB | 1 |
| `bw2_12db` | Butterworth, 2nd order | 12 dB per octave | -3 dB | 2 |
| `lr2_12db` (default) | Linkwitz-Riley, 2nd order | 12 dB per octave | -6 dB | 2 |

- **Take `lr2_12db`** if you have no reason for another. With the tweeter reversed, ideal legs add up to a flat response.
- **`bw2_12db`** with a reversed tweeter adds up to a bump of 3 dB at the crossover with ideal drivers.
- **`bw1_6db`** is cheap, but protects a tweeter only a little. An octave below the crossover, it still gets a fifth of the power. The
  drivers have to behave well far beyond the crossover.

### The formulas

`R` is the impedance of the driver of that leg, best measured at the crossover, and `f` is the crossover in Hz. L is in henry and C in farad;
the advisor prints mH and uF:

| Topology | L | C |
|---|---|---|
| `bw1_6db` | `R / (2 pi f)`, in series with the woofer | `1 / (2 pi f R)`, in series with the tweeter |
| `bw2_12db`, both legs | `sqrt(2) R / (2 pi f)` | `1 / (sqrt(2) 2 pi f R)` |
| `lr2_12db`, both legs | `R / (pi f)` | `1 / (4 pi f R)` |

In a second-order network, the woofer has L in series and C across it, and the tweeter has C in series and L across it:

```text
amp + ---[ L ]---+--------+--- woofer +
                 |        |
               [ C ]    [ Rz ]
                 |      [ Cz ]          Zobel network
                 |        |
amp - -----------+--------+--- woofer -

amp + ---[ C ]---+---[ R series ]---+--- tweeter -      reversed, on purpose
                 |                  |
               [ L ]         [ R parallel ]             L-pad
                 |                  |
amp - -----------+------------------+--- tweeter +
```

Exact values from the advisor, and in brackets the nearest E24 value, for equal impedances of woofer and tweeter:

| Crossover | `bw1_6db`, 8 ohm | `bw2_12db`, 8 ohm | `lr2_12db`, 8 ohm | `lr2_12db`, 4 ohm |
|---|---|---|---|---|
| 2000 Hz | 0.637 mH (0.62), 9.95 uF (10) | 0.900 mH (0.91), 7.03 uF (6.8) | 1.273 mH (1.3), 4.97 uF (5.1) | 0.637 mH (0.62), 9.95 uF (10) |
| 2500 Hz | 0.509 mH (0.51), 7.96 uF (8.2) | 0.720 mH (0.75), 5.63 uF (5.6) | 1.019 mH (1), 3.98 uF (3.9) | 0.509 mH (0.51), 7.96 uF (8.2) |
| 2800 Hz | 0.455 mH (0.47), 7.11 uF (6.8) | 0.643 mH (0.62), 5.02 uF (5.1) | 0.909 mH (0.91), 3.55 uF (3.6) | 0.455 mH (0.47), 7.11 uF (6.8) |
| 3500 Hz | 0.364 mH (0.36), 5.68 uF (5.6) | 0.514 mH (0.51), 4.02 uF (3.9) | 0.728 mH (0.75), 2.84 uF (2.7) | 0.364 mH (0.36), 5.68 uF (5.6) |

Half the impedance needs half the inductor and twice the capacitor. **A crossover for 8 ohm is wrong for a 4 ohm driver.** The E24 value
moves the corner by a few percent. Inductors are not sold in every E24 value: buy the next larger one and unwind it, with a meter for
inductance. Capacitors in parallel add up.

### Third order: formulas only

**The advisor designs first and second order only.** A third-order Butterworth filter, with 18 dB per octave, needs three parts per leg. The
general textbook formulas, with `w = 2 pi f`, in order from the amplifier to the driver:

| Leg | First, in series | Second, across | Third, in series |
|---|---|---|---|
| Woofer | `L = 3 R / (2 w)` | `C = 4 / (3 w R)` | `L = R / (2 w)` |
| Tweeter | `C = 2 / (3 w R)` | `L = 3 R / (4 w)` | `C = 2 / (w R)` |

Nothing in this project checks such a network, and `--topology` refuses anything but the three names above. If you need a steeper slope, a
DSP is usually the better way.

### The 800 Hz floor

**A crossover below 800 Hz is a `FAIL`, and no parts are printed for it.** No option turns that off. 800 Hz is a last limit and not a
recommendation: most dome tweeters need 2000 Hz or more. Use the lowest crossover that the data sheet allows **for your slope**. A usual
starting point is at least twice the resonance of the tweeter, and more with a gentle slope.

### Zobel network

The impedance of a woofer rises with frequency because of its voice coil. The low-pass then sees more than `R` and works worse than
calculated. A resistor and a capacitor in series with each other, across the woofer, level it:

```text
Rz = 1.25 * Re                     Re: DC resistance of the woofer in ohm
Cz = 1000 * Le / Rz^2              Le in mH, Cz in uF
```

With `Re` 6.2 ohm and `Le` 0.5 mH, that is 7.75 ohm and 8.325 uF. `--woofer-re` and `--woofer-le-mh` belong together. The rating of `Rz` is
for a full-level sine at the worst frequency; music needs less.

### L-pad

A tweeter is often louder than the woofer. Two resistors bring it down, and the filter still sees `R`:

```text
k          = 10 ^ (cut / 20)
R series   = R * (k - 1) / k
R parallel = R / (k - 1)
```

3 dB at 8 ohm give 2.336 and 19.392 ohm. With the E24 values of 2.4 and 20 ohm, the cut is 3.05 dB. That is close enough.

- **It only cuts.** The script takes `--lpad-db 3` and `--lpad-db -3` both as 3 dB less tweeter. If the tweeter is too quiet, no passive part
  helps.
- **It turns power into heat.** At 3 dB, half of the power on the tweeter leg goes into the resistors. The advisor asks for twice the
  calculated power as a rating. Mount them with some distance to wood, damping material and wires.
- **It goes between the filter and the tweeter**, never in front of the filter.

### Tweeter polarity

The two legs of a second-order crossover are 180 degrees apart. With equal polarity they cancel each other at the crossover, and there is a
deep dip. So **connect the tweeter in reverse**: its minus terminal to the plus side of the network.

Confirm it with a measurement on the axis: compare both polarities. The one with the **deeper** dip is the wrong one, and a deep, symmetrical
dip in that position shows that the drivers are well aligned. Real drivers are not in one plane, so the measurement counts and not the rule.
With first order the legs are 90 degrees apart, and you have to try it.

This is on purpose inside the cabinet. **The speaker terminals still go plus to plus.**

### Choose the parts

**Capacitors.** The advisor calculates the peak voltage as `sqrt(2 P R)`, with the larger of the two impedances, and asks for twice that:

| Amplifier, 8 ohm | Peak | At least | Buy |
|---|---|---|---|
| 25 W | 20.0 V | 40.0 V | 50 V |
| 50 W | 28.3 V | 56.6 V | 63 V |
| 100 W | 40.0 V | 80.0 V | 100 V |
| 200 W | 56.6 V | 113.1 V | 160 V |

These are DC ratings, as printed on film capacitors. The AC rating of the same part is much lower.

| Type | Use it |
|---|---|
| Polypropylene film | First choice, above all in series with the tweeter |
| Polyester film | Fine |
| Non-polarized electrolytic | Works, but has a wide tolerance and ages. Measure it, and replace it in old speakers |
| **Polarized electrolytic** | **Never.** It can fail on audio, even as a short circuit, and then the tweeter gets everything |

The script has no option for the capacitor type, so it always prints this as a reminder.

**Inductors.** The wire of the woofer inductor has a DC resistance that costs level: `20 * log10(R / (R + DCR))`. More than 0.5 dB is a
`WARN`. That is reached at about 0.47 ohm for an 8 ohm woofer, and already at 0.23 ohm for 4 ohm. It also reduces the damping, like a longer
cable. Thicker wire helps. Air-core inductors do not saturate; iron-core ones have less resistance, but need a current rating above the peaks.
Mount the inductors apart and at right angles to each other, or they couple.

**Resistors.** Non-inductive power resistors with at least the printed rating. The advisor assumes that each leg may get the whole power,
which is on the safe side.

### Build and test it

1. Amplifier off and unplugged, speaker wires off.
2. Measure every part before you solder it, and write the values on the board.
3. Fix heavy parts with ties or silicone. Vibration breaks solder joints.
4. Measure the DC resistance at the speaker terminals. For a network like the one above, it is about that of the woofer plus its inductor:
   the capacitor blocks the tweeter leg. For the DIY preset, that is 6.2 + 0.3 = 6.5 ohm. Near 0 ohm means a short circuit. Do not
   connect it.
5. Check that the tweeter is behind its capacitor. This is the mistake that costs a tweeter.
6. First sound at a very low level, one speaker. The woofer should be dull, and the tweeter should play only treble. Stop at any buzz or smell.
7. Sweep at **-12 dBFS or below**, with the [measurement guide](measurement-mic-and-sweep-qa.md). Compare both polarities of the tweeter.
8. After half an hour of music, switch off and check that no resistor has scorched anything.

### When to go active instead

| Stay passive if | Go active if |
|---|---|
| You have two amplifier channels and want one cable per speaker | You have four DAC outputs and four amplifier channels |
| The speaker has a working crossover | You build from bare drivers and want to try frequencies and slopes |
| It must also work without the DSP | You need 24 dB per octave, delay, or a limiter for each driver |
| The tweeter needs only a small cut | The tweeter is much louder than the woofer: an L-pad of 10 dB turns 90 % of the tweeter power into heat |

**Do not simply remove a passive crossover.** With the DSP in its place, the tweeter hangs directly on an amplifier. It then needs a DSP
high-pass at 800 Hz or higher **and** a protection capacitor, which `size_tweeter_protection_cap` calculates. That capacitor is a different
part from the one in the tables above: its corner is about one octave below the crossover. Read the
[active bi-amp guide](active-biamp-guide.md) first.

A passive speaker still profits from the DSP: high-pass for a subwoofer, EQ, delay and limiter all work in front of it.

## Run the planner

Run everything from the root of the checkout. Each block is the complete output unless it contains `...`; the last line is the exit status,
printed by `echo $?`.

| Preset | Result | Exit status |
|---|---|---|
| `short-14awg-8ohm` (default) | `PASS` | 0 |
| `long-12awg-4ohm-sub` | `WARN` | 0 |
| `thin-18awg-loss-fail` | `FAIL` | 1 |
| `diy-2way-garage-monitor` | `PASS` | 0 |

**A `WARN` also exits with 0.** A script that has to stop at a warning must read `status` in the [JSON](#json).

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --list-presets; echo $?
```

```text
short-14awg-8ohm         Short run in a one-car garage, 14 AWG copper, 8 ohm speaker (default)
long-12awg-4ohm-sub      Long run in conduit to a detached bay, 12 AWG copper, 4 ohm subwoofer
thin-18awg-loss-fail     What not to do: 18 AWG on a long run to a 4 ohm speaker
diy-2way-garage-monitor  Self-built two-way monitor with a passive crossover, 14 AWG copper, 8 ohm
0
```

### Short run: PASS

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --preset short-14awg-8ohm; echo $?
```

```text
Speaker Wiring Plan: short-14awg-8ohm
Short run in a one-car garage, 14 AWG copper, 8 ohm speaker

Speaker cable: PASS
  Cable                  14 AWG copper, 6 m (19.69 ft) one way, exposed, jacket none
  Speaker                8 ohm nominal, 6 ohm minimum, 100 W
  Round-trip resistance  0.0994 ohm
  Insertion loss         0.107 dB at nominal, 0.143 dB at minimum impedance
  Damping factor         200 at the amplifier, 57.4 at the speaker
  Cable loss             1.23 % of the power, 1.23 W
  Recommended copper     18 AWG or thicker

  Checks:
  [PASS] conductor: The conductor is copper.
  [PASS] wire_gauge: 14 AWG copper has 0.099 ohm there and back, 1.7 % of 6 ohm, and loses 0.14 dB, which is fine.
  [PASS] jacket_rating: The routing exposed needs no in-wall rating.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - The cable suits the run. Keep both conductors the same length and gauge, and check the polarity at both ends.

Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: PASS
0
```

18 AWG would be enough here. 14 AWG costs little more, is sturdier, and leaves room for a longer way or another speaker.

`audit: ok` means that the result agrees with its inputs. **It does not mean that the cable is good.** The lines above it say that.

### Long run to a subwoofer: WARN

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --preset long-12awg-4ohm-sub; echo $?
```

```text
Speaker Wiring Plan: long-12awg-4ohm-sub
Long run in conduit to a detached bay, 12 AWG copper, 4 ohm subwoofer

Speaker cable: WARN
  Cable                  12 AWG copper, 20 m (65.62 ft) one way, conduit, jacket cl2
  Speaker                4 ohm nominal, 3.2 ohm minimum, 300 W
  Round-trip resistance  0.2084 ohm
  Insertion loss         0.441 dB at nominal, 0.548 dB at minimum impedance
  Damping factor         200 at the amplifier, 17.5 at the speaker
  Cable loss             4.95 % of the power, 14.86 W
  Recommended copper     10 AWG or thicker

  Checks:
  [PASS] conductor: The conductor is copper.
  [WARN] wire_gauge: 12 AWG copper has 0.208 ohm there and back, 6.5 % of 3.2 ohm, and loses 0.55 dB: the wire is too thin for this run.
  [PASS] jacket_rating: The routing conduit needs no in-wall rating.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - Use 10 AWG copper or thicker for this run.

Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: WARN
0
```

At 4 ohm the cable just misses the limit with 5.2 %, and at the minimum of 3.2 ohm it has 6.5 %. It works, but take the thicker one if you
have not bought it yet. `conduit` needs no rating from the advisor; your local code may ask for one, and an outdoor conduit needs wet-rated
cable.

### Thin wire: FAIL

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --preset thin-18awg-loss-fail; echo $?
```

```text
Speaker Wiring Plan: thin-18awg-loss-fail
What not to do: 18 AWG on a long run to a 4 ohm speaker

Speaker cable: FAIL
  Cable                  18 AWG copper, 25 m (82.02 ft) one way, exposed, jacket none
  Speaker                4 ohm nominal, 3.2 ohm minimum, 150 W
  Round-trip resistance  1.0473 ohm
  Insertion loss         2.020 dB at nominal, 2.459 dB at minimum impedance
  Damping factor         200 at the amplifier, 3.7 at the speaker
  Cable loss             20.75 % of the power, 31.13 W
  Recommended copper     even 10 AWG is too thin

  Checks:
  [PASS] conductor: The conductor is copper.
  [FAIL] wire_gauge: 18 AWG copper has 1.047 ohm there and back, 32.7 % of 3.2 ohm, and loses 2.46 dB: the wire is too thin for this run.
  [PASS] jacket_rating: The routing exposed needs no in-wall rating.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - Not even 10 AWG copper is enough for this run: move the amplifier closer to the speaker, or use copper thicker than that.

Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: FAIL
1
```

A fifth of the power heats the cable, and the damping factor falls from 200 to 3.7. The audit is `ok` all the same: the bad result is
genuine. At 25 m and 3.2 ohm not even 10 AWG is enough. **Move the amplifier.**

### Two-way monitor: PASS, with a crossover

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --preset diy-2way-garage-monitor; echo $?
```

```text
Speaker Wiring Plan: diy-2way-garage-monitor
Self-built two-way monitor with a passive crossover, 14 AWG copper, 8 ohm

Speaker cable: PASS
  Cable                  14 AWG copper, 8 m (26.25 ft) one way, exposed, jacket none
  Speaker                8 ohm nominal, 5.6 ohm minimum, 80 W
  Round-trip resistance  0.1326 ohm
  Insertion loss         0.143 dB at nominal, 0.203 dB at minimum impedance
  Damping factor         200 at the amplifier, 46.4 at the speaker
  Cable loss             1.63 % of the power, 1.30 W
  Recommended copper     17 AWG or thicker

  Checks:
  [PASS] conductor: The conductor is copper.
  [PASS] wire_gauge: 14 AWG copper has 0.133 ohm there and back, 2.4 % of 5.6 ohm, and loses 0.20 dB, which is fine.
  [PASS] jacket_rating: The routing exposed needs no in-wall rating.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - The cable suits the run. Keep both conductors the same length and gauge, and check the polarity at both ends.

Passive crossover: PASS
  lr2_12db at 2800 Hz, woofer 8 ohm, tweeter 8 ohm, tweeter level -3 dB
  Woofer inductor of 0.3 ohm DC resistance: -0.32 dB

  Part                       Exact         E24    Rating
  Woofer inductor        0.9095 mH     0.91 mH         -
  Woofer capacitor        3.553 uF      3.6 uF     100 V
  Tweeter inductor       0.9095 mH     0.91 mH         -
  Tweeter capacitor       3.553 uF      3.6 uF     100 V
  L-pad series R         2.336 ohm     2.4 ohm      50 W
  L-pad parallel R      19.392 ohm      20 ohm      50 W
  Zobel R                7.750 ohm     7.5 ohm      50 W
  Zobel C                 8.325 uF      8.2 uF     100 V

  Checks:
  [PASS] tweeter_floor: The tweeter crossover is at 2800 Hz; the floor for a tweeter is 800 Hz.
  [PASS] attenuation: The tweeter is lowered by 3 dB.
  [PASS] ratings: Capacitors need a rating of at least 71.6 V.
  [PASS] inductor_loss: The woofer inductor changes the level by -0.32 dB; down to -0.5 dB is fine.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - Use film capacitors rated for 100 V or more.
  - Never use polarized electrolytic capacitors in a crossover.
  - The legs of a second-order crossover are 180 degrees apart: reverse the polarity of the tweeter, and confirm it with a measurement.

Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: PASS
0
```

- **Exact** is the result of the formula, **E24** the nearest standard value, and **Rating** the least to buy.
- The two legs have the same values because both drivers have 8 ohm.
- An 80 W amplifier may ask for 50 W resistors. That is twice the calculated worst case, rounded up to a standard rating, and not
  what music needs.

### Change a value

Every option replaces one value of the preset. Here, thicker wire repairs the long run:

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --preset long-12awg-4ohm-sub --awg 10; echo $?
```

```text
Speaker Wiring Plan: long-12awg-4ohm-sub
Long run in conduit to a detached bay, 12 AWG copper, 4 ohm subwoofer

Speaker cable: PASS
  Cable                  10 AWG copper, 20 m (65.62 ft) one way, conduit, jacket cl2
  Speaker                4 ohm nominal, 3.2 ohm minimum, 300 W
  Round-trip resistance  0.1311 ohm
  Insertion loss         0.280 dB at nominal, 0.349 dB at minimum impedance
  Damping factor         200 at the amplifier, 26.5 at the speaker
  Cable loss             3.17 % of the power, 9.52 W
...
Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: PASS
0
```

Three mistakes at once: 40 ft of cheap CCA without a rating, over the ceiling to a 4 ohm speaker.

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --length-ft 40 --routing overhead_garage --conductor cca --impedance 4; echo $?
```

```text
Speaker Wiring Plan: short-14awg-8ohm
Short run in a one-car garage, 14 AWG copper, 8 ohm speaker
Note: The minimum impedance was scaled with --impedance to 3 ohm; give --min-impedance if you know it.

Speaker cable: WARN
  Cable                  14 AWG cca, 12.19 m (40 ft) one way, overhead_garage, jacket none
  Speaker                4 ohm nominal, 3 ohm minimum, 100 W
  Round-trip resistance  0.3192 ohm
  Insertion loss         0.667 dB at nominal, 0.878 dB at minimum impedance
  Damping factor         200 at the amplifier, 11.8 at the speaker
  Cable loss             7.39 % of the power, 7.39 W
  Recommended copper     12 AWG or thicker

  Checks:
  [WARN] conductor: 14 AWG copper-clad aluminum has 1.58 times the resistance of copper, like copper about 2 AWG thinner.
  [WARN] wire_gauge: 14 AWG cca has 0.319 ohm there and back, 10.6 % of 3 ohm, and loses 0.88 dB: the wire is too thin for this run.
  [WARN] jacket_rating: The routing overhead_garage is concealed, and the cable has no in-wall fire rating.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - Use pure copper cable (OFC) instead of copper-clad aluminum.
  - Use 12 AWG copper or thicker for this run.
  - Use CL2 or CL3 rated speaker cable for the concealed run (NEC Articles 725 and 640), and never unrated lamp cord or zip cord in a wall.

Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: WARN
0
```

**Unrated cable in a concealed run is only a `WARN` here. Treat it as a stop**: do not close the wall over it.

A 4 ohm woofer in the DIY monitor:

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --preset diy-2way-garage-monitor --woofer-impedance 4; echo $?
```

```text
Speaker Wiring Plan: diy-2way-garage-monitor
Self-built two-way monitor with a passive crossover, 14 AWG copper, 8 ohm
Note: --woofer-re and --woofer-le-mh of the preset belong to another woofer and were left out; give both for a Zobel network.

...

Passive crossover: WARN
  lr2_12db at 2800 Hz, woofer 4 ohm, tweeter 8 ohm, tweeter level -3 dB
  Woofer inductor of 0.3 ohm DC resistance: -0.63 dB

  Part                       Exact         E24    Rating
  Woofer inductor        0.4547 mH     0.47 mH         -
  Woofer capacitor        7.105 uF      6.8 uF     100 V
  Tweeter inductor       0.9095 mH     0.91 mH         -
  Tweeter capacitor       3.553 uF      3.6 uF     100 V
  L-pad series R         2.336 ohm     2.4 ohm      50 W
  L-pad parallel R      19.392 ohm      20 ohm      50 W
...
  [WARN] inductor_loss: The woofer inductor changes the level by -0.63 dB; down to -0.5 dB is fine.
...
Nothing was played, written or applied. Switch the amplifier off before wiring.
Result: WARN
0
```

- The Zobel network is gone, because `Re` and `Le` belonged to the old woofer. The note says so.
- The same 0.3 ohm inductor now costs 0.63 dB, which is the `WARN`.
- **The cable is still judged for the 8 ohm speaker.** `--woofer-impedance` changes only the crossover. Give `--impedance` and
  `--min-impedance` of the finished speaker too.

A crossover that is too low is refused:

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --crossover-hz 500; echo $?
```

```text
Speaker Wiring Plan: short-14awg-8ohm
Short run in a one-car garage, 14 AWG copper, 8 ohm speaker

Speaker cable: PASS
  Cable                  14 AWG copper, 6 m (19.69 ft) one way, exposed, jacket none
...
Passive crossover: FAIL
  lr2_12db at 500 Hz, woofer 8 ohm, tweeter 8 ohm, tweeter level 0 dB
  No parts were worked out for a refused design.

  Checks:
  [FAIL] tweeter_floor: The tweeter crossover is at 500 Hz; the floor for a tweeter is 800 Hz.
  [PASS] attenuation: The tweeter is lowered by 0 dB.
  [SKIPPED] ratings: Nothing was worked out for a refused design.
  [SKIPPED] inductor_loss: Nothing was worked out for a refused design.
  [PASS] audit: ok, the result agrees with its inputs.

  Recommendations:
  - Cross the tweeter over at 800 Hz or higher, and within the range that its data sheet permits.
...
Result: FAIL
1
```

### Options

| Option | Values |
|---|---|
| `--preset`, `--list-presets` | The system to start from, or the list |
| `--awg` | 10 to 22 |
| `--conductor` | `copper`, `cca` |
| `--length-m` or `--length-ft` | One way, 0.01 to 1000 m or 0.04 to 3280 ft. Only one of them |
| `--impedance` | Nominal, 2 to 16 ohm |
| `--min-impedance` | 0.1 to 16 ohm, not above the nominal one. If you change only `--impedance`, it is scaled, with a note |
| `--amp-damping-factor` | From the data sheet of the amplifier |
| `--power-w` | Continuous amplifier power. Also used to rate the crossover parts |
| `--routing` | `exposed`, `in_wall`, `conduit`, `overhead_garage` |
| `--jacket` | `none`, `cl2`, `cl3`, `cmr`, `plenum` |
| `--crossover` | Adds a crossover, `lr2_12db` at 2800 Hz unless you say otherwise |
| `--crossover-hz` | Up to 20000 Hz; below 800 Hz is a `FAIL` |
| `--topology` | `bw1_6db`, `bw2_12db`, `lr2_12db` |
| `--woofer-impedance`, `--tweeter-impedance` | 0.1 to 200 ohm. The nominal impedance of the speaker if not given |
| `--lpad-db` | Cut of the tweeter, up to 40 dB. The sign does not matter |
| `--woofer-re`, `--woofer-le-mh` | For the Zobel network, both or none |
| `--inductor-dcr` | DC resistance of the woofer inductor, 0 to 100 ohm |
| `--json` | JSON instead of text |

Any option of the crossover adds one to the plan, without `--crossover` too.

### JSON

`--json` prints the whole report, with the complete results and audits of the advisors. `...` stands for the rest:

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --json; echo $?
```

```text
{
  "schema_version": 1,
  "preset": "short-14awg-8ohm",
  "description": "Short run in a one-car garage, 14 AWG copper, 8 ohm speaker",
  "applied": false,
  "status": "PASS",
  "exit_code": 0,
  "overrides": {},
  "notes": [],
  "cabling": {
    "schema_version": 1,
    "kind": "speaker_run",
    "applied": false,
    "live_sound_changed": false,
    "ok": true,
    "status": "pass",
    "severity": "ok",
    "verdict": "suitable",
    "flags": [],
    "length_m": 6.0,
    "length_ft": 19.685039,
    "governing_impedance_ohm": 6.0,
    "round_trip_resistance_ohm": 0.099418,
    "loss_db_nominal": 0.107277,
    "loss_db_min": 0.142743,
    "damping_factor_amp": 200.0,
    "damping_factor_speaker": 57.381337,
    "cable_loss_pct": 1.227473,
    "cable_loss_w": 1.227473,
    "recommended_copper_awg": 18,
    "recommended_awg_meets_limits": true,
    "inputs": {
      "awg": 14,
      "conductor": "copper",
      "length_m": 6.0,
      "length_ft": null,
      "nominal_impedance_ohm": 8.0,
      "min_impedance_ohm": 6.0,
      "amp_damping_factor": 200.0,
      "continuous_power_w": 100.0,
      "routing": "exposed",
      "jacket_rating": "none"
    },
    "checks": [
      {
        "name": "conductor",
...
```

| Field | Use |
|---|---|
| `status`, `exit_code` | The overall result, from the worst of all parts |
| `overrides`, `notes` | What you changed, and what the script adapted because of it |
| `cabling` | The result of `evaluate_speaker_run` |
| `crossover` | The result of `design_passive_network`, or `null` |
| `audits` | The two audits. Their `ok` means genuine, not good |

`applied` is always `false`.

### Invalid value: exit status 2

```sh
python3 examples/cabling-crossover/plan_speaker_wiring.py --awg 8; echo $?
```

```text
error: --awg: must be a whole number from 10 to 22
2
```

One line on stderr that starts with `error:`, and nothing on stdout but the `2` of `echo`. The same happens with `nan`, an unknown preset,
both lengths, or only one of the two Zobel values. **A bad plan is a `FAIL` with 1; a value that cannot be used is a 2.** The advisors stop
at 10 AWG: for thicker wire, calculate by hand with the [formulas](#choose-the-wire-gauge).

## Troubleshooting

**Amplifier off before you change a wire.**

| What you notice | Likely cause | Do this |
|---|---|---|
| Amplifier goes into protection at once | Short circuit: a loose strand, a screw through the cable, a crossover error | Disconnect the speaker cable at the amplifier and measure it, then the speaker |
| Amplifier shuts down when it is loud | Load impedance too low, or heat | Check the [minimum impedance](../amp-matching.md#minimum-impedance) and the ventilation |
| Thin bass, and voices seem to come from nowhere | One speaker has reversed polarity | Compare plus and minus at **both** ends of both cables |
| One speaker is quieter | Corroded or loose terminal, or a different gauge or length | Swap the speakers. If the fault stays on the side, it is the cable or the channel |
| Crackle when somebody moves the cable | Broken strands or a loose clamp | Cut back to bright copper, renew the end and add strain relief |
| Boomy, slow bass on a long run | More often the room than the cable | Check the damping factor with the script, then [measure](measurement-walkthrough.md) |
| Hum | Usually the line side, not the speaker cable | See [hum](sound-troubleshooting.md#hum). Never lift a safety ground |
| `WARN` or `FAIL` although the cable is new | Too thin for the length, CCA, or no in-wall rating | Read the line with `[WARN]` or `[FAIL]`, then the recommendation |
| Deep dip at the crossover | Tweeter polarity | Reverse the tweeter and measure again |
| Broad bump near the crossover | `bw2_12db` legs add up to more, or the drivers overlap | Try `lr2_12db`, and check the woofer above the crossover |
| Tweeter too bright | It is more sensitive than the woofer | L-pad, or a larger cut |
| Tweeter distorts or smells | Crossover too low, slope too gentle, capacitor shorted | **Stop.** Check the capacitor and the crossover before you connect a new one |
| Low-pass seems to do little | The impedance of the woofer rises | Zobel network with the measured `Re` and `Le` |
| Resistor too hot to touch | Rating too small, or no air around it | A higher rating, and distance. For a large cut, go active |

## What this does not check

- **The cable itself.** Cheap cable is often thinner than printed, or CCA without saying so. Weigh it, or measure the resistance of the roll.
- **Heat and age.** Resistance is for 20 °C; in a hot garage it is some percent higher. Ampacity, stranding, contacts, cable inductance and
  the skin effect are not judged.
- **Water, sun and burial.** `--jacket` is only the fire rating.
- **The amplifier.** Whether it stands the load, and how it matches the speaker, is up to [amplifier matching](../amp-matching.md).
- **Real drivers.** The crossover treats a driver as a resistor. Resonance, sensitivity, cone breakup, the baffle and the distance between
  the drivers are missing, and so is the sum you hear.
- **The parts.** Tolerances, aging, saturation of an iron core and coupling between inductors.
- **What the E24 values change.** The figures use the exact values.
- **Your local code.** The jacket rules are a summary for the US.

**A `PASS` means that the numbers fit, not that the wiring is safe or that the speaker sounds good.**

## Run the tests

```sh
python3 -m unittest examples/cabling-crossover/test_speaker_wiring.py
```

There are 69 tests. They need no audio device and no network. The output ends like this, where the time varies:

```text
Ran 69 tests in 0.913s

OK
```

## Where next

- [Cabling advisor](../cabling-advisor.md) and [passive crossover advisor](../passive-crossover-advisor.md): every limit, field and error
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): line cables, channels and the checklist before power
- [Amplifier matching](../amp-matching.md): load, power and level
- [Gain staging and the safety limiter](gain-staging-and-limiter-guide.md): how loud the amplifier may get
- [Active bi-amp guide](active-biamp-guide.md): the DSP as crossover, and the capacitor that every tweeter then needs
- [Outdoor patio and 70 V guide](outdoor-patio-and-70v-guide.md): long runs with many speakers
- [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md): before a speaker hangs over a car
- [Measurement microphone and sweep QA](measurement-mic-and-sweep-qa.md): confirm the crossover
