# Gain structure and hiss engine

The music is off, and the tweeters hiss. Turning the volume down in the DSP does not help, because the noise is made behind it. This engine
calculates how loud that hiss is at the seat, how much of a digital cut belongs into the amplifier knob or a passive pad instead, and whether the DAC
overdrives the amplifier. The code is in `garage_audio/gain_structure_hiss_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device, does not use the network and applies nothing. **It is a calculation from the values you type
in, not a measurement.**

## Why the order matters

A DAC has a fixed noise floor. A digital cut lowers the music and leaves that noise where it is, and the amplifier then raises both. A cut
between the DAC and the amplifier lowers both together. So:

1. Leave the digital level high.
2. Turn the amplifier input knobs down, or fit passive XLR or TRS pads, until the loudest music reaches the level you want.
3. Do only the fine adjustment in the DSP.

This works on the noise of the DAC only. The amplifier has a noise of its own that no input pad changes. If that one dominates, the hiss falls by much
less than the pad, and only a quieter amplifier or less sensitive speakers help. The engine tells you which case you have.

## How to fix a hissing rig

1. **Find the source.** With the music stopped, turn the amplifier knob fully down. Hiss that goes away came through the input, from the DAC. Hiss that
   stays is the amplifier.
2. **Collect the values.** The data sheets have the maximum output (dBu) and dynamic range of the DAC, the gain, rated power and SNR of the
   amplifier, and the sensitivity and impedance of the speaker.
3. **Run the engine** and read `Recommended pad`. It is the total, including a pad that is already there.
4. **Turn the amplifier off, then set the analog side first.** Use the knobs, or an inline pad. Fixed pads come in steps such as 10 or 20 dB; take the
   nearest smaller one and do the rest with the knob or the DSP. Set left and right the same.
5. **Only then change the digital trim.** The other way round, the system plays louder by the whole difference.
6. **Start quietly** and check the level at the seat.

Typical cases:

- **Garage and PA:** horns with 105 dB and more turn microvolts into audible hiss, and PA amplifiers have much gain. Turn the knobs down first. A line
  level pad goes between DAC and amplifier, never between amplifier and speaker.
- **Studio monitors:** you sit at 1 m, in a quiet room. Use the input trim on the back, or a 10 to 20 dB pad in front of each monitor.
- **Hi-fi:** a 2 V DAC rarely needs a pad, unless the speakers are very sensitive.

## Examples

Run every command from the root of the checkout. The outputs are complete and unchanged.

### A horn that hisses

```sh
python3 -m garage_audio.gain_structure_hiss_engine --preset pro_dac_high_gain_pa_horn_hiss
```

```text
Gain structure: WARN (pro_dac_high_gain_pa_horn_hiss)
  DAC full scale   6.153 V RMS
  Idle noise       DAC 435.6 uV, amplifier 632.5 uV, together 767.9 uV
  Tweeter hiss     36.7 dBA at 1 m, 30.7 dBA at the seat; room 35 dBA
  Peak at 0 dBFS   129.0 dB at the seat, target 100 dB
  Amplifier input  6.153 V, full power at 1.589 V (+11.8 dB)
  Digital trim     -29.0 dB with the pad at 0.0 dB
  Recommended pad  -29.0 dB, then -11.8 dB of digital trim
  Hiss reduction   1.7 dB, to 29.0 dBA at the seat
Findings:
  [WARNING] AUDIBLE_TWEETER_HISS_RISK: The idle hiss of 30.7 dBA at the seat reaches the limit of 25.0 dBA for a room with 35 dBA.
  [WARNING] AMP_INPUT_CLIPPING_RISK: At 0 dBFS the DAC gives the amplifier 11.8 dB more than it needs for rated power; up to 6 dB is acceptable.
  [WARNING] EXCESSIVE_DIGITAL_ATTENUATION: The target level needs -29.0 dB of digital cut. More than 24 dB brings the music that much closer to the noise of the DAC.
Advice:
  - Set the amplifier knob or passive pad to -29.0 dB in total and use -11.77 dB of digital trim: the hiss falls by 1.7 dB.
  - A pad of -40.7 dB in total would take over the rest and need no digital trim.
  - The hiss stays audible with this pad, at 29.0 dBA. Most of it then comes from the amplifier itself, which no input pad lowers: use a quieter amplifier.
Read-only: nothing was played, changed or applied. Fit the pad or turn the amplifier down first, with the power off, and only then load a configuration with less digital cut: the other way round is louder.
```

The knob is worth turning, but this amplifier makes most of the hiss itself.

### An overdriven amplifier input

```sh
python3 -m garage_audio.gain_structure_hiss_engine --preset umc_dac_overdriving_amp_input_clip
```

```text
Gain structure: WARN (umc_dac_overdriving_amp_input_clip)
  DAC full scale   4.887 V RMS
  Idle noise       DAC 435.6 uV, amplifier 282.8 uV, together 519.4 uV
  Tweeter hiss     13.3 dBA at 1 m, 3.7 dBA at the seat; room 35 dBA
  Peak at 0 dBFS   98.5 dB at the seat, target 95 dB
  Amplifier input  4.887 V, full power at 1.004 V (+13.8 dB)
  Digital trim     -3.5 dB with the pad at 0.0 dB
  Recommended pad  -3.5 dB, then -13.8 dB of digital trim
  Hiss reduction   2.1 dB, to 1.6 dBA at the seat
Findings:
  [WARNING] AMP_INPUT_CLIPPING_RISK: At 0 dBFS the DAC gives the amplifier 13.8 dB more than it needs for rated power; up to 6 dB is acceptable.
Advice:
  - Set the amplifier knob or passive pad to -3.5 dB in total and use -13.76 dB of digital trim: the hiss falls by 2.1 dB.
  - Even then the DAC can overdrive the amplifier by 10.3 dB.
  - A pad of -17.2 dB in total would take over the rest and need no digital trim.
Read-only: nothing was played, changed or applied. Fit the pad or turn the amplifier down first, with the power off, and only then load a configuration with less digital cut: the other way round is louder.
```

### A quiet system

```sh
python3 -m garage_audio.gain_structure_hiss_engine --preset consumer_dac_bookshelf_optimal
```

```text
Gain structure: PASS (consumer_dac_bookshelf_optimal)
  DAC full scale   1.991 V RMS
  Idle noise       DAC 125.6 uV, amplifier 282.8 uV, together 309.5 uV
  Tweeter hiss     6.8 dBA at 1 m, -1.2 dBA at the seat; room 35 dBA
  Peak at 0 dBFS   98.0 dB at the seat, target 95 dB
  Amplifier input  1.991 V, full power at 1.418 V (+3.0 dB)
  Digital trim     -3.0 dB with the pad at 0.0 dB
  Recommended pad  -3.0 dB, then -3.0 dB of digital trim
  Hiss reduction   0.4 dB, to -1.6 dBA at the seat
Findings:
  [INFO] OPTIMAL_GAIN_STRUCTURE: The hiss is inaudible, the amplifier input is not overdriven and the digital cut is moderate.
Advice:
  - Set the amplifier knob or passive pad to -3.0 dB in total and use -2.96 dB of digital trim: the hiss falls by 0.4 dB.
  - A pad of -6.0 dB in total would take over the rest and need no digital trim.
Read-only: nothing was played, changed or applied. Fit the pad or turn the amplifier down first, with the power off, and only then load a configuration with less digital cut: the other way round is louder.
```

### CamillaDSP configuration

```sh
python3 -m garage_audio.gain_structure_hiss_engine --preset umc_dac_overdriving_amp_input_clip --emit-yaml
```

```yaml
# gain_structure_hiss_engine: cut-only. Placeholder device names: replace them.
# Only for an analog pad or amplifier knob at -3.46 dB in total. Set that first.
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
  digital_trim:
    type: "Gain"
    parameters:
      gain: -13.76
      inverted: false
  output_limiter:
    type: "Limiter"
    parameters:
      soft_clip: false
      clip_limit: -1.0
pipeline:
  - type: "Filter"
    channels:
      - 0
      - 1
    names:
      - "digital_trim"
      - "output_limiter"
```

The gain is the trim that is left **with the recommended pad in place**. It is never above 0 dB and is rounded to the quieter side. The limiter comes last.
The configuration is for full-range stereo; replace the device names, and do not use it as it is for an active speaker, which needs its crossover. The
engine passes it through the [DSP linter](dsp-linter.md) and refuses to emit it with any violation or warning.

### A refused request

```sh
python3 -m garage_audio.gain_structure_hiss_engine --preset unsafe_positive_analog_pad
```

```text
error: invalid_argument: analog_attenuator_db: must be a number from -120 to 0 dB
```

The exit status is 2.

## Commands

| Option | What it does |
|---|---|
| `--preset NAME` | Analyze a preset. Without it and `--input`: `consumer_dac_bookshelf_optimal`. |
| `--input PATH` | Analyze one JSON object with the [input values](#inputs-and-safety-bounds). |
| `--json` | Print the whole report, with the configuration and its lint result under `camilladsp`. |
| `--emit-yaml` | Print the CamillaDSP configuration only. |
| `--list-presets` | Print the presets. |

The exit status is 0 for every analysis, also if it flags a risk, and 2 for unsafe or invalid values, an unknown preset or wrong arguments.

## Presets

| Preset | Flags | Hiss at the seat | Digital trim needed | Recommended pad | Hiss reduction |
|---|---|---|---|---|---|
| `pro_dac_high_gain_pa_horn_hiss` | `AUDIBLE_TWEETER_HISS_RISK`, `AMP_INPUT_CLIPPING_RISK`, `EXCESSIVE_DIGITAL_ATTENUATION` | 30.7 dBA | -29.0 dB | -29.0 dB | 1.7 dB |
| `consumer_dac_bookshelf_optimal` | `OPTIMAL_GAIN_STRUCTURE` | -1.2 dBA | -3.0 dB | -3.0 dB | 0.4 dB |
| `umc_dac_overdriving_amp_input_clip` | `AMP_INPUT_CLIPPING_RISK` | 3.7 dBA | -3.5 dB | -3.5 dB | 2.1 dB |
| `studio_monitor_pad_fixed_quiet` | `OPTIMAL_GAIN_STRUCTURE` | 4.4 dBA | -8.8 dB | -28.8 dB | 0.3 dB |
| `unsafe_positive_analog_pad` | refused, exit 2 | | | | |
| `unsafe_amp_gain_90db` | refused, exit 2 | | | | |

## Flags

| Flag | When | What to do |
|---|---|---|
| `AUDIBLE_TWEETER_HISS_RISK` | Hiss at the seat of at least the room noise - 6 dB, or at least 25 dBA | Move the cut to the analog side; look at which device dominates |
| `AMP_INPUT_CLIPPING_RISK` | At 0 dBFS, the DAC gives the amplifier over 6 dB more than it needs for rated power | Fit a pad or turn the knob down |
| `EXCESSIVE_DIGITAL_ATTENUATION` | The target needs over 24 dB of digital cut | Move the cut to the analog side |
| `OPTIMAL_GAIN_STRUCTURE` | None of the others | Nothing |

## The math

All voltages are RMS, `Z` is the speaker impedance, `P` the rated power and `d` the distance in m.

```text
dac_full_scale_v          = 0.7746 * 10^(dac_max_output_dbu / 20)
DAC noise at the DAC      = dac_full_scale_v / 10^(dac_dynamic_range_db / 20)
DAC noise at the speaker  = DAC noise * 10^((analog_attenuator_db + amp_voltage_gain_db) / 20)
amplifier noise           = sqrt(P * Z) / 10^(amp_snr_db / 20)
V_noise                   = sqrt(DAC noise at the speaker^2 + amplifier noise^2)
hiss_spl_1m_dba           = sensitivity + 10 * log10((V_noise^2 / Z) / 1 W)
hiss_spl_seat_dba         = hiss_spl_1m_dba - 20 * log10(d)

unclipped drive           = dac_full_scale_v * 10^((analog_attenuator_db + amp_voltage_gain_db) / 20)
V_peak at 0 dBFS          = min(unclipped drive, sqrt(P * Z))
max_peak_spl_seat_db      = sensitivity + 10 * log10((V_peak^2 / Z) / 1 W) - 20 * log10(d)
digital_trim_needed_db    = min(0, target_peak_spl_seat_db - max_peak_spl_seat_db)
recommended_analog_pad_db = analog_attenuator_db + digital_trim_needed_db
hiss_reduction_db         = hiss_spl_seat_dba now - hiss_spl_seat_dba with the recommended pad

amp_input_full_power_v    = sqrt(P * Z) / 10^(amp_voltage_gain_db / 20)
amp_input_excess_db       = 20 * log10(dac_full_scale_v * 10^(analog_attenuator_db / 20) / amp_input_full_power_v)
```

**When the DAC overdrives the amplifier**, `digital_trim_needed_db` counts from rated power and leaves the excess out. The recommended pad, which follows
from it, is then too small to do the whole job. `digital_trim_after_pad_db` counts from the unclipped drive and contains the rest, so pad and emitted
trim together do reach the target without clipping. `full_pad_db` is the pad that needs no trim at all, and is the better choice if you can set it.

Assumptions:

- The dynamic range of the DAC and the SNR of the amplifier are A-weighted, as data sheets usually state them, and the speaker has its rated
  sensitivity at all frequencies. That is why the result is read as dBA. An unweighted figure makes the real hiss a little quieter than calculated.
- The level falls by 6 dB per doubling of the distance. In a room it falls less, so the hiss at a distant seat can be louder than calculated.
- The peak level is that of a full-scale sine, as its RMS value. The limiter is protection and is not part of it.
- The amplifier knob works like a pad in front of all amplifier noise. In some amplifiers a part of the noise comes before the knob.
- Hum, ground loops, and noise of a mixer or preamplifier are not included. A pad does not repair a ground loop.

## Inputs and safety bounds

Values outside of these limits, texts, NaN, infinities, missing required fields and unknown fields are refused.

| Field | Allowed | |
|---|---|---|
| `dac_max_output_dbu` | -20 to 30 dBu | required |
| `dac_dynamic_range_db` | 1 to 150 dB | required |
| `analog_attenuator_db` | -120 to 0 dB | required |
| `amp_voltage_gain_db` | 0.1 to 60 dB | required |
| `amp_rated_watts` | 0.01 to 20000 W | required |
| `amp_snr_db` | 1 to 150 dB | required |
| `speaker_sensitivity_db_1w1m` | 60 to 125 dB | required |
| `speaker_impedance_ohm` | 0.5 to 1000 ohm | required |
| `listening_distance_m` | 0.1 to 100 m | required |
| `target_peak_spl_seat_db` | 40 to 130 dB | required |
| `room_ambient_noise_dba` | 0 to 120 dBA | required |
| `camilladsp_gain_db` | -120 to 0 dB | default 0 |
| `limiter_dbfs` | -12 to -0.1 dBFS | default -1 |

`camilladsp_gain_db` is the digital trim you use now. It changes only `current_peak_spl_seat_db` in the JSON report; the trims are worked out from 0 dBFS.

## From Python

```python
from garage_audio import gain_structure_hiss_engine as engine

values = engine.preset_values('studio_monitor_pad_fixed_quiet')
values['listening_distance_m'] = 1.5
report = engine.analyze(values)
print(report['flags'], report['recommendation']['recommended_analog_pad_db'])
```

A refusal raises `GainStructureHissError` with a stable `code`.

## Related pages

- [Gain staging planner](gain-staging.md): DAC and amplifier sensitivity, trims and channel routing.
- [Noise floor advisor](noise-floor-advisor.md) and [ambient noise floor engine](ambient-noise-floor-engine.md): how loud the room itself is.
- [Limiter advisor](limiter-advisor.md): the limiter behind the trim.
- [Thermal compression advisor](thermal-compression-advisor.md): what high power does to the voice coil.
