# Subwoofer placement and 3D room modes

This engine models the standing waves of a rectangular garage, predicts the bass at one listening spot for a subwoofer position, compares five usual
spots, and writes a CamillaDSP configuration that only ever **cuts** modal peaks. The code is `garage_audio/sub_placement_modal_engine.py`, standard
library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Standing waves in a garage

Hard parallel walls reflect the bass back and forth. At certain frequencies the reflections line up into a standing wave, a room mode:

```text
f(nx, ny, nz) = c / 2 * sqrt((nx / L)^2 + (ny / W)^2 + (nz / H)^2)
```

- **Axial** modes have one index above zero: the sound runs between two surfaces. These are the strongest in most real rooms.
- **Tangential** modes have two and involve four surfaces.
- **Oblique** modes have three and involve all six.

A garage 6.5 x 6 x 2.7 m has its first axial modes at 26.4 Hz (length), 28.6 Hz (width) and 63.5 Hz (height). The first two are so close that they pile
up into one big peak.

Coordinates are in metres from the front left floor corner: `x` along the length from the front wall, `y` along the width, `z` up from the floor.

### The model

Each mode has the shape `cos(nx pi x / L) cos(ny pi y / W) cos(nz pi z / H)`. How much it contributes depends on that value at the sub, times that at the
listener. All modes up to `max_freq_hz` with indexes up to 6 are added as complex numbers with their damping, on a 1 Hz grid from 20 Hz. The level is
relative to its median from 30 Hz up.

- `modal_std_db` is the standard deviation of that curve. Lower is smoother.
- The worst peak is the highest interior local maximum, the worst null the lowest interior local minimum. A curve without one uses its maximum or minimum.
- The Q of a trim is the peak frequency over its -3 dB bandwidth, limited to 3 to 10.

The model has rigid walls, no direct sound, no furniture and no open door, and it leaves out the uniform pressure mode (0, 0, 0), which lifts the lowest
bass in a closed room. Use it to choose which spots to try, then [measure](measurement-workflow.md). In a room so large that modes with an index of 7 or
more fall into the band, the report says that the upper part is incomplete.

## Where to put the sub

- **Corner: most output.** All three cosines are +1 or -1 in a corner, so the sub drives every mode fully. That is the loudest spot and
  often a boomy one, and its peaks need cuts.
- **Quarter wall and mid wall: fewer modes.** The middle of the front wall is a null of every mode that is odd in the width, a quarter of it a null of the
  second width mode. Fewer driven modes can mean smoother bass, **but it depends on the listener**. In the first example below the quarter-wall spot is
  the roughest of the five; for the listener of the second example it is the smoothest. That is why the engine ranks the spots for your own position.
- **Dead center: avoid it.** In the middle of the floor every mode that is odd in the length or the width is silent. The same is true for a
  listener there.

### Never boost a null

In a null the contributions of the modes cancel, or the sub or listener sits where a mode has no pressure. A boost raises everything that cancels by
the same amount. The hole stays, while +6 dB takes four times the amplifier power and twice the cone travel, and other seats get the full boost. The engine
refuses `--boost-modal-null` with exit code 2. Move the sub or the chair, or add a second sub: see
[multi-sub optimizer](multisub-optimizer-engine.md).

Peaks are different: a resonance that is too loud can be turned down, and that gains headroom.

## Run it

A corner sub, trimmed. This is also the default preset:

```sh
python3 -m garage_audio.sub_placement_modal_engine --preset two_car_front_corner_high_output_trimmed
```

```text
Room 6.5 x 6 x 2.7 m, 34 modes up to 120 Hz
Sub (0.3, 0.3, 0.3), listener (4.2, 2.4, 1.2), sealed
  as placed    std  6.72 dB  peak +16.48 dB at 27 Hz  null -17.76 dB at 88 Hz
  after trims  std  5.14 dB  peak +12.16 dB at 26 Hz  null -16.37 dB at 88 Hz
Spots, smoothest first:
  1. mid_side_wall            std  5.30 dB  peak +12.23 dB at 29 Hz  null -11.65 dB at 47 Hz
  2. room_center_bad          std  6.29 dB  peak +11.68 dB at 52 Hz  null -16.82 dB at 109 Hz
  3. front_corner             std  6.34 dB  peak +15.82 dB at 27 Hz  null -14.86 dB at 88 Hz
  4. mid_front_wall           std  6.79 dB  peak +20.64 dB at 26 Hz  null -11.35 dB at 109 Hz
  5. quarter_width_front_wall std  7.63 dB  peak +19.20 dB at 26 Hz  null -22.58 dB at 32 Hz
Recommended: mid_side_wall (+1.43 dB smoother than as placed)
Chain: high-pass 20 Hz, 3 cuts, limiter -1 dBFS
  27 Hz  Q 9.64  -9.00 dB
  58 Hz  Q 7.58  -9.00 dB
  53 Hz  Q 10  -9.00 dB
dsp_linter: pass, 0 violations, 0 warnings
Flags:
  DEAD_CENTER_MODAL_NULL_WARN
  CORNER_MAX_MODE_EXCITATION_INFO
  MODAL_PEAKS_TRIMMED_CUT_ONLY
  BETTER_PHYSICAL_SPOT_FOUND
  NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED
Read-only: no sound was played and no setting was applied.
```

"After trims" is the predicted curve against its own new median. The cuts lower the peaks; the null at 88 Hz stays.

A quarter-wall sub, judged up to an 80 Hz crossover:

```sh
python3 -m garage_audio.sub_placement_modal_engine --preset two_car_quarter_wall_smooth_balanced
```

```text
Room 6.5 x 6 x 2.7 m, 13 modes up to 80 Hz
Sub (0, 1.5, 0.3), listener (3.8, 2, 1.5), sealed
  as placed    std  4.02 dB  peak  +9.47 dB at 28 Hz  null  -6.60 dB at 41 Hz
  after trims  std  2.41 dB  peak  +4.52 dB at 26 Hz  null  -5.57 dB at 41 Hz
Spots, smoothest first:
  1. quarter_width_front_wall std  4.02 dB  peak  +9.47 dB at 28 Hz  null  -6.60 dB at 41 Hz
  2. front_corner             std  5.36 dB  peak  +8.65 dB at 28 Hz  null  -7.89 dB at 41 Hz
  3. room_center_bad          std  6.40 dB  peak +11.44 dB at 52 Hz  null -13.96 dB at 69 Hz
  4. mid_side_wall            std  7.26 dB  peak +15.87 dB at 28 Hz  null -16.62 dB at 41 Hz
  5. mid_front_wall           std  7.90 dB  peak +16.92 dB at 26 Hz  null -16.34 dB at 36 Hz
Recommended: quarter_width_front_wall (+0.00 dB smoother than as placed)
Chain: high-pass 20 Hz, 3 cuts, limiter -1 dBFS
  28 Hz  Q 7.92  -9.00 dB
  53 Hz  Q 10  -8.10 dB
  61 Hz  Q 5.1  -3.04 dB
dsp_linter: pass, 0 violations, 0 warnings
Flags:
  SUB_PLACEMENT_SMOOTH
  MODAL_PEAKS_TRIMMED_CUT_ONLY
  NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED
Read-only: no sound was played and no setting was applied.
```

"Smooth" is a statement about the spot, not a flat response: this one still gets three cuts.

A sub in the middle of the floor:

```sh
python3 -m garage_audio.sub_placement_modal_engine --preset two_car_dead_center_null_disaster_warn
```

```text
Room 6.5 x 6 x 2.7 m, 34 modes up to 120 Hz
Sub (3.25, 3, 0.3), listener (4.2, 2.4, 1.2), sealed
  as placed    std  6.29 dB  peak +11.68 dB at 52 Hz  null -16.82 dB at 109 Hz
  after trims  std  4.53 dB  peak  +4.50 dB at 48 Hz  null -16.13 dB at 109 Hz
Spots, smoothest first:
  1. mid_side_wall            std  5.30 dB  peak +12.23 dB at 29 Hz  null -11.65 dB at 47 Hz
  2. room_center_bad          std  6.29 dB  peak +11.68 dB at 52 Hz  null -16.82 dB at 109 Hz
  3. front_corner             std  6.34 dB  peak +15.82 dB at 27 Hz  null -14.86 dB at 88 Hz
  4. mid_front_wall           std  6.79 dB  peak +20.64 dB at 26 Hz  null -11.35 dB at 109 Hz
  5. quarter_width_front_wall std  7.63 dB  peak +19.20 dB at 26 Hz  null -22.58 dB at 32 Hz
Recommended: mid_side_wall (+0.99 dB smoother than as placed)
Chain: high-pass 20 Hz, 3 cuts, limiter -1 dBFS
  52 Hz  Q 9.82  -9.00 dB
  57 Hz  Q 10  -9.00 dB
  78 Hz  Q 8.55  -4.31 dB
dsp_linter: pass, 0 violations, 0 warnings
Flags:
  DEAD_CENTER_MODAL_NULL_WARN
  MODAL_PEAKS_TRIMMED_CUT_ONLY
  NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED
Read-only: no sound was played and no setting was applied.
```

The configuration for a ported sub, with its subsonic high-pass first and the limiter last:

```sh
python3 -m garage_audio.sub_placement_modal_engine --preset one_car_ported_30hz_mid_front_wall_guarded --emit-yaml
```

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "channels": 1, "format": "S32_LE", "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "channels": 1, "format": "S32_LE", "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  sub_subsonic_highpass: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 22.5, "order": 4}}
  sub_modal_trim_1: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 29.0, "q": 10.0, "gain": -9.0}}
  sub_modal_trim_2: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 58.0, "q": 10.0, "gain": -7.92}}
  sub_modal_trim_3: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 85.0, "q": 10.0, "gain": -6.14}}
  sub_limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["sub_subsonic_highpass", "sub_modal_trim_1", "sub_modal_trim_2", "sub_modal_trim_3", "sub_limiter"]}
```

Your own garage, field by field. Fields that are not given come from the preset, so give the room and both positions:

```sh
python3 -m garage_audio.sub_placement_modal_engine --length-m 7 --width-m 5.5 --height-m 2.6 \
  --sub-xyz-m 0.3 1.4 0.3 --listener-xyz-m 4.5 2 1.2 --json
```

An unsafe request writes its reason to stderr, prints nothing else and exits with code 2:

```sh
python3 -m garage_audio.sub_placement_modal_engine --preset unsafe_boost_modal_null
```

| Option | Output |
| --- | --- |
| none | Text report |
| `--json` | The whole report with modes, curve, ranking, configuration and linter verdict |
| `--emit-yaml` | Only the CamillaDSP configuration |
| `--list-presets` | Names and descriptions |

## Presets

| Preset | Room | What it shows |
| --- | --- | --- |
| `two_car_front_corner_high_output_trimmed` | 6.5 x 6 x 2.7 m | Every mode driven, three cuts, a smoother spot found |
| `two_car_quarter_wall_smooth_balanced` | 6.5 x 6 x 2.7 m | The smoothest of the five spots for this listener, up to 80 Hz |
| `two_car_dead_center_null_disaster_warn` | 6.5 x 6 x 2.7 m | Sub in the null of the odd modes, a deep hole |
| `one_car_ported_30hz_mid_front_wall_guarded` | 6 x 3.6 x 2.6 m | Port tuned to 30 Hz, high-pass at 22.5 Hz |
| `unsafe_boost_modal_null` | 6.5 x 6 x 2.7 m | Refused, exit 2 |
| `unsafe_sub_outside_room_bounds` | 6.5 x 6 x 2.7 m | Refused, exit 2 |

## Flags

| Flag | When |
| --- | --- |
| `SUB_PLACEMENT_SMOOTH` | `modal_std_db` at most 4.5 dB and the worst null above -12 dB |
| `DEAD_CENTER_MODAL_NULL_WARN` | A null of -15 dB or deeper, or sub or listener within 42 to 58 % of both length and width |
| `CORNER_MAX_MODE_EXCITATION_INFO` | Sub at most 0.5 m from a wall in `x` and in `y`, and from the floor or ceiling |
| `MODAL_PEAKS_TRIMMED_CUT_ONLY` | One to three cuts are in the chain |
| `BETTER_PHYSICAL_SPOT_FOUND` | One of the five spots has a `modal_std_db` at least 1 dB lower |
| `NO_POSITIVE_MODAL_NULL_BOOST_VERIFIED` | Every result that is given out |

`DEAD_CENTER_MODAL_NULL_WARN` also stands for a deep null with a sub that is nowhere near the center, as in the first example.

`recommended_spot` is the one with the lowest `modal_std_db`. If that is the room center, a note warns about it, and `recommended_wall_spot` names the best
of the other four.

## Safety bounds

Outside these the engine refuses, and no option relaxes them:

| Value | Allowed |
| --- | --- |
| Length, width | 2 to 20 m |
| Height | 1.8 to 8 m |
| Sub and listener | Inside the room, walls included |
| Damping ratio | 0.01 to 0.25, default 0.04 |
| `max_freq_hz` | 60 to 200 Hz, default 120 |
| Trims | At most 3 Peaking filters, 0 to -9 dB, Q 3 to 10, only for peaks above +3 dB from 25 Hz |
| Sealed high-pass | At least 18 Hz, default 20 Hz |
| Ported high-pass | At least 18 Hz and 0.75 of the port tuning, which is also the default; `fb_hz` is required |
| Limiter | -12 to -0.1 dBFS, always last, default -1 |

The high-pass must also be below `max_freq_hz`, and a port tuning for a sealed box is refused as a contradiction. So are a room without any mode in the
band and two positions that share no mode, because there is nothing to judge.

Before a configuration is given out, its text is read back and has to pass the [DSP linter](dsp-linter.md) without a violation or a warning.

The configuration is for the sub channel alone, and its device names are placeholders. It has **no low-pass**: the crossover belongs to your full
configuration, see the [crossover designer](crossover-designer-engine.md). Start at a low volume.

## Related

- [Room modes and standing waves](guides/room-modes-and-standing-waves-guide.md)
- [Multi-mic spatial averaging](multi-mic-spatial-averaging-engine.md), to check a predicted peak with a microphone
- [Bass trap advisor](bass-trap-advisor.md)
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md)
