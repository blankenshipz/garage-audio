# Outdoor and driveway audio guide

Saturday morning: the bay door is up, the car is wet, and the music from the garage sounds thin and far away as soon as you walk to the
front bumper. So you turn it up. Now it is too loud at the workbench, still thin at the bumper, and the neighbor closes a window.

The volume knob is the wrong tool. This guide is about the right ones: where the speakers go, how loud they have to be, what the wire and
the weather allow, and how to keep an evening outside friendly. A small script checks a plan before you buy or drill anything.

> **Status:** every number here is calculated from made-up example values or copied from a run of the script. **Nothing on this page was
> measured on a real driveway or a real 70 V line.** A `PASS` is no electrical approval and no permission from the neighbors.

| You want to | Go to |
|---|---|
| Know the dangers first | [Safety](#safety) |
| Find the situation that is most like yours | [Four real situations](#four-real-situations) |
| Understand why it sounds thin outside | [Why open air sounds thin](#why-open-air-sounds-thin) |
| Choose the wiring | [8 ohm or 70 V / 100 V](#8-ohm-or-70-v--100-v) |
| Stay on good terms | [Polite at the property line](#polite-at-the-property-line) |
| Hang speakers where it rains | [Rain, sun and salt](#rain-sun-and-salt) |
| Set the high-pass and the limiter | [Pair it with the Garage Audio DSP](#pair-it-with-the-garage-audio-dsp) |
| Check a plan | [Run the planner](#run-the-planner) |
| Know what nobody checks for you | [Limits](#limits) |

| File | What it is |
|---|---|
| [`plan_outdoor_zone.py`](../../examples/outdoor-zone/plan_outdoor_zone.py) | The planner. Standard library only. It prints a report and plays, writes and applies nothing |
| [`test_outdoor_zone.py`](../../examples/outdoor-zone/test_outdoor_zone.py) | Its tests |

**How this fits with the other pages.** The [patio and 70 V guide](outdoor-patio-and-70v-guide.md) goes deeper into the line itself: the
cable loss worked out, taps, transformers, and an installation checklist. It has a planner of its own with other presets. This page starts
from what you do outside, and spends its time on distance, neighbors and the DSP. The formulas and limits of both are in the [outdoor zone
advisor](../outdoor-zone-advisor.md).

## Safety

- **A 70 V or 100 V line can give a shock.** Switch the amplifier off and **unplug it before you touch the wiring**. Cover every terminal.
- **Outdoors, use only mains outlets with GFCI (RCD) protection** and a weatherproof cover. Find out why it trips; never bypass it. It
  watches the mains side, so do not count on it to protect you from the speaker line.
- **Keep mains gear away from the wash.** The amplifier, the player and any extension cord stay dry inside, not on the wet driveway.
- **Every speaker overhead gets a safety cable** on its own structural anchor. People and cars are below it. See
  [mounting](speaker-mounting-and-vibration-safety.md#safety-cable-checklist).
- **Follow the local electrical code** for the speaker line too, and leave fixed mains wiring to a licensed electrician. Never put speaker
  line and mains in one conduit or box. Have buried utilities marked before you dig.
- **Look up the local noise rules** and quiet hours. They differ from town to town, and no script here knows yours.
- **Protect your ears.** From 85 dBA, long exposure can harm hearing, and the person under the speaker gets far more than the far edge. With
  the grinder running, music on top is not the answer. See [hearing safety](../hearing-safety-advisor.md).

## Four real situations

**Washing the car.** Two weatherproof speakers under the eave above the garage door, facing the car. They are close, so they need little
power, and an ordinary 8 ohm run is enough. That is the default preset, `covered-driveway-pair-pass`. "Under the eave" means dry: if your
hose reaches the speakers, plan them as `open_patio`. A pressure washer does not belong near any of them.

**Working on the car.** You are at one spot, half inside the bay, for hours. One modest speaker a few steps away is better than a loud
garage: halve the distance, and it can play 6 dB lower. You can also still hear a tool that sounds wrong, or a person who calls you. If the
speakers stay inside and play out through the open door, that is another calculation: see the [open
door](neighbor-noise-and-open-door.md#what-the-open-door-changes).

**A patio evening.** Six people at a table want to talk. The music has to be nice at the table and unremarkable at the fence. Here a low
target matters more than any piece of equipment. [Polite at the property line](#polite-at-the-property-line) has the numbers.

**A backyard hang.** People are spread over 18 m, and the far speaker is a long way from the amplifier. Many small speakers on a 70.7 V line
fit that job: `backyard-70v-six-pass`. One big speaker on the house wall does not, as `deep-yard-spill-dropoff-warn` shows.

**Does the garage play along?** Then you hear both at once. Two zones that are fed at different speeds echo, and even a perfect setting is
right for one spot only. See [zones that arrive together](zone-sync-and-garage-climate-guide.md#zones-that-arrive-together).

## Why open air sounds thin

Two different things happen when you walk out of the garage, and they are often mixed up.

**1. The level falls with distance.** In a room, walls and ceiling send the sound back, and the level evens out a few steps from the
speaker. In the open, the *free field*, it just spreads over a larger and larger sphere:

```text
loss in dB = 20 * log10(distance / 1 m)      twice the distance: about 6 dB less
```

6 dB is four times the amplifier power. You cannot buy your way out of distance; you have to move the speaker.

**2. The room stops helping the bass.** A garage reinforces low notes, because its walls and corners keep them in. Outside, that room gain
is gone. **Air does not eat the bass:** from a small speaker, treble and bass both lose about 6 dB per doubling. What is missing is what the
garage added before. On top of that, ears are less sensitive to bass at low levels, so quiet music sounds thinner still.

What helps:

- Put the speakers close to the people. A wall right behind them gives some bass back.
- **Do not boost the bass.** It costs headroom and cone travel, and at the neighbor the bass is what is left over: a fence stops the treble
  better. Garage Audio only cuts anyway.
- If you want real bass outside, use a subwoofer near the seats on its own amplifier channel, not on a 70 V line.

### How the advisor turns this into numbers

It puts all speakers at the front edge of the area. `area_depth_m` runs away from them, and the height counts too, because the sound travels
along a slant:

```text
height  = mount_height_m - ear_height_m
d_near  = sqrt(max(1, 0.2 * depth)^2 + height^2)     nearest listener
d_far   = sqrt(depth^2 + height^2)                   far edge
drop    = 20 * log10(d_far / d_near)                 above 8 dB warns
```

For the car wash, 5 m deep with speakers 1.9 m above the ears, the two distances are 2.147 m and 5.349 m, and the drop is 7.928 dB. Three
lessons are hidden in these lines:

- **Higher is more even.** Extra height stretches the short near path more, in proportion, than the long far one. With speakers at ear
  height, any area of 5 m or more drops by 14 dB (20 log10(5)).
- **More power never fixes the drop.** It lifts front and back alike. Use a shallower area, more rows, or a higher mount.
- **The target counts at the far edge**, and each speaker has to reach it alone. What the others add is left out. So the real level is
  somewhat higher than the target, and much higher near the speakers.

The advisor calculates with one level for all frequencies. **It does not know about the missing bass**: that part is for your ears.

## 8 ohm or 70 V / 100 V

| | 8 ohm ("low-Z") | 70.7 V or 100 V line |
|---|---|---|
| Good for | One or two speakers, short run | Many speakers, or a long run |
| Wiring | Each speaker or pair back to the amplifier | One pair of wires past all speakers |
| Level per speaker | The same for all on a channel | Chosen by the tap on each speaker |
| Bass | As good as the speaker | Limited: a high-pass is mandatory |
| Amplifier | An ordinary one | One with a 70 V or 100 V output |
| Checked by this planner | **No**, only level and weather | Load, cable loss and high-pass |

**Stay with 8 ohm while you can.** Switch when you want to hang a third and fourth speaker on one channel, or when the run is so long that
the wire takes a real part of the power. A higher voltage carries the same watts with less current, so the wire heats less. The [patio
guide](outdoor-patio-and-70v-guide.md#a-worked-comparison) compares both over 10 m and 80 m.

### If you go 70 V or 100 V

- **Taps:** each speaker has a transformer with a power setting. The taps simply add up. Half the tap is 3 dB quieter, so the speaker beside
  the table can have a small tap and the one at the back a larger one.
- **Read the tap for your voltage.** A tap marked 25 W for 70 V takes about 50 W on a 100 V line.
- **Reserve:** keep the sum of the taps at or below 80 % of the amplifier. Above that the planner warns, and above 100 % it fails.
- **Cable loss:** above 1 dB warns, above 2.5 dB fails. The speakers get quieter by **twice** as many dB (`level_drop_db`), and that is
  reported but not judged. The planner reminds you that the headroom does not include it.
- **High-pass: not optional.** Bass saturates the small transformers, and a saturated one is nearly a short circuit for the amplifier. None,
  or below 40 Hz, fails; 40 to below 50 Hz warns; set 50 to 70 Hz. [Why](outdoor-patio-and-70v-guide.md#the-mandatory-high-pass).
- **Never connect a plain 8 ohm speaker to the line.** Speakers with a switch for both: check it before you connect.

### If you stay with 8 ohm

**The planner checks neither the speaker cable nor the load on the amplifier.** It prints `Distributed line: SKIPPED`, and a `PASS` then
says nothing about either. Do those two yourself:

- **Cable:** the [cabling advisor](../cabling-advisor.md) and the [wire gauge
  table](passive-crossover-and-cabling-guide.md#choose-the-wire-gauge). For 15 m, one way, to one 8 ohm speaker:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.cabling_advisor import evaluate_speaker_run

for awg in (18, 16, 14):
    run = evaluate_speaker_run({'awg': awg, 'length_m': 15, 'nominal_impedance_ohm': 8})
    print(f"AWG {awg}: {run['round_trip_resistance_ohm']:.2f} ohm, {run['loss_db_nominal']:.2f} dB, {run['verdict']}")
PY
```

```text
AWG 18: 0.63 ohm, 0.66 dB, improve
AWG 16: 0.40 ohm, 0.42 dB, suitable
AWG 14: 0.25 ohm, 0.27 dB, suitable
```

- **Load:** two 8 ohm speakers in parallel are 4 ohm, and four are 2 ohm, too low for many amplifiers. See [amplifier
  matching](amp-matching-and-speaker-load.md#series-parallel-and-the-traps).

## Polite at the property line

**A `PASS` does not mean that the neighbors are fine.** The advisor calculates `d_quiet_m`, the distance at which the sound has fallen to
`--neighbor-limit-dba`, and stops there. It does not know where your property line is, there is no option to tell it, and it never judges
the distance. The planner shows it twice, under a heading that says `reported, NOT judged`:

| Line of the report | JSON field | Meaning |
|---|---|---|
| `At full power` | `full_power_m` | Everything turned up as far as the plan allows. Somebody will, one day |
| `With just the power for the target` | `at_target_m` | You play at the target and leave it there |

Both count all speakers. The second is `not available` if the target cannot be reached, or if the taps differ.

**Compare them with your fence.** Even the car wash example reaches 55 dBA only after 67.4 m at the target. At any other distance the level
is `limit + 20 * log10(reach / distance)`. This does it for a property line at 20 m:

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --json | python3 -c '
import json, math, sys
line_m = 20
reach = json.load(sys.stdin)["neighbor_reach"]
for name in ("full_power_m", "at_target_m"):
    over = 20 * math.log10(reach[name] / line_m)
    level = reach["limit_dba"] + over
    print(f"{name}: about {level:.1f} dB at {line_m} m, {over:+.1f} dB against the limit")
'
```

```text
full_power_m: about 74.0 dB at 20 m, +19.0 dB against the limit
at_target_m: about 65.6 dB at 20 m, +10.6 dB against the limit
```

So this plan passes, and is still far too loud for a neighbor at 20 m. What to do about it, best first:

### 1. Lower the evening target

This is free, and it works best. The same pair in the evening, with a quieter background and a limit of 50 dBA, so with `--ambient-noise-dba
45` and `--neighbor-limit-dba 50`:

| Change | Reaches 50 dBA at the target after | Status |
|---|---|---|
| `--target-spl-db 74`, as for the car wash | 119.9 m | PASS |
| `--target-spl-db 68` | 60.1 m | PASS |
| `--target-spl-db 62` | 30.1 m | PASS |

**6 dB less halves the distance.** All three rows pass, but the middle column decides how the evening ends. People talk at about 60 dB, so
music at 62 dB is already clearly there: a good start for a dinner.

The planner warns if the target is less than 10 dB above the background. In the evening the background is lower as well, so a lower target
still works.

### 2. Move closer, with more and smaller speakers

Three ways to fill the deep yard of the preset, each with its target of 80 dB:

| Plan | Options on `deep-yard-spill-dropoff-warn` | Drop | Reaches 50 dBA at the target after |
|---|---|---|---|
| Two speakers on the house, 12 m deep | None | 12.1 dB | 542.7 m |
| Six speakers on the house | `--speaker-count 6` | 12.1 dB | 939.9 m |
| Three rows of two, each for 4 m | `--area-depth-m 4 --speaker-count 6` | 6.6 dB | 339.8 m |

**It is the shorter distance that helps, not the number.** More speakers in the old place only add sound. In rows, each one plays much
quieter, and the yard is more even too. Two catches: the last row is now closer to the back fence, and at **full** power six speakers reach
further than two (1095.4 m instead of 632.5 m). Limit the volume.

For a small patio the same idea looks like this: 3 m deep, speakers at 2.2 m, target 62 dB. That brings the reach at the target down to
17.6 m for the evening limit of 50 dBA. It is the first plan here that fits a line at 20 m, if only just:

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --area-depth-m 3 --area-width-m 4 --mount-height-m 2.2 --target-spl-db 62 --ambient-noise-dba 45 --neighbor-limit-dba 50
```

### 3. Aim

Point the speakers down at the people, and back toward your own house if you can, never across the fence. This lowers mids and treble.
**Bass goes everywhere**, whatever the speaker points at, so turn it down instead. The planner has no input for the aim: it takes the
speaker as equally loud in all directions.

### 4. Measure at the line

1. Stand at the property line, at the point nearest to the neighbor's window or terrace, with a meter or a checked phone app.
2. With the music off, read the background in dBA and in dBC.
3. Play your real evening music at the volume you want, and read both again. If a reading is less than 10 dB above the background, the
   background is part of it.
4. Too much dBA: turn down. dBA fine, but **dBC 15 dB or more above it**: it is mostly bass that arrives, so lower the bass. A meter in dBA
   hardly shows bass, and bass is what people complain about.
5. Mark that volume. It is the evening maximum.

Limits by time of day, and a calculator for sound that leaves through the garage door: [the property-line
budget](neighbor-noise-and-open-door.md#the-property-line-budget). And tell the neighbors before a party. No decibel does as much as that.

## Rain, sun and salt

| Where it hangs | `--exposure-tier` | Smallest rating | No drip loop |
|---|---|---|---|
| Soffit or eave, dry in normal rain | `covered_eave` | IP44 | Warns |
| Patio, partly sheltered | `open_patio` | IP55 | Warns |
| Open to rain and sun | `full_rain_sun` | IP65 | **Fails** |
| Near the sea | `coastal_salt` | IP66 | **Fails** |

- **Both digits count, one by one**: dust, then water. IP54 is enough under an eave, but fails on an open patio for its water digit.
- **Be honest about the eave.** Wind-driven rain, a sprinkler or the hose at the car makes it an open patio.
- **Direct sun always warns.** The planner has no input for a UV rating, so it cannot know that you bought the right cable. Check that the
  jacket and the enclosure are UV-rated, or use conduit, and then take the `WARN` as done. Use `--no-uv-direct-sun` only if both are really
  in the shade.
- **The coast always warns**, even with IP66, and no option takes it away. An IP test uses no salt. Use 316 stainless hardware and sealed
  connectors, rinse them, and look at the mounts every year.

**Drip loop:** let the cable sag below the speaker terminals and below the hole in the wall, so that water runs to the lowest point and
falls off there instead of following the cable inside.

```text
 wall hole o--.          .--[ speaker ]
               \        /
                `--..--'   <- lowest point, in free air: water drips here
```

The planner takes your word for it, and every preset except the broken IP44 one states a loop. A `PASS` says only that you said so. The longer [weather
checklist](outdoor-patio-and-70v-guide.md#weather-checklist) covers cold, burial and connectors.

## Pair it with the Garage Audio DSP

**There is no "outdoor zone" in the DSP.** The device worker knows the layouts 2.0, 2.1, 2.2 and bi-amp, and the planner sends nothing to
it: you carry the values over yourself. In practice there are two ways:

| Way | What you get |
|---|---|
| The outdoor amplifier shares the signal of the garage mains | Simple. But filters, limiter and digital volume are the same for both zones. Set the outdoor level at its amplifier |
| The outdoor zone has its own host and DAC, as a 2.0 system | Its own high-pass, limiter and volume. More to build, and the zones have to be [synchronized](../zone-sync.md) |

### High-pass

- The best place for the line is a high-pass in the 70 V amplifier itself. Many have one: switch it on, and read its frequency.
- In Garage Audio it is `protection.mains_highpass_hz` in the root-owned [tuning policy](../operations/install.md#10b-tuning-policy), 20 to
  120 Hz. **The default is `null`: no high-pass.** A 2.0 system sends deep bass straight to your transformers until you set it.
- It applies to both mains. If the garage speakers share the signal, they lose the same bass.
- It is a second-order Butterworth filter: at 60 Hz it is 3 dB down at 60 Hz and 12.3 dB down at 30 Hz. That is gentle. If the data sheet of
  the transformer asks for more, use the filter of the amplifier too, or a higher frequency.
- With a routed subwoofer, the crossover also takes the bass off the mains. Do not count on it for the line: someone may change the layout.

**Then tell the planner the frequency that is really set.** `--hpf-hz 60` sets no filter. It only says that there is one.

### Limiter

On the supported stack, each output ends in a limiter that cannot be switched off. Its ceiling is `protection.limiter_db`, -12 to -0.1 dBFS
and -1 by default, with **one value for all outputs**. All EQ and trims only cut, and at least 6 dB of headroom is taken off before the
limiter.

- **The ceiling protects the driver from accidents, and only if it is worked out for your amplifier.** The default protects no particular
  speaker. Take the steps of the [gain staging and limiter guide](gain-staging-and-limiter-guide.md#step-by-step).
- **It is not a neighbor control.** It cuts peaks and distorts when it works; the average hardly changes. For the neighbors, turn the volume
  down.
- **It is not in the planner.** You can put it in, by entering the power that the ceiling leaves.

An example for the car wash pair: 80 W into 8 ohm, a DAC with 2 Vrms, and an amplifier of 100 W with a gain of 26 dB.

```sh
python3 -m garage_audio.cli limiter design --driver-type fullrange --rms-power 80 --impedance 8 --amp-power 100 --amp-gain-db 26
```

```text
Limiter plan for a fullrange, sealed. Nothing was applied.
  Driver           80 W into 8 ohm: at most 25.30 Vrms, peaks of 80.00 V
  Amplifier        28.28 Vrms (100 W), gain 26.0 dB
  0 dBFS           2.000 Vrms from the DAC, 39.91 Vrms at the driver before the amplifier clips
  Limiter ceiling  -6.97 dBFS, set by the thermal limit with a margin of 3.01 dB
  RMS, peak        -6.97 dBFS, 0.00 dBFS
  Timing           lookahead 3 ms, attack 5 ms, release 250 ms, if the limiter has such controls
Recommended:
  - The ceiling is 3.01 dB below the thermal limit, more than the safety margin of 2 dB: driven far above it, a clamping limiter makes a square wave, which heats that much more than a sine.
  - Put the limiter last on the channel, after the high-pass filters, and test at a low level first.
Safety audit: passed
Cuts only: the limiter stays on with a ceiling of at most 0 dBFS, a ported box needs a subsonic high-pass and a tweeter one of at least 800 Hz.
```

A sine at -6.97 dBFS is 17.89 V at the speaker, or 40 W: half of the 80 W in the preset. So ask the planner again:

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --speaker-max-watts 40; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: covered-driveway-pair-pass
...
Status: PASS
Changed by options: --speaker-max-watts

Coverage (free field): PASS
...
  Front-to-back drop                  7.928 dB
...
  Headroom, far edge                  5.455 dB
...
Distance at which the sound drops to 55 dBA (reported, NOT judged)
  At full power                       126.3 m
  With just the power for the target  67.4 m
...
Issues:
...
Checks: structure PASS, coverage PASS, distributed_line SKIPPED, weatherproofing PASS
Result: PASS
exit 0
```

The plan still passes, with 3 dB less headroom, and full power reaches 126.3 m instead of 178.7 m.

**The limiter advisor is not made for a 70 V line.** It plans one driver at a known impedance, not a line with transformers. There the taps
limit the power of the speakers, at the rated line voltage. Match the DAC and the amplifier so that digital full scale does not push the
amplifier into clipping, and leave the rest to the reserve and the high-pass.

### Volume and quiet hours

A [listening scene](../listening-scenes.md) can lower the volume once, when you apply it. It does not hold it there. A [quiet-hours
rule](../playback-schedules.md) can cap the volume or stop playback, but **only when something calls the evaluation regularly**. Neither
knows the outdoor zone: they act on the system that runs them. Set up that call before you rely on it, or simply mark the knob.

## Run the planner

You need Python 3.13 or newer and a checkout. Run every command from its root. Without options you get the default preset. **The presets are
made-up examples**, so replace their values with yours.

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --list-presets
```

```text
covered-driveway-pair-pass      PASS  two 8 ohm speakers under the eave above the garage door, facing the driveway (default)
backyard-70v-six-pass           PASS  six 30 W taps along a shaded backyard on a 70.7 V line
deep-yard-spill-dropoff-warn    WARN  two loud 8 ohm speakers on the house for a deep yard: warns about the front-to-back drop; the reach to the neighbors is large, but only reported and not judged
exposed-driveway-sun-warn       WARN  four 25 W taps on a 100 V line along a driveway in rain and sun: suitable, but direct sun warns
long-thin-70v-line-fail         FAIL  BROKEN example: eight 40 W taps at the end of 200 m of thin AWG 20 cable, loses too much
exposed-ip44-no-drip-loop-fail  FAIL  BROKEN example: IP44 speakers without a drip loop in full rain
```

| Exit status | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`**. Also `--help` and `--list-presets` |
| 1 | `FAIL`: do not build it like this |
| 2 | An option or value cannot be used. One line `error: ...` on standard error, and no report |

The first report below is complete. The others are marked "(shortened)": `...` stands for left-out lines, and all others are unchanged. The
last line, `exit`, comes from the `echo`.

### Car wash: covered-driveway-pair-pass

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset covered-driveway-pair-pass; echo "exit $?"
```

```text
Outdoor zone planner: covered-driveway-pair-pass
two 8 ohm speakers under the eave above the garage door, facing the driveway
Status: PASS

Coverage (free field): PASS
  Inputs: area_depth_m 5; area_width_m 6; mount_height_m 3.2; ear_height_m 1.3; speaker_sensitivity_db_1w_1m
          90; target_spl_db 74; crest_factor_db 12; ambient_noise_dba 55; neighbor_limit_dba 55; speaker_count
          2; speaker_max_watts 80
  Nearest listener                    2.147 m
  Far edge                            5.349 m
  Front-to-back drop                  7.928 dB
  Highest average level, far edge     82.466 dB
  Headroom, far edge                  8.466 dB
  Power needed per speaker            11.390 W
  [PASS] front_to_back: The level drops by 7.93 dB from the front to the back of the area.
  [PASS] target_level: One speaker reaches an average of 82.46 dB at the far edge, and 8.46 dB of headroom
                       above the target peak is left.
  [PASS] ambient_noise: The target is 19.00 dB above the ambient noise.

Distance at which the sound drops to 55 dBA (reported, NOT judged)
  At full power                       178.7 m
  With just the power for the target  67.4 m

Distributed line: SKIPPED
  Low-impedance 8 ohm run: there is no distributed line to check. The speaker cable and the load on the
  amplifier are NOT checked here; see garage_audio.cabling_advisor.

Weatherproofing: PASS
  Inputs: ip_rating IP54; exposure_tier covered_eave; min_ambient_c -10; max_ambient_c 40; uv_direct_sun no;
          has_drip_loop yes; direct_burial_wire no
  Smallest IP rating for this place   IP44
  [PASS] dust_rating: The dust digit 5 of the IP rating is enough for covered_eave, which needs 4.
  [PASS] water_rating: The water digit 4 of the IP rating is enough for covered_eave, which needs 4.
  [PASS] corrosion: No salt air is stated.
  [PASS] drip_loop: The cable has a drip loop.
  [PASS] uv_exposure: No direct sun is stated.
  [PASS] temperature: -10 to 40 C is within the usual range.
  [PASS] underground_wire: The wire is not stated to be for direct burial, which only matters underground.

Issues:
  none

Recommendations:
  - At full power the sound drops to 55 dBA only about 178.68 m away, by estimate. If a neighbour is closer,
    limit the level, aim the speakers away from the property line, and measure there.
  - For every run underground, use wire that is rated for direct burial, or a conduit with wire for wet
    locations.

Notes:
  - The presets are made-up examples. Replace their values with those of your own zone.
  - The neighbor distance is an estimate that the advisor only reports. It is NOT judged, so a PASS does not
    mean that the neighbors are fine: compare it with the distance to the property line yourself.

Safety note: Read-only: nothing was changed. This judges stated values and is no measurement. A 70 V or 100 V
             line can give a shock: switch the amplifier off and unplug it before you touch the wiring, and
             follow the local electrical code. Use a mains outlet with a ground-fault breaker outdoors, secure
             a speaker overhead with a safety cable, and check the local noise rules before you play.

Checks: structure PASS, coverage PASS, distributed_line SKIPPED, weatherproofing PASS
Result: PASS
exit 0
```

How to read it: the pair needs only 11.39 W per speaker for 74 dB at the back, so the other 8.466 dB are reserve for peaks or a louder day.
The drop of 7.928 dB is just within the 8 dB. The messages cut numbers to two decimals toward the careful side, so 7.928 becomes 7.93 there.
And the skipped line means that [cable and load](#if-you-stay-with-8-ohm) are your job.

**At full power the nearest listener gets about 90 dB** (`near_max_avg_spl_db` in the JSON report: 90.394). The text report does not show
it. Nobody should stand there for hours at that level.

### Backyard hang: backyard-70v-six-pass

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset backyard-70v-six-pass; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: backyard-70v-six-pass
...
Status: PASS

Coverage (free field): PASS
...
  Front-to-back drop                  7.878 dB
...
  Headroom, far edge                  4.613 dB
...
Distance at which the sound drops to 50 dBA (reported, NOT judged)
  At full power                       337.0 m
  With just the power for the target  198.2 m

Distributed line: PASS
...
  Sum of the taps                     180.000 W
  Amplifier utilization               75.000 %
  Smallest recommended amplifier      225.000 W
  Line impedance                      27.769 ohm
  Cable loop resistance               0.625 ohm
  Power loss in the cable             0.097 dB
  Level drop at the speakers          0.193 dB
  [PASS] amp_load: The taps add up to 180 W, 75.00 % of the 240 W amplifier.
  [PASS] cable_loss: The cable loses 0.10 dB.
  [PASS] high_pass: The high-pass at 60.00 Hz keeps bass out of the transformers.

Weatherproofing: PASS
...
  Smallest IP rating for this place   IP55
...
Issues:
  none
...
Checks: structure PASS, coverage PASS, distributed_line PASS, weatherproofing PASS
Result: PASS
exit 0
```

A clean pass: 75 % load, hardly any loss, and an IP66 speaker where IP55 would do. Yet at the target of 72 dB it reaches 50 dBA only after
198.2 m. That is a daytime plan. For the evening, `--target-spl-db 60` brings it to 49.8 m.

### Deep yard: deep-yard-spill-dropoff-warn

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset deep-yard-spill-dropoff-warn; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: deep-yard-spill-dropoff-warn
two loud 8 ohm speakers on the house for a deep yard: warns about the front-to-back drop; the reach to the
neighbors is large, but only reported and not judged
Status: WARN

Coverage (free field): WARN
...
  Front-to-back drop                  12.138 dB
  Highest average level, far edge     81.330 dB
  Headroom, far edge                  1.330 dB
  Power needed per speaker            147.240 W
  [WARN] front_to_back: The level drops by 12.14 dB from the front to the back of the area; at most 8 dB is
                        recommended. It is too loud near the speakers or too quiet at the back.
...
Distance at which the sound drops to 50 dBA (reported, NOT judged)
  At full power                       632.5 m
  With just the power for the target  542.7 m

Distributed line: SKIPPED
...
Weatherproofing: PASS
...
Issues:
  [WARN] coverage.front_to_back: The level drops by 12.14 dB from the front to the back of the area; at most 8
         dB is recommended. It is too loud near the speakers or too quiet at the back.

Recommendations:
  - Split the depth into two zones or rows of speakers, each playing at a lower level. Mounting the speakers
    higher evens the level out too: 5.71 m or more would do, if the structure allows that and the far edge
    still gets enough level.
...
Checks: structure PASS, coverage WARN, distributed_line SKIPPED, weatherproofing PASS
Result: WARN
exit 0
```

**The warning is about the drop, not about the neighbors.** The 632.5 m is the more alarming number, and it is not judged. The name of the
preset mentions the spill because you should see it. Rows of speakers help with [both](#2-move-closer-with-more-and-smaller-speakers).

### Sunny driveway: exposed-driveway-sun-warn

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset exposed-driveway-sun-warn; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: exposed-driveway-sun-warn
...
Status: WARN

Coverage (free field): PASS
...
  Front-to-back drop                  7.928 dB
...
  Headroom, far edge                  5.414 dB
...
Distance at which the sound drops to 55 dBA (reported, NOT judged)
  At full power                       141.3 m
  With just the power for the target  75.7 m

Distributed line: PASS
...
  Amplifier utilization               62.500 %
...
  Power loss in the cable             0.036 dB
...
Weatherproofing: WARN
...
  Smallest IP rating for this place   IP65
  [PASS] dust_rating: The dust digit 6 of the IP rating is enough for full_rain_sun, which needs 6.
  [PASS] water_rating: The water digit 6 of the IP rating is enough for full_rain_sun, which needs 5.
...
  [WARN] uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.
...
Issues:
  [WARN] weatherproofing.uv_exposure: Direct sun makes jackets and enclosures without a UV rating brittle.

Recommendations:
  - Use cable with a UV-rated (sunlight-resistant) jacket and an enclosure that is UV-rated, or run the cable
    in conduit.
...
Checks: structure PASS, coverage PASS, distributed_line PASS, weatherproofing WARN
Result: WARN
exit 0
```

Everything fits, and it still warns, as it always does in the sun. Check the UV ratings, and you are done. Near the sea, add
`--exposure-tier coastal_salt`, and the salt warning joins it.

### Long thin line: long-thin-70v-line-fail

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset long-thin-70v-line-fail; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: long-thin-70v-line-fail
...
Status: FAIL

Coverage (free field): PASS
...
  Front-to-back drop                  7.928 dB
...
  Headroom, far edge                  7.455 dB
...
Distance at which the sound drops to 55 dBA (reported, NOT judged)
  At full power                       252.7 m
  With just the power for the target  107.1 m

Distributed line: FAIL
...
  Sum of the taps                     320.000 W
  Amplifier utilization               64.000 %
  Smallest recommended amplifier      400.000 W
  Line impedance                      15.620 ohm
  Cable loop resistance               13.324 ohm
  Power loss in the cable             2.679 dB
  Level drop at the speakers          5.357 dB
  [PASS] amp_load: The taps add up to 320 W, 64.00 % of the 500 W amplifier.
  [FAIL] cable_loss: The cable loses 2.68 dB on AWG 20, more than the maximum of 2.5 dB.
  [PASS] high_pass: The high-pass at 60.00 Hz keeps bass out of the transformers.

Weatherproofing: PASS
...
Issues:
  [FAIL] distributed_line.cable_loss: The cable loses 2.68 dB on AWG 20, more than the maximum of 2.5 dB.

Recommendations:
  - Use a cable of AWG 14 or thicker (a smaller number). A shorter run, and a 100 V system with the same tap
    wattages, lose less too.
...
Notes:
...
  - The cable lowers the level at the speakers by 5.36 dB. The advisor does not take that off the headroom of
    7.46 dB at the far edge.
...
Checks: structure PASS, coverage PASS, distributed_line FAIL, weatherproofing PASS
Result: FAIL
exit 1
```

200 m of AWG 20 has almost as much resistance as the whole line of speakers. The speakers play 5.36 dB quieter, which eats most of the 7.46
dB of headroom, and the note says so. The larger amplifier that many would buy now does not help: the loss is a share of its power.

**Fix it.** Use thicker wire, a higher voltage, or some of both:

| Options | Loss | Level drop | Result | Exit |
|---|---|---|---|---|
| None | 2.679 dB | 5.357 dB | FAIL | 1 |
| `--wire-awg 14` | 0.836 dB | 1.671 dB | PASS | 0 |
| `--wire-awg 12` | 0.544 dB | 1.088 dB | PASS | 0 |
| `--line-voltage 100` | 1.542 dB | 3.085 dB | WARN | 0 |
| `--line-voltage 100 --wire-awg 16` | 0.677 dB | 1.353 dB | PASS | 0 |

100 V alone takes 29 % off the current. That is not enough for this wire, so it still warns. With AWG 12 at 70.7 V:

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset long-thin-70v-line-fail --wire-awg 12; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: long-thin-70v-line-fail
...
Status: PASS
Changed by options: --wire-awg
...
Distributed line: PASS
...
  Sum of the taps                     320.000 W
  Amplifier utilization               64.000 %
  Smallest recommended amplifier      400.000 W
  Line impedance                      15.620 ohm
  Cable loop resistance               2.084 ohm
  Power loss in the cable             0.544 dB
  Level drop at the speakers          1.088 dB
...
  [PASS] cable_loss: The cable loses 0.55 dB.
...
Notes:
...
  - The cable lowers the level at the speakers by 1.09 dB. The advisor does not take that off the headroom of
    7.46 dB at the far edge.
...
Checks: structure PASS, coverage PASS, distributed_line PASS, weatherproofing PASS
Result: PASS
exit 0
```

For 100 V, the amplifier needs a 100 V output, and all eight taps have to be read for 100 V. The planner takes `--tap-watts` as watts at the
stated voltage, and says so in a note.

### Wrong speaker in the rain: exposed-ip44-no-drip-loop-fail

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset exposed-ip44-no-drip-loop-fail; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: exposed-ip44-no-drip-loop-fail
...
Status: FAIL

Coverage (free field): PASS
...
Distributed line: PASS
...
Weatherproofing: FAIL
...
  Smallest IP rating for this place   IP65
  [FAIL] dust_rating: The dust digit 4 of the IP rating is below the 6 that full_rain_sun needs.
  [FAIL] water_rating: The water digit 4 of the IP rating is below the 5 that full_rain_sun needs.
...
  [FAIL] drip_loop: The cable has no drip loop, so water runs along it into the speaker or the wall.
...
Recommendations:
  - Use a speaker rated IP65 or better, or move it to a more sheltered place.
  - Let the cable hang in a loop below the terminals and below the hole in the wall, and seal the hole.
...
Checks: structure PASS, coverage PASS, distributed_line PASS, weatherproofing FAIL
Result: FAIL
exit 1
```

The sound and the line are fine, and it would still die in the first winter. `--ip-rating IP65 --drip-loop` makes it pass: that is, buy
other speakers and make the loop, not type other options.

### Different taps

Two loud speakers at the back and two quiet ones near the table:

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset backyard-70v-six-pass --tap-watts 30,30,15,15; echo "exit $?"
```

(shortened)

```text
Outdoor zone planner: backyard-70v-six-pass
...
Status: PASS
Changed by options: --tap-watts
...
Distance at which the sound drops to 50 dBA (reported, NOT judged)
  At full power                       238.3 m
  With just the power for the target  not available

Distributed line: PASS
...
  Sum of the taps                     90.000 W
  Amplifier utilization               37.500 %
...
Recommendations:
  - At full power the sound drops to 50 dBA only about 194.57 m away, by estimate. If a neighbour is closer,
    limit the level, aim the speakers away from the property line, and measure there.

Notes:
...
  - The taps differ. The coverage is judged with the smallest one, so its d_quiet_m of 194.6 m is too short:
    for the sum of the taps it is 238.3 m.
...
Checks: structure PASS, coverage PASS, distributed_line PASS, weatherproofing PASS
Result: PASS
exit 0
```

The list also sets the number of speakers. The planner judges the level with the smallest tap, and the reach with the sum. **The
recommendation still names the shorter 194.57 m**, because it comes from the advisor, which knows only the smallest tap. Use the 238.3 m.

### An option that does not fit

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset backyard-70v-six-pass --wire-awg 8; echo "exit $?"
```

```text
error: argument --wire-awg: must be a whole number from 10 to 22, not '8'
exit 2
```

Options that contradict the plan are refused too, and not ignored:

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --hpf-hz 60; echo "exit $?"
```

```text
error: --hpf-hz: there is no distributed line, because the preset covered-driveway-pair-pass is a low-impedance 8 ohm run
exit 2
```

### JSON for scripts

`--json` prints one object with the inputs, the reach, each section and the full audit. The exit status is the same.

```sh
python3 examples/outdoor-zone/plan_outdoor_zone.py --preset exposed-driveway-sun-warn --json; echo "exit $?"
```

(shortened)

```text
{
  "schema_version": 1,
  "applied": false,
  "live_sound_changed": false,
  "preset": "exposed-driveway-sun-warn",
  "about": "four 25 W taps on a 100 V line along a driveway in rain and sun: suitable, but direct sun warns",
  "system": "distributed_line",
  "status": "WARN",
  "exit_code": 0,
  "low_z": false,
  "overrides": {},
...
  "neighbor_reach": {
    "judged": false,
    "limit_dba": 55.0,
    "full_power_m": 141.253754,
    "at_target_m": 75.733656
  },
...
}
exit 0
```

`status` tells `PASS` from `WARN`; the exit status does not. An invalid option gives the same `error:` line and no JSON.

### Options

All options are optional, and names cannot be shortened. Those in the last three groups replace a value of the preset.

| Option | Value |
|---|---|
| `-h`, `--help` | Show the help |
| `--preset` | One of the six names above. Default `covered-driveway-pair-pass` |
| `--list-presets` | List the presets with their expected status. Goes only with `--json` |
| `--json` | One JSON object instead of the text |
| `--low-z` | Plan an 8 ohm run and drop the line of the preset. Add `--speaker-max-watts`, or the power stays that of the tap |
| **Coverage** | |
| `--area-depth-m`, `--area-width-m` | 1 to 100 m away from the speakers; 1 to 200 m wide |
| `--speaker-count` | 1 to 100. On a line it repeats the tap of the preset |
| `--mount-height-m`, `--ear-height-m` | 0.1 to 15 m; 0.1 to 10 m |
| `--speaker-sensitivity-db-1w-1m` | 60 to 120 dB |
| `--speaker-max-watts` | 0.1 to 5000 W. Refused on a line, where the tap decides |
| `--target-spl-db`, `--crest-factor-db` | Average level at the far edge, 40 to 120 dB; peaks above it, 0 to 30 dB |
| `--ambient-noise-dba` | Background noise, 20 to 110 dBA |
| `--neighbor-limit-dba` | Level for the reported reach, 20 to 100 dBA. Enter your local limit |
| **Distributed line** | Refused without a line |
| `--line-voltage` | 70.7 or 100 |
| `--tap-watts` | 0.1 to 1000 W: one value for every speaker, or a list with one per speaker, such as `30,30,15,15` |
| `--amp-rated-watts` | 1 to 20000 W, at the line voltage |
| `--cable-length-m`, `--wire-awg` | One way, 0.1 to 2000 m; AWG 10 to 22, a smaller number is thicker |
| `--hpf-hz` or `--no-hpf` | 1 to 1000 Hz, or none, which fails |
| **Weatherproofing** | |
| `--ip-rating` | `IP` and two digits. Write 0 for an X: IPX5 is `IP05` |
| `--exposure-tier` | `covered_eave`, `open_patio`, `full_rain_sun` or `coastal_salt` |
| `--drip-loop` or `--no-drip-loop` | Whether the cable has one |
| `--uv-direct-sun` or `--no-uv-direct-sun` | Whether the sun reaches the speaker or the cable |
| `--direct-burial-wire` or `--no-direct-burial-wire` | Whether the wire is rated for it. Only advice, never a warning |
| `--min-ambient-c`, `--max-ambient-c` | -60 to 60 °C; -60 to 80 °C. Below -20 or above 50 warns |

### Run the tests

```sh
python3 -m unittest examples/outdoor-zone/test_outdoor_zone.py
```

They check each preset, the options and their limits, the exit statuses, and that the planner opens no file and no network connection.

## Limits

**Not checked at all, by the planner or by `outdoor_zone_advisor.py`:**

- **The neighbors.** `d_quiet_m` is reported and never compared with a property line, a time of day or a local rule.
- **The 8 ohm speaker cable and the load on an 8 ohm amplifier.** Use the [cabling advisor](../cabling-advisor.md) and [amplifier
  matching](../amp-matching.md).
- **Bass and tone.** There is one level for all frequencies: no missing room gain, no response of the speaker, no hint of what a high-pass
  costs.
- **Your hearing.** Even a level above 85 dB near the speakers does not warn.
- **DSP settings.** It reads no filter, limiter or volume of Garage Audio, and changes none.
- **Mounts, safety cables, GFCI, fuses, lightning, conduit and the electrical code.**
- **UV ratings.** It can only warn about the sun.
- **Delay and echo** between the garage and the outdoor speakers.

**Simplified:**

- The reach takes all speakers as one source at one point, equally loud in all directions. It leaves out walls, fences, ground, air and
  wind, and compares dB with dBA. A house wall can add several dB. **It is an estimate, and a reading at the line beats it.**
- The level is that on the axis of a speaker. Off to the side there is less treble, and corners are further away than `d_far_m`.
- A front row and a back row are not modeled together: check each row as its own area, and the reach with all speakers.
- The cable is solid copper at 20 °C with every speaker at the far end. Copper-clad aluminum and hot cable lose more, and the loss inside
  the transformers is left out.
- The level drop of the cable is not taken off the headroom. The planner shows both; subtract it yourself.
- The slope of the high-pass is not known.

**Taken on trust:** every value you type. The tap on the real speaker, the filter in the real amplifier and the real drip loop need your
eyes.

## Before the first evening outside

- [ ] The plan with **your** values has no `FAIL`, and every `WARN` is read.
- [ ] 8 ohm: cable and load are checked separately. 70 V / 100 V: every tap is read, and the high-pass is on.
- [ ] Amplifier unplugged while wiring; GFCI outlet, covered terminals, drip loops and safety cables are done.
- [ ] First sound at the lowest volume, then slowly up. Nothing distorts, trips or gets hot.
- [ ] You measured at the property line in dBA and dBC, and marked the evening volume.

## Where next

- [Outdoor patio, driveway and 70 V guide](outdoor-patio-and-70v-guide.md): the line in depth, and the installation checklist
- [Outdoor zone advisor](../outdoor-zone-advisor.md): every formula, field and limit, and the use from Python
- [Neighbor noise and the open garage door](neighbor-noise-and-open-door.md): when the speakers stay inside
- [Zone sync, open door and garage climate](zone-sync-and-garage-climate-guide.md): the garage and the driveway together
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the ceiling for your speakers
- [Speaker cabling guide](passive-crossover-and-cabling-guide.md) and [amplifier matching](amp-matching-and-speaker-load.md): 8 ohm runs
- [Speaker mounting](speaker-mounting-and-vibration-safety.md): anchors and safety cables
- [Hearing safety advisor](../hearing-safety-advisor.md): how loud, and for how long
