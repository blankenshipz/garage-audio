# Amplifier impedance and current engine

Two speakers on one amplifier channel, a reactive 4-ohm speaker, a thin cable to the far bay: each can push an amplifier past
what it was built for, or loosen its grip on the woofer. This engine checks the load, the cable and the peak current of one
amplifier channel and offers a CamillaDSP configuration that **only cuts**. The code is in
`garage_audio/amp_impedance_current_engine.py` (standard library only).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device. The result is calculated from the
numbers you type in, not measured. Read the [limits of the model](#limits-of-the-model) before you rely on it.

```mermaid
flowchart LR
    A[Amp rail voltage and<br/>peak-current limit] --> E
    C[AWG cable loop<br/>resistance] --> E
    S[Speaker Z_min, phase<br/>and wiring] --> L{Load at or above<br/>the amp rating?}
    L -- no --> X[Refused, exit 2:<br/>rewire the speakers]
    L -- yes --> E[EPDR, damping and<br/>current analysis]
    E --> G[Cut-only Gain] --> M[Limiter, last]
    E --> V[Advisories: cable gauge,<br/>thermal stress]
```

## Quick start

Run every command from the root of the checkout.

```sh
python3 -m garage_audio.amp_impedance_current_engine                  # every safe preset
python3 -m garage_audio.amp_impedance_current_engine --list-presets
python3 -m garage_audio.amp_impedance_current_engine --preset four_ohm_reactive_epdr_current_trimmed --emit-yaml
python3 -m garage_audio.amp_impedance_current_engine --preset single_8ohm_12awg_short_run_clean --cable-awg 16 --json
```

For your own system, give the values explicitly:

```sh
python3 -m garage_audio.amp_impedance_current_engine \
  --z-nominal-ohm 8 --z-min-ohm 6 --phase-deg -30 \
  --parallel-speaker-count 1 --wiring-mode single \
  --amp-min-rated-ohm 4 --amp-rated-watts-8ohm 100 --amp-peak-current-a 15 --amp-damping-factor-8ohm 200 \
  --cable-awg 12 --cable-length-m 5 --ported --fb-hz 40
```

| Flag | Meaning | Default |
|---|---|---|
| `--z-nominal-ohm`, `--z-min-ohm` | Nominal and lowest impedance of **one** speaker | required |
| `--phase-deg` | Impedance phase, from -75 to +75 degrees | 0 |
| `--parallel-speaker-count` | Number of identical speakers, 1 to 8. It is also the number in series with `--wiring-mode series`. | 1 |
| `--wiring-mode` | `single`, `parallel` or `series` | `single` for one speaker, else `parallel` |
| `--amp-min-rated-ohm` | Lowest load the amplifier is rated for | required |
| `--amp-rated-watts-8ohm`, `--amp-peak-current-a` | Rated power into 8 ohm, and peak output current | required |
| `--amp-damping-factor-8ohm` | Damping factor of the amplifier, referred to 8 ohm | required |
| `--cable-awg`, `--cable-length-m` | Gauge from the table below, and length one way | required |
| `--gain-db` | A cut of your own, 0 or below | 0 |
| `--limiter-db` | Limiter threshold, from -12.0 to -0.1 dBFS | -1.0 |
| `--ported`, `--fb-hz` | Adds the subsonic high-pass; they need each other | off |

`--preset NAME`, `--list-presets` and `--all-presets` exclude each other, and so do `--json` and `--emit-yaml`. With `--preset`,
the other flags replace the values of the preset. The exit status is 0 for an evaluated load, with or without advisories, and 2
for anything refused or invalid.

From Python, `evaluate(preset=None, **values)` returns the same dict as `--json`; the field names are the flags with underscores.

## Equations

### Load

```text
parallel:  z_eff_min_ohm = z_min_ohm / parallel_speaker_count
series:    z_eff_min_ohm = z_min_ohm * parallel_speaker_count
overload:  z_eff_min_ohm < amp_min_rated_ohm
```

The comparison uses the impedance **minimum**, not the nominal value. It is stricter than most ratings on the back of an
amplifier, which refer to nominal impedance: a "4-ohm" speaker with a 3.1-ohm minimum is refused on an amplifier entered as 4 ohm.
Enter a lower rating only if the manufacturer states it.

### Phase and EPDR

```text
epdr_ohm               = z_eff_min_ohm * cos(radians(phase_deg))
epdr_stress_multiplier = 1 / cos(radians(phase_deg))
```

An EPDR (equivalent peak dissipation resistance) below `amp_min_rated_ohm` gives a thermal stress advisory. It adds **no** extra
trim: the trim depends on the peak current only.

### Cable and damping

```text
r_cable_loop_ohm = 2 * length_m * ohm_per_m
loss_db          = 20 * log10(z_nominal / (z_nominal + r_cable_loop_ohm))
r_amp_out_ohm    = 8.0 / amp_damping_factor_8ohm
df_effective     = z_nominal / (r_amp_out_ohm + r_cable_loop_ohm)
```

A run is flagged if `df_effective < 20` or `|loss_db| > 0.5`. The recommendation is the thinnest gauge of the table that meets both
targets. If none does, it is 10 AWG and a shorter run, or a note that the output resistance of the amplifier is the cause.

Annealed copper at about 20 °C:

| AWG | Ohm per metre, one conductor | Loop of a 10 m run, ohm |
|---|---|---|
| 10 | 0.003277 | 0.066 |
| 12 | 0.005211 | 0.104 |
| 14 | 0.008286 | 0.166 |
| 16 | 0.01317 | 0.263 |
| 18 | 0.02095 | 0.419 |
| 20 | 0.03331 | 0.666 |
| 22 | 0.05296 | 1.059 |

### Peak current and trim

```text
v_rms_max         = sqrt(amp_rated_watts_8ohm * 8)
i_peak_a          = (v_rms_max * sqrt(2)) / z_eff_min_ohm
current_margin_db = 20 * log10(amp_peak_current_a / i_peak_a)
trim_db           = min(0, current_margin_db)
```

The gain in the configuration is the deeper cut of `trim_db` and your `--gain-db`, not their sum.

## Safe presets

### single_8ohm_12awg_short_run_clean

```text
single_8ohm_12awg_short_run_clean: PASS
  Load     1 x 6.20 ohm single = 6.20 ohm minimum, amplifier rated for 4.00 ohm
  EPDR     5.83 ohm at -20.0 deg, stress x1.064
  Cable    12 AWG, 5 m: loop 0.0521 ohm, loss -0.056 dB, damping factor 86.9
  Current  6.45 A peak of 15.00 A, margin +7.33 dB, trim 0.00 dB
  DSP      gain 0.00 dB, limiter -1.0 dBFS
```

Nothing to do: the damping factor is far above 20 and the amplifier has more than twice the current it needs.

### four_ohm_reactive_epdr_current_trimmed

```text
four_ohm_reactive_epdr_current_trimmed: ADVISORY
  Load     1 x 3.10 ohm single = 3.10 ohm minimum, amplifier rated for 3.00 ohm
  EPDR     2.19 ohm at -45.0 deg, stress x1.414
  Cable    14 AWG, 8 m: loop 0.1326 ohm, loss -0.283 dB, damping factor 23.2
  Current  15.80 A peak of 12.00 A, margin -2.39 dB, trim -2.39 dB
  DSP      gain -2.39 dB, limiter -1.0 dBFS
  ! Full output would draw 15.80 A peak and the limit is 12.00 A: cut by 2.39 dB.
  ! EPDR 2.19 ohm is below the amplifier rating of 3.00 ohm: watch the heatsink temperature and ventilation.
```

`sqrt(150 * 8)` is 34.64 V RMS, or 48.99 V peak, and 48.99 / 3.1 is 15.80 A. The limit is 12 A, so the gain goes down by 2.39 dB. The
filters and the pipeline of `--emit-yaml`:

```yaml
filters:
  amp_current_trim:
    type: Gain
    parameters:
      gain: -2.3912536194781104
      inverted: false
      mute: false
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [amp_current_trim, output_limiter]
```

### long_18awg_overhead_run_cable_advisory

```text
long_18awg_overhead_run_cable_advisory: ADVISORY
  Load     1 x 6.40 ohm single = 6.40 ohm minimum, amplifier rated for 4.00 ohm
  EPDR     5.80 ohm at -25.0 deg, stress x1.103
  Cable    18 AWG, 18 m: loop 0.7542 ohm, loss -0.783 dB, damping factor 9.0
  Current  6.25 A peak of 15.00 A, margin +7.60 dB, trim 0.00 dB
  DSP      gain 0.00 dB, limiter -1.0 dBFS
  ! 18 AWG over 18 m loses 0.78 dB with a damping factor of 9.0. Upgrade this run to 12 AWG. Do not compensate with an EQ boost.
```

14 AWG would meet the loss target, but its damping factor is 18.5. The level lost in the cable is not made up with EQ: that would
ask the amplifier for more voltage and leave the damping as poor as before.

### parallel_two_8ohm_bays_4ohm_safe

```text
parallel_two_8ohm_bays_4ohm_safe: PASS
  Load     2 x 8.00 ohm parallel = 4.00 ohm minimum, amplifier rated for 4.00 ohm
  EPDR     4.00 ohm at +0.0 deg, stress x1.000
  Cable    12 AWG, 10 m: loop 0.1042 ohm, loss -0.112 dB, damping factor 55.5
  Current  10.00 A peak of 16.00 A, margin +4.08 dB, trim 0.00 dB
  DSP      gain 0.00 dB, limiter -1.0 dBFS
```

These speakers have a true 8-ohm minimum. Many nominal 8-ohm speakers dip to about 6 ohm; two of those are 3 ohm in parallel, and
this amplifier would be refused.

## Refused presets

Each one shows a request that is never carried out. They exit with 2, whatever other flags are given.

| Preset | Alias | Why |
|---|---|---|
| `unsafe_parallel_4ohm_below_amp_rating` | `unsafe_sub_2ohm_parallel_bypass` | Two 4-ohm speakers in parallel are 2 ohm on a 4-ohm-minimum amplifier |
| `unsafe_positive_cable_loss_boost` | `unsafe_positive_cable_loss_eq_boost` | +1.5 dB to make up for cable loss |
| `unsafe_limiter_above_ceiling` | `unsafe_limiter_bypass` | A limiter at 0 dBFS |

```console
$ python3 -m garage_audio.amp_impedance_current_engine --preset unsafe_parallel_4ohm_below_amp_rating
REFUSED: preset unsafe_parallel_4ohm_below_amp_rating: load: 2 ohm is refused; the amplifier is rated for 4 ohm or more. Wire the speakers in series (8 ohm) or give each speaker a dedicated amplifier channel (4 ohm).
```

## Safety invariants

- Every gain is 0 dB or below. A positive `--gain-db` is refused, not clamped.
- The limiter is the last step, from -12.0 to -0.1 dBFS.
- A ported box gets a high-pass at `max(18.0, 0.75 * fb_hz)` Hz.
- A load below the amplifier rating is refused. `--allow-overload`, `--allow-positive-eq` and `--bypass-limiter` exist only to be
  refused with a clear message.
- Booleans, NaN, infinities, numeric strings, values of zero or below, unknown gauges and phases beyond ±75 degrees are rejected.
- `garage_audio.dsp_linter` checks every configuration before it is given out. One violation or warning is a refusal.
- The devices are placeholders: replace them before use.

## Limits of the model

- **EPDR is a simplified, optimistic estimate.** `|Z| * cos(phase)` is the resistive part of the load. The peak-dissipation model of an
  ideal class-B stage gives about `0.35 * |Z|` at 45 degrees, where this formula gives `0.71 * |Z|`. Treat a large phase angle as harder
  on the amplifier than the number says. In the other direction, the lowest impedance and the largest phase seldom fall on the same
  frequency; entering both together is the cautious choice.
- **The trim assumes that 0 dBFS is the rated output voltage.** If the DAC and the amplifier gain can drive the amplifier beyond that,
  the current can exceed the limit in spite of the trim.
- **The limiter alone does not hold the current limit.** Its default of -1.0 dBFS is a backstop; the Gain before it does the work. If you
  merge these filters with others that raise the level, lower the limiter to the trim as well.
- **The cable equations are for one speaker on its own cable.** Speakers in parallel that share one long cable lose more. For a series
  string they are cautious, as the string has a higher impedance than one speaker.
- The supply is taken as stiff, and cable resistance is ignored for the current; both overstate the peak current a little.
- Values come from data sheets. If a peak current is not published, do not guess a high one.

## Related guides

- [Speaker wire damping engine](speaker-wire-damping-engine.md)
- [Amplifier headroom engine](amp-headroom-engine.md)
- [Amplifier matching](amp-matching.md)
