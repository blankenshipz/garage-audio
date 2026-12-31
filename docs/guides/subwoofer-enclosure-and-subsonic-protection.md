# Subwoofer enclosures and subsonic protection

How to choose between a sealed and a ported subwoofer for a garage, how to tune the cabinet, and how to keep the cone alive. A small script
checks the cabinet and the high-pass filter that protects it.

> **The one rule: a ported subwoofer never plays without a subsonic high-pass filter.** Below the tuning of its port nothing holds the cone,
> and it can be damaged at moderate power.

> **Status:** all numbers are calculated for classes of drivers with plausible values, not for products. **Nothing on this page was measured,
> played on speakers or loaded into CamillaDSP.** Use the values of your real driver before you cut wood.

| You want to | Go to |
|---|---|
| Choose a cabinet | [Sealed or ported](#sealed-or-ported) |
| Size a sealed box | [Sealed cabinets](#sealed-cabinets) |
| Know why a ported sub needs a filter | [Why a ported sub unloads](#why-a-ported-sub-unloads) |
| Avoid port noise | [Port size and chuffing](#port-size-and-chuffing) |
| Set the filter in CamillaDSP | [Wire the subsonic filter](#wire-the-subsonic-filter) |
| Check a cabinet | [Run the verifier](#run-the-verifier) |
| See a FAIL and a refusal | [When it says no](#when-it-says-no) |

Files: [`verify_sub_enclosure.py`](../../examples/subwoofer-box/verify_sub_enclosure.py), standard library only, and
[its tests](../../examples/subwoofer-box/test_sub_enclosure.py). The script opens no audio device, uses no network and writes nothing. The
cabinet is judged by the [enclosure advisor](../enclosure-advisor.md), and the filter of a ported one also by the
[DSP linter](../dsp-linter.md).

## Safety first

- **Set the subsonic filter before a ported cabinet gets any power.** That includes the first test tone and the first sweep.
- **Lint the configuration, then connect the amplifier.** Work through the
  [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist).
- **Amplifiers go on last and off first.** A thump from a DAC or a host that starts does not pass through the DSP, so no filter there stops it.
- **Start quietly.** Raise the level slowly and listen. Clacking, flapping or a harsh edge on low notes means: turn it down at once.
- **Measure.** The impedance of the finished cabinet shows the real tuning. Set the filter for that one, not for the one on paper.
- **A limiter is no substitute.** It caps the peaks at every frequency alike and does not know where the port stops working. You need both.

## Sealed or ported

| | Sealed | Ported |
|---|---|---|
| What holds the cone | The air in the box, at every low frequency | The air in the port, but only around the tuning and above |
| Roll-off | 12 dB per octave below the resonance | 24 dB per octave below the tuning |
| Size | Smaller | Larger, and the port takes room too |
| Low bass | Falls early, but gently | Goes deeper, then falls fast |
| Port noise | None | Possible at high power |
| Subsonic filter | Not required | **Mandatory** |
| Building errors | Forgiving | The length of the port decides the tuning |

These are the two cabinets of the script, both at 100 W, so add `--power-watts 100` for the sealed one:

| Preset | Net volume | f3 | Peak excursion | Port air velocity | Safe up to | Verdict |
|---|---|---|---|---|---|---|
| `sealed-12in-garage` | 40.86 liters | 44 Hz | 8.39 of 14 mm | No port | 278.73 W | `PASS` |
| `ported-15in-protected` | 147.43 liters | 24.83 Hz | 5.6 of 14 mm | 14.77 m/s | 286.5 W | `PASS` |
| `ported-15in-unprotected` | 147.43 liters | 24.83 Hz | **24.38 of 14 mm** | 16.68 m/s | **37.52 W** | `FAIL` |

- **The filter makes the difference, not the wood.** The last two rows are the same cabinet. Without the filter the cone would have to move
  1.7 times its `xmax`, and the safe power falls from 286.5 to 37.52 W, for a driver rated at 400 W.
- **The limit is a different one.** The sealed cabinet runs out of excursion first, the protected ported one out of port.
- The drivers differ too, 12 and 15 inch. So this compares two typical subs, not only two kinds of cabinet.

**For a garage:** take sealed if space is short, if you do not want to depend on a filter, or if this is your first cabinet. Take ported if you
have the room, want the lowest octave, and control the DSP in front of it. Never take ported if the sub can be fed past the DSP, for example
through a second input of its amplifier, unless that amplifier has its own subsonic filter.

## Sealed cabinets

The air in the box is a spring. A smaller box is a stiffer spring, which raises the resonance and the Q of the driver by the same factor:

```text
fc  = fs  * sqrt(Vas / Vb + 1)        resonance in the box
Qtc = Qts * sqrt(Vas / Vb + 1)        Q in the box
f3                                    where the response is 3 dB down
```

**A Qtc of 0.707 is the default of the advisor.** It is called Butterworth: flat, with the lowest f3 that has no peak. A higher Qtc gives a
smaller box with a hump in the bass. **Above 1.0 the advisor warns that it sounds boomy.** For the 12 inch driver of the preset, with
`--box-liters`:

| Net volume | Qtc | fc | f3 | Peak excursion at 75 W | Verdict |
|---|---|---|---|---|---|
| 10 liters | 1.191 | 74.08 Hz | 54.64 Hz | 3.37 mm | `WARN`: boomy, and the driver does not fit on the front |
| 20 liters | 0.9 | 56 Hz | 46.45 Hz | 4.86 mm | `PASS` |
| 30 liters | 0.779 | 48.5 Hz | 44.41 Hz | 6.08 mm | `PASS` |
| **40.86 liters** | **0.707** | **43.99 Hz** | **44 Hz** | **7.27 mm** | `PASS` |
| 60 liters | 0.636 | 39.6 Hz | 44.48 Hz | 8.83 mm | `PASS` |
| 100 liters | 0.569 | 35.42 Hz | 45.92 Hz | 10.74 mm | `PASS` |

A bigger box than that for 0.707 does not lower f3. It only lets the cone move further, so less power is safe.

**The roll-off is gentle, and the room helps.** Below its resonance a sealed cabinet falls by 12 dB per octave. In a closed room, the lowest
bass gets a lift, called room gain, which works against this fall. So a sealed sub often reaches lower indoors than its f3 says. How much
depends on the size of the garage and on how tight it is, and an open bay door takes most of it away. **The advisor leaves the room out**, and
its f3 is the anechoic figure. This page therefore gives no number for it: [measure](measurement-walkthrough.md) with the door as you listen.

**A sealed sub is not indestructible.** Its cone moves furthest at the very bottom too, but the travel levels off there instead of running
away. The preset stays within `xmax` up to 278.73 W. A subsonic filter is optional; the
[2.1 starter profile](starter-dsp-profiles.md#21-bookshelf-sealed-sub) has one at 20 Hz.

## Why a ported sub unloads

The air in the port is a mass, and the air in the box is a spring. Together they resonate at the tuning, `Fb`:

- **At Fb** the port makes most of the sound. The pressure in the box holds the cone almost still.
- **Above Fb** the cone takes over again, still held by the air in the box.
- **Below Fb** the air simply slides in and out of the port. No pressure builds up, so nothing but the suspension of the driver holds the
  cone. This is called **unloading**. The excursion rises sharply, while the sound of the port cancels that of the cone, so you **hear less
  and the cone moves more**.

The travel at 100 W without any filter shows both sides. The ported cabinet is tuned to 23.8 Hz:

| Frequency | Sealed 12 inch | Ported 15 inch, no filter |
|---|---|---|
| Highest at any frequency | 8.39 mm | **24.38 mm**, far below the tuning |
| 20 Hz | 8.22 mm | 6.01 mm, and rising below |
| 25 Hz, next to the tuning | 7.99 mm | **2.51 mm** |
| 31.5 Hz | 7.47 mm | 5.27 mm |
| 40 Hz | 6.47 mm | 5.01 mm |

Around its tuning the ported cabinet has the best cone control of all, and far below it the worst. `xmax` is how far the cone can move one way
while the motor still controls it. Beyond that the sound distorts, and further on the voice coil hits the back of the motor or the suspension
tears. **This is bottoming out, and it needs no large amplifier:** here `xmax` is reached at 37.52 W.

Such signals are common. Record warp and rumble, a dropped microphone, wind, film effects, sine sweeps and switch-on thumps all reach below the
tuning, often without a sound that would warn you.

**The filter takes this away before the amplifier sees it.** It is a high-pass a little below the tuning:

| Filter over tuning | Enclosure advisor | At 23.8 Hz |
|---|---|---|
| Missing | Failure | |
| Below 0.65 | Failure: as good as missing | Below 15.47 Hz |
| 0.65 to 0.75 | Warning: low | 15.47 to 17.85 Hz |
| 0.75 to 0.85 | Good | 17.85 to 20.23 Hz |
| **0.8** | **Recommended** | **19 Hz** |
| Above 0.85 | Warning: takes away bass that the cabinet can play | Above 20.23 Hz |

A value exactly on a limit gets the better result. The [DSP linter](../dsp-linter.md#checks) has only the hard limit: its `SUBSONIC_SHARE` is
0.65 of the port tuning, the same as the failure of the advisor. So a filter at 16 Hz passes the linter and gets a warning from the advisor.
**Aim for 0.8 and use 0.65 only as an alarm.**

This is what the filter does to the cone at 100 W, with `--hpf-hz`:

| Filter | Over tuning | Peak excursion | Verdict |
|---|---|---|---|
| None | | 24.38 mm | `FAIL` |
| 12 Hz | 0.504 | 12.72 mm | `FAIL` |
| 15.5 Hz | 0.651 | 8.77 mm | `WARN` |
| 17.9 Hz | 0.752 | 6.49 mm | `PASS` |
| **19 Hz** | **0.798** | **5.6 mm** | `PASS` |
| 20 Hz | 0.84 | 5.39 mm | `PASS` |
| 22 Hz | 0.924 | 5.35 mm | `WARN` |

Above 0.85 there is almost nothing left to gain: the largest travel is then in the music band, and the filter only costs bass.

## Port size and chuffing

Air that moves too fast in a port makes noise, called chuffing, and the bass stops getting louder:

| Port air velocity | Verdict | What you hear |
|---|---|---|
| Up to 17 m/s | `PASS` | Quiet |
| Above 17 m/s | `WARN` | It can chuff |
| Above 25 m/s | `FAIL` | It chuffs loudly and compresses the bass |

The velocity rises with the square root of the power. The 125 mm port of the preset, with `--power-watts`:

| Power | Port air velocity | Peak excursion | Verdict |
|---|---|---|---|
| 50 W | 10.45 m/s | 3.96 mm | `PASS` |
| 100 W | 14.77 m/s | 5.6 mm | `PASS` |
| 200 W | 20.89 m/s | 7.91 mm | `WARN` |
| 300 W | 25.59 m/s | 9.69 mm | `FAIL` |

With the filter in place, the port gives up long before the cone does. **The subsonic filter does not cure chuffing:** the air moves fastest
near the tuning, which is above the filter. A larger port or less power does.

**A larger port has to be longer**, or the tuning rises. This is the trade for the same 147.43 liters, tuned to 23.8 Hz, at 200 W:

| Port | Length | Port air velocity | Verdict |
|---|---|---|---|
| 1 x 100 mm | 207.1 mm | 32.64 m/s | `FAIL`: too fast |
| 1 x 125 mm | 346.4 mm | 20.89 m/s | `WARN` |
| **1 x 150 mm** | **520.8 mm** | **14.51 m/s** | `PASS` |
| 1 x 200 mm | 974.7 mm | 8.16 m/s | `FAIL`: longer than the cabinet is deep |

- **The length you build decides the tuning.** For the 125 mm port, 300 instead of 346.4 mm gives 25.17 instead of 23.8 Hz.
- **Cut the port a little long**, measure the impedance, and shorten it. The minimum between the two peaks is the tuning.
- **Leave free space behind the inner end**, at least the radius of the port.
- **Flare both ends** if you can. That makes a port quieter in practice, but the limits of the advisor stay the same.

The script has no option for the port. Give your own to the advisor. These commands work in the root of the checkout,
without an installed `garage-audio`, and keep your files outside of it:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
work=$(mktemp -d)
echo '{"preset": "ported_sub_15in", "alignment": "ported", "port": {"port_diameter_mm": 150}, "input_power_watts": 200}' > "$work/my-sub.json"
garage-audio enclosure design "$work/my-sub.json"; echo $?
```

```text
Driver: ported_sub_15in
Cabinet: ported, 147.4 liters, tuned to 23.8 Hz, f3 24.8 Hz
Air in the port: 14.5 m/s
Subsonic high-pass filter: 19 Hz
Highest safe power: 400 W, for 115.0 dB at 1 m
Port: 1 x circular, 150 mm wide, 521 mm long
Inside: 436 x 544 x 697 mm (width x height x depth)
Cone excursion: 7.9 of 14 mm at 200 W
Verdict: PASS
Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and measure the impedance to confirm the tuning.
0
```

For a real driver, replace `preset` with a `driver` that has the values of its data sheet. The advisor lists
[the fields it needs](../enclosure-advisor.md#driver).

## Wire the subsonic filter

This is a complete CamillaDSP configuration for one ported sub tuned to 23.8 Hz, in the style of
[`21-bookshelf-sealed-sub.yml`](../../examples/dsp-profiles/21-bookshelf-sealed-sub.yml). Save it as `ported-sub.yml` in the
folder `$work` from above:

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"    # replace
    format: S32_LE
  playback:
    type: Alsa
    channels: 1                         # many interfaces need more
    device: "hw:PLAYBACK_PLACEHOLDER"   # replace
    format: S32_LE

filters:
  # MANDATORY for a ported sub: Butterworth, 24 dB/octave, 0.8 x the port tuning of 23.8 Hz
  sub_subsonic:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 19
      order: 4
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80
      order: 4

  # MANDATORY: keep it on every output, as the last filter.
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -0.5
      soft_clip: true

mixers:
  stereo_to_sub:
    channels:
      in: 2
      out: 1
    labels: [sub]
    mapping:
      # -6.02 dB each, so that the same bass in L and R adds up to 0 dB and not to +6 dB
      - dest: 0
        sources:
          - {channel: 0, gain: -6.02}
          - {channel: 1, gain: -6.02}

pipeline:
  - type: Mixer
    name: stereo_to_sub
  - type: Filter
    description: Ported sub
    channels: [0]
    names: [sub_subsonic, sub_lowpass, output_limiter]
```

- **Order 4 is 24 dB per octave**, the slope the advisor calculates with. The linter does not check the slope, so a weaker filter would pass
  there. Do not use one.
- **`LinkwitzRileyHighpass` with order 4 works too.** It is 6 dB down at its frequency, and `ButterworthHighpass` 3 dB. At 19 Hz it holds the
  cone a little tighter and costs a little more of the lowest bass.
- **Put it on the sub channel, before the limiter.** The limiter stays the last filter of every output.
- **Never boost below the filter.** A low shelf or a Linkwitz transform can undo the protection, and the linter then fails the chain.
- **Never bypass it to get more bass.** There is no more bass below the tuning, only more travel.

**Already have a profile?** Add the filter, or change its `freq`, and name it first in the step of every ported sub. In the 2.1 profile, that is
`sub_subsonic` on output 2. Two ported subs need it on both outputs, with the same frequency: see the
[multi-sub walkthrough](multi-sub-walkthrough.md#6-protect-ported-subs).

### Check it with the linter

`lint-dsp` reads JSON, so convert the YAML first. That needs a Python with [PyYAML](https://pypi.org/project/PyYAML/). **Name the ported sub and its
tuning**, because the linter cannot see what is connected:

```sh
python3 -c 'import json, sys, yaml; json.dump(yaml.safe_load(open(sys.argv[1])), open(sys.argv[2], "w"), indent=2)' \
  "$work/ported-sub.yml" "$work/ported-sub.json"
garage-audio lint-dsp check "$work/ported-sub.json" --ported-sub-channel sub --port-tuning-hz 23.8; echo $?
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0 (sub): peak -0.28 dB at 30.68 Hz, limiter -0.5 dBFS, high-pass 19 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
Read-only: nothing was changed and no sound was played.
0
```

**Look for `pass     subsonic_highpass`.** If you forget the two options, the verdict is still `PASS`, but the check that matters was skipped:

```sh
garage-audio lint-dsp check "$work/ported-sub.json" | grep -E 'Verdict|subsonic'
```

```text
Verdict: PASS
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

With 12 instead of 19 Hz, the linter fails it:

```sh
sed 's/"freq": 19/"freq": 12/' "$work/ported-sub.json" > "$work/too-low.json"
garage-audio lint-dsp check "$work/too-low.json" --ported-sub-channel sub --port-tuning-hz 23.8; echo $?
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0 (sub): peak -0.08 dB at 22.58 Hz, limiter -0.5 dBFS, high-pass 12 Hz
Verdict: FAIL
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  fail     subsonic_highpass
Violation: Output 0 feeds a ported subwoofer and has a high-pass at only 12 Hz; at least 15.47 Hz is needed for a port tuned to 23.8 Hz.
Recommended:
  - Give it a subsonic high-pass: below its tuning a ported driver is not held back.
Read-only: nothing was changed and no sound was played.
1
```

From Python and in the agent harness, the options are called `ported_sub_channels` and `port_tuning_hz`:

```python
import json
from garage_audio import dsp_linter

with open('ported-sub.json') as file:      # in the folder $work
    config = json.load(file)
report = dsp_linter.lint_dsp_config(config, ported_sub_channels=['sub'], port_tuning_hz=23.8)
```

**A pass covers the file, not the running system.** Make sure that this configuration is the one that is loaded, also after a restart.

## Run the verifier

Run every command from the root of the checkout. `echo $?` prints the exit status as the last line.

| Option | Meaning |
|---|---|
| `--preset NAME` | `sealed-12in-garage` (default), `ported-15in-protected` or `ported-15in-unprotected` |
| `--hpf-hz N` | Subsonic high-pass, 24 dB per octave, 5 to 200 Hz. Not together with `--no-hpf` |
| `--no-hpf` | Removes the subsonic filter. Ported presets only |
| `--port-tuning-hz N` | Tuning of the port, 10 to 200 Hz. Ported presets only |
| `--box-liters N` | Net volume, 0.5 to 3000 liters |
| `--power-watts N` | Input power, 0.1 to 10000 W. Default: a quarter of the rating of the driver |
| `--format NAME` | `table` (default) or `json` |
| `--help` | Shows the options and the presets |

`--box-liters` and `--port-tuning-hz` design **another cabinet**, with its own port. The protected preset then also gets the filter that fits,
unless you state one. The other options leave the cabinet and its port as they are.

| Exit | Status | Meaning |
|---|---|---|
| 0 | `PASS` | Neither advisor found a problem |
| 0 | `WARN` | It can work, but read every warning first |
| 1 | `FAIL` | Do not build or play it like this |
| 2 | Refused | An option or a value is invalid. Nothing was judged |

A script that only looks at the exit status does not see a `WARN`. Read `status` from `--format json` instead.

### Sealed: PASS

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset sealed-12in-garage; echo $?
```

```text
Subwoofer box and subsonic verifier
Preset: sealed-12in-garage (12 inch subwoofer in a sealed cabinet, designed by the advisor for a Qtc of 0.707)

[PASS] Enclosure
  Cabinet            sealed, 40.86 liters net, butterworth
  Qtc                0.707
  Resonance fc       43.99 Hz
  Response f3        44 Hz (3 dB down, anechoic, before the filter)
  Cone excursion     7.27 mm of 14 mm xmax
  Power              75 W; safe up to 278.73 W
  Subsonic filter    none, and none is needed
  PASS    structure: The plan is complete, and its results match its inputs.
  PASS    driver: The driver values fit together.
  PASS    response: The response is 3 dB down at 44.0 Hz.
  PASS    thermal_power: 75 W is within the 300 W rating.
  PASS    cone_excursion: The cone moves at most 7.3 mm of 14 mm at 75 W.
  SKIPPED subsonic_filter: A sealed cabinet does not need a subsonic high-pass filter.
  SKIPPED port_velocity: A sealed cabinet has no port.
  SKIPPED port_length: A sealed cabinet has no port.
  PASS    cabinet: The driver fits on the front of the cabinet.

[SKIPPED] DSP chain
  A sealed cabinet does not need a subsonic high-pass filter, so no DSP chain was checked.

Violations:
  - none

Warnings:
  - none

Recommendations:
  - none

Notes:
  - The driver is a class of drivers with plausible values, not a product. Use the values of the real driver before you cut wood.
  - Not calculated by the advisor: room gain. In a closed room it partly offsets the 12 dB per octave roll-off of a sealed cabinet, so the bass can reach lower than f3, which is the anechoic figure. Measure it in the room.
  - Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and measure the impedance to confirm the tuning.

Result: PASS
0
```

`SKIPPED` does not mean passed. Here it means that a sealed cabinet has no port to check.

### Ported and protected: PASS

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-protected; echo $?
```

```text
Subwoofer box and subsonic verifier
Preset: ported-15in-protected (15 inch subwoofer in a ported cabinet, with the subsonic high-pass that the advisor recommends)

[PASS] Enclosure
  Cabinet            ported, 147.43 liters net, bass_reflex
  Port tuning Fb     23.8 Hz
  Response f3        24.83 Hz (3 dB down, anechoic, before the filter)
  Port               1 x 125 mm tube, 346.4 mm long
  Port air velocity  14.77 m/s, chuffing risk low (warning above 17, failure above 25)
  Cone excursion     5.6 mm of 14 mm xmax
  Power              100 W; safe up to 286.5 W
  Subsonic filter    19 Hz, 0.798 times the tuning
  Recommended        19 Hz (0.8 times the tuning); good from 17.85 to 20.23 Hz; failure below 0.65 times
  PASS    structure: The plan is complete, and its results match its inputs.
  PASS    driver: The driver values fit together.
  PASS    response: The response is 3 dB down at 24.8 Hz.
  PASS    thermal_power: 100 W is within the 400 W rating.
  PASS    cone_excursion: The cone moves at most 5.6 mm of 14 mm at 100 W.
  PASS    subsonic_filter: The subsonic high-pass filter at 19.0 Hz suits the tuning.
  PASS    port_velocity: The air in the port reaches 14.8 m/s at 100 W.
  PASS    port_length: The port is 346 mm long and fits.
  PASS    cabinet: The driver fits on the front of the cabinet.

[PASS] DSP chain (example CamillaDSP configuration, in memory only)
  PASS    structure: The configuration can be evaluated.
  PASS    filters: Every filter is finite and stable.
  PASS    delays: No delay is negative.
  PASS    cut_only: No output is above 0 dB at any frequency.
  PASS    limiter: Every routed output has a limiter at 0 dBFS or below.
  SKIPPED tweeter_highpass: No output was said to feed a tweeter alone.
  PASS    subsonic_highpass: Every ported subwoofer has a subsonic high-pass.

Violations:
  - none

Warnings:
  - none

Recommendations:
  - none

Notes:
  - The driver is a class of drivers with plausible values, not a product. Use the values of the real driver before you cut wood.
  - Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and measure the impedance to confirm the tuning.

Result: PASS
0
```

The filter at 19 Hz holds the cone to 5.6 mm, and the port is quiet. Both the cabinet and the example DSP chain pass.

## When it says no

### No subsonic filter: FAIL

The same cabinet, the same 100 W, and no filter:

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-unprotected; echo $?
```

```text
Subwoofer box and subsonic verifier
Preset: ported-15in-unprotected (the same ported 15 inch cabinet without any subsonic high-pass: a deliberate FAIL)

!! The ported subwoofer has NO subsonic high-pass protection: below its tuning nothing holds the cone.

[FAIL] Enclosure
  Cabinet            ported, 147.43 liters net, bass_reflex
  Port tuning Fb     23.8 Hz
  Response f3        24.83 Hz (3 dB down, anechoic, before the filter)
  Port               1 x 125 mm tube, 346.4 mm long
  Port air velocity  16.68 m/s, chuffing risk low (warning above 17, failure above 25)
  Cone excursion     24.38 mm of 14 mm xmax
  Power              100 W; safe up to 37.52 W
  Subsonic filter    MISSING
  Recommended        19 Hz (0.8 times the tuning); good from 17.85 to 20.23 Hz; failure below 0.65 times
  PASS    structure: The plan is complete, and its results match its inputs.
  PASS    driver: The driver values fit together.
  PASS    response: The response is 3 dB down at 24.8 Hz.
  PASS    thermal_power: 100 W is within the 400 W rating.
  FAIL    cone_excursion: At 100 W the cone moves 22.9 mm at 7 Hz, below its tuning, above the 14 mm of xmax.
  FAIL    subsonic_filter: The ported cabinet has no subsonic high-pass filter, and below the tuning nothing holds the cone.
  PASS    port_velocity: The air in the port reaches 16.7 m/s at 100 W.
  PASS    port_length: The port is 346 mm long and fits.
  PASS    cabinet: The driver fits on the front of the cabinet.

[FAIL] DSP chain (example CamillaDSP configuration, in memory only)
  PASS    structure: The configuration can be evaluated.
  PASS    filters: Every filter is finite and stable.
  PASS    delays: No delay is negative.
  PASS    cut_only: No output is above 0 dB at any frequency.
  PASS    limiter: Every routed output has a limiter at 0 dBFS or below.
  SKIPPED tweeter_highpass: No output was said to feed a tweeter alone.
  FAIL    subsonic_highpass: Output 0 feeds a ported subwoofer and has no subsonic high-pass on every way to it; at least 15.47 Hz is needed for a port tuned to 23.8 Hz.

Violations:
  - At 100 W the cone moves 22.9 mm at 7 Hz, below its tuning, above the 14 mm of xmax.
  - The ported cabinet has no subsonic high-pass filter, and below the tuning nothing holds the cone.
  - Output 0 feeds a ported subwoofer and has no subsonic high-pass on every way to it; at least 15.47 Hz is needed for a port tuned to 23.8 Hz.

Warnings:
  - none

Recommendations:
  - Limit the input power to 37.5 W, or use a driver with more excursion.
  - Set a subsonic high-pass filter of 24 dB per octave at 19 Hz.
  - Give it a subsonic high-pass: below its tuning a ported driver is not held back.

Notes:
  - The driver is a class of drivers with plausible values, not a product. Use the values of the real driver before you cut wood.
  - The plan has no subsonic filter. The design function of the advisor filled in the recommended one, so "design" in the JSON is the cabinet as it should be, not as it is planned. The figures and the verdict here are those without a filter. The excursion comes from a sweep that starts lower than that of the audit, so it can be higher than in the message of the audit.
  - Read-only: nothing was played or applied. The figures come from a small-signal model of the data sheet values. Set the subsonic high-pass filter before a ported cabinet gets any power, start quietly, and measure the impedance to confirm the tuning.

Result: FAIL
1
```

- **The response and the port look fine.** Nothing you would hear at first tells you that the cone is in danger.
- **Less power does not repair it.** At 1 W the cone stays within `xmax`, but the script still says `FAIL`, because the next louder track is only a
  turn of the knob away.
- The two excursion figures, 24.38 and 22.9 mm, come from sweeps that start at different frequencies. The note in the output explains it. The
  travel still rises where the sweeps end.

`--preset ported-15in-unprotected --hpf-hz 19` repairs it.

### Filter too low: FAIL

A filter at 12 Hz looks like protection, but is at only 0.504 times the tuning. The output is shortened: `...` marks left out lines,
and blank lines are left out too:

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-protected --hpf-hz 12; echo $?
```

```text
Subwoofer box and subsonic verifier
Preset: ported-15in-protected (15 inch subwoofer in a ported cabinet, with the subsonic high-pass that the advisor recommends)
!! The ported subwoofer has no sufficient subsonic high-pass protection: 12 Hz is not accepted for a tuning of 23.8 Hz; at least 0.65 times the tuning is needed.
[FAIL] Enclosure
...
  Port tuning Fb     23.8 Hz
...
  Port air velocity  16.6 m/s, chuffing risk low (warning above 17, failure above 25)
  Cone excursion     12.72 mm of 14 mm xmax
  Power              100 W; safe up to 121.2 W
  Subsonic filter    12 Hz, 0.504 times the tuning
  Recommended        19 Hz (0.8 times the tuning); good from 17.85 to 20.23 Hz; failure below 0.65 times
...
  FAIL    subsonic_filter: The subsonic high-pass filter at 12 Hz is too low for a tuning of 23.8 Hz: it must be at least 15.5 Hz.
...
[FAIL] DSP chain (example CamillaDSP configuration, in memory only)
...
  FAIL    subsonic_highpass: Output 0 feeds a ported subwoofer and has a high-pass at only 12 Hz; at least 15.47 Hz is needed for a port tuned to 23.8 Hz.
Violations:
  - The subsonic high-pass filter at 12 Hz is too low for a tuning of 23.8 Hz: it must be at least 15.5 Hz.
  - Output 0 feeds a ported subwoofer and has a high-pass at only 12 Hz; at least 15.47 Hz is needed for a port tuned to 23.8 Hz.
...
Recommendations:
  - Set a subsonic high-pass filter of 24 dB per octave at 19 Hz.
  - Give it a subsonic high-pass: below its tuning a ported driver is not held back.
...
Result: FAIL
1
```

At 100 W the cone still stays within its 14 mm, with little to spare. It is a `FAIL` anyway: the filter has to protect the driver at any setting of
the volume, not only at this one. **This is a common mistake after changing the port:** a filter that was right for a low tuning is too low for a
higher one. `--hpf-hz 19 --port-tuning-hz 30` fails in the same way.

### Too much power for the port: FAIL

The filter is right, but 300 W are too much for a 125 mm port. The output is shortened: `...` marks left out lines,
and blank lines are left out too:

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-protected --power-watts 300; echo $?
```

```text
Subwoofer box and subsonic verifier
Preset: ported-15in-protected (15 inch subwoofer in a ported cabinet, with the subsonic high-pass that the advisor recommends)
[FAIL] Enclosure
...
  Port tuning Fb     23.8 Hz
...
  Port air velocity  25.59 m/s, chuffing risk severe (warning above 17, failure above 25)
  Cone excursion     9.69 mm of 14 mm xmax
  Power              300 W; safe up to 286.5 W
  Subsonic filter    19 Hz, 0.798 times the tuning
  Recommended        19 Hz (0.8 times the tuning); good from 17.85 to 20.23 Hz; failure below 0.65 times
...
  FAIL    port_velocity: At 300 W the air in the port reaches 25.6 m/s, above 25 m/s: it chuffs loudly and compresses the bass.
...
[PASS] DSP chain (example CamillaDSP configuration, in memory only)
...
Violations:
  - At 300 W the air in the port reaches 25.6 m/s, above 25 m/s: it chuffs loudly and compresses the bass.
...
Recommendations:
  - Use at least 185 cm2 of port area, which needs a longer port, or at most 132.4 W.
...
Result: FAIL
1
```

The cone has room left, and the voice coil is rated for 400 W. Only the port is too small. Stay at or below 132.4 W for a quiet port, or use
[a larger one](#port-size-and-chuffing). At 200 W the script says `WARN` and exits with 0.

### Invalid option: exit status 2

A filter at 3 Hz is outside the range of the advisor:

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset ported-15in-protected --hpf-hz 3; echo $?
```

```text
usage: verify_sub_enclosure.py [options]    (see --help)
verify_sub_enclosure.py: error: argument --hpf-hz: must be from 5 to 200 Hz
2
```

A sealed cabinet has no port, so the script refuses its options instead of ignoring them:

```sh
python3 examples/subwoofer-box/verify_sub_enclosure.py --preset sealed-12in-garage --port-tuning-hz 25; echo $?
```

```text
usage: verify_sub_enclosure.py [options]    (see --help)
verify_sub_enclosure.py: error: --port-tuning-hz: preset sealed-12in-garage is a sealed cabinet; this is only for a ported one
2
```

The message goes to stderr, and stdout stays empty apart from the `2` of `echo`.

## Before the first note

1. The advisor does not say `fail` with the values of **your** driver, and you have read every warning.
2. The port is built, its impedance is measured, and the real tuning is known.
3. The subsonic filter is at about 0.8 times the **real** tuning, on every ported sub, before the limiter.
4. The linter says `pass` for `subsonic_highpass`, with the sub and its tuning named.
5. That configuration is loaded, and no cable goes past it.
6. The amplifier goes on last, at minimum, and you raise the level slowly.

## What this does not model

- **High power.** It is a small-signal model of the data sheet values. Port compression and the rise of the coil resistance with heat are left out.
  At high power, real excursion and air velocity are usually a little lower than stated.
- **The room.** Room gain, room modes and the position of the sub are not included, and neither are the baffle step and filling. For modes and
  placement, see [room acoustics](../room-acoustics.md).
- **Your driver.** Data sheets are often off by 10 % or more, and the values change as a driver is broken in.
- **The mechanical end stop.** The advisor knows `xmax`, not where the coil hits the motor.
- **Other cabinets.** Passive radiators, band-pass, horns and several drivers in one box are not covered, nor are bracing and panel vibration.
- **Your DSP chain.** The verifier lints a small example configuration in memory. Lint your own file yourself.
- **The volume.** A limiter, the amplifier gain and the volume faders are not compared with the safe power. See the
  [limiter advisor](../limiter-advisor.md).

**A `PASS` means that the numbers fit, not that the cabinet is safe at any volume.** More in the
[limitations of the advisor](../enclosure-advisor.md#limitations) and [of the linter](../dsp-linter.md#what-is-not-covered).

## Run the tests

```sh
python3 -m unittest examples/subwoofer-box/test_sub_enclosure.py
```

## Where next

- [Enclosure advisor](../enclosure-advisor.md): every formula and limit, and [cabinets side by side](../enclosure-advisor.md#compare)
- [Starter CamillaDSP profiles](starter-dsp-profiles.md): complete systems with a sealed sub or two ported ones
- [Add a second subwoofer](multi-sub-walkthrough.md): placement, delay and polarity
- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): where the low bass goes when it leaves the garage
