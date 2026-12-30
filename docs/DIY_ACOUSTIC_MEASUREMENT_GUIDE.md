# Hear what your garage is doing: a first acoustic measurement guide

One bass note takes over the whole shop. Two steps to the left, it is gone. You turn the treble down, then up, and nothing helps, because
the problem was never the tone control. It is the room, and a microphone can show you where.

You do not need an anechoic chamber or an acoustics degree. You need a measurement microphone, a tripod, a quiet hour, and the
discipline to fix only what can be fixed. This guide is for concrete garages, workshops, home gyms and small studios.

| You want to | Go to |
|---|---|
| Practise now, without a microphone | [Try it in five minutes](#try-it-in-five-minutes) |
| Buy or set up the gear | [Gear and setup](#gear-and-setup) |
| Take measurements you can trust | [The multi-position sweep](#the-multi-position-sweep) |
| Understand the graph | [Read what matters](#read-what-matters) |
| Turn it into better sound | [From sweep to verified correction](#from-sweep-to-verified-correction) |

> **What has been tested:** the measurement tools are tested against a simulated room, not yet on real hardware
> ([project status](../README.md#status)). The numbers below are synthetic or calculated, and labelled so. A careful first run in a real
> garage is one of the most useful things you can [contribute](#your-turn).

## The short version

1. **Protect your ears and speakers.** Start quiet. Digital level says nothing certain about loudness.
2. **Move things first.** Speaker, sub and seat positions fix problems that EQ cannot.
3. **Measure several positions** around your head, and trust what they have in common.
4. **Cut broad, repeatable bass peaks. Never boost a null.**
5. **Measure again.** A prediction is not a result.

## Try it in five minutes

From a checkout with Python 3.13 or newer, on any laptop. This plays nothing and changes nothing. The input is **synthetic example
data**, not a real garage:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }

garage-audio room-modes classify --measurement examples/measurements/example-2car-garage-raw.json \
  --length 6 --width 5.8 --height 2.6
```

Shortened output:

```text
5 clear peaks or dips found. Nothing was applied.
      55.0 Hz    +8.8 dB  room_mode_peak  -> cut_only_peq_candidate
      75.5 Hz   -11.7 dB  unexplained_dip  -> investigate_or_reposition (do not boost)
     109.9 Hz    +6.8 dB  room_mode_peak  -> cut_only_peq_candidate
     138.5 Hz    -6.0 dB  modal_null  -> reposition_only (do not boost)
     169.5 Hz    +4.4 dB  unexplained_peak  -> inspect
```

That is the whole craft in five lines: two peaks to cut, two dips to leave alone, and one question to investigate.

Now put in **your** room. Replace the dimensions, in metres, and see which bass notes it is likely to favour:

```sh
garage-audio room-modes analyze --length 6 --width 5.8 --height 2.6
```

Use `--units ft` for feet. The [measurement walkthrough](guides/measurement-walkthrough.md) takes the same example data all the way to a
checked configuration.

## Gear and setup

### Pick a microphone

Use an **omnidirectional measurement microphone**. A vocal microphone colours the result, and phone microphones are not supported.

| | USB: miniDSP UMIK-1 | XLR: Behringer ECM8000 with a UMC1820 |
|---|---|---|
| **Choose it if** | You want the simplest start | You already own the interface |
| **Power** | USB | +48 V phantom power from the interface |
| **Calibration** | Files for your serial number, 0° and 90° | Often none for your unit; an individual calibration is worth having |
| **Gain** | Leave it alone during a session | Set the knob once, then do not touch it |
| **Watch out for** | Its clock is separate from the DAC, so timing is less certain | Phantom power can thump: switch it with the input gain **and** the amplifier down |
| **Setting in Garage Audio** | `"kind": "usb_calibrated"` | `"kind": "interface_input"` |

Without a calibration file you can still find a bass mode, because an ECM8000-type microphone is usually fairly even there. Do not tune
the treble with it.

With an interface, turn off **direct monitoring** of the microphone input. Otherwise the microphone can feed the speakers and howl.

### Match the calibration file to the direction

| You measure | Point the microphone | Use the file for |
|---|---|---|
| The room, at your seat or bench | Straight up at the ceiling | **90°** |
| One speaker, close and on-axis | At the speaker | **0°** |

A mix-up tilts the treble, and nothing later in the process will notice. Check the file before you rely on it:

```sh
garage-audio mic-check calibration --file /path/to/your-mic-90deg.txt --expected-orientation 90deg
```

### Place it well

- **Use a tripod or boom stand.** A hand-held microphone moves, and your body reflects sound.
- **Put the capsule where your ears are.** About 1.2 m is common when seated; at a bench or in a gym, measure your standing ear height.
- **Get yourself out of the way.** Step back and stand in the same place for every sweep. A USB extension cable helps.
- **Set the room as you use it.** Garage door open or closed, car in or out: these are different rooms. Choose one, and write it down.
- **Silence the shop.** Switch off compressor, fans and dehumidifier. Never switch off ventilation that you need for safety, and never
  measure with an engine running.

### Set a safe level

**-12 dBFS is a ceiling, not a goal.** dBFS describes the digital signal. The same -12 dBFS can be a whisper from one amplifier and
painful from another, because gain, speaker efficiency and distance decide the sound pressure (SPL). No software limit on this page
guarantees a safe loudness.

| Garage Audio limit | Value |
|---|---|
| Hard ceiling for any measurement signal | -12 dBFS peak |
| Default maximum | **-18 dBFS**. Only the owner can raise it, up to the hard ceiling |
| First level-check tone | -40 dBFS, then up in steps of at most 3 dB |
| Highest frequency of a separate sub sweep | 200 Hz by default |

Before every session:

1. Turn the amplifier down and check the wiring. On a bi-amp system, a sweep sent to the wrong output can destroy a tweeter.
2. **Wear hearing protection.** Warn everybody, and keep children and pets out.
3. Keep a hand near the amplifier's power switch. Stop at the first rattle, scrape or smell.
4. Start quiet and raise the level slowly. Too much noise? Quiet the room or use a longer sweep before you play louder.

The microphone input should peak well below 0 dBFS. Type in the levels you read to check them:

```sh
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
```

These example values pass, with 44 dB between signal and noise. More on exposure: the
[hearing safety guide](guides/hearing-safety-and-noise-dose-guide.md).

## The multi-position sweep

Bare concrete and drywall reflect almost everything. At any single point, those reflections add up to a jagged curve that changes when you
move the microphone by a hand's width. EQ fitted to that one curve corrects the point, not the place where you listen.

You cannot remove the room, and for room correction you should not: **the reflections are part of what you hear.** Sample the area
instead, and look for what stays.

```text
       L                 R        speakers

            5    3    6
            1   MAIN  2           each about 30 cm (1 ft) from MAIN,
                 4                at ear height
```

This is the default pattern of a guided session, which describes every point in plain words.

1. **Start at the main position**, exactly where your head is.
2. **Measure 4 to 8 more points around it**, about 30 cm away. Six is the default, so seven placements in total.
3. **Sweep left and right separately** at every point, and the sub if it has its own channel. Both at once hides which speaker is at fault.
4. **Change nothing else.** Same gain, same volume, same door, same direction of the microphone.
5. **Repeat a sweep that looks wrong.** A dropped wrench is not a room mode.
6. **Average the magnitude** over the positions. Garage Audio uses a power average by default. Keep the single curves too.

Then compare the single curves with the average:

| What you see | What it probably is | What to do |
|---|---|---|
| A peak at the same frequency everywhere | A room mode, or the speaker itself | A candidate for a cut |
| A deep dip that moves or disappears | Local cancellation | Leave it |
| A deep dip everywhere in the area | A mode or boundary null, or a crossover problem | Move something, or check the phase |
| Dense ripple above a few hundred hertz | Many overlapping reflections | Do not chase it with EQ |

**For a large workshop, measure each zone separately**, such as the bench and the couch. One average over a whole room describes a place
where nobody stands. To judge the speaker rather than the room, you can
[measure close up with a reflection gate](sweep-advisor.md#reflection-gate), but a gate discards the bass.

## Read what matters

Start between 20 and 300 Hz. That is where a garage does the most damage, and where correction helps most.

### Room modes: the boom

Sound bounces between parallel walls and builds up at certain frequencies. The lowest one along a length is 343 / (2 × length): for 6 m,
**about 29 Hz**, with more at 57, 86 and 114 Hz. If a measured peak is close to a predicted mode *and* appears at every position, you
have found your boom.

Try moving the sub or the seat first. What remains is a good candidate for a cut. A cut makes the note quieter, but it does not make the
room absorb sound; bass traps do.

### SBIR: the hole next to the wall

A speaker also sends sound to the wall behind it. That reflection returns late and cancels a band of the direct sound. This is
speaker-boundary interference (SBIR), and its first null is at about 343 / (4 × distance):

| Driver to wall | First null, calculated |
|---|---|
| 0.4 m | 214 Hz |
| 0.6 m | 143 Hz |
| 1.0 m | 86 Hz |

```sh
garage-audio room-modes sbir --front-wall 0.6 --side-wall 1.0
```

If you move the speaker and the dip changes its frequency, you have your proof. Use clearly different distances to the front and side
walls, so that two nulls do not land on the same note.

### Peak or null: what may you EQ?

| Feature | EQ? | Better move |
|---|---|---|
| Bass peak at all positions | **Yes, cut it** | Position first, then a cut |
| Narrow, deep dip | **No** | Move the speaker, sub or seat |
| Dip around the crossover | **No** | Check polarity and delay |
| Long ringing or flutter echo | **No** | Absorption |
| Roll-off at the bottom of the speaker's range | **No** | Accept it, or add a sub |
| Fine ripple in the treble | **No** | Leave it |

**Never boost a null.** The boost raises the direct sound and the cancelling reflection together, so the hole stays. Meanwhile +10 dB
asks for ten times the amplifier power and more than three times the cone travel, and it booms a step away.

On the supported Docker stack, this is a rule in the code: room correction accepts gains from -12 to 0 dB, and refuses a boost. Cut-only does
not mean cut everything. Three gentle filters you understand are better than ten that chase a line.

### RT60 and EDT: the ring

RT60 is the time a sound needs to fall by 60 dB. **Early decay time (EDT)** looks at the first 10 dB of the fall, scaled to 60, and is
often closer to how live a room *feels*. Look at several bands, not one number: a rug can calm the treble and leave the bass untouched.

What you get from Garage Audio depends on the input:

| Source | Decay result |
|---|---|
| `measure_sweep` with the built-in engine | `edt_s`, `t20_s` and `t30_s` per octave band. A value is `null` if there is too much noise |
| `garage-audio decay analyze` with an impulse response | EDT, T20, T30 and RT60, plus clarity |
| `garage-audio decay analyze` with only room dimensions | A calculated RT60. **No EDT**, because nothing was measured |
| An averaged or imported frequency response | No decay. The response alone does not contain it |

For a garage, the tool aims for a broadband RT60 of **0.30 to 0.70 s**, and for a workshop 0.40 to 0.90 s. These are starting points, not
standards. Below about 100 Hz, treat the values with caution: a small room has a few separate modes there, not an even decay.

If it rings too long, EQ will not shorten the room's decay. [Build some panels](guides/diy-acoustic-panels.md).

### Sub to mains: the handover

Around the crossover, often near 80 Hz, sub and mains play together. If they arrive out of step, they cancel, and you see a dip that
looks like a room problem.

A quick test: at the same position and level, sweep the mains, the sub, and both together. **If the sum around the crossover is lower
than either alone, they are fighting.** Compare normal and inverted polarity, then adjust the delay in small steps.

Repeat the comparison at your other positions: an alignment that is perfect at one spot can be worse at the next. Do this **before EQ**,
because it changes the response you are about to correct.

If you have the phase difference between the two, the advisor calculates a starting point. This example is synthetic:

```sh
garage-audio phase summation examples/measurements/example-sub-alignment.json
```

It reports a loss of 7.4 dB at 80 Hz, and recommends 4.46 ms of delay **for the mains**, because the sub arrives late and nothing can be
moved forward in time. With a USB microphone, treat measured timing as a hint and let another sweep decide. More:
[phase and crossover alignment](guides/phase-and-crossover-alignment-guide.md).

## From sweep to verified correction

Choose your route:

- **A. With an agent.** The ops MCP server guides you, plays the sweeps, proposes cuts and applies them.
- **B. By hand.** Measure in another program such as REW, and use the command line for offline planning. It never changes the sound.

### Route A: guided, with an agent

First connect the server with the [agent integration guide](AGENT_INTEGRATION_GUIDE.md#quickstart-connect-read-only). For this workflow you
also need the running Docker stack in [worker mode](ops-mcp-measurement.md#how-measurement-interacts-with-the-running-stack),
`allow_write` and `allow_measure` set to `true`, and the measurement extra:

```sh
/path/to/garage-audio/.venv/bin/pip install -e '/path/to/garage-audio[measurement]'
```

Tell the server how to record. Add this block to the server's configuration for a UMIK-1, with the name that `measure_list_devices`
shows:

```json
{
  "measurement": {
    "record_argv": ["pw-record", "--target", "<measurement-mic-name>", "--rate", "{rate}",
                    "--channels", "{channels}", "--format", "s24", "{file}"],
    "capture_channels": 1,
    "mic_channel": 0,
    "output_channels": 3,
    "channel_map": {"left": [0], "right": [1], "sub": [2], "sum": [0, 1, 2]},
    "mic": {"kind": "usb_calibrated"}
  }
}
```

For an ECM8000 on a UMC1820, use `"kind": "interface_input"`. If you record all ten inputs of the interface, set `"capture_channels": 10`;
`mic_channel` counts from 0, so input 1 is `0`. Check the file with `--check-config`. All keys: [measurement setup](ops-mcp-measurement.md#configuration).

Press **Stop** on the dashboard, because a sweep is refused while music plays. Then paste:

> Guide me through my first room measurement with garage-audio-ops: left and right, 6 positions around my bench. Tell me where to put the
> microphone and wait for my "ready" at every position and before every sound. Then propose at most three cuts between 30 and 200 Hz, with
> no boost. Explain each one, and wait for my OK before you apply anything.

| Step | Tools | What to look for |
|---|---|---|
| 1. Check | `tuning_status`, `measure_status`, `measure_calibration_status` | Measuring allowed, the 90° file active |
| 2. Describe the room | `room_profile_update`, `room_modes` | Predicted modes to compare with later |
| 3. Start | `measure_session_start` | `{"channels": ["left", "right"], "positions": 6}`. Silent |
| 4. At each position | `measure_session_confirm_placement`, `measure_noise_check`, `measure_sweep` per channel, `measure_session_advance` | Quality `ok`. At the first position, `measure_level_check` per channel comes before the sweeps |
| 5. Average | `measure_session_finish` | One averaged measurement per channel |
| 6. Judge | `room_compare_to_target` | Peaks near the predicted modes |
| 7. Propose | `room_propose_peq` per channel | Few filters, all of them cuts |
| 8. Apply | `room_preview_yaml`, your OK, `room_apply_correction` | The music stops. Press Play again |
| 9. **Verify** | `measure_sweep`, `room_compare_to_target` | See below |

`measure_abort` stops a running measurement at any time. The arguments for step 7:

```json
{"measurement_id": "<id from measure_session_finish>", "freq_min_hz": 30, "freq_max_hz": 200, "max_filters": 3, "max_boost_db": 0}
```

**Verify with the correction switched in.** `measure_sweep` leaves the room correction *out* by default, which is right for fitting and
wrong for checking. Press **Stop** again, then go back to the same position and use:

```json
{"channel": "left", "bypass_correction": false}
```

If more than 30 minutes have passed since the level check, or you changed the volume, run `measure_level_check` again first. Compare the
new sweep with the first one **from that same position**, not with the average. For the average, repeat the whole session with
`bypass_correction` set to `false` on every sweep. Then listen, at a modest level, to music you know. Not better? `room_revert_correction`
with the `worker_proposal_id` from step 8 takes it back.

If you run your own CamillaDSP instead of the Docker stack, apply and undo work differently: see
[legacy mode](ops-mcp-room-correction.md#legacy-mode).

### Route B: by hand, offline

Export the response from your program as text, smoothed to 1/12 octave with logarithmic spacing. This turns it into the JSON that the
command line reads:

```sh
python3 - response.txt measurement.json <<'PY'
import json, sys

points = []
for line in open(sys.argv[1], encoding='utf-8'):
    try:
        hz, db = (float(value) for value in line.replace(',', ' ').split()[:2])
    except ValueError:
        continue  # header or comment
    points.append((hz, db))
json.dump({'freqs_hz': [p[0] for p in points], 'db': [p[1] for p in points]}, open(sys.argv[2], 'w'))
print(len(points), 'points')
PY
```

It expects a decimal point, not a decimal comma. Then classify, and plan the cuts:

```sh
garage-audio room-modes classify --measurement measurement.json --length 6 --width 5.8 --height 2.6
garage-audio target list
garage-audio target synthesize --measurement measurement.json --target harman-garage --min-freq 30 --max-freq 200 --max-bands 3
```

The plan is cut-only, and **nothing is applied**. [Lint the finished configuration](dsp-linter.md) before it gets near a speaker, load it
yourself, and measure again. For a session that you can pause and resume, see [`garage-audio tune`](guided-room-tuning.md).

An agent can also import the text with `room_import_measurement` and continue at step 6 of route A.

## Before and after: three examples

**None of these is a measurement of a real garage.** We have no verified one to show yet, and will not dress up a calculation as one.

### 1. The booming two-car garage (synthetic data, predicted result)

The example file from above, fitted to the `harman-garage` target:

| | Before | After, predicted |
|---|---|---|
| Highest peak above the target | +8.8 dB | **+1.2 dB** |
| Overall error (RMS) | 2.63 dB | 2.35 dB |
| Cuts | None | 55 Hz: -8.8 dB, 110 Hz: -6.3 dB, 170 Hz: -2.8 dB |
| Dips at 75 and 138 Hz | Deep | **Still there, on purpose** |

The peak you hear most is tamed, yet the overall error hardly moves, because the dips count too. That is what an honest correction looks
like. Be suspicious of a perfectly flat "after".

### 2. The bare concrete box (calculated)

An empty 6.1 × 6.1 × 2.7 m garage with concrete on every side:

| | Before | With the suggested treatment |
|---|---|---|
| Broadband RT60, estimated | 5.13 s | **0.53 s** |

Real garages with doors, shelves and a car usually start much lower. The point is the direction: no equalizer can do this, and panels can.
The plan is in the [acoustic panel guide](guides/diy-acoustic-panels.md#1-decide-what-to-build).

### 3. The bench with no bass (illustrative story)

A sweep at the bench shows a deep dip at 86 Hz. The speakers stand 1.0 m from the wall, which predicts a null at exactly that frequency.
Someone reaches for a boost. Instead, the speakers move to 0.6 m, the predicted null rises to 143 Hz, and another sweep shows whether
the kick drum is back. Cost: ten minutes and no amplifier power.

## When the graph looks wrong

| You see | Try |
|---|---|
| Hardly any signal | The right input? Phantom power on for an XLR microphone? Then its gain, before the sweep level |
| Clipping | Lower the microphone gain, or the sweep |
| Two sweeps at one spot disagree | Something moved, or there was noise. Fix the stand, switch off fans, repeat |
| No bass in a sum of both speakers | Check that both are wired with the same polarity |
| `calibration_required` | Install the file for the direction in use. `measure_calibration_status` names the next step |
| `stack_busy` | Press Stop on the dashboard |
| `safety_limit` | The level is above what the level check confirmed. Do not work around it; run the check again |
| `verification_only_measurement` | That sweep included the correction. For fitting, measure with `bypass_correction` set to `true` |

More: [microphone and sweep checks](guides/measurement-mic-and-sweep-qa.md) and [sound troubleshooting](guides/sound-troubleshooting.md).

## Your turn

1. **Today, without any gear:** run [the five-minute example](#try-it-in-five-minutes) with your own room dimensions. The
   [quickstart](guides/quickstart.md) covers the rest of the system.
2. **This weekend:** borrow a microphone, measure one speaker at your favourite spot, and change *one* thing.
3. **Then let an agent hold the clipboard.** The [agent integration guide](AGENT_INTEGRATION_GUIDE.md) connects Claude, Cursor or your own
   client.
4. **Show us your before and after** in [GitHub Discussions](https://github.com/blankenshipz/garage-audio/discussions). If Discussions is not
   open yet, use [GitHub Issues](https://github.com/blankenshipz/garage-audio/issues).

A good report has the room size and surfaces, the microphone and its direction, the positions, both curves at the same scale and smoothing,
and what you changed. Leave out serial numbers, addresses and tokens.

**Results that got worse are just as welcome.** The first carefully documented real garage will teach this project more than another
hundred simulated ones. It could be yours. And if this guide saved you from boosting a null, star the
[repository](https://github.com/blankenshipz/garage-audio) so that the next person finds it.

**Keep going:** [room modes](guides/room-modes-and-standing-waves-guide.md) · [placement and imaging](guides/speaker-placement-and-imaging-guide.md) ·
[multiple subs](guides/multi-sub-walkthrough.md) · [how to measure, improve and verify](guides/measure-improve-verify.md)
