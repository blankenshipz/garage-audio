# Phase alignment engine

A subwoofer and its mains play the same notes around the crossover. If one arrives late or is wired the wrong way round, they cancel there: the
kick drum is thin, and turning the subwoofer up only makes it boomy below. **This engine finds the delay and polarity that make both add up, and
prints a CamillaDSP configuration that only cuts.** A tape measure is enough to start. The code is in `garage_audio/phase_alignment_engine.py`
(standard library only).

It is read-only: it opens no audio device, does not use the network, plays nothing and applies nothing. Every JSON report is marked
`"applied": false` and `"live_sound_changed": false`.

**The result is a starting point, not a measurement.** From distances alone it assumes ideal drivers and no room. Confirm it at the seat.

## When to use it

| In the garage or workshop | What the engine does | Where to look |
|---|---|---|
| The subwoofer stands in the corner behind the mains | Delays the mains until both arrive together | [Corner subwoofer](#a-corner-subwoofer-pass) |
| A powered subwoofer whose plate amplifier has a DSP | Counts its latency like distance: 6.5 ms are 2.2 m | [`plate-amp-dsp-latency-sub`](#presets) |
| The subwoofer is miswired, or the crossover slope needs a flip | Finds the inversion together with the delay | [Inverted subwoofer](#a-subwoofer-that-needs-a-polarity-flip-pass) |
| The subwoofer is at the far rear wall, over 20 ms late | Warns, and offers the best setting within the cap | [Far rear subwoofer](#a-subwoofer-too-far-away-warn) |
| Bi-amped mains with a subwoofer (2.1) | Adds a high-pass for the tweeters, and refuses one below 800 Hz | [Your own system](#your-own-system) |

Related pages: the [phase and crossover alignment guide](guides/phase-and-crossover-alignment-guide.md) explains the background, the
[phase advisor](phase-advisor.md) compares any two channels, and the [multi-subwoofer optimizer](multisub-optimizer.md) handles 2 to 4 subwoofers.

## Quickstart

Run every command from the root of the checkout. The outputs are complete and unchanged.

```sh
python3 -m garage_audio.phase_alignment_engine --list-presets; echo "exit $?"
```

```text
Presets:
  standard-21-corner-sub           corner subwoofer 1.4 m behind the mains, LR4 at 80 Hz
  plate-amp-dsp-latency-sub        subwoofer next to the mains with 6.5 ms of DSP latency in its plate amplifier
  inverted-sub-polarity-fix        LR2 at 80 Hz without the polarity flip it needs, subwoofer 0.35 m behind the mains
  far-rear-sub-over-20ms           subwoofer 8 m behind the mains, more than the 20 ms of delay that can be stored
  mismatched-slopes-residual-dip   BW2 mains with an LR4 subwoofer, and a delay from the tape measure alone (3.2 m = 9.33 ms)
  negative-delay-refused           a request for -2.5 ms, which would need the future
  delay-over-20ms-refused          a request to store 25 ms
  unsafe-limiter-and-playcap       limiter at 0 dBFS and a play cap of 300 min
exit 0
```

### A corner subwoofer: PASS

```sh
python3 -m garage_audio.phase_alignment_engine --preset standard-21-corner-sub; echo "exit $?"
```

```text
Phase alignment: PASS (standard-21-corner-sub)
  Crossover          80 Hz, mains LR4, subwoofer LR4, stereo_21, synthesized
  Arrival            mains 7.58 ms, subwoofer 11.66 ms, difference +4.08 ms
  Before             dip 6.81 dB at 91.1 Hz, phase -117.6 degrees at the crossover
  Recommended        4.082 ms on the mains
  After              dip 0.00 dB, phase +0.0 degrees, +6.81 dB better
  DSP linter         pass
Checks:
  [PASS] ALIGNMENT_OK: With 4.082 ms on the mains the deepest dip goes from 6.81 to 0.00 dB.
  [PASS] SAFETY_LIMITS_OK: Delay, limiter, gains, measurement levels and play cap are within the safe bounds.
  [PASS] DSP_LINT_OK: The DSP linter found nothing in the configuration.
Assumptions:
  - Synthesized legs are ideal: the roll-off and phase of the real drivers, boxes and room are not in them. Measure at the seat to confirm.
  - One seat is judged. At another seat the distances and so the best delay differ.
  - A ported subwoofer needs a subsonic high-pass as well. It is not in this configuration.
Read-only: nothing was changed and no sound was played. Check the channel order and start with the amplifiers turned down before you use a configuration.
exit 0
```

- **Arrival** is distance divided by the speed of sound, plus latency. A positive difference means that the subwoofer is late.
- **Before** and **After** show the deepest dip below a perfect in-phase sum, from half to twice the crossover frequency.
- **Recommended** goes to the leg that arrives first. The late one cannot be made earlier.

### A subwoofer that needs a polarity flip: PASS

```sh
python3 -m garage_audio.phase_alignment_engine --preset inverted-sub-polarity-fix; echo "exit $?"
```

```text
Phase alignment: PASS (inverted-sub-polarity-fix)
  Crossover          80 Hz, mains LR2, subwoofer LR2, stereo_21, synthesized
  Arrival            mains 8.75 ms, subwoofer 9.77 ms, difference +1.02 ms
  Before             dip 12.18 dB at 75.51 Hz, phase +150.6 degrees at the crossover
  Recommended        1.020 ms on the mains and an inverted subwoofer
  After              dip 0.00 dB, phase +0.0 degrees, +12.18 dB better
  DSP linter         pass
Checks:
  [PASS] ALIGNMENT_OK: With 1.020 ms on the mains and an inverted subwoofer the deepest dip goes from 12.18 to 0.00 dB.
  [PASS] SAFETY_LIMITS_OK: Delay, limiter, gains, measurement levels and play cap are within the safe bounds.
  [PASS] DSP_LINT_OK: The DSP linter found nothing in the configuration.
Assumptions:
  - Synthesized legs are ideal: the roll-off and phase of the real drivers, boxes and room are not in them. Measure at the seat to confirm.
  - One seat is judged. At another seat the distances and so the best delay differ.
  - A ported subwoofer needs a subsonic high-pass as well. It is not in this configuration.
Read-only: nothing was changed and no sound was played. Check the channel order and start with the amplifiers turned down before you use a configuration.
exit 0
```

LR2 filters are 180 degrees apart at every frequency, so one leg has to be inverted. A subwoofer with swapped wires is found in the same way: set
`"sub_polarity": -1` in [your own values](#your-own-system). Use the inversion in the DSP **or** swap the wires, not both.

### A subwoofer too far away: WARN

```sh
python3 -m garage_audio.phase_alignment_engine --preset far-rear-sub-over-20ms; echo "exit $?"
```

```text
Phase alignment: WARN (far-rear-sub-over-20ms)
  Crossover          80 Hz, mains LR4, subwoofer LR4, stereo_21, synthesized
  Arrival            mains 5.83 ms, subwoofer 29.15 ms, difference +23.32 ms
  Before             dip 8.32 dB at 66.31 Hz, phase +48.3 degrees at the crossover
  Recommended        17.822 ms on the mains and an inverted subwoofer
  After              dip 0.98 dB, phase +21.6 degrees, +7.34 dB better
  DSP linter         pass
Checks:
  [PASS] ALIGNMENT_OK: With 17.822 ms on the mains and an inverted subwoofer the deepest dip goes from 8.32 to 0.98 dB.
  [WARN] PHYSICAL_DELAY_EXCEEDS_20MS_WARN: The subwoofer arrives 23.32 ms after the mains, more than the 20 ms that can be stored. The delay stays within the cap, so transients are not aligned.
  [PASS] SAFETY_LIMITS_OK: Delay, limiter, gains, measurement levels and play cap are within the safe bounds.
  [PASS] DSP_LINT_OK: The DSP linter found nothing in the configuration.
Recommendations:
  - Move the subwoofer closer or the mains further away, or remove latency from the subwoofer.
Assumptions:
  - Synthesized legs are ideal: the roll-off and phase of the real drivers, boxes and room are not in them. Measure at the seat to confirm.
  - One seat is judged. At another seat the distances and so the best delay differ.
  - A ported subwoofer needs a subsonic high-pass as well. It is not in this configuration.
Read-only: nothing was changed and no sound was played. Check the channel order and start with the amplifiers turned down before you use a configuration.
exit 0
```

The dip is nearly gone, but only because the inverted wave fits again a part of a cycle later. A kick drum still arrives twice. Move the subwoofer if you can.

### A negative delay: FAIL

```sh
python3 -m garage_audio.phase_alignment_engine --preset negative-delay-refused; echo "exit $?"
```

```text
Phase alignment: FAIL (negative-delay-refused)
  Crossover          80 Hz, mains LR4, subwoofer LR4, stereo_21, synthesized
  Arrival            mains 8.75 ms, subwoofer 10.20 ms, difference +1.46 ms
  Before             dip 0.77 dB at 102.3 Hz, phase -42.0 degrees at the crossover
  Recommended        1.458 ms on the mains
  After              dip 0.00 dB, phase +0.0 degrees, +0.77 dB better
  DSP linter         not run, nothing to load
Checks:
  [FAIL] NEGATIVE_DELAY_FORBIDDEN: The requested delay of -2.5 ms is negative.
  [PASS] ALIGNMENT_OK: With 1.458 ms on the mains the deepest dip goes from 0.77 to 0.00 dB.
Recommendations:
  - Delay the other leg instead: a delay cannot be negative.
Assumptions:
  - Synthesized legs are ideal: the roll-off and phase of the real drivers, boxes and room are not in them. Measure at the seat to confirm.
  - One seat is judged. At another seat the distances and so the best delay differ.
  - A ported subwoofer needs a subsonic high-pass as well. It is not in this configuration.
Read-only: nothing was changed and no sound was played. Check the channel order and start with the amplifiers turned down before you use a configuration.
exit 1
```

The recommendation is still calculated, but there is no configuration to load.

### The CamillaDSP configuration

```sh
python3 -m garage_audio.phase_alignment_engine --preset standard-21-corner-sub --emit-yaml
```

```yaml
# Subwoofer alignment (standard-21-corner-sub): PASS, 4.082 ms on the mains
# Replace the device placeholders. Read-only: nothing was changed and no sound was played. Check the channel order and start with the amplifiers turned down before you use a configuration.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 3
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
mixers:
  route:
    channels:
      in: 2
      out: 3
    labels: ["main L", "main R", sub]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
            inverted: false
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
            inverted: false
      - dest: 2
        sources:
          - channel: 0
            gain: -6.0206
            inverted: false
          - channel: 1
            gain: -6.0206
            inverted: false
filters:
  headroom:
    type: Gain
    parameters:
      gain: -3.0
      inverted: false
      scale: dB
  main_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 80.0
      order: 4
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  main_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      scale: dB
  sub_trim:
    type: Gain
    parameters:
      gain: 0.0
      inverted: false
      scale: dB
  main_delay:
    type: Delay
    parameters:
      delay: 4.082
      unit: ms
      subsample: true
  final_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Mixer
    name: route
  - type: Filter
    channels: [0, 1]
    names: [headroom, main_highpass, main_trim, main_delay, final_limiter]
  - type: Filter
    channels: [2]
    names: [headroom, sub_lowpass, sub_trim, final_limiter]
```

The exit status is 0. For a FAIL, `--emit-yaml` prints only a comment that starts with `# Refused` and exits with 1.

## Presets

| Preset | Verdict | Exit | Codes |
|---|---|---|---|
| `standard-21-corner-sub` | PASS | 0 | |
| `plate-amp-dsp-latency-sub` | PASS | 0 | |
| `inverted-sub-polarity-fix` | PASS | 0 | |
| `far-rear-sub-over-20ms` | WARN | 0 | `PHYSICAL_DELAY_EXCEEDS_20MS_WARN` |
| `mismatched-slopes-residual-dip` | WARN | 0 | `PHASE_CANCELLATION_WARN` |
| `negative-delay-refused` | FAIL | 1 | `NEGATIVE_DELAY_FORBIDDEN` |
| `delay-over-20ms-refused` | FAIL | 1 | `DELAY_CAP_EXCEEDED` |
| `unsafe-limiter-and-playcap` | FAIL | 1 | `UNSAFE_LIMITER_CEILING`, `PLAY_CAP_EXCEEDED` |

Exit status 2 means that a value or an argument is not usable. `--all` runs every preset and exits with 1, because three of them fail on purpose. The
status stays the same if the output is piped into something like `head` that stops reading early; use `set -o pipefail` or `${PIPESTATUS[0]}` to see it.

## Your own system

Put your values into a JSON file, here `setup.json`. This one has bi-amped mains and a subwoofer:

```json
{
  "main_distance_m": 2.4,
  "sub_distance_m": 3.9,
  "sub_dsp_latency_ms": 0,
  "crossover_hz": 80,
  "filter_type": "LR4",
  "topology": "biamp_21",
  "tweeter_hpf_hz": 2500
}
```

```sh
python3 -m garage_audio.phase_alignment_engine --input setup.json
```

- Measure the distances from the seat to each speaker. The latency of a plate amplifier is in its data sheet or comes from a measurement.
- Leave out `topology` and `tweeter_hpf_hz` for ordinary mains. For bi-amped ones take the crossover frequency from the data sheet of the tweeter.
- `requested_delay_ms` checks a delay that you already have. A `preset` in the file is a base that the other fields change.
- With measured phase, give `freqs_hz`, `main_mag_db`, `main_phase_deg`, `sub_mag_db` and `sub_phase_deg` instead of the distances. Measure both legs with
  one time reference and with the crossover filters in place.

From Python, `evaluate_phase_alignment(...)` takes the same fields and returns the report; `to_dict()` is the JSON.

## Safety invariants

| Rule | Limit | Code |
|---|---|---|
| **Delay** | 0.0 to 20.0 ms | `NEGATIVE_DELAY_FORBIDDEN`, `DELAY_CAP_EXCEEDED` |
| **Limiter**, last on every output | -12.0 to -0.1 dBFS | `UNSAFE_LIMITER_CEILING` |
| **Cuts only**: headroom, trims, PEQ and mixer | 0 dB or less, checked by `assert_cut_only()` | `POSITIVE_BOOST_FORBIDDEN` |
| **Measurement levels** | Sweep at most -12 dBFS, identify at most -20 dBFS | `UNSAFE_MEASUREMENT_LEVEL` |
| **Tweeter high-pass** with `biamp_21` | At least 800 Hz | `UNPROTECTED_TWEETER_HPF` |
| **Play cap** | At most 240 min | `PLAY_CAP_EXCEEDED` |

- **A value beyond a limit is refused, never corrected.** The verdict is FAIL, the exit status 1, and there is no configuration.
- **NaN, infinities, booleans and text are no numbers.** They are refused with exit status 2.
- **Measurement levels and play cap are only checked as numbers.** The engine plays nothing and stops no music.

These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

## Deploy with CamillaDSP

1. **Save the configuration as JSON.** The DSP linter reads only JSON, and CamillaDSP takes it too, because JSON is also valid YAML:

   ```sh
   python3 -m garage_audio.phase_alignment_engine --input setup.json --json > report.json &&
     python3 -c 'import json, sys; json.dump(json.load(sys.stdin)["camilladsp_config"], sys.stdout, indent=2)' < report.json > aligned.json
   ```

2. **Replace the devices.** Put your own names in place of `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER`, and check the sample rate, format and
   number of channels. Do not commit the result: device names belong to your host.
3. **Check the outputs.** With `stereo_21` they are main L, main R and subwoofer. With `biamp_21` they are woofer L and R, tweeter L and R, and subwoofer.
   A tweeter on the wrong output gets bass and can fail at once.
4. **Lint the edited file** with the [DSP linter](dsp-linter.md), and go on only with exit status 0 and without `PLACEHOLDER` in the file:

   ```sh
   python3 -m garage_audio.cli lint-dsp check aligned.json --speaker-mode biamp --tweeter-channel "tweeter L" --tweeter-channel "tweeter R"
   ```

   For `stereo_21` use `--speaker-mode 2.1` without the tweeters. Use this command and not `python3 -m garage_audio.dsp_linter`, which has no command
   line: it prints nothing and exits with 0. From Python the same check is `garage_audio.dsp_linter.lint_dsp_config(config)`.
5. **Check the devices** with `camilladsp --check aligned.json`.
6. **Start quietly.** Turn the amplifiers down, load the configuration, and confirm each output before you turn up.
7. **Measure at the seat** with the [measurement workflow](measurement-workflow.md). If the level at the crossover rises when you flip the
   polarity of the subwoofer, the alignment is not right yet.

## Limits

- **One seat.** At another seat the distances differ, and so does the best delay.
- **Ideal legs.** Drivers, boxes and room add phase of their own. A subwoofer near its lower limit or a ported one can need another delay than calculated.
- **No subsonic high-pass.** A ported subwoofer needs one, and it is not in this configuration. Add it with the
  [crossover advisor](crossover-advisor.md) and lint with `--ported-sub-channel` and `--port-tuning-hz`.
- **A dip is not always phase.** If both legs are weak at a frequency, or the room cancels it, no delay helps, and no boost either.
