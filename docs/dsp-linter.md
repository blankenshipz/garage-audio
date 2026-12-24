# DSP linter

`garage-audio lint-dsp` checks a CamillaDSP configuration for what can damage a speaker: boosts, unstable filters, and a
missing limiter or high-pass. It also shows the frequency response of every output, and says what changes between two
configurations. The code is in `garage_audio/dsp_linter.py` (standard library only).

The same checks are available as a [command with JSON input](#command-with-json-input), `garage-audio dsp-linter`, as
[operations of the agent harness](#agent-harness), as [ops MCP tools](#ops-mcp-tools) and [from Python](#from-python).

**The safety rule: only cut, and end every output with a limiter.** A chain that gets above 0 dB at any frequency fails.
So does everything that cannot be evaluated.

It is read-only: it plays nothing, reads no device, writes nothing and applies nothing. Every report is marked
`"applied": false` and `"live_sound_changed": false`.

**A pass is not a permission to play loud.** The linter knows the configuration, not your speakers, the amplifier or the
volume. See [what is not covered](#what-is-not-covered).

To work out the ceiling of a limiter and the high-pass a driver needs, see the [limiter advisor](limiter-advisor.md); for
the levels from the DAC to the amplifier, [gain staging](gain-staging.md); for a crossover, the
[crossover advisor](crossover-advisor.md).

## Quick start

```sh
garage-audio lint-dsp check active.json --speaker-mode biamp --tweeter-channel tweeter
garage-audio lint-dsp response active.json --frequencies-hz 100 --frequencies-hz 2000
garage-audio lint-dsp diff active.json new.json --tweeter-channel tweeter
```

[Worked examples](#worked-examples) shows `active.json` and `new.json`.

## Input

A configuration is a **JSON** object as CamillaDSP 4 reads it, with `devices`, `filters`, `mixers` and `pipeline`, or
`{"config": {...}}` around it. CamillaDSP itself also reads YAML; convert such a file to JSON first. A file can have up to
1 MiB, and `-` reads the standard input.

- **Name the speakers.** The linter cannot see what is connected. Without `--tweeter-channel` and `--ported-sub-channel`
  it does not check the high-pass of a tweeter or a ported subwoofer, and says `skipped`.
- A channel is the number of an output **from 0**, or its label in the last mixer. Digits are always a number.
- `devices.samplerate` wins over `--sample-rate`. `sample_rate_source` in the report says which was used.
- The number of input channels comes from `devices.capture.channels`, otherwise from what the pipeline needs.

## Commands

| Action | What it does |
|---|---|
| `check` | Judges one configuration |
| `response` | Magnitude and phase of every output |
| `diff` | Compares two configurations, `BEFORE` and `AFTER`, and judges the new one |

| Option | Action | Meaning |
|---|---|---|
| `CONFIG` or `--config PATH` | `check`, `response` | The configuration. Exactly one of them |
| `--sample-rate HZ` | All | Only for a configuration without `devices.samplerate`, 8000 to 768000. Default: 48000 |
| `--speaker-mode NAME` | `check`, `diff` | `stereo`, `2.1`, `2.2` or `biamp`. Only `biamp` changes a check: it requires the high-pass of the tweeters |
| `--tweeter-channel CHANNEL` | `check`, `diff` | Output that feeds a tweeter; can be repeated |
| `--tweeter-hpf-floor HZ` | `check`, `diff` | Lowest allowed high-pass of a tweeter, 800 to 20000. Default: 800 |
| `--ported-sub-channel CHANNEL` | `check`, `diff` | Output that feeds a ported subwoofer; can be repeated. Needs `--port-tuning-hz` |
| `--port-tuning-hz HZ` | `check`, `diff` | Tuning frequency of the port, 5 to 200 |
| `--max-gain-db DB` | `check`, `diff` | Highest allowed gain of an output, -60 to 12. Default: 0 |
| `--frequencies-hz HZ` | `response` | Frequency to show, from 0.1 to half the sample rate; can be repeated. Default: third octaves |
| `--json` | All | Print JSON, also for a refusal (but not for a usage error) |

The floor for tweeters can be raised, but not set below 800 Hz. With `--max-gain-db` above 0, the report notes that the
chain was not checked to be cut-only.

### Exit status

| Exit status | Meaning |
|---|---|
| 0 | The verdict is `pass` or `warn`, or the response is complete |
| 1 | The verdict is `fail`, a file cannot be read or is not JSON, or a response cannot be calculated completely |
| 2 | A usage error or a refused value |

With `--json`, a refusal is `{"ok": false, "error": {"code", "message"}}`. To let a script stop at an unsafe
configuration:

```sh
garage-audio lint-dsp check active.json --tweeter-channel tweeter || exit 1
```

A warning is also exit status 0. To stop there too, read `verdict` from the output of `--json`.

### Command with JSON input

`garage-audio dsp-linter` has the same three actions as `lint-dsp`, but takes the configuration and the options in one
JSON object. It is read from a file, named directly or with `--input`, or from standard input with `-`:

```sh
garage-audio dsp-linter check request.json
garage-audio dsp-linter diff --input request.json --json
```

| Action | Needs | Optional |
|---|---|---|
| `check` | `config` | `sample_rate_hz`, `speaker_mode`, `tweeter_channels`, `tweeter_hpf_floor_hz`, `ported_sub_channels`, `port_tuning_hz`, `max_gain_db` |
| `response` | `config` | `sample_rate_hz`, `frequencies_hz` |
| `diff` | `before_config`, `after_config` | The same as for `check` |

The configurations are objects, not paths of files. The only options are `--input` and `--json`, which prints the whole
result. The [exit statuses](#exit-status) are those of `lint-dsp`.

## Checks

Every check is `pass`, `warn`, `fail` or `skipped`. The verdict is the worst check; `skipped` does not count and never
means passed. `ok` and `safe` are `false` only for `fail`.

| Check | Warning | Failure |
|---|---|---|
| `structure` | The pipeline ends with another number of channels than the playback device has | The configuration, a mixer or a pipeline step is not valid, is too large, has too many filters on one way to an output, or feeds no output |
| `filters` | Unknown fields, a filter name that CamillaDSP does not have, or an unused filter that cannot be evaluated | A filter is not valid, not finite or unstable, even if it is not used |
| `delays` | | A negative delay |
| `cut_only` | Something boosts on its own, but the gain before or after it covers that | An output gets above the limit, or its level cannot be verified |
| `limiter` | Filters follow the limiter without raising its ceiling above 0 dBFS | No limiter, a `clip_limit` above 0, or something after the limiter that raises its ceiling above 0 dBFS or cannot be evaluated |
| `tweeter_highpass` | The tweeters had to be guessed | A tweeter without a high-pass, with one below the floor, or with one that the rest of the chain undoes. With `biamp` and no `--tweeter-channel`, also an output that [could be an unprotected tweeter](#high-pass-filters) |
| `subsonic_highpass` | | A ported subwoofer without a high-pass at 0.65 times the port tuning or higher, or with one that the rest of the chain undoes, or no port tuning given |

If the configuration cannot be evaluated at all, the other checks are `skipped` and the verdict is `fail`.

### How the level is worked out

- **Every output is followed back to the capture channels**, through all mixers and filters. The numbers are the highest
  gain that a steady tone can get.
- Ways from the same capture channel are added with their phase. Different capture channels can carry any signal, so their
  magnitudes are added: two channels at 0 dB into one output give +6.02 dB, and fail.
- `check` also adds ways with a different delay by magnitude, so it can report a higher peak than `response`.
- The sweep has 48 points per octave from 1 Hz to 0.49 times the sample rate, and more around narrow filters and peaks. It
  also includes 0 Hz and half the sample rate. Up to 0.01 dB above the limit is accepted.
- **A resonance is a boost.** A high-pass or low-pass with a Q above 0.7071 peaks near its corner. The sections of a
  Butterworth filter are judged together, because one of them may peak alone.
- **Headroom covers a boost, with a warning.** A gain of -6 dB and a peak of +3 dB stay below 0 dB, but the gain can be
  changed later.
- Steps with `bypassed: true` are not counted. The report recommends checking again before one is switched on.

### High-pass filters

A high-pass counts only if every way to the output passes one. The highest corner frequency on a way counts.

**The rest of the chain must not undo it.** A low shelf, a Linkwitz transform or another boost can lift again what the
high-pass takes away. So the level below the floor is checked too, for tweeters and for ported subwoofers:

- The floor is that of the check: `--tweeter-hpf-floor`, or 0.65 times the port tuning.
- Below it, the level must fall at least like a first-order high-pass at the floor, with a tolerance of 4 dB. It is
  compared with the highest level above the floor.
- Levels below -120 dB always pass.

This fails even if headroom covers the boost and no output gets above 0 dB. An example is a first-order high-pass at
800 Hz, followed by a gain of -40 dB and a low shelf of +40 dB at 800 Hz:

```text
Violation: Output 1 feeds a tweeter, and its high-pass is undone by the rest of the chain: at 236.4 Hz the level is +6.68 dB relative to the highest one above 800 Hz.
```

The advice is: "Remove the low shelf, Linkwitz transform or other boost below the high-pass."

**Without `--tweeter-channel`, `biamp` has to guess.** The outputs without a low-pass, and those with a high-pass at the
floor or higher, are taken for the tweeters. The verdict is then at best `warn`.

Any other output has a low-pass, and no high-pass or one below the floor. It is taken for a woofer only if one of these is
true:

- The low-pass is at the floor or below.
- The low-pass is at most 1.41 times (half an octave) above the highest high-pass of the guessed tweeters.
- It is named with `--ported-sub-channel`.

Otherwise it fails, because a tweeter can have a low-pass too:

```text
Violation: Output 0 has no high-pass and a low-pass at 2900 Hz, which is no crossover to a tweeter, so it could feed one without protection.
```

Name the tweeters, and nothing is guessed.

### Supported filters

| Type | Evaluated |
|---|---|
| `Biquad` | `Peaking`, `Highshelf`, `Lowshelf`, `Highpass`, `Lowpass`, `Notch`, `Bandpass`, `Allpass`, `HighpassFO`, `LowpassFO`, `HighshelfFO`, `LowshelfFO`, `AllpassFO`, `GeneralNotch`, `LinkwitzTransform`, `Free` |
| `BiquadCombo` | `ButterworthHighpass`, `ButterworthLowpass`, `LinkwitzRileyHighpass`, `LinkwitzRileyLowpass`, `Tilt`, `FivePointPeq`, `GraphicEqualizer` |
| `Conv` | `Values` with up to 256 taps, and `Dummy`. **Not** coefficients in a file |
| `Gain`, `Delay`, `Limiter`, `Dither` | Yes. A limiter counts for the ceiling, not for the response |
| `Volume`, `Loudness`, `DiffEq`, processors | **No.** In use, they fail the check |

## Worked examples

A mono speaker with a woofer and a tweeter, each with its own amplifier. This is `active.json`:

<!-- file: active.json -->
```json
{
  "devices": {
    "samplerate": 48000,
    "chunksize": 1024,
    "capture": {"type": "Stdin", "channels": 1, "format": "S32_LE"},
    "playback": {"type": "Stdout", "channels": 2, "format": "S32_LE"}
  },
  "filters": {
    "headroom": {"type": "Gain", "parameters": {"gain": -6}},
    "woofer_lp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 2000, "order": 4}},
    "tweeter_hp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 2000, "order": 4}},
    "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}
  },
  "mixers": {
    "split": {
      "channels": {"in": 1, "out": 2},
      "labels": ["woofer", "tweeter"],
      "mapping": [
        {"dest": 0, "sources": [{"channel": 0, "gain": 0}]},
        {"dest": 1, "sources": [{"channel": 0, "gain": 0}]}
      ]
    }
  },
  "pipeline": [
    {"type": "Filter", "channels": [0], "names": ["headroom"]},
    {"type": "Mixer", "name": "split"},
    {"type": "Filter", "channels": [0], "names": ["woofer_lp", "limiter"]},
    {"type": "Filter", "channels": [1], "names": ["tweeter_hp", "limiter"]}
  ]
}
```

Somebody wants more treble. In `new.json`, the tweeter gets a shelf of +9 dB and a lower crossover:

<!-- file: new.json -->
```json
{
  "devices": {
    "samplerate": 48000,
    "chunksize": 1024,
    "capture": {"type": "Stdin", "channels": 1, "format": "S32_LE"},
    "playback": {"type": "Stdout", "channels": 2, "format": "S32_LE"}
  },
  "filters": {
    "headroom": {"type": "Gain", "parameters": {"gain": -6}},
    "woofer_lp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 2000, "order": 4}},
    "tweeter_hp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 600, "order": 4}},
    "treble": {"type": "Biquad", "parameters": {"type": "Highshelf", "freq": 6000, "q": 0.7, "gain": 9}},
    "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}
  },
  "mixers": {
    "split": {
      "channels": {"in": 1, "out": 2},
      "labels": ["woofer", "tweeter"],
      "mapping": [
        {"dest": 0, "sources": [{"channel": 0, "gain": 0}]},
        {"dest": 1, "sources": [{"channel": 0, "gain": 0}]}
      ]
    }
  },
  "pipeline": [
    {"type": "Filter", "channels": [0], "names": ["headroom"]},
    {"type": "Mixer", "name": "split"},
    {"type": "Filter", "channels": [0], "names": ["woofer_lp", "limiter"]},
    {"type": "Filter", "channels": [1], "names": ["tweeter_hp", "treble", "limiter"]}
  ]
}
```

Every output ends with a line that repeats that nothing was changed. It is left out here.

### Check a configuration

<!-- output: exit 0 -->
```sh
garage-audio lint-dsp check active.json --speaker-mode biamp --tweeter-channel tweeter
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0 (woofer): peak -6.00 dB at 1 Hz, limiter -1 dBFS
  Output 1 (tweeter): peak -6.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2000 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

Without the names of the tweeters, the same configuration gets only a warning:

<!-- output: exit 0 -->
```sh
garage-audio lint-dsp check active.json --speaker-mode biamp
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0 (woofer): peak -6.00 dB at 1 Hz, limiter -1 dBFS
  Output 1 (tweeter): peak -6.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2000 Hz
Verdict: WARN
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  warn     tweeter_highpass
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Warning: Outputs 1 were taken for the tweeters, because of their filters.
Recommended:
  - State which outputs feed a tweeter.
```

### Look at the response

<!-- output: exit 0 -->
```sh
garage-audio lint-dsp response active.json --frequencies-hz 100 --frequencies-hz 1000 --frequencies-hz 2000 --frequencies-hz 10000
```

```text
Response at 48000 Hz
Output 0 (woofer): peak -6.00 dB at 1 Hz, lowest -196.66 dB at 2.352e+04 Hz
       Hz        dB  degrees
      100     -6.00     -8.1
     1000     -6.52    -86.2
     2000    -12.02    180.0
    10000    -67.25     28.1
Output 1 (tweeter): peak -6.00 dB at 2.4e+04 Hz, lowest -270.28 dB at 1 Hz
       Hz        dB  degrees
      100   -110.28     -8.1
     1000    -30.75    -86.2
     2000    -12.02    180.0
    10000     -6.01     28.1
```

At the crossover, both outputs are 6 dB lower than in their pass band, as it should be for this type.

### Compare two configurations

<!-- output: exit 1 -->
```sh
garage-audio lint-dsp diff active.json new.json --tweeter-channel tweeter
```

```text
Before: PASS, after: FAIL
  Output 0 (woofer): at most +0.00 dB louder and +0.00 dB quieter
  Output 1 (tweeter): at most +42.01 dB louder and +0.00 dB quieter
New violation: Output 1: the chain reaches +3.00 dB at 2.4e+04 Hz; the limit is 0 dB.
New violation: Output 1 feeds a tweeter and has a high-pass at only 600 Hz; at least 800 Hz is needed.
Safer or equal: no
Verdict: FAIL
  fail     after_config
  warn     level
  pass     limiter: No limiter allows a higher level than before.
Violation: Output 1: the chain reaches +3.00 dB at 2.4e+04 Hz; the limit is 0 dB.
Violation: Output 1 feeds a tweeter and has a high-pass at only 600 Hz; at least 800 Hz is needed.
Warning: Output 1: up to 42.01 dB louder, at 75.66 Hz.
Recommended:
  - Do not use the new configuration.
  - Start at a low volume after a change that makes an output louder.
```

The exit status is 1, because the new configuration fails. To see all its checks, use `check` for `new.json`.

- A delta is the new level minus the old one. `max_boost_delta_db` is the largest rise at any frequency and never below 0,
  `max_cut_delta_db` the largest fall and never above 0. Levels below -120 dB, and an output that is not fed, count as
  -120 dB.
- `safer_or_equal` is true only if no output gets louder at any frequency (by more than 0.01 dB), no violation is new, the
  verdict is not worse and no limiter allows more than before.
- A new configuration that passes, but is louder, gets the verdict `warn`.
- If one of the two cannot be evaluated, the deltas are `null` and `safer_or_equal` is false.

## Agent harness

| Operation | What it does |
|---|---|
| `dsp_lint.check` | The same as `check` |
| `dsp_lint.chain_response` | The same as `response` |
| `dsp_lint.diff` | The same as `diff` |

MCP clients call them through `garage_operation`, with the name as `operation` and the arguments as `args`. They need an
operator session. The configurations are objects, not paths of files. The [API contract](../API_CONTRACT.md) lists every
argument and its range.

### Check operation

<!-- example: dsp_lint.check -->
```json
{
  "config": {
    "devices": {"samplerate": 48000, "capture": {"channels": 1}},
    "filters": {
      "bass": {
        "type": "Biquad",
        "parameters": {"type": "Peaking", "freq": 50, "q": 1, "gain": 3}
      },
      "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}
    },
    "pipeline": [{"type": "Filter", "channels": [0], "names": ["bass", "limiter"]}]
  }
}
```

The result, shortened:

```json
{
  "applied": false,
  "live_sound_changed": false,
  "ok": false,
  "safe": false,
  "verdict": "fail",
  "channels": [
    {
      "channel": 0,
      "label": null,
      "role": null,
      "capture_channels": [0],
      "filters": ["bass", "limiter"],
      "peak_gain_db": 3.0,
      "peak_freq_hz": 50.0,
      "limiter_ceiling_db": -1.0,
      "highpass_hz": null,
      "lowpass_hz": null,
      "delay_ms": 0.0
    }
  ],
  "violations": ["Output 0: the chain reaches +3.00 dB at 50 Hz; the limit is 0 dB."],
  "warnings": ["Output 0: Filter bass boosts by 3.00 dB on its own."],
  "recommendations": [
    "Remove the boost, lower the Q of a resonant high-pass or low-pass to 0.7071, or lower the gain before it.",
    "Prefer cuts: headroom that covers a boost can be changed later."
  ]
}
```

### Response operation

<!-- example: dsp_lint.chain_response -->
```json
{
  "config": {
    "devices": {"samplerate": 48000, "capture": {"channels": 1}},
    "filters": {
      "subsonic": {
        "type": "Biquad",
        "parameters": {"type": "Highpass", "freq": 25, "q": 0.7071}
      }
    },
    "pipeline": [{"type": "Filter", "channels": [0], "names": ["subsonic"]}]
  },
  "frequencies_hz": [10, 25, 100]
}
```

The result, shortened:

```json
{
  "applied": false,
  "ok": true,
  "complete": true,
  "sample_rate_hz": 48000,
  "sample_rate_source": "config",
  "frequencies_hz": [10.0, 25.0, 100.0],
  "channels": [
    {
      "channel": 0,
      "label": null,
      "capture_channels": [0],
      "magnitude_db": [-16.0274, -3.0104, -0.0169],
      "phase_deg": [146.0421, 90.0, 20.6625],
      "peak_gain_db": 0.0,
      "peak_freq_hz": 9481.5787,
      "min_gain_db": -55.9176,
      "min_freq_hz": 1.0,
      "band_summary_db": {
        "16": -4.0072,
        "31.5": -0.417,
        "63": -0.0274,
        "125": -0.0018,
        "250": -0.0001,
        "500": 0.0,
        "1000": 0.0,
        "2000": 0.0,
        "4000": 0.0,
        "8000": 0.0,
        "16000": 0.0
      },
      "dc_gain_db": -300.0,
      "nyquist_gain_db": 0.0,
      "delay_ms": 0.0,
      "unevaluated": []
    }
  ]
}
```

### Diff operation

<!-- example: dsp_lint.diff -->
```json
{
  "before_config": {
    "devices": {"capture": {"channels": 1}},
    "filters": {
      "trim": {"type": "Gain", "parameters": {"gain": -3}},
      "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}
    },
    "pipeline": [{"type": "Filter", "channels": [0], "names": ["trim", "limiter"]}]
  },
  "after_config": {
    "devices": {"capture": {"channels": 1}},
    "filters": {
      "trim": {"type": "Gain", "parameters": {"gain": -5}},
      "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}
    },
    "pipeline": [{"type": "Filter", "channels": [0], "names": ["trim", "limiter"]}]
  }
}
```

The result, shortened:

```json
{
  "applied": false,
  "verdict": "pass",
  "safer_or_equal": true,
  "before_verdict": "pass",
  "after_verdict": "pass",
  "max_boost_delta_db": 0.0,
  "max_cut_delta_db": -2.0,
  "changes": {"added": [], "removed": [], "changed": ["trim"], "pipeline_changed": false},
  "new_violations": []
}
```

### Errors

An unsafe or unusable configuration is a result of `dsp_lint.check` and `dsp_lint.diff` with the verdict `fail`, not an
error. These are refused:

| Code | Reason |
|---|---|
| `invalid_arguments` | The arguments do not fit the schema: an unknown name, a wrong type, or a number out of range |
| `invalid_request` | A frequency above half the sample rate, a channel that is both a tweeter and a ported subwoofer, or a configuration for `dsp_lint.chain_response` that is not valid |

`true`, NaN and infinite values are never accepted as numbers.

## Ops MCP tools

The [ops MCP server](ops-mcp.md#tools) has `dsp_lint_check`, `dsp_lint_chain_response` and `dsp_lint_diff`. All three are
read-only. They check configurations given as arguments, **not the active one**.

## From Python

```python
import json
from garage_audio import dsp_linter

with open('active.json') as file:
    active = json.load(file)
report = dsp_linter.lint_dsp_config(active, speaker_mode='biamp', tweeter_channels=['tweeter'])
response = dsp_linter.analyze_chain_response(active, frequencies_hz=[100, 2000])
change = dsp_linter.diff_dsp_configs(active, active, tweeter_channels=['tweeter'])
```

The arguments have the names of the harness operations. `lint_dsp_config` and `diff_dsp_configs` never raise for what is
in a configuration. An option that cannot be used is a `DspLinterError`, a `ValueError` with a `code`, and so is a
configuration without a response in `analyze_chain_response`.

## What is not covered

- **The volume.** The volume faders of CamillaDSP are not in a configuration. A volume above 0 dB boosts what passed here.
- **The speakers.** Whether a limiter is low enough, or a high-pass high enough, for a certain driver is not checked. The
  800 Hz are a lowest limit, not a recommendation; use the data sheet and the [limiter advisor](limiter-advisor.md).
- **The slope of a high-pass.** A first-order filter at the floor passes too, although most tweeters need a steeper one. A
  boost below the floor that stays within the [tolerance](#high-pass-filters) gives only the warning about a boost, if the
  headroom covers it.
- **Outputs you do not name.** With `--tweeter-channel`, only the named outputs are checked as tweeters.
- **Peaks of music.** The gain is that of steady tones. A filter can raise the peak of a waveform above that, also without
  a boost; that is what the limiter is for, and why it belongs last.
- **Coefficients in files** are not read, so such a configuration fails. Volume, loudness, compressors and other
  processors fail as well.
- **JSON only**, and only what matters for the level. It does not replace `camilladsp --check`: devices, formats and
  buffer sizes are not looked at.
- **Nothing is applied.** The linter does not read the running configuration, and passing it does not approve one. See
  [audio configuration](audio-configuration.md) for how one is applied.
