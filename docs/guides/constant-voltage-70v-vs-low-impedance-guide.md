# 70 V constant-voltage or low impedance: speaker wiring guide

Two bays, three bays, a patio, a driveway, a workshop behind the house: sooner or later one amplifier has to feed many speakers over a lot of
cable. This guide helps you choose between ordinary low-impedance wiring (4, 8 or 16 ohm, "low-Z") and a 70 V line, and shows the math
behind the choice. A small script checks a whole plan **before you buy or connect anything**.

> **The one rule: never mix 70 V and low-Z speakers on one amplifier channel.** A plain 8 ohm speaker on a 70 V line tries to draw about
> 625 W. See [Safety first](#safety-first).

> **Status:** the presets are **made-up example values** and every figure on this page is **calculated**. **Nothing here was measured** on a
> real line, cable or speaker. A `PASS` means that the numbers fit together. It is no electrical approval.

| You want to | Go to |
|---|---|
| Know what can hurt you or the amplifier | [Safety first](#safety-first) |
| Get a first answer | [Quick start](#quick-start) |
| Choose a kind of wiring for your garage | [Which one for you](#which-one-for-you) |
| See the scenarios, from two bays to the driveway | [Scenarios](#scenarios) |
| Follow the numbers | [The math](#the-math) |
| Know why 70 V gets by with thinner cable | [Why 70 V needs less copper](#why-70-v-needs-less-copper) |
| Protect the transformers from bass | [The mandatory high-pass](#the-mandatory-high-pass) |
| Wire in parallel, in series or both | [Low-Z wiring](#low-z-wiring) |
| Know the limits for limiter, play time and EQ | [Garage Audio safety bounds](#garage-audio-safety-bounds) |
| See a WARN, a FAIL and a refusal | [When it does not pass](#when-it-does-not-pass) |
| Look up a preset, an option or an exit code | [Reference](#reference) |
| Know what the script does not see | [Planner limits](#planner-limits) |

| File | What it is |
|---|---|
| [`plan_70v_wiring.py`](../../examples/constant-voltage/plan_70v_wiring.py) | The planner. Standard library only, no network, opens no audio device, writes nothing |
| [`test_70v_wiring.py`](../../examples/constant-voltage/test_70v_wiring.py) | Its tests |

### How this differs from the outdoor guide

The [outdoor patio and 70V guide](outdoor-patio-and-70v-guide.md) covers one outdoor zone: coverage, neighbors, weather, and a 70 V or 100 V
line. This page compares the two kinds of wiring, indoors and out. Two limits differ, and **this planner is the stricter one in both**:

| | This planner | [Outdoor zone advisor](../outdoor-zone-advisor.md) |
|---|---|---|
| High-pass: `PASS` | From 60 Hz | From 50 Hz |
| High-pass: `WARN` | From 50 to below 60 Hz | From 40 to below 50 Hz |
| High-pass: `FAIL` | Below 50 Hz, or none | Below 40 Hz, or none |
| Cable: what is judged | The level drop, `20 * log10(...)` | The lost power, `10 * log10(...)`, which is half as many dB |
| Cable: `PASS` / `WARN` / `FAIL` | Up to 0.5 dB / up to 1 dB / above | Up to 1 dB / up to 2.5 dB / above |
| Taps and the 20 % reserve | 80 % / 100 % | The same |

Neither is wrong. A line with a 50 Hz high-pass passes there and is a `WARN` here, because small, cheap transformers do better with more margin.
If in doubt, use 60 Hz or more: that satisfies both. The data sheet of your transformers beats either page.

## Safety first

- **A 70 V line can give a shock.** Treat it with more respect than an ordinary speaker cable. **Switch the amplifier off and unplug it before
  you touch the wiring**, wait a few minutes, and cover every terminal afterwards.
- **Never mix 70 V and low-Z on the same amplifier channel**, neither the speakers nor the outputs:
  - **A plain 8 ohm speaker on a 70 V line** has no transformer to protect it. It sees up to 70.7 V and tries to draw 70.7² / 8, about 625 W.
    That can burn the voice coil. It also pulls the load of the whole line below 8 ohm, where the amplifier expected perhaps 55 ohm, so the
    amplifier is overloaded too.
  - **A 70 V speaker on a low-Z output** is usually just very quiet, because its transformer steps the small voltage down even further. Turning
    it up to compensate only drives the amplifier into clipping.
  - Do not connect the 70 V and the 4 or 8 ohm terminals of an amplifier at the same time, unless its manual allows exactly that.
- **Check the switch on every speaker.** Many have a selector for 70 V taps and 8 ohm. One speaker left on "8 ohm" is enough to overload the line.
- **Use only an amplifier with a 70 V output**, or a step-up transformer made for it.
- **Follow the local electrical code**, and leave mains wiring to an electrician. Never run speaker cable in one conduit or box with mains
  wiring. The [cabling guide](passive-crossover-and-cabling-guide.md#safety-first) has the rules for walls and buried cable.
- **Outdoors**, use weatherproof speakers and boxes, and outlets with GFCI (RCD) protection. See
  [weatherproofing](outdoor-patio-and-70v-guide.md#weatherproofing).
- **Secure every speaker overhead** with a [safety cable](speaker-mounting-and-vibration-safety.md#safety-cable-checklist).
- **Start with the volume down**, and protect your ears.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root, in Bash. Every output on this page is copied from a real run.
**Where a command ends in `sed`, `grep` or `tail`, it prints an excerpt of the report**, marked as such in the text. `${PIPESTATUS[0]}` is then the exit
status of the planner.

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --list-presets; echo "exit status: $?"
```

```text
two-bay-shop-4x16ohm-parallel  low-z  Two-bay shop: four 16 ohm speakers in parallel on a short run
three-bay-patio-driveway-70v   70v    Three bays, patio and driveway: six 15 W taps on a 50 m line (default)
outdoor-eave-patio-70v         70v    Eave and patio zone: four 10 W taps on a 35 m line
series-parallel-4x8ohm         low-z  One large bay: two parallel branches with two 8 ohm speakers in series each
carport-70v-tight-headroom     70v    Carport: the taps take 90 % of the amplifier
three-bay-70v-hpf-55hz         70v    Three bays: high-pass at 55 Hz, below the recommended 60 Hz
detached-shop-long-low-z       low-z  Detached workshop: one 8 ohm speaker on a long, thin low-impedance run
workshop-70v-overloaded-taps   70v    What not to do: 240 W of taps on a 200 W amplifier
detached-workshop-70v-no-hpf   70v    What not to do: a 70 V line without a high-pass
four-4ohm-parallel-overload    low-z  What not to do: four 4 ohm speakers in parallel on an amplifier rated down to 2 ohm
exit status: 0
```

Without options, the planner checks the preset `three-bay-patio-driveway-70v`, which is
[explained below](#three-bays-patio-and-driveway-70-v). To check your own system, replace the values:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --mode 70v --speakers 8 --tap-w 10 --amp-watts 120 --run-length-m 40 --awg 16 --hpf-hz 70 |
  sed -n '/^Checks:/,/^$/p; /^Status:/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Checks:
  [PASS] tap_headroom: 80 W of taps are 66.67 % of the 120 W amplifier; at least 20 % are in reserve.
  [PASS] transformer_hpf: The high-pass at 70 Hz keeps sub-bass out of the transformers.
  [PASS] cable_loss: The cable costs 0.145 dB, at most 0.5 dB.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Status: PASS
exit status: 0
```

That is an excerpt: the checks and the status. **Give every value of your system.** What you leave out comes from the preset, and the report does not
warn you about that. It only lists what you did change, under `Changed by options`.

## Which one for you

| Your garage | Usual choice | Why |
|---|---|---|
| One or two speakers, up to about 10 m | Low-Z | Simple and cheap, no transformers, full bass |
| Four speakers in one or two bays, short runs | Low-Z, in parallel or series-parallel | Fits one channel if the [load](#low-z-wiring) is high enough |
| Six or more speakers | 70 V | The taps simply add up. No impedance puzzle, and one more speaker is easy |
| Runs of about 30 m and more | 70 V | The [cable loss](#why-70-v-needs-less-copper) stays small with ordinary cable |
| Zones that need different loudness | 70 V | Every speaker has its own tap |
| Subwoofers and real bass | Low-Z, on their own channel | Line transformers do not want [deep bass](#the-mandatory-high-pass) |
| Serious listening from one good pair | Low-Z | Nothing between the amplifier and the speaker |

You can have both: low-Z for the main pair and the subwoofer, 70 V for the background speakers, **each on its own amplifier or its own channel**.

## Scenarios

### Two-bay shop: low-Z

Four 16 ohm speakers, one per corner, in parallel on 10 m of 12 AWG. This is the whole report:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset two-bay-shop-4x16ohm-parallel; echo "exit status: $?"
```

```text
Preset: two-bay-shop-4x16ohm-parallel - Two-bay shop: four 16 ohm speakers in parallel on a short run
Mode: low-z

  Speakers                     4
  Speaker impedance            16 ohm
  Wiring                       parallel
  Amplifier rating             200 W
  Smallest amplifier load      4 ohm
  Load impedance               4.000 ohm
  Cable                        10 m one way, 12 AWG copper
  Cable resistance             0.1042 ohm there and back
  Cable insertion loss         0.223 dB
  Thinnest good cable          14 AWG
  Damping factor of the cable  38.4
  Power reaching the speakers  97.5 %
  Power per speaker            48.7 W
  High-pass                    60 Hz
  Limiter                      -1 dBFS
  Play cap                     120 minutes

Checks:
  [PASS] amp_load: The load of 4 ohm is not below the 4 ohm the amplifier is rated for.
  [PASS] damping_factor: The cable allows a damping factor of 38.4, at least 20.
  [PASS] cable_loss: The cable costs 0.223 dB, at most 0.5 dB.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

CamillaDSP sample (cut-only, not applied):
  # Sample high-pass: speaker protection.
  # Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.
  # Set the channels to those that feed this zone, and keep the limiter as the last step.
  filters:
    zone_highpass:
      type: Biquad
      parameters:
        type: Highpass
        freq: 60.0
        q: 0.7071
  pipeline:
    - type: Filter
      channels: [0, 1]
      names: [zone_highpass]

EQ: Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.
Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The high-pass is not judged: low-impedance speakers have no line transformer.
Safety: Read-only: nothing was played, written or applied. A 70 V line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the local electrical code.
Status: PASS
exit status: 0
```

Four 16 ohm speakers in parallel are 4 ohm, exactly what this amplifier can drive. **"Exactly" leaves no margin**: real speakers dip below their nominal
impedance. Read [Leave room for the dip](#leave-room-for-the-dip) before you copy this one, and choose an amplifier that is rated for less than 4 ohm.

Note the 16 ohm. The same four speakers with 8 ohm would be 2 ohm in parallel, and a `FAIL`.

### Three bays, patio and driveway: 70 V

Six speakers with a 15 W tap each, on 50 m of 14 AWG. Two in the bays, two on the patio and two along the driveway, for example. Again the whole report:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset three-bay-patio-driveway-70v; echo "exit status: $?"
```

```text
Preset: three-bay-patio-driveway-70v - Three bays, patio and driveway: six 15 W taps on a 50 m line
Mode: 70v

  Speakers                     6
  Tap per speaker              15 W
  Sum of the taps              90 W
  Amplifier rating             120 W
  Amplifier utilization        75.0 %
  Amplifier for 20 % reserve   112.5 W
  Load impedance               55.539 ohm
  Cable                        50 m one way, 14 AWG copper
  Cable resistance             0.8286 ohm there and back
  Cable insertion loss         0.129 dB
  Thinnest good cable          18 AWG
  Power per speaker            14.6 W
  High-pass                    60 Hz
  Limiter                      -1 dBFS
  Play cap                     120 minutes

Checks:
  [PASS] tap_headroom: 90 W of taps are 75.00 % of the 120 W amplifier; at least 20 % are in reserve.
  [PASS] transformer_hpf: The high-pass at 60 Hz keeps sub-bass out of the transformers.
  [PASS] cable_loss: The cable costs 0.129 dB, at most 0.5 dB.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

CamillaDSP sample (cut-only, not applied):
  # Sample high-pass: 70 V transformer protection, never below 60 Hz.
  # Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.
  # Set the channels to those that feed this zone, and keep the limiter as the last step.
  filters:
    zone_highpass:
      type: Biquad
      parameters:
        type: Highpass
        freq: 60.0
        q: 0.7071
  pipeline:
    - type: Filter
      channels: [0, 1]
      names: [zone_highpass]

EQ: Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.
Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Safety: Read-only: nothing was played, written or applied. A 70 V line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the local electrical code.
Status: PASS
exit status: 0
```

- **90 W of taps on a 120 W amplifier** is 75 %, so the 20 % reserve is there.
- **50 m of ordinary 14 AWG costs 0.129 dB.** Even 18 AWG would pass, as `Thinnest good cable` says. That is about loss only: a thicker cable is
  also tougher, and the code may ask for more.
- **`Power per speaker` is an upper limit**, for a full-scale signal. Music at a normal level uses a fraction of it.

### Detached workshop, carport, eave and patio

The other presets cover smaller zones:

| Zone | Preset | What it shows |
|---|---|---|
| Eave and patio | `outdoor-eave-patio-70v` | Four 10 W taps on 35 m of thin 16 AWG, high-pass at 70 Hz: a comfortable `PASS` |
| Carport | `carport-70v-tight-headroom` | 90 W of taps on a 100 W amplifier: it works, with too little in reserve |
| Detached workshop, low-Z | `detached-shop-long-low-z` | One 8 ohm speaker at the end of 30 m of 16 AWG: the cable is too thin |
| Detached workshop, 70 V | `detached-workshop-70v-no-hpf` | 60 m of cable are no problem. The missing high-pass is |

**For a single speaker in a detached workshop, thicker cable is often enough.** For several speakers, use 70 V, or put a small amplifier into the
workshop and send it a line signal. [When it does not pass](#when-it-does-not-pass) shows how to repair each of these plans.

For everything outdoors, check loudness, neighbors and IP ratings as well, with the
[outdoor planner](outdoor-patio-and-70v-guide.md#run-the-planner).

## The math

### The cable, in both modes

The current flows there and back, so the cable counts twice:

```text
R_cable         = 2 * one-way length * ohm per km / 1000
insertion loss  = 20 * log10((Z + R_cable) / Z)            in dB

PASS up to 0.5 dB      WARN up to 1.0 dB      FAIL above
```

| AWG | 10 | 12 | 14 | 16 | 18 | 20 |
|---|---|---|---|---|---|---|
| Ohm per km, copper at 20 °C, one conductor | 3.277 | 5.211 | 8.286 | 13.17 | 20.95 | 33.31 |

A smaller AWG number is a thicker wire. Measure the length along the path of the cable, not through the air.

**`Z` is what matters.** The same 0.83 ohm of cable is a lot next to 2 ohm, and almost nothing next to 55 ohm.

### The 70 V line

```text
total_tap_w   = speakers * tap
utilization   = total_tap_w / amplifier rating
Z_line        = 70.7^2 / total_tap_w
amplifier for 20 % reserve = total_tap_w / 0.8
power per speaker          = tap * (Z_line / (Z_line + R_cable))^2
```

The three-bay preset by hand:

```text
total_tap_w   = 6 * 15 W                                 = 90 W
utilization   = 90 / 120                                 = 75 %        at most 80 %: PASS
Z_line        = 70.7^2 / 90                              = 55.539 ohm
R_cable       = 2 * 50 m * 8.286 / 1000                  = 0.8286 ohm
loss          = 20 * log10((55.539 + 0.8286) / 55.539)   = 0.129 dB    at most 0.5 dB: PASS
```

**The 20 % rule.** Keep the sum of the taps at or below 80 % of the amplifier rating. Transformers take a little power themselves, ratings can be
optimistic, and one more speaker always turns up. The same 90 W of taps on four amplifiers:

```sh
for watts in 120 112.5 90 89; do
  python3 examples/constant-voltage/plan_70v_wiring.py --amp-watts $watts | grep ' tap_headroom:'
done
```

```text
  [PASS] tap_headroom: 90 W of taps are 75.00 % of the 120 W amplifier; at least 20 % are in reserve.
  [PASS] tap_headroom: 90 W of taps are 80.00 % of the 112.5 W amplifier; at least 20 % are in reserve.
  [WARN] tap_headroom: 90 W of taps are 100.00 % of the 90 W amplifier; keep them at or below 80 %, which is 72 W.
  [FAIL] tap_headroom: 90 W of taps are 101.12 % of the 89 W amplifier: it is overloaded. Use lower taps, fewer speakers or an amplifier of at least 112.5 W.
```

| Sum of the taps | Status |
|---|---|
| Up to 80 % of the rating | `PASS` |
| Above 80 %, up to 100 % | `WARN` |
| Above 100 % | `FAIL`: overloaded |

Exactly on a limit counts as the better status. Use the rating of the amplifier **at its 70 V output**, not the one for 8 or 4 ohm.

### Low-Z

```text
parallel          Z = speaker / N
series            Z = speaker * N
series-parallel   Z = speaker * N / 4        two equal branches, so N is even
direct            Z = speaker                one speaker only

amp_load          FAIL if Z is below the smallest load of the amplifier
damping factor    Z / R_cable                WARN below 20
power per speaker = amplifier rating * Z / (Z + R_cable) / N
```

The two-bay preset by hand:

```text
Z                 = 16 / 4                               = 4 ohm       not below 4 ohm: PASS
R_cable           = 2 * 10 m * 5.211 / 1000              = 0.1042 ohm
loss              = 20 * log10((4 + 0.1042) / 4)         = 0.223 dB    at most 0.5 dB: PASS
damping factor    = 4 / 0.1042                           = 38.4        at least 20: PASS
```

**The damping factor** says how firmly the amplifier holds the cone after a bass note. The planner counts the cable alone, so the real one is
somewhat lower. A value of 20 is a cable with 5 % of the load, which corresponds to 0.42 dB. **For low-Z this limit is therefore reached
before the 0.5 dB of the cable check.** It only warns. On a 70 V line the planner does not judge damping.

## Why 70 V needs less copper

Power is voltage times current. At a higher voltage, the same power needs less current, and the cable turns *current² × resistance* into heat.
60 W need 2.74 A at 8 ohm, but only 0.85 A at 70.7 V. That is 3.2 times less current, and about a tenth of the cable loss.

`--compare` puts both on the same cable. Four speakers, 50 m, 14 AWG, once with 15 W taps and once with 8 ohm in series-parallel, which is the
kindest usual low-Z wiring. The whole report:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --compare --speakers 4 --speaker-ohm 8 --wiring series-parallel; echo "exit status: $?"
```

```text
Preset: three-bay-patio-driveway-70v - Three bays, patio and driveway: six 15 W taps on a 50 m line
Changed by options: --speakers, --speaker-ohm, --wiring
Mode: compare

Same for both: 4 speaker(s), 50 m one way, 14 AWG copper, 120 W amplifier
70v: 15 W taps, high-pass 60 Hz
low-z: 8 ohm speakers, series-parallel, amplifier rated down to 4 ohm

                                       70v           low-z
  Load impedance                83.308 ohm       8.000 ohm
  Cable resistance              0.8286 ohm      0.8286 ohm
  Cable insertion loss            0.086 dB        0.856 dB
  Cable loss check                    PASS            WARN
  Amplifier load check                PASS            PASS
  Power per speaker                 14.7 W          27.2 W
  Status of the mode                  PASS            WARN

Checks of 70v:
  [PASS] tap_headroom: 60 W of taps are 50.00 % of the 120 W amplifier; at least 20 % are in reserve.
  [PASS] transformer_hpf: The high-pass at 60 Hz keeps sub-bass out of the transformers.
  [PASS] cable_loss: The cable costs 0.086 dB, at most 0.5 dB.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Checks of low-z:
  [PASS] amp_load: The load of 8 ohm is not below the 4 ohm the amplifier is rated for.
  [WARN] damping_factor: The cable limits the damping factor to 9.7, below 20: the bass gets looser.
  [WARN] cable_loss: The cable costs 0.856 dB, more than 0.5 dB; a thicker or shorter cable is better.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

Better: 70v. 70v is PASS and low-z is WARN.

CamillaDSP sample (cut-only, not applied):
  # Sample high-pass: 70 V transformer protection, never below 60 Hz.
  # Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.
  # Set the channels to those that feed this zone, and keep the limiter as the last step.
  filters:
    zone_highpass:
      type: Biquad
      parameters:
        type: Highpass
        freq: 60.0
        q: 0.7071
  pipeline:
    - type: Filter
      channels: [0, 1]
      names: [zone_highpass]

EQ: Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.
Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Note: The status is that of the better mode; it is FAIL only if neither mode can be used.
Safety: Read-only: nothing was played, written or applied. A 70 V line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the local electrical code.
Status: PASS
exit status: 0
```

The same cable costs **0.856 dB at 8 ohm and 0.086 dB at 70 V**. All six speakers of the three-bay preset, with 8 ohm in parallel instead of 70 V, are
hopeless. An excerpt:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --compare | sed -n '/^Same for both/,/Status of the mode/p; /^Better:/p'
```

```text
Same for both: 6 speaker(s), 50 m one way, 14 AWG copper, 120 W amplifier
70v: 15 W taps, high-pass 60 Hz
low-z: 8 ohm speakers, parallel, amplifier rated down to 4 ohm

                                       70v           low-z
  Load impedance                55.539 ohm       1.333 ohm
  Cable resistance              0.8286 ohm      0.8286 ohm
  Cable insertion loss            0.129 dB        4.198 dB
  Cable loss check                    PASS            FAIL
  Amplifier load check                PASS            FAIL
  Power per speaker                 14.6 W          12.3 W
  Status of the mode                  PASS            FAIL
Better: 70v. 70v is PASS and low-z is FAIL.
```

Now the question of the copper. The same four speakers on 50 m, with every gauge that the planner knows:

```sh
python3 - <<'PY'
import json, subprocess, sys

print('AWG  70 V line         8 ohm, series-parallel  2 ohm, parallel')
for awg in ('10', '12', '14', '16', '18', '20'):
    cells = []
    for mode, wiring in (('70v', 'parallel'), ('low-z', 'series-parallel'), ('low-z', 'parallel')):
        run = subprocess.run([sys.executable, 'examples/constant-voltage/plan_70v_wiring.py', '--mode', mode, '--speakers', '4',
                              '--speaker-ohm', '8', '--wiring', wiring, '--awg', awg, '--json'], capture_output=True, text=True)
        plan = json.loads(run.stdout)
        cells.append(f"{plan['computed']['cable_loss_db']:.3f} dB  {plan['status']}")
    print(f'{awg:>3}  {cells[0]:<16}  {cells[1]:<22}  {cells[2]}')
PY
```

```text
AWG  70 V line         8 ohm, series-parallel  2 ohm, parallel
 10  0.034 dB  PASS    0.349 dB  PASS          1.318 dB  FAIL
 12  0.054 dB  PASS    0.548 dB  WARN          2.011 dB  FAIL
 14  0.086 dB  PASS    0.856 dB  WARN          3.011 dB  FAIL
 16  0.136 dB  PASS    1.324 dB  FAIL          4.394 dB  FAIL
 18  0.216 dB  PASS    2.020 dB  FAIL          6.224 dB  FAIL
 20  0.341 dB  PASS    3.024 dB  FAIL          8.516 dB  FAIL
```

- **At 8 ohm, only 10 AWG passes** at 50 m. That is thick, stiff, expensive, and does not fit many speaker terminals.
- **At 2 ohm nothing passes.** The load is below the 4 ohm of the amplifier, and even 10 AWG loses more than 1 dB.
- **At 70 V every gauge passes the loss check.** In practice take 16 or 14 AWG: thin cable breaks more easily, and leaves nothing for more
  speakers.

### Read a comparison with care

- **It is not a contest of loudness.** `Power per speaker` differs, because the tap limits the 70 V speaker while low-Z shares the full
  amplifier rating. The low-Z figure means nothing if `amp_load` fails: that amplifier may shut down first.
- **`Better` prefers the better status, and then the lower cable loss.** 70 V nearly always wins the second point, even on a short run where
  low-Z is the sensible choice. For the two-bay shop it says `70v`, for a difference of 0.2 dB that nobody hears.
- **It ignores** bass, sound quality, the price of transformers and what you already own.
- **Its status is that of the better mode.** `PASS` does not mean that both can be used.

## The mandatory high-pass

**Every 70 V line needs a high-pass at 60 to 80 Hz before the amplifier.** This is not about taste:

1. Each speaker on the line has a small transformer with an iron core. The core can carry only so much magnetic flux.
2. At the same voltage, **half the frequency needs twice the flux**. A 30 Hz tone asks for twice as much as one of 60 Hz.
3. When the core is full, it *saturates*: the transformer stops behaving like one and becomes nearly a short circuit. The sound distorts,
   the current shoots up, and the amplifier overheats, trips or is damaged.
4. All transformers on the line hear the same bass note, so they do it together.

A lower tap does not help, because the voltage on the line stays the same. Neither does a larger amplifier. Filter the bass out instead:

| High-pass | Status here |
|---|---|
| 60 Hz and above | `PASS`. 60 to 80 Hz is the usual range; above that the sound gets thinner |
| 50 Hz to below 60 Hz | `WARN` |
| Below 50 Hz, or none | `FAIL` |

```sh
for hz in 80 60 59 50 49 0; do
  python3 examples/constant-voltage/plan_70v_wiring.py --hpf-hz $hz | grep ' transformer_hpf:'
done
```

```text
  [PASS] transformer_hpf: The high-pass at 80 Hz keeps sub-bass out of the transformers.
  [PASS] transformer_hpf: The high-pass at 60 Hz keeps sub-bass out of the transformers.
  [WARN] transformer_hpf: The high-pass at 59 Hz is marginal; 60 Hz or above is recommended.
  [WARN] transformer_hpf: The high-pass at 50 Hz is marginal; 60 Hz or above is recommended.
  [FAIL] transformer_hpf: The high-pass at 49 Hz is below 50 Hz. Sub-bass saturates the 70 V transformer cores and overheats the amplifier; set 60 Hz or above.
  [FAIL] transformer_hpf: There is no high-pass. Sub-bass saturates the 70 V transformer cores and overheats the amplifier; set one at 60 Hz or above.
```

### The CamillaDSP snippet

Every report contains a sample high-pass for CamillaDSP. This excerpt is from the preset with the 55 Hz high-pass:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset three-bay-70v-hpf-55hz | sed -n '/^CamillaDSP/,/^EQ:/p'
```

```text
CamillaDSP sample (cut-only, not applied):
  # Sample high-pass: 70 V transformer protection, never below 60 Hz.
  # Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.
  # Set the channels to those that feed this zone, and keep the limiter as the last step.
  filters:
    zone_highpass:
      type: Biquad
      parameters:
        type: Highpass
        freq: 60.0
        q: 0.7071
  pipeline:
    - type: Filter
      channels: [0, 1]
      names: [zone_highpass]

EQ: Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.
```

- **It says 60 Hz although the plan says 55.** For 70 V the snippet never goes lower, not even for a plan without any high-pass. The plan is
  still judged by its own value.
- **It is cut-only.** A `Highpass` has no gain. Do not add a bass boost behind it to win the bass back: that pushes the very frequencies that the
  transformers cannot take.
- **It is a sample, not a whole configuration.** It has no devices and **no limiter**. Set `channels` to those that feed the line, and keep your
  limiter as the last step.
- **It is for a CamillaDSP of your own.** The Garage Audio worker [builds its configuration itself](safety-invariants.md#limiter-headroom-and-cuts)
  and accepts none from outside. Many 70 V amplifiers have a high-pass switch: that works too.
- **Put it before the amplifier**, and let no other source go around it. A filter in the speaker comes after the transformer and is too late.

### What the filter does to the flux

The snippet is a second-order filter, 12 dB per octave. This calculates the ideal response, and the flux compared with a full 70.7 V tone at 60 Hz:

```sh
python3 - <<'PY'
from math import log10, sqrt

corner = 60
print('tone    filter    flux without  flux with')
for hz in (20, 30, 40, 60, 80):
    ratio = (hz / corner) ** 2
    gain = ratio / sqrt(1 + ratio ** 2)         # second order, q = 0.7071
    print(f'{hz:>2} Hz  {20 * log10(gain):>6.1f} dB  {corner / hz:>12.2f}  {gain * corner / hz:>9.2f}')
PY
```

```text
tone    filter    flux without  flux with
20 Hz   -19.1 dB          3.00       0.33
30 Hz   -12.3 dB          2.00       0.49
40 Hz    -7.8 dB          1.50       0.61
60 Hz    -3.0 dB          1.00       0.71
80 Hz    -1.2 dB          0.75       0.65
```

Without the filter the flux triples at 20 Hz. With it, it stays below that of the 60 Hz tone at every frequency. **A gentler filter protects less**, and the planner does
not know the slope of yours: it judges only the corner frequency that you type. If your transformers are not rated for full power at 60 Hz, choose
a higher corner.

## Low-Z wiring

```text
parallel                 series                    series-parallel, two branches

(+)--+------+            (+)---[ + A - ]--+        (+)--+--[ + A - ]--[ + B - ]--+
     |+     |+                            |             |                        |
     A      B            (-)---[ - B + ]--+             +--[ + C - ]--[ + D - ]--+
     |-     |-                                                                   |
(-)--+------+                                      (-)---------------------------+

impedance goes DOWN      impedance goes UP         four equal speakers: that of one
```

What four speakers make, on one channel:

| Speakers | Parallel | Series-parallel | Series |
|---|---|---|---|
| Four of 4 ohm | 1 ohm | 4 ohm | 16 ohm |
| Four of 8 ohm | 2 ohm | 8 ohm | 32 ohm |
| Four of 16 ohm | 4 ohm | 16 ohm | 64 ohm |

- **Parallel** is the simplest, and if one speaker breaks and stops conducting, the others play on. But the load drops fast: check it before you add one.
- **Series** is safe for the amplifier, but gives little power. If one speaker breaks, all go silent. Use it only with identical speakers.
- **Series-parallel** is the usual way to put four equal speakers on one channel. Use four of the same model.
- **70 V speakers are always in parallel**, all with the same polarity. The transformers take care of the load.

### The smallest load of the amplifier

An amplifier sets a voltage, and the load decides the current. Half the impedance draws twice the current, and the amplifier has to supply it. Below its
rated minimum it overheats, shuts down or fails. **A load above the minimum is fine**: the amplifier just delivers less power.

- Look for "minimum load" on the back or in the manual, and pass it as `--amp-min-ohm`.
- **A bridged amplifier has a higher minimum**, often 8 ohm where each channel alone can drive 4.
- The resistance of the cable does not count as protection.

### Leave room for the dip

**The planner uses the nominal impedance from the label.** Real speakers dip below it, down to about 80 % for one that is honestly labelled. The
[amplifier matching guide](amp-matching-and-speaker-load.md#nominal-is-not-the-minimum) counts that dip, so it is stricter here: it takes a
4 ohm load for 3.2 ohm, and fails it on an amplifier for 4 ohm.

To get the same margin in this planner, divide the rating of the amplifier by 0.8. For a 4 ohm amplifier, that is 5 ohm:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset two-bay-shop-4x16ohm-parallel --amp-min-ohm 5 |
  grep -E ' amp_load:|^Status:'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [FAIL] amp_load: The load of 4 ohm is below the 5 ohm the amplifier is rated for: it can overheat or shut down. Use another wiring, other speakers or a 70 V line.
Status: FAIL
exit status: 1
```

The two-bay preset passes with nominal values and fails with the dip. Use the lowest impedance in the data sheet of your speaker if you have it.

## Garage Audio safety bounds

These limits apply to both modes. They do not depend on the wiring:

| Bound | Limit | In the planner |
|---|---|---|
| Limiter, `limiter_dbfs` | -12.0 to -0.1 dBFS | `FAIL` outside. The presets use -1 |
| Play cap | At most 240 minutes | `FAIL` above. The presets use 120 |
| EQ, `gain_db` | At most 0.0: cut only | Not an input. The planner only reminds you, and its snippet has no gain |

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --limiter-dbfs 0 --play-cap-min 300 |
  grep -E ' limiter:| play_cap:|^Status:'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
  [FAIL] limiter: The limiter at 0 dBFS is outside -12.0 to -0.1 dBFS.
  [FAIL] play_cap: The play cap of 300 minutes is above the 240 minute limit.
Status: FAIL
exit status: 1
```

- **Why a limiter:** a clipped signal is hard on tweeters and on the amplifier. The limiter only stops the digital peaks: with too much gain, the
  amplifier can still clip. See [gain staging](gain-staging-and-limiter-guide.md).
- **Why a play cap:** a forgotten system does not play all night, for the neighbors or into hot voice coils.
- **Why cut-only:** 3 dB of boost ask for twice the power. On a full line there is none left.

The planner only judges the numbers that you type. It sets neither a limiter nor a timer. The [safety invariants](safety-invariants.md) say where Garage
Audio itself enforces them.

## When it does not pass

### WARN: too little in reserve

The carport takes 90 W from a 100 W amplifier. The whole report:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset carport-70v-tight-headroom; echo "exit status: $?"
```

```text
Preset: carport-70v-tight-headroom - Carport: the taps take 90 % of the amplifier
Mode: 70v

  Speakers                     6
  Tap per speaker              15 W
  Sum of the taps              90 W
  Amplifier rating             100 W
  Amplifier utilization        90.0 %
  Amplifier for 20 % reserve   112.5 W
  Load impedance               55.539 ohm
  Cable                        30 m one way, 14 AWG copper
  Cable resistance             0.4972 ohm there and back
  Cable insertion loss         0.077 dB
  Thinnest good cable          20 AWG
  Power per speaker            14.7 W
  High-pass                    60 Hz
  Limiter                      -1 dBFS
  Play cap                     120 minutes

Checks:
  [WARN] tap_headroom: 90 W of taps are 90.00 % of the 100 W amplifier; keep them at or below 80 %, which is 80 W.
  [PASS] transformer_hpf: The high-pass at 60 Hz keeps sub-bass out of the transformers.
  [PASS] cable_loss: The cable costs 0.077 dB, at most 0.5 dB.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

CamillaDSP sample (cut-only, not applied):
  # Sample high-pass: 70 V transformer protection, never below 60 Hz.
  # Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.
  # Set the channels to those that feed this zone, and keep the limiter as the last step.
  filters:
    zone_highpass:
      type: Biquad
      parameters:
        type: Highpass
        freq: 60.0
        q: 0.7071
  pipeline:
    - type: Filter
      channels: [0, 1]
      names: [zone_highpass]

EQ: Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.
Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Safety: Read-only: nothing was played, written or applied. A 70 V line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the local electrical code.
Status: WARN
exit status: 0
```

**A `WARN` has exit status 0.** It works, but there is a better way. The other two, as excerpts:

```sh
for name in three-bay-70v-hpf-55hz detached-shop-long-low-z; do
  python3 examples/constant-voltage/plan_70v_wiring.py --preset $name | grep -E '^Preset:|WARN'
done
```

```text
Preset: three-bay-70v-hpf-55hz - Three bays: high-pass at 55 Hz, below the recommended 60 Hz
  [WARN] transformer_hpf: The high-pass at 55 Hz is marginal; 60 Hz or above is recommended.
Status: WARN
Preset: detached-shop-long-low-z - Detached workshop: one 8 ohm speaker on a long, thin low-impedance run
  [WARN] damping_factor: The cable limits the damping factor to 10.1, below 20: the bass gets looser.
  [WARN] cable_loss: The cable costs 0.818 dB, more than 0.5 dB; a thicker or shorter cable is better.
Status: WARN
```

### FAIL: no high-pass

Taps, cable and limiter are all fine. The missing filter alone decides. The whole report:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset detached-workshop-70v-no-hpf; echo "exit status: $?"
```

```text
Preset: detached-workshop-70v-no-hpf - What not to do: a 70 V line without a high-pass
Mode: 70v

  Speakers                     4
  Tap per speaker              20 W
  Sum of the taps              80 W
  Amplifier rating             120 W
  Amplifier utilization        66.7 %
  Amplifier for 20 % reserve   100.0 W
  Load impedance               62.481 ohm
  Cable                        60 m one way, 14 AWG copper
  Cable resistance             0.9943 ohm there and back
  Cable insertion loss         0.137 dB
  Thinnest good cable          18 AWG
  Power per speaker            19.4 W
  High-pass                    none
  Limiter                      -1 dBFS
  Play cap                     120 minutes

Checks:
  [PASS] tap_headroom: 80 W of taps are 66.67 % of the 120 W amplifier; at least 20 % are in reserve.
  [FAIL] transformer_hpf: There is no high-pass. Sub-bass saturates the 70 V transformer cores and overheats the amplifier; set one at 60 Hz or above.
  [PASS] cable_loss: The cable costs 0.137 dB, at most 0.5 dB.
  [PASS] limiter: The limiter at -1 dBFS is within -12.0 to -0.1 dBFS.
  [PASS] play_cap: The play cap of 120 minutes is within the 240 minute limit.

CamillaDSP sample (cut-only, not applied):
  # Sample high-pass: 70 V transformer protection, never below 60 Hz.
  # Cut-only: a Highpass has no gain. Keep gain_db <= 0.0 in every filter you add.
  # Set the channels to those that feed this zone, and keep the limiter as the last step.
  filters:
    zone_highpass:
      type: Biquad
      parameters:
        type: Highpass
        freq: 60.0
        q: 0.7071
  pipeline:
    - type: Filter
      channels: [0, 1]
      names: [zone_highpass]

EQ: Cut-only EQ: use gain_db <= 0.0 only. A boost takes amplifier headroom and drives transformers and speakers.
Note: The values of the presets are made-up, illustrative examples; use those of your own system.
Safety: Read-only: nothing was played, written or applied. A 70 V line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and follow the local electrical code.
Status: FAIL
exit status: 1
```

### FAIL: too many watts, or too few ohms

Two ways to overload an amplifier, one for each kind of wiring. These are excerpts:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset workshop-70v-overloaded-taps |
  grep -E '^Preset:|FAIL'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Preset: workshop-70v-overloaded-taps - What not to do: 240 W of taps on a 200 W amplifier
  [FAIL] tap_headroom: 240 W of taps are 120.00 % of the 200 W amplifier: it is overloaded. Use lower taps, fewer speakers or an amplifier of at least 300 W.
Status: FAIL
exit status: 1
```

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --preset four-4ohm-parallel-overload |
  grep -E '^Preset:|Load impedance|FAIL'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Preset: four-4ohm-parallel-overload - What not to do: four 4 ohm speakers in parallel on an amplifier rated down to 2 ohm
  Load impedance               1.000 ohm
  [FAIL] amp_load: The load of 1 ohm is below the 2 ohm the amplifier is rated for: it can overheat or shut down. Use another wiring, other speakers or a 70 V line.
Status: FAIL
exit status: 1
```

### Repair them

One changed value is enough for each of these plans. The last column is the new status:

```sh
repair() {
  printf '%-29s %-25s ' "$1" "${*:2}"
  python3 examples/constant-voltage/plan_70v_wiring.py --preset "$@" | tail -n 1
}
repair carport-70v-tight-headroom --tap-w 10
repair three-bay-70v-hpf-55hz --hpf-hz 60
repair detached-shop-long-low-z --awg 12
repair workshop-70v-overloaded-taps --tap-w 15
repair detached-workshop-70v-no-hpf --hpf-hz 60
repair four-4ohm-parallel-overload --wiring series-parallel
```

```text
carport-70v-tight-headroom    --tap-w 10                Status: PASS
three-bay-70v-hpf-55hz        --hpf-hz 60               Status: PASS
detached-shop-long-low-z      --awg 12                  Status: PASS
workshop-70v-overloaded-taps  --tap-w 15                Status: PASS
detached-workshop-70v-no-hpf  --hpf-hz 60               Status: PASS
four-4ohm-parallel-overload   --wiring series-parallel  Status: PASS
```

Half the tap makes a speaker only 3 dB quieter, so a smaller tap is often the cheapest repair.

### Invalid input: exit status 2

A value that cannot be planned gives **one line that starts with `error:`** on stderr, no report, and exit status 2:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --awg 24; echo "exit status: $?"
```

```text
error: argument --awg: must be one of 10, 12, 14, 16, 18, 20 AWG
exit status: 2
```

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --mode low-z --speakers 3 --wiring series-parallel; echo "exit status: $?"
```

```text
error: --wiring series-parallel: needs an even number of speakers, 2 or more, and not 3, because it has two equal branches in parallel
exit status: 2
```

## Reference

### Presets

| Preset | Mode | Expected status | Exit status |
|---|---|---|---|
| `two-bay-shop-4x16ohm-parallel` | low-z | `PASS` | 0 |
| `three-bay-patio-driveway-70v` (default) | 70v | `PASS` | 0 |
| `outdoor-eave-patio-70v` | 70v | `PASS` | 0 |
| `series-parallel-4x8ohm` | low-z | `PASS` | 0 |
| `carport-70v-tight-headroom` | 70v | `WARN`: 90 % of the amplifier | 0 |
| `three-bay-70v-hpf-55hz` | 70v | `WARN`: high-pass at 55 Hz | 0 |
| `detached-shop-long-low-z` | low-z | `WARN`: cable loss and damping | 0 |
| `workshop-70v-overloaded-taps` | 70v | `FAIL`: 120 % of the amplifier | 1 |
| `detached-workshop-70v-no-hpf` | 70v | `FAIL`: no high-pass | 1 |
| `four-4ohm-parallel-overload` | low-z | `FAIL`: 1 ohm on an amplifier for 2 ohm | 1 |

`--all` runs them all. **It ends with `FAIL` on purpose**, because three presets show what not to do. An excerpt:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --all | grep -E '^Preset:|^All presets|^Status:'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Preset: two-bay-shop-4x16ohm-parallel - Two-bay shop: four 16 ohm speakers in parallel on a short run
Status: PASS
Preset: three-bay-patio-driveway-70v - Three bays, patio and driveway: six 15 W taps on a 50 m line
Status: PASS
Preset: outdoor-eave-patio-70v - Eave and patio zone: four 10 W taps on a 35 m line
Status: PASS
Preset: series-parallel-4x8ohm - One large bay: two parallel branches with two 8 ohm speakers in series each
Status: PASS
Preset: carport-70v-tight-headroom - Carport: the taps take 90 % of the amplifier
Status: WARN
Preset: three-bay-70v-hpf-55hz - Three bays: high-pass at 55 Hz, below the recommended 60 Hz
Status: WARN
Preset: detached-shop-long-low-z - Detached workshop: one 8 ohm speaker on a long, thin low-impedance run
Status: WARN
Preset: workshop-70v-overloaded-taps - What not to do: 240 W of taps on a 200 W amplifier
Status: FAIL
Preset: detached-workshop-70v-no-hpf - What not to do: a 70 V line without a high-pass
Status: FAIL
Preset: four-4ohm-parallel-overload - What not to do: four 4 ohm speakers in parallel on an amplifier rated down to 2 ohm
Status: FAIL
All presets, the worst status counts.
Status: FAIL
exit status: 1
```

### Options

| Option | Mode | Meaning |
|---|---|---|
| `--preset NAME`, `--all`, `--list-presets` | | Where to start from; only one of them |
| `--compare` | | Both modes side by side |
| `--json`, `--format {text,json}` | | Output format |
| `--mode {70v,low-z}` | | Kind of wiring |
| `--speakers N` | both | 1 to 100 |
| `--amp-watts W` | both | Rating of the amplifier channel, 1 to 20000 W |
| `--run-length-m M` | both | Cable length one way, 0.1 to 2000 m |
| `--awg AWG` | both | 10, 12, 14, 16, 18 or 20 |
| `--tap-w W` | 70v | Tap of every speaker, 0.1 to 1000 W |
| `--hpf-hz HZ`, `--no-hpf` | both, judged for 70v only | 1 to 1000 Hz; 0 is the same as `--no-hpf` |
| `--speaker-ohm OHM` | low-z | Nominal impedance: 4, 8 or 16 |
| `--wiring {direct,single,parallel,series,series-parallel}` | low-z | `single` is the same as `direct` |
| `--amp-min-ohm OHM` | low-z | Smallest load of the amplifier, 0.5 to 100 ohm |
| `--limiter-dbfs DBFS` | both | Any number; outside -12.0 to -0.1 is a `FAIL` |
| `--play-cap-min MINUTES` | both | From 0.1; above 240 is a `FAIL` |

An option of the other mode is not an error. The report has a note such as `Not used in the mode low-z: --tap-w.`

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`. With `--all`: at least one preset fails. With `--compare`: neither mode can be used |
| 2 | Invalid input: one line on stderr, no report |

**A script that has to notice a `WARN` must read the status**, not the exit status.

### JSON

`--json` has the same content for programs: `inputs`, `computed`, `checks`, `camilladsp`, `safety` and `notes`. `applied` is always `false`. This prints a part of it:

```sh
python3 examples/constant-voltage/plan_70v_wiring.py --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
print(json.dumps({key: report[key] for key in ("preset", "mode", "status", "exit_code", "applied", "computed")}, indent=2))'
```

```text
{
  "preset": "three-bay-patio-driveway-70v",
  "mode": "70v",
  "status": "PASS",
  "exit_code": 0,
  "applied": false,
  "computed": {
    "load_impedance_ohm": 55.538778,
    "cable_resistance_ohm": 0.8286,
    "cable_loss_db": 0.12863,
    "total_tap_w": 90.0,
    "amp_utilization_pct": 75.0,
    "recommended_amp_w": 112.5,
    "power_per_speaker_w": 14.562242,
    "thinnest_good_awg": 18
  }
}
```

With `--compare` the two plans are in `plans`, with `better` and `reason` beside them. With `--all` the reports are in `presets`.

## Planner limits

**The planner judges the values that you type, and nothing else.** It does not see your wiring.

What it assumes about the line:

- **All speakers are at the far end of one cable.** Speakers spread along the line lose less, so this is the worst case. A line with several branches is not
  modelled: enter the longest path.
- **All speakers are equal**, with the same tap or the same impedance. For mixed taps, enter the average: the sum, the line impedance and the loss of
  the cable are then right, but not the power of each speaker.
- **70.7 V only.** For a 100 V line use the [outdoor planner](outdoor-patio-and-70v-guide.md#run-the-planner). Mind that a tap marked for 70 V takes twice the
  power there.
- **Copper at 20 °C, from a table.** Hot cable has more resistance, about 4 % for every 10 °C. The table does not consider stranding or bad joints. Copper-clad
  aluminum (CCA) has about 1.6 times the resistance, and there is no option for it.
- **Resistance only.** No inductance or capacitance of the cable.

What it leaves out:

- **The transformers themselves**: their insertion loss, often about 1 dB, their frequency response, and the frequency at which they saturate. Their data sheet
  decides.
- **The impedance curve of the speakers.** It uses the [nominal value](#leave-room-for-the-dip).
- **The output impedance of the amplifier**, which lowers the real damping factor.
- **The slope of your high-pass, and whether it is switched on.** There is also no upper limit: 500 Hz is a `PASS`, and sounds terrible.
- **Whether the amplifier has a 70 V output**, and whether its rating holds for that output, for all channels or for long.
- **Mixed wiring.** It cannot see an 8 ohm speaker on your 70 V line.
- **What the speaker can take.** `Power per speaker` is not compared with its rating. For low-Z it is a rough estimate that assumes the full rating
  into any load.
- **Loudness, coverage and neighbors.** There is no SPL here.
- **Electrical code, cable jackets, fire, weather, lightning and mounting.** A `PASS` is no permit.

**The presets are made up.** Do not copy one because it says `PASS`.

## Run the tests

```sh
python3 -m unittest discover -s examples/constant-voltage -p 'test_*.py'
```

They need only the standard library, no network and no audio device.

## See also

- [Outdoor patio, driveway and 70V audio](outdoor-patio-and-70v-guide.md): coverage, neighbors, weather, and 100 V lines
- [Speaker cabling and passive crossovers](passive-crossover-and-cabling-guide.md): wire gauge, CCA, walls and conduits
- [Amplifier matching and speaker load](amp-matching-and-speaker-load.md): impedance dips, power and heat
- [Outdoor zone advisor](../outdoor-zone-advisor.md) and [cabling advisor](../cabling-advisor.md): the resistance table and the loss limits that this
  planner uses
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md#pre-power-on-checklist): the checklist before the first switch-on
- [Gain staging and the limiter](gain-staging-and-limiter-guide.md): the level before the amplifier
- [Speaker mounting and vibration safety](speaker-mounting-and-vibration-safety.md): anchors and safety cables
- [Safety invariants](safety-invariants.md): every hard limit and where it is enforced
