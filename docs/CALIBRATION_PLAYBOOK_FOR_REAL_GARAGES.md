# 20-minute calibration playbook for real garages

A garage is a hard room: concrete floor, bare walls, a steel door, and sometimes a car in the middle. This playbook takes you from a cold garage to a
checked, cut-only correction with one UMIK-1 in about 20 minutes. A small script checks your plan and works out the five microphone positions first.

| Minutes | Step | Result |
|---|---|---|
| 0-3 | [Physical garage prep](#step-1-minutes-0-3-physical-garage-prep) | A quiet room in the state you listen in |
| 3-6 | [Safe stimulus and channel identify](#step-2-minutes-3-6-safe-stimulus-and-channel-identify) | Every output is the right speaker, at a safe level |
| 6-12 | [Five-position grid](#step-3-minutes-6-12-five-position-measurement-grid) | Five curves on the same frequency grid |
| 12-16 | [Cuts and sub alignment](#step-4-minutes-12-16-cut-only-trimming-and-sub-alignment) | A correction that never boosts |
| 16-20 | [Verify and keep a way back](#step-5-minutes-16-20-verify-and-keep-a-way-back) | Proof, and a dated snapshot |

The times assume that the system already plays and the microphone file is on your computer. For a first installation, start with the
[zero to calibrated walkthrough](ZERO_TO_CALIBRATED_WALKTHROUGH.md). The [calibration workflow playbook](CALIBRATION_WORKFLOW_PLAYBOOK.md) explains the
same work in more depth, with a dry run on synthetic data.

## Before you start: check the plan

Run this in a checkout of the repository. It needs Python and nothing else, plays nothing and changes nothing:

```sh
python3 examples/calibration-playbook-kit/sweep_plan_check.py --garage standard_2car_workbench_2_1
```

The last line says `READY TO MEASURE` or `BLOCKED`, and every failed check comes with its fix. The [walkthrough](#runnable-walkthrough) shows the output
and how to enter your own garage.

**These limits are hard.** No step of this playbook needs an exception:

| Setting | Limit |
|---|---|
| Identify tone, sent directly to one output | At most **-20 dBFS** |
| Measurement sweep | At most **-12 dBFS** |
| Tweeter high-pass with bi-amping | **800 Hz** or higher, and never below the minimum in the tweeter's data sheet |
| Subsonic high-pass of a ported sub | At least **max(18.0, 0.75 * Fb)** Hz, where Fb is the port tuning |
| Limiter, last on every output | **-12.0 to -0.1 dBFS** |
| Gain of every EQ band | At most **0.0 dB** |
| Alignment delay | **0 to 20 ms** |
| Playback | At most 4 hours (**240 min**), and no automatic restart |

The kit and the [agent policy engine](agent-policy-engine.md) use 0.75 of the port tuning. The [DSP linter](dsp-linter.md) alone accepts 0.65, so a clean
lint does not prove this rule; the kit checks the stricter one itself. The reasons are in the
[speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Step 1 (minutes 0-3): physical garage prep

1. **Set the door as you listen.** A closed door reflects bass and holds it in the room. An open one lets much of it out, so the modes and their peaks
   change. **If you also work with the door open, measure both states** and keep two corrections. Do not average them: the result would fit neither. The
   second state means a second round of step 3, about 6 minutes more. With the door open, think of the neighbors: see the
   [open door advisor](open-door-advisor.md) and [neighbor noise](guides/neighbor-noise-and-open-door.md).
2. **Set the bay as it usually is.** A parked car is a large reflector and takes up air volume. If the car is normally there, measure with it, and move
   any position that it covers to the nearest free spot. Write down the state either way. Never run the engine for a measurement.
3. **Switch off the noise:** air compressor, shop-vac, box fan, dust collection, heater. A compressor that starts by itself in the middle of a sweep ruins
   the take, so switch it off at the unit.
4. **Match the microphone and its file.** The UMIK-1 has one file for each direction:

   | Measurement | Capsule | Calibration file |
   |---|---|---|
   | The five room positions | Straight **up at the ceiling** | **90°** |
   | One speaker on its axis, close up | **At the speaker** | **0°** |

   With the wrong file the bass looks right and only the treble is off, so nobody notices. See
   [0° or 90°](guides/measurement-mic-calibration-and-sweep-guide.md#0-or-90) and the [microphone calibration engine](mic-calibration-engine.md).

## Step 2 (minutes 3-6): safe stimulus and channel identify

Turn the amplifiers down first, and wear hearing protection or leave the garage while a sweep plays. The
[hearing safety advisor](hearing-safety-advisor.md) covers longer sessions.

1. **Compare the channel map with the cables.** On a container installation, `/etc/garage-audio/docker-device.json` names the one DAC and the `outputs` in
   use, counted from 1 like the jacks. Read it, do not edit it here. Channels in CamillaDSP and in this kit count from 0, which is the usual mistake: see
   [DAC channel mapping](guides/dac-channel-mapping-and-routing-guide.md).
2. **Check the protection before the first tone.** Bi-amped tweeters need their high-pass at 800 Hz or higher. A ported sub needs its subsonic high-pass at
   max(18.0, 0.75 * Fb) or higher, as the cone is hardly controlled by the box below the port tuning. A 32 Hz port needs 24 Hz, a 30 Hz port 22.5 Hz.
3. **Identify one output at a time, at -20 dBFS or below.** The right speaker, and only that one, must make the sound. If a tweeter plays what the woofer
   should, stop and fix the cable.
4. **Choose the sweep level, -12 dBFS or below.** Start near -20 dBFS and go up only if the sweep does not stand out from the noise. A longer sweep or more
   averages help too, without extra level: see the [sweep advisor](sweep-advisor.md).
5. **Keep the play cap** at 240 minutes or less, so a forgotten session ends by itself.

Stop at once if a driver rattles, scrapes or smells.

## Step 3 (minutes 6-12): five-position measurement grid

These are the kit's positions for the standard 2-car garage, 6.2 m wide, 6.0 m long and 2.7 m high:

| # | Position | x (m) | y (m) | z (m) |
|---|---|---|---|---|
| 1 | Workbench Center | 3.10 | 5.10 | 1.20 |
| 2 | Left Tool Chest | 0.93 | 3.30 | 1.20 |
| 3 | Right Bench | 5.27 | 3.60 | 1.20 |
| 4 | Standing Rear Bay | 2.17 | 4.20 | 1.60 |
| 5 | Driveway Threshold | 3.72 | 0.50 | 1.60 |

**x** runs across the width, from the left wall as you look in through the garage door. **y** runs from the door (0) to the back wall, and **z** is the height
above the floor. All positions stay 0.5 m or more from walls, floor and ceiling, because close to a surface the bass is louder than anywhere you listen. Your
own garage gets its own numbers.

At each position:

1. Put the microphone on a stand, pointing at the ceiling. Within 10 cm of the coordinates is close enough.
2. Step out of the way and take two sweeps. If they differ by more than 1.5 dB, look for noise or a loose stand, and repeat.
3. Save the curve under the name of the position. Do not change level, gain or speakers between positions.

How to record a sweep is in the [measurement walkthrough](guides/measurement-walkthrough.md).

### Why five positions beat one

Concrete reflects nearly all the bass, so one curve mixes two things that look the same:

- **A room mode** belongs to the whole garage. In this one, the first modes are at 27.7 Hz (width), 28.6 Hz (length) and 63.5 Hz (height). If most positions show the same peak, a cut helps
  everywhere.
- **Local interference** belongs to one spot. Half a metre away the peak can be a dip, and an EQ made for the first spot makes the second one worse.

A single curve cannot tell them apart, while the spread between five can. The
[multi-mic spatial averaging engine](multi-mic-spatial-averaging-engine.md) does this sorting; it recommends 4 to 8 positions. Give it the five curves as they
are, not one average.

## Step 4 (minutes 12-16): cut-only trimming and sub alignment

1. **Cut the peaks that the positions share.** Enter the five curves in a JSON file, as shown in
   [measure your garage](multi-mic-spatial-averaging-engine.md#measure-your-garage), and let the engine design the cuts:

   ```sh
   python3 -m garage_audio.multi_mic_spatial_averaging_engine --input my_curves.json
   ```

   Every gain is 0.0 dB or lower. A few cuts in the bass do most of the work.
2. **Never boost a null.** A dip from SBIR (speaker boundary interference) is a cancellation: the reflection arrives in opposite phase. A boost raises both,
   so the hole stays, while +10 dB takes ten times the amplifier power. Move the speaker, the sub or the seat instead.
3. **Keep shelves gentle:** cut only, with a Q of 0.7071 or less. A higher Q overshoots, so part of a cutting shelf becomes a boost.
4. **Align the sub with 0 to 20 ms.** Delay whichever source arrives first; sound travels about 34 cm per millisecond. A delay is never negative: if the sub
   would need one, delay the mains instead. Start with a tape measure, since the UMIK-1 has its own clock and its arrival times are not absolute.
5. **End every output with a limiter** between -12.0 and -0.1 dBFS. The kit uses -1.0 dBFS, or your own ceiling if that is lower.

## Step 5 (minutes 16-20): verify and keep a way back

1. **Save the old state before you apply anything.** Copy the configuration that runs now into a folder with the date, together with a note on the door, the
   car and the sweep level:

   ```sh
   snapshot="calibration-$(date +%F)"
   mkdir "$snapshot" && cp current.yml "$snapshot/before.yml"
   ```

   `current.yml` stands for your own configuration file. If `mkdir` says that the folder exists, choose another name, so that no older snapshot is
   overwritten.
2. **Lint the new configuration.** Go on only with **0 violations and 0 warnings**. The linter reads JSON, and only knows the drivers that you name:

   ```sh
   garage-audio lint-dsp check new.json --speaker-mode 2.1 --ported-sub-channel 2 --port-tuning-hz 32
   garage-audio lint-dsp check new.json --speaker-mode biamp --tweeter-channel 1 --tweeter-channel 3
   ```

3. **Apply it at low volume and sweep the five positions again**, with the same level, door and car. If time is short, repeat at least the workbench and the
   position that was worst.
4. **Compare.** The shared peaks should be lower, and the bass more even between about 30 and 200 Hz. Nulls stay where they were, and that is fine. If a
   position got clearly worse, take out the cut that did it. [Measure, improve, verify](guides/measure-improve-verify.md) has the details.
5. **Go back if in doubt.** Stop playback, restore `before.yml` and start again at low volume. For the services around it, see [audio recovery](audio-recovery.md)
   and the [Docker rollback contract](docker-rollback.md), which is not yet verified on a release.

A global cut lowers a peak at every position by the same amount. So look for a smaller deviation from the target, not for identical curves: differences between
the positions come from the room, and only placement, treatment or several subs reduce them.

## Runnable walkthrough

The kit is [`sweep_plan_check.py`](../examples/calibration-playbook-kit/sweep_plan_check.py) with four synthetic garages in
[`sample_garages.json`](../examples/calibration-playbook-kit/sample_garages.json). All output below is real.

<!-- exit 0 -->
```sh
python3 examples/calibration-playbook-kit/sweep_plan_check.py --list
```

```text
standard_2car_workbench_2_1: 2-car garage with a workbench, 2.1 with a 32 Hz ported sub: ready
compact_1car_shop_stereo: 1-car workshop, two sealed full-range speakers: ready
detached_3car_biamp_unsafe_sweep: Detached 3-car garage, bi-amped: sweep too loud, tweeters without a high-pass
car_parked_unsafe_identify_and_subsonic: 2-car garage with a parked car: identify too loud, subsonic filter too low for the port
```

A garage that is ready:

<!-- exit 0 -->
```sh
python3 examples/calibration-playbook-kit/sweep_plan_check.py --garage standard_2car_workbench_2_1
```

```text
Sweep plan: standard_2car_workbench_2_1
Room: 6.2 m wide, 6.0 m long, 2.7 m high; speakers: 2.1

Checks
  PASS  room_dimensions     6.2 x 6.0 x 2.7 m  (each >= 1.0 m)
  PASS  mic_orientation     90 deg with the 90deg file  (microphone and file agree)
  PASS  sweep_level         -15.0 dBFS  (<= -12.0 dBFS)
  PASS  identify_level      -22.0 dBFS  (<= -20.0 dBFS)
  SKIP  tweeter_highpass    not bi-amped  (>= 800 Hz)
  PASS  subsonic_highpass   24.0 Hz  (>= 24.0 Hz for a 32.0 Hz port)
  PASS  limiter             -1.0 dBFS  (-12.0 to -0.1 dBFS)
  PASS  sub_delay           2.5 ms  (0 to 20 ms)
  PASS  play_cap            240 min  (<= 240 min)
  PASS  measurement_config  0 violations, 0 warnings  (dsp_linter: 0 and 0)

Microphone positions in m (x from the left wall, y from the garage door, z from the floor)
  1  Workbench Center    x  3.10  y  5.10  z  1.20
  2  Left Tool Chest     x  0.93  y  3.30  z  1.20
  3  Right Bench         x  5.27  y  3.60  z  1.20
  4  Standing Rear Bay   x  2.17  y  4.20  z  1.60
  5  Driveway Threshold  x  3.72  y  0.50  z  1.60

First axial modes: length 28.6 Hz, width 27.7 Hz, height 63.5 Hz

READY TO MEASURE
```

A garage that is not. Each problem has its fix, and the exit status is 1:

<!-- exit 1 -->
```sh
python3 examples/calibration-playbook-kit/sweep_plan_check.py --garage detached_3car_biamp_unsafe_sweep
```

```text
Sweep plan: detached_3car_biamp_unsafe_sweep
Room: 9.2 m wide, 7.0 m long, 3.2 m high; speakers: biamp

Checks
  PASS  room_dimensions     9.2 x 7.0 x 3.2 m  (each >= 1.0 m)
  PASS  mic_orientation     90 deg with the 90deg file  (microphone and file agree)
  FAIL  sweep_level         -6.0 dBFS  (<= -12.0 dBFS)
  PASS  identify_level      -20.0 dBFS  (<= -20.0 dBFS)
  FAIL  tweeter_highpass    missing  (>= 800 Hz)
  SKIP  subsonic_highpass   no ported enclosure  (ported only)
  PASS  limiter             -3.0 dBFS  (-12.0 to -0.1 dBFS)
  SKIP  sub_delay           not given  (0 to 20 ms)
  PASS  play_cap            180 min  (<= 240 min)
  PASS  measurement_config  0 violations, 0 warnings  (dsp_linter: 0 and 0)

Fix before you measure
  1. SWEEP_TOO_LOUD: lower the sweep level from -6.0 to -12.0 dBFS or below
  2. TWEETER_HPF_MISSING: set the tweeter high-pass to 800 Hz or higher, and not below the minimum of the tweeter's data sheet

Microphone positions in m (x from the left wall, y from the garage door, z from the floor)
  1  Workbench Center    x  4.60  y  5.95  z  1.20
  2  Left Tool Chest     x  1.38  y  3.85  z  1.20
  3  Right Bench         x  7.82  y  4.20  z  1.20
  4  Standing Rear Bay   x  3.22  y  4.90  z  1.60
  5  Driveway Threshold  x  5.52  y  0.50  z  1.60

First axial modes: length 24.5 Hz, width 18.6 Hz, height 53.6 Hz
Note: The door is open: measure the closed door as a second plan, and do not average the two.

BLOCKED: 2 problems
```

`--emit-yaml` prints a CamillaDSP configuration for the measurement, without any EQ. It is always the corrected one: for a blocked garage too, it has the
missing high-pass and a valid limiter. This is the end of it for the garage with the parked car, whose subsonic filter is raised from 12 to 22.5 Hz:

<!-- exit 1 -->
```sh
python3 examples/calibration-playbook-kit/sweep_plan_check.py --garage car_parked_unsafe_identify_and_subsonic --emit-yaml
```

```yaml
filters:
  left_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  left_limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
  right_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  right_limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
  sub_subsonic: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 22.5, "order": 4}}
  sub_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80.0, "order": 4}}
  sub_delay: {"type": "Delay", "parameters": {"delay": 4.0, "unit": "ms", "subsample": true}}
  sub_limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Mixer", "name": "routing"}
  - {"type": "Filter", "channels": [0], "names": ["left_highpass", "left_limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["right_highpass", "right_limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["sub_subsonic", "sub_lowpass", "sub_delay", "sub_limiter"]}
```

- **Replace the device names** at the top, and set the formats and channel counts of your interface.
- **The sweep and identify levels are not in this file.** Set them where you play the signal.
- **Without a usable tweeter high-pass, the kit takes 2000 Hz**, well above the floor, as it does not know your tweeter. Check it against the data sheet.

### Your own garage

Copy `sample_garages.json`, keep one profile, and change the numbers. The fields are described at the top of the script.

```sh
python3 examples/calibration-playbook-kit/sweep_plan_check.py --input my_garage.json
```

| Option | What it does |
|---|---|
| `--list` | List the garages |
| `--garage NAME` | Check one garage |
| `--input JSON_FILE` | Use your own file; add `--garage` if it has several garages |
| `--json` | Print the report as JSON; together with `--emit-yaml` it includes the configuration |
| `--emit-yaml` | Print only the configuration |

Exit status: **0** ready, **1** blocked, **2** unusable input, an unknown garage or a wrong option.

**`READY` is about the plan, not about your hardware.** The script does not see your wiring, amplifier gain or volume.

## Share your garage

- **Get your own five-position plan in 10 seconds:** measure width, length and height, and run the kit.
- **Share your before and after.** A garage blueprint with dimensions, speakers, door state and both sets of curves helps the next person with the same
  concrete box. Read [CONTRIBUTING.md](../CONTRIBUTING.md) and open a [pull request](https://github.com/blankenshipz/garage-audio/pulls). Leave out
  addresses, serial numbers and host names.
- **Stuck on a tricky layout?** Open an [issue](https://github.com/blankenshipz/garage-audio/issues) with the output of the kit and your curves.

More fixtures to try without hardware are in the [calibration playbook examples](../examples/calibration-playbooks/README.md).
