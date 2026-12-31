# Driver excursion, port chuffing and voice-coil heat

How to find out what gives up first when a subwoofer plays loud and low: the travel of the cone, the air in the port or the voice coil. And
how to set the high-pass and the limiter before it happens. A small script judges your numbers.

> **The one rule: the lowest note decides.** Half the frequency takes four times the cone travel. A high-pass that removes what your
> subwoofer cannot play protects it far better than turning down a little.

> **Status:** everything here is calculated from stated values for made-up drivers. **Nothing on this page was measured or played on
> speakers.** Use the data sheet of your own driver. If it disagrees with this page, the maker is right.

| You want to | Go to |
|---|---|
| Know why deep bass is so hard | [How excursion works](#how-excursion-works) |
| Stop a ported sub from bottoming out | [Below the tuning](#below-the-tuning) |
| Get rid of port noise | [Port size and chuffing](#port-size-and-chuffing) |
| Play for a whole afternoon | [Heat in long sessions](#heat-in-long-sessions) |
| Set the limiter | [A safe limiter ceiling](#a-safe-limiter-ceiling) |
| Check your own driver | [Run the verifier](#run-the-verifier) |
| Know what the script cannot see | [What this does not check](#what-this-does-not-check) |

| File | What it is |
|---|---|
| [`verify_driver_limits.py`](../../examples/driver-excursion/verify_driver_limits.py) | The script. Standard library only, no network, opens no audio device, writes nothing |
| [`test_driver_limits.py`](../../examples/driver-excursion/test_driver_limits.py) | Its tests |

The verdict comes from the [driver excursion advisor](../driver-excursion-advisor.md). To design a cabinet and its port, start with the
[subwoofer enclosure guide](subwoofer-enclosure-and-subsonic-protection.md) instead.

## Safety first

- **Start quietly.** Raise the level in small steps, with music you know.
- **Turn down at once if a driver rattles, clacks, bottoms out or smells.** Do not finish the song. A `PASS` does not overrule your ears.
- **Set the high-pass and the limiter before you turn up**, and before the first test tone or sweep.
- **A ported subwoofer never plays without a subsonic high-pass.**
- **Work through the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist)** before the amplifier goes on.
- **Let a hot driver cool down before you touch it.** Its metal parts can burn you.
- **Protect your ears.** The levels here are at 1 m, and many of them are too loud for long listening. The script does not judge that.

## Three ways to overload a woofer

| | Cone travel | Port air | Voice coil |
|---|---|---|---|
| What runs out | Room for the cone to move | Area for the air to pass | A way for the heat to leave |
| Worst with | The lowest notes | The notes around the tuning and below | Hours of loud, dense music |
| How fast | At once | At once | Over a longer time |
| What you notice | Distortion, then clacking | Puffing, huffing, whistling | Bass gets quieter, then a smell |
| What helps most | A higher high-pass | A larger port | Less average power, more drivers |
| Can it destroy the driver | Yes | Not by itself | Yes |

They do not replace each other. A cool coil can sit on a cone that hits the back plate, and a quiet port says nothing about the heat.

## How excursion works

A cone makes sound by moving air. The advisor treats it as a rigid piston that is small against the wavelength:

```text
X_peak = p_rms * Omega * r * sqrt(2) / (rho0 * omega^2 * Sd)       omega = 2 * pi * f, r = 1 m
```

`Sd` is the area of the cone, and `X_peak` is how far it moves **in one direction**. Three rules follow:

- **Half the frequency needs four times the excursion.** The frequency is squared.
- **6 dB more needs twice the excursion.**
- **Twice the cone area needs half the excursion.** That is a larger driver, or a second one playing the same.

See it for a 12 inch driver with an Sd of 480 cm²:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import driver_excursion_advisor as advisor

for hz in (60, 30, 15):
    travel = [advisor.excursion_for_spl(db, hz, 480) for db in (92, 98, 104)]
    print(f'{hz} Hz:', ', '.join(f'{mm:.2f} mm' for mm in travel), 'for 92, 98 and 104 dB')
EOF
```

```text
60 Hz: 0.86 mm, 1.72 mm, 3.43 mm for 92, 98 and 104 dB
30 Hz: 3.45 mm, 6.87 mm, 13.72 mm for 92, 98 and 104 dB
15 Hz: 13.78 mm, 27.50 mm, 54.87 mm for 92, 98 and 104 dB
```

The same 98 dB takes less than 2 mm at 60 Hz and over 27 mm at 15 Hz. Few drivers of this size can do that.

### Floor or free air

`--loading` says into how much space the driver plays:

| Loading | Use it for | Excursion for the same level |
|---|---|---|
| `half_space` (default) | A subwoofer on the garage floor, or a driver in a wall | 1 x |
| `free_field` | A speaker far from every surface, for example hung up outdoors | 2 x |

The default 12 inch preset passes on the floor. In free air it needs 13.75 instead of 6.87 mm and gets a warning:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --loading free_field | grep -E 'Status|Cone excursion|Safe max'
```

```text
Status: WARN
  Cone excursion:      13.75 mm one-way, 98.2 % of Xmax (14 mm), 62.5 % of Xmech (22 mm)
  Safe maximum SPL:    96.2 dB at 1 m, limited by excursion
```

Walls and corners of a real garage add more bass on top of `half_space`. The advisor does not count that.

### Sd: data sheet or diameter

**Take Sd from the data sheet.** The nominal diameter is that of the frame, not of the part that moves. Without a data sheet,
`--nominal-diameter` estimates it with a typical share of the diameter: 0.80 up to 8 inch, 0.82 up to 14 inch and 0.85 above. That gives
341 cm² for a 10 inch, 491 cm² for a 12 inch and 824 cm² for a 15 inch driver. An error in Sd is an equal error in the excursion.

### Xmax and Xmech

- **Xmax** is how far the cone can move one way while the motor still controls it. Beyond it the distortion rises quickly.
- **Xmech** is where something hits or tears. Beyond it the driver is damaged, sometimes at the first loud note.

| Excursion | Check | Status |
|---|---|---|
| Below 80 % of Xmax | `excursion` | `pass` |
| 80 % to 100 % of Xmax | `excursion` | `warn` |
| Above 100 % of Xmax | `excursion` | `fail` |
| Above 100 % of Xmech | `mechanical_limit` | `fail` |

**Both values are one-way.** Some data sheets give the travel from peak to peak. Halve that, or a driver at its limit looks half used.

## Below the tuning

The air in a port and the air in the box resonate at the tuning, `Fb`:

- **Around Fb** the port makes most of the sound, and the cone hardly moves.
- **Below Fb** the air slides in and out of the port. No pressure builds up in the box, so only the suspension still holds the cone. This is
  called **unloading**. The cone moves more while you hear less, because port and cone cancel each other.

That is how a voice coil hits the back plate at a moderate volume. The signals for it are common: record warp, a dropped microphone, wind,
film effects, a sine sweep. The [enclosure guide](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads) shows it with
numbers from a model of the whole cabinet.

### The 0.8 rule

**Put a high-pass of order 4, 24 dB per octave, at 0.8 x Fb.** For a tuning of 28 Hz that is 22.4 Hz. If the target level needs a higher one
to stay within 80 % of Xmax, the advisor recommends the higher one:

```text
high-pass = max(0.8 * Fb, frequency * sqrt(X_peak / (0.8 * Xmax)))      a sealed cabinet has 20 Hz instead of 0.8 * Fb
```

The two ported presets are **the same cabinet** at the same 102 dB. Only the lowest frequency differs:

| | `ported-15in-protected` | `ported-unloaded-no-hpf-fail` |
|---|---|---|
| Lowest frequency at 102 dB | 25 Hz, held there by a high-pass | 15 Hz |
| Over the tuning of 28 Hz | 0.89 | 0.54 |
| Cone excursion | 9.07 mm, 64.8 % of Xmax | **25.20 mm, 180.0 % of Xmax** |
| Of Xmech | 41.2 % | **114.6 %** |
| Port air velocity | 12.1 m/s | **56.0 m/s** |
| Safe maximum level | 103.8 dB | 91.6 dB |
| Verdict | `PASS` | `FAIL` |

**The real excursion at 15 Hz is even higher than 25.20 mm.** The advisor uses the closed-box formula, and below the tuning a ported driver
moves more than that. So read this figure as "at least". The safe level of 91.6 dB and the limiter that follows from it cannot be trusted
either: they come from the same formula. The cure is the filter, not a lower level.

Give the broken preset its filter back, and it passes. `--frequency` is the lowest frequency that still plays at the full level:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-unloaded-no-hpf-fail --frequency 25; echo "exit $?"
```

```text
Driver Limits Verifier: ported-unloaded-no-hpf-fail
BROKEN example: the same ported cabinet without a high-pass, at 15 Hz, far below its tuning
Status: PASS

Inputs:
  enclosure:           ported
  sd_cm2:              830
  xmax_mm:             14
  xmech_mm:            22
  target_spl_db:       102
  frequency_hz:        25
  fb_hz:               28
  port_diameter_mm:    125
  port_count:          1
  continuous_power_w:  120
  rated_power_w:       400
  Given by options: frequency_hz

Estimates:
  Cone excursion:      9.07 mm one-way, 64.8 % of Xmax (14 mm), 41.2 % of Xmech (22 mm)
  Port air velocity:   12.1 m/s, Mach 0.035, through 122.7 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Voice coil:          65 C, 0.71 dB power compression, 30.0 % of the rated power
  Safe maximum SPL:    103.8 dB at 1 m, limited by excursion
  High-pass:           22.6 Hz, order 4 (recommended)
  Limiter:             -1 dBFS (recommended)

Checks:
  [pass] excursion: The cone moves 9.07 mm one-way at 25 Hz, 64.8 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 41.2 % of Xmech (22 mm).
  [pass] port_velocity: The air in the port reaches 12.1 m/s (Mach 0.035) at 25 Hz.
  [pass] tuning: 25 Hz is in the range that the tuning of 28 Hz supports.
  [pass] thermal_power: 120 W continuous is 30.0 % of the rated 400 W.
  [pass] coil_temperature: The voice coil settles near 65 C.
  [pass] power_compression: The hot coil costs 0.71 dB of power.

Recommendations:
  - Set a high-pass of order 4 at 22.6 Hz and a limiter at -1 dBFS in CamillaDSP.

Cross-checks with direct calls: 16 of 16 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: PASS
exit 0
```

### Which value for `--frequency`

With a high-pass, give about its frequency. Without one, give the deepest note that the music, the film or the test signal has. **Do not
type in the number you would like.** The script cannot see your filter, so a wish of 25 Hz passes whether the filter is there or not.

Check the recommended 22.6 Hz itself too. It sits close to the warnings, but passes:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-15in-protected --frequency 22.6 | grep -E '^Status|\[|Safe max'
```

```text
Status: PASS
  Safe maximum SPL:    102.0 dB at 1 m, limited by excursion
  [pass] excursion: The cone moves 11.10 mm one-way at 22.6 Hz, 79.3 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 50.5 % of Xmech (22 mm).
  [pass] port_velocity: The air in the port reaches 16.4 m/s (Mach 0.048) at 22.6 Hz.
  [pass] tuning: 22.6 Hz is in the range that the tuning of 28 Hz supports.
  [pass] thermal_power: 120 W continuous is 30.0 % of the rated 400 W.
  [pass] coil_temperature: The voice coil settles near 65 C.
  [pass] power_compression: The hot coil costs 0.71 dB of power.
```

A real filter is a slope and not a wall. A fourth-order Butterworth at 22.6 Hz is 3 dB down there, and takes about 14 dB off a tone at 15 Hz.
What is left still moves the cone, so a filter is no licence for test tones below the tuning.

### Put the filter into CamillaDSP

The JSON output has both protections as CamillaDSP filters:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-15in-protected --json | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["advisor"]["protection"]["filters"], indent=2))'
```

```text
{
  "driver_highpass": {
    "type": "BiquadCombo",
    "parameters": {
      "type": "ButterworthHighpass",
      "freq": 22.6,
      "order": 4
    }
  },
  "driver_limiter": {
    "type": "Limiter",
    "parameters": {
      "clip_limit": -1.0,
      "soft_clip": false
    }
  }
}
```

**Nothing applies them.** Add them to the channel of the subwoofer yourself, with the limiter as the last filter. The enclosure guide has a
[complete configuration](subwoofer-enclosure-and-subsonic-protection.md#wire-the-subsonic-filter). Then check it with the
[DSP linter](../dsp-linter.md), and tell the linter which output feeds a ported sub: otherwise it skips
[the check that matters](camilladsp-safety-linting-guide.md#the-trap-a-pass-that-checked-nothing).

## Port size and chuffing

At the tuning, the port moves the air that the cone would have to move in a closed box. Through a small port, that air has to be fast, and
fast air is noisy. This is called chuffing. Faster still, the port stops working as a port, and more power gives hardly more bass.

```text
v_peak = 2 * pi * Fb * Sd * X_peak / Sp       Sp is the total port area; times Fb / frequency if the frequency is below Fb
Mach   = v_peak / speed of sound
```

| Peak velocity | Or Mach | Status | Meaning |
|---|---|---|---|
| Below 17 m/s | Below 0.05 | `pass` | Hardly any port noise expected |
| From 17 m/s | From 0.05 | `warn` | Chuffing can be heard |
| From 34 m/s | From 0.10 | `fail` | Loud noise, and the port compresses the bass |

Whichever limit comes first counts. Sound is slower in cold air, so below about 14.6 °C the Mach limit is the first one. In a garage at 0 °C it
warns from 16.6 m/s.

### Fix a port that is too small

`undersized-port-chuff-fail` has a 70 mm port on a 15 inch driver. The cone and the coil are fine, but the air reaches 38.6 m/s. The
advisor asks for at least 87 cm²: one port of 106 mm, two of 75 mm, or three of the present 70 mm. Try the last one:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset undersized-port-chuff-fail --port-count 3 | grep -E 'Status|port_count|Given|Port air|Safe max'
```

```text
Status: PASS
  port_count:          3
  Given by options: port_count
  Port air velocity:   12.9 m/s, Mach 0.037, through 115.5 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Safe maximum SPL:    103.8 dB at 1 m, limited by excursion
```

Or one larger port:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset undersized-port-chuff-fail --port-diameter 125 | grep -E 'Status|port_diameter|Given|Port air|Safe max'
```

```text
Status: PASS
  port_diameter_mm:    125
  Given by options: port_diameter_mm
  Port air velocity:   12.1 m/s, Mach 0.035, through 122.7 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Safe maximum SPL:    103.8 dB at 1 m, limited by excursion
```

**The small port costs 9 dB:** the safe level is 94.8 dB with it and 103.8 dB with either fix. Then the cone is the limit again.

- **More area needs a longer port for the same tuning.** Do not just cut a second hole: that raises Fb, and a high-pass that was right is
  then too low. This script does not calculate the length. Use the [enclosure advisor](../enclosure-advisor.md#port-length-and-end-correction).
- **The recommended port has no reserve.** It is the smallest that stays below the warning at this level. Go larger if the cabinet has room.
- **The high-pass does not cure chuffing.** It is worked out from the cone and the tuning only, and the undersized preset gets the same
  22.6 Hz as the good one.
- **The enclosure advisor is stricter.** It fails from above 25 m/s and uses another model, so the two can judge the same port differently. If
  they disagree, build for the stricter one.

> **Flared ports: general knowledge, not checked by the advisor.** Rounded ends usually make a port quieter at the same velocity. The advisor
> has no input for them and gives no credit. Enter the inside diameter of the straight part, and take the flare as a bonus, not as a reason to
> accept a `FAIL`.

## Heat in long sessions

Nearly all the power that goes into a woofer heats its voice coil. A hot coil has a higher resistance, so it takes less power from the
amplifier and plays quieter. This is **power compression**. The trap: the bass fades in the third hour, someone turns up, and the coil
gets hotter still.

```text
T_coil         = T_ambient + coil rise * power / rated power      the rise is 150 C unless you give --coil-rise
R_hot / R_cold = 1 + alpha * (T_coil - 20 C)                      alpha is 0.00393 for copper, 0.00403 for aluminum
compression    = 10 * log10(R_hot / R_cold)
```

**This is the steady state**: the temperature after the driver has played at this power until nothing changes any more. There is no option for
the duration. A 4-hour session and a 40-hour one get the same answer, and one song is judged as if it never ended. For a workshop day or a
party, that is the right question to ask.

A 300 W driver with a copper coil:

```sh
PYTHONPATH=. python3 -B - <<'EOF'
from garage_audio import driver_excursion_advisor as advisor

for ambient in (20, 35, 45):
    for watts in (75, 150, 270):
        coil = advisor.coil_temperature(watts, 300, ambient)
        loss = advisor.power_compression(coil)
        print(f'{ambient} C garage, {watts:3} W: coil {coil:5.1f} C, {loss:.2f} dB, worst case {2 * loss:.2f} dB SPL')
EOF
```

```text
20 C garage,  75 W: coil  57.5 C, 0.60 dB, worst case 1.19 dB SPL
20 C garage, 150 W: coil  95.0 C, 1.12 dB, worst case 2.24 dB SPL
20 C garage, 270 W: coil 155.0 C, 1.85 dB, worst case 3.70 dB SPL
35 C garage,  75 W: coil  72.5 C, 0.81 dB, worst case 1.63 dB SPL
35 C garage, 150 W: coil 110.0 C, 1.32 dB, worst case 2.63 dB SPL
35 C garage, 270 W: coil 170.0 C, 2.01 dB, worst case 4.03 dB SPL
45 C garage,  75 W: coil  82.5 C, 0.95 dB, worst case 1.91 dB SPL
45 C garage, 150 W: coil 120.0 C, 1.44 dB, worst case 2.88 dB SPL
45 C garage, 270 W: coil 180.0 C, 2.12 dB, worst case 4.24 dB SPL
```

- **Compression is the loss of electrical power.** The motor gets weaker too, so the level can fall by up to twice as much. The JSON report
  calls that `worst_case_spl_loss_db`.
- **Each degree in the garage is a degree in the coil.** A summer garage adds little compression, but it uses up the reserve.
- **150 °C is a typical value, not one from your data sheet.** If you know the real rise at the rated power, give it with `--coil-rise`.

| Check | `warn` | `fail` |
|---|---|---|
| `thermal_power` | From 80 % of the rated power | Above 100 % |
| `power_compression` | From 2 dB | Never |
| `coil_temperature` | Never | From 200 °C |

### Plan a four-hour session

`long-session-thermal-warn` plays 270 of 300 W at 35 °C. A cooler garage does not solve that, because 90 % of the rating is a high duty at any
temperature:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset long-session-thermal-warn --ambient 15 | grep -E 'Status|Voice coil|\[warn\]'
```

```text
Status: WARN
  Voice coil:          150 C, 1.79 dB power compression, 90.0 % of the rated power
  [warn] thermal_power: 270 W continuous is 90.0 % of the rated 300 W.
```

Less power does. **Change `--spl` and `--power` together**, because the script does not connect them. 230 instead of 270 W is 0.7 dB less:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset long-session-thermal-warn --power 230 --spl 103.3 | grep -E 'Status|Given|Voice coil|Safe max'
```

```text
Status: PASS
  Given by options: continuous_power_w, target_spl_db
  Voice coil:          150 C, 1.79 dB power compression, 76.7 % of the rated power
  Safe maximum SPL:    103.4 dB at 1 m, limited by thermal
```

0.7 dB is hardly audible, and the coil runs 20 °C cooler. For a real session:

- **Use the average power, not the peaks.** `--power` is what heats the coil over hours. How to estimate it from the amplifier and the
  music is in the [gain staging guide](gain-staging-and-limiter-guide.md#rms-peaks-and-crest-factor).
- **Leave pauses**, and keep speakers out of the sun and away from heaters.
- **If the bass gets quieter, turn down.** Never turn up to make up for it.
- **Share the work.** With a second equal driver next to the first, each needs half the excursion for the same level, and at most half the
  power.
- **The amplifiers get hot too.** See the [rack thermal advisor](../rack-thermal-advisor.md).

## A safe limiter ceiling

The advisor looks for the highest level at which cone, port and coil all stay below their warnings. That is the **safe maximum SPL**. The
ceiling follows from it:

```text
limiter = -1 dBFS - max(0, target level - safe level)       never outside -12.0 to -0.1 dBFS
```

| Preset | Target | Safe | Excess | Limiter |
|---|---|---|---|---|
| `ported-15in-protected` | 102 dB | 103.8 dB | None | -1 dBFS |
| `long-session-thermal-warn` | 104 dB | 103.4 dB | 0.6 dB | -1.6 dBFS |
| `undersized-port-chuff-fail` | 102 dB | 94.8 dB | 7.2 dB | -8.2 dBFS |
| `ported-unloaded-no-hpf-fail` | 102 dB | 91.6 dB | 10.4 dB | -11.4 dBFS |

- **-12.0 to -0.1 dBFS is the allowed range.** In practice the recommendation is never above -1 dBFS, however much reserve the driver has.
- **The high-pass is not counted on.** The limiter is worked out for the stated lowest frequency, as if no filter were there.

### The assumption behind it

**The ceiling is only right if 0 dBFS plays at the target level.** The script does not know your amplifier gain. If a full-scale tone plays
3 dB louder than `--spl`, the ceiling has to be 3 dB lower. There are two honest ways:

- Set the gain so that full scale is the target level. The [gain staging guide](gain-staging-and-limiter-guide.md#step-by-step) shows how.
- Or give the level that your system reaches at 0 dBFS as `--spl`, together with the power for it. For the heat, that is cautious.

### When -12 dBFS is not enough

At 104 dB, the unprotected cabinet is 12.4 dB above its safe level. That would need -13.4 dBFS, which the advisor does not give:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-unloaded-no-hpf-fail --spl 104 | grep -E 'Status|Limiter|limiter|amplifier'
```

```text
Status: FAIL
  Limiter:             -12 dBFS (recommended), NOT enough alone
  - Set a high-pass of order 4 at 25.3 Hz and a limiter at -12 dBFS in CamillaDSP.
  - The limiter alone is not enough. Turn the amplifier down too: the whole reduction is 12.4 dB.
```

**`NOT enough alone` means: turn the amplifier down.** A limiter that has to take away this much is the wrong tool. Fix the cause first, here
the missing high-pass. In JSON the field is `limiter_sufficient`.

**A limiter does not replace the high-pass, and it is a poor heat protection.** It caps the peaks at all frequencies alike. If you push music
hard into it, the average power goes up and the coil gets hotter: see
[a clamping limiter and heat](../limiter-advisor.md#a-clamping-limiter-and-heat).

## Run the verifier

Run every command from the root of the checkout. It needs only Python 3, no installation. Without an option it judges the preset
`sealed-12in-garage-sub`.

```sh
python3 examples/driver-excursion/verify_driver_limits.py --list-presets; echo "exit $?"
```

```text
sealed-12in-garage-sub       PASS  sealed 12 inch subwoofer at 98 dB down to 30 Hz (default)
ported-15in-protected        PASS  ported 15 inch subwoofer tuned to 28 Hz, with a high-pass that keeps it above 25 Hz
ported-unloaded-no-hpf-fail  FAIL  BROKEN example: the same ported cabinet without a high-pass, at 15 Hz, far below its tuning
undersized-port-chuff-fail   FAIL  BROKEN example: the protected ported cabinet with a port of only 70 mm
long-session-thermal-warn    WARN  the sealed subwoofer for hours at 90 % of its rated power in a garage of 35 C
For --advisor-preset: bookshelf_6_5_45hz_no_hpf, bookshelf_6_5_80hz_hpf, sub_12_ported_3in_port, sub_12_ported_4in_port
exit 0
```

### Options

| Option | Meaning |
|---|---|
| `--preset NAME` | Start from a preset of the script. Default: `sealed-12in-garage-sub` |
| `--advisor-preset NAME` | Start from a preset of the advisor instead. Not together with `--preset` |
| `--list-presets` | List the presets with their expected status |
| `--json` | Print one JSON object instead of the text |
| `--help` | Show the options and the presets |

These replace a value of the preset:

| Option | Meaning |
|---|---|
| `--enclosure` | `sealed` or `ported`. `sealed` drops the tuning and the port of the preset |
| `--sd-cm2 N` | Cone area Sd in cm² |
| `--nominal-diameter N` | Nominal diameter in inch, instead of `--sd-cm2` |
| `--xmax N` | One-way linear excursion in mm |
| `--xmech N` | One-way mechanical limit in mm |
| `--spl N` | Target level in dB at 1 m |
| `--frequency N` | Lowest frequency at that level in Hz |
| `--loading` | `half_space` (default) or `free_field` |
| `--fb N` | Port tuning in Hz. Ported only |
| `--port-area N` | Total port area in cm². Ported only |
| `--port-diameter N` | Inside diameter of a port in mm, instead of `--port-area` |
| `--port-count N` | Number of equal ports, 1 to 16 |
| `--power N` | Continuous power in W that the level needs |
| `--rated-power N` | Thermal (RMS or AES) rating of the driver in W |
| `--ambient N` | Garage temperature in °C, default 20 |
| `--coil-rise N` | Temperature rise of the coil in °C at the rated power, default 150 |
| `--coil` | `copper` (default) or `aluminum` |

### Exit status

| Exit | Status | Meaning |
|---|---|---|
| 0 | `PASS` | No check found a problem. Also for `--help` and `--list-presets` |
| 0 | `WARN` | It can work, but read every warning first |
| 1 | `FAIL` | Do not play it like this |
| 2 | Refused | An invalid option or value. One `error: ` line on stderr, and nothing was judged |

**A `WARN` exits with 0.** A script that has to stop on warnings must read `status` from `--json`.

### Your own driver

Start from the preset with the right kind of cabinet, and replace **every** value. This is a 10 inch driver in a sealed box:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --nominal-diameter 10 --xmax 9 --xmech 15 --spl 95 --frequency 35 --power 80 --rated-power 200 | sed -n '/^Status/,/^Checks/p'
```

```text
Status: PASS

Inputs:
  enclosure:           sealed
  xmax_mm:             9
  xmech_mm:            15
  target_spl_db:       95
  frequency_hz:        35
  continuous_power_w:  80
  rated_power_w:       200
  nominal_diameter_in: 10
  Given by options: nominal_diameter_in, xmax_mm, xmech_mm, target_spl_db, frequency_hz, continuous_power_w, rated_power_w

Estimates:
  Cone excursion:      5.04 mm one-way, 56.0 % of Xmax (9 mm), 33.6 % of Xmech (15 mm)
  Port air velocity:   not applicable (sealed)
  Voice coil:          80 C, 0.92 dB power compression, 40.0 % of the rated power
  Safe maximum SPL:    98.0 dB at 1 m, limited by thermal
  High-pass:           29.3 Hz, order 4 (recommended)
  Limiter:             -1 dBFS (recommended)

Checks:
```

**What you do not give stays as in the preset**, and the output does not warn about it. Read the `Inputs` block before the verdict. This matters
most for Xmech: if your data sheet has none, the 22 mm of the preset would be used, and no option removes them. Then run the
[advisor itself](../driver-excursion-advisor.md#command-line), which leaves the check out when `--xmech` is missing.

### JSON

`--json` has the inputs, the whole report of the advisor, the cross-checks and the thresholds. This picks out a few fields:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset long-session-thermal-warn --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
audit = result["advisor"]
print(json.dumps({
    "status": result["status"], "exit_code": result["exit_code"], "applied": result["applied"],
    "safe_max_spl_db": audit["safe_max_spl_db"], "spl_limits_db": audit["spl_limits_db"],
    "limited_by": audit["limited_by"],
    "worst_case_spl_loss_db": audit["thermal"]["worst_case_spl_loss_db"],
    "limiter_dbfs": audit["protection"]["limiter_dbfs"],
    "limiter_sufficient": audit["protection"]["limiter_sufficient"],
    "cross_checks_agree": result["cross_checks_agree"]}, indent=2))'
```

```text
{
  "status": "WARN",
  "exit_code": 0,
  "applied": false,
  "safe_max_spl_db": 103.4,
  "spl_limits_db": {
    "excursion": 107.2,
    "port_velocity": null,
    "thermal": 103.4
  },
  "limited_by": "thermal",
  "worst_case_spl_loss_db": 4.025211,
  "limiter_dbfs": -1.6,
  "limiter_sufficient": true,
  "cross_checks_agree": true
}
```

`spl_limits_db` is the most useful part for planning. It has the safe level of each limit on its own, so you see what the next upgrade would
bring. `null` means that there is no port.

### An invalid value

```sh
python3 examples/driver-excursion/verify_driver_limits.py --spl 200; echo "exit $?"
```

```text
error: --spl: must be a finite number from 40 to 160 dB
exit 2
```

The message goes to stderr, and stdout stays empty, also with `--json`. The same happens for values that contradict each other, such as a port
on a sealed cabinet:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --port-diameter 100; echo "exit $?"
```

```text
error: --port-diameter: cannot be given together with a sealed enclosure
exit 2
```

## All presets

The first five belong to the script, and the last four to the advisor. All are made-up examples and not products.

| Preset | Status | Excursion, of Xmax | Port air | Coil | Safe level | Limited by |
|---|---|---|---|---|---|---|
| `sealed-12in-garage-sub` | `PASS` | 6.87 mm, 49.1 % | No port | 50 °C | 102.2 dB | `excursion` |
| `ported-15in-protected` | `PASS` | 9.07 mm, 64.8 % | 12.1 m/s | 65 °C | 103.8 dB | `excursion` |
| `ported-unloaded-no-hpf-fail` | `FAIL` | 25.20 mm, 180.0 % | 56.0 m/s | 65 °C | 91.6 dB | `port_velocity` |
| `undersized-port-chuff-fail` | `FAIL` | 9.07 mm, 64.8 % | 38.6 m/s | 65 °C | 94.8 dB | `port_velocity` |
| `long-session-thermal-warn` | `WARN` | 7.72 mm, 55.1 % | No port | 170 °C | 103.4 dB | `thermal` |
| `bookshelf_6_5_45hz_no_hpf` | `FAIL` | 7.69 mm, 153.8 % | 17.9 m/s | 70 °C | 89.3 dB | `excursion` |
| `bookshelf_6_5_80hz_hpf` | `PASS` | 2.43 mm, 48.7 % | 5.1 m/s | 70 °C | 98.8 dB | `thermal` |
| `sub_12_ported_3in_port` | `WARN` | 10.90 mm, 77.8 % | 20.2 m/s | 70 °C | 100.5 dB | `port_velocity` |
| `sub_12_ported_4in_port` | `PASS` | 10.90 mm, 77.8 % | 11.3 m/s | 70 °C | 102.2 dB | `excursion` |

The outputs below are complete.

### Sealed 12 inch: PASS

A sealed subwoofer under the workbench, 98 dB down to 30 Hz. Half of Xmax is left, and there is no port that could make noise.

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset sealed-12in-garage-sub; echo "exit $?"
```

```text
Driver Limits Verifier: sealed-12in-garage-sub
sealed 12 inch subwoofer at 98 dB down to 30 Hz
Status: PASS

Inputs:
  enclosure:           sealed
  sd_cm2:              480
  xmax_mm:             14
  xmech_mm:            22
  target_spl_db:       98
  frequency_hz:        30
  continuous_power_w:  60
  rated_power_w:       300

Estimates:
  Cone excursion:      6.87 mm one-way, 49.1 % of Xmax (14 mm), 31.2 % of Xmech (22 mm)
  Port air velocity:   not applicable (sealed)
  Voice coil:          50 C, 0.48 dB power compression, 20.0 % of the rated power
  Safe maximum SPL:    102.2 dB at 1 m, limited by excursion
  High-pass:           23.6 Hz, order 4 (recommended)
  Limiter:             -1 dBFS (recommended)

Checks:
  [pass] excursion: The cone moves 6.87 mm one-way at 30 Hz, 49.1 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 31.2 % of Xmech (22 mm).
  [pass] thermal_power: 60 W continuous is 20.0 % of the rated 300 W.
  [pass] coil_temperature: The voice coil settles near 50 C.
  [pass] power_compression: The hot coil costs 0.48 dB of power.

Recommendations:
  - Set a high-pass of order 4 at 23.6 Hz and a limiter at -1 dBFS in CamillaDSP.

Cross-checks with direct calls: 11 of 11 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: PASS
exit 0
```

### Ported 15 inch, protected: PASS

The party subwoofer, with its high-pass in place and a port of 125 mm.

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-15in-protected; echo "exit $?"
```

```text
Driver Limits Verifier: ported-15in-protected
ported 15 inch subwoofer tuned to 28 Hz, with a high-pass that keeps it above 25 Hz
Status: PASS

Inputs:
  enclosure:           ported
  sd_cm2:              830
  xmax_mm:             14
  xmech_mm:            22
  target_spl_db:       102
  frequency_hz:        25
  fb_hz:               28
  port_diameter_mm:    125
  port_count:          1
  continuous_power_w:  120
  rated_power_w:       400

Estimates:
  Cone excursion:      9.07 mm one-way, 64.8 % of Xmax (14 mm), 41.2 % of Xmech (22 mm)
  Port air velocity:   12.1 m/s, Mach 0.035, through 122.7 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Voice coil:          65 C, 0.71 dB power compression, 30.0 % of the rated power
  Safe maximum SPL:    103.8 dB at 1 m, limited by excursion
  High-pass:           22.6 Hz, order 4 (recommended)
  Limiter:             -1 dBFS (recommended)

Checks:
  [pass] excursion: The cone moves 9.07 mm one-way at 25 Hz, 64.8 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 41.2 % of Xmech (22 mm).
  [pass] port_velocity: The air in the port reaches 12.1 m/s (Mach 0.035) at 25 Hz.
  [pass] tuning: 25 Hz is in the range that the tuning of 28 Hz supports.
  [pass] thermal_power: 120 W continuous is 30.0 % of the rated 400 W.
  [pass] coil_temperature: The voice coil settles near 65 C.
  [pass] power_compression: The hot coil costs 0.71 dB of power.

Recommendations:
  - Set a high-pass of order 4 at 22.6 Hz and a limiter at -1 dBFS in CamillaDSP.

Cross-checks with direct calls: 16 of 16 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: PASS
exit 0
```

### Ported 15 inch without a high-pass: FAIL

The same cabinet gets 15 Hz at full level. Three checks fail. The one for the tuning only warns, but it carries the most important sentence: the
real excursion is higher than stated.

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-unloaded-no-hpf-fail; echo "exit $?"
```

```text
Driver Limits Verifier: ported-unloaded-no-hpf-fail
BROKEN example: the same ported cabinet without a high-pass, at 15 Hz, far below its tuning
Status: FAIL

Inputs:
  enclosure:           ported
  sd_cm2:              830
  xmax_mm:             14
  xmech_mm:            22
  target_spl_db:       102
  frequency_hz:        15
  fb_hz:               28
  port_diameter_mm:    125
  port_count:          1
  continuous_power_w:  120
  rated_power_w:       400

Estimates:
  Cone excursion:      25.20 mm one-way, 180.0 % of Xmax (14 mm), 114.6 % of Xmech (22 mm)
  Port air velocity:   56.0 m/s, Mach 0.163, through 122.7 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Voice coil:          65 C, 0.71 dB power compression, 30.0 % of the rated power
  Safe maximum SPL:    91.6 dB at 1 m, limited by port_velocity
  High-pass:           22.6 Hz, order 4 (recommended)
  Limiter:             -11.4 dBFS (recommended)

Checks:
  [fail] excursion: The cone moves 25.20 mm one-way at 15 Hz, 180.0 % of Xmax (14 mm).
  [fail] mechanical_limit: The cone uses 114.6 % of Xmech (22 mm).
  [fail] port_velocity: The air in the port reaches 56.0 m/s (Mach 0.163) at 15 Hz.
  [warn] tuning: 15 Hz is below 0.8 of the tuning of 28 Hz, where the port no longer holds the cone. The real excursion is higher than stated.
  [pass] thermal_power: 120 W continuous is 30.0 % of the rated 400 W.
  [pass] coil_temperature: The voice coil settles near 65 C.
  [pass] power_compression: The hot coil costs 0.71 dB of power.

Recommendations:
  - Stay well below 96.9 dB at 15 Hz, raise the high-pass, or use more or larger drivers.
  - Turn down now: beyond Xmech the coil hits the back plate or the suspension tears.
  - Use at least 404 cm^2 of port: one of 227 mm or two of 161 mm. With the present 125 mm it takes 4. A larger port has to be longer for the same tuning.
  - Put a high-pass at 22.4 Hz or above.
  - Play at most 91.6 dB at 1 m instead of 102 dB.
  - Set a high-pass of order 4 at 22.6 Hz and a limiter at -11.4 dBFS in CamillaDSP.

Cross-checks with direct calls: 16 of 16 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - Far below the tuning the port no longer holds the cone, and the excursion is that of a closed box. The real one is higher than stated.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: FAIL
exit 1
```

### Port too small: FAIL

Only the port fails. This is the cabinet that sounds fine at low volume and starts to huff at the party.

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset undersized-port-chuff-fail; echo "exit $?"
```

```text
Driver Limits Verifier: undersized-port-chuff-fail
BROKEN example: the protected ported cabinet with a port of only 70 mm
Status: FAIL

Inputs:
  enclosure:           ported
  sd_cm2:              830
  xmax_mm:             14
  xmech_mm:            22
  target_spl_db:       102
  frequency_hz:        25
  fb_hz:               28
  port_diameter_mm:    70
  port_count:          1
  continuous_power_w:  120
  rated_power_w:       400

Estimates:
  Cone excursion:      9.07 mm one-way, 64.8 % of Xmax (14 mm), 41.2 % of Xmech (22 mm)
  Port air velocity:   38.6 m/s, Mach 0.112, through 38.5 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Voice coil:          65 C, 0.71 dB power compression, 30.0 % of the rated power
  Safe maximum SPL:    94.8 dB at 1 m, limited by port_velocity
  High-pass:           22.6 Hz, order 4 (recommended)
  Limiter:             -8.2 dBFS (recommended)

Checks:
  [pass] excursion: The cone moves 9.07 mm one-way at 25 Hz, 64.8 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 41.2 % of Xmech (22 mm).
  [fail] port_velocity: The air in the port reaches 38.6 m/s (Mach 0.112) at 25 Hz.
  [pass] tuning: 25 Hz is in the range that the tuning of 28 Hz supports.
  [pass] thermal_power: 120 W continuous is 30.0 % of the rated 400 W.
  [pass] coil_temperature: The voice coil settles near 65 C.
  [pass] power_compression: The hot coil costs 0.71 dB of power.

Recommendations:
  - Use at least 87 cm^2 of port: one of 106 mm or two of 75 mm. With the present 70 mm it takes 3. A larger port has to be longer for the same tuning.
  - Play at most 94.8 dB at 1 m instead of 102 dB.
  - Set a high-pass of order 4 at 22.6 Hz and a limiter at -8.2 dBFS in CamillaDSP.

Cross-checks with direct calls: 16 of 16 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: FAIL
exit 1
```

### Hours in a hot garage: WARN

The cone has plenty of room, and the coil has not. Note the exit status of 0.

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset long-session-thermal-warn; echo "exit $?"
```

```text
Driver Limits Verifier: long-session-thermal-warn
the sealed subwoofer for hours at 90 % of its rated power in a garage of 35 C
Status: WARN

Inputs:
  enclosure:           sealed
  sd_cm2:              480
  xmax_mm:             14
  xmech_mm:            22
  target_spl_db:       104
  frequency_hz:        40
  continuous_power_w:  270
  rated_power_w:       300
  ambient_c:           35

Estimates:
  Cone excursion:      7.72 mm one-way, 55.1 % of Xmax (14 mm), 35.1 % of Xmech (22 mm)
  Port air velocity:   not applicable (sealed)
  Voice coil:          170 C, 2.01 dB power compression, 90.0 % of the rated power
  Safe maximum SPL:    103.4 dB at 1 m, limited by thermal
  High-pass:           33.3 Hz, order 4 (recommended)
  Limiter:             -1.6 dBFS (recommended)

Checks:
  [pass] excursion: The cone moves 7.72 mm one-way at 40 Hz, 55.1 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 35.1 % of Xmech (22 mm).
  [warn] thermal_power: 270 W continuous is 90.0 % of the rated 300 W.
  [pass] coil_temperature: The voice coil settles near 170 C.
  [warn] power_compression: The hot coil costs 2.01 dB of power.

Recommendations:
  - Reduce the continuous power, give the driver pauses to cool, or share the power among more drivers.
  - Do not turn up to make up for it, which only adds heat. Use a more efficient or a second driver.
  - Play at most 103.4 dB at 1 m instead of 104 dB.
  - Set a high-pass of order 4 at 33.3 Hz and a limiter at -1.6 dBFS in CamillaDSP.

Cross-checks with direct calls: 11 of 11 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: WARN
exit 0
```

### A preset of the advisor

`--advisor-preset` runs the presets of the [advisor page](../driver-excursion-advisor.md#presets) through the same report. This is a 6.5 inch
bookshelf speaker that gets bass down to 45 Hz:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --advisor-preset bookshelf_6_5_45hz_no_hpf; echo "exit $?"
```

```text
Driver Limits Verifier: bookshelf_6_5_45hz_no_hpf
6.5 inch bookshelf speaker that gets bass down to 45 Hz
Status: FAIL

Inputs:
  enclosure:           ported
  sd_cm2:              135
  xmax_mm:             5
  xmech_mm:            10
  target_spl_db:       95
  frequency_hz:        45
  fb_hz:               50
  port_diameter_mm:    50.8
  port_count:          1
  continuous_power_w:  20
  rated_power_w:       60

Estimates:
  Cone excursion:      7.69 mm one-way, 153.8 % of Xmax (5 mm), 76.9 % of Xmech (10 mm)
  Port air velocity:   17.9 m/s, Mach 0.052, through 20.3 cm^2 (warns from 17 m/s or Mach 0.05, fails from 34 m/s or Mach 0.1)
  Voice coil:          70 C, 0.78 dB power compression, 33.3 % of the rated power
  Safe maximum SPL:    89.3 dB at 1 m, limited by excursion
  High-pass:           62.4 Hz, order 4 (recommended)
  Limiter:             -6.7 dBFS (recommended)

Checks:
  [fail] excursion: The cone moves 7.69 mm one-way at 45 Hz, 153.8 % of Xmax (5 mm).
  [pass] mechanical_limit: The cone uses 76.9 % of Xmech (10 mm).
  [warn] port_velocity: The air in the port reaches 17.9 m/s (Mach 0.052) at 45 Hz.
  [pass] tuning: 45 Hz is in the range that the tuning of 50 Hz supports.
  [pass] thermal_power: 20 W continuous is 33.3 % of the rated 60 W.
  [pass] coil_temperature: The voice coil settles near 70 C.
  [pass] power_compression: The hot coil costs 0.78 dB of power.

Recommendations:
  - Stay well below 91.3 dB at 45 Hz, raise the high-pass, or use more or larger drivers.
  - Use at least 21 cm^2 of port: one of 53 mm or two of 37 mm. With the present 50.8 mm it takes 2. A larger port has to be longer for the same tuning.
  - Play at most 89.3 dB at 1 m instead of 95 dB.
  - Set a high-pass of order 4 at 62.4 Hz and a limiter at -6.7 dBFS in CamillaDSP.

Cross-checks with direct calls: 16 of 16 agree

Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.

Notes:
  - The presets are made-up examples, not products. Use the values of the data sheet of your driver; Xmax and Xmech are one-way.
  - The advisor cannot see whether a high-pass is really set. It judges the stated frequency as the lowest one at the target level.
  - The cross-checks compare the advisor with itself. They show that the values were passed on correctly, not that the model fits a real driver.

Safety note: Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
Result: FAIL
exit 1
```

With an 80 Hz high-pass and a subwoofer for the rest, the same speaker passes: `--advisor-preset bookshelf_6_5_80hz_hpf`.

## What the cross-checks prove

After the audit, the script calls the single functions of the advisor directly and compares the results: 11 comparisons for a sealed
cabinet, 16 for a ported one. If one differs, it is marked `[DIFFERS]`, and the status becomes `FAIL`.

| They show | They do not show |
|---|---|
| Your options reached the audit unchanged | That the values you typed are right |
| The audit and its single functions give the same figures | That the formulas fit a real driver |
| The limiter is from -12.0 to -0.1 dBFS and fits the safe level | That 0 dBFS plays at your target level |
| The verdict is that of the worst check | That the thresholds are right for your ears and your driver |

**The advisor is compared with itself.** A wrong formula would be wrong on both sides, and they would agree. Of the three safe levels, only the
one for the excursion is recalculated. "16 of 16 agree" means that the script works, not that the subwoofer is safe.

## What this does not check

**The filter and the settings**

- **It cannot see whether a high-pass is really set.** It judges the lowest frequency that you state. Nothing reads your CamillaDSP configuration.
- **It changes nothing.** The high-pass and the limiter are recommendations until you set them.
- **The limiter assumes that 0 dBFS plays at the target level.** It does not know your gain.

**The cone**

- **Below the tuning the excursion is too low.** The closed-box formula is used for ported cabinets too. Near Fb it is too high, which is
  cautious. Below about 0.7 x Fb it is too low, which is not.
- **Playing below 0.8 x Fb only warns.** If the calculated excursion, port and heat are within their limits, there is no `FAIL`. At 86 dB even
  the unloaded preset gets just a `WARN` and exits with 0. Treat this warning as a stop sign:

```sh
python3 examples/driver-excursion/verify_driver_limits.py --preset ported-unloaded-no-hpf-fail --spl 86 | grep -E '^Status|\[|^Result'
```

```text
Status: WARN
  [pass] excursion: The cone moves 3.99 mm one-way at 15 Hz, 28.5 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 18.2 % of Xmech (22 mm).
  [pass] port_velocity: The air in the port reaches 8.9 m/s (Mach 0.026) at 15 Hz.
  [warn] tuning: 15 Hz is below 0.8 of the tuning of 28 Hz, where the port no longer holds the cone. The real excursion is higher than stated.
  [pass] thermal_power: 120 W continuous is 30.0 % of the rated 400 W.
  [pass] coil_temperature: The voice coil settles near 65 C.
  [pass] power_compression: The hot coil costs 0.71 dB of power.
Result: WARN
```

- **No room gain, no equalizer, no distortion and no nonlinear suspension.** A bass boost of 6 dB doubles the excursion. Add it to `--spl`
  yourself.
- **One driver, one sine, at 1 m.** Farther away you need more level, and the script does not convert it.
- **It does not know the box.** The volume, the alignment and the response are not inputs. For those, use the
  [enclosure advisor](../enclosure-advisor.md).

**The port**

- **Below Fb the velocity is an upper estimate.** It is multiplied by Fb / frequency.
- **No flares, bends, length or noise level.** It judges the air velocity, not what you hear, and cannot promise a silent port.

**The heat**

- **A linear steady-state model with a typical rise**, not a measurement of your driver. It knows no duration, no pauses and no single peaks.
- **`--power` and `--spl` are independent.** With a higher `--spl` alone, the coil stays as cool as before. The script does not check that the
  power fits the level, or that your amplifier can deliver it.

The advisor page has [its own list](../driver-excursion-advisor.md#limitations).

## Before the party

1. Copy Sd, Xmax, Xmech and the rated power from the data sheet. Make sure that Xmax is one-way.
2. Measure the tuning of the finished cabinet. The drawing is only a plan.
3. Run the script with **all** your values, and read the `Inputs` block.
4. Solve every `FAIL`. Read every `WARN`, and never accept the one named `tuning`.
5. Set the high-pass and the limiter, and lint the configuration.
6. Start quietly. Listen for rattling and huffing on the deepest track you have.
7. Look in after an hour. If the bass has faded or something smells, turn down.

## Run the tests

```sh
python3 -m unittest examples/driver-excursion/test_driver_limits.py
```

```text
...................................................................................................................
----------------------------------------------------------------------
Ran 115 tests in 0.944s

OK
```

They need no network and no audio device. They check the presets, every option, the limits, the refusals and the cross-checks. Like the
script, they say nothing about real speakers.

## Where next

- [Driver excursion advisor](../driver-excursion-advisor.md): all functions, formulas and limits, and the use from Python.
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): choose, size and tune the cabinet.
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): make the level at 0 dBFS a known one.
- [Limiter advisor](../limiter-advisor.md): a ceiling from the voltage and the rating of the driver.
- [DSP linter](../dsp-linter.md) and the [CamillaDSP safety linting guide](camilladsp-safety-linting-guide.md): check the filters before they
  play.
- [Multi-sub walkthrough](multi-sub-walkthrough.md): share the work among several subwoofers.
- [Measurement walkthrough](measurement-walkthrough.md): find out what the room really does.
