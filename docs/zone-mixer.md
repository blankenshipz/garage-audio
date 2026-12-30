# Zone mixer

One DAC, several places to listen: the main shop, the workbench, the driveway and a pair of headphones. The zone mixer checks a plan for
which source plays in which zone, what happens when the doorbell rings or a measurement starts, and whether that is safe for the speakers. A
plan that passes can be printed as a CamillaDSP configuration. The code is in `garage_audio/zone_mixer.py` (standard library only).

**It is a read-only planner.** It never plays audio, opens a device or changes a setting. Read the [engine limits](#honest-engine-limits)
before you use its output on hardware.

## Why it matters in a garage

| Zone | Typical sources | What goes wrong without a plan |
|---|---|---|
| Main shop, 2.1 | Spotify, AirPlay, phono | Three sources at full level add up to +9.5 dB and drive the limiter all day |
| Workbench, nearfield | Spotify, phono | Nobody hears the doorbell over the music |
| Outdoor driveway | AirPlay | An indoor announcement interrupts the guests outside |
| Headphone monitor | Any | Somebody is wearing them when a loud event starts |
| Any zone with a microphone | Intercom | The microphone hears its own speaker and howls |
| Every zone | Measurement sweep, channel identify | Music spoils the measurement, or a test tone reaches a tweeter too loud |

The mixer answers these with four rules: every extra source lowers all sources of its zone, announcements lower the music only where a
zone subscribes to them, test signals silence everything else, and nothing is ever boosted.

## Quick start

Run every command from the root of the checkout. The text outputs on this page are complete and unchanged; the [YAML](#camilladsp-output)
is an excerpt.

```sh
python3 -m garage_audio.zone_mixer --list-presets; echo "exit $?"
```

```text
Presets:
  workshop-3zone                  PASS  three music sources in three zones, with summing headroom
  intercom-ducking-rig            PASS  intercom and doorbell over music; try --simulate-event intercom
  biamp-shop-sub-headphones       PASS  bi-amp mains, a ported subwoofer and a headphone monitor
  measurement-sweep-override      PASS  sweep and identify over music; try --simulate-event measurement_sweep
  fail-dac-channel-collision      FAIL  two zones claim the same DAC channel
  fail-mic-feedback-loop          FAIL  a live intercom microphone plays in its own room
  fail-unprotected-tweeter        FAIL  a tweeter zone without a high-pass
  fail-positive-gain-bad-limiter  FAIL  a send that boosts, and a limiter at 0 dBFS
exit 0
```

The verdict in the list is the one for `normal`. The four `fail-` presets are unsafe on purpose, to show what a refusal looks like.

## Real-world setups

### Three zones with summing headroom

```sh
python3 -m garage_audio.zone_mixer --preset workshop-3zone; echo "exit $?"
```

```text
Zone mixer: PASS
  Matrix  Workshop with three zones
  Event   normal (priority 4)
Zone main_shop (fullrange, DAC 0, 1, 2): 3 playing, summing -9.54 dB, trim -3 dB, ceiling -1 dBFS
  spotify          music          -12.54 dB with trim (send 0) on DAC 0, 1, 2
  airplay          music          -15.54 dB with trim (send -3) on DAC 0, 1, 2
  phono            music          -12.54 dB with trim (send 0) on DAC 0, 1, 2
Zone workbench (fullrange, DAC 3, 4): 2 playing, summing -6.02 dB, trim -6 dB, ceiling -3 dBFS
  spotify          music          -15.02 dB with trim (send -3) on DAC 3, 4
  phono            music          -15.02 dB with trim (send -3) on DAC 3, 4
Zone driveway (fullrange, DAC 5, 6): 1 playing, summing 0.00 dB, trim -9 dB, ceiling -6 dBFS
  airplay          music          -15.00 dB with trim (send -6) on DAC 5, 6
Checks:
  [PASS] DAC_CHANNELS_OK: Every DAC channel belongs to one zone at most.
  [PASS] CAPTURE_CHANNELS_OK: Every capture channel belongs to one source at most.
  [PASS] FEEDBACK_OK: No live microphone feeds a zone with a microphone in the same room.
  [PASS] TWEETER_HIGHPASS_OK: Every tweeter zone has a high-pass of 800 Hz or more.
  [PASS] SUBSONIC_HIGHPASS_OK: Every ported subwoofer zone has a subsonic high-pass that fits its tuning.
  [PASS] CUT_ONLY_OK: No send, trim or duck gain is above 0 dB.
  [PASS] LIMITER_OK: Every limiter is from -12 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: No source may play longer than 240 minutes.
Notes:
  - The third channel of the main shop feeds a powered subwoofer, which has its own low-pass.
Read-only: nothing was changed and no sound was played.
exit 0
```

Each zone counts only the sources that play in it. Three sources in the main shop cost 9.54 dB each, two at the workbench 6.02 dB, and
the single one in the driveway nothing.

| `summing_mode` | Cut for each of k sources | 2 sources | 3 sources | 4 sources | Use |
|---|---|---|---|---|---|
| `coherent` (default) | 20 log10(k) dB | -6.02 dB | -9.54 dB | -12.04 dB | Always safe: the sum cannot exceed 0 dBFS |
| `uncorrelated` | 10 log10(k) dB | -3.01 dB | -4.77 dB | -6.02 dB | Louder, for unrelated music. Warns if the peaks can exceed 0 dBFS |

A source counts as soon as it has an unmuted send, even while it is paused. If only one ever plays at a time, mute the others in the matrix
to get the level back.

### Intercom and doorbell

The main shop and the workbench subscribe to announcements (`duck_subscribe`), the driveway and the headphones do not:

```sh
python3 -m garage_audio.zone_mixer --preset intercom-ducking-rig --simulate-event intercom; echo "exit $?"
```

```text
Zone mixer: PASS
  Matrix  Shop with intercom and doorbell
  Event   intercom (priority 3)
Zone main_shop (fullrange, DAC 0, 1): 3 playing, summing -9.54 dB, trim -3 dB, ceiling -1 dBFS
  spotify          music          -30.54 dB with trim (send 0, duck -18) on DAC 0, 1
  shop_intercom    announcement   -15.54 dB with trim (send -3) on DAC 0, 1
  doorbell         announcement   -18.54 dB with trim (send -6) on DAC 0, 1
  duck: attack 40 ms, hold 800 ms, release 1200 ms
Zone workbench (fullrange, DAC 2, 3): 3 playing, summing -9.54 dB, trim -6 dB, ceiling -3 dBFS
  spotify          music          -32.54 dB with trim (send -3, duck -14) on DAC 2, 3
  shop_intercom    announcement   -18.54 dB with trim (send -3) on DAC 2, 3
  doorbell         announcement   -21.54 dB with trim (send -6) on DAC 2, 3
  duck: attack 60 ms, hold 600 ms, release 900 ms
Zone driveway (fullrange, DAC 4, 5): 1 playing, summing 0.00 dB, trim -9 dB, ceiling -6 dBFS
  airplay          music           -9.00 dB with trim (send 0) on DAC 4, 5
Zone headphones (headphone, DAC 6, 7): 2 playing, summing -6.02 dB, trim -12 dB, ceiling -9 dBFS
  spotify          music          -24.02 dB with trim (send -6) on DAC 6, 7
  airplay          music          -24.02 dB with trim (send -6) on DAC 6, 7
Checks:
  [PASS] DAC_CHANNELS_OK: Every DAC channel belongs to one zone at most.
  [PASS] CAPTURE_CHANNELS_OK: Every capture channel belongs to one source at most.
  [PASS] FEEDBACK_OK: No live microphone feeds a zone with a microphone in the same room.
  [PASS] TWEETER_HIGHPASS_OK: Every tweeter zone has a high-pass of 800 Hz or more.
  [PASS] SUBSONIC_HIGHPASS_OK: Every ported subwoofer zone has a subsonic high-pass that fits its tuning.
  [PASS] CUT_ONLY_OK: No send, trim or duck gain is above 0 dB.
  [PASS] LIMITER_OK: Every limiter is from -12 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: No source may play longer than 240 minutes.
Notes:
  - The intercom microphone is in the house, not in one of these zones.
  - Whoever switches the routing has to apply the attack, hold and release times: the graph is static.
Read-only: nothing was changed and no sound was played.
exit 0
```

- **Subscribed zones:** the music drops by `duck_db`, here 18 and 14 dB, and the announcement plays. The two announcement sources also count
  for the summing headroom, so the music drops by 27.5 dB in total in the main shop.
- **Unsubscribed zones:** exactly as in `normal`. An intercom source with a send to such a zone is not heard there, which gives a warning.
- `intercom`, `intercom_announce`, `doorbell` and `phone_call` route in the same way: each opens all unmuted `intercom` sources. The name
  tells your controller what happened. It does not select the doorbell alone.
- `doorbell` and `phone_call` also make sense without an intercom source, to lower the music only. The other two then warn.

### Bi-amp, ported subwoofer and headphones

```sh
python3 -m garage_audio.zone_mixer --preset biamp-shop-sub-headphones; echo "exit $?"
```

```text
Zone mixer: PASS
  Matrix  Bi-amp shop with subwoofer and headphones
  Event   normal (priority 4)
Zone woofers (fullrange, DAC 0, 1): 2 playing, summing -6.02 dB, trim -3 dB, ceiling -1 dBFS
  spotify          music           -9.02 dB with trim (send 0) on DAC 0, 1
  phono            music           -9.02 dB with trim (send 0) on DAC 0, 1
Zone tweeters (tweeter, DAC 2, 3): 2 playing, summing -6.02 dB, trim -6 dB, ceiling -6 dBFS
  spotify          music          -12.02 dB with trim (send 0) on DAC 2, 3
  phono            music          -12.02 dB with trim (send 0) on DAC 2, 3
Zone sub (subwoofer, DAC 4): 2 playing, summing -6.02 dB, trim -4 dB, ceiling -3 dBFS
  spotify          music          -10.02 dB with trim (send 0) on DAC 4
  phono            music          -10.02 dB with trim (send 0) on DAC 4
Zone headphones (headphone, DAC 6, 7): 2 playing, summing -6.02 dB, trim -12 dB, ceiling -9 dBFS
  spotify          music          -18.02 dB with trim (send 0) on DAC 6, 7
  phono            music          -18.02 dB with trim (send 0) on DAC 6, 7
Checks:
  [PASS] DAC_CHANNELS_OK: Every DAC channel belongs to one zone at most.
  [PASS] CAPTURE_CHANNELS_OK: Every capture channel belongs to one source at most.
  [PASS] FEEDBACK_OK: No live microphone feeds a zone with a microphone in the same room.
  [PASS] TWEETER_HIGHPASS_OK: Every tweeter zone has a high-pass of 800 Hz or more.
  [PASS] SUBSONIC_HIGHPASS_OK: Every ported subwoofer zone has a subsonic high-pass that fits its tuning.
  [PASS] CUT_ONLY_OK: No send, trim or duck gain is above 0 dB.
  [PASS] LIMITER_OK: Every limiter is from -12 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: No source may play longer than 240 minutes.
Notes:
  - The woofers need a low-pass at the crossover frequency, which is not part of this matrix.
  - No low-pass is part of this matrix: the subwoofer needs its own.
Read-only: nothing was changed and no sound was played.
exit 0
```

The tweeters have a high-pass at 2000 Hz, and the subwoofer, tuned to 32 Hz, a subsonic one at 25 Hz, above the required 24 Hz. The headphones
do not subscribe to announcements. Remove either high-pass and the verdict is FAIL. The note about the missing low-pass is important: see the
[limits](#honest-engine-limits), and the [crossover guide](guides/active-biamp-crossover-guide.md) for the rest of the work.

### Measurement sweep

```sh
python3 -m garage_audio.zone_mixer --preset measurement-sweep-override --simulate-event measurement_sweep; echo "exit $?"
```

```text
Zone mixer: PASS
  Matrix  Shop ready for measurement
  Event   measurement_sweep (priority 2)
Zone main_shop (fullrange, DAC 0, 1): 1 playing, summing 0.00 dB, trim -3 dB, ceiling -12 dBFS
  sweep            sweep          -15.00 dB with trim (send 0, override -12) on DAC 0, 1
Zone workbench (fullrange, DAC 2, 3): 0 playing, summing 0.00 dB, trim -6 dB, ceiling -12 dBFS
Zone sub (subwoofer, DAC 4): 1 playing, summing 0.00 dB, trim -4 dB, ceiling -12 dBFS
  sweep            sweep          -19.00 dB with trim (send -15) on DAC 4
Silent: spotify (muted_by_measurement_sweep), airplay (muted_by_measurement_sweep), identify (muted_by_measurement_sweep)
Checks:
  [PASS] DAC_CHANNELS_OK: Every DAC channel belongs to one zone at most.
  [PASS] CAPTURE_CHANNELS_OK: Every capture channel belongs to one source at most.
  [PASS] FEEDBACK_OK: No live microphone feeds a zone with a microphone in the same room.
  [PASS] TWEETER_HIGHPASS_OK: Every tweeter zone has a high-pass of 800 Hz or more.
  [PASS] SUBSONIC_HIGHPASS_OK: Every ported subwoofer zone has a subsonic high-pass that fits its tuning.
  [PASS] CUT_ONLY_OK: No send, trim or duck gain is above 0 dB.
  [PASS] LIMITER_OK: Every limiter is from -12 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: No source may play longer than 240 minutes.
Notes:
  - measurement_sweep overrides everything else: music is muted, and a ceiling of -12 dBFS applies.
  - No low-pass is part of this matrix: the subwoofer needs its own.
Read-only: nothing was changed and no sound was played.
exit 0
```

All music is muted, and the sweep plays only where it has a send, at -12 dBFS at most. A quieter send stays quieter, as for the subwoofer.
The trim lowers it further.

### Direct identify

This answers "which speaker is on DAC channel 2?":

```sh
python3 -m garage_audio.zone_mixer --preset measurement-sweep-override --simulate-event direct_identify --target-channel 2; echo "exit $?"
```

```text
Zone mixer: PASS
  Matrix  Shop ready for measurement
  Event   direct_identify (priority 1)
Zone main_shop (fullrange, DAC 0, 1): 0 playing, summing 0.00 dB, trim -3 dB, ceiling -20 dBFS
Zone workbench (fullrange, DAC 2, 3): 1 playing, summing 0.00 dB, trim -6 dB, ceiling -20 dBFS
  identify         identify       -26.00 dB with trim (send 0, override -20) on DAC 2
Zone sub (subwoofer, DAC 4): 0 playing, summing 0.00 dB, trim -4 dB, ceiling -20 dBFS
Silent: spotify (muted_by_direct_identify), airplay (muted_by_direct_identify), sweep (muted_by_direct_identify)
Checks:
  [PASS] DAC_CHANNELS_OK: Every DAC channel belongs to one zone at most.
  [PASS] CAPTURE_CHANNELS_OK: Every capture channel belongs to one source at most.
  [PASS] FEEDBACK_OK: No live microphone feeds a zone with a microphone in the same room.
  [PASS] TWEETER_HIGHPASS_OK: Every tweeter zone has a high-pass of 800 Hz or more.
  [PASS] SUBSONIC_HIGHPASS_OK: Every ported subwoofer zone has a subsonic high-pass that fits its tuning.
  [PASS] CUT_ONLY_OK: No send, trim or duck gain is above 0 dB.
  [PASS] LIMITER_OK: Every limiter is from -12 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: No source may play longer than 240 minutes.
Notes:
  - direct_identify overrides everything else: music is muted, and a ceiling of -20 dBFS applies.
  - Only DAC channel 2 may play.
  - No low-pass is part of this matrix: the subwoofer needs its own.
Read-only: nothing was changed and no sound was played.
exit 0
```

Only channel 2 plays, not its stereo partner 3, at -20 dBFS at most before the trim of the zone. The identify source needs no send to that
zone. Channels count from 0, as in CamillaDSP. A channel that belongs to no zone is refused, because no filter would protect its speaker.

### A plan that fails

```sh
python3 -m garage_audio.zone_mixer --preset fail-mic-feedback-loop; echo "exit $?"
```

```text
Zone mixer: FAIL
  Matrix  Intercom into its own room
  Event   normal (priority 4)
Zone main_shop (fullrange, DAC 0, 1): 1 playing, summing 0.00 dB, trim -3 dB, ceiling -1 dBFS
  spotify          music           -3.00 dB with trim (send 0) on DAC 0, 1
Zone workbench (fullrange, DAC 2, 3): 0 playing, summing 0.00 dB, trim -6 dB, ceiling -3 dBFS
Silent: shop_intercom (not_part_of_event)
Checks:
  [FAIL] MIC_FEEDBACK_LOOP: The live microphone "shop_intercom" feeds zone "main_shop", which has a microphone in the same room. It can howl: mute this send.
  [PASS] DAC_CHANNELS_OK: Every DAC channel belongs to one zone at most.
  [PASS] CAPTURE_CHANNELS_OK: Every capture channel belongs to one source at most.
  [PASS] TWEETER_HIGHPASS_OK: Every tweeter zone has a high-pass of 800 Hz or more.
  [PASS] SUBSONIC_HIGHPASS_OK: Every ported subwoofer zone has a subsonic high-pass that fits its tuning.
  [PASS] CUT_ONLY_OK: No send, trim or duck gain is above 0 dB.
  [PASS] LIMITER_OK: Every limiter is from -12 to -0.1 dBFS.
  [PASS] PLAY_CAP_OK: No source may play longer than 240 minutes.
Read-only: nothing was changed and no sound was played.
exit 1
```

The verdict is about the matrix and not only about the event: the intercom is silent in `normal`, and the plan still fails, because the next
announcement would howl. The [feedback margin advisor](feedback-margin-advisor.md) helps where a microphone and a speaker have to share a room.

## Priority ladder

An event with a higher priority replaces the lower ones. Pass one event at a time, the highest that is active.

| Priority | Event | What plays | Ceiling | Music |
|---|---|---|---|---|
| 1 | `direct_identify` | One identify source on a single DAC channel | -20 dBFS | Muted in all zones |
| 2 | `measurement_sweep` | Sweep sources through their sends | -12 dBFS | Muted in all zones |
| 3 | `intercom`, `intercom_announce`, `doorbell`, `phone_call` | Music and intercom sources | Limiter of the zone | Lowered by 12 to 24 dB in subscribed zones, unchanged in the others |
| 4 | `normal` | Music | Limiter of the zone | At its normal level |

If the source of event 1 or 2 is missing or muted, everything is silent and the verdict is WARN. Music does not come back by itself.

## Safety invariants

Each of these is a hard FAIL: exit status 1, and no YAML is written.

| Check | Rule | Code |
|---|---|---|
| DAC channels | A channel belongs to one zone at most | `DAC_CHANNEL_COLLISION` |
| Capture channels | A channel belongs to one source at most | `CAPTURE_CHANNEL_COLLISION` |
| Feedback | No live microphone (`live_mic`) has an unmuted send to a zone with `co_located_mic` | `MIC_FEEDBACK_LOOP` |
| Tweeter | `hpf_hz` is stated and at least 800 Hz | `TWEETER_UNPROTECTED` |
| Ported subwoofer | `subsonic_hpf_hz` is stated and at least 0.75 × `port_tune_hz` | `SUBSONIC_UNPROTECTED` |
| Ported subwoofer | `port_tune_hz` is stated | `PORT_TUNING_MISSING` |
| Cut-only | No send, trim or duck gain is above 0 dB, not even a muted one | `POSITIVE_SEND_GAIN`, `POSITIVE_TRIM`, `POSITIVE_DUCK` |
| Limiter | `limiter_dbfs` is from -12 to -0.1 dBFS | `LIMITER_OUT_OF_RANGE` |
| Play cap | `max_play_minutes` is at most 240, which is 4 hours | `PLAY_CAP_EXCEEDED` |

A subwoofer zone counts as ported if `ported` is true or `port_tune_hz` is stated. The compiled configuration is checked for boosts once more
before it is printed, and the limiter is the last step on every zone channel. 800 Hz is only the lowest value that is accepted: use the
high-pass from the data sheet of your tweeter. The project-wide rules are in the [safety invariants](guides/safety-invariants.md).

## Your own matrix

Save this as `matrix.json`. Everything that is left out has a safe default:

```json
{
  "name": "Two zones and a doorbell",
  "sources": [
    {"id": "spotify", "kind": "spotify", "capture_channels": [0, 1]},
    {"id": "doorbell", "kind": "intercom", "capture_channels": [2], "live_mic": false}
  ],
  "zones": [
    {"id": "shop", "name": "Main Shop", "role": "fullrange", "dac_channels": [0, 1], "trim_db": -3, "duck_db": -18},
    {"id": "sub", "name": "Ported Sub", "role": "subwoofer", "dac_channels": [2], "trim_db": -4,
     "ported": true, "port_tune_hz": 32, "subsonic_hpf_hz": 25}
  ],
  "sends": [
    {"source_id": "spotify", "zone_id": "shop"},
    {"source_id": "spotify", "zone_id": "sub"},
    {"source_id": "doorbell", "zone_id": "shop", "gain_db": -6}
  ]
}
```

```sh
python3 -m garage_audio.zone_mixer --input matrix.json --simulate-event doorbell
```

- **Source kinds:** `spotify`, `airplay`, `phono_aux` and `custom` are music. `intercom`, `measurement_sweep` and `direct_identify` play only
  in their events. An `intercom` counts as a live microphone unless `live_mic` is false.
- **Zone roles:** `fullrange`, `subwoofer`, `tweeter` and `headphone`. The role decides which protection is required, so state it honestly.
- **Ducking:** `duck_db` from -24 to -12 (default -18), `duck_attack_ms` 50, `duck_hold_ms` 500, `duck_release_ms` 800.
- **Stereo:** left and right alternate over the channels of a zone. A leftover last channel, and every channel of a subwoofer zone, gets the
  mono sum.

| Option | Effect |
|---|---|
| `--preset NAME`, `--all`, `--list-presets`, `--input FILE` | What to evaluate; exactly one of them. `--input -` reads stdin |
| `--simulate-event EVENT` | One event of the [ladder](#priority-ladder), by default `normal` |
| `--target-channel N` | The DAC channel for `direct_identify`, from 0 |
| `--emit-yaml` | Print the CamillaDSP configuration instead of the report |
| `--json` | Print JSON; with `--emit-yaml`, the configuration is a field of it |

| Exit status | Meaning |
|---|---|
| 0 | PASS or WARN |
| 1 | FAIL |
| 2 | Invalid input or wrong arguments, with one `error:` line on stderr |

A reader that stops early, such as `head`, does not change the status of the command itself.

From Python:

```python
from garage_audio.zone_mixer import compile_camilladsp_yaml, evaluate_routing, get_preset

matrix = get_preset('intercom-ducking-rig')
report = evaluate_routing(matrix, 'doorbell')
print(report.verdict, report.zone('main_shop').ducked)      # PASS True
text = compile_camilladsp_yaml(matrix, 'doorbell')          # raises ZoneMixerError for a matrix that fails
```

## CamillaDSP output

```sh
python3 -m garage_audio.zone_mixer --preset biamp-shop-sub-headphones --emit-yaml
```

It starts with the placeholder devices:

```yaml
# Generated by garage_audio.zone_mixer for the event normal. Cut-only.
# Stdin and Stdout are placeholders for the reviewed capture and playback devices.
title: "Bi-amp shop with subwoofer and headphones"
description: "garage_audio.zone_mixer, event normal"
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 4
    format: F32_LE
  playback:
    type: Stdout
    channels: 8
    format: F32_LE
```

These are the filters of the tweeter zone:

```yaml
  tweeters_hpf:
    type: Biquad
    parameters:
      type: Highpass
      freq: 2000.0
      q: 0.7071067812
  tweeters_trim:
    type: Gain
    parameters:
      gain: -6.0
      inverted: false
      scale: dB
  tweeters_limiter:
    type: Limiter
    parameters:
      clip_limit: -6.0
      soft_clip: false
```

And this is its part of the pipeline. The same second-order high-pass twice is a Linkwitz-Riley filter with 24 dB per octave, and the limiter
comes last:

```yaml
  - type: Filter
    channels:
      - 2
      - 3
    names:
      - tweeters_hpf
      - tweeters_hpf
  - type: Filter
    channels:
      - 2
      - 3
    names:
      - tweeters_trim
  - type: Filter
    channels:
      - 2
      - 3
    names:
      - tweeters_limiter
```

A DAC channel without a playing source is left out of the mixer, which makes it silent.

## Honest engine limits

- **Each configuration is one static state for one event.** CamillaDSP has no ducker. `duck_attack_ms`, `duck_hold_ms` and `duck_release_ms`
  are checked, reported and written as a comment, but nothing here applies them. An external controller has to detect the event, switch the
  configuration and make the transition smooth. Loading the ducked file directly is a jump in level.
- **There is no low-pass yet.** The matrix has no field for one, so woofers and subwoofers get the full range above their high-pass. An active
  crossover is not complete without it: add it in the reviewed configuration or in the powered subwoofer.
- **The devices are placeholders.** `Stdin` and `Stdout` at 48 kHz have to be replaced by the real ALSA or USB devices under your own device
  policy. Check the result with `camilladsp --check <file>` and the [DSP linter](dsp-linter.md) before it gets near hardware, and start at low volume.
- **It believes what you state.** A tweeter in a `fullrange` zone, a ported subwoofer without `ported` and `port_tune_hz`, or a microphone
  nobody mentioned is not found. A subwoofer that is the third channel of a 2.1 zone gets no subsonic check either: give it its own zone.
- **The play cap is only checked here.** No timer runs, so whatever plays the audio has to stop it.
- **Levels are digital.** Peaks assume full-scale sources and ignore what the filters do to them. They say nothing about loudness in the room; see
  the [hearing safety advisor](hearing-safety-advisor.md).
- **Zones are not aligned in time.** Use the [zone sync planner](zone-sync.md) for that.
- **It never acts.** It plays no audio, reads no hardware and changes no state. A PASS means that the plan is consistent, not that the wiring
  matches it.

## Related pages

- [DAC channel mapping and routing](guides/dac-channel-mapping-and-routing-guide.md) to find out which channel is which speaker
- [Gain staging](gain-staging.md) and the [limiter advisor](limiter-advisor.md) for trims and limiter levels
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md)
- [Outdoor zone advisor](outdoor-zone-advisor.md) and [headphone monitor advisor](headphone-monitor-advisor.md)
- [Workshop PA feedback margin](guides/workshop-pa-feedback-margin-guide.md)

The tests are in `tests/zone_mixer.py`:

```sh
python3 -m unittest tests/zone_mixer.py
```
