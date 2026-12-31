# Acoustic feedback and howl guard

`garage_audio.acoustic_feedback_howl_guard` answers four questions about a garage with an open microphone:

- Is there enough gain before feedback for this layout?
- Can a measurement microphone loop into the playback during a sweep?
- Which frequencies may ring, and what cut and what physical step help?
- What does a protective CamillaDSP configuration for stereo, 2.1 or bi-amp look like?

It is read-only and deterministic. It uses the standard library and modules of this repository, opens no device and no
network connection, plays nothing and applies nothing. Only `--input` reads a file.

## Relation to the feedback margin advisor

[`feedback_margin_advisor`](../garage_audio/feedback_margin_advisor.py) owns the gain maths. This guard calls
`audit_feedback_margin` with your values, so both give the same PAG, NAG, margin and verdict for the same layout. Use
the advisor for rooms described by volume and RT60 and for its own options. Use this guard for the loopback check, the
signal ceilings, the ringing candidates and the configuration. Here a room enters the margin only as its critical
distance `--dc-m`.

## Gain before feedback

| Symbol | Option | Meaning |
|---|---|---|
| D0 | `--d0-m` | talker to the farthest listener |
| D1 | `--d1-m` | loudspeaker to the microphone |
| D2 | `--d2-m` | loudspeaker to the farthest listener |
| Ds | `--ds-m` | talker to the microphone |
| EAD | `--ead-m` | equivalent acoustic distance, default 1.2 m |
| Dc | `--dc-m` | critical distance of the room; without it the values are free field |

- PAG = 20 log10(D0 x D1 / (Ds x D2)) - 10 log10(NOM) - FSM + polar rejection
- NAG = 20 log10(D0 / EAD)
- margin = PAG - NAG, and the actual stability margin is that plus the wanted FSM

NOM (`--nom`) is the number of open microphones. FSM (`--fsm-db`) is the wanted stability margin, 6 dB by default. The
verdict is `fail` below 3 dB actual stability margin, `pass` at the wanted FSM or more, and `warn` between.

`--polar-pattern` is `omnidirectional` (default), `cardioid`, `supercardioid` or `hypercardioid`. State where the
loudspeaker is with `--speaker-angle-deg` (180 is behind the microphone), or state its off-axis rejection with
`--rejection-db`, not both. A stated rejection becomes the angle at which the ideal pattern has it. At most 12 dB count.
Without either, the loudspeaker is taken to be in front and nothing is rejected. With a critical distance, the advisor
corrects every distance and the rejection for the reverberant sound.

The four distances go together: all or none.

```sh
python3 -m garage_audio.acoustic_feedback_howl_guard pag-nag --d0-m 8 --d1-m 4 --d2-m 4 --ds-m 0.5
```

Exit code 0.

```text
pass: set-up
  PAG 18.08 dB, NAG 16.48 dB, margin +1.60 dB (free_field)
  actual stability margin 7.60 dB of 6 dB wanted, NOM penalty 0.00 dB, polar rejection 0.00 dB
Option: An omni has no null. A cardioid with the loudspeaker straight behind it, at 180 degrees, brings +12.0 dB.
Option: Move the microphone closer to the talker: 25.0 instead of 50.0 cm brings +6.0 dB.
Option: Move the loudspeaker away from the microphone, without moving it away from the listener: 8.0 instead of 4.0 m brings +6.0 dB.
Read-only: nothing was changed or played. This is an estimate from stated values, not a sound check. Raise the gain slowly from zero, keep a hand on the mute and keep ears away from the loudspeakers.
```

## Loopback and signal levels

A measurement microphone such as a UMIK-1 or an ECM8000 that is monitored into the playback can howl during a sweep.

| Check | Fails when | Option |
|---|---|---|
| loopback | monitored into the playback and not muted, or `--no-monitor-muted` without `--no-live-monitor` | `--live-monitor`, `--monitor-muted`, `--mic-model` |
| sweep level | above -12 dBFS | `--sweep-dbfs` |
| identify level | above -20 dBFS | `--identify-dbfs` |
| cut only | a requested notch or EQ band boosts | `--notch`, `--peq` |

`--no-live-monitor` says the microphone does not reach the playback. `--no-monitor-muted` alone counts as a live
loopback, with or without a signal level. A sweep or identify level with neither `--live-monitor`, `--no-live-monitor`
nor `--no-monitor-muted` is a `warn`. The guard only knows what you state: it does not inspect the routing of the machine.

## Ringing candidates and notches

At most five candidates are named. Peaks that you measured (`--measured-peak`) come first, the strongest first, and are
labelled `measured`. Then come frequencies calculated from the room, labelled `predicted`: first reflections from
`--front-wall-m`, `--side-wall-m`, `--floor-m` and `--ceiling-m`, and axial modes from `--room-l-m`, `--room-w-m` and
`--room-h-m`. The reflections need the front wall; the modes need all three room sizes. A prediction is not a
measurement, and its place in the list says nothing about which frequency rings first.

A notch is a cut of Q 8 to 16 and at most 12 dB, from 100 Hz to 12 kHz. A gain above 0 dB is refused and never turned
into a smaller value. Notches do not count toward the margin.

```sh
python3 -m garage_audio.acoustic_feedback_howl_guard notches --no-live-monitor --measured-peak 2500:9 --measured-peak 630:2
```

Exit code 0.

```text
pass: set-up
Checks:
  pass    loopback       The microphone does not reach the playback.
  skipped sweep_level    No sweep_dbfs is given.
  skipped identify_level No identify_dbfs is given.
  pass    cut_only       No requested filter boosts.
  candidate 2500.0 Hz (measured: stated peak at 9 dB)
  candidate 630.0 Hz (measured: stated peak at 2 dB)
  notch 2500.0 Hz, Q 14, -6 dB (measured)
  notch 630.0 Hz, Q 14, -6 dB (measured)
Step: Mute every microphone that is not in use, and mute its monitoring before a sweep or an identify signal.
Step: Move the microphone closer to the talker and keep it behind the loudspeaker line.
Step: Turn the microphone so that the loudspeaker is in its null, and aim the loudspeaker away from hard walls.
Step: Raise the gain slowly from zero and stop at the first ringing. A notch is no replacement for these steps.
Read-only: nothing was changed or played. This is an estimate from stated values, not a sound check. Raise the gain slowly from zero, keep a hand on the mute and keep ears away from the loudspeakers.
```

## Commands

| Command | What it does |
|---|---|
| `analyze` | margin, loopback, levels, candidates and notches |
| `pag-nag` | PAG, NAG and the verdict; the distances are required |
| `notches` | the safety checks, candidates, notches and physical steps |
| `compare` | two set-ups side by side |
| `dsp-config` | a CamillaDSP configuration |
| `presets` | the built-in set-ups; `--preset NAME` shows one in full |
| `thresholds` | every limit and threshold |

Every command takes `--json` and `--help`. Exit code 0 is `pass`, 1 is `warn`, 2 is `fail` or refused. `presets` and `thresholds`
exit 0. A check without the values it needs is `skipped` and does not count, so read the checks: a `pass` without
distances says nothing about the margin.

A set-up with nothing to judge is refused with `nothing_to_judge`. `analyze`, and each side of `compare`, needs the four
distances, `--live-monitor` or `--no-live-monitor` or `--no-monitor-muted`, a sweep or identify level, or a requested
notch or EQ cut. `notches` does not judge the margin, so distances are not enough for it, and the four presets that
state only a layout are refused. It accepts the other inputs above, and also measured peaks, `--front-wall-m` or the room
sizes, because it has candidates to give for them. `pag-nag` needs the distances.

`analyze`, `pag-nag`, `notches` and `dsp-config` take a set-up from `--preset` or from `--input FILE` (JSON, `-` for
stdin), and the other options go on top of it. `compare` takes `--preset` twice, or `--input` with `before` and `after`.
In JSON the fields have the option names with underscores, the lists are `measured_peaks` and `notches`, and the
configuration values are inside `dsp`.

The eight presets are `umik1-muted-sweep-safe`, `cardioid-shop-intercom-safe`, `supercardioid-workbench-pa`,
`omni-mic-near-speaker-warn`, `multi-mic-nom-penalty-warn`, `live-monitor-loopback-fail`, `sweep-over-minus12dbfs-fail`
and `unsafe-positive-notch-fail`.

```sh
python3 -m garage_audio.acoustic_feedback_howl_guard presets
```

Exit code 0.

```text
pass  umik1-muted-sweep-safe        UMIK-1 measurement sweep with its monitoring muted
pass  cardioid-shop-intercom-safe   Shop intercom into a close cardioid, speaker behind it
pass  supercardioid-workbench-pa    Workbench PA with a supercardioid at 8 cm
warn  omni-mic-near-speaker-warn    Omni microphone close to the speaker
warn  multi-mic-nom-penalty-warn    Four open cardioids: the NOM penalty eats the margin
fail  live-monitor-loopback-fail    ECM8000 monitored into the playback during a sweep
fail  sweep-over-minus12dbfs-fail   Sweep louder than the -12 dBFS ceiling
fail  unsafe-positive-notch-fail    A boost asked for as a notch
```

```sh
python3 -m garage_audio.acoustic_feedback_howl_guard compare --preset multi-mic-nom-penalty-warn --preset cardioid-shop-intercom-safe
```

Exit code 0.

```text
pass: Four open cardioids: the NOM penalty eats the margin -> Shop intercom into a close cardioid, speaker behind it
Result: safer (warn -> pass)
  pag_db                  5.16 ->    33.01  (+27.85)
  nag_db                  5.43 ->     6.87  (+1.44)
  margin_db              -0.27 ->    26.13  (+26.41)
  nom_penalty_db         -6.02 ->     0.00  (+6.02)
  polar_rejection_db      6.02 ->     5.89  (-0.12)
Read-only: nothing was changed or played. This is an estimate from stated values, not a sound check. Raise the gain slowly from zero, keep a hand on the mute and keep ears away from the loudspeakers.
```

## CamillaDSP configuration

`dsp-config` prints YAML for `--layout` `stereo` (default), `2.1` or `biamp`. It never applies it. Replace both device
placeholders yourself. The capture device is the program source: no measurement microphone is routed to the playback.

| Bound | Value | Option |
|---|---|---|
| limiter, last on every output | -12 to -0.1 dBFS, default -6 | `--limiter-dbfs` |
| EQ and shelf gain | 0 dB or less | `--peq`, `--notch` |
| shelf Q | 0.7071 or less | `--peq` |
| bi-amp tweeter high-pass | required, 800 Hz or more | `--tweeter-hpf-hz` |
| 2.1 sub box | required, `sealed` or `ported` | `--sub-box` |
| port tuning of a ported box | required | `--port-fb-hz` |
| subsonic high-pass of a ported box | max(18 Hz, 0.7 x tuning) or more | `--subsonic-hz` |
| sub low-pass | 40 to 200 Hz, default 80 | `--sub-lpf-hz` |
| sub delay | 0 to 20 ms | `--sub-delay-ms` |
| play cap | 240 min or less | `--play-cap-min` |

`--sample-rate-hz` defaults to 48000. A value outside a bound, a signal level above its ceiling, a live loopback or a
boost is refused with exit code 2 and no YAML. A weak gain margin is not refused: the configuration only protects, so
it is printed, and `scenario_verdict` in the JSON tells what the set-up is worth. A `warn` or `fail` is also a comment at
the top of the YAML, with the check that caused it. The exit code of `dsp-config` is then still 0. With nothing to judge,
`dsp-config` still prints the protective configuration, and `scenario_verdict` is `skipped`.

Only requested and measured notches go into the configuration, never predicted ones. Every configuration is checked
with `garage_audio.dsp_linter` and refused if that reports anything. The play cap is only a comment in the YAML:
CamillaDSP does not enforce it. Run `camilladsp --check` on the file before you use it.

```sh
python3 -m garage_audio.acoustic_feedback_howl_guard dsp-config --layout biamp --tweeter-hpf-hz 2200 --measured-peak 2500
```

Exit code 0.

```yaml
# Made by garage_audio.acoustic_feedback_howl_guard. It was not applied.
# Replace both device names. The capture device is the program source, never a measurement microphone.
# Keep every gain at 0 dB or below and the limiter last. Start with the amplifiers turned down.
# Stop playback after 240 min at the latest; CamillaDSP does not enforce this.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:PROGRAM_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 4
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  notch_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 2500.0
      q: 14.0
      gain: -6.0
  tweeter_highpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyHighpass"
      freq: 2200.0
      order: 4
  woofer_lowpass:
    type: "BiquadCombo"
    parameters:
      type: "LinkwitzRileyLowpass"
      freq: 2200.0
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -6.0
      soft_clip: true
mixers:
  outputs:
    channels:
      in: 2
      out: 4
    labels: ["tweeter_left", "tweeter_right", "woofer_left", "woofer_right"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["notch_1"]
  - type: "Mixer"
    name: "outputs"
  - type: "Filter"
    channels: [0, 1]
    names: ["tweeter_highpass", "output_limiter"]
  - type: "Filter"
    channels: [2, 3]
    names: ["woofer_lowpass", "output_limiter"]
```

A refusal with `--json`:

```sh
python3 -m garage_audio.acoustic_feedback_howl_guard dsp-config --live-monitor --no-monitor-muted --json
```

Exit code 2.

```json
{
  "error": {
    "code": "live_loopback",
    "message": "loopback: The microphone is monitored into the playback and not muted: a sweep or identify signal can loop and howl. Mute its monitoring first."
  }
}
```

## Errors

A refused value names the parameter. Bools, NaN, infinities, texts and numbers out of range are refused, through the
Python API and the command line. Without `--json` the message is one line on stderr.

| Code | Meaning |
|---|---|
| `invalid_argument` | a value of the wrong kind or out of range |
| `unknown_field` | a field that does not exist |
| `missing_field` | a required value is not given |
| `conflict` | two values that cannot go together |
| `unsafe_filter` | a boost, a steep shelf or notches too close together |
| `live_loopback` | `dsp-config` with an unmuted monitored microphone |
| `level_ceiling` | `dsp-config` with a level above its ceiling |
| `nothing_to_judge` | no value from which a verdict can be given |
| `lint_failed` | the linter refuses the configuration |
| `invalid_input` | the input is too large or is not acceptable JSON |
| `input_unreadable` | the file of `--input` cannot be read |
| `output_failed` | stdout cannot be written |

## Python

`analyze`, `pag_nag`, `notches`, `compare`, `dsp_config`, `list_presets` and `thresholds` return plain dicts. A refusal
raises `HowlGuardError`, a `ValueError` with a `code`.

## Limits and assumptions

- This is an estimate from stated values, not a sound check. Real feedback starts at the worst frequency.
- Point sources, one dominant loudspeaker and one talker. Several loudspeakers are not added up.
- Real microphone patterns change with frequency and with a hand on the grille.
- The loopback check judges your statement, not the wiring.
- `--fsm-db`, filters and notches do not make a layout safe. Move the microphone and the loudspeaker first.
- Raise gain slowly from zero with a hand on the mute, and keep ears away from the loudspeakers.
