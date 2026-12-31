# Vibration isolation and rattle taming

A speaker shakes whatever it stands on. In a garage that is a workbench full of tools, a hollow shelf or a slab next to
a sheet-metal door, and you hear it as buzz. This tool tells you if your pads or feet help, how soft they have to be,
what is likely to rattle, and which narrow cut can calm what is left.

It only calculates. It opens no audio device or network connection and changes nothing. It needs Python and this
repository, no other packages.

## Quick start

1. Weigh the speaker with everything that stands on the mounts.
2. Measure how far the mounts sink under it: the height without the speaker minus the height with it, in millimetres.
   This **static deflection** decides nearly everything.
3. Run it, with the lowest frequency that the speaker plays:

   ```bash
   python3 -m garage_audio.isolation_decoupling_engine --family neoprene_pad \
     --mass-kg 28 --delta-static-mm 1.0 --f-min-operating-hz 30
   ```

4. Change the mount until 10 dB isolation is reached, tighten what rattles, and only then think about a cut.

The example setups:

```console
$ python3 -m garage_audio.isolation_decoupling_engine --list-presets
subwoofer_on_sylomer_concrete_slab      ported subwoofer on Sylomer sized for its weight, on the concrete slab
monitors_on_wood_workbench_sorbothane   ported monitor on Sorbothane hemispheres on a wooden workbench (values for one speaker)
subwoofer_bad_thin_foam_amplifies_45hz  heavy subwoofer on thin EVA foam, which resonates at 45 Hz and shakes the bench
rattling_rollup_door_and_tool_chest     subwoofer on neoprene; the door rattles at 38 Hz and the tool chest at 92 Hz
unsafe_negative_mass                    a negative mass, which is refused
unsafe_positive_rattle_boost            a request to boost at the rattle frequency, which is refused
```

`--preset NAME` loads one; other options replace its values.

## Why thin foam makes bass buzz worse

A speaker on a soft mount is a mass on a spring. It bounces at its natural frequency:

```text
f_n = sqrt(k / m) / (2 pi) = 15.76 / sqrt(static deflection in mm)
```

What reaches the bench depends on the frequency against `f_n`:

| Frequency | What the mount does |
| --- | --- |
| far below `f_n` | nothing: all of the force goes through |
| near `f_n` | **amplifies**, by 14 dB for typical foam |
| `1.41 x f_n` | nothing again, whatever the damping |
| above `1.41 x f_n` | isolates, better the higher you go |

A heavy subwoofer squashes thin EVA foam until it is nearly solid, and then it gives only about 0.1 mm more. That is an
`f_n` near 45 Hz, in the middle of the bass, so the foam amplifies the 40 to 60 Hz that makes a bench buzz:

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset subwoofer_bad_thin_foam_amplifies_45hz
Verdict: FAIL
  [fail] amplification_in_band: From 30 to 64 Hz this mount amplifies: f_n is 45.5 Hz, and it isolates only above 64.3 Hz. Worst at 45.1 Hz, by 14.2 dB.
  [fail] thin_foam: The 35 kg cabinet squashes the foam by only 0.12 mm, so foam and cabinet form a stiff spring that bounces in the bass. More of the same foam side by side is stiffer still and makes f_n higher.
  [warn] target_missed: For 10 dB at 30 Hz the mount must sink by at least 1.22 mm (now 0.12 mm): a total stiffness of at most 282.4 N/mm.
  [warn] rattle: workbench_top (typically 40-80 Hz): the mount amplifies the vibration that shakes it.
  [warn] rattle: shelving_rack (typically 30-100 Hz): the mount amplifies the vibration that shakes it.
Mount: thin_eva_foam, 35 kg, sinks 0.12 mm, 2860.3 N/mm in total, zeta 0.1
  natural frequency 45.5 Hz (peak +14.2 dB), isolates above 64.3 Hz
  at 30 Hz: +4.8 dB, 10 dB isolation NOT reached
     Hz       T        dB  zone
     18    1.184      +1.5  amplification
     20    1.237      +1.8  amplification
     25    1.424      +3.1  amplification
   31.5    1.874      +5.5  amplification
     40    3.535     +11.0  amplification
     50    3.386     +10.6  amplification
     63    1.083      +0.7  amplification
     80    0.500      -6.0  isolation
    100    0.283     -11.0  isolation
    125    0.174     -15.2  isolation
    160    0.107     -19.4  isolation
    200    0.073     -22.8  isolation
    250    0.051     -25.9  isolation
For 10 dB at 30 Hz: sink at least 1.22 mm, at most 282.4 N/mm in total (70.6 for each of 4), f_n at most 14.3 Hz
  A solid elastomer pad can do this.
Typical mounts at 30 Hz:
  sorbothane_50_duro   -12.0 dB  meets the target
  neoprene_pad          -8.0 dB
  sylomer_elastomer    -18.3 dB  meets the target
  steel_spring_mount   -38.9 dB  meets the target
  rigid_spikes          +0.3 dB
  thin_eva_foam         +4.8 dB
Rattles:
  workbench_top: high risk, the mount amplifies the vibration that shakes it.
    Isolate whatever stands on the bench, brace the span under the top, and put tools and loose hardware on a rubber mat.
    Optional cut: 45.1 Hz, -4 dB, Q 6 (estimated frequency)
  shelving_rack: high risk, the mount amplifies the vibration that shakes it.
    Anchor the rack to the wall, put rubber under its feet and between shelf and frame, and separate jars and cans that touch.
    Optional cut: 45.1 Hz, -4 dB, Q 6 (estimated frequency)
Note: A model with one mass on one spring: a flexible bench or wooden floor isolates less than this.
Note: Rubber is stiffer for vibration than for a steady load, so its real f_n is higher. Use the dynamic values of the data sheet if it has them.
```

More pieces of the same foam make it worse: they share the load, each sinks less, and `f_n` goes up. The softness has
to fit the weight.

## Size the mount

The tool gives the least static deflection and the greatest stiffness for the isolation you want at the lowest
frequency. The stiffness is the total of all mounts; the value in brackets is for one of them.

| Lowest frequency | Deflection for 10 dB, zeta 0.1 | `f_n` at most |
| --- | --- | --- |
| 20 Hz | 2.7 mm | 9.5 Hz |
| 25 Hz | 1.8 mm | 11.9 Hz |
| 30 Hz | 1.2 mm | 14.3 Hz |
| 40 Hz | 0.7 mm | 19.1 Hz |
| 50 Hz | 0.4 mm | 23.8 Hz |

* **Sorbothane** is strongly damped: it hardly bounces, but isolates a little less far above `f_n`. It suits monitors
  on a bench. Choose the hemispheres by load, so that each is inside the range on its data sheet.
* **Sylomer** and similar polyurethane is sold in grades by pressure. Divide the weight by the pad area, and pick the
  grade made for that pressure. It suits subwoofers on a slab.
* **Neoprene** pads are cheap and rather stiff. They are fine for monitors, and marginal for a subwoofer.
* **Steel springs** sink far and isolate deep bass best. They are barely damped and wobble: use housed mounts with
  snubbers, and make sure that nothing can tip over.
* **Spikes** do not isolate. They couple the speaker to the floor and stop it from sliding.

A solid rubber pad should not be compressed by more than about 15 %, so a deflection of 1.5 mm needs a pad of 10 mm or
more. The JSON report has this as `min_solid_pad_thickness_mm`.

| Family | Typical deflection | Damping ratio zeta |
| --- | --- | --- |
| `sorbothane_50_duro` | 2.5 mm | 0.3 |
| `neoprene_pad` | 1 mm | 0.08 |
| `sylomer_elastomer` | 3 mm | 0.1 |
| `steel_spring_mount` | 25 mm | 0.01 |
| `rigid_spikes` | 0.01 mm | 0.02 |
| `thin_eva_foam` | 0.12 mm | 0.1 |

These are typical values for a mount that fits its load. Your own measurement (`--delta-static-mm`), or the stiffness
from the data sheet (`--k-n-per-m`, the total of all mounts), and `--zeta` replace them.

A monitor on Sorbothane on a wooden bench:

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset monitors_on_wood_workbench_sorbothane
Verdict: PASS
Mount: sorbothane_50_duro, 9 kg, sinks 2.50 mm, 35.3 N/mm in total, zeta 0.3
  natural frequency 10.0 Hz (peak +6.0 dB), isolates above 14.1 Hz
  at 45 Hz: -16.6 dB, 10 dB isolation reached
     Hz       T        dB  zone
     18    0.588      -4.6  isolation
     20    0.481      -6.4  isolation
     25    0.329      -9.7  isolation
   31.5    0.233     -12.6  isolation
     40    0.171     -15.4  isolation
     50    0.130     -17.7  isolation
     63    0.100     -20.0  isolation
     80    0.077     -22.2  isolation
    100    0.061     -24.3  isolation
    125    0.049     -26.3  isolation
    160    0.038     -28.5  isolation
    200    0.030     -30.4  isolation
    250    0.024     -32.4  isolation
...
```

The same subwoofer as above, on Sylomer instead of foam:

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset subwoofer_bad_thin_foam_amplifies_45hz --family sylomer_elastomer
Verdict: PASS
Mount: sylomer_elastomer, 35 kg, sinks 3.00 mm, 114.4 N/mm in total, zeta 0.1
  natural frequency 9.1 Hz (peak +14.2 dB), isolates above 12.9 Hz
  at 30 Hz: -18.3 dB, 10 dB isolation reached
...
```

## Tame the garage door and the tool cabinet

The audit compares four usual suspects with the band that the speaker plays:

| `--rattle` | Typical range | Driven by |
| --- | --- | --- |
| `workbench_top` | 40 to 80 Hz | vibration |
| `steel_tool_cabinet` | 60 to 160 Hz | vibration and air |
| `rollup_garage_door` | 25 to 60 Hz | vibration and air |
| `shelving_rack` | 30 to 100 Hz | vibration |

The ranges are rough estimates; yours will differ. Large sheet metal is also driven by the sound in the air, and **no
mount stops that**. Work in this order:

1. **Find it.** Play a slow sine sweep, quietly, and walk around. Put a hand on what buzzes: if the buzz stops, that is
   it. Note the frequency.
2. **Fix it.** On a roll-up door, tighten the hinge and track bolts, fit nylon rollers and a perimeter seal, and damp
   the panels. **Do not touch the springs or cables: they are under dangerous tension.** In a tool cabinet, line the
   drawers, stick damping sheet on the side panels, and move it off the wall.
3. **Isolate** the speaker.
4. **Cut** what is left, narrowly. Give the frequency you found:

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset rattling_rollup_door_and_tool_chest
Verdict: WARN
  [warn] weak_isolation: Only 6.4 dB isolation at 28 Hz; 10 dB or more is worth having.
  [warn] target_missed: For 10 dB at 28 Hz the mount must sink by at least 1.37 mm (now 1.00 mm): a total stiffness of at most 200.8 N/mm.
  [warn] rattle: rollup_garage_door (found at 38 Hz): the mount isolates it well; the sound in the air drives it too, and no mount stops that.
  [warn] rattle: steel_tool_cabinet (found at 92 Hz): the mount isolates it well; the sound in the air drives it too, and no mount stops that.
...
  neoprene_pad          -6.4 dB
  sylomer_elastomer    -17.2 dB  meets the target
  steel_spring_mount   -37.7 dB  meets the target
  rigid_spikes          +0.3 dB
  thin_eva_foam         +4.0 dB
Rattles:
  rollup_garage_door: moderate risk, the mount isolates it well; the sound in the air drives it too, and no mount stops that.
    Tighten the hinge and track bolts, fit nylon rollers and a perimeter seal, and damp the panels. Leave the springs and cables to a door technician.
    Optional cut: 38.0 Hz, -4 dB, Q 6
  steel_tool_cabinet: moderate risk, the mount isolates it well; the sound in the air drives it too, and no mount stops that.
    Line the drawers, stick damping sheet (butyl or bitumen) on the large side panels, and stand the cabinet on rubber pads away from the wall.
    Optional cut: 92.0 Hz, -4 dB, Q 6
Note: A model with one mass on one spring: a flexible bench or wooden floor isolates less than this.
Note: Rubber is stiffer for vibration than for a steady load, so its real f_n is higher. Use the dynamic values of the data sheet if it has them.
```

The tool suggests a cut only where the mount amplifies, or for a frequency that you found. A cut makes that bass
quieter for you as well, so leave it out if the repair was enough: `--notch-gain-db 0`. A cut marked `estimated` sits
where the mount is worst, not at a rattle that anyone heard.

## CamillaDSP configuration

`--yaml` prints only the configuration, so you can save it. It is checked by [the DSP linter](dsp-linter.md) and must
pass without a warning. Replace the two placeholder device names before you use it, check the sample format, and start
with the amplifiers turned down.

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset rattling_rollup_door_and_tool_chest --layout stereo --yaml
# python3 -m garage_audio.isolation_decoupling_engine: stereo, cut-only. Placeholder device names: replace them.
# Outputs: 0 left, 1 right
# Fix the mount and the loose parts first. A cut only makes the rattle quieter, and that bass with it.
# rattle_cut_1, 38.0 Hz for rollup_garage_door: the frequency you found.
# rattle_cut_2, 92.0 Hz for steel_tool_cabinet: the frequency you found.
# No subsonic high-pass: give the port tuning if the bass driver is in a ported box.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
  rattle_cut_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 38.0
      q: 6.0
      gain: -4.0
  rattle_cut_2:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 92.0
      q: 6.0
      gain: -4.0
pipeline:
  - type: "Filter"
    channels:
      - 0
    names:
      - "rattle_cut_1"
      - "rattle_cut_2"
      - "output_limiter"
  - type: "Filter"
    channels:
      - 1
    names:
      - "rattle_cut_1"
      - "rattle_cut_2"
      - "output_limiter"
```

`--layout stereo` has the outputs left and right, `2.1` has left, right and sub. The cuts go to every output, so the sum
around the crossover stays right. If the bass driver is in a ported box, give `--port-tuning-hz`: the sub of `2.1`, or
both speakers of `stereo`, then get a subsonic high-pass.

## Safety bounds

A value outside its bounds is refused, never adjusted. The exit status is then 2, and Python code gets an
`IsolationDecouplingError`, which is a `ValueError`.

| Value | Bounds |
| --- | --- |
| `--mass-kg`, `--delta-static-mm`, `--k-n-per-m`, `--f-min-operating-hz` | above 0 |
| `--zeta` | 0 to 2 |
| `--notch-gain-db`, and the gain of `--eq` and `--shelf` | -12 to 0 dB: never a boost |
| `--notch-q`, and the Q of `--eq` | 4 to 10 |
| Q of `--shelf` | 0.4 to 0.7071 |
| `--limiter-dbfs` | -12 to -0.1, at the end of every output |
| `--subsonic-hz` | at least the larger of 18 and 0.7 times the port tuning |

NaN, infinities and booleans are refused too.

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset unsafe_negative_mass
error: mass_kg: must be a finite number from 0.01 to 5000 kg
```

```console
$ python3 -m garage_audio.isolation_decoupling_engine --preset unsafe_positive_rattle_boost --json
{
  "refused": true,
  "applied": false,
  "code": "boost_refused",
  "message": "Refused: notch_gain_db is above 0 dB. A boost feeds a rattle and costs headroom; only cuts are allowed."
}
error: Refused: notch_gain_db is above 0 dB. A boost feeds a rattle and costs headroom; only cuts are allowed.
```

The exit status is 0 for every result, also with the verdict `FAIL`. Read the verdict:

| Verdict | Meaning |
| --- | --- |
| `PASS` | no finding |
| `WARN` | less than 10 dB isolation, your target is missed, or something is likely to rattle |
| `FAIL` | the mount amplifies in the band that the speaker plays |

## From Python

```python
from garage_audio import isolation_decoupling_engine as engine

report = engine.analyze('subwoofer_bad_thin_foam_amplifies_45hz', family='sylomer_elastomer')
print(report['verdict'], report['operating']['isolation_db_at_f_min'])   # pass -18.3373
```

`--json` prints the same report. It is advice: `applied` and `live_sound_changed` are always `false`.

## Limits of the model

* One mass on one spring, moving up and down. Rocking is not calculated.
* The floor is taken as rigid. That is fair for a concrete slab, and flattering for a wooden bench or floor.
* Rubber is stiffer for vibration than for a steady load, so its real `f_n` is higher than the deflection says, and it
  gets stiffer at high frequencies. Leave some margin.
* It covers vibration through the feet, not sound through the air. For what the neighbours hear, see the
  [isolation advisor](isolation-advisor.md) and the
  [acoustic leakage engine](acoustic-leakage-neighbor-engine.md).
* For wind noise from the port, see the [port velocity advisor](port-velocity-advisor.md).

Turn the amplifiers off before you lift speakers, and secure them against falling.
