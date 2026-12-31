# Try Garage Audio in 5 Minutes (No Hardware Required)

See what Garage Audio does to a boomy garage, a lopsided woodshop and a home gym with two fighting subs, before you buy a
USB DAC or a measurement microphone. The rooms are synthetic. The planners and safety checks are the real ones.

You need git and Python 3.13 or newer on Linux. Nobody has reported a run on macOS, and native Windows does not work,
because some modules use Unix-only file locking; use WSL there. Everything on this page up to
[step 3](#3-connect-an-ai-agent-via-mcp) needs only the standard library: no `pip install`, account or root access.

```sh
git clone https://github.com/blankenshipz/garage-audio.git
cd garage-audio
python3 examples/room-calibration-demos/run_calibration_demo.py
```

The last line is `PASS: 3 demos and every speaker-safety check.`, with exit status 0. Any failure exits with 1. The demo
plays nothing, writes no file and applies nothing.

## What you just saw

The outputs below are copied from that command. "After" is always a **prediction** by the planner, not a measurement.

### Bare two-car garage: one note booms

```text
[1] Bare two-car garage: 48 Hz boom, slap echo and a 220 Hz notch
  Room 7.15 x 5.6 x 2.6 m, synthetic data
  Diagnosis:
     48.0 Hz  +11.1 dB  room_mode_peak
    220.0 Hz   -9.8 dB  sbir_null  (do not boost)
  Cut-only EQ plan, 30 to 300 Hz:
    cut   48.0 Hz  -11.20 dB  Q 5.46
    cut   96.0 Hz   -3.09 dB  Q 7.71
    cut  128.1 Hz   -1.96 dB  Q 7.66
  Before -> after (predicted):
    Boom at 48 Hz      +11.2 ->   +0.0 dB
    Dip at 220 Hz       -9.7 ->   -9.8 dB
    Slap echo           -9.3 ->   -9.3 dB, 27.5 ms after the direct sound
  EQ fixes the boom only. The dip is a cancellation: move the speaker away from its 0.39 m wall distance.
  The echo is late sound: put absorption or full shelves on the rear wall.
  Compiled and linted: PASS, highest output gain -6.0 dB, limiter at -1.0 dBFS
```

- **The boom is fixable with EQ.** 48 Hz is a room mode, so energy piles up there. A narrow cut takes it down.
- **The dip at 220 Hz is not.** The reflection from the front wall cancels the direct sound. A boost raises both, so the
  dip stays and the driver works harder. Move the speaker instead.
- **Neither is the slap echo.** It arrives 27.5 ms late, and EQ changes tone, not arrival time. The rear wall needs
  absorption or something that scatters the sound.

### Woodshop: a corner on one side, an open bay on the other

```text
[2] Woodshop: left speaker in a corner, right speaker beside an open bay
  Room 8 x 6 x 3 m, synthetic data
  Left, corner, 0.3 m from two walls:
    cut   60.5 Hz  -10.40 dB  Q 0.91
    cut  128.1 Hz   -3.00 dB  Q 4.72
    cut   32.0 Hz   -1.76 dB  Q 5.60
  Right, open bay, no side wall within 3 m:
    cut   57.1 Hz   -2.90 dB  Q 4.61
  Before -> after (predicted):
    Left highest peak              +10.4 ->  +0.3 dB
    Right highest peak              +2.9 ->  +0.3 dB
    Left/right gap, 40 to 200 Hz     5.7 ->   1.1 dB
  Each speaker gets its own cuts. The corner bass is lowered; the open-bay side is never boosted to match.
  Compiled and linted: PASS, highest output gain -6.0 dB, limiter at -1.0 dBFS
```

The corner lifts the bass of the left speaker, which pulls the sound to that side. Both speakers are compared with one
shared reference level, and the louder one comes down. The quieter one is not pushed up.

### Home gym: two subs that cancel each other

```text
[3] Home gym: two subs that fight each other
  Room 7 x 5.5 x 2.6 m, synthetic data
  Alignment plan:
    front_left_sub  delay  3.90 ms  normal    trim +0.00 dB
    rear_right_sub  delay  0.00 ms  inverted  trim +0.00 dB
  Before -> after (predicted, 20 to 120 Hz):
    Difference between seats      2.5 ->   0.6 dB
    Unevenness over frequency     4.7 ->   4.1 dB
    Highest minus lowest level   27.9 ->  19.3 dB
  Average level changes by -2.6 dB: the plan prefers even bass to loud bass.
  Delay and polarity repair the timing. They do not remove a room mode or fill every null.
  Compiled and linted: PASS, highest output gain -6.0 dB, limiter at -1.0 dBFS
```

The file gives the rear sub reversed polarity and 4 ms of extra latency. The optimizer is not told, and answers with an
inverted rear sub and 3.90 ms of delay on the front one. The bass becomes more alike at both seats and, on average, a
little quieter.

### The limits that protect your speakers

```text
Speaker-safety limits, each tested with the code that enforces or validates it:
                                 accepted     refused
  EQ gain, cut-only, dB          -12, 0       0.1, 3
  Limiter ceiling, dBFS          -12, -0.1    -12.1, 0, none
  Measurement sweep, dBFS        -12          -11.9, 0
  Speaker-identify tone, dBFS    -20          -19.9, -12
  Bi-amp tweeter high-pass, Hz   800, 2200    799, 100
  Subwoofer delay, ms            0, 20        -0.1, 20.1
  Play time of a scene, min      240          241

A safe bi-amp configuration, then the same one damaged in three ways:
  Compiled and linted: PASS, highest output gain -6.0 dB, limiter at -1.0 dBFS
  +3 dB gain            FAIL: Output 0: the chain reaches +3.00 dB at 2.4e+04 Hz; the limit is 0 dB.
  no limiter            FAIL: Output 0 has no limiter.
  no tweeter high-pass  FAIL: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
```

Each value goes to the function that validates it in Garage Audio. Values on the limit are accepted, values just past it
are refused, never quietly adjusted. [Architecture and speaker safety](guides/architecture-and-safety.md) says where each
limit is enforced on a real system.

## Use the command line on the same file

The first demo file is also valid input for the `garage-audio` command. From a checkout, run it as a module.

What are the peaks and dips?

```sh
python3 -m garage_audio.cli room-modes classify --length 7.15 --width 5.6 --height 2.6 \
  --front-wall 0.39 --measurement examples/room-calibration-demos/01-bare-two-car-garage-boom.json
```

```text
2 clear peaks or dips found. Nothing was applied.
      48.0 Hz   +11.1 dB  room_mode_peak  -> cut_only_peq_candidate
      The axial mode (2,0,0), predicted at 47.97 Hz, probably stores energy here. Try moving the listener or sub first; what remains may be lowered with a narrow cut. Cuts only.
     220.0 Hz    -9.8 dB  sbir_null  -> reposition_only (do not boost)
      The reflection from the front wall at 0.39 m probably cancels the direct sound (predicted at 219.87 Hz). Change that distance. Do not boost: the reflection rises with the direct sound, so only heat, excursion and distortion increase.
Note: Room modes were matched only up to the Schroeder frequency, 138.61 Hz; above it they overlap.
Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or listener. Correct peaks with cuts only.
```

What would a cut-only EQ do?

```sh
python3 -m garage_audio.cli target synthesize --target flat-reference --max-freq 300 \
  --measurement examples/room-calibration-demos/01-bare-two-car-garage-boom.json
```

```text
Cut-only plan for flat-reference: 3 bands. Nothing was applied.
       48.0 Hz  -11.20 dB  Q 5.46
       96.0 Hz   -3.09 dB  Q 7.71
      128.1 Hz   -1.96 dB  Q 7.66
RMS error 3.48 -> 2.20 dB, highest peak +11.20 -> +0.63 dB (predicted).
```

To use your own room, replace `freqs_hz` and `db` in a copy of the file, and give your own dimensions.

## Where to go next

### 1. Run the zero-hardware demos on your laptop

Done. The [demo README](../examples/room-calibration-demos/README.md) describes the files and what to change in them.

### 2. Lint your first CamillaDSP YAML

Start with an example profile, then give `--config` your own file. Name the outputs that feed a tweeter: the linter cannot
see your wiring, and skips that check if you do not.

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config examples/dsp-profiles/active-biamp-dual-sub.yml \
  --speaker-mode biamp --tweeter-channel 0 --tweeter-channel 1
```

```text
DSP Config Audit: file examples/dsp-profiles/active-biamp-dual-sub.yml (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 1 (tweeter_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 2 (woofer_left): peak -0.05 dB at 440.6 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 3 (woofer_right): peak -0.05 dB at 440.6 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 4 (sub_1): peak -1.73 dB at 48.84 Hz, limiter -0.5 dBFS, high-pass 28 Hz
  Output 5 (sub_2): peak -0.94 dB at 38.46 Hz, limiter -0.5 dBFS, high-pass 28 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
```

An unsafe one exits with status 1:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --preset missing-tweeter-hpf-fail
```

```text
DSP Config Audit: preset missing-tweeter-hpf-fail
UNSAFE example: active tweeters without a high-pass

CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 1 Hz, limiter -0.5 dBFS
  Output 1 (tweeter_right): peak +0.00 dB at 1 Hz, limiter -0.5 dBFS
  Output 2 (woofer_left): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
  Output 3 (woofer_right): peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
Verdict: FAIL
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  fail     tweeter_highpass
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Violation: Output 0 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Violation: Output 1 feeds a tweeter and has no high-pass on every way to it; at least 800 Hz is needed.
Recommended:
  - Give every tweeter a high-pass at or above the floor, after the last mixer.
Read-only: nothing was changed and no sound was played.
```

A pass is about the configuration only. It is not a permission to play loud. More in the
[linting guide](guides/camilladsp-safety-linting-guide.md).

### 3. Connect an AI agent via MCP

Checking a configuration of the ops MCP server still needs no packages:

```sh
python3 -m garage_audio.ops_mcp --config config/ops-mcp.example.json --check-config | head -n 5
```

```text
{
  "source": "config/ops-mcp.example.json",
  "allow_write": true,
  "allow_playback": true,
  "require_approval": false,
```

**The example allows writes and playback.** For a first try, set `allow_write`, `allow_playback` and `allow_measure` to
`false`. The agent can still use the planners. Serving MCP needs the pinned packages of `requirements.lock`, including the
MCP SDK, in a virtual environment. [Set up your MCP client](guides/mcp-client-setup.md) has the steps for Claude Desktop,
Claude Code and Cursor.

### 4. Deploy to a Raspberry Pi or Linux box with a USB DAC and UMIK-1

This is the step that needs hardware, and it is not plug and play:

- **Linux on x86-64** is what the project runs on. The full stack is still
  [a porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job).
- **Raspberry Pi (arm64) is not supported yet** by the full stack. A Pi that already runs CamillaDSP is a place to try the
  linter and planners. Porting reports are very welcome.
- **The DAC and microphone:** read [DAC and microphone compatibility](guides/dac-and-mic-compatibility.md) before you buy.
  Measuring with a calibrated USB microphone such as the UMIK-1 is implemented, but unverified on real hardware.
- **Before the first power-on:** follow [hardware wiring and safety](guides/hardware-wiring-and-safety.md) and the
  [commissioning runbook](guides/commissioning-runbook.md).

## Help the next garage

Garage Audio began in one garage, and nobody has reported a second installation yet. Yours would count.

- **Did the demo fail, or was something unclear?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the command, its output and your Python version.
- **Do you have a real room?** [Tell us about it](https://github.com/blankenshipz/garage-audio/issues): dimensions, speaker positions and what sounds wrong. Remove
  anything private first.
- **Do you want to add a room, a DSP profile or a fix?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls). A new demo is one JSON file and one
  function in the runner. [CONTRIBUTING](../CONTRIBUTING.md) explains how.
