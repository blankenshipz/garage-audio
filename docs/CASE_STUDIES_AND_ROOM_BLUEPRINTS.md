# Case studies and room blueprints

Five garages, five complete CamillaDSP configurations. Find the room that looks like yours, check its file in a minute without any audio
hardware, and adapt a copy.

> **These are example scenarios, not customer stories.** The rooms are typical, the resonances are calculated from their dimensions, and the
> other problems are what such rooms usually show. Nobody has measured or heard these files in your garage. Every EQ value, trim and delay
> is a placeholder until you measure.

| Blueprint | Room | Outputs | Key protection | File |
|---|---|---|---|---|
| [1](#blueprint-1-townhouse-1-car-workshop) | Attached 1-car, shared wall | 3 (2.1) | -6 dB evening shelf, -3 dBFS limiter | [`01-townhouse-1car-workshop.yml`](../examples/room-blueprints/01-townhouse-1car-workshop.yml) |
| [2](#blueprint-2-detached-2-car-woodshop) | Detached 2-car wood and auto shop | 3 (2.1, ported) | 24 Hz subsonic high-pass | [`02-detached-2car-woodshop.yml`](../examples/room-blueprints/02-detached-2car-woodshop.yml) |
| [3](#blueprint-3-3-car-bay-and-patio) | 3-car detailing bay and patio | 5 (2.1 + 2) | -6 dB patio trim, -6 dBFS patio limiter | [`03-3car-bay-patio-multizone.yml`](../examples/room-blueprints/03-3car-bay-patio-multizone.yml) |
| [4](#blueprint-4-active-2-way-studio) | Garage studio, active speakers | 4 (bi-amp) | 2200 Hz LR4 tweeter high-pass | [`04-biamp-active-2way-studio.yml`](../examples/room-blueprints/04-biamp-active-2way-studio.yml) |
| [5](#blueprint-5-350-weekend-retrofit) | Any garage, speakers you own | 2 (stereo) | 50 Hz high-pass, limiter last | [`05-weekend-350-retrofit.yml`](../examples/room-blueprints/05-weekend-350-retrofit.yml) |

**What all five share:** no boost anywhere, shelf Q of at most 0.7071, delays from 0 to 20 ms, and a limiter between -12.0 and -0.1 dBFS as
the last filter of every output. [Speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md) explains why.

## Before you use the prompts

The prompts work with the Ops MCP server; the [agent and MCP quickstart](AI_AGENT_AND_MCP_QUICKSTART.md) connects it in about 5 minutes, and
its read-only configuration is enough unless a prompt says otherwise. For `dsp_lint_check`, the agent has to pass the content of the file
as JSON, so use a client that can read your checkout, or paste the file.

These files are for a CamillaDSP that you run yourself. The Docker stack makes its own configuration, and only there does the device
worker enforce the 4-hour play cap (at most 240 minutes). With your own CamillaDSP, set a stop yourself.

## Blueprint 1: Townhouse 1-car workshop

### Room & Acoustic Profile

An attached garage of 6.0 x 3.0 x 2.5 m with drywall on one shared wall, and people sleeping behind it. The bench is at the far end, and
most listening happens after work.

### Hardware Architecture

Stereo mains and a sealed 8 inch sub, a 2-channel amplifier, a sub amplifier, a small Linux computer, and a USB DAC with at least 3 playback
channels (in practice 4). Put the sub on an isolation pad, away from the shared wall.

### Measured Acoustic Issues

*Illustrative; confirm them with your own sweep.*

- A strong peak near 57 Hz: the second mode of the length and the first of the width fall on the same note.
- Bass passes the shared wall much better than voices do.
- A bump near 160 Hz from mains that stand close to a wall.

### Safety-Bounded CamillaDSP Config

| Setting | Value |
|---|---|
| Crossover | LR4 at 90 Hz |
| `evening_low_shelf`, all outputs | `Lowshelf`, 120 Hz, Q 0.7, -6.0 dB |
| `sub_peq_1` | 57 Hz, Q 5.0, -5.0 dB |
| `main_peq_1` | 160 Hz, Q 3.0, -3.0 dB |
| `sub_subsonic` | Butterworth, 25 Hz, for a sealed sub |
| `sub_delay` | 1.5 ms |
| `output_limiter` | -3.0 dBFS |

This is the evening version. For daytime, keep a second copy without the shelf.

### Agent/MCP Workflow Prompts

> My garage is 6.0 m long, 3.0 m wide and 2.5 m high. Use `room_modes_analyze` to show which bass notes will ring, and tell me which ones
> the cuts in `01-townhouse-1car-workshop.yml` cover. Change nothing.

> Read `examples/room-blueprints/01-townhouse-1car-workshop.yml` and check it with `dsp_lint_check`, speaker mode 2.1. Report every
> limiter ceiling.

On the Docker stack, with playback control allowed, through the `garage-audio` server:

> It's nine. Set the volume to 25 percent and a sleep timer of 60 minutes. Tell me when the 240-minute play cap would stop the music anyway.

### Expected Outcomes

- The shelf takes nearly 6 dB off the lowest bass, for you and for the neighbor. The 57 Hz cut evens out the note that rings most.
- **Goal: at most 45 dBA at the property line.** This is a planning target, not a result and not your local limit. Measure it at night, in
  dBC as well, because dBA hides bass. Listen behind the shared wall too. See [neighbor noise](guides/neighbor-noise-and-open-door.md).
- The limiter caps the signal, not the sound level. The volume still decides how loud it gets.

## Blueprint 2: Detached 2-car woodshop

### Room & Acoustic Profile

A detached shop of 8.0 x 6.5 x 2.9 m for wood and cars: concrete slab, roll-up metal door, hard walls, and a dust collector.

### Hardware Architecture

Stereo mains and a ported sub tuned to Fb = 30 Hz, on a USB DAC with at least 3 playback channels. Keep the electronics out of the dust, and
the amplifier on another circuit than the collector if you can.

### Measured Acoustic Issues

*Illustrative; confirm them with your own sweep, with the collector off.*

- A peak near 43 Hz, the second mode of the length, and a door that rattles on loud bass notes.
- Glare around 2.8 kHz between the slab and the metal door.
- A noise floor of typically 75 to 85 dBA at the bench while the collector runs.

### Safety-Bounded CamillaDSP Config

| Setting | Value |
|---|---|
| Crossover | LR4 at 80 Hz |
| `sub_subsonic` | Butterworth, 24 dB/octave, 24 Hz |
| Required minimum | max(18, 0.7 x 30) = 21 Hz |
| `sub_peq_1` | 43 Hz, Q 5.0, -5.0 dB |
| `main_peq_1`, `main_peq_2` | 125 Hz, Q 4.0, -3.0 dB and 2800 Hz, Q 2.0, -2.5 dB |
| `main_delay` | 2.0 ms, because the sub is farther away |
| `output_limiter` | -1.0 dBFS |

Below its tuning, a ported sub loses control of the cone. If yours has another Fb, calculate the minimum again.

### Agent/MCP Workflow Prompts

> Check `examples/room-blueprints/02-detached-2car-woodshop.yml` with `dsp_lint_check`: speaker mode 2.1, output 2 is a ported sub tuned to
> 30 Hz. Then tell me what the result would be for a sub tuned to 40 Hz.

> My dust collector measures 82 dBA at the bench. Use `noise_floor_assess` to tell me whether music over it for two hours is sensible, or
> whether I should wait until it is off.

> The roll-up door is open. Use the open door advisor to tell me how much more sound reaches the street than with it closed, and how far I
> should turn the volume down so the level outside stays the same. Change nothing.

### Expected Outcomes

- The sub is protected below its port tuning, and the linter fails the file if somebody removes the high-pass.
- For a 40 Hz tuning the minimum rises to 28 Hz, so the unchanged file no longer passes. That is the check doing its job.
- Clearer music in the quiet phases. No EQ makes music over a dust collector safe: wear hearing protection.
- **Door-open attenuation:** an open roll-up door lets much more sound out than a closed one, above all in the bass. Turn the volume down
  while the door is open, by the amount a measurement 1 m outside shows, and see [neighbor noise](guides/neighbor-noise-and-open-door.md)
  and the [open door advisor](open-door-advisor.md). The file itself does not change.

## Blueprint 3: 3-car bay and patio

### Room & Acoustic Profile

A detailing bay of 9.0 x 7.0 x 3.0 m that opens to a patio. People walk between the two, and the property line is close to the patio.

### Hardware Architecture

One multi-channel USB DAC, so all zones share a clock. The file uses 5 outputs; such DACs usually have 6 or 8.

| Output | Label | Speaker |
|---|---|---|
| 0, 1 | `main_left`, `main_right` | Indoor mains |
| 2 | `sub` | Sealed sub |
| 3, 4 | `patio_left`, `patio_right` | Outdoor-rated patio fill |

### Measured Acoustic Issues

*Illustrative; confirm them with your own sweep.*

- A peak near 38 Hz, the second mode of the length.
- An echo on the patio: its speakers are heard about 12 ms before the sound from the bay.
- Nothing outdoors holds sound back on its way to the neighbor.

### Safety-Bounded CamillaDSP Config

| Setting | Value |
|---|---|
| Crossover, indoors | LR4 at 80 Hz |
| `sub_subsonic` | Butterworth, 20 Hz, for a sealed sub |
| `patio_highpass` | Butterworth, 100 Hz |
| `patio_trim` | -6.0 dB, cut-only |
| `patio_delay` | 12.0 ms, about 4.1 m of sound travel |
| `sub_delay` | 1.0 ms |
| `main_peq_1`, `sub_peq_1` | 100 Hz, Q 4.0, -3.0 dB and 38 Hz, Q 5.0, -4.0 dB |
| `indoor_limiter`, `patio_limiter` | -1.0 dBFS, -6.0 dBFS |

### Agent/MCP Workflow Prompts

> Check `examples/room-blueprints/03-3car-bay-patio-multizone.yml` with `dsp_lint_check`, speaker mode 2.1. List label, delay and limiter
> ceiling of all five outputs, and confirm that no delay is above 20 ms.

> My patio speakers are 5.5 m closer to the listeners than the garage mains. Calculate the patio delay at 343 m/s, tell me whether it is
> within 20 ms, and show me the one line to change. Do not apply it.

### Expected Outcomes

- Bay and patio sound like one system at the place you align for. Elsewhere the timing differs: that is physics, not a fault.
- The patio gets 6 dB less than the bay, and hardly any deep bass. Verify the level at the property line with a meter.
- For more layouts, see the [multi-zone guide](MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md).

## Blueprint 4: Active 2-way studio

### Room & Acoustic Profile

A single garage of 5.5 x 3.1 x 2.5 m, turned into a mixing and practice room, with a near-field listening position and some absorption.

### Hardware Architecture

Two-way speakers without passive crossovers, a 4-channel amplifier and a 4-channel USB DAC. Output 0 is `woofer_left`, 1 `tweeter_left`,
2 `woofer_right` and 3 `tweeter_right`.

> **Warning:** a tweeter on the wrong output gets full bass and is destroyed. Test every output at low level before you connect a tweeter.

### Measured Acoustic Issues

*Illustrative; confirm them with your own sweep.*

- A peak near 110 Hz, the second mode of the width.
- Thick lower mids near 320 Hz from the desk.
- Tweeters that are louder than the woofers, and bright in a small room.

### Safety-Bounded CamillaDSP Config

| Setting | Value |
|---|---|
| `tweeter_highpass` | LR4, 24 dB/octave, 2200 Hz. The floor is 800 Hz |
| `woofer_lowpass` | LR4, 24 dB/octave, 2200 Hz |
| `house_curve_treble` | `Highshelf`, 8000 Hz, Q 0.7, -2.0 dB |
| `tweeter_pad` | -3.0 dB |
| `tweeter_delay` | 0.1 ms |
| `woofer_subsonic` | Butterworth, 40 Hz |
| `woofer_peq_1`, `woofer_peq_2` | 110 Hz, Q 4.0, -4.0 dB and 320 Hz, Q 2.0, -2.0 dB |
| `woofer_limiter`, `tweeter_limiter` | -1.0 dBFS, -6.0 dBFS |

### Agent/MCP Workflow Prompts

> Check `examples/room-blueprints/04-biamp-active-2way-studio.yml` with `dsp_lint_check`: speaker mode biamp, tweeters on outputs 1 and 3.
> Show the high-pass frequency of both tweeters.

> Here are the data sheets of my woofer and my tweeter. Is 2200 Hz a sensible LR4 crossover for this pair? Use `crossover_plan_audit` if
> you have the values it needs, ask me for the missing ones, and never go below 800 Hz.

### Expected Outcomes

- Each driver gets only its own range, and the linter fails the file if a tweeter loses its high-pass.
- A gentle downward tilt without a single boost, so the EQ uses no headroom.
- A level match and a delay that you still have to measure: 0.1 ms and -3.0 dB fit no particular speaker.

## Blueprint 5: $350 weekend retrofit

### Room & Acoustic Profile

An ordinary 2-car garage of 6.0 x 5.4 x 2.5 m, with bookshelf speakers from the living room on a shelf.

### Hardware Architecture

| Part | Planning price |
|---|---|
| Bookshelf speakers | $0, you own them |
| Compact class-D amplifier | $90 |
| Used mini-PC or single-board computer | $140 |
| 2-channel USB DAC | $80 |
| Cables and brackets | $40 |
| **Total** | **$350** |

These are rough planning values, not quotes.

### Measured Acoustic Issues

*Illustrative; confirm them with your own sweep.*

- A boomy note near 63 Hz, the second mode of the width.
- Muddy voices near 180 Hz, because the speakers stand against a wall.
- Hard reflections near 3 kHz from bare drywall and concrete.

### Safety-Bounded CamillaDSP Config

| Setting | Value |
|---|---|
| `bookshelf_highpass` | Butterworth, 50 Hz |
| `peq_1` | 63 Hz, Q 4.0, -4.0 dB |
| `peq_2` | 180 Hz, Q 2.0, -3.0 dB |
| `peq_3` | 3000 Hz, Q 1.5, -2.0 dB |
| `output_limiter` | -1.0 dBFS, last |

### Agent/MCP Workflow Prompts

> Check `examples/room-blueprints/05-weekend-350-retrofit.yml` with `dsp_lint_check`, speaker mode stereo, and explain every filter to me in
> one sentence.

> My amplifier is rated 50 W into 8 ohm and 80 W into 4 ohm, with a 4 ohm minimum. My two speakers are 8 ohm, 60 W, 86 dB, one per channel.
> Use `amp_match_evaluate` to tell me whether they fit together.

### Expected Outcomes

- Less boom and clearer voices from speakers you already own. Do not expect deep bass: the high-pass is there to protect small woofers.
- A system that can grow: add a sub and a DAC with more channels, then move to blueprint 1 or 2.
- For a day-by-day plan, see the [first weekend blueprints](FIRST_WEEKEND_BLUEPRINTS.md).

## Deploy a blueprint in 15 minutes

This is the time for the file and its checks. Wiring, measuring and careful first sound come on top.

1. **Pick and copy.** Copy the YAML to a place outside the repository.
2. **Name your hardware.** Replace `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`, and set the sample format and the channel counts.
   The [15-minute quickstart](MIGRATION_AND_15_MIN_QUICKSTART.md) shows how to find your DAC.
3. **Check the copy.** Run the [DSP linter](dsp-linter.md) on it with the options for your speakers, then `camilladsp --check` on the audio host.
4. **Start quietly.** Turn the amplifiers down, test one output at a time, and only then raise the level.

Prefer one folder per system, with its own instructions? See the [starter kits](STARTER_KITS_GUIDE.md).

## Validate your own room config locally

You need Python 3.13 or newer and nothing else. No network, no audio, no writes:

```sh
python3 examples/room-blueprints/validate_blueprints.py
python3 examples/room-blueprints/validate_blueprints.py --blueprint 02-detached-2car-woodshop
python3 examples/room-blueprints/validate_blueprints.py --json
```

The script checks the files in its own folder. For a file anywhere else, use the linter, here for a ported sub on output 2:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config my-garage.yml --speaker-mode 2.1 --ported-sub-channel 2 --port-tuning-hz 30
```

**A pass judges the file.** It does not know your wiring, your drivers or how loud you play.

## Contribute your room blueprint via PR

Is your garage missing here? A blueprint is a good first contribution, and needs no change to the engine:

1. Add your YAML to `examples/room-blueprints/`, with placeholders instead of device names.
2. Declare its outputs in `MANIFEST` in [`validate_blueprints.py`](../examples/room-blueprints/validate_blueprints.py), and run the script until it passes.
3. Add a section here and a row to the [blueprint table](../examples/room-blueprints/README.md), and extend `tests/room_blueprints_kit.py`.
4. Read [CONTRIBUTING](../CONTRIBUTING.md), and open the pull request. Leave out serial numbers, addresses, host names and measurements.

Not ready for a pull request? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your room size, your speakers and what
did not work. Reports of failures help as much as successes.
