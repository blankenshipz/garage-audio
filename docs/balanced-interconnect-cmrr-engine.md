# Balanced interconnects, ground-loop hum and level matching

Find out whether a line-level cable will hum, lose treble or arrive at the wrong level **before** you pull it through the
garage. The engine takes the connection, the length, the impedances, the nominal levels and the voltage between the two
grounds. It answers with the numbers, a list of flags, and a CamillaDSP configuration that can only cut.

The code is `garage_audio/balanced_interconnect_cmrr_engine.py`. It needs Python 3 and nothing else. It is read-only: it
opens no audio device, uses no network, writes no file and changes no setting. It calculates from what you type in and
measures nothing.

**The short version:**

1. For any run over 5 m, or between two circuits, use balanced XLR or TRS at both ends.
2. If one end only has RCA, put a line isolation transformer in the cable.
3. From a +4 dBu source into a -10 dBV input, cut by 11.79 dB. The other way round, add hardware gain, never a DSP boost.

> **Never lift the safety earth** to stop hum: no cheater plugs, no cut or taped ground pins. One internal fault then puts
> mains voltage on the chassis and on every cable connected to it. Break the loop in the audio cable instead. See the
> [power and grounding advisor](power-grounding-advisor.md).

## Why garages hum

Two pieces of equipment that are plugged in at different places do not have exactly the same ground. Leakage current from
everything else on those circuits flows through the ground wires, and leaves a small mains-frequency voltage between the
two chassis. An audio cable between them closes the loop. Garages have more than their share of causes:

- **EV chargers** have mains filters that leak to ground while charging, and often sit on their own circuit. Hum or buzz
  that comes and goes with charging points there.
- **Freezers and refrigerators** leak through the motor windings and filters. Hum that follows the compressor points there.
- **Subpanels** in a detached garage are at the end of a long feeder. Equipment on the house side and on the garage side
  can be many millivolts apart, or more if something is wired incorrectly.
- **Two breakers** for the source and the amplifier make the loop as large as the wiring between them.

Put all the audio equipment on one circuit first. It costs nothing and often is enough.

If you measure more than about 1 V between two grounds, stop: that can be a wiring fault. Have a licensed electrician look
at it before you connect anything. Leave all work in a panel to them as well.

## Balanced or RCA

An RCA cable has one signal wire, and its shield is also the return of the signal. The voltage between the grounds stands
across that shield, and the input adds it to the music. A balanced cable has two signal wires, and the input takes the
difference between them. What is the same on both, such as the ground voltage, is rejected. How well is the common-mode
rejection ratio, CMRR.

| Connection | `--topology` | Rejection in the model | Use |
|---|---|---|---|
| XLR or TRS at both ends | `balanced_xlr_trs` | CMRR, 70 dB by default | Long runs and separate circuits |
| Impedance-balanced output | `pseudo_balanced_impedance` | CMRR, 70 dB by default | As good, if the input is balanced |
| Transformer or passive DI | `transformer_isolated_di` | CMRR + 20 dB | RCA equipment, or grounds far apart |
| RCA or TS | `unbalanced_rca_ts` | 0 dB, whatever the CMRR | Up to 5 m, on one circuit |

Real inputs vary. Pass `--cmrr-db` with the value from the data sheet, at 50 or 60 Hz if it gives one; simple inputs can be
as low as 40 dB. An adapter from XLR to RCA makes the connection unbalanced, so choose `unbalanced_rca_ts` for it.

## Quick start

Run these from the top folder of the repository.

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --list-presets
balanced_xlr_pro_15m_clean             Balanced +4 dBu DAC to a pro amplifier over 15 m of XLR
pro_dac_to_consumer_amp_rca_hot_hum    +4 dBu DAC into a -10 dBV amplifier over RCA, on two circuits: too hot, and it hums
long_25m_rca_high_z_hf_rolloff         25 m of RCA from a 2200 ohm consumer source: dull, and it hums
transformer_di_split_breaker_isolated  Source and amplifier on different breakers, 100 mV apart, with an isolation transformer
unsafe_positive_level_boost            REFUSED: asks for a DSP boost from -10 dBV to +4 dBu
unsafe_limiter_0db                     REFUSED: asks for a limiter at 0 dBFS
```

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine
Preset        balanced_xlr_pro_15m_clean
Connection    Balanced XLR or TRS, 15 m, 1500 pF
Impedance     150 ohm into 20000 ohm, ratio 133.3, loss -0.06 dB
Treble        0.00 dB at 20 kHz, cutoff 712.7 kHz
Level         +4.000 dBu into +4.000 dBu, mismatch +0.000 dB
Trim          0.000 dB, cut only
Hum           -127.8 dBu, 131.8 dB below the signal
Rejection     70.0 dB of 1 mV at 60 Hz
DSP linter    pass, 0 violations, 0 warnings
Flags         INTERCONNECT_CLEAN_OPTIMAL
- Nothing to change.
Read-only: calculated, not measured. Nothing was changed and no sound was played.
```

| Preset | Shows |
|---|---|
| `balanced_xlr_pro_15m_clean` | A long balanced run with nothing to change; used without `--preset` |
| `pro_dac_to_consumer_amp_rca_hot_hum` | A level mismatch and a ground loop |
| `long_25m_rca_high_z_hf_rolloff` | Treble loss, a run that is too long, and hum |
| `transformer_di_split_breaker_isolated` | Two circuits, isolated |
| `unsafe_positive_level_boost`, `unsafe_limiter_0db` | Refusals |

Any option replaces one value of the preset:

| Option | Accepted | Default |
|---|---|---|
| `--topology` | see [the table above](#balanced-or-rca) | `balanced_xlr_trs` |
| `--cable-length-m` | above 0, to 300 | preset |
| `--cable-cap-pf-per-m` | above 0 | 100 |
| `--source-z-ohm`, `--load-z-ohm` | above 0; typically 100 to 600, and 10000 to 47000 | 150, 20000 |
| `--source-level`, `--load-level` | `pro_plus4_dbu`, `consumer_minus10_dbv` | `pro_plus4_dbu` |
| `--cmrr-db` | 0 to 120 | 70, or 0 for unbalanced |
| `--mains-hz` | 50 or 60 | 60 |
| `--ground-diff-mv` | 0 or above, in mV RMS | 1 |
| `--limiter-db` | -12 to -0.1 dBFS | -1 |
| `--apply-emergency-hum-notch` | | off |

`--json` prints everything for scripts, including the YAML. `--emit-yaml` prints only the CamillaDSP configuration. With
both, you get the JSON. The exit status is `0` for a report, whatever its flags, and `2` for a refusal.

## Examples

### A pro DAC into a consumer amplifier

Too hot, and it hums, because the DAC and the amplifier are on two circuits:

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --preset pro_dac_to_consumer_amp_rca_hot_hum
Preset        pro_dac_to_consumer_amp_rca_hot_hum
Connection    Unbalanced RCA or TS, 3 m, 300 pF
Impedance     150 ohm into 20000 ohm, ratio 133.3, loss -0.06 dB
Treble        0.00 dB at 20 kHz, cutoff 3563.3 kHz
Level         +4.000 dBu into -7.788 dBu, mismatch +11.788 dB
Trim          -11.788 dB, cut only
Hum           -43.8 dBu, 47.8 dB below the signal
Rejection     0.0 dB of 5 mV at 60 Hz
DSP linter    pass, 0 violations, 0 warnings
Flags         LEVEL_MISMATCH_HOT_TRIM_REQUIRED, GROUND_LOOP_HUM_AUDIBLE
- Apply the cut-only trim, or use the -10 dBV output setting of the source if it has one.
- Break the loop in hardware: a balanced connection or a line isolation transformer, and all audio equipment on one circuit. Never lift the safety earth.
Read-only: calculated, not measured. Nothing was changed and no sound was played.
```

The trim solves the level, but **not the hum**. The hum enters in the cable, after the DSP. Turning down the signal in DSP
even brings it closer to the hum. If the DAC has a -10 dBV output setting, that has the same effect. An attenuator at the
input of the amplifier lowers both together.

### 25 m of RCA

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --preset long_25m_rca_high_z_hf_rolloff
Preset        long_25m_rca_high_z_hf_rolloff
Connection    Unbalanced RCA or TS, 25 m, 2500 pF
Impedance     2200 ohm into 47000 ohm, ratio 21.4, loss -0.40 dB
Treble        -1.57 dB at 20 kHz, cutoff 30.3 kHz
Level         -7.788 dBu into -7.788 dBu, mismatch +0.000 dB
Trim          0.000 dB, cut only
Hum           -57.8 dBu, 50.0 dB below the signal
Rejection     0.0 dB of 1 mV at 60 Hz
DSP linter    pass, 0 violations, 0 warnings
Flags         GROUND_LOOP_HUM_AUDIBLE, LONG_UNBALANCED_RUN_WARN, CABLE_HF_ROLLOFF_WARN
- Break the loop in hardware: a balanced connection or a line isolation transformer, and all audio equipment on one circuit. Never lift the safety earth.
- Keep unbalanced cables at 5 m or less. For a longer run, convert to balanced at the source.
- Use a shorter cable, one with less capacitance, or a source or line driver with a lower output impedance.
Read-only: calculated, not measured. Nothing was changed and no sound was played.
```

The capacitance of the cable and the output impedance of the source form a low-pass. The same cable on a 150 ohm output
would lose almost nothing:

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --preset long_25m_rca_high_z_hf_rolloff --source-z-ohm 150
Preset        long_25m_rca_high_z_hf_rolloff
Connection    Unbalanced RCA or TS, 25 m, 2500 pF
Impedance     150 ohm into 47000 ohm, ratio 313.3, loss -0.03 dB
Treble        -0.01 dB at 20 kHz, cutoff 425.8 kHz
Level         -7.788 dBu into -7.788 dBu, mismatch +0.000 dB
Trim          0.000 dB, cut only
Hum           -57.8 dBu, 50.0 dB below the signal
Rejection     0.0 dB of 1 mV at 60 Hz
DSP linter    pass, 0 violations, 0 warnings
Flags         GROUND_LOOP_HUM_AUDIBLE, LONG_UNBALANCED_RUN_WARN
- Break the loop in hardware: a balanced connection or a line isolation transformer, and all audio equipment on one circuit. Never lift the safety earth.
- Keep unbalanced cables at 5 m or less. For a longer run, convert to balanced at the source.
Read-only: calculated, not measured. Nothing was changed and no sound was played.
```

The treble is back, but the hum is not gone. Only a balanced connection or a transformer solves that.

### Two breakers with a transformer

The grounds are 100 mV apart here, twenty times as much as in the first example, and the result is still clean:

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --preset transformer_di_split_breaker_isolated
Preset        transformer_di_split_breaker_isolated
Connection    Transformer-isolated or DI box, 10 m, 1000 pF
Impedance     150 ohm into 20000 ohm, ratio 133.3, loss -0.06 dB
Treble        0.00 dB at 20 kHz, cutoff 1069.0 kHz
Level         +4.000 dBu into +4.000 dBu, mismatch +0.000 dB
Trim          0.000 dB, cut only
Hum           -107.8 dBu, 111.8 dB below the signal
Rejection     90.0 dB of 100 mV at 60 Hz
DSP linter    pass, 0 violations, 0 warnings
Flags         INTERCONNECT_CLEAN_OPTIMAL
- Nothing to change.
Read-only: calculated, not measured. Nothing was changed and no sound was played.
```

### A refusal

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --preset unsafe_positive_level_boost
error: allow_positive_level_boost: refused, this engine only cuts. A boost raises noise and hum and takes headroom; use a hardware gain stage or an active DI box
```

`unsafe_limiter_0db` is refused in the same way. Both exist to show and test the limits, and no other option makes them pass.

## Level matching, cut only

Professional equipment works at +4 dBu, 1.228 V. Consumer equipment works at -10 dBV, 0.3162 V, which is about -7.79 dBu.
The difference is 11.79 dB, not 14 dB, because dBu and dBV have different references.

| Source | Load | Mismatch | Trim | What to do |
|---|---|---|---|---|
| +4 dBu | -10 dBV | +11.788 dB | -11.788 dB | Cut, or use an attenuator |
| -10 dBV | +4 dBu | -11.788 dB | 0 dB | Hardware gain: a line level converter or an active DI box |
| the same | the same | 0 dB | 0 dB | Nothing |

There is no boost for the second case. A digital signal near full scale has no room for 11.79 dB, and the limiter would
flatten it. What does get louder is the noise and hum already in the recording or on an analog input. A passive DI box or
transformer isolates, but does not add this gain.

The engine takes -10 dBV as -7.788 dBu. With the exact reference of 0.7746 V it is -7.782 dBu; nobody hears 0.006 dB.
For the rest of the chain, see [gain staging](gain-staging.md).

## Why hardware beats a notch

`--apply-emergency-hum-notch` adds two narrow cuts of 12 dB with a Q of 16, at the mains frequency and at twice that:

```console
$ python3 -m garage_audio.balanced_interconnect_cmrr_engine --preset pro_dac_to_consumer_amp_rca_hot_hum --apply-emergency-hum-notch --emit-yaml
# Interconnect level matching: cut-only trim and limiter. Calculated, not measured, and not applied.
# The devices are neutral pipes: put your own capture and playback devices in their place.
# Keep the limiter as the last filter, and start with the volume down.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 2
    format: S32_LE
filters:
  level_match_trim:
    type: Gain
    parameters:
      gain: -11.788
      inverted: false
      mute: false
  hum_notch_60hz:
    type: Biquad
    parameters:
      type: Peaking
      freq: 60.0
      q: 16.0
      gain: -12.0
  hum_notch_120hz:
    type: Biquad
    parameters:
      type: Peaking
      freq: 120.0
      q: 16.0
      gain: -12.0
  safety_limiter:
    type: Limiter
    parameters:
      soft_clip: false
      clip_limit: -1.0
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [level_match_trim, hum_notch_60hz, hum_notch_120hz, safety_limiter]
```

It is for one evening, not a repair:

- **It only reaches hum that passes through the DSP**, for example from a turntable or mixer on an analog input. Hum that
  enters between the DSP and the amplifier, as in this preset, is not touched at all.
- **It leaves the harmonics.** Ground-loop buzz reaches far beyond 120 Hz, and the ear is much more sensitive there.
- **It cuts music.** 60 Hz is the middle of the bass, and a narrow filter also rings.
- **12 dB is little.** A balanced input rejects 70 dB in this model, at all these frequencies and without touching the music.

The cuts use the `Peaking` type, because the `Notch` type of CamillaDSP has no gain setting. The capture and playback
devices in the output are neutral pipes: put in your own, and check the result with the [DSP linter](dsp-linter.md).

## Flags

| Flag | Raised when |
|---|---|
| `LEVEL_MISMATCH_HOT_TRIM_REQUIRED` | +4 dBu source, -10 dBV load |
| `UNDERDRIVEN_CONSUMER_TO_PRO_WARN` | -10 dBV source, +4 dBu load |
| `GROUND_LOOP_HUM_AUDIBLE` | the hum is less than 70 dB below the signal |
| `LONG_UNBALANCED_RUN_WARN` | RCA or TS longer than 5 m |
| `CABLE_HF_ROLLOFF_WARN` | more than 0.5 dB lost at 20 kHz |
| `LOW_BRIDGING_RATIO_WARN` | the input impedance is less than 10 times the output impedance |
| `INTERCONNECT_CLEAN_OPTIMAL` | none of the others |

## How it is calculated

| Value | Formula |
|---|---|
| `c_total_pf` | length * capacitance per metre |
| `r_eff_ohm` | R_out * R_in / (R_out + R_in) |
| `f_c_hz` | 1 / (2 pi * R_eff * C_total) |
| `hf_loss_20khz_db` | 20 log10(1 / sqrt(1 + (20000 / f_c)^2)) |
| `bridging_ratio` | R_in / R_out |
| `divider_loss_db` | 20 log10(R_in / (R_out + R_in)) |
| `ground_diff_dbu` | 20 log10(V / 0.775) |
| `hum_dbu` | ground_diff_dbu - rejection |
| `hum_snr_db` | level of the source in dBu - hum_dbu |

With a ground difference of 0 there is no hum, and the last three are `null` in the JSON.

## Safety bounds

These are refused with a message on the standard error output and exit status `2`:

- any request for a positive level boost;
- a cable length of 0 or less, or above 300 m, and a capacitance or impedance of 0 or less;
- a CMRR below 0 or above 120 dB, a negative ground difference, and a mains frequency other than 50 or 60 Hz;
- a limiter outside -12 to -0.1 dBFS;
- numbers that are not finite, and names that are not known.

Every configuration has gains of 0 dB or less and a limiter as the last filter on both channels. It is only given out if the
DSP linter finds no violation and no warning.

## Limitations

- The hum is a worst case: the whole ground voltage is assumed to reach the input. Real cables with a good shield get less.
- The 20 dB for a transformer is a cautious round number, not a data sheet value.
- 70 dB is measured against the nominal level. Sensitive speakers in a quiet garage can make fainter hum audible.
- Radio interference, hum from a magnetic field near a transformer, and noise over USB are not covered.
- The input capacitance of the load is not included. Add it to the cable if you know it.

## From Python

```python
from garage_audio.balanced_interconnect_cmrr_engine import analyze

report = analyze(topology='unbalanced_rca_ts', cable_length_m=8, ground_diff_mv=3)
print(report['flags'], report['hum_snr_db'])
```

A refused value raises `InterconnectError`, a `ValueError`.
