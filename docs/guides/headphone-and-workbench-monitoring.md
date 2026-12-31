# Headphone Monitoring, Hearing-Dose & Nearfield Workbench Guide

How to listen late at night on headphones, or on two small monitors at the workbench, without turning the music up over the power tools
and without asking too much of the headphone output of a USB interface. A small script checks the amplifier, the noise dose and the desk.

> **This is planning guidance, no measurement and no medical advice.** The script calculates from the values you type in. It does not know
> the true level at your eardrum. A `PASS` means that these values fit together, not that your ears are safe.

| You want to | Go to |
|---|---|
| Know the rules that always apply | [Safety first](#safety-first) |
| Check your setup | [Run the budget script](#run-the-budget-script) |
| Know if the interface drives your headphones | [Headphone amplifier](#headphone-amplifier) |
| Know how long is too long | [Hearing dose](#hearing-dose) |
| Place monitors on a bench | [Nearfield workbench](#nearfield-workbench) |
| See a FAIL and a refusal | [When it says no](#when-it-says-no) |

Files: [`workbench_hearing_budget.py`](../../examples/headphone-workbench/workbench_hearing_budget.py), standard library only, and
[its tests](../../examples/headphone-workbench/test_workbench_budget.py). The script opens no audio device, uses no network and writes
nothing. Every rule and formula is that of the [headphone and monitor advisor](../headphone-monitor-advisor.md).

## Safety first

- **Turn the volume all the way down before you put headphones on or plug them in.** Then raise it slowly. A level that was set for
  speakers, or for less sensitive headphones, can be far too loud.
- **Never raise the music to cover shop noise.** Stop the machine, wait, or use more isolation. The noise is still there under the music,
  and your ears take both.
- **Headphones and in-ear monitors (IEMs) for music are not rated hearing protection.** While tools run, wear rated protection. You also
  need to hear the machine and people who warn you, so do not work at a running machine with music in your ears.
- **If your ears ring or sound feels dull, stop and rest them.** If it does not go away, see a doctor.
- **Take breaks.** Ears get used to a loud level, so it stops feeling loud long before it stops doing harm.

## Run the budget script

Run every command from the root of the checkout. `echo $?` prints the exit status as the last line. Without options, the script uses the
preset `hd650-scarlett`:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --preset hd650-scarlett; echo $?
```

```text
Workbench hearing-dose budget
Preset: hd650-scarlett (open-back 300 ohm dynamic headphones on the headphone output of a USB audio interface)

[WARN] Headphone drive
  Headphones       300 ohm, dynamic, 97.8 dB/mW
  Amplifier        1.7 Vrms, 10 ohm output impedance
  Maximum level    107.35 dB SPL, limited by voltage
  Headroom         2.35 dB above the target of 105 dB SPL
  Damping factor   30 (1/8 rule: at least 8)
  PASS  damping_factor: The damping factor is 30.00.
  WARN  headroom: The voltage limit of the amplifier leaves 2.35 dB of headroom above the target peak; at least 3 dB is recommended.
  PASS  noise_floor: The sensitivity is 97.80 dB/mW.

[PASS] Hearing dose
  Session          120 min at 78 dBA
  NIOSH dose       4.97 %; 100 % after more than a day
  OSHA dose        4.74 %; 100 % after more than a day (only reported)
  Time budget      1209.52 min to 50 % and more than a day to 100 % of the NIOSH dose; play cap 240 min
  Shop noise       55 dBA, 53 dBA at the ear; music minus noise 25 dB
  PASS  niosh_dose: The session takes 4.97 % of the daily NIOSH dose.
  PASS  listening_level: The listening level is 78 dBA.
  PASS  session_length: The session lasts 120 min.
  PASS  shop_noise: The music is 25.00 dB above the shop noise that reaches the ear.

Recommendations:
  - To reach the target with 3 dB to spare, the amplifier needs 1.84 Vrms before its output impedance and 10.48 mW into 300 ohm. More sensitive headphones or a lower target help as well.

Notes:
  - The values of the preset are stated examples: neither measurements nor data sheet values. Replace them with your own.
  - The dose is that of the music alone. Shop noise and the rest of the day come on top.
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If your ears ring or sound feels dull, stop and rest them.

Overall verdict: WARN
0
```

The music is quiet enough here. The warning is about the amplifier: 2.35 dB of headroom is less than the recommended 3 dB.

| Status | Exit | Meaning |
|---|---|---|
| `PASS` | 0 | The advisor found no problem in the values you gave |
| `WARN` | 0 | It can work, but read every warning first |
| `FAIL` | 1 | Do not do it like this |
| Refused | 2 | An option or a value is invalid. Nothing was judged |

A script that only looks at the exit status does not see a `WARN`.

**The preset values are stated examples, neither measurements nor data sheet values of the products in the names.** Replace them with your
own. An option replaces one value of the preset, and `--help` lists all options with their limits:

| Preset | Example for | Sections |
|---|---|---|
| `hd650-scarlett` | Open-back 300 ohm dynamic headphones on a USB interface | Drive, dose |
| `sundara-umc1820` | Open-back planar headphones on a multi-channel USB interface | Drive, dose |
| `nearfield-bench-shopvac` | Two monitors on a workbench while a shop vacuum runs | Dose, workbench |

For example, for your own closed-back headphones (this page does not show the output):

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py \
  --impedance-ohm 80 --sensitivity-db 96 --amp-output-impedance-ohm 4 --amp-max-vrms 1.5 \
  --style closed_back --level-dba 75 --hours 2 --ambient-dba 50
```

## Headphone amplifier

Studio headphones with a high impedance need **voltage**, and many USB interfaces have little of it. Then the music stays too quiet or the
peaks clip. Low-impedance headphones need **current**, and there the output impedance matters more.

### Sensitivity: per mW or per Vrms

Data sheets state the sensitivity in one of two ways, and they are not the same number:

- **dB/mW**: the level at 1 mW. This is what the script expects.
- **dB/Vrms** (often dB/V): the level at 1 V. Add `--sensitivity-unit db_per_vrms`, always together with `--sensitivity-db`.

```text
dB/Vrms = dB/mW + 10 log10(1000 / Z)          Z = headphone impedance in ohm
```

At 32 ohm the two are about 15 dB apart. Mix them up, and the calculated level is wrong by that much. If the data sheet only says "dB", look
for the unit before you trust the result.

### Output impedance is a voltage divider

The output impedance of the amplifier is in series with the headphones, so they get only a part of the voltage:

```text
voltage at the headphones = amp_max_vrms * Z / (Z + output impedance)
maximum level             = dB/Vrms + 20 log10(voltage at the headphones)
headroom                  = maximum level - target peak
```

| Preset | Voltage at the headphones | Lost in the divider | Maximum level |
|---|---|---|---|
| `hd650-scarlett` | 1.65 of 1.7 Vrms | 0.28 dB | 107.35 dB SPL |
| `sundara-umc1820` | 1.25 of 2 Vrms | 4.05 dB | 110.29 dB SPL |

`--amp-max-vrms` is the largest voltage **without a load**. If the maker also states the largest power into your impedance, add
`--amp-max-power-mw`; the lower of the two limits then counts. The target peak is 105 dB SPL unless you change it with `--target-peak-spl`.
**That is room for short peaks, not a level to listen at.**

| Headroom above the target peak | Verdict |
|---|---|
| Below 0 dB | `FAIL`: the target is not reached, the amplifier clips first |
| 0 to below 3 dB | `WARN` |
| 3 dB or more | `PASS` |

**Hiss:** from 110 dB/mW the script warns, because the noise floor of an amplifier can then be heard, and a small turn of the volume is a
large step. That is typical of sensitive IEMs. Use the low gain setting, a quieter amplifier or an attenuator made for IEMs.

### Impedance and damping cheat sheet

The impedance of many headphones changes with the frequency. If the output impedance is not small beside it, the frequency response changes
too. The **1/8 rule**: the output impedance should be at most one eighth of the headphone impedance.

```text
damping factor = Z / output impedance          at least 8
```

| Headphones | Highest output impedance (Z / 8) | Damping factor at 2 ohm | At 10 ohm | At 22 ohm | dB/Vrms minus dB/mW |
|---|---|---|---|---|---|
| 16 ohm | 2 ohm | 8.0 | **1.6** | **0.7** | +18.0 dB |
| 32 ohm | 4 ohm | 16.0 | **3.2** | **1.5** | +14.9 dB |
| 80 ohm | 10 ohm | 40.0 | 8.0 | **3.6** | +11.0 dB |
| 150 ohm | 18.75 ohm | 75.0 | 15.0 | **6.8** | +8.2 dB |
| 250 ohm | 31.25 ohm | 125.0 | 25.0 | 11.4 | +6.0 dB |
| 300 ohm | 37.5 ohm | 150.0 | 30.0 | 13.6 | +5.2 dB |
| 600 ohm | 75 ohm | 300.0 | 60.0 | 27.3 | +2.2 dB |

**Bold** is below 8. What that means depends on the driver, `--driver-type`:

| Driver | Damping factor below 8 |
|---|---|
| `dynamic` | `WARN` |
| `balanced_armature` | `WARN` |
| `planar` | `PASS` with a note, because the impedance of a planar driver is nearly flat |

An output impedance below 0.001 ohm counts as 0, and the script then shows `no limit`. A low damping factor never fails: it can change the
sound, but it does no harm. The preset `sundara-umc1820` shows the planar case:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --preset sundara-umc1820; echo $?
```

```text
Workbench hearing-dose budget
Preset: sundara-umc1820 (open-back planar magnetic headphones on the headphone output of a multi-channel USB interface)

[PASS] Headphone drive
  Headphones       37 ohm, planar, 94 dB/mW
  Amplifier        2 Vrms, 22 ohm output impedance
  Maximum level    110.29 dB SPL, limited by voltage
  Headroom         5.28 dB above the target of 105 dB SPL
  Damping factor   1.68 (1/8 rule: at least 8)
  PASS  damping_factor: The damping factor is 1.68, below 8. The impedance of a planar driver is nearly flat, so its frequency response hardly changes.
  PASS  headroom: The voltage limit of the amplifier leaves 5.28 dB of headroom above the target peak.
  PASS  noise_floor: The sensitivity is 94.00 dB/mW.

[PASS] Hearing dose
  Session          90 min at 80 dBA
  NIOSH dose       5.91 %; 100 % after more than a day
  OSHA dose        4.69 %; 100 % after more than a day (only reported)
  Time budget      761.95 min to 50 % and more than a day to 100 % of the NIOSH dose; play cap 240 min
  Shop noise       60 dBA, 58 dBA at the ear; music minus noise 22 dB
  PASS  niosh_dose: The session takes 5.91 % of the daily NIOSH dose.
  PASS  listening_level: The listening level is 80 dBA.
  PASS  session_length: The session lasts 90 min.
  PASS  shop_noise: The music is 22.00 dB above the shop noise that reaches the ear.

Recommendations:
  - none

Notes:
  - The values of the preset are stated examples: neither measurements nor data sheet values. Replace them with your own.
  - The dose is that of the music alone. Shop noise and the rest of the day come on top.
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If your ears ring or sound feels dull, stop and rest them.

Overall verdict: PASS
0
```

With `--driver-type dynamic`, the same damping factor of 1.68 would be a warning.

## Hearing dose

Level and time count together. Two US limits for noise at work are common:

| | Full dose (100 %) | Exchange rate | Role in the script |
|---|---|---|---|
| **NIOSH** | 85 dBA for 480 min | Half the time for every 3 dB more | **Decides** |
| **OSHA** | 90 dBA for 480 min | Half the time for every 5 dB more | Only reported |

```text
allowed time = 480 min * 2^((reference level - level) / exchange rate)
dose         = 100 * session / allowed time          in %
```

| Average level | NIOSH allows | OSHA allows |
|---|---|---|
| 85 dBA | 480 min | 960 min |
| 88 dBA | 240 min | 633.4 min |
| 90 dBA | 151.2 min | 480 min |
| 91 dBA | 120 min | 417.9 min |
| 94 dBA | 60 min | 275.7 min |
| 97 dBA | 30 min | 181.9 min |
| 100 dBA | 15 min | 120 min |

**Plan with the NIOSH column.** At 94 dBA it is one hour, where OSHA allows more than four. The limits are for work and do not protect
everybody. **The advisor fails 100 dBA and more for any length of time**, although the formula still gives some minutes there.

| Rule of the advisor | Verdict |
|---|---|
| NIOSH dose above 100 % | `FAIL` |
| Level of 100 dBA or more | `FAIL` |
| NIOSH dose above 50 % | `WARN`: too little is left for the rest of the day |
| Session of more than 240 min | `WARN` |
| Music less than 10 dB above the shop noise at the ear | `WARN` |

`--hours` or `--minutes` is the listening time of the **whole day**, and `--level-dba` the average level at the ear. The script does not work
that level out from the volume setting or from the drive section. Nobody can guess it well by ear, so stay well below the limits.

### Shop noise and isolation

```text
noise at the ear = shop noise - isolation
margin           = music - noise at the ear          at least 10 dB
```

This is the trap in a garage. The table shows how loud the music has to be for a margin of 10 dB in a shop with 85 dBA:

| `--style` | Isolation if not stated | Noise at the ear | Music for a margin of 10 dB | NIOSH dose of the music in 2 h |
|---|---|---|---|---|
| `open_back` | 2 dB | 83 dBA | 93 dBA | 158.7 % |
| `closed_back` | 14 dB | 71 dBA | 81 dBA | 9.9 % |
| `iem_silicone` | 20 dB | 65 dBA | 75 dBA | 2.5 % |
| `iem_foam` | 28 dB | 57 dBA | 67 dBA | 0.4 % |

**Open-back headphones do almost nothing against noise.** Closed-back ones and IEMs let you listen at a lower level, but they do not make a
loud shop safe:

- The isolation values are typical, not a rating. Glasses, worn pads or a loose tip isolate less, and low frequencies leak in more.
  State your own with `--isolation-db`.
- **The dose is that of the music alone.** Two hours of shop noise at 85 dBA on bare ears are already a dose of 25 %, and the script does not
  add them.

## Nearfield workbench

Two small monitors close to you play quieter than speakers across the garage for the same level at your ears, and nothing covers your ears.
The desk is the problem:

```text
                                      ...oE
                               ....... oo
                      .........     ooo
               .......           ooo
          To...                oo
            ooo             ooo
               oo        ooo
                 ooo   oo
    =================X======================

T  tweeter        E  ear        X  reflection point on the desk (=)
.  direct path    o  path over the desk
```

Both heights are above the desk, and the distance is measured along it:

```text
direct path        = sqrt(distance^2 + (ear - tweeter)^2)
desk path          = sqrt(distance^2 + (ear + tweeter)^2)
path difference    = desk path - direct path
desk-bounce notch  = speed of sound / (2 * path difference)          speed of sound 343 m/s
reflection point   = distance * tweeter / (tweeter + ear)            from the monitor
```

The sound over the desk arrives a little later. At the notch frequency it cancels a part of the direct sound, at twice that frequency it adds
to it, and so on further up.

| Check | Rule |
|---|---|
| Desk bounce | A notch from 200 to 5000 Hz is a `WARN`. That is so on most desks |
| Driver integration | Sit at least 3 times the driver spacing away (woofer centre to tweeter centre). Closer is a `WARN` |
| Stereo triangle | Monitor spacing / listening distance from 0.85 to 1.15. Outside of that is a `WARN` |
| Tweeter tilt | Advice from 5 degrees, never a verdict |

Nothing in this section fails: a bad position spoils the sound but harms nobody. The dose section still can.

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --preset nearfield-bench-shopvac; echo $?
```

```text
Workbench hearing-dose budget
Preset: nearfield-bench-shopvac (nearfield monitors on a workbench while a shop vacuum runs)

[WARN] Hearing dose
  Session          120 min at 76 dBA
  NIOSH dose       3.13 %; 100 % after more than a day
  OSHA dose        3.59 %; 100 % after more than a day (only reported)
  Time budget      more than a day to 50 % and more than a day to 100 % of the NIOSH dose; play cap 240 min
  Shop noise       85 dBA, 85 dBA at the ear; music minus noise -9 dB
  PASS  niosh_dose: The session takes 3.13 % of the daily NIOSH dose.
  PASS  listening_level: The listening level is 76 dBA.
  PASS  session_length: The session lasts 120 min.
  WARN  shop_noise: The music is -9.00 dB above the shop noise that reaches the ear; at least 10 dB is recommended. You are fighting shop noise of 85 dBA with open-back headphones.

[WARN] Nearfield workbench
  Desk bounce      first notch 785.9 Hz, first peak 1571.8 Hz, path difference 0.218 m
  Distance         0.9 m; the drivers need 0.39 m or more
  Tweeter tilt     12.53 degrees up
  Stereo triangle  monitors 0.9 m apart, 1 times the distance
  WARN  desk_bounce: The reflection from the desk cancels the direct sound at about 785.90 Hz, within 200 to 5000 Hz, where it colours the sound most. Every desk between a monitor and a listener does this.
  PASS  driver_integration: The listener is 0.9 m away; 0.39 m or more is enough for the drivers to sum well.
  PASS  stereo_triangle: The monitors are 1.00 times the listening distance apart.

Recommendations:
  - Use closed-back headphones or in-ear monitors, or listen when the shop is quiet. Do not turn the music up to cover the noise.
  - Weaken the reflection: put a desk mat or an absorber about 0.32 m in front of the monitors, and use stands or pads that angle them at your ears. A thin mat only works at high frequencies. Raising the monitors moves the notch down but does not remove it. Do not fill the notch with EQ.
  - The shop noise alone reaches the ear with 85.00 dBA. It is not part of the dose here. Wear hearing protection until the shop is quieter.
  - Tilt the monitors up by about 13 degrees, so that the tweeters point at your ears.

Notes:
  - The values of the preset are stated examples: neither measurements nor data sheet values. Replace them with your own.
  - The dose is that of the music alone. Shop noise and the rest of the day come on top.
  - Nobody wears headphones here: open_back with 0 dB of isolation stands for an uncovered ear, so the shop noise reaches it in full.
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If your ears ring or sound feels dull, stop and rest them.

Overall verdict: WARN
0
```

- **The vacuum is 9 dB louder than the music.** Do not turn the monitors up: a margin of 10 dB would need 95 dBA. Switch the vacuum off, or
  wear hearing protection and listen later.
- The advice about closed-back headphones comes from the general rule of the advisor. It is no hint to wear them instead of protection.
- The advisor needs a headphone style. For monitors, `open_back` with 0 dB stands for bare ears, so `--style` and `--isolation-db` are refused.

### Reduce the desk bounce

1. **Find the reflection point.** Lay a small mirror on the desk. Where you see the tweeter from your seat, the desk reflects it. In the preset
   that is 0.32 m in front of the monitor.
2. **Weaken the reflection there.** Use a desk mat or, better, a thicker absorber. A thin mat only works at high frequencies. For panels, see
   [DIY acoustic panels](diy-acoustic-panels.md).
3. **Use stands or angled pads**, and point the tweeters at your ears.
4. **Clear the desk** between you and the monitors.
5. **Do not fill the notch with EQ.** A boost makes the direct sound and the reflection louder by the same amount, so they still cancel. It
   only costs headroom.

Height moves the notch but does not remove it. The other values are those of the preset:

| Tweeter above the desk | Path difference | Notch | Tilt |
|---|---|---|---|
| 0.10 m | 0.089 m | 1925 Hz | 21 degrees |
| 0.25 m | 0.218 m | 786 Hz | 13 degrees |
| 0.45 m | 0.373 m | 460 Hz | 0 degrees |

`--distance-m` moves only the listener. Change `--monitor-spacing-m` as well to keep the triangle.

### Direct and reverberant sound

Close to a speaker you hear mostly the direct sound; further away the reflections of the room take over. The level difference is the
**direct-to-reverberant ratio**. It depends on the distance, on how the speaker radiates and on how much the room absorbs. In a bare garage with
concrete and sheet metal, sitting closer is the simplest way to hear less of the room.

**This calculator does not compute that ratio.** It knows neither the room nor the speaker, only one reflection from the desk. For the room, see
[Room acoustics](../room-acoustics.md).

## JSON for scripts

`--format json`, or `--json`, prints everything: the inputs, the report of each section, the audit and the notes. The full output has
220 lines for this preset, so this example picks a few fields:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --preset nearfield-bench-shopvac --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
bench = result["reports"]["nearfield_workbench"]
picked = {name: result[name] for name in ("preset", "status", "section_status", "cross_check")}
picked["bench"] = {name: bench[name] for name in ("first_notch_hz", "reflection_point_m", "tweeter_tilt_deg", "stereo_ratio")}
print(json.dumps(picked, indent=2))'
```

```text
{
  "preset": "nearfield-bench-shopvac",
  "status": "WARN",
  "section_status": {
    "hearing_dose": "WARN",
    "nearfield_workbench": "WARN"
  },
  "cross_check": {
    "hearing_dose": true,
    "nearfield_workbench": true
  },
  "bench": {
    "first_notch_hz": 785.900606,
    "reflection_point_m": 0.321429,
    "tweeter_tilt_deg": 12.528808,
    "stereo_ratio": 1.0
  }
}
```

`status`, `section_status` and `cross_check` are the words of the script; inside `reports` they are those of the advisor, in lower case. The
script evaluates each section twice, alone and in the audit of the whole plan. `cross_check` is `true` if both agree; if not, the result is a
`FAIL`. In a pipe, `$?` is the exit status of the last command and not of the script, so read `status` instead.

## When it says no

### Too loud for too long: FAIL

Two hours at 97 dBA, where NIOSH allows 30 minutes:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --level-dba 97 --hours 2; echo $?
```

```text
Workbench hearing-dose budget
Preset: hd650-scarlett (open-back 300 ohm dynamic headphones on the headphone output of a USB audio interface)

[WARN] Headphone drive
  Headphones       300 ohm, dynamic, 97.8 dB/mW
  Amplifier        1.7 Vrms, 10 ohm output impedance
  Maximum level    107.35 dB SPL, limited by voltage
  Headroom         2.35 dB above the target of 105 dB SPL
  Damping factor   30 (1/8 rule: at least 8)
  PASS  damping_factor: The damping factor is 30.00.
  WARN  headroom: The voltage limit of the amplifier leaves 2.35 dB of headroom above the target peak; at least 3 dB is recommended.
  PASS  noise_floor: The sensitivity is 97.80 dB/mW.

[FAIL] Hearing dose
  Session          120 min at 97 dBA
  NIOSH dose       400 %; 100 % after 30 min
  OSHA dose        65.98 %; 100 % after 181.89 min (only reported)
  Time budget      15 min to 50 % and 30 min to 100 % of the NIOSH dose; play cap 240 min
  Shop noise       55 dBA, 53 dBA at the ear; music minus noise 44 dB
  FAIL  niosh_dose: The session takes 400.00 % of the daily NIOSH dose, more than the maximum of 100 %.
  PASS  listening_level: The listening level is 97 dBA.
  PASS  session_length: The session lasts 120 min.
  PASS  shop_noise: The music is 44.00 dB above the shop noise that reaches the ear.

Recommendations:
  - For 120 min, listen at no more than 88.00 dBA, or at this level for no more than 15.00 min a day.
  - To reach the target with 3 dB to spare, the amplifier needs 1.84 Vrms before its output impedance and 10.48 mW into 300 ohm. More sensitive headphones or a lower target help as well.

Notes:
  - The values of the preset are stated examples: neither measurements nor data sheet values. Replace them with your own.
  - The dose is that of the music alone. Shop noise and the rest of the day come on top.
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If your ears ring or sound feels dull, stop and rest them.

Overall verdict: FAIL
1
```

The dose is four times the daily maximum. **Turn it down first:** 3 dB less allows twice the time. The OSHA dose of 65.98 % does not change the
verdict.

### Amplifier too weak: FAIL

600 ohm headphones with 93 dB/mW on an output with 1 Vrms:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --impedance-ohm 600 --sensitivity-db 93 --amp-max-vrms 1; echo $?
```

```text
Workbench hearing-dose budget
Preset: hd650-scarlett (open-back 300 ohm dynamic headphones on the headphone output of a USB audio interface)

[FAIL] Headphone drive
  Headphones       600 ohm, dynamic, 93 dB/mW
  Amplifier        1 Vrms, 10 ohm output impedance
  Maximum level    95.07 dB SPL, limited by voltage
  Headroom         -9.93 dB above the target of 105 dB SPL
  Damping factor   60 (1/8 rule: at least 8)
  PASS  damping_factor: The damping factor is 60.00.
  FAIL  headroom: The voltage limit of the amplifier leaves -9.93 dB of headroom above the target peak: the target is not reached and the amplifier clips.
  PASS  noise_floor: The sensitivity is 93.00 dB/mW.

[PASS] Hearing dose
  Session          120 min at 78 dBA
  NIOSH dose       4.97 %; 100 % after more than a day
  OSHA dose        4.74 %; 100 % after more than a day (only reported)
  Time budget      1209.52 min to 50 % and more than a day to 100 % of the NIOSH dose; play cap 240 min
  Shop noise       55 dBA, 53 dBA at the ear; music minus noise 25 dB
  PASS  niosh_dose: The session takes 4.97 % of the daily NIOSH dose.
  PASS  listening_level: The listening level is 78 dBA.
  PASS  session_length: The session lasts 120 min.
  PASS  shop_noise: The music is 25.00 dB above the shop noise that reaches the ear.

Recommendations:
  - To reach the target with 3 dB to spare, the amplifier needs 4.43 Vrms before its output impedance and 31.63 mW into 600 ohm. More sensitive headphones or a lower target help as well.

Notes:
  - The values of the preset are stated examples: neither measurements nor data sheet values. Replace them with your own.
  - The dose is that of the music alone. Shop noise and the rest of the day come on top.
  - Read-only: nothing was changed. This judges stated values, is no measurement and is no medical advice. Turn the volume all the way down before you put headphones on or plug them in, and raise it slowly. If your ears ring or sound feels dull, stop and rest them.

Overall verdict: FAIL
1
```

The damping factor of 60 is excellent, and it does not help: the voltage is missing. Use a headphone amplifier with at least the stated
voltage, or more sensitive headphones. If you never need such peaks, a lower `--target-peak-spl` is an honest answer too. **Do not push the
output into clipping.** With a stronger amplifier, start again with the volume all the way down.

### Invalid option: exit status 2

A day has no 25 hours:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --hours 25; echo $?
```

```text
usage: workbench_hearing_budget.py [options]    (see --help)
workbench_hearing_budget.py: error: argument --hours: must be from 0.001667 to 24 h
2
```

The bench preset has no headphones, so it refuses their options instead of ignoring them:

```sh
python3 examples/headphone-workbench/workbench_hearing_budget.py --preset nearfield-bench-shopvac --impedance-ohm 300; echo $?
```

```text
usage: workbench_hearing_budget.py [options]    (see --help)
workbench_hearing_budget.py: error: --impedance-ohm: preset nearfield-bench-shopvac has no headphone_drive section
2
```

The message goes to stderr, and stdout stays empty apart from the `2` of `echo`.

## Before you listen

1. The tools are off. If not, you wear hearing protection and no music headphones.
2. The script does not say `FAIL` with **your** values, and you have read every warning.
3. The volume is all the way down **before** the headphones go on.
4. You raise it slowly, and stop at the lowest level that is enough.
5. You have set a time to stop, and you take breaks.

## What the script does not know

- The true level at the ear, the seal of a pad or a tip, and how sensitive your hearing is.
- The impedance curve of the headphones, the noise floor of the amplifier and the peaks of your music.
- Walls, the desk edge, things on the desk, how the monitors radiate, and how deep the notch is.
- Whether the sections fit together: the level of the dose is not compared with the maximum of the amplifier.

See the [limitations of the advisor](../headphone-monitor-advisor.md#limitations) for more. A speaker limiter, as in the
[limiter advisor](../limiter-advisor.md), protects drivers and not ears. To listen quietly on the garage speakers, see the
[loudness planner](../loudness-planner.md); for noise and hum, the [noise floor advisor](../noise-floor-advisor.md).
