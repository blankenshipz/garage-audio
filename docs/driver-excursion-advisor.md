# Driver excursion advisor

A small speaker that is asked for deep bass does not simply get quieter. Its cone runs out of travel, its port starts to puff, and its voice
coil gets hot. The driver excursion advisor estimates all three for one driver, one cabinet and one level. It says what gives up first, how
loud is still safe, and where to put the high-pass and the limiter. The code is in `garage_audio/driver_excursion_advisor.py` (standard
library only) and is used [from Python](#quickstart) or as a [command](#command-line).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is an estimate, not a measurement.** Everything is calculated from the values you type in. Read the [limitations](#limitations) first.
To design a cabinet and its port, see the [enclosure advisor](enclosure-advisor.md). For the limiter itself, see the
[limiter advisor](limiter-advisor.md).

## Safety

- **Start quietly, and turn down at once if a driver rattles, clacks, bottoms out or smells.** A `pass` does not overrule your ears.
- **A ported cabinet needs a subsonic high-pass.** Below the tuning nothing holds the cone.
- **Set the filter and the limiter before you turn up**, not after.
- **Protect your ears.** The levels here are for 1 m, and long listening at 85 dBA and above can damage hearing. The advisor does not judge
  that.
- **Let a hot driver cool down before you touch it.** The metal parts can burn you.

## Functions

| Function | What it does |
|---|---|
| `audit_driver_stress(...)` | Judges the whole situation and returns the [report](#report). Most people only need this |
| `piston_area(nominal_diameter_in)` | Sd in cm², estimated from the nominal diameter |
| `excursion_for_spl(target_spl_db, frequency_hz, sd_cm2, loading='half_space')` | The one-way peak excursion in mm that a level needs |
| `spl_for_excursion(x_peak_mm, frequency_hz, sd_cm2, loading='half_space')` | The level at 1 m that an excursion gives |
| `speed_of_sound(ambient_c=20.0)` | In m/s |
| `port_area(port_diameter_mm, port_count=1)` | The total area of round ports in cm² |
| `port_air_velocity(x_peak_mm, sd_cm2, fb_hz, port_area_cm2)` | The peak air velocity at the tuning in m/s |
| `recommend_port(x_peak_mm, sd_cm2, fb_hz, ambient_c=20.0, port_diameter_mm=None)` | The smallest ports that stay below the warning limit |
| `coil_temperature(continuous_power_w, rated_power_w, ambient_c=20.0, rated_coil_rise_c=150.0)` | The steady coil temperature in °C |
| `resistance_ratio(coil_c, coil_material='copper')` | R_hot / R_cold |
| `power_compression(coil_c, coil_material='copper')` | The loss in dB |
| `recommend_highpass(x_peak_mm, xmax_mm, frequency_hz, enclosure, fb_hz=None)` | The [high-pass](#protection) in Hz |
| `clamp_limiter(limiter_dbfs)` | The nearest ceiling from -12.0 to -0.1 dBFS |
| `assert_limiter(limiter_dbfs)` | Returns the ceiling, or raises if it is outside that range |
| `list_presets()` | The [presets](#presets) |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |
| `main(argv)` | The [command line](#command-line) |

## Quickstart

Run the examples from the root of the checkout, the Python ones with `PYTHONPATH=. python3 -B`. The block after each example is its output.
All drivers are made up.

```python
from garage_audio import driver_excursion_advisor as advisor

report = advisor.audit_driver_stress(
    enclosure='ported', sd_cm2=480, xmax_mm=14, xmech_mm=22, target_spl_db=104, frequency_hz=30,
    fb_hz=28, port_diameter_mm=101.6, continuous_power_w=160, rated_power_w=300, ambient_c=35)
print(report['status'], '- safe up to', report['safe_max_spl_db'], 'dB, limited by', report['limited_by'])
for check in report['checks']:
    print(check['status'], check['name'])
for text in report['recommendations']:
    print('*', text)
```

```text
warn - safe up to 102.2 dB, limited by excursion
warn excursion
pass mechanical_limit
pass port_velocity
pass tuning
pass thermal_power
pass coil_temperature
pass power_compression
* Stay well below 104.2 dB at 30 Hz, raise the high-pass, or use more or larger drivers.
* Play at most 102.2 dB at 1 m instead of 104 dB.
* Set a high-pass of order 4 at 33.3 Hz and a limiter at -2.8 dBFS in CamillaDSP.
```

What you need from the data sheet: **Sd**, **Xmax** (one-way), the **RMS or AES power rating** and, if it is stated, **Xmech**. From the
cabinet: whether it is ported, the tuning **Fb** and the size of the port.

`frequency_hz` is the most important value: **the lowest frequency that is really played at the target level.** With a high-pass, that is
about the frequency of the filter. Without one, it is the deepest note of the music.

The functions can be used on their own:

```python
from garage_audio import driver_excursion_advisor as advisor

for frequency in (80, 40, 20):
    travel = advisor.excursion_for_spl(90, frequency, 135)
    louder = advisor.excursion_for_spl(96.02, frequency, 135)
    print(f'{frequency} Hz: {travel:.2f} mm for 90 dB, {louder:.2f} mm for 96.02 dB')

port = advisor.recommend_port(x_peak_mm=11, sd_cm2=480, fb_hz=28)
for option in port['options']:
    print(option['count'], 'x', option['min_diameter_mm'], 'mm =', option['min_diameter_in'], 'inch')
```

```text
80 Hz: 1.37 mm for 90 dB, 2.74 mm for 96.02 dB
40 Hz: 5.47 mm for 90 dB, 10.95 mm for 96.02 dB
20 Hz: 21.89 mm for 90 dB, 43.79 mm for 96.02 dB
1 x 84.0 mm = 3.31 inch
2 x 59.0 mm = 2.32 inch
3 x 49.0 mm = 1.93 inch
4 x 42.0 mm = 1.65 inch
```

**Half the frequency takes four times the excursion, and 6 dB more takes twice.** That is why a high-pass helps so much more than turning
down a little.

## Command line

```sh
python3 -m garage_audio.driver_excursion_advisor --enclosure sealed --sd 480 --xmax 14 --spl 95 --frequency 30 --power 50 --rated-power 300; echo "exit $?"
```

```text
Driver stress: PASS
  Excursion          4.87 mm, 34.8 % of Xmax
  Xmax-limited SPL   104.2 dB at 1 m
  Port air velocity  not applicable (sealed)
  Voice coil         45 C, 0.41 dB power compression
  Safe maximum SPL   101.8 dB at 1 m, limited by thermal
  High-pass          20 Hz
  Limiter            -1 dBFS
Checks:
  [pass] excursion: The cone moves 4.87 mm one-way at 30 Hz, 34.8 % of Xmax (14 mm).
  [pass] thermal_power: 50 W continuous is 16.7 % of the rated 300 W.
  [pass] coil_temperature: The voice coil settles near 45 C.
  [pass] power_compression: The hot coil costs 0.41 dB of power.
Recommendations:
  - Set a high-pass of order 4 at 20 Hz and a limiter at -1 dBFS in CamillaDSP.
Assumptions:
  - The cone is a rigid piston, small against the wavelength, and the excursion is the one-way peak of a sine.
  - No room gain, equalizer, distortion or nonlinear suspension is counted, and the air has the density of 20 C.
  - A ported cabinet is judged with the closed-box excursion, and the port moves all of that air at its tuning.
  - The coil temperature is the steady state of a linear model from the rated power, not a measurement.
  - The stated continuous power is what the target level needs, and 0 dBFS plays at the target level.
Read-only: nothing was changed. This is an estimate from stated values and replaces neither the data sheet nor a measurement. Start quietly, and turn down at once if a driver rattles, bottoms out or smells.
exit 0
```

| Option | Python name | Meaning |
|---|---|---|
| `--preset` | `preset` | A [preset](#presets). Other options replace its values |
| `--enclosure` | `enclosure` | `sealed` or `ported`, required |
| `--sd` | `sd_cm2` | Cone area in cm² |
| `--diameter` | `nominal_diameter_in` | Nominal diameter in inch, instead of `--sd` |
| `--xmax` | `xmax_mm` | One-way linear excursion in mm, required |
| `--xmech` | `xmech_mm` | One-way mechanical limit in mm. Without it, that check is left out |
| `--spl` | `target_spl_db` | The wanted level in dB at 1 m, required |
| `--frequency` | `frequency_hz` | The lowest frequency at that level in Hz, required |
| `--loading` | `loading` | `half_space` (on the floor or in a wall, the default) or `free_field` |
| `--fb` | `fb_hz` | Tuning in Hz, required for `ported` |
| `--port-area` | `port_area_cm2` | Total port area in cm² |
| `--port-diameter` | `port_diameter_mm` | Inside diameter of a port in mm, instead of `--port-area` |
| `--port-count` | `port_count` | Number of equal ports, default 1 |
| `--power` | `continuous_power_w` | Continuous power that the level needs in W, required |
| `--rated-power` | `rated_power_w` | Thermal (RMS or AES) rating of the driver in W, required |
| `--coil` | `coil_material` | `copper` (default) or `aluminum` |
| `--ambient` | `ambient_c` | Temperature of the garage in °C, default 20 |
| `--coil-rise` | `rated_coil_rise_c` | Temperature rise of the coil at the rated power in °C, default 150 |
| `--json` | | Print the whole [report](#report) as JSON |
| `--list-presets` | | Print the presets and exit |

| Exit status | Meaning |
|---|---|
| 0 | `pass` or `warn`, and for `--list-presets` |
| 1 | `fail` |
| 2 | A [refused value](#input-limits-and-errors) or wrong arguments |

**A `warn` also exits with 0.** To stop on warnings too, look at `status` in the JSON report:

```sh
python3 -m garage_audio.driver_excursion_advisor --preset sub_12_ported_3in_port --json | python3 -c 'import json, sys; print(json.load(sys.stdin)["status"])'
```

```text
warn
```

## Xmax and Xmech

- **Xmax** is how far the cone can move from its rest position, in one direction, while the motor still controls it. Beyond it the
  distortion rises quickly.
- **Xmech** is where something hits or tears: the coil strikes the back plate, or the suspension is stretched to its end. Beyond it the
  driver is damaged, sometimes at the first loud note.

Both are **one-way** here. Some data sheets state the travel from peak to peak; halve that. Xmech is often not stated, and then the check is
left out. Do not guess it too high.

| Use | Status | What it means |
|---|---|---|
| Below 80 % of Xmax | `pass` | Room for peaks |
| 80 % to 100 % of Xmax | `warn` | No reserve for a louder note or a warm, softer suspension |
| Above 100 % of Xmax | `fail` | Distortion, and the way to damage |
| Above 100 % of Xmech | `fail` | Damage. Turn down now |

Typical values, **for orientation only**. They are rough ranges and not from the module; drivers of the same size differ by more than
a factor of two. Use the data sheet. The Sd is what `piston_area` estimates for that diameter:

| Nominal size | Estimated Sd | Typical one-way Xmax | Common use |
|---|---|---|---|
| 4 inch | 52 cm² | 2 to 4 mm | Small satellite |
| 5.25 inch | 89 cm² | 3 to 5 mm | Small bookshelf speaker |
| 6.5 inch | 137 cm² | 3 to 6 mm | Bookshelf speaker |
| 8 inch | 208 cm² | 4 to 9 mm | Large bookshelf speaker, small subwoofer |
| 10 inch | 341 cm² | 6 to 14 mm | Subwoofer |
| 12 inch | 491 cm² | 8 to 18 mm | Subwoofer |
| 15 inch | 824 cm² | 5 to 18 mm | PA woofer (low end), home subwoofer (high end) |
| 18 inch | 1186 cm² | 8 to 20 mm | Large subwoofer |

## Port noise

A port that is too small whistles, puffs and huffs, which is called chuffing. At a still higher velocity it stops working as a port, so more
power gives hardly more bass. The Mach numbers in this table are for 20 °C:

| Peak velocity | Mach | Meaning | Status |
|---|---|---|---|
| 5 m/s | 0.015 | Silent | `pass` |
| 10 m/s | 0.029 | Quiet | `pass` |
| 17 m/s | 0.050 | Chuffing starts to be heard on bass notes | `warn` |
| 25 m/s | 0.073 | Clearly audible chuffing | `warn` |
| 34 m/s | 0.099 | Loud noise and port compression | `fail` |

It **warns from 17 m/s or Mach 0.05** and **fails from 34 m/s or Mach 0.10**, whichever comes first. Sound is slower in cold air, so below
about 14.6 °C the Mach limit comes first: at 0 °C it warns from 16.6 m/s.

`recommended_port` in the report has the smallest port area that stays below the warning, and the smallest diameter for one to four ports,
rounded up to whole millimeters. `min_count` is how many ports of your present diameter it would take. **A larger port has to be longer for
the same tuning**; work that out with the [enclosure advisor](enclosure-advisor.md). That advisor has its own model and its own limits (it
fails from above 25 m/s), so the two can judge the same port differently.

Flares are not modelled. Rounded ends make a port quieter at the same velocity, so for a flared one the result is cautious. Enter the inside
diameter of the straight part.

## Heat in a summer garage

Almost all the power that goes into a driver heats its voice coil. A hot coil has a higher resistance, takes less power from the amplifier,
and plays quieter. That is power compression. Turning up to make up for it adds more heat.

A hot garage does not add much compression, but **it takes away the reserve before the coil is damaged**: each degree in the garage is a
degree in the coil. This table is for the default rise of 150 °C at the rated power. Each cell has the coil temperature and the compression
for copper / aluminum:

| Garage | 25 % of the rated power | 50 % | 80 % | 100 % |
|---|---|---|---|---|
| 0 °C | 38 °C, 0.29 / 0.30 dB | 75 °C, 0.85 / 0.87 dB | 120 °C, 1.44 / 1.47 dB | 150 °C, 1.79 / 1.83 dB |
| 20 °C | 58 °C, 0.60 / 0.61 dB | 95 °C, 1.12 / 1.15 dB | 140 °C, 1.68 / 1.71 dB | 170 °C, 2.01 / 2.05 dB |
| 30 °C | 68 °C, 0.74 / 0.76 dB | 105 °C, 1.25 / 1.28 dB | 150 °C, 1.79 / 1.83 dB | 180 °C, 2.12 / 2.16 dB |
| 40 °C | 78 °C, 0.88 / 0.91 dB | 115 °C, 1.38 / 1.41 dB | 160 °C, 1.90 / 1.94 dB | 190 °C, 2.22 / 2.27 dB |
| 50 °C | 88 °C, 1.02 / 1.04 dB | 125 °C, 1.50 / 1.53 dB | 170 °C, 2.01 / 2.05 dB | 200 °C, 2.32 / 2.37 dB |

- **From 2.0 dB it warns**, that is from a coil of about 169 °C for copper and 165 °C for aluminum.
- **From 80 % of the rated power it warns** whatever the temperature, because that is a high duty for a coil.
- **Above the rated power, or from a coil of 200 °C, it fails.** At 50 °C the rated power alone is enough for that.
- **Aluminum is lighter and loses slightly more.** The difference is below 0.1 dB in this table and no reason to choose a driver.
- **`compression_db` is the loss of electrical power.** The level can fall by up to twice as much, which is `worst_case_spl_loss_db`.

What helps: less continuous power, pauses, a more efficient driver, a second one to share the power, and a speaker out of the sun and away
from heaters. For the amplifiers, see the [rack thermal advisor](rack-thermal-advisor.md).

## Formulas

### Excursion

```text
omega  = 2 * pi * f
p_rms  = rho0 * omega^2 * Sd * X_peak / (Omega * r * sqrt(2))
SPL    = 20 * log10(p_rms / 20 uPa)
X_peak = p_rms * Omega * r * sqrt(2) / (rho0 * omega^2 * Sd)
```

`X_peak` is one-way, `r` is 1 m and `rho0` is 1.204 kg/m³. `Omega` is 2π for `half_space` and 4π for `free_field`, so `free_field` needs twice
the excursion. This is a closed box. In a ported one the port helps near the tuning, so the real excursion there is lower. Below about 0.7 Fb
it is **higher** than stated.

Without Sd it is estimated as `pi / 4 * (fraction * diameter)^2`, with a fraction of 0.80 up to 8 inch, 0.82 up to 14 inch and 0.85 above.

### Port

```text
v_peak = 2 * pi * Fb * Sd * X_peak / Sp         Sp is the total port area
v_peak = v_peak * Fb / frequency_hz             in the audit, only if frequency_hz is below Fb
c      = 331.3 * sqrt(1 + T / 273.15)           T is the ambient temperature in C
Mach   = v_peak / c
```

`X_peak` is the excursion at `frequency_hz`. Below the tuning the cone works against the port, so the port has to move more air than the
listener gets; the second line counts that. `port_air_velocity` on its own has only the first line.

### Voice coil

```text
T_coil         = T_ambient + rated_coil_rise_c * P / P_rms
R_hot / R_cold = 1 + alpha * (T_coil - 20 C)    alpha is 0.00393 / C for copper, 0.00403 / C for aluminum
compression    = 10 * log10(R_hot / R_cold)     in dB, at a constant voltage
```

The rise of 150 °C at the rated power is a typical value. If you know the real one, give it as `rated_coil_rise_c`.

### Protection

```text
high-pass = max(base, frequency_hz * sqrt(X_peak / (0.8 * Xmax)))    base is 0.8 * Fb if ported, 20 Hz if sealed
limiter   = -1 dBFS - max(0, target - safe level)                    never outside -12.0 to -0.1 dBFS
```

- **The safe level** is the highest one, rounded down to 0.1 dB, at which excursion, port and heat all stay below their warnings.
- **The high-pass** is the lowest one that keeps the cone below 80 % of Xmax at the target level, rounded up to 0.1 Hz and 500 Hz at most.
  It is a fourth-order Butterworth. It looks at the cone and the tuning, not at the port velocity.
- **The limiter assumes that 0 dBFS plays at the target level** with the present gain. If your system plays louder than that at 0 dBFS, the
  ceiling has to be lower by the difference.
- **If -12 dBFS is not enough**, `limiter_sufficient` is `false`, and the amplifier has to be turned down too.

`protection.filters` has both as CamillaDSP filters. Nothing applies them. Add them to a configuration yourself, and check it with the
[DSP linter](dsp-linter.md) before it plays:

```python
import json
from garage_audio import driver_excursion_advisor as advisor

report = advisor.audit_driver_stress(preset='bookshelf_6_5_45hz_no_hpf')
print(json.dumps(report['protection'], indent=2))
```

```text
{
  "highpass_hz": 62.4,
  "highpass_order": 4,
  "limiter_dbfs": -6.7,
  "limiter_sufficient": true,
  "filters": {
    "driver_highpass": {
      "type": "BiquadCombo",
      "parameters": {
        "type": "ButterworthHighpass",
        "freq": 62.4,
        "order": 4
      }
    },
    "driver_limiter": {
      "type": "Limiter",
      "parameters": {
        "clip_limit": -6.7,
        "soft_clip": false
      }
    }
  }
}
```

## Presets

| Preset | Sd | Xmax / Xmech | Level | Lowest frequency | Fb | Port | Power / rated | Status |
|---|---|---|---|---|---|---|---|---|
| `bookshelf_6_5_45hz_no_hpf` | 135 cm² | 5 / 10 mm | 95 dB | 45 Hz | 50 Hz | 50.8 mm | 20 / 60 W | `fail` |
| `bookshelf_6_5_80hz_hpf` | 135 cm² | 5 / 10 mm | 95 dB | 80 Hz | 50 Hz | 50.8 mm | 20 / 60 W | `pass` |
| `sub_12_ported_3in_port` | 480 cm² | 14 / 22 mm | 102 dB | 30 Hz | 28 Hz | 76.2 mm | 100 / 300 W | `warn` |
| `sub_12_ported_4in_port` | 480 cm² | 14 / 22 mm | 102 dB | 30 Hz | 28 Hz | 101.6 mm | 100 / 300 W | `pass` |

The two bookshelf presets differ only in the lowest frequency, and the two subwoofer presets only in the port. All are `ported` with one
port, `half_space`, a copper coil and 20 °C. They are made-up examples, not products.

An option next to `--preset` replaces its value. `--diameter` also replaces its Sd, `--port-area` its port diameter and count, and
`--enclosure sealed` drops its tuning and port.

## Examples

From here on, the assumptions and the safety note at the end of the output are left out. They are the same each time.

### A bookshelf speaker without a high-pass

A 6.5 inch speaker on a workbench shelf is to play 95 dB with bass down to 45 Hz:

```sh
python3 -m garage_audio.driver_excursion_advisor --preset bookshelf_6_5_45hz_no_hpf; echo "exit $?"
```

```text
Driver stress: FAIL
  Excursion          7.69 mm, 153.8 % of Xmax
  Xmax-limited SPL   91.3 dB at 1 m
  Port air velocity  17.9 m/s, Mach 0.052
  Voice coil         70 C, 0.78 dB power compression
  Safe maximum SPL   89.3 dB at 1 m, limited by excursion
  High-pass          62.4 Hz
  Limiter            -6.7 dBFS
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
exit 1
```

The heat is no problem at all. The cone would have to move half as far again as its Xmax, long before the amplifier is at its limit.

### The same speaker with an 80 Hz high-pass

```sh
python3 -m garage_audio.driver_excursion_advisor --preset bookshelf_6_5_80hz_hpf; echo "exit $?"
```

```text
Driver stress: PASS
  Excursion          2.43 mm, 48.7 % of Xmax
  Xmax-limited SPL   101.3 dB at 1 m
  Port air velocity  5.1 m/s, Mach 0.015
  Voice coil         70 C, 0.78 dB power compression
  Safe maximum SPL   98.8 dB at 1 m, limited by thermal
  High-pass          62.4 Hz
  Limiter            -1 dBFS
Checks:
  [pass] excursion: The cone moves 2.43 mm one-way at 80 Hz, 48.7 % of Xmax (5 mm).
  [pass] mechanical_limit: The cone uses 24.3 % of Xmech (10 mm).
  [pass] port_velocity: The air in the port reaches 5.1 m/s (Mach 0.015) at 50 Hz.
  [pass] tuning: 80 Hz is in the range that the tuning of 50 Hz supports.
  [pass] thermal_power: 20 W continuous is 33.3 % of the rated 60 W.
  [pass] coil_temperature: The voice coil settles near 70 C.
  [pass] power_compression: The hot coil costs 0.78 dB of power.
Recommendations:
  - Set a high-pass of order 4 at 62.4 Hz and a limiter at -1 dBFS in CamillaDSP.
exit 0
```

The same level now takes 2.43 mm instead of 7.69 mm. Leave the bass below 80 Hz to a subwoofer. The high-pass in the report, 62.4 Hz, is the
**lowest** one that protects this speaker at 95 dB. The 80 Hz filter is higher and therefore safer; do not lower it because of this line.

### A 12 inch subwoofer with a 3 inch port

```sh
python3 -m garage_audio.driver_excursion_advisor --preset sub_12_ported_3in_port; echo "exit $?"
```

```text
Driver stress: WARN
  Excursion          10.90 mm, 77.8 % of Xmax
  Xmax-limited SPL   104.2 dB at 1 m
  Port air velocity  20.2 m/s, Mach 0.059
  Voice coil         70 C, 0.78 dB power compression
  Safe maximum SPL   100.5 dB at 1 m, limited by port_velocity
  High-pass          29.6 Hz
  Limiter            -2.5 dBFS
Checks:
  [pass] excursion: The cone moves 10.90 mm one-way at 30 Hz, 77.8 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 49.5 % of Xmech (22 mm).
  [warn] port_velocity: The air in the port reaches 20.2 m/s (Mach 0.059) at 28 Hz.
  [pass] tuning: 30 Hz is in the range that the tuning of 28 Hz supports.
  [pass] thermal_power: 100 W continuous is 33.3 % of the rated 300 W.
  [pass] coil_temperature: The voice coil settles near 70 C.
  [pass] power_compression: The hot coil costs 0.78 dB of power.
Recommendations:
  - Use at least 54 cm^2 of port: one of 84 mm or two of 59 mm. With the present 76.2 mm it takes 2. A larger port has to be longer for the same tuning.
  - Play at most 100.5 dB at 1 m instead of 102 dB.
  - Set a high-pass of order 4 at 29.6 Hz and a limiter at -2.5 dBFS in CamillaDSP.
exit 0
```

The cone is fine and the coil is cool, but the port huffs. The exit status is 0, because it is only a warning.

### The same subwoofer with a 4 inch flared port

```sh
python3 -m garage_audio.driver_excursion_advisor --preset sub_12_ported_4in_port; echo "exit $?"
```

```text
Driver stress: PASS
  Excursion          10.90 mm, 77.8 % of Xmax
  Xmax-limited SPL   104.2 dB at 1 m
  Port air velocity  11.3 m/s, Mach 0.033
  Voice coil         70 C, 0.78 dB power compression
  Safe maximum SPL   102.2 dB at 1 m, limited by excursion
  High-pass          29.6 Hz
  Limiter            -1 dBFS
Checks:
  [pass] excursion: The cone moves 10.90 mm one-way at 30 Hz, 77.8 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 49.5 % of Xmech (22 mm).
  [pass] port_velocity: The air in the port reaches 11.3 m/s (Mach 0.033) at 28 Hz.
  [pass] tuning: 30 Hz is in the range that the tuning of 28 Hz supports.
  [pass] thermal_power: 100 W continuous is 33.3 % of the rated 300 W.
  [pass] coil_temperature: The voice coil settles near 70 C.
  [pass] power_compression: The hot coil costs 0.78 dB of power.
Recommendations:
  - Set a high-pass of order 4 at 29.6 Hz and a limiter at -1 dBFS in CamillaDSP.
exit 0
```

The larger area alone brings the air from 20.2 to 11.3 m/s. The flare is not in the numbers and helps on top. The new port has to be longer
to keep the tuning of 28 Hz.

### A hot garage

A sealed subwoofer runs at 280 of its 300 W for hours, on a day with 40 °C in the garage:

```sh
python3 -m garage_audio.driver_excursion_advisor --enclosure sealed --sd 480 --xmax 14 --xmech 22 --spl 95 --frequency 35 --power 280 --rated-power 300 --ambient 40; echo "exit $?"
```

```text
Driver stress: WARN
  Excursion          3.58 mm, 25.5 % of Xmax
  Xmax-limited SPL   106.9 dB at 1 m
  Port air velocity  not applicable (sealed)
  Voice coil         180 C, 2.12 dB power compression
  Safe maximum SPL   94.3 dB at 1 m, limited by thermal
  High-pass          20 Hz
  Limiter            -1.7 dBFS
Checks:
  [pass] excursion: The cone moves 3.58 mm one-way at 35 Hz, 25.5 % of Xmax (14 mm).
  [pass] mechanical_limit: The cone uses 16.3 % of Xmech (22 mm).
  [warn] thermal_power: 280 W continuous is 93.3 % of the rated 300 W.
  [pass] coil_temperature: The voice coil settles near 180 C.
  [warn] power_compression: The hot coil costs 2.12 dB of power.
Recommendations:
  - Reduce the continuous power, give the driver pauses to cool, or share the power among more drivers.
  - Do not turn up to make up for it, which only adds heat. Use a more efficient or a second driver.
  - Play at most 94.3 dB at 1 m instead of 95 dB.
  - Set a high-pass of order 4 at 20 Hz and a limiter at -1.7 dBFS in CamillaDSP.
exit 0
```

The cone hardly moves, and still the driver is in danger: 180 °C is close to where the coil fails. The same at other temperatures and with
the full 300 W:

```python
from garage_audio import driver_excursion_advisor as advisor

for watts in (150, 280, 300):
    for ambient in (20, 40, 50):
        report = advisor.audit_driver_stress(
            enclosure='sealed', sd_cm2=480, xmax_mm=14, target_spl_db=95, frequency_hz=35,
            continuous_power_w=watts, rated_power_w=300, ambient_c=ambient)
        heat = report['thermal']
        print(f"{watts} W at {ambient} C: coil {heat['coil_c']:.0f} C, {heat['compression_db']:.2f} dB, {report['status']}")
```

```text
150 W at 20 C: coil 95 C, 1.12 dB, pass
150 W at 40 C: coil 115 C, 1.38 dB, pass
150 W at 50 C: coil 125 C, 1.50 dB, pass
280 W at 20 C: coil 160 C, 1.90 dB, warn
280 W at 40 C: coil 180 C, 2.12 dB, warn
280 W at 50 C: coil 190 C, 2.22 dB, warn
300 W at 20 C: coil 170 C, 2.01 dB, warn
300 W at 40 C: coil 190 C, 2.22 dB, warn
300 W at 50 C: coil 200 C, 2.32 dB, fail
```

Half the power is the best cooling. It costs 3 dB.

### An invalid value

```sh
python3 -m garage_audio.driver_excursion_advisor --preset sub_12_ported_4in_port --xmax nan; echo "exit $?"
python3 -m garage_audio.driver_excursion_advisor --preset sub_12_ported_4in_port --xmech 10 --json; echo "exit $?"
```

```text
exit 2
{
  "code": "invalid_argument",
  "message": "xmech_mm: must be at least xmax_mm, which is 14 mm"
}
exit 2
error: xmax_mm: must be a finite number from 0.1 to 100 mm
```

## Report

| Field | Meaning |
|---|---|
| `schema_version`, `kind` | 1 and `driver_stress_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `status` | `pass`, `warn` or `fail` |
| `ok` | `false` only if the status is `fail` |
| `inputs` | `preset`, `enclosure`, `loading`, `target_spl_db` and `frequency_hz` as used |
| `excursion` | `x_peak_mm`, `xmax_mm`, `xmech_mm`, `sd_cm2`, `sd_source`, `xmax_utilization_pct`, `xmech_utilization_pct` and `xmax_limited_spl_db`, the level at exactly 100 % of Xmax |
| `port_velocity` | `peak_velocity_mps`, `mach`, `speed_of_sound_mps`, `fb_hz`, `port_area_cm2`, `port_diameter_mm`, `port_count` and `recommended_port`. `null` for a sealed cabinet |
| `thermal` | `continuous_power_w`, `rated_power_w`, `power_utilization_pct`, `coil_material`, `ambient_c`, `rated_coil_rise_c`, `coil_rise_c`, `coil_c`, `reference_c`, `resistance_ratio`, `compression_db` and `worst_case_spl_loss_db` |
| `safe_max_spl_db`, `limited_by` | The [safe level](#protection), and which of the limits it comes from |
| `spl_limits_db` | The limits on their own: `excursion`, `port_velocity` and `thermal` |
| `protection` | `highpass_hz`, `highpass_order`, `limiter_dbfs`, `limiter_sufficient` and `filters` |
| `checks` | Each with `name`, `status` and `message` |
| `findings` | Every check that warns or fails, with `check`, `severity`, `message` and `recommendation` |
| `recommendations` | What to do, the advice for failures first. A `pass` has the filter settings too |
| `warnings`, `violations` | The messages that warn or fail |
| `assumptions`, `safety_note` | What the numbers rest on, and what the report is not |

Calculated values are rounded to 6 decimals and judged as reported. The report is plain JSON.

### Status rules

| Check | Fails | Warns |
|---|---|---|
| `excursion` | Above 100 % of Xmax | From 80 % of Xmax |
| `mechanical_limit` | Above 100 % of Xmech. Only checked if you give `xmech_mm` | |
| `port_velocity` | From 34 m/s or Mach 0.10 | From 17 m/s or Mach 0.05 |
| `tuning` | | `frequency_hz` is below 0.8 Fb |
| `thermal_power` | Above 100 % of the rated power | From 80 % of the rated power |
| `coil_temperature` | From 200 °C | |
| `power_compression` | | From 2.0 dB |

The worst check decides the status. `port_velocity` and `tuning` are only there for a ported cabinet.

## Input limits and errors

All limits are inclusive:

| Value | From | To |
|---|---|---|
| `sd_cm2` | 0.5 cm² | 10000 cm² |
| `nominal_diameter_in` | 0.5 inch | 34 inch |
| `xmax_mm` | 0.1 mm | 100 mm |
| `xmech_mm`, at least `xmax_mm` | 0.1 mm | 200 mm |
| `target_spl_db` | 40 dB | 160 dB |
| `frequency_hz` | 5 Hz | 500 Hz |
| `fb_hz` | 5 Hz | 200 Hz |
| `port_area_cm2` | 0.1 cm² | 10000 cm² |
| `port_diameter_mm` | 5 mm | 1000 mm |
| `port_count`, a whole number | 1 | 16 |
| `continuous_power_w`, `rated_power_w` | 0.01 W | 20000 W |
| `ambient_c` | -40 °C | 80 °C |
| `rated_coil_rise_c` | 50 °C | 250 °C |

Whatever is invalid raises `DriverExcursionAdvisorError`, a `ValueError` with a `message` and a `code`. The message starts with the name of
the value.

| `code` | When |
|---|---|
| `invalid_argument` | A wrong type, NaN, an infinity, a value outside the table, an Xmech below Xmax, or an unknown name |
| `missing_field` | A required value is missing |
| `conflict` | Two values that exclude each other: `sd_cm2` and `nominal_diameter_in`, `port_area_cm2` and a diameter or count, or a sealed cabinet with a tuning or port |
| `unsafe_limiter` | Only from `assert_limiter`: a ceiling outside -12.0 to -0.1 dBFS |

`True` and `"2"` are not numbers. Names have to be written exactly as in the tables.

```python
from garage_audio import driver_excursion_advisor as advisor

for change in ({'sd_cm2': True}, {'frequency_hz': 0}, {'xmax_mm': None, 'preset': None}, {'enclosure': 'horn'},
               {'nominal_diameter_in': 12, 'sd_cm2': 480}):
    try:
        advisor.audit_driver_stress(**{'preset': 'sub_12_ported_4in_port', 'enclosure': 'ported', 'sd_cm2': 480, **change})
    except advisor.DriverExcursionAdvisorError as error:
        print(advisor.error_payload(error))

try:
    advisor.assert_limiter(0)
except ValueError as error:
    print(error)
```

```text
{'code': 'invalid_argument', 'message': 'sd_cm2: must be a finite number from 0.5 to 10000 cm^2'}
{'code': 'invalid_argument', 'message': 'frequency_hz: must be a finite number from 5 to 500 Hz'}
{'code': 'missing_field', 'message': 'xmax_mm: is required'}
{'code': 'invalid_argument', 'message': 'enclosure: must be one of sealed, ported'}
{'code': 'conflict', 'message': 'nominal_diameter_in: cannot be given together with sd_cm2'}
limiter_dbfs: must be from -12 to -0.1 dBFS
```

The command prints the message to the standard error, or with `--json` the code and the message to the standard output. Text that is no
number at all is refused with the usage.

## Limitations

- **One driver, one sine.** Music has peaks and pauses, and several drivers share the work. For two equal drivers next to each other that play
  the same bass, enter the sum of their Sd and of their power ratings.
- **The excursion is the one of a closed box.** Below 0.8 Fb a ported cabinet gets a `tuning` warning, and there **neither the excursion nor
  the safe level can be trusted**: the real excursion can be much higher. Use the [enclosure advisor](enclosure-advisor.md), which models the
  cabinet.
- **No equalizer and no room.** A bass boost of 6 dB doubles the excursion, so add it to the target level. Walls and corners add bass, so the
  real cone often moves less than stated.
- **The level is for 1 m.** Farther away you need more. The advisor does not convert it.
- **The power is what you state.** The advisor does not check whether it fits the level. Work it out from the sensitivity of the speaker.
- **The coil model is linear and steady.** Short peaks, the slow heating of the magnet and the cooling by the moving cone are not modelled.
- **Real drivers differ from their data sheet**, often by 10 % or more, and age and temperature soften the suspension.
- **The air density is fixed** at the one of 20 °C. Only the speed of sound follows the temperature.
- **Passive radiators, horns, band-pass cabinets and transmission lines are not covered.**

## Tests

```sh
PYTHONPATH=. python3 -B -m unittest tests/driver_excursion_advisor.py
```

218 tests have to pass.

The tests are synthetic: they open no device and no network connection.

## Related pages

- [Enclosure advisor](enclosure-advisor.md): cabinet volume, tuning and port length
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md): the background, step by step
- [Limiter advisor](limiter-advisor.md) and [gain staging](gain-staging.md): the levels in front of the amplifier
- [Amplifier matching](amp-matching.md): how much power the amplifier should have
- [Crossover advisor](crossover-advisor.md): where the subwoofer takes over
- [Rack thermal advisor](rack-thermal-advisor.md): heat around the amplifiers
- [DSP linter](dsp-linter.md): checks before a configuration plays
- [Safety invariants](guides/safety-invariants.md): the rules that every part of this project keeps
