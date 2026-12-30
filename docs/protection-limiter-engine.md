# Protection limiter engine

Two things destroy a driver: heat in the voice coil and a cone that travels too far. This tool takes the data sheet of a driver, its box, and the
gain of the amplifier, and calculates the **limiter, trim and high-pass that keep it inside both limits**. The result is a judgement of what you
have now (PASS, WARN or FAIL) and a cut-only CamillaDSP chain that [the DSP linter](dsp-linter.md) has already checked. The code is in
`garage_audio/protection_limiter_engine.py` (standard library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it reads only the file of `--input`, opens no device, does not use the network, plays nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [model limits](#model-limits) too.

## When to use it

| In the garage | What goes wrong | What the engine does | Example |
|---|---|---|---|
| A ported 12 inch subwoofer that plays movies and EDM | Below its tuning the box does not hold the cone, which then goes past Xmech | Requires a subsonic high-pass and calculates the excursion with it | [PASS](#a-ported-garage-subwoofer-pass), [without the high-pass: FAIL](#the-same-kind-of-subwoofer-without-a-high-pass-fail) |
| An 800 W PA amplifier on a 250 W workshop woofer | A limiter at its lowest allowed ceiling still lets far too much through | Adds a trim, and says how far to turn the amplifier down | [WARN](#an-overpowered-pa-amplifier-warn) |
| A bi-amped dome tweeter, with no passive crossover in front of it | One wrong crossover setting sends mids and bass into it | Refuses a high-pass below 800 Hz and sets the limiter from its thermal power | [Presets](#presets) |

Related pages: the [driver excursion advisor](driver-excursion-advisor.md) looks at the cone and the port noise, the
[limiter advisor](limiter-advisor.md) also covers the crest factor and heat over time, the
[thermal compression advisor](thermal-compression-advisor.md) calculates how hot the coil gets, and [gain staging](gain-staging.md) sets the levels
before the amplifier.

## Quickstart

Run every command from the root of the checkout. Nothing has to be installed, and no audio hardware is needed.

1. **Try the preset closest to your system.** `--list-presets` shows them:

   ```sh
   python3 -m garage_audio.protection_limiter_engine --list-presets
   ```

2. **Compare all of them.** The end of the output is a [summary](#presets):

   ```sh
   python3 -m garage_audio.protection_limiter_engine --all
   ```

3. **Judge your own driver** with [a small JSON file](#your-own-driver):

   ```sh
   python3 -m garage_audio.protection_limiter_engine --input my-driver.json
   ```

4. **Take the linted chain** for [CamillaDSP](#the-camilladsp-yaml):

   ```sh
   python3 -m garage_audio.protection_limiter_engine --input my-driver.json --emit-yaml
   ```

The outputs on this page are unchanged. Where only a part is shown, the command shows how it was cut.

### The list of presets

```sh
python3 -m garage_audio.protection_limiter_engine --list-presets; echo "exit $?"
```

```text
Presets:
  ported-12in-garage-sub       12 inch ported subwoofer, fb 32 Hz, with a BW4 subsonic filter at 26 Hz
  sealed-10in-workbench-sub    compact sealed 10 inch subwoofer with excursion and heat well inside the limits
  biamp-dome-tweeter-safe      1 inch dome tweeter with an LR4 high-pass at 2200 Hz and a thermal limiter
  overpowered-amp-needs-trim   800 W PA amplifier on a 250 W woofer: trim and amplifier knob, besides a limiter at -12 dBFS
  low-tuned-sub-near-xmax      low-tuned ported subwoofer within 1.5 dB of Xmax just below its tuning
  unprotected-ported-sub       ported subwoofer without a subsonic high-pass: beyond Xmech below the tuning
  unprotected-tweeter-500hz    bi-amp tweeter with a high-pass at only 500 Hz
  unsafe-limiter-and-playcap   limiter at 0 dBFS and a play cap of 300 min
exit 0
```

### A ported garage subwoofer: PASS

```sh
python3 -m garage_audio.protection_limiter_engine --preset ported-12in-garage-sub; echo "exit $?"
```

```text
Protection limiter: PASS (ported-12in-garage-sub)
  Driver             12 inch ported garage subwoofer, subwoofer, 400 W, Xmax 14 mm, Xmech 22 mm
  Box                ported, 70 l, tuned to 32 Hz
  Stated high-pass   butterworth, order 4, 26 Hz
  Voltage            28.3 V at 0 dBFS, 24.5 V safe (limited by the amplifier)
  Judged drive       -1.3 dBFS, 24.3 V (recommended limiter)
  Excursion          8.21 mm at 23.8 Hz, 4.64 dB to Xmax, 8.57 dB to Xmech
  Ceilings           thermal -1.24 dBFS, excursion 4.46 dBFS
  Limiter            -1.3 dBFS, attack 9.6 ms, release 308 ms
  Trim               0.0 dB
  Amplifier          down by 0.0 dB
  High-pass          butterworth, order 4, 25.6 Hz (required)
  DSP linter         pass
Assumptions:
  - Levels are those of sines. A strongly clipped or compressed signal at the same ceiling heats up to twice as much.
  - The excursion model is linear, without voice-coil inductance and with Qes = Qts. Data sheet values vary.
  - The excursion is judged from 15 to 200 Hz only. That of a tweeter near its crossover is not covered.
  - attack_ms and release_ms are for a compressor or an amplifier with a limiter. The Limiter of CamillaDSP clips at once and has no such settings.
  - The amplifier gain is the one stated. Every change of a gain knob or an input sensitivity needs a new design.
CamillaDSP chain (cut-only, not applied):
  devices:
    samplerate: 48000
    chunksize: 1024
    volume_limit: 0.0
    capture:
      type: Stdin
      channels: 1
      format: S32_LE
    playback:
      type: Stdout
      channels: 1
      format: S32_LE
  filters:
    protection_highpass:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 26.0
        order: 4
    protection_limiter:
      type: Limiter
      parameters:
        clip_limit: -1.3
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]
      names: [protection_highpass, protection_limiter]
Read-only: nothing was changed and no sound was played. This is a calculation from stated values and not a measurement. Check the chain and its devices before you load it, and start with the volume down.
exit 0
```

- **Voltage** is what 0 dBFS would be at the driver, and the highest voltage that is safe for the coil and that the amplifier has.
- **Judged drive** is the level that was judged: your own limiter and trim if you state `limiter_dbfs`, otherwise the recommended ones.
- **Excursion** is the one-way peak in the worst case, a full-scale sine at every frequency. Here it is just below the tuning of 32 Hz.
- **Ceilings** are the levels at which heat and excursion reach their limits. The lower one counts, rounded down to 0.1 dB.
- **Stated high-pass** is yours, and **High-pass** the advice. A safe one of yours stays in the chain, here 26 Hz.

### The same kind of subwoofer without a high-pass: FAIL

A ported box of the same size and tuning, with a bigger amplifier, a limiter at -1 dBFS and no subsonic filter:

```sh
python3 -m garage_audio.protection_limiter_engine --preset unprotected-ported-sub; echo "exit $?"
```

```text
Protection limiter: FAIL (unprotected-ported-sub)
  Driver             12 inch ported subwoofer without a high-pass, subwoofer, 400 W, Xmax 14 mm, Xmech 22 mm
  Box                ported, 70 l, tuned to 32 Hz
  Stated high-pass   none
  Voltage            39.9 V at 0 dBFS, 40.0 V safe (limited by the driver)
  Judged drive       -1.0 dBFS, 35.6 V (configured limiter)
  Excursion          33.07 mm at 15.0 Hz, -7.47 dB to Xmax, -3.54 dB to Xmech
  Ceilings           thermal 0.02 dBFS, excursion -8.47 dBFS
  Limiter            -8.5 dBFS, attack 9.8 ms, release 312 ms
  Trim               0.0 dB
  Amplifier          down by 0.0 dB
  High-pass          butterworth, order 4, 25.6 Hz (required)
  DSP linter         pass
Findings:
  [FAIL] UNPROTECTED_PORTED_SUB: The box tuned to 32 Hz has no high-pass; it needs at least 24 Hz and 12 dB/octave. Below its tuning a ported box does not hold the cone.
  [FAIL] EXCURSION_OVER_XMECH: The cone moves up to 33.1 mm at 15.0 Hz, beyond Xmech of 22 mm. This can destroy the driver.
Recommendations:
  - Set a Butterworth high-pass of 24 dB/octave at 25.6 Hz, then run the design again.
  - Set the limiter to -8.5 dBFS and the trim to 0.0 dB.
Assumptions:
  - Levels are those of sines. A strongly clipped or compressed signal at the same ceiling heats up to twice as much.
  - The excursion model is linear, without voice-coil inductance and with Qes = Qts. Data sheet values vary.
  - The excursion is judged from 15 to 200 Hz only. That of a tweeter near its crossover is not covered.
  - attack_ms and release_ms are for a compressor or an amplifier with a limiter. The Limiter of CamillaDSP clips at once and has no such settings.
  - The amplifier gain is the one stated. Every change of a gain knob or an input sensitivity needs a new design.
CamillaDSP chain (cut-only, not applied):
  devices:
    samplerate: 48000
    chunksize: 1024
    volume_limit: 0.0
    capture:
      type: Stdin
      channels: 1
      format: S32_LE
    playback:
      type: Stdout
      channels: 1
      format: S32_LE
  filters:
    protection_highpass:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 25.6
        order: 4
    protection_limiter:
      type: Limiter
      parameters:
        clip_limit: -8.5
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0]
      names: [protection_highpass, protection_limiter]
Read-only: nothing was changed and no sound was played. This is a calculation from stated values and not a measurement. Check the chain and its devices before you load it, and start with the volume down.
exit 1
```

A limiter at -1 dBFS keeps the coil safe, but not the cone: it would move 33.1 mm, and the driver bottoms out at 22 mm. After a FAIL the chain at
the end is **the corrected one and not yours**.

### An overpowered PA amplifier: WARN

```sh
python3 -m garage_audio.protection_limiter_engine --preset overpowered-amp-needs-trim | sed '/^Assumptions/,$d'
```

```text
Protection limiter: WARN (overpowered-amp-needs-trim)
  Driver             12 inch PA woofer, woofer, 250 W, Xmax 8 mm, Xmech 14 mm
  Box                sealed, 40 l
  Stated high-pass   butterworth, order 4, 45 Hz
  Voltage            318.5 V at 0 dBFS, 44.7 V safe (limited by the driver)
  Judged drive       -18.3 dBFS, 38.7 V (recommended limiter)
  Excursion          7.93 mm at 56.6 Hz, 0.08 dB to Xmax, 4.94 dB to Xmech
  Ceilings           thermal -17.05 dBFS, excursion -18.22 dBFS
  Limiter            -12.0 dBFS, attack 5.6 ms, release 178 ms
  Trim               -18.3 dB
  Amplifier          down by 6.3 dB
  High-pass          butterworth, order 4, 22.5 Hz (optional)
  DSP linter         pass
Findings:
  [WARN] EXCURSION_NEAR_XMAX: The cone moves up to 7.9 mm at 56.6 Hz, only 0.08 dB below Xmax of 8 mm.
  [WARN] AMP_HEADROOM_EXCESS: The driver needs a ceiling of -18.2 dBFS, below the lowest limiter of -12 dBFS: the amplifier has far too much gain.
Recommendations:
  - Do not add bass or gain. A lower level helps.
  - Load the trim of -18.3 dB with the limiter at -12 dBFS. Better: turn the amplifier down by at least 6.3 dB, state its new gain and run the design again before you change the trim.
```

The limiter may not go below -12 dBFS, so the trim does the rest. The digital trim works, but the better fix is the knob of the amplifier: with less
gain a wrong setting does less harm, and the noise goes down too. **Do only one of both and run the design again**, or you count the same cut twice.

### Your own driver

Save the values of the data sheet as `my-driver.json`:

```json
{
  "name": "15 inch party subwoofer",
  "role": "subwoofer",
  "pe_rms_w": 500,
  "re_ohm": 5.5,
  "z_nom_ohm": 8,
  "xmax_mm": 9,
  "xmech_mm": 18,
  "sd_cm2": 855,
  "fs_hz": 35,
  "qts": 0.36,
  "vas_l": 180,
  "enclosure_type": "ported",
  "vb_l": 140,
  "fb_hz": 38,
  "dac_max_vrms": 2,
  "amp_gain_db": 32,
  "amp_rated_watts": 700,
  "hpf_hz": 34,
  "hpf_order": 4
}
```

```sh
python3 -m garage_audio.protection_limiter_engine --input my-driver.json | sed '/^Assumptions/,$d'
```

```text
Protection limiter: WARN
  Driver             15 inch party subwoofer, subwoofer, 500 W, Xmax 9 mm, Xmech 18 mm
  Box                ported, 140 l, tuned to 38 Hz
  Stated high-pass   butterworth, order 4, 34 Hz
  Voltage            79.6 V at 0 dBFS, 63.2 V safe (limited by the driver)
  Judged drive       -4.1 dBFS, 49.7 V (recommended limiter)
  Excursion          8.95 mm at 53.5 Hz, 0.05 dB to Xmax, 6.07 dB to Xmech
  Ceilings           thermal -2.00 dBFS, excursion -4.05 dBFS
  Limiter            -4.1 dBFS, attack 7.4 ms, release 235 ms
  Trim               -4.1 dB
  Amplifier          down by 0.0 dB
  High-pass          butterworth, order 4, 30.4 Hz (required)
  DSP linter         pass
Findings:
  [WARN] EXCURSION_NEAR_XMAX: The cone moves up to 8.9 mm at 53.5 Hz, only 0.05 dB below Xmax of 9 mm.
  [WARN] NEEDS_TRIM_OR_GAIN_REDUCTION: A limiter alone does not hold the cone: loud bass that the high-pass has only lowered to the ceiling passes it unchanged.
Recommendations:
  - Do not add bass or gain. A lower level helps.
  - Load the trim of -4.1 dB together with the limiter, or turn the amplifier down by 4.1 dB, state its new gain and run the design again.
```

State the gain that is really set, and run the design again after every change of it. The [fields](#input-fields) are explained below.

### The CamillaDSP YAML

```sh
python3 -m garage_audio.protection_limiter_engine --preset ported-12in-garage-sub --emit-yaml; echo "exit $?"
```

```text
# Not applied. Verdict of the stated setup: PASS
# Preset ported-12in-garage-sub
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 1
    format: S32_LE
  playback:
    type: Stdout
    channels: 1
    format: S32_LE
filters:
  protection_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 26.0
      order: 4
  protection_limiter:
    type: Limiter
    parameters:
      clip_limit: -1.3
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0]
    names: [protection_highpass, protection_limiter]
exit 0
```

The verdict is in the first line. After a FAIL, a second line says that this is the corrected chain. The chain is complete, but its devices are
placeholders: one channel from stdin to stdout. Copy the filters and the pipeline step into your own configuration, give the step the output that
plays this driver, and keep the limiter last. Then [lint the whole configuration](#with-the-dsp-linter) again.

### From Python

```python
from garage_audio.protection_limiter_engine import design_protection_limiter

report = design_protection_limiter(preset='ported-12in-garage-sub', amp_gain_db=26.0)
print(report.verdict, report.recommended_limiter_dbfs, round(report.max_excursion_mm, 2))
```

```text
PASS -4.3 11.59
```

Keywords replace single values of a preset or a setup. `report.to_dict()` is what `--json` prints. Invalid values raise `ProtectionLimiterError`, a
`ValueError`.

## Presets

| Preset | What it shows | Verdict | Exit | Findings |
|---|---|---|---|---|
| `ported-12in-garage-sub` | 12 inch ported subwoofer, fb 32 Hz, with a BW4 subsonic filter at 26 Hz | PASS | 0 | None |
| `sealed-10in-workbench-sub` | Compact sealed 10 inch subwoofer with excursion and heat well inside the limits | PASS | 0 | None |
| `biamp-dome-tweeter-safe` | 1 inch dome tweeter with an LR4 high-pass at 2200 Hz and a thermal limiter | PASS | 0 | None |
| `overpowered-amp-needs-trim` | 800 W PA amplifier on a 250 W woofer: trim and amplifier knob, besides a limiter at -12 dBFS | WARN | 0 | `EXCURSION_NEAR_XMAX`, `AMP_HEADROOM_EXCESS` |
| `low-tuned-sub-near-xmax` | Low-tuned ported subwoofer within 1.5 dB of Xmax just below its tuning | WARN | 0 | `EXCURSION_NEAR_XMAX` |
| `unprotected-ported-sub` | Ported subwoofer without a subsonic high-pass: beyond Xmech below the tuning | FAIL | 1 | `UNPROTECTED_PORTED_SUB`, `EXCURSION_OVER_XMECH` |
| `unprotected-tweeter-500hz` | Bi-amp tweeter with a high-pass at only 500 Hz | FAIL | 1 | `UNPROTECTED_TWEETER_HPF` |
| `unsafe-limiter-and-playcap` | Limiter at 0 dBFS and a play cap of 300 min | FAIL | 1 | `UNSAFE_LIMITER_CEILING`, `PLAY_CAP_EXCEEDED` |

This is the end of the output of `--all`, which exits with 1 because three presets fail on purpose:

```sh
python3 -m garage_audio.protection_limiter_engine --all | sed -n '/^Summary/,$p'
```

```text
Summary:
  PASS  ported-12in-garage-sub       limiter  -1.3 dBFS  trim   0.0 dB
  PASS  sealed-10in-workbench-sub    limiter  -1.0 dBFS  trim   0.0 dB
  PASS  biamp-dome-tweeter-safe      limiter  -4.3 dBFS  trim   0.0 dB
  WARN  overpowered-amp-needs-trim   limiter -12.0 dBFS  trim -18.3 dB
  WARN  low-tuned-sub-near-xmax      limiter  -0.3 dBFS  trim  -0.3 dB
  FAIL  unprotected-ported-sub       limiter  -8.5 dBFS  trim   0.0 dB
  FAIL  unprotected-tweeter-500hz    limiter  -4.3 dBFS  trim   0.0 dB
  FAIL  unsafe-limiter-and-playcap   limiter  -0.1 dBFS  trim   0.0 dB
```

The limiter and trim are the recommended ones, also for a setup that fails.

## Options

Exactly one of the first four is required.

| Option | Meaning |
|---|---|
| `--preset NAME` | Design one preset |
| `--all` | Design every preset |
| `--list-presets` | Print the presets and exit, with `--json` including all values |
| `--input FILE` | Design the driver in a JSON file |
| `--json` | Print the whole report as JSON, including the sweep, the findings and the YAML. Wins over `--emit-yaml` |
| `--emit-yaml` | Print only the CamillaDSP configuration |

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset |
| 2 | Invalid value, unreadable file or wrong option, with one `error:` line on stderr |

A reader that leaves early, as with `| head`, does not change the code. So the command can guard a script:

```sh
python3 -m garage_audio.protection_limiter_engine --input my-driver.json > report.txt || echo "Do not play: read report.txt"
```

### Input fields

The file is one JSON object of at most 256 KiB and 16 levels. Unknown fields, a key that is there twice, NaN, infinities, `true` and numbers in quotes
are refused with exit code 2.

| Field | Range | Meaning |
|---|---|---|
| `name` | 1 to 80 characters | Shown in the report |
| `role` | `subwoofer`, `woofer`, `fullrange`, `tweeter` | `tweeter` requires its high-pass |
| `pe_rms_w` | 0.01 to 20000 W | Continuous thermal power (AES or RMS), not program or peak power |
| `re_ohm`, `z_nom_ohm` | 0.1 to 100, 0.1 to 200 ohm | DC resistance and nominal impedance |
| `xmax_mm`, `xmech_mm` | 0.01 to 200, 0.01 to 400 mm | One-way linear and mechanical limit. Without `xmech_mm`, 1.25 times Xmax |
| `sd_cm2`, `fs_hz`, `qts`, `vas_l` | 0.1 to 10000 cm², 1 to 20000 Hz, 0.01 to 20, 0.00001 to 20000 l | Thiele-Small parameters |
| `enclosure_type` | `sealed`, `ported`, `open_baffle` | Type of box |
| `vb_l` | 0.0001 to 100000 l | Net volume. Required except for an open baffle |
| `fb_hz` | 5 to 200 Hz | Tuning. Required for a ported box, and refused for others |
| `dac_max_vrms` | 0.001 to 50 V | Output of the DAC at 0 dBFS |
| `amp_gain_db` | 0 to 60 dB | Voltage gain of the amplifier as it is set |
| `amp_rated_watts` | 0.01 to 50000 W | Rated power into the nominal impedance |
| `digital_trim_db` | -120 to 0 dB, default 0 | Trim you already have |
| `limiter_dbfs` | Optional, safe from -12.0 to -0.1 dBFS | Your limiter. If it is given, your settings are judged |
| `hpf_hz`, `hpf_order`, `hpf_type` | Optional; 1 to 20000 Hz; 1, 2 or 4; `butterworth` or `linkwitz_riley` | Your high-pass. The order is 4 by default, and always for Linkwitz-Riley |
| `play_cap_minutes` | Default 180, safe up to 240 min | Longest session |

## Safety invariants

These rules have no option to turn them off:

| Rule | If it is broken |
|---|---|
| The limiter is from -12.0 to -0.1 dBFS | `UNSAFE_LIMITER_CEILING`, FAIL |
| Nothing boosts: the trim is at most 0.0 dB. `assert_cut_only()` checks every emitted chain | A trim above 0 dB is refused with exit code 2 |
| A ported box has a high-pass of at least second order, at 0.75 times its tuning or above | `UNPROTECTED_PORTED_SUB`, FAIL |
| A tweeter has a high-pass of at least second order, at 800 Hz or above | `UNPROTECTED_TWEETER_HPF`, FAIL |
| The play cap is at most 240 minutes | `PLAY_CAP_EXCEEDED`, FAIL |
| Not more voltage than the thermal power allows | `THERMAL_OVERLOAD`, FAIL |
| Not more excursion than Xmax | `EXCURSION_OVER_XMAX` or `EXCURSION_OVER_XMECH`, FAIL |
| The DSP linter accepts the emitted chain | `DSP_LINT_FAILED`, FAIL |
| Every number is finite, and a bool is no number | Refused with exit code 2 |

**800 Hz is the least that is accepted and not a recommendation.** Many domes have their resonance above it. For a tweeter without a safe high-pass
the engine recommends 2000 Hz with 24 dB/octave; the data sheet of the tweeter comes first.

The warnings are `EXCURSION_NEAR_XMAX` (at most 1.5 dB left), `AMP_CLIPPING`, `AMP_HEADROOM_EXCESS` and `NEEDS_TRIM_OR_GAIN_REDUCTION`.

## How it is calculated

### Heat

The highest safe voltage is that of the rated power, or of the amplifier if it has less:

```text
v_safe          = sqrt(min(pe_rms_w, amp_rated_watts) * z_nom_ohm)
v_full_scale    = dac_max_vrms * 10^(amp_gain_db / 20)
thermal ceiling = 20 * log10(v_safe / v_full_scale)   in dBFS
```

### Excursion

The excursion comes from the linear Thiele-Small model of the driver in its box, in steps of 1/12 octave from 15 to 200 Hz:

- **Sealed:** a second-order low-pass at `Fc = Fs * sqrt(1 + Vas/Vb)` with `Qtc = Qts * sqrt(1 + Vas/Vb)`. The air in the box holds the cone at every
  low frequency.
- **Ported:** the cone hardly moves at the tuning, where the port does the work. Below it the air only flows in and out of the port, and the cone moves
  almost as far as without a box. That is why the high-pass is required.
- **Open baffle:** the suspension of the driver alone.

The response of the high-pass is multiplied in, and the excursion ceiling is the level at which the worst frequency reaches Xmax.

### Limiter and trim do not add up

The order of the chain is high-pass, trim, limiter. A limiter only holds back what is above its ceiling. With a limiter at -6 dBFS and a trim of -3 dB, a
full-scale signal still leaves at -6 dBFS and not at -9. The engine therefore calculates with the lower one of both at every frequency. For the same reason a
limiter alone can be too little: bass that the high-pass has lowered to just the ceiling passes the limiter unchanged. Where that matters, the
trim is set as well.

### With the DSP linter

The engine decides **which** values protect the driver, and `garage_audio.dsp_linter` checks independently that the emitted chain **contains** them: no
gain above 0 dB, a limiter at the end, and a high-pass that suits the port or the tweeter. The result is the line `DSP linter`. If the linter refuses
the chain, the verdict is FAIL.

The linter is also the check for your whole configuration, after you have copied the filters. It reads JSON, so this takes the `camilladsp_config` of the report:

```sh
python3 -m garage_audio.protection_limiter_engine --preset ported-12in-garage-sub --json | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["camilladsp_config"]))' | python3 -m garage_audio.cli lint-dsp check - --ported-sub-channel 0 --port-tuning-hz 32
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak +0.00 dB at 420.8 Hz, limiter -1.3 dBFS, high-pass 26 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
Read-only: nothing was changed and no sound was played.
```

For a tweeter, use `--tweeter-channel`. See the [commands of the linter](dsp-linter.md#commands).

## Model limits

- **Sines, not music.** A strongly clipped or compressed signal at the same ceiling heats the coil up to twice as much. Long sessions and hot summer garages
  need more reserve: see the [thermal compression advisor](thermal-compression-advisor.md).
- **Linear.** The suspension and motor of a real driver change near Xmax, and the inductance is not modeled. Data sheet values vary, too.
- **15 to 200 Hz only.** The excursion of a tweeter or midrange near its crossover is not covered.
- **Between the steps** the peak can be slightly higher, by less than 0.1 dB with the presets. A very high Q (above about 5) makes it more.
- **The limiter of CamillaDSP clips at once.** It is a safety net and not a volume control: if it works all the time, turn down. `attack` and `release`
  are for a compressor or an amplifier with its own limiter.
- **Start quietly.** Load a new chain with the volume down, and listen for distortion or knocking before you turn up.
