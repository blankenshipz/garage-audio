# CD horn and waveguide engine

This engine checks whether a constant-directivity (CD) horn or waveguide is large enough for its crossover, calculates its directivity index, and
compensates the treble rolloff of its compression driver with **cuts only**. It writes a CamillaDSP configuration that the
[DSP linter](dsp-linter.md) has checked. The code is `garage_audio/cd_horn_waveguide_engine.py`, standard library and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing. It calculates from the values you type in and does not replace a measurement.

## Why a CD horn rolls off

Above its **mass breakpoint** `f_mb`, the moving mass of the diaphragm limits a compression driver, and its acoustic power falls by 6 dB per octave.
Most drivers have `f_mb` between 2500 and 5000 Hz; a heavier diaphragm has it lower.

An old exponential horn hides this. Its beam gets narrower with frequency, so the falling power is concentrated on the axis and the on-axis response
stays flat, but only there. A CD horn spreads every frequency over the same angle. The rolloff then shows on the axis too, and needs equalization.

## Why to cut below instead of boosting above

The usual CD equalization is a treble boost of 6 dB per octave above `f_mb`. This engine refuses it:

- A boost of 11 dB needs about 13 times the power in the treble, where the diaphragm is already hard to move. That power becomes heat and distortion.
- A boost can push the digital signal over full scale, so the limiter works on the treble all the time, or the signal clips.

The same tonal balance results from a **Lowshelf cut below `f_mb`**. A compression driver on a horn makes 105 to 110 dB from 1 W, and a woofer 90 to
96 dB. The horn has to be turned down anyway, and the shelf does part of it where the driver is too loud. What is left of the surplus goes into a flat
pad. The horn channel never gets more signal than before.

The price is sensitivity. If the shelf needs more than the surplus, the horn ends up below the woofer. The engine then warns and does not boost.

## Mouth size and beamwidth in a garage

A horn holds its angle only while its mouth is large compared with the wavelength. Below the cutoff the beam widens until the horn is nearly
omnidirectional, whatever is printed on it. The **width** of the mouth sets the horizontal cutoff, the **height** the vertical one.

This matters in a wide concrete garage, because walls, floor and doors reflect nearly everything:

- A horn that holds 90 degrees at the crossover keeps the lower treble off the side walls. One with a small mouth sprays it there, and the reflections
  blur voices. For the effect, see the [early-reflection engine](early-reflection-comb-filter-engine.md).
- 120 degrees cover a two-car garage from a short distance, but send more sound to the side walls. For a long, narrow bay take 90 degrees or less.
- For 90 degrees at 1600 Hz the mouth has to be about 30 cm wide. At 1200 Hz it is about 40 cm.
- Most waveguides are much lower than wide, so they lose the vertical pattern far above the crossover. The report says so, but it raises no flag.

Placement and aiming are covered by the [coverage advisor](coverage-advisor.md).

## Run it

Run the commands from the root of the checkout. The outputs are copied from real runs, and the tests compare them.

<!-- exit 0 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --list-presets
```

```text
econowave_90x50_1600hz_optimal             90x50 waveguide with a 12 inch wide mouth over a 12 inch woofer
pa_90x60_high_di_1200hz_pattern_warn       WARN: 90x60 PA horn that is crossed below its pattern control
wide_120x60_shallow_mouth_garage_coverage  120x60 horn with a wide, low mouth that covers a two-car garage
heavy_diaphragm_low_fmb_clamped_cut        WARN: heavy diaphragm with a low breakpoint, its rolloff exceeds the deepest cut
unsafe_positive_cd_highshelf_boost         REFUSED: asks for a treble boost
unsafe_crossover_600hz                     REFUSED: crosses the compression driver at 600 Hz
```

A 90x50 waveguide with a mouth 30.5 cm wide just holds its pattern at 1600 Hz:

<!-- exit 0 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --preset econowave_90x50_1600hz_optimal
```

```text
econowave_90x50_1600hz_optimal: pass
  Coverage            90 x 50 degrees, Q 9.17, DI 9.62 dB
  Horizontal control  above 1590 Hz, held at the 1600 Hz crossover
  Vertical control    above 5340 Hz, NOT held at the 1600 Hz crossover
  Mass rolloff        11.40 dB from 3500 to 13000 Hz
  CD Lowshelf         -11.40 dB at 3500 Hz, Q 0.55, 0.00 dB of rolloff left
  Predicted hump      +3.17 dB near 4965 Hz, measure before adding a cut
  Horn after shelf    96.60 dB, woofer 95.00 dB, margin +1.60 dB
  Level-match pad     -1.60 dB
  Limiter             -1 dBFS on every output
  Flags               CD_CUT_ONLY_SHELF_ACTIVE
                      HORN_SENSITIVITY_SURPLUS_OK
                      CD_HORN_OPTIMAL
  dsp_linter          pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A PA horn with a mouth 28 cm wide, crossed at 1200 Hz, is too small. Raise the crossover above the cutoff or use a wider horn:

<!-- exit 0 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --preset pa_90x60_high_di_1200hz_pattern_warn
```

```text
pa_90x60_high_di_1200hz_pattern_warn: warn
  Coverage            90 x 60 degrees, Q 7.64, DI 8.83 dB
  Horizontal control  above 1732 Hz, NOT held at the 1200 Hz crossover
  Vertical control    above 3430 Hz, NOT held at the 1200 Hz crossover
  Mass rolloff        10.70 dB from 3500 to 12000 Hz
  CD Lowshelf         -10.70 dB at 3500 Hz, Q 0.55, 0.00 dB of rolloff left
  Predicted hump      +2.70 dB near 4777 Hz, measure before adding a cut
  Horn after shelf    99.30 dB, woofer 96.00 dB, margin +3.30 dB
  Level-match pad     -3.30 dB
  Limiter             -1 dBFS on every output
  Flags               CD_CUT_ONLY_SHELF_ACTIVE
                      HORN_LOSES_PATTERN_CONTROL_BELOW_XO
                      HORN_SENSITIVITY_SURPLUS_OK
  dsp_linter          pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A heavy diaphragm with a low breakpoint needs 16 dB, more than the default limit of 12 dB. The last 4 dB of rolloff stay:

<!-- exit 0 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --preset heavy_diaphragm_low_fmb_clamped_cut
```

```text
heavy_diaphragm_low_fmb_clamped_cut: warn
  Coverage            90 x 40 degrees, Q 11.46, DI 10.59 dB
  Horizontal control  above 1061 Hz, held at the 1200 Hz crossover
  Vertical control    above 3857 Hz, NOT held at the 1200 Hz crossover
  Mass rolloff        16.12 dB from 2500 to 16000 Hz
  CD Lowshelf         -12.00 dB at 2500 Hz, Q 0.55, 4.12 dB of rolloff left
  Predicted hump      +3.53 dB near 3582 Hz, measure before adding a cut
  Horn after shelf    97.00 dB, woofer 95.00 dB, margin +2.00 dB
  Level-match pad     -2.00 dB
  Limiter             -1 dBFS on every output
  Flags               CD_CUT_ONLY_SHELF_ACTIVE
                      CD_ROLLOFF_CLAMPED_TO_MAX_CUT
                      HORN_SENSITIVITY_SURPLUS_OK
  dsp_linter          pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Two presets are always refused:

<!-- exit 2 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --preset unsafe_positive_cd_highshelf_boost
```

```text
error: allow_positive_cd_boost: refused, a treble boost overdrives the compression driver; the mass rolloff is compensated with cuts only
```

<!-- exit 2 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --preset unsafe_crossover_600hz
```

```text
error: crossover_hz: must be at least 800 Hz to protect the compression driver, got 600
```

Your own horn takes nine values. The other options have defaults:

<!-- exit 0 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --nominal-h-deg 90 --nominal-v-deg 60 \
  --mouth-width-m 0.40 --mouth-height-m 0.28 --mass-breakpoint-hz 4000 --upper-target-hz 14000 \
  --crossover-hz 1300 --driver-sens-db-1w1m 108 --woofer-sens-db-1w1m 94
```

```text
custom: pass
  Coverage            90 x 60 degrees, Q 7.64, DI 8.83 dB
  Horizontal control  above 1213 Hz, held at the 1300 Hz crossover
  Vertical control    above 2450 Hz, NOT held at the 1300 Hz crossover
  Mass rolloff        10.88 dB from 4000 to 14000 Hz
  CD Lowshelf         -10.88 dB at 4000 Hz, Q 0.55, 0.00 dB of rolloff left
  Predicted hump      +2.85 dB near 5661 Hz, measure before adding a cut
  Horn after shelf    97.12 dB, woofer 94.00 dB, margin +3.12 dB
  Level-match pad     -3.12 dB
  Limiter             -1 dBFS on every output
  Flags               CD_CUT_ONLY_SHELF_ACTIVE
                      HORN_SENSITIVITY_SURPLUS_OK
                      CD_HORN_OPTIMAL
  dsp_linter          pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The same options after `--preset NAME` change single values of a preset. `--json` prints the whole report, including the YAML text.

The exit status is 0 for a finished analysis, also with warnings, and 2 for refused or unusable input and unknown presets.

## The CamillaDSP configuration

<!-- exit 0 -->
```sh
python3 -m garage_audio.cd_horn_waveguide_engine --preset econowave_90x50_1600hz_optimal --emit-yaml
```

```text
# Cut-only CD horn crossover: econowave_90x50_1600hz_optimal
# Outputs: 0 woofer left, 1 woofer right, 2 horn left, 3 horn right
# Replace both device names, and set the format and channel counts of your interface.
# Never boost, never lower the horn high-pass and never remove the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 4, "device": "hw:PLAYBACK_PLACEHOLDER"}
mixers:
  two_way: {"channels": {"in": 2, "out": 4}, "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0, "inverted": false}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0, "inverted": false}]}, {"dest": 2, "sources": [{"channel": 0, "gain": 0.0, "inverted": false}]}, {"dest": 3, "sources": [{"channel": 1, "gain": 0.0, "inverted": false}]}]}
filters:
  woofer_lowpass_1: {"type": "Biquad", "parameters": {"type": "Lowpass", "freq": 1600.0, "q": 0.7071}}
  woofer_lowpass_2: {"type": "Biquad", "parameters": {"type": "Lowpass", "freq": 1600.0, "q": 0.7071}}
  horn_highpass_1: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 1600.0, "q": 0.7071}}
  horn_highpass_2: {"type": "Biquad", "parameters": {"type": "Highpass", "freq": 1600.0, "q": 0.7071}}
  cd_shelf_cut: {"type": "Biquad", "parameters": {"type": "Lowshelf", "freq": 3500.0, "q": 0.55, "gain": -11.3975}}
  horn_level_match: {"type": "Gain", "parameters": {"gain": -1.6025, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Mixer", "name": "two_way"}
  - {"type": "Filter", "channels": [0, 1], "names": ["woofer_lowpass_1", "woofer_lowpass_2", "limiter"]}
  - {"type": "Filter", "channels": [2, 3], "names": ["horn_highpass_1", "horn_highpass_2", "cd_shelf_cut", "horn_level_match", "limiter"]}
```

It is a stereo two-way with four outputs. Two equal second-order sections make a fourth-order Linkwitz-Riley crossover. Replace both device names
before use. Delay and polarity between woofer and horn are not included; the
[biamp alignment engine](active-speaker-biamp-alignment-engine.md) calculates them.

Before you connect a compression driver, check with a meter or a cheap test speaker that outputs 2 and 3 really carry the high-passed signal. Start at a
low level. See [gain staging](gain-staging.md) and the [limiter advisor](limiter-advisor.md) for the levels.

## Formulas

| Value | Formula |
|---|---|
| Directivity factor | `Q_dir = 41253 / (H * V)`, angles in degrees |
| Directivity index | `DI_db = 10 * log10(Q_dir)` |
| Horizontal cutoff | `f_pc_h = 343.0 / (mouth_width_m * sin(radians(H / 2)))` |
| Vertical cutoff | `f_pc_v = 343.0 / (mouth_height_m * sin(radians(V / 2)))` |
| Mass rolloff | `rolloff_db = 6.0206 * log2(upper_target_hz / mass_breakpoint_hz)` |
| Shelf cut | `cd_shelf_cut_db = max(max_cd_cut_db, -rolloff_db)`, corner at `mass_breakpoint_hz` |
| Horn after the shelf | `effective_horn_sens_db = driver_sens_db_1w1m + cd_shelf_cut_db` |
| Sensitivity margin | `margin = effective_horn_sens_db - woofer_sens_db_1w1m` |
| Level-match pad | `-margin` if the margin is positive, otherwise 0 |

## Flags

| Flag | Meaning |
|---|---|
| `CD_CUT_ONLY_SHELF_ACTIVE` | The shelf is applied |
| `HORN_LOSES_PATTERN_CONTROL_BELOW_XO` | Warning: the crossover is below the horizontal cutoff |
| `CD_ROLLOFF_CLAMPED_TO_MAX_CUT` | Warning: the rolloff exceeds `max_cd_cut_db`, so some of it stays |
| `HORN_SENSITIVITY_SURPLUS_OK` | After the shelf, the horn is at least as loud as the woofer |
| `HORN_BELOW_WOOFER_SENS_WARN` | Warning: after the shelf, the horn is below the woofer |
| `CD_HORN_OPTIMAL` | None of the three warnings applies. It does not mean that the response is flat |

## Safety bounds

No option relaxes these. Anything outside is refused with exit status 2 and a message, and no configuration is written.

| Input | Allowed |
|---|---|
| `allow_positive_cd_boost` | Only false |
| `crossover_hz` | At least 800 Hz. The driver's own data sheet often demands more; the higher value counts |
| `mass_breakpoint_hz` | Above `crossover_hz` and below `upper_target_hz` |
| `upper_target_hz` | At most 22000 Hz |
| `nominal_h_deg`, `nominal_v_deg` | 20 to 180 and 15 to 180 degrees |
| `mouth_width_m`, `mouth_height_m` | Above 0, at most 2 m |
| `shelf_q` | Above 0, at most 0.7071 (default 0.55) |
| `max_cd_cut_db` | -24 to 0 dB (default -12, usually -18 to 0) |
| `limiter_db` | -12 to -0.1 dBFS (default -1) |
| Sensitivities | 60 to 130 dB, to catch typing errors |

The emitted text is read back and checked against the same bounds and by the linter. One violation or warning there also means exit status 2.

## Limits of the model

- **The shelf leaves a hump.** Its corner is at `f_mb`, where it has done only half of its cut, while the driver has barely started to roll off. The
  `Predicted hump` line estimates the result against the level below the shelf, for a driver that rolls off like a first-order low-pass. It is about
  3 dB in the presets. Measure, and if the hump is there, take it down with a broad peaking **cut**.
- The rolloff is the ideal 6 dB per octave. Diaphragm breakup and the phase plug change the last octave.
- The cutoff formula is a rule of thumb, and a cautious one for 90 degrees. The change is gradual, not a wall at one frequency.
- `41253 / (H * V)` treats the beam as a sharp-edged rectangle. Real horns have a somewhat different index.
- The limiter protects against digital peaks. It does not know the thermal limit of the driver.
