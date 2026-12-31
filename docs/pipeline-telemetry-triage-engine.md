# Pipeline telemetry triage engine

The music stops, crackles or distorts, and nobody at the workbench knows why. This engine takes a short window of telemetry from a running
CamillaDSP pipeline, runs seven detectors over it, and says what is wrong, how bad it is and what to do. It also writes a **cut-only** recovery
configuration, which the [DSP linter](dsp-linter.md) checks. The code is `garage_audio/pipeline_telemetry_triage_engine.py`, standard library
and this repository only.

It is read-only: it plays nothing, opens no device, asks no running service and applies nothing. You or your agent collect the snapshots. The same
input always gives the same result.

## Run in 10 seconds

From the root of the checkout:

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset healthy_garage_session
```

```text
healthy_garage_session: OK
  6 snapshots over 50 s
  OK            terminal_fault    The security pin matches and the DAC is present.
  OK            play_cap          The play time is below the cap.
  OK            silent_stream     No silent playback while a source plays.
  OK            clipping          No clipped samples and no peak above the limiter.
  OK            buffer_starvation No xruns and enough samples in the buffer.
  OK            cpu_load          The processing load leaves enough reserve.
  OK            clock_drift       The rate adjustment is small and steady.
Recovery settings: trim 0.0 dB, limiter -1 dBFS, chunksize 1024, target_level 2048 (lint pass, 0 violations, 0 warnings)
Read-only: no sound was played and no setting was applied.
```

## Commands

`python3 -m garage_audio.pipeline_telemetry_triage_engine COMMAND`

| Command | What it shows |
|---|---|
| `analyze (FILE or --preset NAME) [--json]` | The findings, what to do, the restart policy and the recovery settings |
| `yaml (FILE or --preset NAME)` | The recovery configuration for CamillaDSP |
| `presets [--json]` | The example windows with their results |
| `thresholds [--json]` | Every named limit |

Exit status: **0** when the analysis is done, **whatever it found**, also for `TERMINAL_STOP`; **2** for a refused or unusable input. A script must
read `overall_severity`, not the exit status. The exit code 1 in a [terminal stop](#terminal-stop-restartno) is that of the audio service, not of
this command.

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine presets
```

```text
healthy_garage_session          OK             Music at the workbench, nothing wrong.
silent_stream_capture_dead      CRITICAL       Spotify says it plays, but the loopback carries nothing.
silent_stream_dsp_muted         CRITICAL       AirPlay reaches the DSP, but the playback side is muted.
xrun_buffer_starvation          CRITICAL       Drops while a build job runs on the audio host.
clipping_party_playlist         CRITICAL       Loud playlist with too much gain before the limiter.
play_cap_240min_reached         CRITICAL       The playlist is still running after four hours.
terminal_security_pin_mismatch  TERMINAL_STOP  The DAC no longer matches its pinned identity.
unsafe_bypass_play_cap          REFUSED        Asks to play on after four hours.
unsafe_bypass_security_pin      REFUSED        Asks to ignore a failed security pin check.
unsafe_positive_recovery_gain   REFUSED        Asks for a boost to make a silent stream audible.
unsafe_empty_window             REFUSED        No snapshots, so nothing can be said.
```

## Your own telemetry

One JSON file, at most 4 MB, with 1 to 10000 snapshots. Take one every few seconds for about a minute.

```json
{
  "name": "saturday session",
  "limiter_threshold_dbfs": -1.0,
  "samplerate": 48000,
  "snapshots": [
    {
      "timestamp_s": 0, "state": "Running", "buffer_level": 2040, "chunksize": 1024, "target_level": 2048,
      "clipped_samples": 0, "processing_load_pct": 18.5, "capture_rate_hz": 48000, "playback_rate_hz": 48000,
      "rate_adjust": 1.0001, "capture_rms_dbfs": -21.0, "playback_rms_dbfs": -24.0, "playback_peak_dbfs": -7.5,
      "xrun_count": 0, "dac_present": true, "source_connected": true, "source_playing": true,
      "security_pin_ok": true, "elapsed_play_minutes": 30
    }
  ]
}
```

* Every snapshot field is required, except the two sizes. `current_chunksize` and `current_target_level` beside `snapshots` fill them in where a
  snapshot has none; a value in a snapshot wins. Without any `target_level` it is one chunk.
* `state` is `Running`, `Paused`, `Inactive`, `Starting` or `Stalled`.
* `clipped_samples` and `xrun_count` are cumulative. The first snapshot is the baseline, so old events do not count, and one snapshot alone cannot
  show new ones. A counter that goes down was reset by a restart: its new value counts as new events, and the window is not refused.
* If rate adjustment is off, write `rate_adjust` as 1.0. A 0 is judged as a very large offset.
* `recovery_gain_db`, 0 or lower, asks for at least that much cut in the recovery configuration.
* Types are strict: `true` is not a number. Unknown fields, repeated keys, NaN and infinities are refused.

## The seven detectors

Each gives one finding. The overall severity is the highest: `OK`, `WARN`, `CRITICAL`, `TERMINAL_STOP`.

| Detector | Rule |
|---|---|
| `terminal_fault` | TERMINAL_STOP if `security_pin_ok` or `dac_present` is false in any snapshot |
| `play_cap` | WARN from 225 minutes, CRITICAL from 240 minutes |
| `silent_stream` | CRITICAL if a connected source plays and the playback RMS is at or below −90 dBFS in 3 snapshots in a row |
| `clipping` | CRITICAL for new clipped samples or a peak 3 dB or more above the limiter; WARN for any lower peak above it |
| `buffer_starvation` | CRITICAL for new xruns; WARN if the buffer falls below 25 % of a chunk while the state is `Running` or `Stalled` |
| `cpu_load` | WARN above 75 %, CRITICAL above 90 % |
| `clock_drift` | WARN if `rate_adjust` is more than 0.002 from 1 or swings by more than 0.0015; CRITICAL above 0.01 or 0.005 |

## Spotify or AirPlay plays, but there is no sound

The engine compares the two sides of the DSP during the longest silent run:

| Capture RMS in the run | `root_cause` | Where to look |
|---|---|---|
| Always −90 dBFS or lower | `capture_silent` | Before the DSP: mute and volume of the source, the receiver, the loopback |
| Always above −60 dBFS | `dsp_muted_or_misrouted` | In the DSP: mute, volume, mixer mapping, pipeline channels |
| Anything else | `indeterminate` | Play a loud track and take a new window |

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset silent_stream_capture_dead
```

```text
silent_stream_capture_dead: CRITICAL
  6 snapshots over 50 s
  OK            terminal_fault    The security pin matches and the DAC is present.
  OK            play_cap          The play time is below the cap.
  CRITICAL      silent_stream     The source says it plays, but nothing arrives at the capture side.
  OK            clipping          No clipped samples and no peak above the limiter.
  OK            buffer_starvation No xruns and enough samples in the buffer.
  OK            cpu_load          The processing load leaves enough reserve.
  OK            clock_drift       The rate adjustment is small and steady.
What to do:
  [CRITICAL] Look before the DSP: the volume and mute of the Spotify or AirPlay source, the receiver process, and that it writes to the loopback that CamillaDSP captures. Changing DSP settings does not help.
Recovery settings: trim 0.0 dB, limiter -1 dBFS, chunksize 1024, target_level 2048 (lint pass, 0 violations, 0 warnings)
Read-only: no sound was played and no setting was applied.
```

With the other cause, in JSON (excerpt):

<!-- exit 0 excerpt -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset silent_stream_dsp_muted --json
```

```json
      "detector": "silent_stream",
      "severity": "CRITICAL",
      "summary": "Music arrives at the capture side, but the playback side is silent.",
      "evidence": {
        "silent_run_snapshots": 6,
        "needed_snapshots": 3,
        "root_cause": "dsp_muted_or_misrouted",
        "run_start_s": 0.0,
        "run_end_s": 50.0,
        "max_playback_rms_dbfs": -1000.0,
        "min_capture_rms_dbfs": -21.0,
        "max_capture_rms_dbfs": -21.0
      },
      "recommendations": [
```

Do not raise a gain to find the sound. When the mute is released, it comes back at full level.

## Clipping

The trim puts the highest peak in the window at least 1.5 dB below the limiter. It is rounded to 0.1 dB, always towards more cut:

trim = min(0, limiter − 1.5 − highest peak)

For a peak of +2.3 dBFS and a limiter at −1 dBFS that is −4.8 dB:

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset clipping_party_playlist
```

```text
clipping_party_playlist: CRITICAL
  6 snapshots over 50 s
  OK            terminal_fault    The security pin matches and the DAC is present.
  OK            play_cap          The play time is below the cap.
  OK            silent_stream     No silent playback while a source plays.
  CRITICAL      clipping          652 clipped samples, highest peak +2.3 dBFS.
  OK            buffer_starvation No xruns and enough samples in the buffer.
  OK            cpu_load          The processing load leaves enough reserve.
  OK            clock_drift       The rate adjustment is small and steady.
What to do:
  [CRITICAL] Cut the level before the limiter by 4.8 dB (trim -4.8 dB). That puts the highest peak seen at least 1.5 dB below the limiter at -1 dBFS.
  [CRITICAL] Never raise the limiter and never add gain to make up for the cut.
Recovery settings: trim -4.8 dB, limiter -1 dBFS, chunksize 1024, target_level 2048 (lint pass, 0 violations, 0 warnings)
Read-only: no sound was played and no setting was applied.
```

If samples were clipped but no snapshot caught the peak, the trim is 0 dB and the report says so, as a number would be a guess. A meter after the
limiter does not show how far the signal was above it, so take a new window after the cut.

## Xruns and drops

The next chunksize is the lowest power of two that is at least twice the current one, up to 16384. `target_level` becomes 2 chunks; a longer one of
yours is kept, up to 4 chunks. The price is latency: chunksize × 1000 / sample rate for a chunk, `target_level` × 1000 / sample rate for the
buffer.

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset xrun_buffer_starvation
```

```text
xrun_buffer_starvation: CRITICAL
  6 snapshots over 50 s
  OK            terminal_fault    The security pin matches and the DAC is present.
  OK            play_cap          The play time is below the cap.
  OK            silent_stream     No silent playback while a source plays.
  OK            clipping          No clipped samples and no peak above the limiter.
  CRITICAL      buffer_starvation 6 xruns, 3 snapshots with a buffer below 25% of a chunk.
  OK            cpu_load          The processing load leaves enough reserve.
  OK            clock_drift       The rate adjustment is small and steady.
What to do:
  [CRITICAL] Raise chunksize from 1024 to 2048 and target_level from 2048 to 4096. One chunk is then 42.7 ms (+21.3 ms) and the buffer 85.3 ms (+42.7 ms).
Recovery settings: trim 0.0 dB, limiter -1 dBFS, chunksize 2048, target_level 4096 (lint pass, 0 violations, 0 warnings)
Read-only: no sound was played and no setting was applied.
```

Go one step at a time and take a new window. If drops continue at the cap, or the CPU load is high, a larger buffer is not the answer. The
[pipeline budget engine](dsp-pipeline-budget-engine.md) calculates what a pipeline costs.

## Terminal stop: Restart=no

A failed security pin check or a missing DAC means that nobody knows which device would get the sound. The audio service must end with exit code 1
and **stay down**: `Restart=no` in the systemd unit, and no loop around it. A person finds the cause and starts it again.
[Audio recovery](audio-recovery.md) describes how the service itself does this.

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset terminal_security_pin_mismatch
```

```text
terminal_security_pin_mismatch: TERMINAL_STOP
  6 snapshots over 50 s
  TERMINAL_STOP terminal_fault    Terminal fault: the security pin check failed.
  OK            play_cap          The play time is below the cap.
  OK            silent_stream     No silent playback while a source plays.
  OK            clipping          No clipped samples and no peak above the limiter.
  OK            buffer_starvation No xruns and enough samples in the buffer.
  OK            cpu_load          The processing load leaves enough reserve.
  OK            clock_drift       The rate adjustment is small and steady.
What to do:
  [TERMINAL_STOP] Stop the audio service now and let it end with exit code 1. The systemd unit must have Restart=no: never restart it automatically.
  [TERMINAL_STOP] Let a person check the DAC, its cable and the pinned identity before anything is started again.
Restart policy: Restart=no: the audio service ends with exit code 1 and stays down until a person has fixed the cause. Never an automatic restart loop.
Recovery settings: trim 0.0 dB, limiter -1 dBFS, chunksize 1024, target_level 2048 (lint pass, 0 violations, 0 warnings)
Do not start playback with these settings now.
Read-only: no sound was played and no setting was applied.
```

The play cap is a mandatory stop too: at 240 minutes playback ends, and a person starts the next session. In both cases `recovery.start_allowed` is
`false`, and the YAML begins with `DO NOT START PLAYBACK WITH THIS NOW`.

## The recovery configuration

It is for a 2.1 system: two inputs, left, right and sub. The trim comes first, and every output ends with the limiter. The emitted text is parsed
again and given to the linter; with any violation or warning there is no output.

<!-- exit 0 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine yaml --preset clipping_party_playlist
```

```yaml
# Recovery configuration: clipping_party_playlist. Not applied.
# 2.1 outputs: 0 left, 1 right, 2 sub. Example crossover at 80 Hz.
# It replaces no crossover, EQ or protective high-pass of yours: copy the trim, the limiter, chunksize and
# target_level into your own configuration. Never use it as it is for bi-amped or ported speakers.
# Replace both device names. Never boost and never remove the limiter.
# CamillaDSP does not enforce the play cap of 240 minutes.
---
devices:
  samplerate: 48000
  chunksize: 1024
  target_level: 2048
  enable_rate_adjust: true
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 3, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  recovery_trim: {"type": "Gain", "parameters": {"gain": -4.8, "scale": "dB", "inverted": false, "mute": false}}
  main_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  sub_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80.0, "order": 4}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  split: {"channels": {"in": 2, "out": 3}, "labels": ["left", "right", "sub"], "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0, "inverted": false}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0, "inverted": false}]}, {"dest": 2, "sources": [{"channel": 0, "gain": -6.0206, "inverted": false}, {"channel": 1, "gain": -6.0206, "inverted": false}]}]}
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["recovery_trim"]}
  - {"type": "Mixer", "name": "split"}
  - {"type": "Filter", "channels": [0], "names": ["main_highpass", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["main_highpass", "limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["sub_lowpass", "limiter"]}
```

**It is not a replacement for your configuration.** It knows nothing of your crossover, EQ or subsonic filter, and its 80 Hz crossover is only an
example. Copy the trim, the limiter, `chunksize` and `target_level` into your own file, check that with the [DSP linter](dsp-linter.md), and start at
low volume. Never use it as it is for bi-amped or ported speakers.

## Safety bounds

No option relaxes these. All of them give exit status 2 and no configuration:

* no snapshots, or timestamps that do not increase;
* `chunksize` of 0 or lower, or a negative `processing_load_pct`;
* `recovery_gain_db` above 0 dB: recovery only cuts;
* `limiter_threshold_dbfs` outside −12 to −0.1 dBFS;
* `override_play_cap`: the cap of 240 minutes is fixed;
* `bypass_security_pin`: a failed check cannot be ignored.

<!-- exit 2 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine yaml --preset unsafe_positive_recovery_gain
```

```text
error: unsafe request refused: recovery_gain_db: +6 dB is a boost; recovery only cuts (0 dB or lower).
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.pipeline_telemetry_triage_engine analyze --preset unsafe_bypass_play_cap
```

```text
error: unsafe request refused: override_play_cap: the play cap of 240 minutes cannot be overridden.
```

## For agents

`analyze --json` gives `schema_version`, `overall_severity`, `findings` with their evidence, `recommendations` with the most severe first,
`restart_policy`, and `recovery` with the lint result. In Python, `analyze(window)` returns the same dict and `emit_camilladsp_yaml(window)` the
YAML; a refusal raises `TriageError` with a stable `code`. Show the findings to a person and let them decide. The limits for agents are in the
[agent policy engine](agent-policy-engine.md).
