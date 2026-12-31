# SPL headroom and distance engine

Will this amplifier and these speakers reach the level you want, where you stand, without clipping? This engine answers that from the
loudspeaker sensitivity, the distance, the room and the crest factor of the music. If the answer is no, it recommends a **cut**, and writes a
CamillaDSP configuration with that trim and a limiter, checked by the [DSP linter](dsp-linter.md). The code is
`garage_audio/spl_headroom_distance_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. The results are estimates, not measurements.

## Sensitivity

Sensitivity is the level of one speaker at 1 m with 1 W. Every 3 dB more halves the watts you need, and 10 dB more divides them by ten: a 100 dB PA
box does with 1 W what an 87 dB bookshelf speaker does with 20 W.

- Use the figure for **1 W**. A figure for 2.83 V is the same only at 8 ohm; at 4 ohm it is 2 W, so subtract 3 dB.
- The engine reads the figure as free-field. Some data sheets, mostly for subwoofers and in-wall speakers, state a half-space figure that already
  includes one boundary. Then subtract 3 dB, or the boundary counts twice.

## Distance: 6 dB outdoors, much less in a garage

Outdoors the sound spreads over a sphere. Twice the distance is four times the area, so the level falls by 6 dB. In a garage, concrete and steel send
the sound back, and a reverberant field builds up that is about equally loud everywhere. The Hopkins-Stryker equation adds the two:

```text
R    = 0.161 V / RT60                  room constant: Sabine absorption area, m^2
gain = 10 log10(Q / d^2 + 16 pi / R)   dB relative to 1 m in a free field
D_c  = sqrt(Q R / (16 pi))             critical distance, about 0.057 sqrt(Q V / RT60)
```

At the critical distance `D_c` both parts are equal. Well inside it, doubling the distance costs nearly 6 dB. Well beyond it, moving back costs almost
nothing, but the sound is mostly reflections: loud enough, and less clear. That is the flag `FAR_FIELD_REVERB_DOMINATED`. It does not mean danger, so it
can appear together with `SPL_HEADROOM_SAFE`.

Boundaries near the speaker narrow the space it radiates into and raise the direct sound:

| `boundary_placement` | Q | Direct field |
|---|---|---|
| `free_space` | 1 | 0 dB |
| `half_space_wall` | 2 | +3.01 dB |
| `quarter_space_wall_floor` | 4 | +6.02 dB |
| `eighth_space_corner` | 8 | +9.03 dB |

The full gain holds only at low frequencies, where the speaker is close to the boundary compared with the wavelength. For the mids and highs of a
speaker near a wall, a lower Q is more honest. The diffuse-field model is also coarse in a small garage below about 200 Hz, where single
[room modes](guides/room-modes-and-standing-waves-guide.md) dominate.

To model the outdoors, enter a very large volume with a short RT60, as the driveway preset does.

## More than one speaker, and what "per channel" means

- `incoherent`, the default: `10 log10(N)`, +3.01 dB for a stereo pair with different signals.
- `coherent`: `20 log10(N)`, +6.02 dB for two. Only for the same signal from subwoofers close together. The engine adds this gain to the whole level,
  so it is optimistic for spaced speakers.

**Convention:** one channel drives one speaker, and `spl_at_1w_db` is the level with 1 W in *every* channel. The watts that follow from it,
`10^((target - spl_at_1w_db) / 10)`, are therefore already per channel and are **not** divided by `speaker_count` again. The total is
`speaker_count` times as much, in `required_total_avg_watts` and `required_total_peak_watts`. Dividing again would count the coupling twice and hide
clipping: two incoherent speakers need half the watts each, not a quarter.

## Crest factor: why peaks need 10 to 30 times the watts

Music is not a steady tone. Its peaks stand 10 to 18 dB above the average, and the amplifier must deliver them or it clips:

| Crest factor | Peak / average watts | Typical signal |
|---|---|---|
| 10 dB | 10x | Loud, compressed masters |
| 12 dB | 16x | Rock and pop |
| 15 dB | 32x | Dynamic recordings |
| 18 dB | 63x | Live recordings, acoustic music |

So 5 W on average can need over 150 W for the peaks. An amplifier that is too small flattens them, which adds harmonics and average power that
tweeters are not built for.

The engine compares the peaks with the plain watt rating of the amplifier, without the short-term reserve that many amplifiers have, so it is
on the cautious side. See also the [thermal compression advisor](thermal-compression-advisor.md) for what the average watts do to the voice coil.

## Run it

Without `--preset` the workbench preset runs:

<!-- exit 0 -->
```sh
python3 -m garage_audio.spl_headroom_distance_engine --preset workbench_nearfield_bookshelf_safe
```

```text
workbench_nearfield_bookshelf_safe: pass
  Speakers           2 x 86 dB @ 1 W / 1 m, incoherent (+3.01 dB)
  Placement          half_space_wall, Q = 2
  Room               R = 26.83 m^2, critical distance 1.03 m
  Listener           0.9 m: direct +3.93 dB, in room +6.38 dB
  Twice as far       costs 2.41 dB
  Level for 1 W/ch   95.39 dB
  Target             82.00 dB average, 96.00 dB peak
  Needs per channel  0.0458 W average, 1.15 W peak
  Has per channel    amplifier 50 W, speaker 60 W RMS / 120 W peak
  Clean maximum      112.38 dB average, 112.38 dB peak
  Headroom margin    +16.38 dB
  Trim / limiter     0.00 dB / -1 dBFS
  Flags              SPL_HEADROOM_SAFE
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

An amplifier that is too small for the driveway:

<!-- exit 0 -->
```sh
python3 -m garage_audio.spl_headroom_distance_engine --preset driveway_8m_underpowered_amp_clipping
```

```text
driveway_8m_underpowered_amp_clipping: warn
  Speakers           2 x 87 dB @ 1 W / 1 m, incoherent (+3.01 dB)
  Placement          half_space_wall, Q = 2
  Room               R = 53666.67 m^2, critical distance 46.21 m
  Listener           8 m: direct -15.05 dB, in room -14.92 dB
  Twice as far       costs 5.66 dB
  Level for 1 W/ch   75.09 dB
  Target             82.00 dB average, 97.00 dB peak
  Needs per channel  4.91 W average, 155 W peak
  Has per channel    amplifier 20 W, speaker 100 W RMS / 200 W peak
  Clean maximum      88.10 dB average, 88.10 dB peak
  Headroom margin    -8.90 dB
  Trim / limiter     -8.90 dB / -1 dBFS
  Flags              AMP_CLIPPING_RISK, ANTI_CLIP_TRIM_APPLIED
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The listeners need 4.91 W on average, a quarter of what the amplifier has, and it still clips on the peaks. The trim of -8.9 dB makes it clean at about 73 dB
average. For the full 82 dB, bring the speakers closer, use more sensitive ones, or use an amplifier with 155 W or more per channel.

Efficient speakers in a hard garage:

<!-- exit 0 -->
```sh
python3 -m garage_audio.spl_headroom_distance_engine --preset high_efficiency_pa_100db_party_headroom
```

```text
high_efficiency_pa_100db_party_headroom: pass
  Speakers           2 x 100 dB @ 1 W / 1 m, incoherent (+3.01 dB)
  Placement          half_space_wall, Q = 2
  Room               R = 16.10 m^2, critical distance 0.80 m
  Listener           5 m: direct -10.97 dB, in room +5.05 dB
  Twice as far       costs 0.08 dB
  Level for 1 W/ch   108.06 dB
  Target             100.00 dB average, 115.00 dB peak
  Needs per channel  0.156 W average, 4.94 W peak
  Has per channel    amplifier 300 W, speaker 300 W RMS / 600 W peak
  Clean maximum      132.84 dB average, 132.84 dB peak
  Headroom margin    +17.84 dB
  Trim / limiter     0.00 dB / -1 dBFS
  Flags              FAR_FIELD_REVERB_DOMINATED, SPL_HEADROOM_SAFE
  NOTE: An average level above 85 dB can damage hearing. Limit the time or wear ear protection.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Doubling the distance costs 0.08 dB here. There is no quiet corner in this garage. The [hearing safety guide](guides/hearing-safety-and-noise-dose-guide.md)
has the times for such levels.

All presets:

<!-- exit 0 -->
```sh
python3 -m garage_audio.spl_headroom_distance_engine --list-presets
```

```text
workbench_nearfield_bookshelf_safe        Bookshelf pair 0.9 m from the workbench chair, inside the critical distance
driveway_8m_underpowered_amp_clipping     Small 20 W amplifier for listeners 8 m down the open driveway: it clips
high_efficiency_pa_100db_party_headroom   PA pair with 100 dB sensitivity, 100 dB average at 5 m in a hard garage
corner_loaded_sub_coherent_coupled        Two subwoofers stacked in a corner, coupled coherently
unsafe_allow_amp_clipping                 REFUSED: asks for permission to clip
unsafe_target_125db                       REFUSED: an average level of 125 dB
```

The CamillaDSP configuration alone:

<!-- exit 0 -->
```sh
python3 -m garage_audio.spl_headroom_distance_engine --preset driveway_8m_underpowered_amp_clipping --emit-yaml
```

```yaml
# Cut-only target-SPL headroom trim: driveway_8m_underpowered_amp_clipping
# Outputs: 0 left, 1 right
# Replace both device names, and set the format and channel counts of your interface.
# Never boost, and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  anti_clip_trim: {"type": "Gain", "parameters": {"gain": -8.9027, "inverted": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["anti_clip_trim", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["anti_clip_trim", "limiter"]}
```

An unsafe request:

<!-- exit 2 -->
```sh
python3 -m garage_audio.spl_headroom_distance_engine --preset unsafe_target_125db
```

```text
error: target_avg_spl_db: must be 40 to 115 dB
```

`--json` prints everything, including the YAML text and the lint result. Every input can be replaced, for example `--distance-m 3 --crest-factor-db 18`;
the rest comes from the preset. `--help` lists the options.

## Headroom, trim and flags

`max_clean_peak_spl_db` uses the smaller of amplifier watts and speaker peak watts, `max_clean_avg_spl_db` the smaller of amplifier watts and speaker RMS
watts. The latter is for a steady signal: for music, the peak limit minus the crest factor usually comes first. `headroom_margin_db` is the smaller of the
two distances to the target. If it is negative, it is the trim, rounded down to 0.0001 dB. Otherwise the trim is 0 dB, never a boost.

| Flag | Meaning |
|---|---|
| `AMP_CLIPPING_RISK` | The peaks need more than `amp_watts_per_ch` |
| `SPEAKER_PEAK_LIMIT_EXCEEDED` | The peaks need more than `speaker_peak_watts` |
| `SPEAKER_RMS_LIMIT_EXCEEDED` | The average needs more than `speaker_rms_watts` |
| `ANTI_CLIP_TRIM_APPLIED` | The recommended trim is below 0 dB. "Applied" means in the emitted text, not in your system |
| `FAR_FIELD_REVERB_DOMINATED` | The listener is beyond the critical distance |
| `SPL_HEADROOM_SAFE` | None of the first three flags |

The trim is relative to the gain at which the system would play the target level. If your volume control is already lower, you do not need it on top.

The limiter works on the digital signal. It keeps the amplifier out of clipping only if full scale does not exceed the input sensitivity of the
amplifier: see [gain staging and limiters](guides/gain-staging-and-limiter-guide.md). If the amplifier is stronger than the speaker peak limit, the report says that
the limiter alone does not protect the speaker.

## Safety bounds

Anything outside is refused: the function raises `SplHeadroomError`, and the command line exits with 2 and a message on stderr.

| Input | Allowed |
|---|---|
| `allow_amp_clipping` | Never |
| `sensitivity_db_1w1m` | 50 to 125 dB |
| `speaker_count` | Whole number, 1 to 8 |
| `distance_m` | 0.1 to 100 m |
| `room_volume_m3`, `rt60_s` | Above 0 |
| `target_avg_spl_db` | 40 to 115 dB |
| `crest_factor_db` | 3 to 30 dB |
| `amp_watts_per_ch`, `speaker_rms_watts` | Above 0 W |
| `speaker_peak_watts` | At least `speaker_rms_watts`; default twice that |
| `limiter_db` | -12 to -0.1 dBFS; default -1 |

Numbers that are not finite and unknown names are refused too. These are limits of the calculator, not safe listening levels. The emitted YAML has
placeholder device names, holds only the trim and the limiter, and is written only with 0 lint violations and 0 warnings. The two outputs get the same
trim; with more speakers, use it on every channel.

## Tests

```sh
python3 -m unittest tests/spl_headroom_distance_engine.py
```

The tests also run every example above and compare its output with this page.
