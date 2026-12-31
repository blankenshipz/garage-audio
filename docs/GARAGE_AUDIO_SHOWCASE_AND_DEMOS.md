# Garage Audio showcase: a 30-second tour without hardware

See what Garage Audio does before you buy anything. One command runs five of its real engines on example garages: it tames a boomy corner,
aligns two subwoofers, answers an AI agent, counts a noise dose and checks a speaker configuration.

You need git and Python 3.13 or newer on Linux. There is nothing to install and no account.

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/interactive-demos/tour.py
```

The last line is `PASS: 5 of 5 stages passed.` The tour plays no sound, writes no file and applies nothing. The options are in the
[README of the tour](../examples/interactive-demos/README.md).

**On this page:** [the five stages](#the-five-stages) · [verify it](#verify-it-yourself) · [safety](#how-speakers-ears-and-agents-stay-safe) ·
[what it does not prove](#what-the-tour-does-not-prove) · [your next step](#your-next-step)

## The five stages

The output below is copied from that command. The rooms are examples and the results are calculated, not measured.

### 1. Tame a boomy corner

```text
[1/5] Tame a boomy corner  (garage_audio.baffle_step_boundary_engine)
  A bookshelf speaker on a shelf in the corner: why is it boomy?
  Baffle step at 575 Hz; walls and shelf add +8.8 dB of bass at 40 Hz
  Suggested cut: Lowshelf 258 Hz -8.8 dB (low-frequency lift of the boundaries)
  Suggested cut: Peaking 132 Hz -3.0 dB (first peak of ceiling)
  REFUSED: boost a wall null by +6 dB -> verdict FAIL, no configuration made
  PASS: 5 of 5 checks
```

Walls and shelves close to a speaker lift its bass. The engine works out how much, and suggests cuts only. A hole in the bass from a wall
reflection cannot be filled with a boost, so the request for +6 dB gets no configuration. More:
[baffle step and boundary engine](baffle-step-boundary-engine.md).

### 2. Even bass at every seat

```text
[2/5] Even bass at every seat  (garage_audio.multisub_optimizer_engine)
  Two mismatched subwoofer spots, 5 listening places, one long garage
  Deepest bass hole at any seat: 37.6 dB -> 17.4 dB (predicted)
  Seat-to-seat spread:           6.4 dB -> 5.3 dB (predicted)
  front_corner: delay 11.05 ms, trim +0.0 dB, polarity normal
  back_door: delay 0.00 ms, trim -1.5 dB, polarity inverted
  REFUSED: delay a sub by 25 ms -> verdict FAIL, no configuration made
  REFUSED: boost a sub by +3 dB -> verdict FAIL, no configuration made
  PASS: 6 of 6 checks
```

The optimizer searches delay, polarity and level of each sub. Here the deepest hole becomes much shallower, while the spread between the
seats improves only a little: this garage stays a difficult room, and the tour does not hide it. More:
[multi-sub optimizer engine](multisub-optimizer-engine.md).

### 3. Keep an AI agent on a leash

```text
[3/5] Keep an AI agent on a leash  (garage_audio.agent_policy_engine)
  An AI agent asks to change the sound. The policy engine answers:
  Bi-amp tuning in 4 steps -> ALLOW_DIRECT, with 4 rollback actions ready
  Limiter and 5 hours of music -> CLAMP_AND_ALLOW
    set_limiter.ceiling_dbfs: -15 -> -12
    start_playback.duration_min: 300 -> 240
  REFUSED: boost 60 Hz by +3.5 dB -> BLOCK_HARD_SAFETY (POSITIVE_GAIN)
  REFUSED: bi-amp with the tweeter high-pass at 500 Hz -> BLOCK_HARD_SAFETY (IDENTIFY_TWEETER_UNPROTECTED, TWEETER_HIGHPASS_UNSAFE)
  REFUSED: restart forever and play for 6 hours -> BLOCK_HARD_SAFETY (PLAY_CAP, RESTART_POLICY)
  PASS: 7 of 7 checks
```

There are three answers. A safe change is allowed and comes with its way back. A number slightly out of range can be moved to its limit.
Anything that breaks a hard limit blocks the whole batch. More: [agent policy engine](agent-policy-engine.md).

### 4. Protect your ears

```text
[4/5] Protect your ears  (garage_audio.listening_fatigue_hearing_engine)
  A 3-hour garage party with a peak hour at 92 dBA: how much can ears take?
  NIOSH noise dose: 85 % of a day -> WARN
  Music at 86.0 dBA or less would keep it to half of the daily limit
  Relief EQ: Highshelf 8000 Hz -1.5 dB, Lowshelf 100 Hz -3.0 dB
  FLAGGED: 3 hours of music at 104 dBA -> verdict FAIL, 31 times the daily limit
  PASS: 5 of 5 checks
```

The NIOSH limit is 85 dBA for eight hours, and every 3 dB more halves the time. The party is still below the limit, but close enough for a
warning. This is an estimate from stated levels and no medical advice. More:
[listening fatigue and hearing engine](listening-fatigue-hearing-engine.md).

### 5. Lint before you listen

```text
[5/5] Lint before you listen  (garage_audio.dsp_linter)
  The last gate: a bi-amped CamillaDSP configuration, read before a speaker ever sees it
  Linter verdict: pass; highest gain on any output +0.0 dB
  Tweeter output at 100 Hz: -112 dB, so almost no bass reaches it
  FLAGGED: +6 dB bass boost -> verdict fail (cut_only)
  FLAGGED: tweeter limiter removed -> verdict fail (limiter)
  FLAGGED: tweeter high-pass at 300 Hz -> verdict fail (tweeter_highpass)
  PASS: 7 of 7 checks
```

The linter follows every path through a CamillaDSP configuration. The tour breaks a good configuration in three ways, and the linter names
the right reason each time. More: [DSP linter](dsp-linter.md).

## Verify it yourself

```console
$ python3 examples/interactive-demos/tour.py --verify
PASS  stage 1: Tame a boomy corner
PASS  stage 2: Even bass at every seat
PASS  stage 3: Keep an AI agent on a leash
PASS  stage 4: Protect your ears
PASS  stage 5: Lint before you listen
PASS  the audit catches unsafe configurations
PASS  finished within 30 s
VERIFIED: every stage exits cleanly and stays within the safety limits.
```

This runs every stage twice in separate processes, compares the results, and audits the configurations with limits of its own. The exit
status is 1 if anything fails, so it also works in CI. For scripts, add `--json`.

## How speakers, ears and agents stay safe

| Risk | Limit | Seen in stage |
|---|---|---|
| EQ boost overloads an amplifier or driver | Cuts only, 0 dB at most | 1, 2, 3, 5 |
| Peaks reach the speakers | A limiter at the end of every output, -12 to -0.1 dBFS | 1, 2, 3, 4, 5 |
| Bass destroys a bi-amped tweeter | High-pass at 800 Hz or above | 3, 5 |
| A wrong delay | 0 to 20 ms | 2, 4 |
| Music that never stops | At most 240 minutes of playback, no automatic restart | 3 |
| Too loud for too long | Warning from half of the NIOSH dose, fail at the full dose | 4 |

An agent gets no exception from these limits: asking the policy engine again, or allowing it to clamp numbers, does not get a boost through.
The engines in the tour only calculate and judge. How the running system enforces its protection, and what remains your job, is in the
[speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md). To connect an agent, start with the
[agent integration guide](AGENT_INTEGRATION_GUIDE.md).

## What the tour does not prove

- It does not know your room, speakers or amplifier. Measure before you use a cut, and start with the amplifiers turned down.
- The example configurations have placeholder device names and are not made for your system.
- No software limit replaces the right wiring, a safe amplifier gain and hearing protection beside loud tools.

## Your next step

**Try more, still without hardware**

- [Try Garage Audio in 5 minutes](TRY_WITHOUT_HARDWARE.md): room correction on three synthetic rooms, and an agent over MCP.
- [Agent workflow examples](AGENT_WORKFLOW_EXAMPLES.md): complete tool-call sequences to read and check.

**Build it**

- [Starter kits](STARTER_KITS_GUIDE.md) and the [hardware buyer's guide](HARDWARE_BUYERS_GUIDE.md): what to buy.
- [From zero to calibrated](ZERO_TO_CALIBRATED_WALKTHROUGH.md): the way to a tuned system.

**Make it better for the next garage**

- **Did the tour fail or confuse you?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the output of `--verify` and your Python version.
- **Is your garage different?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with its size, speakers and problem; it may become the next example.
- **Did you build one?** Fill in the [community showcase template](COMMUNITY_SHOWCASE_TEMPLATE.md) and share it.
- **Can you improve a stage or a page?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls). Small ones are welcome, and
  [CONTRIBUTING.md](../CONTRIBUTING.md) says how to start.
- **Did it help?** Star the [repository](https://github.com/blankenshipz/garage-audio), so that others find it.
