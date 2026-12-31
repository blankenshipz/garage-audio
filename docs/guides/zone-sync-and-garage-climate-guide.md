# Zone sync, open garage door and garage climate guide

Music in the garage, at the workbench and on the driveway, with the bay door up, in January and in July. This guide lines the zones up so
that they play together, estimates what an open door does to the bass and to the neighbors, and says when cold, damp or heat means that the
equipment stays off. One small script checks all three at once, and every output on this page comes from it.

> **Status:** the preset values are **illustrative, made-up examples**, not measurements of a real garage. Everything else is **calculated**
> from them. The script and the advisors are advice only: they measure nothing, play nothing and change no setting.

> **The one rule: only delay, only cut.** The slowest zone gets no delay and the others wait for it. No zone, no season and no open door is
> a reason for a boost.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Line up garage, workbench and driveway | [Zones that arrive together](#zones-that-arrive-together) |
| Know when two arrivals colour the sound and when they echo | [Comb filter or echo](#comb-filter-or-echo) |
| Replace estimates with measured offsets | [Measure and calibrate](#measure-and-calibrate) |
| Play for the driveway without clipping | [The open garage door](#the-open-garage-door) |
| Get the balance back without a bass boost | [Less bass, and no boost](#less-bass-and-no-boost) |
| Keep the peace with the neighbors | [Spill and fences](#spill-and-fences) |
| Know whether cold equipment may be switched on | [Cold mornings and condensation](#cold-mornings-and-condensation) |
| Get through a heat wave | [Summer heat](#summer-heat) |
| Keep the EQ right all year | [Drift and seasonal profiles](#drift-and-seasonal-profiles) |
| See worked examples | [The four presets](#the-four-presets) |
| Know what the script cannot tell you | [Limitations](#limitations) |

Files: [`plan_garage_zones.py`](../../examples/zone-climate/plan_garage_zones.py), standard library only, and [its
tests](../../examples/zone-climate/test_garage_zones.py). The figures and verdicts come from three advisors:

| Section of the report | Module | Reference |
|---|---|---|
| Zone sync | [`garage_audio/zone_sync.py`](../../garage_audio/zone_sync.py) | [Zone sync planner](../zone-sync.md) |
| Open door | [`garage_audio/open_door_advisor.py`](../../garage_audio/open_door_advisor.py) | [Open door advisor](../open-door-advisor.md) |
| Climate | [`garage_audio/environment_advisor.py`](../../garage_audio/environment_advisor.py) | [Environment advisor](../environment-advisor.md) |

## The short version

1. **Look at the climate first.** If the report says `Power on allowed  NO`, stop there. Leave the equipment off and unplugged.
2. **Delay the fast zones** to match the slowest one. Then measure, because the plan only adds up settings.
3. **At an open doorway, turn one zone down.** No delay lines up both sides.
4. **Outside, move and aim the speakers** before you touch the volume.
5. **Do not boost the bass** that the open door takes away. Cut the rest, or live with less bass.
6. **Check the bass at the neighbor in dBC.** A fence does little against it.
7. **Keep one measured, cut-only profile** for each situation that really differs: door closed, door open, winter, summer.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. `... (trimmed)` marks lines left out.

```sh
python3 examples/zone-climate/plan_garage_zones.py --list-presets; echo "exit status: $?"
```

```text
Made-up example values, not measurements:
closed-garage-mild: Door closed on a mild day, garage and kitchen in sync, nothing close to a limit.
open-bay-driveway-sync: Bay door open, music in the garage and on the driveway, a neighbor behind a fence.
winter-condensation-fail: Equipment from a cold car in a damp winter garage: its surface is below the frost point. Shown because it fails.
summer-attic-heat-warn: Heat from the attic brings the garage close to the highest ambient temperature of the amplifier. Shown because it warns.
exit status: 0
```

Without `--preset` you get `open-bay-driveway-sync`, the only one with an open door. Say your listeners sit 8 m from the bay, the neighbor
is 30 m away, and it is a warm evening:

```sh
python3 examples/zone-climate/plan_garage_zones.py --driveway-distance-m 8 --neighbor-distance-m 30 --time-of-day evening --ambient-temp-c 28 --relative-humidity-pct 60; echo "exit status: $?"
```

```text
... (trimmed)
Overrides:
  driveway_distance_m = 8
  neighbor_distance_m = 30
  ambient_temp_c = 28
  relative_humidity_pct = 60
  time_of_day = evening

OVERALL STATUS: WARN
... (trimmed)
Open door: WARN
  Driveway level             61.9 dBA at 8 m, target 68 dBA
  Gain for the target        6.1 dB, headroom margin 3.9 dB (do not apply it as it is)
  Open-door bass loss        4.9 dB below 100 Hz
  Neighbor level             48.0 dBA and 61.2 dBC at 30 m
  Noise limit                55 dBA (default), margin 7.0 dB
  Cuts for the neighbor      master 0.0 dB, sub 0.0 dB, high-pass none
  Parts                      coverage WARN, spill WARN
  Audits                     coverage ok, spill ok

Climate: PASS
  Present climate            summer, 28 C, 60 % humidity, equipment surface not measured
  Power on allowed           yes
  Dew point                  19.5 C
  Dew point margin           8.5 C
  Recommended trim           0 dB, warm-up 0 min
  Speed of sound             349.1 m/s, +1.53 % from the baseline
  Room modes                 28.1 -> 28.5 Hz, 56.2 -> 57.1 Hz
  Port tuning                32 -> 32.5 Hz
  Parts                      air_acoustics PASS, environment PASS
  Audits                     air_acoustics ok, environment ok
... (trimmed)
exit status: 0
```

How to read it:

- Each section has the worst status of its parts, and **the overall status is the worst section**.
- `Audits ok` means that a result agrees with its own inputs. It does not mean that the plan is good.
- **Every value that you do not give still comes from the preset**: here the garage of 6.1 x 6.1 m, the 80 dBA indoors and the 1.8 m fence.
- An open door is **never `PASS`**. The advisor always warns about the lost bass.

## Zones that arrive together

Play the same song in the garage and in the kitchen, and it can come out of one of them a quarter of a second late. The network buffer, the
filters, the DAC and the way through the air all take time. The planner adds up what you state for each zone:

| Part | Where it comes from |
|---|---|
| Network jitter | As given, counted in full |
| Playout buffer | As given, for example the Snapcast buffer |
| CamillaDSP chunk | `chunksize / sample rate` |
| Linear-phase FIR filter | Half its length: 21.33 ms for 2049 taps at 48 kHz, 42.67 ms for 4097 |
| DAC | As given |
| Way to the listener | Distance at 343 m/s: about 2.9 ms per metre |

The transport usually decides. These are the starting points of the presets in the advisor at 48 kHz, without a FIR filter and without the
way to the listener:

| Transport `preset` | Latency |
|---|---|
| `usb_dac_direct` | 24.3 ms |
| `bluetooth_sbc` | 211.3 ms |
| `spotify_connect` | 341.3 ms |
| `snapcast_local` | 431.3 ms |
| `airplay2` | 536.3 ms |

**They are planning values and not measurements.** Buffers differ between devices and versions, and some AirPlay 2 streams use about 2000
ms.

### Delay only

Nobody can make the slowest zone faster by a delay, so it gets 0 ms and all others wait for it. The planner takes 2 to 16 zones, delays each
by at most 1000 ms and refuses a plan that needs more. It sets no gain at all.

### Garage, workbench and driveway

A real evening: the main system in the garage has a linear-phase correction of 4097 taps. The workbench has small speakers on a USB DAC, 1 m
from your ears. Somebody puts an AirPlay 2 speaker on the driveway, 12 m from the garage speakers.

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --zones-json '{"mode": "open_doorway", "zones": [
  {"zone_id": "garage", "preset": "snapcast_local", "fir_taps": 4097, "acoustic_distance_m": 3},
  {"zone_id": "workbench", "preset": "usb_dac_direct", "acoustic_distance_m": 1},
  {"zone_id": "driveway", "preset": "airplay2", "acoustic_distance_m": 4}],
 "adjacent_pairs": [
  {"zone_a": "garage", "zone_b": "workbench", "doorway_distance_m": 3},
  {"zone_a": "garage", "zone_b": "driveway", "doorway_distance_m": 12}]}'; echo "exit status: $?"
```

```text
... (trimmed)
Zone sync: WARN
  Zone           Latency       Delay   Samples
  garage       482.75 ms    65.25 ms      3132
  workbench     27.25 ms   520.75 ms     24996
  driveway     548.00 ms     0.00 ms         0  slowest
  Mode                       open_doorway
  Group latency              548.00 ms, the mode warns above 500 ms
  Doorway                    driveway - garage, 12 m: sound arrives 34.99 ms apart
  Doorway                    garage - workbench, 3 m: sound arrives 8.75 ms apart
  Parts                      plan WARN
  Audits                     plan ok
... (trimmed)
Findings (with the status of the part):
  - WARN  Zone sync, plan: The group latency of 548.0 ms is above 500 ms for open_doorway: play,
    pause and volume will feel slow.
  - WARN  Zone sync, plan: driveway and garage: sound through the doorway arrives 35.0 ms apart, as
    a separate echo. With the door open this is easy to hear: lower one of the zones or turn its
    speakers away.
  - WARN  Zone sync, plan: garage and workbench: sound through the doorway arrives 8.7 ms apart,
    close enough to colour the sound (comb filtering). With the door open this is easy to hear:
    lower one of the zones or turn its speakers away.
... (trimmed)
exit status: 0
```

What to make of it:

- **The slowest zone sets the pace for all.** The one AirPlay speaker takes the group to 548 ms, above the 500 ms from which play, pause and
  volume feel slow.
- **The workbench waits 520.75 ms.** That is fine for music. It is useless for a video on the bench or a guitar into the same system: take
  such a source out of the group.
- **The cheaper fix is the same transport everywhere.** Zones with the same buffer differ only by filters and distance, which are small.
- The two doorway warnings stay after the alignment. They are the next topic.

This preset has its door closed, so the open door section is skipped. `--zones-json` replaces only the zones. To keep your zones in a file,
use `--zones-file`; the fields are in the [zones file reference](../zone-sync.md#zones-file).

Use the delay **either** in CamillaDSP **or** as the Snapcast latency of the zone, never both. The `--json` output has a preview of each. In
Snapcast the change is negative on purpose ([why](../zone-sync.md#previews)).

### Video is stricter

`--mode video_lipsync` warns from 150 ms instead of 500 ms:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --mode video_lipsync; echo "exit status: $?"
```

```text
... (trimmed)
Zone sync: WARN
  Zone         Latency       Delay   Samples
  garage     461.41 ms     0.00 ms         0  slowest
  kitchen    437.16 ms    24.25 ms      1164
  Mode                       video_lipsync
  Group latency              461.41 ms, the mode warns above 150 ms
  Parts                      plan WARN
  Audits                     plan ok
... (trimmed)
Findings (with the status of the part):
  - WARN  Zone sync, plan: The group latency of 461.4 ms is above 150 ms for video_lipsync: the
    picture will be ahead of the sound.
... (trimmed)
  - Delay the picture by the group latency of 461.4 ms to keep lips and voice together.
... (trimmed)
exit status: 0
```

The mode changes the warnings and never the delays. For a game in the garage, delay the picture or use a wired source. See [AV lip-sync and
codec latency](av-lipsync-and-codec-latency.md#lip-sync).

## Comb filter or echo

Two zones in perfect sync are still heard apart where they overlap, because the sound from the next one has further to travel.

- **Close together, they colour the sound.** If a copy arrives a little later, some frequencies cancel and others add up. On a graph the
  dips look like the teeth of a comb. Voices sound hollow, and it changes as you walk.
- **A little later, the ear still hears one event,** and places it where the first arrival came from. This is the **precedence effect**, or
  [Haas effect](audio-dsp-glossary.md#haas-effect).
- **Later still, it becomes an echo.** Clicks and consonants double.

The advisor draws two lines: below 1 ms nothing is reported, from 1 to 30 ms it warns of comb filtering, and above 30 ms of an echo. Its
unit is the distance through the doorway:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio import zone_sync

print('distance  apart     issue            first dip')
for metres in (0.3, 1, 3, 5, 10, 12):
    plan = zone_sync.plan_zone_sync(
        [{'zone_id': 'garage'}, {'zone_id': 'driveway'}], mode='open_doorway',
        adjacent_pairs=[{'zone_a': 'garage', 'zone_b': 'driveway', 'doorway_distance_m': metres}])
    bleed = plan['bleed_assessments'][0]
    apart = bleed['arrival_mismatch_ms']
    print(f"{metres:6g} m {apart:6.2f} ms  {bleed['issue']:<15} {500 / apart:6.0f} Hz")
PY
```

```text
distance  apart     issue            first dip
   0.3 m   0.87 ms  none               572 Hz
     1 m   2.92 ms  comb_filtering     171 Hz
     3 m   8.75 ms  comb_filtering      57 Hz
     5 m  14.58 ms  comb_filtering      34 Hz
    10 m  29.15 ms  comb_filtering      17 Hz
    12 m  34.99 ms  haas_echo           14 Hz
```

The last column is textbook acoustics and not advisor output: with one copy, the first dip is at `1 / (2 * delay)`, and more follow at
regular steps. At 1 m it falls into the range of voices. At 5 m the dips are so close together that they are heard less as a tone and more
as a blur.

The limits are guides and not switches. A click gives an echo away much earlier than a slow pad, and a quiet copy does less harm than a loud
one. **The advisor looks at arrival times only.** It knows nothing about levels, doors or walls.

### Why no delay fixes a doorway

Say the driveway is 5 m from the garage speakers, so their sound comes 14.58 ms late there. Delay the driveway speaker by 14.58 ms, and the
two meet on the driveway. But inside the garage the driveway speaker is now late twice: by its delay and by its way in. **What helps one
side hurts the other by the same amount.**

So the planner lines up each zone for its own listeners, and leaves the overlap to you:

- **Turn one zone down** where the two meet. This helps most.
- **Turn its speakers away** from the opening.
- **Use one zone, not two.** If the party is on the driveway, let the garage rest.
- **Close the door** between them.

If nobody listens inside, you may line up for the driveway alone. Then the microphone of the next section stands at the chairs. Undo it
afterwards.

## Measure and calibrate

The plan is only as good as the settings behind it. Measured offsets replace the guess.

1. Note the delays that are active now: none, or those of the plan. Turn the volume low: a click is louder than it seems.
2. Put one microphone **at the same distance from a speaker of each zone**, for example in the doorway. This compares the devices. If the
   listeners of a zone sit further from their speakers than those of the other, add 2.9 ms per metre to its arrival.
3. Play a click in both zones and record it. Read the time between the two arrivals.
4. Write down how much **later than the reference zone** the other one is. Earlier is negative.
5. Repeat at least 3 times, better 5 to 10. Stop and start the stream in between.

The advisor does not record. An audio editor is enough, or see [measurement microphone and sweep QA](measurement-mic-and-sweep-qa.md).

Five readings of an example, taken before any delay was set and already corrected for the seats. One of them is wrong:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --calibration-json '{"reference_zone": "garage",
  "measurements": {"kitchen": [-24.1, -24.4, -24.2, -31.0, -24.3]}}'; echo "exit status: $?"
```

```text
... (trimmed)
Zone sync: PASS
  Zone         Latency       Delay   Samples
  garage     461.41 ms     0.00 ms         0  slowest
  kitchen    437.16 ms    24.25 ms      1164
  Mode                       music
  Group latency              461.41 ms, the mode warns above 500 ms
  Measured against garage, delays on top of the active ones:
    garage   offset +0.00 ms, delay 0.00 ms, confidence reference
    kitchen  offset -24.25 ms, delay 24.25 ms, confidence high
  Parts                      plan PASS, calibration PASS
  Audits                     plan ok, calibration ok
... (trimmed)
exit status: 0
```

The median ignores the stray -31.0 ms, and the kitchen needs 24.25 ms. This time the plan agrees, but only because the numbers of the
example were chosen that way.

**The measured delays come on top of the delays that were active while you measured.** If none was active, set the measured one alone. If
the plan was already active, add them. Never add a plan to a calibration that was made without it.

### When a fixed delay will not hold

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --calibration-json '{"reference_zone": "garage",
  "measurements": {"kitchen": [-20, -28, -12, -35, -24]}}'; echo "exit status: $?"
```

```text
... (trimmed)
  Measured against garage, delays on top of the active ones:
    garage   offset +0.00 ms, delay 0.00 ms, confidence reference
    kitchen  offset -24.00 ms, delay 24.00 ms, confidence low
... (trimmed)
Findings (with the status of the part):
  - WARN  Zone sync, calibration: kitchen: the trials vary by 4.0 ms (MAD), more than 3 ms: clock
    drift or jitter. A fixed delay will not hold; fix that first.
... (trimmed)
exit status: 0
```

If the readings scatter by more than 3 ms (the median distance from the median, MAD), the clocks drift or the network jitters. **Do not set
the 24 ms here.** Fix the cause first: [network audio and Wi-Fi tuning](network-audio-and-wifi-tuning.md#tuning-the-jitter-buffer). A
Bluetooth speaker can have another latency after every connection, so it is a poor member of a group.

`high` confidence means that the readings repeat well. It does not mean that the microphone stood in the right place.

## The open garage door

A closed garage is a box that holds the sound in. Open the bay, and three things happen at once: the bass gets thinner, the level falls with
every step down the driveway, and the neighbors join the audience.

### Level against distance

The advisor takes the level inside as the level at the open bay, and lets it fall by 6 dB for each doubling of the distance beyond 1 m. For
80 dBA inside:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.open_door_advisor import evaluate_open_door_coverage

for metres in (2, 5, 10, 20):
    report = evaluate_open_door_coverage(
        length_m=6.1, width_m=6.1, height_m=2.7, door_width_m=4.9, door_height_m=2.1, indoor_spl_dba=80,
        driveway_distance_m=metres, target_driveway_spl_dba=68, headroom_db=10)
    print(f"{metres:3} m  {report['predicted_driveway_spl_dba']:.1f} dBA, needs {report['required_gain_db']:4.1f} dB,"
          f" margin {report['headroom_margin_db']:5.1f} dB, {report['status']},"
          f" near field: {report['safety_flags']['near_field_estimate']}")
PY
```

```text
  2 m  74.0 dBA, needs  0.0 dB, margin  10.0 dB, warn, near field: True
  5 m  66.0 dBA, needs  2.0 dB, margin   8.0 dB, warn, near field: False
 10 m  60.0 dBA, needs  8.0 dB, margin   2.0 dB, warn, near field: False
 20 m  54.0 dBA, needs 14.0 dB, margin  -4.0 dB, fail, near field: False
```

- **Near the door the real level may be higher.** Closer than the longer side of the door, here 4.9 m, the level falls more slowly than
  calculated, and the advisor says so.
- **Aim counts.** Speakers that face the bay lose nothing. From a side wall they lose 5 dB, and facing inward 9 dB. These are typical
  A-weighted figures. Bass goes nearly everywhere and loses less.
- **Cars, hedges, wind and reflections are not in it.**

### A target needs headroom

You want 72 dBA at 10 m, with 10 dB of headroom left:

```sh
python3 examples/zone-climate/plan_garage_zones.py --driveway-distance-m 10 --target-driveway-spl-dba 72; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
... (trimmed)
Open door: FAIL
  Driveway level             60.0 dBA at 10 m, target 72 dBA
  Gain for the target        12.0 dB, headroom margin -2.0 dB (do not apply it as it is)
  Open-door bass loss        4.9 dB below 100 Hz
  Neighbor level             43.5 dBA and 56.7 dBC at 25 m
  Noise limit                60 dBA (default), margin 16.5 dB
  Cuts for the neighbor      master 0.0 dB, sub 0.0 dB, high-pass none
  Parts                      coverage FAIL, spill WARN
  Audits                     coverage ok, spill ok
... (trimmed)
  - FAIL  Open door, coverage: The target needs 12.0 dB more level but only 10.0 dB of headroom is
    left: the amplifier would clip and the woofers could exceed their excursion.
  - FAIL  Open door, coverage: At the target the level inside the garage is 92.0 dBA; from 85 dBA
    long exposure can harm hearing.
  - FAIL  Open door, coverage: With the door open, expect about 4.9 dB less bass below 100 Hz, as 62
    % of the door wall is gone.
... (trimmed)
  - The neighbor check uses 80.0 dBA at 1 m in front of the bay, from the coverage at the present
    gain, because the target is out of reach.
... (trimmed)
exit status: 1
```

The headroom is 2 dB short, but the bigger problem is the **92 dBA inside** that the driveway would cost. From 85 dBA, long exposure can
harm hearing, and the person at the workbench gets it all.

- **`FAIL` in front of each line of this part is the status of the part.** The bass loss alone is only a warning.
- **`Gain for the target` is a finding and not a setting.** Even if it fits, move and aim first.
- **Halve the distance instead.** That recovers about 6 dB for nothing. A modest speaker outside, near the chairs, beats a garage at full
  power: see the [outdoor patio and 70 V guide](outdoor-patio-and-70v-guide.md).

What `--headroom-db` should be: what the amplifier **and** the speakers have left at the present indoor level. The [gain staging
guide](gain-staging-and-limiter-guide.md) shows how to find it.

The same garage with the speakers on a side wall needs 5 dB more for the same driveway:

```sh
python3 examples/zone-climate/plan_garage_zones.py --speaker-orientation side_wall; echo "exit status: $?"
```

```text
... (trimmed)
  Driveway level             61.0 dBA at 5 m, target 68 dBA
  Gain for the target        7.0 dB, headroom margin 3.0 dB (do not apply it as it is)
... (trimmed)
  - WARN  Open door, coverage: At the target the level inside the garage is 87.0 dBA; from 85 dBA
    long exposure can harm hearing.
... (trimmed)
exit status: 0
```

### Less bass, and no boost

Part of the wall that reinforced the bass is gone. The advisor estimates the loss below 100 Hz as `3 + 3 * door area / door wall area`, so 3
to 6 dB. A door of 4.9 x 2.1 m in a wall of 6.1 x 2.7 m opens 62 % of it and costs about 4.9 dB.

**This is a separate estimate.** It is not in the dBA level of the report, which hardly counts bass anyway, and it does not know your
subwoofer or your room modes. **The advisor proposes no EQ either.** It only says: leave the bass flat or cut it, and put the subwoofer near
a wall or corner that is still solid.

A boost of 4.9 dB needs about 3.1 times the amplifier power and 1.8 times the cone excursion, just where there is least to spare, and the
extra bass goes straight to the neighbors. What you can do with cuts depends on what you want:

**You want the balance back.** Cut what is too much, not boost what is missing:

1. Move the subwoofer first. That costs nothing.
2. **Measure again with the door open**, at the place where you listen. Do not take the closed-door curve and subtract 4.9 dB.
3. Make a **separate open-door profile** from this measurement. Its target lies at or below its own measured response, so every filter is a
   cut: the mids and highs come down towards the weaker bass.
4. Keep the high-pass and the limiter as they are.
5. **Check the headroom again.** The result is quieter, and turning the master up to make up for it loads the woofer exactly like the boost
   that you avoided.

**You want peace with the neighbors, or the woofer is at its limit.** Accept the thinner bass, and **lower the subwoofer relative to the
mids**. That does not bring the bass back. It takes more of it away, and it is the right choice when the bass is what reaches the neighbor.

To see step 5 in numbers, suppose that the cuts of the first way lower the dBA reading inside by the whole 4.9 dB, from 80 to 75.1 dBA. The
bass is played as before, so the headroom stays at 10 dB:

```sh
python3 examples/zone-climate/plan_garage_zones.py --indoor-spl-dba 75.1; echo "exit status: $?"
```

```text
... (trimmed)
  Driveway level             61.1 dBA at 5 m, target 68 dBA
  Gain for the target        6.9 dB, headroom margin 3.1 dB (do not apply it as it is)
... (trimmed)
exit status: 0
```

The gain for the same driveway level goes up from 2.0 to 6.9 dB, and the margin falls from 8.0 to 3.1 dB. That is the price of the balance.
Sit closer, or accept a lower level.

A [listening scene](../listening-scenes.md) can hold the open-door settings, but **a scene replaces your EQ, also a measured room
correction**. Put the cuts that you want to keep into it. There is a ready example under [garage door
open](scenes-and-automation-recipes.md#garage-door-open): it lowers the bass, so it is the second way. Switch back when you close the door.

### Spill and fences

The planner carries one value over from the coverage: the level 1 m in front of the bay, **at the gain that reaches the driveway target**.
So the neighbor is checked for the level you are aiming at, not for the present one. If the target is out of reach, it uses the present
level.

A summer evening, a neighbor at 12 m, and music with a lot of bass:

```sh
python3 examples/zone-climate/plan_garage_zones.py --time-of-day evening --neighbor-distance-m 12 --bass-offset-db 16; echo "exit status: $?"
```

```text
... (trimmed)
  Neighbor level             51.8 dBA and 71.1 dBC at 12 m
  Noise limit                55 dBA (default), margin 3.2 dB
  Cuts for the neighbor      master 0.0 dB, sub -6.1 dB, high-pass 40 Hz
... (trimmed)
  - WARN  Open door, spill: The low-frequency level at the neighbor, about 71.1 dBC, is above the
    planning value of 65 dBC.
  - WARN  Open door, spill: The neighbor would hear mostly bass, which annoys at levels that a dBA
    limit still allows.
  - WARN  Open door, spill: The barrier takes 8.6 dB at 1000 Hz but only 5.3 dB of the bass, which
    bends over it.
  - WARN  Open door, spill: The limit of 55 dBA is a typical value; check the local ordinance.
... (trimmed)
  - Open door: Set the subwoofer trim to -6.1 dB or lower.
  - Open door: Set a high-pass filter at 40 Hz or above, to keep the deepest bass from the neighbor.
  - Open door: Aim the speakers away from the neighbor, or close the garage door.
  - Open door: Do not rely on the fence against bass; lower the subwoofer or move it further from
    the neighbor.
... (trimmed)
exit status: 0
```

**51.8 dBA passes the limit, and the neighbor still gets a party.** The bass arrives at 71.1 dBC, above the planning value of 65 dBC, which
is the limit + 10 dB. So the advice is to turn down the subwoofer and not the whole system. This check of the bass is a planning value and
not a law, and alone it only warns.

A fence is good against voices and poor against bass, because long waves bend over it. The same bay, the neighbor at 25 m, the fence 4 m
from the bay:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.open_door_advisor import evaluate_driveway_spill

for fence in (1.5, 1.8, 2.4, 3.0, 4.0):
    report = evaluate_driveway_spill(82, 25, barrier_height_m=fence, source_height_m=1.2, receiver_height_m=1.5,
                                     source_to_barrier_m=4)
    print(f"{fence} m: {report['barrier_loss_db']:4.1f} dB at 1000 Hz, {report['low_frequency_barrier_loss_db']:3.1f} dB in the bass")
PY
```

```text
1.5 m:  5.9 dB at 1000 Hz, 5.1 dB in the bass
1.8 m:  8.5 dB at 1000 Hz, 5.3 dB in the bass
2.4 m: 13.6 dB at 1000 Hz, 6.2 dB in the bass
3.0 m: 17.1 dB at 1000 Hz, 7.4 dB in the bass
4.0 m: 20.0 dB at 1000 Hz, 9.6 dB in the bass
```

- **The loss is capped at 20 dB**, the practical limit of a thin fence. A higher wall is not credited with more.
- **If the neighbor can see the speakers over the fence, no loss is counted.** An upstairs bedroom is such a case: use its height for
  `--receiver-height-m`.
- Gaps, gates and the houses around are not modeled.

Without the fence and with a local limit of 50 dBA:

```sh
python3 examples/zone-climate/plan_garage_zones.py --no-barrier --ordinance-limit-dba 50; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
... (trimmed)
  Neighbor level             54.0 dBA and 64.0 dBC at 25 m
  Noise limit                50 dBA (given), margin -4.0 dB
  Cuts for the neighbor      master -4.1 dB, sub 0.0 dB, high-pass 40 Hz
... (trimmed)
  - FAIL  Open door, spill: The neighbor would get 54.0 dBA, 4.0 dB above the limit of 50 dBA.
  - FAIL  Open door, spill: The low-frequency level at the neighbor, about 64.0 dBC, is above the
    planning value of 60 dBC.
... (trimmed)
exit status: 1
```

The limit counts from the level at the driveway target, 2 dB above the present one. The master cut of -4.1 dB therefore means less on the
driveway too: **here the target and the limit do not fit together.**

**The spill counts only the bay.** A separate driveway speaker is not in it. Play everything, measure in front of the bay, and give the
reading with `--source-spl-dba`. If the driveway speaker is nearer to the neighbor than the bay, check it in a second run with its own level
and distance.

The default limits of 60, 55 and 45 dBA are typical values and **not your local rules**. For a budget over the whole day, use [neighbor
noise and the open garage door](neighbor-noise-and-open-door.md).

## Cold mornings and condensation

The danger is not the cold night. It is warm, damp air on something that is still cold: glasses fog when you come in from the frost, and a
circuit board does the same where you cannot see it. Water on a powered board can destroy it.

Three ways it happens in a garage:

- **The cold car.** The PA amplifier spent the night in the trunk and is carried into a garage that is warmer.
- **The quick heater.** The air is warm in ten minutes, and the rack takes hours. An unvented fuel heater adds water to the air as well, and
  carbon monoxide.
- **The spring thaw.** The bay door goes up on the first mild, wet day, and the equipment still has the winter in it.

The advisor compares the coldest of air and equipment surface with the **dew point** of the air, or below 0 °C with the frost point if that
is higher:

| Margin | Result |
|---|---|
| 0 °C or less | `FAIL`: do not switch on |
| Above 0 and below 3 °C | `WARN`: let it warm up first |
| 3 °C or more | No warning about condensation |

A garage at 12 °C and 60 % humidity, with equipment on its way up from the cold:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.environment_advisor import evaluate_environment

for surface in (-6, 0, 3, 6, 9, None):
    report = evaluate_environment(
        {'ambient_temp_c': 12, 'relative_humidity_pct': 60, 'equipment_surface_temp_c': surface})
    print(f"surface {surface!s:>4}: margin {report['dew_point_margin_c']:6.2f} C, power on {report['power_on_allowed']!s:5}"
          f" trim {report['recommended_trim_db']:4.1f} dB, warm-up {report['warm_up_minutes']:2.0f} min")
PY
```

```text
surface   -6: margin -10.47 C, power on False trim -8.0 dB, warm-up 42 min
surface    0: margin  -4.47 C, power on False trim -5.0 dB, warm-up 30 min
surface    3: margin  -1.47 C, power on False trim -3.5 dB, warm-up 24 min
surface    6: margin   1.53 C, power on True  trim -2.0 dB, warm-up 18 min
surface    9: margin   4.53 C, power on True  trim -0.5 dB, warm-up 12 min
surface None: margin   7.53 C, power on True  trim  0.0 dB, warm-up  0 min
```

**Look at the last line.** Without a surface temperature the equipment is taken to be as warm as the air, and the danger is gone from the
report but not from the rack. **Always measure the surface** with `--equipment-surface-temp-c`. Infrared thermometers misread shiny metal,
so aim at matt tape. And the inside can be colder than the case, so give it more time than the numbers ask for.

The spring thaw as a run:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --ambient-temp-c 15 --relative-humidity-pct 85 --equipment-surface-temp-c 8; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
... (trimmed)
  Present climate            winter, 15 C, 85 % humidity, equipment surface 8 C
  Power on allowed           NO
  Dew point                  12.5 C
  Dew point margin           -4.5 C
  Recommended trim           -1 dB, warm-up 14 min
... (trimmed)
Findings (with the status of the part):
  - FAIL  Climate, environment: Condensation: the coldest surface, at 8.0 degrees C, is not above
    the dew point of 12.5 degrees C. Do not switch the equipment on.
  - WARN  Climate, environment: At 8 degrees C the surrounds are stiff.
  - WARN  Climate, environment: A relative humidity of 85 % corrodes contacts and circuit boards.
... (trimmed)
exit status: 1
```

It is 15 °C and feels like spring, and the equipment has to stay off. The trim and the 14 minutes do not make it safe: they are for the time
**after** it is warm and dry.

### What to do on a cold morning

1. Leave everything **off and unplugged**.
2. Leave cases, bags and covers closed while the equipment warms up, so that the water forms outside. This is common practice and not from
   the advisor.
3. Warm the garage **slowly**. Never use a running engine or an unvented fuel heater in a closed garage: **carbon monoxide kills**.
4. Measure the air, the humidity and the coldest surface, and run the planner again.
5. Wait for a margin of 3 °C or more **and** for the equipment to be dry inside and outside. If you see drops or frost, wait, whatever the
   numbers say.
6. Then play quietly, as the next section says.

### Stiff surrounds and the warm-up

Below 10 °C the rubber around the woofer cone is stiff. The advisor asks for a lower ceiling and a warm-up without heavy bass:

| Coldest of air and surface | `rubber`, `butyl`, `santoprene` | `cloth` | `foam` |
|---|---|---|---|
| 5 °C | -2.5 dB, 20 min | -1.75 dB, 17 min | -1.25 dB, 15 min |
| 0 °C | -5 dB, 30 min | -3.5 dB, 24 min | -2.5 dB, 20 min |
| -5 °C | -7.5 dB, 40 min | -5.25 dB, 31 min | -3.75 dB, 25 min |
| -10 °C | -10 dB, 50 min | -7 dB, 38 min | -5 dB, 30 min |

- **Count the minutes from when the garage is above 10 °C.** In a garage that never gets there, they never start.
- **Do not boost the bass** because it sounds thin in the cold.
- Below the lowest operating temperature of the amplifier (`--amp-min-operating-c`), or below -20 °C in any case, it is a `FAIL`.
- **These are cautious rules of thumb.** They are not data of a manufacturer. The data sheet comes first.

## Summer heat

The roof heats the attic, and the attic heats the garage. In the late afternoon the air under the ceiling is hottest, which is just where
many people mount the amplifier. The advisor knows no attic: **give it the temperature where the amplifier takes in its air**, and not that
of the weather report.

From 30 °C it takes the thermal reserve away in a straight line, down to nothing at the highest ambient temperature of the amplifier. For
the default of 40 °C:

| Air | Reserve left | Trim | Result |
|---|---|---|---|
| 30 °C | 100 % | 0 dB | `PASS` |
| 33 °C | 70 % | -1.549 dB | `WARN` |
| 35 °C | 50 % | -3.01 dB | `WARN` |
| 37 °C | 30 % | -5.229 dB | `WARN` |
| 39 °C | 10 % | -10 dB | `WARN` |
| 40 °C | 0 % | -20 dB | `WARN` |
| Above 40 °C | 0 % | -20 dB | `FAIL`: keep it off |

The last degrees cost the most. And space around the heatsinks counts as soon as it is above 30 °C: less than 10 cm warns, less than 5 cm
fails. A heat wave with the amplifier squeezed into a shelf:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset summer-attic-heat-warn --ambient-temp-c 41 --ventilation-clearance-cm 4; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
... (trimmed)
  Power on allowed           NO
... (trimmed)
  Recommended trim           -20 dB, warm-up 0 min
... (trimmed)
Findings (with the status of the part):
  - FAIL  Climate, environment: 41 degrees C is above the highest ambient temperature of 40 degrees
    C for the amplifier.
  - FAIL  Climate, environment: 4 cm of clearance is too little in a hot garage.
  - WARN  Climate, seasons: winter: At 6 degrees C the surrounds are stiff.
... (trimmed)
exit status: 1
```

What helps, roughly in this order: keep the vents free and the filters clean, move the amplifier down from the ceiling, let the hot air out
of the rack, play in the evening, and only then turn down. To size fans, see the [rack thermal advisor](../rack-thermal-advisor.md). The
trim is a rule of thumb too. **Never defeat a thermal protection.**

## Drift and seasonal profiles

Sound travels faster in warm air. A room mode sits where a wave fits between two walls, so all modes and the tuning of a port move up in
summer and down in winter, by the same percentage as the speed. Between a winter garage at 6 °C and a summer garage at 37 °C:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.environment_advisor import compare_seasons

report = compare_seasons({'winter': {'ambient_temp_c': 6, 'relative_humidity_pct': 60},
                          'summer': {'ambient_temp_c': 37, 'relative_humidity_pct': 35}, 'room_modes_hz': [54.8, 90]})
speeds = [season['speed_of_sound_mps'] for season in report['seasons'].values()]
print(f"speed of sound {speeds[0]:.1f} -> {speeds[1]:.1f} m/s, {report['speed_of_sound_shift_pct']:+.2f} %")
for mode in report['room_modes']:
    print(f"mode {mode['reference_hz']:g} -> {mode['shifted_hz']:.1f} Hz")
for row in report['absorption']:
    if row['frequency_hz'] == 8000:
        print(f"absorption at 8 kHz over 3 m: {row['delta_total_db']:+.2f} dB")
print('profile per season:', report['seasonal_profile']['cut_only_dsp_profile_warranted'])
print(f"way of 5 m: {5 / speeds[0] * 1000:.2f} -> {5 / speeds[1] * 1000:.2f} ms")
PY
```

```text
speed of sound 335.2 -> 354.3 m/s, +5.68 %
mode 54.8 -> 57.9 Hz
mode 90 -> 95.1 Hz
absorption at 8 kHz over 3 m: -0.22 dB
profile per season: True
way of 5 m: 14.92 -> 14.11 ms
```

- **A narrow cut misses its mode.** One made at 54.8 Hz in winter stands 3.1 Hz below the mode in summer. It then takes away something that
  was fine and leaves the boom. Wide, shallow cuts survive the seasons better.
- **The treble barely changes** over 3 m: the summer air here takes 0.22 dB less at 8 kHz. It matters more over a long driveway. The advisor
  suggests a cut in the brighter season, after a measurement, and never a boost in the other one.
- **The zones stay aligned.** The way of 5 m changes by less than 1 ms. Clock drift and a new buffer setting matter far more. The sync
  planner always counts with 343 m/s and ignores the temperature of the climate section.
- **From a drift of 2 %** the advisor recommends to measure the room modes again. In a comparison of both seasons it also suggests one
  cut-only profile per season.

The modes are only scaled. The change of the drivers and of the damping with temperature is not in the figures, which is one more reason to
measure.

### One measured profile per situation

| Profile | Measure it | Note |
|---|---|---|
| Door closed, mild | At about 20 °C, the baseline of the presets | Your normal one |
| Door open | Door fully open, at the seat or on the driveway | See [less bass, and no boost](#less-bass-and-no-boost) |
| Winter | Above 10 °C, after the warm-up | Lower ceiling until it is warm |
| Summer | At a typical warm evening, not in the hottest hour | Lower ceiling in the heat |

- **Every profile is cut-only against its own measurement.** Never derive one from another by shifting the filters by the percentage above.
- **Start with two.** If the winter and summer curves look alike, keep one. Compare them blind and at the same loudness, as in the [ABX
  guide](abx-listening-tests-and-loudness-matching.md).
- Note the temperature, the humidity and the door with every measurement, and give the tuning climate with `--baseline-temp-c` and
  `--baseline-humidity-pct`.
- The planner stores and switches nothing. The [measurement workflow](../measurement-workflow.md) makes a profile, and [profile
  bundles](../profile-bundles.md) back them up.

### Dust

A garage in use is dusty in every season. `--dust-class` and `--equipment-ip-rating` decide how often to clean:

| Place | Unsealed, or IP rating unknown | IP5X or better |
|---|---|---|
| `clean` | Every 90 days | Every 90 days |
| `woodshop`, `auto_bay` | `WARN`, every 14 days | Every 30 days |
| `metalshop` | `FAIL`, every 7 days | Every 30 days; IP5X still warns |

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --dust-class metalshop; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: FAIL
... (trimmed)
  Power on allowed           NO
... (trimmed)
Findings (with the status of the part):
  - FAIL  Climate, environment: Conductive metal dust can short out equipment with IP20.
  - FAIL  Climate, seasons: summer: Conductive metal dust can short out equipment with IP20.
... (trimmed)
  - Climate: Keep the equipment off and out of the metal dust, or put it into a sealed rack (IP5X or
    better) that is still cooled.
  - Climate: Every 7 days, with the power off, inspect and clean the filters, fans and heatsinks.
... (trimmed)
exit status: 1
```

Metal dust conducts, so grinding next to an open amplifier is a `FAIL` on the mildest day of the year. Take a dust cover off before you
switch on. The whole calendar is in [seasonal maintenance and care](seasonal-maintenance-and-care.md).

## The four presets

All values are made-up examples. The first output is complete, and in the others only the notes at the end are left out, because they
repeat.

### Bay open, music on the driveway: WARN

`open-bay-driveway-sync` is the default and the only preset with an open door. Three zones, listeners at 5 m, a neighbor at 25 m behind a
1.8 m fence.

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset open-bay-driveway-sync; echo "exit status: $?"
```

```text
Garage zone, open door and climate plan

Preset: open-bay-driveway-sync
  Bay door open, music in the garage and on the driveway, a neighbor behind a fence.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, not measurements. Replace them
  with your own.

OVERALL STATUS: WARN

Zone sync: WARN
  Zone          Latency       Delay   Samples
  garage      461.41 ms     0.00 ms         0  slowest
  driveway    443.00 ms    18.42 ms       884
  kitchen     437.16 ms    24.25 ms      1164
  Mode                       open_doorway
  Group latency              461.41 ms, the mode warns above 500 ms
  Doorway                    driveway - garage, 5 m: sound arrives 14.58 ms apart
  Measured against garage, delays on top of the active ones:
    garage    offset +0.00 ms, delay 1.00 ms, confidence reference
    driveway  offset -2.00 ms, delay 3.00 ms, confidence high
    kitchen   offset +1.00 ms, delay 0.00 ms, confidence high
  Parts                      plan WARN, calibration PASS
  Audits                     plan ok, calibration ok

Open door: WARN
  Driveway level             66.0 dBA at 5 m, target 68 dBA
  Gain for the target        2.0 dB, headroom margin 8.0 dB (do not apply it as it is)
  Open-door bass loss        4.9 dB below 100 Hz
  Neighbor level             45.5 dBA and 58.7 dBC at 25 m
  Noise limit                60 dBA (default), margin 14.5 dB
  Cuts for the neighbor      master 0.0 dB, sub 0.0 dB, high-pass none
  Parts                      coverage WARN, spill WARN
  Audits                     coverage ok, spill ok

Climate: PASS
  Present climate            summer, 24 C, 55 % humidity, equipment surface not measured
  Power on allowed           yes
  Dew point                  14.4 C
  Dew point margin           9.6 C
  Recommended trim           0 dB, warm-up 0 min
  Speed of sound             346.4 m/s, +0.75 % from the baseline
  Room modes                 28.1 -> 28.3 Hz, 56.2 -> 56.6 Hz
  Port tuning                32 -> 32.2 Hz
  Parts                      air_acoustics PASS, environment PASS
  Audits                     air_acoustics ok, environment ok

Findings (with the status of the part):
  - WARN  Zone sync, plan: driveway and garage: sound through the doorway arrives 14.6 ms apart,
    close enough to colour the sound (comb filtering). With the door open this is easy to hear:
    lower one of the zones or turn its speakers away.
  - WARN  Open door, coverage: With the door open, expect about 4.9 dB less bass below 100 Hz, as 62
    % of the door wall is gone.
  - WARN  Open door, spill: The barrier takes 8.5 dB at 1000 Hz but only 5.3 dB of the bass, which
    bends over it.
  - WARN  Open door, spill: The limit of 60 dBA is a typical value; check the local ordinance.

Recommendations:
  - Open door: Keep the speakers aimed at the open bay, near the opening and clear of cars and
    shelving.
  - Open door: Move the listening position closer to the open bay, or the speakers closer to the
    listeners: each halving of the distance outside recovers about 6 dB without any load on the
    amplifier.
  - Open door: Aim and move the speakers first, and measure on the driveway before changing any
    level.
  - Open door: Leave the bass EQ flat or cut: do not make up for the open wall with EQ. Put the
    subwoofer near a remaining solid wall or corner instead.
  - Open door: Check the level at the neighbors with evaluate_driveway_spill before playing with the
    door open.
  - Open door: No cut is needed; keep every trim at 0 dB or lower.
  - Open door: Measure at the property line in dBA and dBC, and play less late in the evening.
  - Climate: Measure the surface of equipment that was moved or stood in the cold: without
    equipment_surface_temp_c it is taken to be as warm as the air.

Notes:
  - The preset values are made-up examples, not measurements. Replace them with your own.
  - The latencies are added up from settings, not measured. Measure the zones and calibrate them.
  - Pipeline channels 0 and 1 are the left and right channel of the zone; map them to your own
    system.
  - The delays come on top of those that were active during the measurement.
  - The neighbor check uses 82.0 dBA at 1 m in front of the bay, from the coverage at the gain that
    reaches the driveway target.
  - Delays only: 0 to 1000 ms per zone, the slowest zone at 0, and no gain above 0 dB. Use the
    CamillaDSP delay or the Snapcast latency for a zone, never both.
  - Read-only: nothing was changed and no sound was played. This is a planning estimate from stated
    values; measure at the driveway and at the property line, and check the local noise rules.
  - Read-only: nothing was changed and no sound was played. Trims are cuts only. Keep every limiter
    and thermal protection active, and follow the data sheet where it is stricter.
exit status: 0
```

- **Sync:** the garage is slowest in the plan. In the made-up measurement the kitchen is heard last, so the kitchen gets 0 ms and the garage
  waits 1 ms. These delays come on top of the planned ones, if those were active.
- **Doorway:** the sound of the garage reaches the driveway 14.58 ms apart from that of the zone itself. Turn one of them down.
- **Driveway:** 66 dBA against a target of 68. There is headroom for the 2 dB, but moving the chairs closer is better.
- **Neighbor:** 14.5 dB below a typical daytime limit. With the evening limit of 55 dBA it would be 9.5 dB.
- **Climate:** nothing to do, but the surface was not measured.

### Door closed, mild day: PASS

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild; echo "exit status: $?"
```

```text
Garage zone, open door and climate plan

Preset: closed-garage-mild
  Door closed on a mild day, garage and kitchen in sync, nothing close to a limit.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, not measurements. Replace them
  with your own.

OVERALL STATUS: PASS

Zone sync: PASS
  Zone         Latency       Delay   Samples
  garage     461.41 ms     0.00 ms         0  slowest
  kitchen    437.16 ms    24.25 ms      1164
  Mode                       music
  Group latency              461.41 ms, the mode warns above 500 ms
  Parts                      plan PASS
  Audits                     plan ok

Open door: SKIPPED
  The garage door is closed in this preset, so nothing was checked here.

Climate: PASS
  Present climate            winter, 18 C, 50 % humidity, equipment surface 17 C
  Power on allowed           yes
  Dew point                  7.4 C
  Dew point margin           9.6 C
  Recommended trim           0 dB, warm-up 0 min
  Speed of sound             342.6 m/s, -0.36 % from the baseline
  Room modes                 28.1 -> 28.0 Hz, 56.2 -> 56.0 Hz
  Port tuning                32 -> 31.9 Hz
  Winter                     PASS, dew point margin 9.6 C, trim 0 dB
  Summer                     PASS, dew point margin 11.2 C, trim 0 dB
  Winter to summer           speed of sound +1.47 %
  Parts                      air_acoustics PASS, environment PASS, seasons PASS
  Audits                     air_acoustics ok, environment ok, seasons ok

Findings (with the status of the part):
  - none

Recommendations:
  - Climate: summer: Measure the surface of equipment that was moved or stood in the cold: without
    equipment_surface_temp_c it is taken to be as warm as the air.
... (trimmed)
exit status: 0
```

This is what "nothing to do" looks like. The kitchen waits 24.25 ms: 21.33 ms for the FIR filter in the garage and 2.92 ms because the
garage seat is 1 m further from its speakers. The modes move by a tenth or two of a hertz, so the EQ holds. A recommendation is no finding:
the status stays `PASS`.

### Equipment from a cold car: FAIL

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset winter-condensation-fail; echo "exit status: $?"
```

```text
Garage zone, open door and climate plan

Preset: winter-condensation-fail
  Equipment from a cold car in a damp winter garage: its surface is below the frost point. Shown
  because it fails.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, not measurements. Replace them
  with your own.

OVERALL STATUS: FAIL

Zone sync: PASS
  Zone          Latency       Delay   Samples
  garage      440.08 ms     0.00 ms         0  slowest
  workshop    348.62 ms    91.46 ms      4390
  Mode                       music
  Group latency              440.08 ms, the mode warns above 500 ms
  Parts                      plan PASS
  Audits                     plan ok

Open door: SKIPPED
  The garage door is closed in this preset, so nothing was checked here.

Climate: FAIL
  Present climate            winter, 1 C, 80 % humidity, equipment surface -6 C
  Power on allowed           NO
  Dew point                  -2.1 C, frost point -1.8 C
  Dew point margin           -4.2 C
  Recommended trim           -8 dB, warm-up 42 min
  Speed of sound             332.2 m/s, -3.39 % from the baseline
  Room modes                 28.1 -> 27.1 Hz, 56.2 -> 54.3 Hz
  Port tuning                32 -> 30.9 Hz
  Winter                     FAIL, dew point margin -4.2 C, trim -8 dB
  Summer                     PASS, dew point margin 9.9 C, trim 0 dB
  Winter to summer           speed of sound +5.07 %
  Parts                      air_acoustics PASS, environment FAIL, seasons FAIL
  Audits                     air_acoustics ok, environment ok, seasons ok

Findings (with the status of the part):
  - FAIL  Climate, environment: Condensation: the coldest surface, at -6.0 degrees C, is not above
    the frost point of -1.8 degrees C. Do not switch the equipment on.
  - WARN  Climate, environment: At -6 degrees C the surrounds are stiff.

Recommendations:
  - Climate: Measure the room modes again before you rely on narrow EQ cuts made in another climate.
  - Climate: Keep the equipment off and unplugged until it has warmed up to at least 3 degrees C
    above the frost point and is dry inside and outside.
  - Climate: Hold the level at least 8 dB below the usual ceiling and keep heavy bass out for 42
    minutes of warm-up, counted from when the garage is above 10 degrees C.
  - Climate: summer: Measure the surface of equipment that was moved or stood in the cold: without
    equipment_surface_temp_c it is taken to be as warm as the air.
  - Climate: The treble is brighter in summer: consider a cut in the brighter season, after a
    measurement.
  - Climate: Keep one cut-only DSP profile per season, each from its own measurement.
... (trimmed)
exit status: 1
```

**The zone plan passes, and nobody may switch the system on.** That is why the overall status is the worst one.

Now wait until the surface is at 5 °C, and leave the garage as it is:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset winter-condensation-fail --equipment-surface-temp-c 5; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: WARN
... (trimmed)
  Present climate            winter, 1 C, 80 % humidity, equipment surface 5 C
  Power on allowed           yes
  Dew point                  -2.1 C, frost point -1.8 C
  Dew point margin           2.8 C
  Recommended trim           -4.5 dB, warm-up 28 min
... (trimmed)
Findings (with the status of the part):
  - WARN  Climate, environment: The coldest surface is only 2.8 degrees C above the frost point of
    -1.8 degrees C.
  - WARN  Climate, environment: At 1 degrees C the surrounds are stiff.
... (trimmed)
exit status: 0
```

It is no longer forbidden, but it still warns. **In this garage waiting alone does not get you to the margin of 3 °C**: the air is at 1 °C,
only 2.8 °C above the frost point, and the colder of air and surface counts. The air has to get warmer or drier. Warmed slowly, at 45 %
humidity and with the equipment at 12 °C:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset winter-condensation-fail --ambient-temp-c 14 --relative-humidity-pct 45 --equipment-surface-temp-c 12; echo "exit status: $?"
```

```text
... (trimmed)
OVERALL STATUS: PASS
... (trimmed)
  Present climate            winter, 14 C, 45 % humidity, equipment surface 12 C
  Power on allowed           yes
  Dew point                  2.2 C
  Dew point margin           9.8 C
  Recommended trim           0 dB, warm-up 0 min
... (trimmed)
Findings (with the status of the part):
  - none
... (trimmed)
exit status: 0
```

### Heat from the attic: WARN

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset summer-attic-heat-warn; echo "exit status: $?"
```

```text
Garage zone, open door and climate plan

Preset: summer-attic-heat-warn
  Heat from the attic brings the garage close to the highest ambient temperature of the amplifier.
  Shown because it warns.
  MADE-UP EXAMPLE VALUES: The preset values are made-up examples, not measurements. Replace them
  with your own.

OVERALL STATUS: WARN

Zone sync: PASS
  Zone        Latency       Delay   Samples
  garage    440.08 ms     0.00 ms         0  slowest
  loft      435.71 ms     4.37 ms       210
  Mode                       music
  Group latency              440.08 ms, the mode warns above 500 ms
  Parts                      plan PASS
  Audits                     plan ok

Open door: SKIPPED
  The garage door is closed in this preset, so nothing was checked here.

Climate: WARN
  Present climate            summer, 37 C, 35 % humidity, equipment surface not measured
  Power on allowed           yes
  Dew point                  19.0 C
  Dew point margin           18.0 C
  Recommended trim           -5.229 dB, warm-up 0 min
  Speed of sound             354.3 m/s, +3.03 % from the baseline
  Room modes                 28.1 -> 29.0 Hz, 56.2 -> 57.9 Hz
  Port tuning                32 -> 33.0 Hz
  Winter                     WARN, dew point margin 7.0 C, trim -2 dB
  Summer                     WARN, dew point margin 18.0 C, trim -5.229 dB
  Winter to summer           speed of sound +5.68 %
  Parts                      air_acoustics PASS, environment WARN, seasons WARN
  Audits                     air_acoustics ok, environment ok, seasons ok

Findings (with the status of the part):
  - WARN  Climate, environment: At 37 degrees C the heatsink has 30 % of its thermal headroom.
  - WARN  Climate, seasons: winter: At 6 degrees C the surrounds are stiff.

Recommendations:
  - Climate: Measure the room modes again before you rely on narrow EQ cuts made in another climate.
  - Climate: Measure the surface of equipment that was moved or stood in the cold: without
    equipment_surface_temp_c it is taken to be as warm as the air.
  - Climate: Lower the output by at least 5.229 dB and let the amplifier rest between loud passages.
  - Climate: winter: Measure the room modes again before you rely on narrow EQ cuts made in another
    climate.
  - Climate: winter: Measure the surface of equipment that was moved or stood in the cold: without
    equipment_surface_temp_c it is taken to be as warm as the air.
  - Climate: winter: Hold the level at least 2 dB below the usual ceiling and keep heavy bass out
    for 18 minutes of warm-up, counted from when the garage is above 10 degrees C.
  - Climate: The treble is brighter in summer: consider a cut in the brighter season, after a
    measurement.
  - Climate: Keep one cut-only DSP profile per season, each from its own measurement.
... (trimmed)
exit status: 0
```

- At 37 °C the amplifier has 30 % of its thermal reserve left. Turn down by at least 5.229 dB and leave pauses.
- **The status covers both seasons.** One of the two warnings is about the coming winter, not about today.
- The loft has the same transport as the garage, so it needs only 4.37 ms, for 1.5 m less air.

## When it says no

| Exit | Meaning |
|---|---|
| 0 | `PASS` or `WARN`. **Read the status**: a warning about condensation exits with 0 too |
| 1 | `FAIL`: a section failed, or an advisor result did not pass its audit |
| 2 | Invalid input. One `error:` line on standard error, and no report |

A `FAIL` comes from the open door or the climate: a driveway target without the headroom, a neighbor above the dBA limit, condensation, too
cold, too hot, too little clearance in the heat, or metal dust. **Zone sync only ever warns**, unless its audit fails. An alignment of more
than 1000 ms is refused as invalid input.

A door option with a closed door:

```sh
python3 examples/zone-climate/plan_garage_zones.py --preset closed-garage-mild --driveway-distance-m 8; echo "exit status: $?"
```

```text
error: --driveway-distance-m: the garage door is closed in the preset closed-garage-mild; use --preset open-bay-driveway-sync
exit status: 2
```

A door that is wider than the garage:

```sh
python3 examples/zone-climate/plan_garage_zones.py --door-width-m 7; echo "exit status: $?"
```

```text
error: door_width_m: the door must fit into the garage, whose width_m is 6.1
exit status: 2
```

Not a number:

```sh
python3 examples/zone-climate/plan_garage_zones.py --ambient-temp-c nan; echo "exit status: $?"
```

```text
error: argument --ambient-temp-c: 'nan' is not a finite number
exit status: 2
```

Half a season. The default preset has only a summer:

```sh
python3 examples/zone-climate/plan_garage_zones.py --season winter; echo "exit status: $?"
```

```text
error: --winter-temp-c: is needed too, as the preset open-bay-driveway-sync has no winter climate
exit status: 2
```

## Options

Lengths are in m, temperatures in °C. `--help` has every limit.

| Option | Meaning |
|---|---|
| `--preset`, `--list-presets` | Starting values, default `open-bay-driveway-sync`, and the list of them |
| `--json` | Everything, with the results of the advisors, the audits and the delay previews |
| **Zone sync** | |
| `--mode` | `music`, `video_lipsync` or `open_doorway`. Changes warnings, not delays |
| `--sample-rate-hz` | For zones that do not state their own |
| `--zones-json`, `--zones-file` | Your zones instead of those of the preset. One of the two |
| `--calibration-json` | Measured offsets, with `reference_zone` and `measurements` |
| **Driveway** (open door only) | |
| `--length-m`, `--width-m`, `--height-m` | Inside of the garage. The door is in the wall of width x height |
| `--door-width-m`, `--door-height-m` | The opening |
| `--indoor-spl-dba`, `--headroom-db` | Level inside now, and what amplifier and speakers have left |
| `--driveway-distance-m`, `--target-driveway-spl-dba` | Where the listeners are, and the level you want there |
| `--speaker-orientation` | `facing_outward`, `side_wall` or `facing_inward` |
| **Neighbor** (open door only) | |
| `--neighbor-distance-m`, `--time-of-day`, `--ordinance-limit-dba` | Distance, typical limit, or your local one |
| `--source-spl-dba`, `--source-reference-distance-m` | A level that you measured outside, and at which distance |
| `--bass-offset-db` | dBC minus dBA of your music |
| `--barrier-height-m`, `--source-height-m`, `--receiver-height-m`, `--source-to-barrier-m` | The fence and its geometry |
| `--no-barrier` | No fence |
| **Climate** | |
| `--ambient-temp-c`, `--relative-humidity-pct`, `--equipment-surface-temp-c` | Now, next to the equipment |
| `--season` | Which season "now" is: `winter` or `summer` |
| `--winter-temp-c`, `--winter-humidity-pct`, `--summer-temp-c`, `--summer-humidity-pct` | The two seasons to compare |
| `--baseline-temp-c`, `--baseline-humidity-pct` | The climate in which you tuned the system |
| `--room-modes-hz`, `--port-tuning-hz` | Frequencies at that baseline |
| `--pressure-kpa`, `--listening-distance-m` | Air pressure, and the path for the treble absorption |
| **Equipment** | |
| `--amp-max-ambient-c`, `--amp-min-operating-c`, `--amp-topology` | From the data sheet |
| `--enclosure-type`, `--surround-material` | Cabinet and woofer |
| `--ventilation-clearance-cm`, `--duty-hours` | Space around the heatsinks, and hours of use a day |
| `--dust-class`, `--equipment-ip-rating`, `--has-fan-or-filter` | Dust and how well the equipment is sealed |

## Use it in a script

The exit status alone hides a warning. Read the fields:

```sh
PYTHONPATH=. python3 -B - <<'PY'
import json
import subprocess

run = subprocess.run(['python3', 'examples/zone-climate/plan_garage_zones.py', '--json', '--preset', 'winter-condensation-fail'],
                     capture_output=True, text=True)
report = json.loads(run.stdout)
print(run.returncode, report['status'], report['section_status'])
print('power on allowed:', report['climate']['environment']['power_on_allowed'])
for zone in report['zone_sync']['plan']['zones']:
    print(zone['zone_id'], zone['compensation_delay_ms'], zone['snapcast_preview'])
print('applied:', report['applied'])
PY
```

```text
1 FAIL {'zone_sync': 'PASS', 'open_door': 'SKIPPED', 'climate': 'FAIL'}
power on allowed: False
garage 0.0 {'applied': False, 'max_gain_db': 0.0, 'added_delay_ms': 0.0, 'client_latency_change_ms': 0}
workshop 91.457726 {'applied': False, 'max_gain_db': 0.0, 'added_delay_ms': 91.457726, 'client_latency_change_ms': -91}
applied: False
```

The advisors can also be used alone. Zone sync has the [`garage-audio sync`](../zone-sync.md#commands) command, and the [environment
advisor](../environment-advisor.md#functions) and the [open door advisor](../open-door-advisor.md#functions) list their functions.

## Checklist

**Once**

- [ ] List every zone with its transport, buffer, filter length and distance. Use the same transport where you can.
- [ ] Set the planned delays, measure at least 3 times, and correct them.
- [ ] Measure the door, the distance to the chairs and the distance to the neighbor. Look up the local noise limit.
- [ ] Read the highest and lowest ambient temperature in the data sheet of the amplifier.
- [ ] Put a thermometer and a hygrometer next to the equipment.

**Before you open the door**

- [ ] Is the equipment still cold and the air outside warm and damp? Then leave it off.
- [ ] Turn down the zone that overlaps with the driveway.
- [ ] Switch to the open-door profile. No bass boost.
- [ ] Walk to the property line and read dBA **and** dBC.

**When the season changes**

- [ ] Measure the room again, and compare it with the last season.
- [ ] Clean filters, fans and heatsinks with the power off.
- [ ] Listen to the zones together once. If they have moved, calibrate again.

## Limitations

**Zone sync**

- **Latencies are added up from settings and not measured.** A setting that you do not know counts as 0 or as the guess of the transport
  preset.
- A fixed delay does not correct clock drift, and it holds for one place per zone.
- The doorway check knows arrival times only: no levels, no walls, no doors.

**Open door**

- **The bass loss is a separate, rough estimate** and not part of the dBA level. No EQ is proposed.
- **The aim losses of 0, 5 and 9 dB are typical A-weighted values.** They hardly hold for bass, so for speakers that do not face the bay the
  bass at the neighbor can be more than estimated.
- The loss of a fence is capped at 20 dB, for one thin fence on level ground.
- Wind, temperature layers, reflections, other houses and background noise are left out. On a calm night the sound can carry further.
- The noise limits are typical values, and the bass limit is a planning value. Nothing here is legal advice.

**Climate**

- **Condensation needs the surface temperature.** Without it, the surface is taken to be as warm as the air.
- It judges one moment and forecasts nothing. The air can change minutes after you open the door.
- **The trims, warm-up times and cleaning intervals are cautious rules of thumb.** The data sheet comes first.

**The planner**

- **It takes the worst status and does not model how the sections affect each other.** The open door does not cool the garage in the report,
  the temperature does not change the delays or the level on the driveway, and the trims for heat, cold and the neighbor are not combined.
- **The distances are not shared either.** `--driveway-distance-m` does not change the driveway zone in the sync section: give that with
  `--zones-json`.
- **Nothing is applied.** You carry every value over yourself, and only a measurement shows that it worked.

## Run the tests

```sh
python3 -m unittest examples/zone-climate/test_garage_zones.py
```

## Where next

- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): a level budget for day, evening and night
- [Outdoor patio, driveway and 70 V](outdoor-patio-and-70v-guide.md): speakers that belong outside
- [Seasonal maintenance and care](seasonal-maintenance-and-care.md): a calendar for the whole year
- [Network audio and Wi-Fi tuning](network-audio-and-wifi-tuning.md): if the zones will not stay together
- [AV lip-sync and codec latency](av-lipsync-and-codec-latency.md): video and live instruments
- [Amplifier matching and speaker load](amp-matching-and-speaker-load.md): how much headroom there really is
- [ABX blind listening tests](abx-listening-tests-and-loudness-matching.md): is the seasonal profile worth keeping?
- [Safety invariants](safety-invariants.md): why everything here only cuts
