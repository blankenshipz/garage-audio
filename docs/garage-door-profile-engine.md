# Garage door profile engine

A tuning that is fine behind a closed roll-up door can be a noise complaint once the door goes up. This engine takes the state of the door,
predicts the level at the property line, and says which of two setups should be active: the closed-door profile, or an open-door profile that
cuts just enough to stay at the neighbor limit. The code is in `garage_audio/garage_door_profile_engine.py` (standard library only).

It is read-only. It reads no sensor, plays nothing, writes no file, uses no network and applies nothing: your automation supplies the door
state and how long it has lasted, and decides what to do with the answer.

**It is a prediction, not a measurement.** Measure at the property line, and look up your local limit. The default limit is only an example.

## Why the open door matters so much

**The wall is gone.** A closed insulated door lets about 1/400 of the sound energy through. An opening lets all of it through, so the opening
decides the result, however good the rest of the facade is. For the default two-car facade (door 4.88 m x 2.13 m in a wall of 6.5 m x 2.7 m):

| Door | Door alone | Facade, closed | Facade, open | Drop |
|---|---:|---:|---:|---:|
| `insulated_steel_r16` | 26 dB | 27.2 dB | 2.3 dB | 25.0 dB |
| `solid_wood` | 22 dB | 23.8 dB | 2.3 dB | 21.6 dB |
| `uninsulated_steel` | 20 dB | 22.0 dB | 2.3 dB | 19.7 dB |

So expect to lose 15 to 25 dB. Most of it goes with the first crack: the insulated door loses more than 10 dB when it is only 5 % open.

**The bass changes too.** The closed door is a boundary that supports the bass inside. When it opens, the engine estimates a loss of 3 to 6 dB
in the garage, as the [open door advisor](open-door-advisor.md) does. The obvious reaction, to turn the bass up, is the wrong one: long
wavelengths pass fences and house walls easily, so the boost goes to the neighbor, and it costs amplifier headroom and cone excursion. The
engine reports the loss with the warning `CABIN_BASS_LOSS_DO_NOT_BOOST` and never compensates it.

## Quick start

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.garage_door_profile_engine --list-presets
```

```text
closed_insulated_2car_daytime      Insulated two-car door closed, daytime
open_door_evening_neighbor_trim    Door fully open for two minutes in the evening
partial_door_quiet_hours_bass_cut  Door 30 % open for ventilation in quiet hours
brief_door_crack_debouncing        Door cracked open four seconds ago
unsafe_boost_open_door_bass        REFUSED: asks for a bass boost with the door open
unsafe_ordinance_override          REFUSED: asks to ignore the neighbor limit
```

The door has been fully open for two minutes in the evening:

```sh
python3 -m garage_audio.garage_door_profile_engine --preset open_door_evening_neighbor_trim
```

```text
Preset:            open_door_evening_neighbor_trim
Door:              DOOR_OPEN, 100 % open, for 120 s
Transmission loss: 2.3 dB (closed 27.2 dB)
Property line:     54.2 dBA, limit 50 dBA
Decision:          SWITCH_TO_OPEN_PROFILE (debounce_elapsed)
Trim:              -4.2 dB, then 50.0 dBA
Bass shelf:        0.0 dB at 100 Hz
Cabin bass:        -6.0 dB
WARNING CABIN_BASS_LOSS_DO_NOT_BOOST: The open door costs about 6.0 dB of bass inside. Do not boost bass or raise the volume to get it back.
WARNING NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED: The property line would be 4.2 dB above the limit; the profile cuts that much.
```

The same as JSON, for an automation:

```sh
python3 -m garage_audio.garage_door_profile_engine --preset open_door_evening_neighbor_trim --json
```

```json
{
  "schema_version": 1,
  "preset": "open_door_evening_neighbor_trim",
  "door_state": "DOOR_OPEN",
  "door_open_fraction": 1.0,
  "door_construction": "insulated_steel_r16",
  "indoor_spl_dba": 80.0,
  "property_line_m": 15.0,
  "neighbor_limit_dba": 50.0,
  "quiet_hours_active": false,
  "debounce_sec": 15.0,
  "door_state_duration_sec": 120.0,
  "door_area_m2": 10.3944,
  "facade_area_m2": 17.55,
  "tl_closed_db": 27.2229,
  "tl_effective_db": 2.2718,
  "tl_drop_db": 24.9511,
  "propagation_loss_db": 23.5218,
  "spl_property_line_dba": 54.2064,
  "door_open_trim_db": -4.2064,
  "cabin_bass_loss_db": -6.0,
  "switch_decision": "SWITCH_TO_OPEN_PROFILE",
  "switch_reason": "debounce_elapsed",
  "active_profile": "open",
  "applied_trim_db": -4.2064,
  "spl_property_line_after_trim_dba": 50.0,
  "quiet_hours_bass_cut_db": 0.0,
  "dsp": {
    "master_gain_db": -4.2064,
    "bass_shelf_hz": 100.0,
    "bass_shelf_gain_db": 0.0,
    "bass_shelf_q": 0.7071,
    "limiter_dbfs": -1.0
  },
  "warnings": [
    {
      "code": "CABIN_BASS_LOSS_DO_NOT_BOOST",
      "message": "The open door costs about 6.0 dB of bass inside. Do not boost bass or raise the volume to get it back."
    },
    {
      "code": "NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED",
      "message": "The property line would be 4.2 dB above the limit; the profile cuts that much."
    }
  ]
}
```

The door is 30 % open in quiet hours, which adds a bass cut. This is the CamillaDSP configuration:

```sh
python3 -m garage_audio.garage_door_profile_engine --preset partial_door_quiet_hours_bass_cut --emit-yaml
```

```yaml
# Cut-only garage door profile by garage_audio.garage_door_profile_engine.
# Decision: SWITCH_TO_PARTIAL_PROFILE, active profile: partial.
# Replace the device placeholders. Start with the volume down.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  door_profile_trim:
    type: "Gain"
    parameters:
      gain: -2.0099
      scale: "dB"
  bass_shelf_cut:
    type: "Biquad"
    parameters:
      type: "Lowshelf"
      freq: 100.0
      q: 0.7071
      gain: -3.0
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["door_profile_trim", "bass_shelf_cut", "output_limiter"]
```

The configuration has a stereo pipeline and placeholder devices. Put your own devices in, or copy only the gain and the shelf into your
existing configuration. Do not replace an active crossover with it: it has none, and tweeters need their high-pass.

Any value of a preset can be replaced. `--help` lists the options:

```sh
python3 -m garage_audio.garage_door_profile_engine --preset open_door_evening_neighbor_trim --door-construction solid_wood --indoor-spl-dba 70
```

```text
Preset:            open_door_evening_neighbor_trim
Door:              DOOR_OPEN, 100 % open, for 120 s
Transmission loss: 2.3 dB (closed 23.8 dB)
Property line:     44.2 dBA, limit 50 dBA
Decision:          SWITCH_TO_OPEN_PROFILE (debounce_elapsed)
Trim:              0.0 dB, then 44.2 dBA
Bass shelf:        0.0 dB at 100 Hz
Cabin bass:        -6.0 dB
WARNING CABIN_BASS_LOSS_DO_NOT_BOOST: The open door costs about 6.0 dB of bass inside. Do not boost bass or raise the volume to get it back.
```

## Switching without flapping

Somebody takes out the trash: the door opens and closes within ten seconds. Two volume jumps would be worse than the short leak, so an open
door has to stay open for `debounce_sec` (default 15 s) before the profile changes. The rules apply in this order:

| Condition | `switch_decision` | Active profile |
|---|---|---|
| Door closed | `STAY_CLOSED_PROFILE` | closed, at once |
| Open for `debounce_sec` or longer | `SWITCH_TO_PARTIAL_PROFILE` or `SWITCH_TO_OPEN_PROFILE` | partial or open |
| Shorter, but **more than 6 dB** above the limit | `SWITCH_TO_OPEN_PROFILE` | open, at once, also for a partly open door |
| Shorter | `HOLD_CLOSED_DEBOUNCING` | closed |

The third rule is the critical spike: that much excess is not worth waiting for. It has the warning `CRITICAL_SPIKE_DEBOUNCE_BYPASSED`. The cut
always follows the real opening, so when a spike with a partly open door becomes `SWITCH_TO_PARTIAL_PROFILE` later, nothing audible changes.

```sh
python3 -m garage_audio.garage_door_profile_engine --preset brief_door_crack_debouncing
```

```text
Preset:            brief_door_crack_debouncing
Door:              DOOR_PARTIAL, 15 % open, for 4 s
Transmission loss: 10.4 dB (closed 27.2 dB)
Property line:     41.0 dBA, limit 50 dBA
Decision:          HOLD_CLOSED_DEBOUNCING (debouncing)
Trim:              0.0 dB, then 41.0 dBA
Bass shelf:        0.0 dB at 100 Hz
Cabin bass:        -3.5 dB
WARNING CABIN_BASS_LOSS_DO_NOT_BOOST: The open door costs about 3.5 dB of bass inside. Do not boost bass or raise the volume to get it back.
```

**While it holds, the level can be above the limit by up to 6 dB.** The warning is then `NEIGHBOR_LIMIT_EXCEEDED_WHILE_DEBOUNCING`. If your
ordinance has no tolerance for that, use `--debounce-sec 0`. A debounce above 60 s gives the warning `LONG_DEBOUNCE`.

The engine keeps no state. The caller restarts `door_state_duration_sec` when the door leaves the closed position, not at every reading. Closing
is not debounced, so ramp the volume when you apply a change.

## The model and its limits

With `f` = `door_open_fraction`, door area `Ad` and facade area `Af` (which includes the door):

```text
tau_door_eff          = (1 - f) * 10^(-TL_door / 10) + f
tau_facade            = (Ad * tau_door_eff + (Af - Ad) * 10^(-30 / 10)) / Af
tl_effective_db       = -10 * log10(tau_facade)
spl_property_line_dba = indoor_spl_dba - tl_effective_db - 20 * log10(max(property_line_m, 1) / 1)
door_open_trim_db     = min(0, neighbor_limit_dba - spl_property_line_dba)
cabin_bass_loss_db    = 0 if f = 0, else -(3 + 3 * f)
```

- The wall around the door is taken at 30 dB. All transmission losses are typical single numbers; worn seals make a door much worse.
- `door_open_fraction` is authoritative: 0 is `DOOR_CLOSED`, 0.9 and above `DOOR_OPEN`, the rest `DOOR_PARTIAL`. A `door_state` that disagrees is
  refused. If only the state is given, the fraction is 0, 0.5 or 1.
- `indoor_spl_dba` is the level **before** the engine's trim, with your present master gain. Measuring while the trim is active and feeding that
  back removes the trim again.
- `door_open_trim_db` is what the present opening needs. `applied_trim_db` is what the active profile does; the two differ only while it holds.
- In quiet hours a partial or open profile also gets a low shelf of -3 dB at 100 Hz, with the warning `QUIET_HOURS_BASS_CUT`. The predicted level takes
  no credit for it.
- `NEIGHBOR_LIMIT_EXCEEDED_TRIM_APPLIED` means that the limit would be exceeded and that the trim prevents it.
- Not modeled: octave bands, dBC, fences, wind and reflections. A dBA value can pass while the bass annoys. For that, use the
  [acoustic leakage and neighbor engine](acoustic-leakage-neighbor-engine.md).

## Safety bounds and exit codes

| Exit | Meaning |
|---:|---|
| 0 | Evaluated, with or without warnings |
| 2 | Refused, or invalid arguments. The code is on stderr, and with `--json` also on stdout |

There is no override for any of these refusals:

| Refused | Code |
|---|---|
| `allow_bass_boost_when_open` | `BASS_BOOST_WHEN_OPEN_REFUSED` |
| `allow_ordinance_violation` | `ORDINANCE_VIOLATION_REFUSED` |
| A master or shelf gain above 0 dB | `POSITIVE_GAIN_REFUSED` |
| Shelf Q above 0.7071 | `SHELF_Q_OUT_OF_RANGE` |
| Limiter outside -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_RANGE` |
| Door fraction outside 0 to 1 | `DOOR_OPEN_FRACTION_OUT_OF_RANGE` |
| Property line at 0 m or less | `PROPERTY_LINE_NOT_POSITIVE` |
| Indoor level outside 30 to 125 dBA | `INDOOR_SPL_OUT_OF_RANGE` |
| Neighbor limit outside 25 to 90 dBA | `NEIGHBOR_LIMIT_OUT_OF_RANGE` |
| Negative debounce or duration | `DEBOUNCE_NEGATIVE`, `DOOR_STATE_DURATION_NEGATIVE` |

NaN, infinities, unknown fields, unknown names and impossible areas are refused as well.

```sh
python3 -m garage_audio.garage_door_profile_engine --preset unsafe_boost_open_door_bass; echo "exit $?"
```

```text
error: BASS_BOOST_WHEN_OPEN_REFUSED: bass lost through an open door is never boosted; there is no override
exit 2
```

Every configuration goes through the [DSP linter](dsp-linter.md) before it is printed, and must have no violation and no warning.

## From Python

```python
from garage_audio.garage_door_profile_engine import emit_yaml, evaluate

report = evaluate({'door_open_fraction': 1.0, 'indoor_spl_dba': 82.0, 'property_line_m': 12.0,
                   'neighbor_limit_dba': 50.0, 'door_state_duration_sec': 30.0})
print(report['switch_decision'], report['applied_trim_db'])
print(emit_yaml(report))
```

A refused request raises `DoorProfileError`, with the code in `.code`.
