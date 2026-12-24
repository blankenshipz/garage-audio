# Troubleshooting and diagnostics: a runbook for real garages

For problems that live in the garage as much as in the software: hum, slap echo, boomy corners, rattling doors, hot racks,
tweeters at risk and sound that changes with the seasons. Find your symptom, do the steps in order, and stop at the first one that
explains it. Two other pages cover the rest:

- [Sound troubleshooting](sound-troubleshooting.md): short checks for the person in front of the speakers.
- [Troubleshooting](troubleshooting.md): containers, the network, error codes and refused calls, for the operator.

> **Status.** The commands, tools and planners here are tested with synthetic data. Only stereo playback on the reference
> installation has been used on real hardware. The planners calculate from the numbers you type in: a good result is a reason to
> measure and listen, not a proof.

## Safety first

> - **Never lift the safety earth to cure hum.** No cheater plug, no 3-to-2 adapter, no cut or taped ground pin, not even for a
>   test. It can kill. Never bypass a GFCI or RCD, and never fit a larger breaker.
> - **A tweeter plays bass, or you do not know which driver is on which output? Switch the amplifiers off now.** Do not press
>   Play. Go to [tweeter protection](#bi-amp-tweeter-protection-and-crossover-sanity).
> - **Something smells, smokes, shocks or gets hot?** Switch it off at the breaker if you cannot reach the plug safely. Do not
>   switch it on again to test it.
> - **Leave the springs and cables of the garage door, and all fixed wiring, to a professional.**
> - **Amplifiers go on last and off first.** Switch them off and unplug them before you move a cable.
> - **The protection is never the thing to fix.** EQ only cuts, the limiter stays on, and playback stops after 4 hours.

## How to read this page

Every step has a label:

| Label | Meaning |
|---|---|
| **Read-only** | Plays nothing and changes no setting. It can still be work with your hands |
| **Makes sound** | Plays something, or can. Turn the amplifier down first and tell the people in the room |
| **Changes something** | Alters a cable, the room, a device or a setting. Read the step to the end first |

**Commands.** `garage-audio` is explained under [getting the command](cli.md#getting-the-command). From a checkout, without
installing anything, write `PYTHONPATH=. python3 -B -m garage_audio.cli` in its place. Every command has `--help`. The `.json`
files are yours: an example shows how to write each one, with made-up numbers. Exit status 1 often means "the plan fails", not
"the command broke".

**Tools.** *Ops MCP* names belong to the [operator MCP server](../ops-mcp.md). They are read-only unless a step says otherwise.
`playback_status`, `dsp_status` and `speaker_identify` belong to the [Garage Audio MCP server](mcp.md#garage-audio-mcp).

**Panels.** A name such as `#power` goes behind the address of your dashboard, for example `http://192.0.2.10:8098/#power`. The
planner panels calculate in the browser, apply nothing and play nothing.

**Not every advisor has every door.** On this version:

| Advisor | Command | Ops MCP | Dashboard panel |
|---|---|---|---|
| Vibration, diffuser, passive crossover | No, Python only | No | No |
| Cabling | No | Yes | No |
| Active crossover, amplifier matching, placement | No | Yes | Yes |
| Rack thermal | Yes | No | No |
| Environment, maintenance, profile diff | Yes | Yes | No |

On the Garage Audio MCP server, the rack thermal advisor is also reachable through `garage_operation`, as
`rack_thermal.evaluate_heat_load`, `rack_thermal.plan_ventilation` and `rack_thermal.audit_plan`.

Some advisor pages are older than the command or tool for them and still say that there is none. If they disagree with this table,
`--help` and `system_capabilities` decide.

## Find your symptom

| Symptom | Go to | First thing to do |
|---|---|---|
| Spotify shows the speakers, but the room is silent | [Visible, no sound](#spotify-connect-visible-no-sound) | Read **What to do** on `#listen` |
| Hum or buzz, with or without music | [Ground-loop hum](#hum-or-buzz-at-60-or-120-hz) | Listen with the music stopped |
| Every clap rings, and nobody understands speech | [Slap echo](#slap-echo-and-unintelligible-speech) | Clap once at the seat |
| One bass note booms, and the bench has no bass | [Boomy or missing bass](#one-note-bass-and-dead-spots-at-the-workbench) | Move the seat before any EQ |
| The door track, tool chest or floor above rattles | [Rattle](#rattling-door-track-tool-chest-or-upstairs-floor) | Find out if it is airborne |
| The rack is hot, or an amplifier shuts down in summer | [Hot rack](#amplifier-rack-running-hot) | Switch it off and let it cool |
| Bi-amp: harsh, thin or wrong sound from a driver | [Tweeter protection](#bi-amp-tweeter-protection-and-crossover-sanity) | **Amplifiers off** |
| It sounded right in spring and is wrong now | [Seasonal drift](#seasonal-drift-after-winter-or-summer) | Compare with the baseline |

## Spotify Connect visible, no sound

**What you observe.** You can choose the speakers in Spotify, the track seems to play, and you hear nothing.

[Visible but silent](sound-troubleshooting.md#visible-but-silent) has the short version, step by step. Do that first. This section
adds the layers behind it.

**Likely causes, in order**

1. The amplifier: power, input, mute, speaker switch or a cable.
2. Muted, or a volume at zero.
3. Playback stopped on purpose: the 4-hour limit, or a long pause.
4. Spotify was already "playing" when the receiver connected, so no new Play arrived.
5. The DAC is off, unplugged or not the one that is configured.
6. A capture or CamillaDSP process ended.

**Steps**

1. **Read-only.** Check the amplifier: power, input, mute and cables, with its volume a little above minimum.
2. **Read-only.** Open `#listen` and read the state and **What to do**, or ask for `playback_status`. Common reasons:

   | Reason | Meaning | What to do |
   |---|---|---|
   | `playback_cap_reached` | The fixed 4-hour limit. Pauses count too | Nothing is broken. Press Play |
   | `pause_expired` | Paused for more than 10 minutes | Press Play |
   | `device_missing` | The DAC is off or unplugged | Amplifier down, then go to step 5 |
   | `capture_connect_failed`, `owned_child_exited`, `dsp_unreachable` | A process of the audio path did not start or ended | [Fault codes](troubleshooting.md#playback-fault-codes) |

3. **Read-only.** On the audio host, run the two checks below. No line of `doctor` should say `[FAIL]`. `[SKIP]` means "not
   checked", not "fine".
4. **Read-only.** Ask your agent for `diagnostics_analyze`. It reads the layers in one call and names the root cause, such as
   `muted_or_zero_volume` or `dac_missing`. On the Docker stack, `private_by_design` from `dsp_get_config` or `dsp_get_levels` is
   normal and not a fault.
5. **Read-only.** Verify the USB DAC: `cat /proc/asound/cards` must list it. If not, follow
   [DAC not detected](sound-troubleshooting.md#dac-not-detected).
6. **Makes sound.** Amplifier low. Press Pause and then Play in Spotify, and watch the output peak level on `#listen`.
   - **The level moves:** the software sends a signal. The fault is after it: DAC output, cable, amplifier or speaker.
   - **No level is shown:** there is no reading, which does not prove silence. Repeat steps 2 to 4.
7. **Makes sound.** Stop the music, then play the short tones of `speaker_identify`, one speaker at a time. On Ops MCP the same
   thing is `dsp_identify_speaker`. It needs `allow_write` and `allow_measure`, and worker mode.

**Do not** start or restart a container by hand. Recovery goes through the owner unit only, and starting it can make sound: read
[rule zero](troubleshooting.md#rule-zero).

```sh
garage-audio status
garage-audio doctor --phase running
sudo "$(command -v garage-audio)" doctor      # also reads the root-only files
```

| Use | Names |
|---|---|
| Ops MCP, read-only | `diagnostics_analyze`, `get_status`, `tuning_status`, `dsp_get_config`, `dsp_get_levels`, `check_music_assistant`, `ma_list_players`, `get_recent_logs`, `plan_recovery` |
| Ops MCP, changes something | `diagnostics_remediate` applies only known-safe fixes, but it can unmute. `recover_audio_stack` can make sound |
| Dashboard | `#listen`, `#setup`, `#advanced` |

**More:** [smart diagnostics](../smart-diagnostics.md), [silent in the
room](troubleshooting.md#playing-according-to-software-silent-in-the-room), [dashboard](../dashboard.md#page-layout).

## Hum or buzz at 60 or 120 Hz

In a country with 50 Hz mains, read 50 and 100 Hz.

**What you observe.** A deep, steady hum, or a harsher buzz. Often it is there without music, and changes when you plug in one
more device.

**Likely causes, in order**

1. A ground loop: devices on different outlets, joined by an unbalanced cable such as RCA.
2. A signal cable that runs beside a mains cable, a compressor or a transformer.
3. A damaged signal cable or a loose plug.
4. A worn power supply, above all at 120 Hz.
5. Ground noise over USB: a whine that changes with the computer. Dimmers and LED drivers: a harsh buzz.

> **These are never a cure:** lifting the safety earth, a cheater plug, a cut ground pin, a bypassed GFCI or RCD. If hum went away
> because an earth was lifted, put the earth back at once. The lift switch for **pin 1** on balanced gear is different: it opens
> only the signal ground.

**Steps**

1. **Read-only.** Stop the music. Listen at each speaker, with the amplifier at its usual setting. Hum without music is
   electrical, not an EQ problem.
2. **Read-only.** Write down what is connected: balanced or unbalanced cables, how many outlets or circuits, USB, an antenna or
   cable TV line, and how far signal and mains cables run side by side.
3. **Read-only.** Run `garage-audio power ground-loop`, or fill in **Hum and ground loops** on `#power`. It ranks the causes and
   lists safe remedies. You can also enter fixes that you think about: dangerous ones are rejected. *Not flagged* does **not**
   mean safe.
4. **Changes something.** Find the path. Amplifier off, unplug its line inputs, then switch it on at minimum volume. **On a bi-amp
   system, disconnect the tweeters first.** Hum gone: it comes in over the cables. Hum still there: it is the amplifier or the
   sub. With the amplifier **off** each time, connect the cables again one by one. The one that brings the hum back is the path.
5. **Read-only.** Before you move everything to one strip, check that the circuit carries it: `garage-audio power budget`.
6. **Changes something.** Everything off, then one cure at a time:
   - all audio gear on one grounded power strip on one circuit;
   - balanced XLR or TRS from a balanced output to a balanced input. An XLR adapter on an RCA output stays unbalanced;
   - an audio isolation transformer in the **signal** line, if one end is unbalanced;
   - a USB isolator or an optical link;
   - signal cables at least 30 cm (1 ft) from mains cables, crossing at 90 degrees.
7. **Makes sound.** Amplifier at minimum, then listen again. If hum stays with nothing connected to the amplifier, have it
   repaired. Do not open it: its supply stays dangerous after unplugging.

```sh
cat > hum.json <<'JSON'
{"interconnect": "unbalanced_rca_ts", "observed_hz": 60, "ac_circuits": 2,
 "proposed_fixes": ["Put an audio isolation transformer into the signal line"]}
JSON
garage-audio power ground-loop --input hum.json

cat > loads.json <<'JSON'
{"circuit": "us_15a_120v",
 "loads": [{"preset": "class_d_stereo_amp"}, {"preset": "powered_sub_12in", "quantity": 2}, {"preset": "usb_dac_interface"}]}
JSON
garage-audio power budget --input loads.json
```

| Use | Names |
|---|---|
| Ops MCP, read-only | `ground_loop_diagnose`, `power_circuit_budget`, `power_plan_audit`, `cabling_interconnect_run`, `cabling_audit` |
| Dashboard | `#power` |
| No command | Cabling. Use the Ops MCP tools or [Python](../cabling-advisor.md#examples) |

`cabling_interconnect_run` rates the hum risk of one cable from its length, type and neighbours. An unbalanced run of more than 5
m next to a mains branch counts as `high`.

**More:** [power and grounding advisor](../power-grounding-advisor.md), [cabling advisor](../cabling-advisor.md), [line cables in
a noisy workshop](hardware-wiring-and-safety.md#line-cables-in-a-noisy-workshop), [Hum](sound-troubleshooting.md#hum).

## Slap echo and unintelligible speech

**What you observe.** A clap answers with a metallic zing. Voices blur, and turning up makes it worse.

**Likely causes, in order**

1. Bare parallel surfaces: concrete floor and ceiling, side walls, the closed door.
2. Too little absorption anywhere, so the whole room rings.
3. Speakers that aim at walls, so the bench hears more room than speaker.

EQ changes how loud a sound is, not how long the room keeps it. **No EQ removes an echo**, and a treble boost makes it harsher.

**Steps**

1. **Read-only.** Clap once at the seat and once at the bench. Repeat with the garage door open and with the car inside. A big
   change shows which surface matters.
2. **Read-only.** Get a first estimate from the size of the room with `garage-audio decay analyze`. For a bare concrete garage of
   6 x 6 x 2.6 m it calculates several seconds, against a target of 0.30 to 0.70 s. It is a rough guide: only a measured impulse
   response shows an actual echo.
3. **Read-only.** Ask what to change with `garage-audio decay treatment`. The order is usually corner traps, panels at the first
   reflection points, a ceiling cloud, then scattering.
4. **Read-only.** Compare the RT60 before and after with `garage-audio treatment plan`, or on `#treatment`. State for every panel
   whether it blocks an exit, a vent or an electrical panel, and whether it is near heat.
5. **Read-only.** Want the room to stay lively? A diffuser spreads an echo instead of removing it, but hardly shortens the RT60.
   The [diffuser advisor](../diffuser-advisor.md) gives a cut list. It needs distance: about 1.3 m for a design frequency of 800
   Hz. If you sit closer, absorb instead.
6. **Changes something.** Mount the panels. Use only material with a fire certificate, never packing foam or egg cartons. Keep
   exits, vents, heaters, the electrical panel and the path of the door free. Fix everything overhead into the structure, with a
   safety cable for a diffuser.
7. **Makes sound.** Measure again at the same position, and use `garage-audio decay compare`.

```sh
garage-audio decay analyze --length 6 --width 6 --height 2.6 --surface concrete
garage-audio decay treatment --length 6 --width 6 --height 2.6 --surface concrete
garage-audio treatment porous --preset mineral_wool_45kg --thickness-mm 100 --air-gap-mm 50

cat > panels.json <<'JSON'
{"room_dimensions_m": [6, 6, 2.6], "surface_preset": "garage_concrete", "target_rt60_s": 0.6,
 "panels": [{"name": "Side walls", "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 50,
             "width_m": 0.6, "height_m": 1.2, "count": 24, "blocks_egress": false, "blocks_ventilation": false,
             "blocks_electrical": false, "near_heat_source": false}]}
JSON
garage-audio treatment plan --plan-json panels.json

garage-audio decay compare --before before.json --after after.json    # two measurements of your own
```

A diffuser, from Python only on this version (there is no command, Ops MCP tool or panel). Run it from the root of the checkout:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.diffuser_advisor import design_qrd_diffuser
report = design_qrd_diffuser({'order_n': 7, 'design_frequency_hz': 800, 'well_width_m': 0.05})
print(report['verdict'], report['min_listening_distance_m'], report['estimated_weight_kg'], report['applied'])
PY
```

| Use | Names |
|---|---|
| Ops MCP, read-only | `room_decay_analyze`, `room_decay_treatment`, `room_decay_compare`, `treatment_porous`, `treatment_plan`, `treatment_audit`, `imaging_mirror_points`, `coverage_evaluate` |
| Dashboard | `#treatment`, `#decay-multisub`, `#imaging` |

**More:** [room decay](../room-decay.md), [treatment planner](../treatment-planner.md#safety), [diffuser
advisor](../diffuser-advisor.md#safety-rules), [coverage advisor](../coverage-advisor.md) for the aim of the speakers.

## One-note bass and dead spots at the workbench

**What you observe.** One bass note booms in a corner, while the same note is gone at the bench. Walking two steps changes
everything.

**Likely causes, in order**

1. Room modes. In a square garage the modes of length and width fall together and add up: 28.6 Hz and its multiples for 6 x 6 m.
2. A sub in a corner, which excites every mode.
3. The seat or the bench in a null: a mode, or a wall behind the speaker.
4. Two subs that work against each other: polarity or delay.
5. Not a mode at all: something [rattles](#rattling-door-track-tool-chest-or-upstairs-floor).

**Move first, then align, then cut. Never boost a null:** the boost feeds the cancellation as well, and only costs headroom.

**Steps**

1. **Read-only.** Calculate the modes with `garage-audio room-modes analyze`, and the nulls of the walls with `room-modes sbir`.
2. **Read-only.** Look for better positions on `#placement`, or ask your agent for `placement_optimize` and `placement_evaluate`.
   There is no command for placement.
3. **Changes something.** Playback stopped. Move the seat, the sub or the speakers. Half a metre can matter more than any filter.
4. **Makes sound.** Measure at the seat **and** at the bench: [measure, improve, verify](measure-improve-verify.md). Save the
   response as `sweep.json`, with `freqs_hz` and `db`.
5. **Read-only.** Let `garage-audio room-modes classify` say what each peak and dip probably is.
6. **Read-only.** Two to four subs: `garage-audio multisub optimize` works out delay, polarity and trim. The presets calculate a
   room; for a real plan it needs a measurement of every sub at every seat. **Give the port tuning of a ported sub**, or the plan
   contains no subsonic high-pass for it.
7. **Read-only.** Plan cuts for the peaks that are left with `garage-audio target synthesize`. `--max-bands 6 --max-freq 300`
   keeps a bass plan within what the DSP worker accepts. The plan writes and applies nothing.
8. **Changes something.** Apply a plan only after you have read it. Then measure both places again: a cut that helps the seat can
   leave the bench thin.

```sh
garage-audio room-modes analyze --length 6 --width 6 --height 2.6 --front-wall 0.8 --listener 3.6
garage-audio room-modes sbir --front-wall 0.8 --side-wall 1.2
garage-audio multisub simulate --preset garage_dual_corners --room 6x6x2.6
garage-audio multisub optimize --preset garage_dual_corners --room 6x6x2.6 --ported-tuning-hz 30

# with a measurement of your own
garage-audio room-modes classify --measurement sweep.json --length 6 --width 6 --height 2.6
garage-audio target list
garage-audio target synthesize --measurement sweep.json --target harman-garage --max-bands 6 --max-freq 300
```

| Use | Names |
|---|---|
| Ops MCP, read-only | `room_modes_analyze`, `room_sbir_analyze`, `room_response_classify`, `placement_evaluate`, `placement_optimize`, `placement_audit`, `multisub_optimize`, `multisub_simulate`, `multisub_audit`, `target_curves_list`, `target_peq_synthesize` |
| Dashboard | `#placement`, `#decay-multisub`, `#room-crossover`, `#tuning-audit` |

**More:** [room modes](../room-acoustics.md), [placement advisor](../placement-advisor.md), [multi-subwoofer
optimizer](../multisub-optimizer.md), [target curves](../target-curves.md), [the 2.2 recipe](../recipes/dual-sub-2.2.md).

## Rattling door track, tool chest or upstairs floor

**What you observe.** A buzz or clatter on certain bass notes, from the door, a drawer, a lamp or the room above.

**Likely causes, in order**

1. **Airborne:** the sound itself shakes a light, loose panel. On a concrete slab, this is nearly always the way.
2. **Through the structure:** the cabinet shakes a wooden or suspended floor, and that shakes what stands or hangs on it.
3. Mounts that are too stiff or wrong for the weight. **Below 1.41 times their natural frequency, mounts amplify.**

> **Stay away from the springs and cables of the garage door.** They are under high tension and can kill. Tighten track and hinge
> bolts, fit rollers and weatherstrip only where no spring or cable is attached. Leave the rest to a professional. Switch the
> power off before you touch a lamp.

**Steps**

1. **Makes sound.** Play a slow, quiet bass sweep, at the lowest level that still rattles. Let a second person find the part with
   the ear and a light touch. **Keep hands away from the door while it can move.** Protect your ears.
2. **Makes sound.** Do the blanket test. Sound off, lift the sub onto a thick folded blanket or foam, and play the same quiet
   sweep.
   - **The rattle stays the same:** it is airborne. No mount helps.
   - **The rattle is clearly weaker:** it came through the floor. Mounts can help.
3. **Read-only.** Ask the vibration advisor which path is likely for each part, and what helps.
4. **Changes something.** Airborne: stop the part itself. Nylon rollers and a firmly closed door, felt in the drawers, seated
   lamps, screws in loose drywall. Move the sub away from the door, or play lower.
5. **Read-only.** Through the floor: calculate the mounts before you buy them. Aim for a natural frequency at a third to a half of
   the lowest note you play.
6. **Changes something.** Fit the mounts with enough people. Stay within their load rating, use a wide plinth, and secure a tall
   cabinet against tipping and creeping.
7. **Makes sound.** Repeat step 1 at the same level. Then check the bass at the seat again, because the sub has moved.

The advisor is used from Python only on this version: there is no command, Ops MCP tool or panel for it. Run it from the root of
the checkout:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.vibration_advisor import design_isolation_mount, evaluate_structure_rattle

rattle = evaluate_structure_rattle({
    'floor_structure': 'concrete_slab_on_grade', 'sub_peak_spl_db': 105, 'near_garage_door': True,
    'rattle_sources': ['garage_door_track', 'tool_chest']})
print(rattle['verdict'], 'isolation benefit:', rattle['isolation_benefit'])
for source in rattle['sources']:
    print(source['source'], source['dominant_path'], source['mitigations'])

mounts = design_isolation_mount({
    'enclosure_mass_kg': 40, 'num_mounts': 4, 'mount_type': 'sorbothane', 'static_deflection_mm': 5,
    'unloaded_height_mm': 40, 'enclosure_height_mm': 500, 'base_width_mm': 450, 'min_operating_hz': 25})
print(mounts['verdict'], mounts['natural_frequency_hz'], mounts['isolation_start_hz'])
PY
```

Give the floor that the sub **stands on**: `concrete_slab_on_grade`, `suspended_concrete`, `wood_frame_shop_floor`, or
`wood_joist_above_garage` for a sub upstairs that shakes the garage below. If the sub stands on the slab and the floor **above**
the garage rattles, the bass reaches it mostly through the air. Mounts then help little.

**More:** [vibration advisor](../vibration-advisor.md#safety-rules), [mitigations](../vibration-advisor.md#mitigations), and
[one-note bass](#one-note-bass-and-dead-spots-at-the-workbench) if one frequency triggers it all: cutting that peak also calms the
rattle.

## Amplifier rack running hot

**What you observe.** The cabinet is hot to the touch, a fan screams, or an amplifier goes silent on a summer afternoon and comes
back later.

**Likely causes, in order**

1. A closed cabinet, or one with vents that are too small.
2. A dust filter or heatsink full of sawdust.
3. A garage that is as warm as the target inside the cabinet. Then no fan helps.
4. An amplifier that works too hard: a load below its minimum, or a level that is too high.

> **Never defeat a thermal protection, and never cover a vent.** An amplifier that shuts down needs air, not a reset. 50 °C (122
> °F) inside is the hard ceiling of the planner, and 45 °C (113 °F) its default target. The data sheet wins if it is stricter.

**Steps**

1. **Changes something.** Stop the music, switch the amplifier off and let it cool with the door of the cabinet open.
2. **Read-only.** Put a thermometer into the closed cabinet, and another one next to it. Write down both on a hot day.
3. **Read-only.** Work out the heat with `garage-audio rack-thermal heat-load`. **For a class AB amplifier, set `efficiency` to
   0.27 or less:** the default of 0.55 is optimistic for music.
4. **Read-only.** Plan the airflow with `garage-audio rack-thermal ventilation`: vents, fans, and what the dust filter costs.
5. **Read-only.** Check the climate of the garage itself with `garage-audio environment evaluate`. It tells you how far to turn
   down in the heat, and says no if condensation is possible.
6. **Read-only.** If it shuts down with a cool cabinet, check the load on `#amp-match`. Two 4 ohm speakers in parallel are too
   much for an amplifier that needs 4 ohm.
7. **Changes something.** Rack off and unplugged: clear the vents from outside, clean the filter, add an intake low and an exhaust
   high. Keep metal chips out. Leave a mains-powered fan to an electrician.
8. **Makes sound.** Play as usual for some hours, and read the thermometer again.

```sh
cat > rack.json <<'JSON'
{"devices": [{"kind": "amp_class_ab", "name": "Main amplifier", "rated_output_w": 400, "efficiency": 0.27}],
 "ambient_c": 38, "cabinet_width_mm": 600, "cabinet_height_mm": 900, "cabinet_depth_mm": 450}
JSON
garage-audio rack-thermal heat-load --input rack.json      # this closed cabinet fails: exit status 1

cat > fan.json <<'JSON'
{"devices": [{"kind": "amp_class_ab", "name": "Main amplifier", "rated_output_w": 400, "efficiency": 0.27}],
 "ambient_c": 38, "cabinet_width_mm": 600, "cabinet_height_mm": 900, "cabinet_depth_mm": 450,
 "intake_exhaust_layout": "active_exhaust", "dust_filter_class": "coarse_mesh", "fan_cfm": 80}
JSON
garage-audio rack-thermal ventilation --input fan.json     # the same one with a fan passes

cat > climate.json <<'JSON'
{"ambient_temp_c": 38, "relative_humidity_pct": 40, "amp_max_ambient_c": 45, "amp_topology": "class_ab",
 "ventilation_clearance_cm": 15, "dust_class": "woodshop"}
JSON
garage-audio environment evaluate --input climate.json
```

| Use | Names |
|---|---|
| Ops MCP, read-only | `environment_endurance_assess`, `environment_plan_audit`, `amp_match_evaluate`, `amp_match_audit`, `maintenance_schedule` |
| Not on Ops MCP | Rack thermal. Use the command |
| Dashboard | `#amp-match`. There is no panel for heat |

**More:** [rack thermal advisor](../rack-thermal-advisor.md), [environment advisor](../environment-advisor.md),
[amplifier matching](../amp-matching.md).

## Bi-amp: tweeter protection and crossover sanity

> **A tweeter plays bass, or you are not sure? Switch the amplifiers off now.** Not the music, not the volume: the amplifiers.
> Bass can destroy a tweeter in a moment, also at a low volume. Then find the cause with the tweeters **disconnected**.

**What you observe.** A tweeter that sounds full or rough, a woofer that is dull or silent, a hollow voice, or a new bi-amp system
that you are about to switch on for the first time.

**Likely causes, in order**

1. Tweeter and woofer cables are swapped, at the DAC, the amplifier or the speaker.
2. The device policy has another layout, so the tweeter outputs have no high-pass.
3. The crossover is below what the maker of the tweeter allows. The built-in floor of 800 Hz is **too low for many tweeters**.
4. The metal links between the speaker terminals are still in place.
5. One driver has plus and minus swapped, or a level or delay is off: a hole at the crossover.

**Steps**

1. **Changes something.** Amplifiers off and unplugged. Disconnect both tweeters.
2. **Read-only.** Compare every cable with [the wiring of the recipe](../recipes/bi-amp.md#wiring). **Check the numbers, not the
   order in a tool:** the recipe has the tweeters on outputs 1 and 2, while `garage-audio gain-staging matrix` puts the *woofers*
   there unless you pass `--map-json`, as below. Some tools count outputs from 0.
3. **Read-only.** Read `dsp_status`: layout `bi-amp`, your four outputs, and a tweeter high-pass at or above the maker's minimum.
4. **Read-only.** Check the hardware on `#bom`, or with `garage-audio bom chain`: loads, power, and the capacitor in series with
   each tweeter. The capacitor is a second line of defence. It does **not** replace the high-pass.
5. **Read-only.** Work out a limiter for each driver with `garage-audio limiter design`, and check the plan with `limiter audit`.
6. **Read-only.** Do you use a CamillaDSP configuration of your own? Then nothing enforces the high-pass for you. Run
   `garage-audio lint-dsp check` and **name the tweeter outputs**. Without `--tweeter-channel` it cannot know them. Do not connect
   a tweeter to a configuration that fails.
7. **Read-only.** Check polarity and delay at the crossover with `garage-audio phase summation` or on `#phase`. LR2 with normal
   polarity cancels there.
8. **Makes sound.** [Identify each output](../recipes/bi-amp.md#identify-each-output), with a cheap speaker in place of each
   tweeter. Wrong driver? Amplifiers off, correct the cable, start again. **Do not press Play before all four are right.**
9. **Makes sound.** Amplifiers off, connect the tweeters with their capacitors, amplifiers on last, and start very quietly.

```sh
garage-audio limiter design --driver-preset compression_tweeter_1in --amp-power 100 --amp-gain-db 32 --tweeter-hpf-hz 2500
garage-audio gain-staging matrix --topology biamp_2way --dac-channels 4 --index-base 1 \
  --map-json '{"tweeter_left": 1, "tweeter_right": 2, "woofer_left": 3, "woofer_right": 4}'

echo '{"pair": "biamp", "crossover_topology": "LR4", "crossover_hz": 2500, "tweeter_hpf_hz": 2500}' > phase.json
garage-audio phase summation --input phase.json

# with files of your own; outputs are counted from 0 here
garage-audio bom chain --input chain.json
garage-audio lint-dsp check camilladsp.json --speaker-mode biamp \
  --tweeter-channel 0 --tweeter-channel 1 --tweeter-hpf-floor 2500
```

[The BOM advisor](../bom-advisor.md#4-channel-bi-amp-garage-build) has a `chain.json`. [The wiring
guide](hardware-wiring-and-safety.md#2-lint-the-configuration) shows how to make a configuration file for the linter.

The series capacitor, from Python only on this version:

```sh
PYTHONPATH=. python3 -B - <<'PY'
from garage_audio.passive_crossover_advisor import size_tweeter_protection_cap
report = size_tweeter_protection_cap({'dsp_crossover_hz': 2500, 'tweeter_impedance_ohm': 8, 'amp_rated_w': 100,
                                      'cap_type': 'polypropylene_film'})
print(report['verdict'], report['standard_cap_uf'], 'uF', report['recommended_cap_voltage_v'], 'V')
PY
```

By default, this advisor puts the corner of the capacitor one octave below the crossover. The [bi-amp
recipe](../recipes/bi-amp.md#protect-the-tweeters-first) aims two octaves below, which gives a larger capacitor: it changes the
sound less and protects less. Follow the maker of the tweeter if you can.

| Use | Names |
|---|---|
| Ops MCP, read-only | `crossover_plan_generate`, `crossover_plan_audit`, `limiter_design`, `limiter_simulate`, `limiter_audit`, `amp_match_evaluate`, `amp_match_cable_loss`, `amp_match_audit`, `gain_staging_analyze`, `dac_channel_matrix`, `gain_staging_audit`, `phase_crossover_align`, `phase_plan_audit`, `dsp_lint_check`, `bom_check_compatibility` |
| Dashboard | `#limiter`, `#amp-match`, `#room-crossover`, `#phase`, `#sync-gain`, `#bom` |
| No command | Active crossover, passive crossover and amplifier matching |

**More:** [the bi-amp recipe](../recipes/bi-amp.md), [hardware wiring and
safety](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters), [crossover advisor](../crossover-advisor.md), [passive
crossover advisor](../passive-crossover-advisor.md#safety-rules), [limiter advisor](../limiter-advisor.md), [DSP
linter](../dsp-linter.md).

## Seasonal drift after winter or summer

**What you observe.** The bass booms at another note than in spring, the treble is duller or brighter, or one side is quieter.

**Likely causes, in order**

1. The air. Sound is faster when it is warm, so room modes and port tuning move: about 1.8 % for each 10 °C. A narrow EQ cut then
   misses its peak.
2. Cold, stiff surrounds on the drivers, or an amplifier that is held back by heat.
3. Corroded terminals and loose cables after a damp season.
4. Something changed: a gain knob, furniture, a car, the microphone position.
5. A driver or amplifier that fails.

> **Condensation is a lockout.** If the equipment is at or below the dew point, leave it off and unplugged until it is warm and
> dry, inside and outside. **Do not make up for drift with EQ or gain**, and do not take the drifted values as a new baseline.

**Steps**

1. **Read-only.** May it be switched on at all? Run `garage-audio environment evaluate` with the temperature of the coldest
   surface as `equipment_surface_temp_c`.
2. **Read-only.** Calculate what the air alone does: `garage-audio environment seasons`.
3. **Makes sound.** Repeat the baseline measurement: same microphone position, same level, same profile.
4. **Read-only.** Compare with `garage-audio maintenance drift`. Your numbers go under `baseline` and `current`. If the drift is
   only a shift of the modes, the season explains it. If level, distortion or balance moved too, look for a fault.
5. **Read-only.** See what is due with `garage-audio maintenance schedule`. A task without a record counts as due.
6. **Changes something.** Everything off and unplugged for some minutes, then follow the inspection list: terminals, surrounds,
   vents. Do not open an amplifier.
7. **Read-only.** Do you want one profile per season, each from its own measurement? Compare the two with `garage-audio
   profile-diff diff` and get the order of the steps with `profile-diff plan`. A plan that loses a protection is blocked. **State
   every protection in both profiles:** one that is left out counts as lost.
8. **Changes something.** Save a way back before you switch, then follow the plan by hand. No planner carries it out.

```sh
cat > seasons.json <<'JSON'
{"winter": {"ambient_temp_c": 5, "relative_humidity_pct": 60}, "summer": {"ambient_temp_c": 35, "relative_humidity_pct": 50},
 "room_modes_hz": [28.6, 57.2], "port_tuning_hz": 30}
JSON
garage-audio environment seasons --input seasons.json

cat > drift.json <<'JSON'
{"baseline": {"spl_db": 80, "thd_pct": 0.5, "channel_balance_db": 0.2}, "current": {"spl_db": 78.2, "thd_pct": 0.6, "channel_balance_db": 1.4}}
JSON
garage-audio maintenance drift --input drift.json

echo '{"days_since_gfci_test": 20, "days_since_config_backup": 40, "environment_class": "unconditioned_dusty_humid"}' > tasks.json
garage-audio maintenance schedule --input tasks.json

cat > profiles.json <<'JSON'
{"before": {"topology": "biamp", "limiter_ceiling_dbfs": -3, "tweeter_highpass_hz": 2500, "tweeter_highpass_slope_db_per_oct": 24,
            "playback_cap_minutes": 240, "measurement_ceiling_dbfs": -12, "peq_bands": [{"freq_hz": 48, "gain_db": -4, "q": 5}]},
 "after": {"topology": "biamp", "limiter_ceiling_dbfs": -3, "tweeter_highpass_hz": 2500, "tweeter_highpass_slope_db_per_oct": 24,
           "playback_cap_minutes": 240, "measurement_ceiling_dbfs": -12, "peq_bands": [{"freq_hz": 49, "gain_db": -5, "q": 5}]}}
JSON
garage-audio profile-diff diff --input profiles.json
garage-audio profile-diff plan --input profiles.json
```

| Use | Names |
|---|---|
| Ops MCP, read-only | `environment_drift_analyze`, `environment_endurance_assess`, `environment_plan_audit`, `maintenance_drift`, `maintenance_schedule`, `maintenance_audit`, `profile_diff_compare`, `profile_diff_migration_plan`, `profile_diff_audit`, `acoustic_history_list`, `acoustic_history_compare`, `acoustic_history_drift` |
| Ops MCP, stores a record | `acoustic_history_record` needs `allow_write`. It plays nothing and does not change the sound |
| Dashboard | `#acoustic-history` compares stored measurements. There is no panel for climate, maintenance or profile comparison |

**More:** [environment advisor](../environment-advisor.md), [maintenance advisor](../maintenance-advisor.md#safety-rules),
[profile diff advisor](../profile-diff-advisor.md), [acoustic history](../acoustic-history.md),
[backup and restore](../operations/backup-restore.md).

## Still stuck

1. **Read-only.** Collect the state of the host. None of these commands plays sound or changes a setting:

   ```sh
   garage-audio status
   garage-audio doctor
   garage-audio support-bundle
   ```

2. `support-bundle` writes one new file with redacted diagnostics and sends it nowhere. **Read it before you attach it to an
   issue.** It does not recognize every name, such as those of rooms or people. [What it masks](cli.md#support-bundle).
3. Open an issue as described under [Take part](open-source-adoption.md#take-part). Say which symptom you have, which step
   failed, and what you saw instead. Leave out addresses, serial numbers and tokens.
4. Security problems go through [SECURITY.md](../../SECURITY.md), not into an issue.

## Related guides

- [Agent prompt library](agent-prompt-library.md): prompts to copy that walk an AI agent through these checks
- [Sound troubleshooting](sound-troubleshooting.md) and [operator troubleshooting](troubleshooting.md)
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md)
- [Measure, improve, verify](measure-improve-verify.md)
- [Quickstart](quickstart.md), [the `garage-audio` command](cli.md) and [the dashboard](../dashboard.md)
- [Connect an AI agent](agent-integration.md), [all MCP tools](mcp.md) and the [ops MCP server](../ops-mcp.md)
