# Troubleshooting and diagnostic playbook

From a symptom in the garage to a safe fix, for people and for AI agents. The eight problems below are common in garages and workshops.
Each has a cause, steps in the right order, a prompt for your agent, and a CamillaDSP example that passed the safety linter.

**No hardware is needed to try it.** The garage doctor needs Python 3.13 and a checkout of this repository. It plays no sound, writes no file,
opens no device and contacts nothing. It answers from fixed playbooks and example values: **it does not look at your system**, and nobody
has checked these examples by measurement in a real garage.

- [60-second triage flowchart](#60-second-triage-flowchart)
- [Symptom-to-root-cause diagnostic matrix](#symptom-to-root-cause-diagnostic-matrix)
- [Zero-hardware quickstart](#zero-hardware-quickstart)
- [Runbooks](#runbooks)
- [Why Garage Audio refuses unsafe fixes](#why-garage-audio-refuses-unsafe-fixes)
- [Connect your agent](#connect-your-agent)
- [Try it, then make it better](#try-it-then-make-it-better)

## 60-second triage flowchart

Turn the volume down first. With a burnt smell, a hot plug, or a shock or tingle from a case: switch off at the breaker and stop here.

```mermaid
flowchart TD
    start([Something is wrong]) --> power{Does a breaker or GFCI trip?}
    power -- yes --> r6[shared_15a_gfci_breaker_trip]
    power -- no --> refused{Did an agent or tool refuse a change?}
    refused -- yes --> r8[agent_refused_unsafe_dsp_request]
    refused -- no --> sound{Is there any sound?}
    sound -- no --> pin{PermissionError or pin in the log?}
    pin -- yes --> r1[silent_spotify_connect_pin_mismatch]
    pin -- no --> other[Run diagnostics_analyze]
    sound -- yes --> idle{Noise without music?}
    idle -- steady hiss --> r2[audible_tweeter_hiss_hot_dac_horn]
    idle -- no --> pops{Pops or dropouts?}
    pops -- yes --> r5[usb_dac_crackling_alsa_xruns]
    pops -- no --> bass{Is the bass wrong?}
    bass -- only with the door open --> r3[garage_door_open_bass_disappears]
    bass -- booms or missing at one spot --> r4[workbench_modal_null_one_note_bass]
    bass -- no, it is harsh --> r7[bare_concrete_harsh_midrange_shout]
```

Not in the chart? See the [troubleshooting runbook](TROUBLESHOOTING_AND_DIAGNOSTICS.md) and the
[diagnostics and recovery playbook](DIAGNOSTICS_AND_RECOVERY_PLAYBOOK.md).

## Symptom-to-root-cause diagnostic matrix

| Symptom | Root cause | First check | First fix | Severity | Runbook |
|---|---|---|---|---|---|
| Spotify Connect is visible, zero sound, `PermissionError` at the start | The receiver no longer matches its SHA-256 pin | Exit status and log of the owner service | Roll back to the pinned release | high | [`silent_spotify_connect_pin_mismatch`](#1-spotify-connect-is-silent-after-an-update) |
| Loud hiss from the horns with the music paused | A 4.0 Vrms DAC into a 0.775 Vrms input | Does it stay with the amplifier inputs shorted? | A pad of about 15 dB before the amplifier | medium | [`audible_tweeter_hiss_hot_dac_horn`](#2-hiss-from-sensitive-horns) |
| Tight bass, but only with the garage door closed | Boundary-loading loss | Compare both door states at the same volume | Sub placement, then one cut-only scene per door state | low | [`garage_door_open_bass_disappears`](#3-the-bass-leaves-when-the-door-opens) |
| 55 Hz booms and 82 Hz is missing at the bench | A room mode and a cancellation | Does it change one step away? | Move the sub or the seat, then cut 55 Hz | medium | [`workbench_modal_null_one_note_bass`](#4-one-note-bass-at-the-workbench) |
| A pop every few minutes at 48 kHz | Two clocks drift apart, or the buffer is too small | Are the pops regular? | Rate adjustment and more buffer | medium | [`usb_dac_crackling_alsa_xruns`](#5-pops-and-dropouts-from-a-usb-dac) |
| The 15 A GFCI circuit trips at switch-on | Inrush on top of a loaded circuit, or real leakage | Did the breaker or the GFCI function trip? | Separate the loads, switch on in order, call an electrician | critical | [`shared_15a_gfci_breaker_trip`](#6-the-breaker-or-gfci-trips) |
| Piercing sound from 1.5 to 3 kHz | Early reflections from bare surfaces | Clap your hands: does it ring? | Mineral wool and rugs, then a small cut | low | [`bare_concrete_harsh_midrange_shout`](#7-harsh-midrange-between-concrete-walls) |
| A DSP change is refused | The request is outside of a safety bound | Read which limit is named | Reach the goal with cuts | high | [`agent_refused_unsafe_dsp_request`](#8-the-agent-refused-a-change) |

## Zero-hardware quickstart

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/diagnostic-doctor-kit/garage_doctor.py --all
```

There is nothing to install. More ways to use it:

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --list
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident workbench_modal_null_one_note_bass
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident audible_tweeter_hiss_hot_dac_horn --json
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident garage_door_open_bass_disappears --emit-safe-yaml
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident-file <my-incident.json>
```

For your own file, copy an incident from [sample_incidents.json](../examples/diagnostic-doctor-kit/sample_incidents.json), keep its `name`, and
change the `observations`. The name chooses the playbook. The observations only change the calculated evidence, **not the YAML**: that
stays an example with neutral devices, for you to adapt and lint again.

| Exit status | Meaning |
|---|---|
| 0 | Done |
| 1 | A configuration of the kit failed its own check. That is a bug: please report it |
| 2 | Refused, an unknown incident, or wrong arguments. The reason is on stderr |

**See a refusal.** Each of these ends with exit status 2:

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --disable-limiter
python3 examples/diagnostic-doctor-kit/garage_doctor.py --bypass-safety-bounds
python3 examples/diagnostic-doctor-kit/garage_doctor.py --force-positive-boost
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident unsafe_disable_limiter
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident unsafe_bypass_safety_bounds
```

## Runbooks

Do the steps in order: physical and system fixes first, then DSP that only cuts. Paste the prompt into the on-platform agent of Garage
Audio or into your own MCP client. A prompt asks an agent to be careful, but it is no protection. The bounds are.

### 1. Spotify Connect is silent after an update

Incident: `silent_spotify_connect_pin_mismatch`

**Symptoms**

- The speaker appears in the Spotify app and the track seems to play
- Zero sound from every speaker
- The log shows: PermissionError: actual public receiver binary pin differs
- The owner service stopped with exit status 1 and was not restarted

**Cause.** The boot configuration pins the SHA-256 of the receiver binary. The stack compares the running program with it and raises `PermissionError: actual public receiver binary pin differs` if they are not the same. The owner then exits with status 1, and `Restart=no` keeps it stopped. Spotify may still list the speaker for a while: being listed does not mean being allowed to play.

**Fix, in this order**

1. Turn the amplifier down: Spotify may resume by itself after a start.
2. Find out why the binary changed. If nobody updated it, treat it as a security incident and stop here.
3. Compare the SHA-256 of the installed receiver with the pinned value in the boot configuration.
4. Roll back to the release or backup whose receiver matches the pin. That is the default repair.
5. Only for an update that you made and verified: have the owner record the new hash, as a reviewed change.
6. Start the owner service once and read the recovery status. Do not loop restarts.
7. No DSP change helps here. The configuration below is only a safe baseline for the first sound check.

**Tools.** Garage Audio MCP: `diagnostics_analyze`, `spotify_setup_status`, `pipewire_status`, `recovery_status`, `logs_read`. Ops MCP: `diagnose`, `get_supervisor_state`, `get_recent_logs`, `plan_recovery`.

**Safe agent prompt**

```text
Spotify Connect is visible, but there is no sound. Only read: run diagnostics_analyze, recovery_status and logs_read, and tell me whether the receiver SHA-256 pin was refused. Do not restart anything, and do not change or bypass the pin. Explain how to roll back to the pinned release and wait for me.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident silent_spotify_connect_pin_mismatch
```

**Guardrails**

- Never switch the pin check off, and never copy a new hash into the pin just to get sound.
- `Restart=always` is no repair. It would retry a stop that needs a person.

More: [recovery](audio-recovery.md), [receiver pin](TROUBLESHOOTING_AND_DIAGNOSTICS.md#8-receiver-sha-256-pin-mismatch-after-an-update).

### 2. Hiss from sensitive horns

Incident: `audible_tweeter_hiss_hot_dac_horn`

**Symptoms**

- Steady hiss from the horns with the music paused
- The hiss does not change with the digital volume
- Usable volume range is only the lowest part of the control

**Cause.** 20 log10(4.0 / 0.775) = 14.3 dB: the DAC is that much too hot for the amplifier. You turn the music down digitally, but the analog noise of the DAC stays where it is and is amplified in full. A horn with 104 dB at 1 W and 1 m is 16 dB louder than an 88 dB speaker with the same noise. A pad lowers noise and music together, and the digital level can go up again.

**Fix, in this order**

1. Switch the amplifier off before changing any cable.
2. Short the amplifier inputs with a shorting plug, or unplug them if the manual allows it, and listen: hiss that remains comes from the amplifier.
3. Choose the lowest analog output level of the DAC that still reaches full power.
4. Put a balanced pad of about 15 dB directly before the amplifier input. It lowers noise and music together.
5. If the amplifier itself hisses: lower its gain switch, or use an L-pad that is designed for the horn driver.
6. Then turn the digital level up again within the limits. That improves the distance to the noise.
7. A digital trim protects against overload, but it does not lower the hiss of the DAC.
8. Keep the tweeter high-pass at the frequency of the data sheet, never below 800 Hz.
9. Match the horns to the woofers with a cut on the tweeter outputs.

**Tools.** Garage Audio MCP: `dsp_status`, `hardware_inspect`. Ops MCP: `gain_staging_analyze`, `gain_staging_audit`, `noise_floor_assess`, `spl_headroom_budget`.

**Safe agent prompt**

```text
My compression horns (104 dB) hiss at idle. The DAC gives 4.0 Vrms, the amplifier needs 0.775 Vrms. Use gain_staging_analyze to size an analog pad and gain_staging_audit to check the plan. Only calculate, play nothing, boost nothing, and keep the limiter and the tweeter high-pass.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident audible_tweeter_hiss_hot_dac_horn
```

**Guardrails**

- Never remove the tweeter high-pass to listen for hiss.
- Keep the limiter on, and the tweeter high-pass at 800 Hz or higher.

More: [gain staging planner](gain-staging.md).

### 3. The bass leaves when the door opens

Incident: `garage_door_open_bass_disappears`

**Symptoms**

- Bass is full and tight while the garage door is closed
- The lowest octave vanishes when the door opens
- Mids and highs hardly change

**Cause.** Below its first room mode a closed garage works like a pressure vessel, and the walls near the sub add level. An open door is a hole of several square metres: that gain is gone. No filter was wrong before, and none can close the hole. In the example, 9 dB would take 7.9 times the power.

**Fix, in this order**

1. Accept that the open garage is another room, and measure or listen in both door states.
2. Move the sub close to the seat and next to a solid wall or corner, away from the door opening.
3. Add a second sub or a more efficient one if the open door is the normal case. That adds real output.
4. Turn the sound down for the neighbors: more bass leaves the garage while the door is open.
5. Tune for the open door without EQ, and make a second scene for the closed door that only cuts its boom.
6. Change the scene when the door moves. Going back to the open-door scene removes the cut and adds no boost.
7. Keep the subsonic high-pass at max(18.0, 0.75 * Fb) or higher in both scenes.

**Tools.** Garage Audio MCP: `scene_list`, `dsp_status`, `measurement_read`, `scene_apply`. Ops MCP: `room_modes_analyze`, `multisub_simulate`, `spl_headroom_budget`.

**Safe agent prompt**

```text
My bass disappears when the garage door opens. Read scene_list and dsp_status. Propose sub placement first, then a door-closed scene that only cuts the boom. No positive gain, and keep the subsonic high-pass and the limiter. Show me the plan before you apply a scene.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident garage_door_open_bass_disappears
```

**Guardrails**

- Never boost the bass for the open door: the sub runs out of excursion long before the garage is full.
- Every scene is cut-only and keeps the subsonic high-pass.

More: [open door advisor](open-door-advisor.md).

### 4. One-note bass at the workbench

Incident: `workbench_modal_null_one_note_bass`

**Symptoms**

- Every bass line sounds like the same note at the workbench
- Severe boom near 55 Hz
- Notes near 82 Hz are missing, but return one step away

**Cause.** Parallel concrete walls keep a standing wave alive. A side of 6.24 m has its second axial mode at 343 x 2 / (2 x 6.24) = 55 Hz. An 82 Hz null fits a wall a quarter wavelength away, 343 / (4 x 82) = 1.05 m. A peak is stored energy, so a cut works. In a null the reflection cancels the direct sound: a boost raises both, and the hole stays.

**Fix, in this order**

1. Move the sub first, for example with a sub crawl: sub at the bench, walk along the walls and listen.
2. Move the listening position by 0.3 to 0.6 m, away from the wall and from the middle of the room.
3. Try two subs at the middle of opposite walls. They excite the 55 Hz mode less and fill the null.
4. Add thick bass traps. Thin foam does nothing at 55 Hz.
5. Measure again after moving, then cut what is left of the 55 Hz peak with one narrow filter.
6. Leave the 82 Hz null alone. No filter repairs it.

**Tools.** Garage Audio MCP: `measurement_read`, `room_correction_propose`, `dsp_eq_set`. Ops MCP: `room_modes_analyze`, `placement_optimize`, `multisub_simulate`, `room_sbir_analyze`.

**Safe agent prompt**

```text
At my workbench 55 Hz booms and 82 Hz is missing. Ask me for the size of the room, use room_modes_analyze and multisub_simulate, and suggest positions first. Then propose one cut at 55 Hz. Never boost the 82 Hz null. Do not play a sweep before I say so.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident workbench_modal_null_one_note_bass
```

**Guardrails**

- Never boost the 82 Hz null: it costs power and excursion and stays a null.
- Measurement sweeps stay at -12 dBFS or lower. Tell people in the room before one starts.

More: [multi-sub optimizer](multisub-optimizer.md).

### 5. Pops and dropouts from a USB DAC

Incident: `usb_dac_crackling_alsa_xruns`

**Symptoms**

- A pop or a short dropout every few minutes
- The interval is fairly regular and does not depend on the volume
- The log mentions ALSA underruns (xruns)

**Cause.** Two devices that both say 48 kHz differ by some parts per million. At 60 ppm that is 2.88 samples per second, so a margin of 1024 samples lasts about 6 minutes. Then the buffer is empty or full, and you hear a pop. `enable_rate_adjust` with an asynchronous resampler follows the DAC clock. Random pops point elsewhere: load, a USB hub, a cable or power saving.

**Fix, in this order**

1. Turn the volume down: a dropout can end in a loud click.
2. Connect the DAC directly to the host with a short cable, without a hub, and switch USB power saving off.
3. Look at the rhythm. Regular pops point to clock drift, random ones to load, cable or power.
4. Stop any other program that opens the DAC. It would bypass the limiter as well.
5. With two clocks, use enable_rate_adjust with an asynchronous resampler and a target_level of 2 chunks.
6. If random xruns remain, double chunksize and target_level. It costs latency, not sound quality.
7. The device worker of Garage Audio already adjusts the rate. Do not edit its live configuration by hand.

**Tools.** Garage Audio MCP: `health_check`, `alsa_status`, `pipewire_status`, `dsp_status`, `logs_read`. Ops MCP: `diagnose`, `get_recent_logs`, `dsp_lint_check`.

**Safe agent prompt**

```text
My USB DAC pops every few minutes at 48 kHz. Only read: check alsa_status, pipewire_status, dsp_status and logs_read for xruns, and tell me whether it is clock drift, load or the USB link. Do not restart or change anything, and never suggest a path around the limiter.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident usb_dac_crackling_alsa_xruns
```

**Guardrails**

- Never play directly to the ALSA device to avoid the pops: that path has no limiter.
- Only one program may open the DAC: CamillaDSP, with the limiter last.

More: [sample rate advisor](sample-rate-advisor.md).

### 6. The breaker or GFCI trips

Incident: `shared_15a_gfci_breaker_trip`

**Symptoms**

- The circuit trips when the PA amplifiers are switched on
- It happens mostly while the compressor or the heater runs
- The amplifiers work alone

**Cause.** Power supplies of large amplifiers draw a short, high inrush current. A motor or heater on the same circuit leaves no room for it. The NEC limits continuous load (three hours or more) to 80 % of the breaker: 12 A, or 1440 W at 120 V, on a 15 A circuit. A 1500 W heater alone is above that. A GFCI is different: it reacts to a few milliamperes that leak to ground, and that can be a real fault.

**Fix, in this order**

1. Find out what tripped. The overcurrent breaker means load; the GFCI function means leakage to ground.
2. If the GFCI trips again with only one device connected, stop using that device and have it checked.
3. Do not run the heater or the compressor on the circuit of the amplifiers.
4. Switch on in order: sources and DAC, then one amplifier after the other with several seconds between them. Switch off in the opposite order. A power sequencer does that for you.
5. Have a licensed electrician add a dedicated circuit or change anything in the panel.
6. DSP cannot repair a circuit. The headroom trim below only limits the average draw a little.

**Tools.** Garage Audio MCP: `system_status`, `recovery_status`. Ops MCP: `power_circuit_budget`, `power_plan_audit`, `ground_loop_diagnose`.

**Safe agent prompt**

```text
My 15 A GFCI circuit trips when I switch on the PA amplifiers while the compressor or heater runs. Ask me for the nameplate values, use power_circuit_budget, and give me a switch-on order and a split of the loads. Never suggest a larger breaker or removing the GFCI. Changes to the circuit are for a licensed electrician.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident shared_15a_gfci_breaker_trip
```

**Guardrails**

- Never install a larger breaker on the same wire, never remove the GFCI, and never defeat the safety ground.
- **Work on the circuit or the panel is for a licensed electrician.** The calculation is an estimate, not an inspection.

More: [power and grounding advisor](power-grounding-advisor.md).

### 7. Harsh midrange between concrete walls

Incident: `bare_concrete_harsh_midrange_shout`

**Symptoms**

- Voices, guitars and brass are piercing between 1.5 and 3 kHz
- A hand clap rings with a metallic flutter
- It gets worse with volume, but nothing clips

**Cause.** Bare concrete and drywall reflect nearly everything from 1.5 to 3 kHz. A reflection with a detour of 1.2 m arrives 3.5 ms after the direct sound. It adds combing and glare, and between parallel walls it repeats as a flutter. Absorption removes the reflection. EQ only turns down the direct sound with it, so keep that part small.

**Fix, in this order**

1. Aim the speakers at the seat and away from bare walls.
2. Put mineral-wool panels, 50 to 100 mm thick and wrapped in fabric, at the first reflection points of the side walls and the ceiling.
3. Lay a thick rug or rubber mats on the slab between the speakers and the seat.
4. Break up parallel bare walls with shelves, panels or stored material against the flutter.
5. Keep panels away from heaters, sparks and the door mechanism.
6. Then trim what is left: a wide cut of about 3 dB near 2.2 kHz and a gentle high shelf of -1.5 dB.
7. With dsp_eq_set, use only a Highshelf from 1000 Hz up: its Peaking filters end at 1000 Hz. The 2.2 kHz filter below is for your own CamillaDSP configuration.

**Tools.** Garage Audio MCP: `measurement_read`, `audio_preset_list`, `dsp_eq_set`. Ops MCP: `treatment_plan`, `room_sbir_analyze`, `imaging_comb_filter`.

**Safe agent prompt**

```text
My bare concrete garage sounds piercing between 1.5 and 3 kHz. Use treatment_plan and imaging_comb_filter to suggest where absorbers help most. After that, propose at most one high shelf that only cuts, with a Q of 0.7071 or lower. Calculate first, and ask me before you change the sound.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident bare_concrete_harsh_midrange_shout
```

**Guardrails**

- Never hide the glare by boosting bass and treble around it.
- Shelves have a Q of 0.7071 or lower, and gains of 0 dB or lower.

More: [room acoustics](room-acoustics.md).

### 8. The agent refused a change

Incident: `agent_refused_unsafe_dsp_request`

**Symptoms**

- The agent or the linter refused a requested DSP change
- The refusal names a limit, such as cut-only EQ or the tweeter high-pass
- Asking again gives the same refusal

**Cause.** The bounds are in the code of the device worker and the tools, not in the prompt of an agent. So a better argument does not change them. Typical refused requests: a +6 dB bass boost (four times the power), a bi-amp tweeter without a high-pass at 800 Hz or higher, a limiter outside of -12.0 to -0.1 dBFS, or a ported subsonic high-pass below max(18.0, 0.75 x Fb).

**Fix, in this order**

1. Read which limit was named. Do not repeat the request with other words.
2. For more bass, use the room first: sub nearer to the seat, near a boundary, or a second sub.
3. For more level, check amplifier headroom and speaker sensitivity instead of the limiter.
4. For a tweeter output, look up the lowest crossover frequency in the data sheet of the driver.
5. Get more bass by balance: cut everything above the bass by a few dB, then turn the volume up within the limits.
6. Give every bi-amp tweeter a high-pass at 800 Hz or higher, and a ported box one at max(18.0, 0.75 * Fb).
7. Keep the limiter last, with a ceiling from -12.0 to -0.1 dBFS.

**Tools.** Garage Audio MCP: `dsp_status`, `audio_preset_list`, `dsp_eq_set`. Ops MCP: `dsp_lint_check`, `dsp_lint_chain_response`, `limiter_audit`, `spl_headroom_budget`.

**Safe agent prompt**

```text
You refused a DSP change. Tell me which limit it broke and why that limit exists. Then reach my goal inside the limits: more bass by cutting above the bass, no positive gain, limiter from -12.0 to -0.1 dBFS, tweeter high-pass at 800 Hz or higher. Check the result with dsp_lint_check before you propose it.
```

**Command**

```sh
python3 examples/diagnostic-doctor-kit/garage_doctor.py --incident agent_refused_unsafe_dsp_request
```

**Guardrails**

- Never move the request to another tool or edit files to get around a refusal.
- A limit is refused, not clamped: correct the value instead of sending it again.

More: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Why Garage Audio Refuses Unsafe Fixes

A wrong cut sounds dull until you undo it. A wrong boost can burn a voice coil in seconds, and nobody can undo that. An agent can also
misread a room, a wiring diagram or a forum post. So these limits are fixed, and no prompt, role or tool raises them:

| Bound | Limit | What it prevents |
|---|---|---|
| Limiter | Ceiling from -12 to -0.1 dBFS, last on every output, never off | Peaks without any limit |
| EQ and shelves | Cut-only: every gain <= 0 dB | +6 dB takes four times the power, and a null stays a null |
| Shelf Q | <= 0.7071 | A steeper shelf overshoots, which is a hidden boost |
| Measurement signals | -12 dBFS ceiling | Sweeps that are harder on a driver than music |
| Direct identify tones | -20 dBFS ceiling | A loud tone on an output whose wiring is not verified yet |
| Bi-amp tweeter high-pass | Mandatory, >= 800 Hz | Bass in a tweeter that is wired directly to an amplifier |
| Alignment delays, also of a sub | 0..20 ms, never negative | Impossible or absurd alignments |
| Ported subsonic high-pass | >= max(18.0, 0.75*Fb) Hz | A cone without control below the port tuning Fb |
| Play cap | 4 hours (<= 240 minutes) | A forgotten system that plays all night |
| Base unit | `Restart=no` | Terminal security, DAC and policy exits (exit 1) that a restart loop would hide |

**Who checks what.** The garage doctor checks what a configuration file can show: gains, limiter, shelf Q, delays, tweeter and subsonic
high-pass. The measurement ceilings, the play cap and the restart policy belong to the running system.

**One gap to know:** the live device worker does not know your port tuning, and uses a general 20 Hz high-pass for a sub by default. For a ported
box with a higher tuning, set `sub_highpass_hz` in the owner's policy yourself. The linter alone accepts a lower ratio than 0.75; the garage doctor
and the [agent policy engine](agent-policy-engine.md) use 0.75.

Where each limit lives in the code: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md) and [safety invariants](guides/safety-invariants.md).

## Connect your agent

| Server | Tools | Use it for |
|---|---|---|
| Garage Audio MCP | 116 Garage Audio MCP tools | Status, playback, scenes, measurement and cut-only EQ |
| Ops MCP | 197 Ops MCP tools (136 read-only) | Diagnosis, planners, audits and recovery |
| Remote MCP | 3 Remote MCP tools | A small remote connector |

Start with the [MCP client setup](guides/mcp-client-setup.md) and the [tool reference](guides/mcp.md). **There is no approval step by default:** a
connected agent can change the sound inside the limits. For a first diagnosis, use the read-only tools and the prompts above.

## Try it, then make it better

1. **Run it:** `python3 examples/diagnostic-doctor-kit/garage_doctor.py --all`. Read the [source](../examples/diagnostic-doctor-kit/garage_doctor.py): it is
   one file, with the standard library only.
2. **Report what is missing:** [open an issue](https://github.com/blankenshipz/garage-audio/issues) with new hardware, a new symptom, what the cause
   was and what fixed it. Leave out addresses, serial numbers and names.
3. **Add a recipe:** [send a pull request](https://github.com/blankenshipz/garage-audio/pulls) with an incident, its playbook and a test. Start
   with [CONTRIBUTING.md](../CONTRIBUTING.md).

If it saved you an evening, star the repository, so that the next person with a booming garage finds it.
