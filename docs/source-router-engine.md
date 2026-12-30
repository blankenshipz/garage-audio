# Source router engine

One garage stereo, five things that want it: Spotify Connect, AirPlay, a turntable on the phono input, the door intercom and, now and then, a room
measurement sweep. Without fixed rules, the last one to make a sound wins, and that goes wrong in predictable ways:

| What happens in the garage | What the router does |
|---|---|
| Spotify stops and the turntable is already spinning | The highest priority with a signal wins, so the same events always give the same result |
| A quiet gap between two tracks lets another source cut in and out | A silence hold bridges the gap and a debounce ignores short signals (hysteresis) |
| Somebody rings while the music is loud | The music is **cut** under the intercom. Nothing is ever boosted |
| A sweep starts while music plays | The sweep is exclusive: everything else is muted until it ends |
| Spotify, then AirPlay, then vinyl, all afternoon | One 4-hour play cap counts across all of them |
| The USB DAC drops out and comes back | All outputs stay muted until a person starts playback again |

The code is in `garage_audio/source_router_engine.py` (standard library only). **It is a simulation:** it checks a configuration, replays a list of
events and prints what the router would do. It opens no audio device, plays nothing and changes no setting, and nothing on this page mutes or
protects a running system.

## Quickstart

Run every command from the root of the checkout. The outputs on this page are complete and unchanged.

```sh
python3 -m garage_audio.source_router_engine --list-presets
```

```text
Presets:
  spotify-vinyl-handoff            Spotify Connect ends and yields to the turntable after its silence hold.
  intercom-ducking-music           The garage door intercom ducks Spotify by 12 dB and the music comes back afterwards.
  sweep-exclusive-override         A room sweep at -15 dBFS mutes the music, which comes back after the stop.
  rapid-source-flapping-warn       A hold of 0.5 s is too short for the gaps between tracks, so that the turntable cuts in.
  continuous-handoff-hits-4h-cap   Spotify, AirPlay and vinyl follow each other without a gap until the 4 hours are over.
  dac-disconnect-halt-safe         The USB DAC is lost while music plays. It comes back, but nothing restarts by itself.
  positive-duck-or-trim-refused    A trim of +3 dB and a ducking of +3 dB are refused.
  unsafe-playcap-and-fallback      A cap of 300 minutes and a fallback to an uncalibrated output are refused.
```

Exit code: 0

Then replay one. Spotify ends at 600 s, is held for 8 s, and the turntable takes over. The short gap at 180 s does not cause a switch:

```sh
python3 -m garage_audio.source_router_engine --preset spotify-vinyl-handoff
```

```text
Source router: PASS (spotify-vinyl-handoff)
  Final state        PLAYING, source vinyl
  Played             20.0 min
  Transitions        2, of these 0 ducks, 0 exclusive, 0 cap stops, 0 halts
  Flaps              0
Transitions:
        0.0 s  PLAYING            SOURCE_START           - -> spotify
      608.0 s  PLAYING            SILENCE_HOLD_EXPIRED   spotify -> vinyl
Findings:
  none
Simulation only: no device was opened, nothing was played and no live setting was changed.
```

Exit code: 0

To try your own sources, go to [your own configuration](#your-own-configuration).

## Safety invariants

These six limits are fixed in the code. A configuration can be stricter, but not looser: a refused value is reported and never applied to the simulation.

| Invariant | Threshold | Finding code | Exit code |
|---|---|---|---|
| Cut only: no trim and no ducking boosts | `base_trim_db` and `duck_lower_priority_db` `<= 0.0` dB | `POSITIVE_GAIN_FORBIDDEN` (FAIL) | 1 |
| The limiter ceiling stays in a safe range | `limiter_ceiling_dbfs` from -12.0 to -0.1 dBFS | `UNSAFE_LIMITER_CEILING` (FAIL) | 1 |
| Measurement signals stay quiet | Sweep `<= -12.0` dBFS, speaker identify `<= -20.0` dBFS | `UNSAFE_MEASUREMENT_LEVEL` (FAIL) | 1 |
| Measurements are exclusive | `exclusive` is not `false` for `measurement_sweep` and `speaker_identify` | `EXCLUSIVE_REQUIRED` (FAIL) | 1 |
| Cumulative play cap over all sources | `play_cap_minutes` `<= 240` (4 hours) | `PLAY_CAP_EXCEEDED` (FAIL) if configured higher | 1 |
| | The cap is reached during playback | `PLAY_CAP_STOP` (WARN) | 0 |
| A lost DAC ends in `HALT_SAFE`, with no other output | `fallback_to_uncalibrated_output` is `false` | `UNSAFE_DAC_FALLBACK_FORBIDDEN` (FAIL) if `true` | 1 |
| | An event with `dac_present: false` | `DAC_LOST_TERMINAL_HALT` (FAIL) | 1 |

`SOURCE_FLAPPING_WARN` (WARN, exit 0) is advice and not a safety limit. It appears when sources come back within 60 s after they lost the output, 3 times or
more by default.

**The exit code** is 0 for PASS and WARN, 1 for FAIL and 2 for invalid values or wrong arguments. A play cap stop is a WARN, so a script that needs to notice it
must read `verdict` or `findings` from `--json`.

## Presets

| Preset | Shows | Verdict | Exit code |
|---|---|---|---|
| `spotify-vinyl-handoff` | Hand-off after the silence hold | PASS | 0 |
| `intercom-ducking-music` | A 12 dB cut under the intercom, then the music returns | PASS | 0 |
| `sweep-exclusive-override` | A sweep at -15 dBFS mutes the music | PASS | 0 |
| `rapid-source-flapping-warn` | A 0.5 s hold that is too short for track gaps | WARN | 0 |
| `continuous-handoff-hits-4h-cap` | Three sources in a row reach the 4-hour cap | WARN | 0 |
| `dac-disconnect-halt-safe` | The DAC is lost and comes back, nothing restarts | FAIL | 1 |
| `positive-duck-or-trim-refused` | +3 dB trim and +3 dB ducking | FAIL | 1 |
| `unsafe-playcap-and-fallback` | A 300-minute cap and a fallback output | FAIL | 1 |

`--all` runs all of them. It exits with 1, because some presets fail on purpose.

### The intercom ducks the music

The intercom must last 0.2 s before it ducks, and the music returns 1.5 s after it falls silent:

```sh
python3 -m garage_audio.source_router_engine --preset intercom-ducking-music
```

```text
Source router: PASS (intercom-ducking-music)
  Final state        PLAYING, source spotify
  Played             5.0 min
  Transitions        3, of these 1 ducks, 0 exclusive, 0 cap stops, 0 halts
  Flaps              0
Transitions:
        0.0 s  PLAYING            SOURCE_START           - -> spotify
      120.2 s  DUCKED             DUCK_START             spotify -> door-intercom  spotify ducked by -12 dB
      136.5 s  PLAYING            DUCK_RESTORE           door-intercom -> spotify
Findings:
  none
Simulation only: no device was opened, nothing was played and no live setting was changed.
```

Exit code: 0

### The DAC is lost

The DAC is back at 910 s and Spotify sends a signal at 920 s. Neither leads to a transition: `HALT_SAFE` is terminal, like a service with `Restart=no`.

```sh
python3 -m garage_audio.source_router_engine --preset dac-disconnect-halt-safe
```

```text
Source router: FAIL (dac-disconnect-halt-safe)
  Final state        HALT_SAFE, source none
  Played             15.0 min
  Transitions        2, of these 0 ducks, 0 exclusive, 0 cap stops, 1 halts
  Flaps              0
Transitions:
        0.0 s  PLAYING            SOURCE_START           - -> spotify
      900.0 s  HALT_SAFE          DAC_LOST_TERMINAL_HALT spotify -> -  all outputs muted
Findings:
  [FAIL] DAC_LOST_TERMINAL_HALT: The DAC was lost at 900 s. All outputs are muted and playback does not restart by itself. Check the USB connection and the power of the DAC, then start playback by hand at a low volume.
Simulation only: no device was opened, nothing was played and no live setting was changed.
```

Exit code: 1

### A boost is refused

`config` shows the values as you wrote them. The transitions show what was applied: 0 dB instead of +3 dB.

```sh
python3 -m garage_audio.source_router_engine --preset positive-duck-or-trim-refused --json
```

```json
{
  "schema_version": 1,
  "kind": "source_router_report",
  "applied": false,
  "live_sound_changed": false,
  "ok": false,
  "verdict": "FAIL",
  "exit_code": 1,
  "preset": "positive-duck-or-trim-refused",
  "findings": [
    {
      "code": "POSITIVE_GAIN_FORBIDDEN",
      "severity": "FAIL",
      "message": "duck_lower_priority_db of door-intercom is +3.0 dB, but the router may only cut.",
      "recommendation": "Set duck_lower_priority_db to 0 dB or less and lower the other sources instead.",
      "source_id": "door-intercom",
      "t_s": null
    },
    {
      "code": "POSITIVE_GAIN_FORBIDDEN",
      "severity": "FAIL",
      "message": "base_trim_db of spotify is +3.0 dB, but the router may only cut.",
      "recommendation": "Set base_trim_db to 0 dB or less and lower the other sources instead.",
      "source_id": "spotify",
      "t_s": null
    }
  ],
  "transitions": [
    {
      "t_s": 0.0,
      "reason": "SOURCE_START",
      "from_source": null,
      "to_source": "spotify",
      "state": "PLAYING",
      "duck_db": 0.0,
      "exclusive_mute": false,
      "outputs_muted": false,
      "background_source": null,
      "active_gain_db": 0.0,
      "background_gain_db": null,
      "cumulative_play_s": 0.0
    },
    {
      "t_s": 30.2,
      "reason": "DUCK_START",
      "from_source": "spotify",
      "to_source": "door-intercom",
      "state": "DUCKED",
      "duck_db": 0.0,
      "exclusive_mute": false,
      "outputs_muted": false,
      "background_source": "spotify",
      "active_gain_db": -6.0,
      "background_gain_db": 0.0,
      "cumulative_play_s": 30.2
    },
    {
      "t_s": 41.5,
      "reason": "DUCK_RESTORE",
      "from_source": "door-intercom",
      "to_source": "spotify",
      "state": "PLAYING",
      "duck_db": 0.0,
      "exclusive_mute": false,
      "outputs_muted": false,
      "background_source": null,
      "active_gain_db": 0.0,
      "background_gain_db": null,
      "cumulative_play_s": 41.5
    }
  ],
  "summary": {
    "flap_count": 0,
    "duck_events": 1,
    "exclusive_overrides": 0,
    "halt_events": 0,
    "play_cap_stops": 0,
    "transition_count": 3,
    "final_state": "PLAYING",
    "total_cumulative_play_s": 60.0,
    "session_play_s": 60.0,
    "active_source_at_end": "spotify"
  },
  "config": {
    "sources": [
      {
        "id": "door-intercom",
        "kind": "intercom_alert",
        "priority": 80,
        "base_trim_db": -6.0,
        "duck_lower_priority_db": 3.0,
        "exclusive": false,
        "signal_threshold_dbfs": -55.0,
        "silence_hold_s": 1.5,
        "switch_debounce_s": 0.2,
        "max_level_dbfs": null
      },
      {
        "id": "spotify",
        "kind": "spotify_connect",
        "priority": 50,
        "base_trim_db": 3.0,
        "duck_lower_priority_db": 0.0,
        "exclusive": false,
        "signal_threshold_dbfs": -55.0,
        "silence_hold_s": 8.0,
        "switch_debounce_s": 1.0,
        "max_level_dbfs": null
      }
    ],
    "limiter_ceiling_dbfs": -1.0,
    "sweep_ceiling_dbfs": -12.0,
    "identify_ceiling_dbfs": -20.0,
    "play_cap_minutes": 240.0,
    "fallback_to_uncalibrated_output": false,
    "flap_warn_threshold": 3,
    "session_reset_idle_s": 300.0
  },
  "safety_note": "Simulation only: no device was opened, nothing was played and no live setting was changed."
}
```

Exit code: 1

## Your own configuration

`--input` reads a JSON object with `config` and `events`. Save this as `router.json`:

```json
{
  "config": {
    "sources": [
      {"id": "door", "kind": "intercom_alert", "priority": 80, "duck_lower_priority_db": -15},
      {"id": "aux", "kind": "aux_line_in", "priority": 30}
    ]
  },
  "events": [
    {"t_s": 0, "source_id": "aux", "signal_dbfs": -20},
    {"t_s": 60, "source_id": "door", "active": true},
    {"t_s": 70, "source_id": "door", "active": false},
    {"t_s": 90}
  ]
}
```

```sh
python3 -m garage_audio.source_router_engine --input router.json
```

```text
Source router: PASS
  Final state        PLAYING, source aux
  Played             1.5 min
  Transitions        3, of these 1 ducks, 0 exclusive, 0 cap stops, 0 halts
  Flaps              0
Transitions:
        0.0 s  PLAYING            SOURCE_START           - -> aux
       60.5 s  DUCKED             DUCK_START             aux -> door  aux ducked by -15 dB
       75.0 s  PLAYING            DUCK_RESTORE           door -> aux
Findings:
  none
Simulation only: no device was opened, nothing was played and no live setting was changed.
```

Exit code: 0

A source needs `id`, `kind` and `priority`; **the highest number wins**. (In the stored [routing rules](source-routing.md), a separate feature, the lowest wins.)
The kinds are `measurement_sweep`, `speaker_identify`, `intercom_alert`, `spotify_connect`, `airplay`, `music_assistant`, `vinyl_phono` and `aux_line_in`.
The two measurement kinds rank above all others, whatever their number.

| Optional field of a source | Default | Meaning |
|---|---|---|
| `base_trim_db` | 0 | Level trim, 0 dB or less |
| `duck_lower_priority_db` | 0 | Cut on the source below. Below 0 the source is laid over the music instead of replacing it |
| `exclusive` | `true` for measurements, else `false` | Mutes everything below |
| `signal_threshold_dbfs` | -55 | A signal counts from this level on |
| `silence_hold_s` | 5 | How long a silent source keeps the output |
| `switch_debounce_s` | 0.5 | How long a new source must last before it takes over |
| `max_level_dbfs` | none | Planned level of a measurement, checked against its ceiling |

`config` also takes the limits named under [safety invariants](#safety-invariants), `sweep_ceiling_dbfs`, `identify_ceiling_dbfs`, `flap_warn_threshold` (3) and
`session_reset_idle_s` (300).

Each event has a `t_s` in seconds, never before the previous one, and says one of these:

- `source_id` with `signal_dbfs` and/or `active`: the source has this signal until its next event.
- `explicit_stop: true`: releases that source, or all without a `source_id`, without a hold.
- `dac_present: false`: the DAC is lost.
- Only `t_s`: lets time pass. **The simulation ends with the last event**, so add one after the last hold that you want to see.

The play cap starts again only after `session_reset_idle_s` without any signal. Changing the source does not reset it, and neither does an explicit stop by itself.
There is no lower limit for this time except that it must be above 0. A very short value makes every pause a new session, so keep the default unless you have a reason.

**Input guards.** A file may have at most 1 MiB and 20 levels of nesting, with at most 64 sources and 100000 events. Unknown fields, duplicate keys, `NaN`, infinities and
`true` in place of a number are refused. All of these give one `error:` line on stderr and exit code 2; with `--json`, stdout also gets an object with `code` and `message`.

## See also

- [Gain staging](gain-staging.md) and the [limiter advisor](limiter-advisor.md) for the levels behind the router.
- [Hearing safety advisor](hearing-safety-advisor.md) for what 4 hours at a given level mean for your ears.
- [Measurement workflow](measurement-workflow.md) for real sweeps.
