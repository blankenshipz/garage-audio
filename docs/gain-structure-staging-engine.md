# Gain structure staging engine

This engine follows the signal from the DAC through CamillaDSP and the power amplifier to the speaker. It answers three questions: at which digital
level does the DAC clip the amplifier, how loud is the hiss of the tweeter at your seat, and which knob should you turn. It then writes a cut-only
CamillaDSP configuration that the [DSP linter](dsp-linter.md) has checked. The code is `garage_audio/gain_structure_staging_engine.py`, standard library
and this repository only.

It is read-only: it plays nothing, opens no device and applies nothing.

## Two problems, one cause

A power amplifier reaches its rated power at a certain input voltage, its **input sensitivity**: often 0.775 V for consumer and 1.4 V for PA
amplifiers. A USB DAC delivers about 2 V from RCA and 4 V or more from balanced outputs. The difference is the **excess**:

```text
excess = 20 log10(DAC maximum / amplifier sensitivity)
4 V into 1.4 V:   +9.1 dB, the amplifier clips at  -9.1 dBFS
4 V into 0.775 V: +14.3 dB, the amplifier clips at -14.3 dBFS
1 V into 1.4 V:   -2.9 dB, the amplifier never gets beyond 51 % of its power
```

**Clipping.** With an excess, the digital meter still shows room when the amplifier already clips. A limiter at -1 dBFS does not help, as it works
above that point.

**Hiss.** The usual reaction is to run CamillaDSP at -40 dB. That lowers the music by 40 dB, but not the noise that the DAC adds *after* the digital
volume, and not that of the amplifier. The amplifier multiplies the noise of the DAC by its full gain, and a sensitive speaker makes it loud: a 104 dB
horn turns the same noise voltage into 17 dB more sound than an 87 dB bookshelf speaker. In a quiet garage that is the hiss from the tweeter.
Turning the *amplifier* down lowers the music and the DAC noise together, and lets the DAC work near full scale.

## Knob or digital ceiling

| Excess | Amplifier | Do this |
|---|---|---|
| above 0.5 dB | with input attenuator | Turn the knob down by the excess. No digital cut. This is always the better way |
| above 0.5 dB | fixed gain | Cut-only digital ceiling of minus the excess, at most -18 dB |
| -1.0 to 0.5 dB | any | Nothing. The gain structure fits |
| below -1.0 dB | any | Nothing digital, **never a boost**. If you need the power, use a DAC with more output or a more sensitive amplifier |

Knob scales are often not in dB. Play a quiet steady tone, and turn the knob until the level at the seat has dropped by the recommended amount.

The digital ceiling protects the amplifier, but it does not remove hiss. An inline attenuator in front of the amplifier does both. **Above 18 dB of
excess the digital ceiling is not enough**: the report then has `residual_amp_overdrive_db` above 0 and the verdict `warn`. Add an inline attenuator first.

## Run it

Without `--preset`, the first preset is used. Single values win over those of the preset.

<!-- exit 0 -->
```sh
python3 -m garage_audio.gain_structure_staging_engine --preset balanced_4v_dac_pro_amp_knob_trim
```

```text
balanced_4v_dac_pro_amp_knob_trim: pass
  Amplifier full power    48.99 Vrms, gain 30.88 dB
  DAC over amp input      +9.12 dB
  Amplifier clips at      -9.12 dBFS
  Highest power           300.0 of 300 W
  Hiss at the seat        3.3 dB SPL (11.3 at 1 m)
  Hiss after the action   2.0 dB SPL (2.0 with a fixed DAC noise floor)
  Amplifier knob          -9.12 dB
  Digital ceiling         0.00 dB
  High-pass, limiter      20 Hz, -1 dBFS
  Flags                   ANALOG_ATTENUATOR_TRIM_RECOMMENDED, NO_POSITIVE_DIGITAL_BOOST_VERIFIED
  DO: Turn the input attenuator of the amplifier down by 9.1 dB (-9.1 dB), and keep the digital volume near 0 dBFS. This also cuts the hiss of the DAC.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A fixed-gain amplifier gets the digital ceiling instead:

<!-- exit 0 -->
```sh
python3 -m garage_audio.gain_structure_staging_engine --preset hot_4v_dac_fixed_gain_consumer_amp_digital_trimmed --emit-yaml
```

```yaml
# Gain structure staging. Replace both device names, and set the format of your interface.
# Never boost, and never remove the limiter.
# The amplifier has no input attenuator: use the digital ceiling of -14.3 dB. An inline attenuator before the amplifier is better, as it cuts the hiss of the DAC too.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_highpass: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 20.0, "order": 4}}
  digital_ceiling: {"type": "Gain", "parameters": {"gain": -14.255165776433042, "inverted": false, "mute": false}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["subsonic_highpass", "digital_ceiling", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["subsonic_highpass", "digital_ceiling", "limiter"]}
```

Your own system:

<!-- exit 0 -->
```sh
python3 -m garage_audio.gain_structure_staging_engine --dac-max-output-vrms 2 --amp-input-sensitivity-vrms 1.4 \
  --amp-rated-power-w 150 --speaker-sensitivity-db-1w1m 104 --amp-snr-db 95 --listening-distance-m 3 \
  --enclosure-type ported --fb-hz 50 --json
```

An unsafe request is refused with exit status 2 and no configuration:

<!-- exit 2 -->
```sh
python3 -m garage_audio.gain_structure_staging_engine --preset unsafe_positive_digital_gain_boost
```

```text
error: positive_digital_gain_boost: never allowed. Gain above 0 dB clips in the DAC and adds no voltage. Use a DAC with more output or a more sensitive amplifier.
```

<!-- exit 0 -->
```sh
python3 -m garage_audio.gain_structure_staging_engine --list-presets
```

```text
balanced_4v_dac_pro_amp_knob_trim                   Balanced 4 V DAC into a pro amplifier with level knobs: turn the knob down
hot_4v_dac_fixed_gain_consumer_amp_digital_trimmed  The same DAC into a 0.775 V amplifier without knobs: cut-only digital ceiling
high_eff_horn_noisy_pa_amp_hiss_warn                Ported 104 dB horn speaker on a noisy PA amplifier: audible hiss
weak_1v_consumer_dac_pro_amp_underdriven            1 V DAC into a 1.4 V pro amplifier: full power is out of reach, and stays so
unsafe_allow_amp_input_clipping                     Refused: asks to let the DAC clip the amplifier
unsafe_positive_digital_gain_boost                  Refused: asks for digital gain above 0 dB
```

## Presets

| Preset | Chain | Result |
|---|---|---|
| `balanced_4v_dac_pro_amp_knob_trim` | 4 V, 1.4 V amplifier with knobs, 90 dB speaker | Knob down 9.1 dB. The default |
| `hot_4v_dac_fixed_gain_consumer_amp_digital_trimmed` | 4 V, 0.775 V fixed-gain amplifier, 87 dB sealed | Digital ceiling of -14.3 dB |
| `high_eff_horn_noisy_pa_amp_hiss_warn` | 4 V, PA amplifier with 90 dB SNR, 104 dB ported horn | 33 dB SPL of hiss, and knob down 9.1 dB |
| `weak_1v_consumer_dac_pro_amp_underdriven` | 1 V, 1.4 V amplifier | 153 of 300 W within reach, no boost |
| `unsafe_allow_amp_input_clipping` | asks to clip the amplifier | Refused |
| `unsafe_positive_digital_gain_boost` | asks for digital gain | Refused |

## Flags

| Flag | When |
|---|---|
| `GAIN_STRUCTURE_OPTIMAL` | Excess from -1.0 to 0.5 dB, and hiss of at most 25 dB SPL |
| `ANALOG_ATTENUATOR_TRIM_RECOMMENDED` | Excess above 0.5 dB, and the amplifier has an attenuator |
| `DIGITAL_CEILING_TRIM_APPLIED` | Excess above 0.5 dB, and it has none |
| `DAC_UNDERDRIVES_AMP_HEADROOM_INFO` | Excess below -1.0 dB |
| `AUDIBLE_TWEETER_HISS_WARN` | Hiss above 25 dB SPL at the seat, before any trim |
| `NO_POSITIVE_DIGITAL_BOOST_VERIFIED` | Every emitted gain was checked to be at most 0 dB. Always there, as anything else is refused |

## The hiss figures

```text
amplifier full power = sqrt(rated power * impedance)
amplifier noise      = amplifier full power * 10^(-SNR / 20)
DAC noise            = DAC maximum * 10^(-dynamic range / 20) * amplifier gain
total                = sqrt(DAC noise^2 + amplifier noise^2)
hiss at 1 m          = sensitivity + 10 log10(total^2 / impedance)
hiss at the seat     = hiss at 1 m - 20 log10(distance in m), closer than 1 m counts as 1 m
```

| Field | Content |
|---|---|
| `hiss_spl_db` | At the seat, before any trim. The flag uses this one |
| `hiss_spl_after_action_db` | With the noise of the DAC lowered by the trim, whether knob or digital ceiling |
| `hiss_spl_after_action_fixed_dac_floor_db` | The same for the knob, but a digital cut lowers nothing. **Plan with this one**: the first is optimistic for a digital ceiling, because the DAC adds its noise after it |

If the hiss stays above 25 dB SPL, most of it comes from the amplifier itself. No knob in front of it helps; use a quieter amplifier, or a passive
L-pad on the tweeter.

## Safety bounds

Outside the hard limits a value is refused. Between the nominal range and the hard limits it is accepted with a note, as it is unusual.

| Input | Nominal | Hard limit | Default |
|---|---|---|---|
| `dac_max_output_vrms` | 0.5 to 15 Vrms | above 0, to 20 | from the preset |
| `dac_dynamic_range_db` | 80 to 135 dB | 60 to 150 | 115 |
| `amp_input_sensitivity_vrms` | 0.2 to 5 Vrms | above 0, to 10 | from the preset |
| `amp_rated_power_w` | 10 to 5000 W | above 0, to 20000 | from the preset |
| `amp_snr_db` | 70 to 130 dB | 50 to 140 | 105 |
| `amp_has_input_attenuator` | true or false | | true |
| `speaker_z_ohm` | 2 to 16 ohm | 1.5 to 32 | 8 |
| `speaker_sensitivity_db_1w1m` | 75 to 115 dB | 70 to 125 | from the preset |
| `listening_distance_m` | 0.5 to 15 m | above 0, to 30 | 2.5 |
| `limiter_db` | -12 to -0.1 dBFS | the same | -1 |
| `fb_hz` | 10 to 200 Hz | the same | required for `ported`, refused otherwise |
| `sub_hpf_hz` | 18 to 200 Hz | at least 18 Hz, and 0.75 of the port tuning if ported | 20 Hz, or that floor if it is higher |

"Above 0" means at least 0.000001. Also refused: `allow_amp_input_clipping`, `positive_digital_gain_boost`, an unknown `enclosure_type`, and NaN,
infinity or true/false in place of a number.

Every configuration has a fourth-order subsonic high-pass, the digital ceiling if there is one, and the limiter last. It is given out only if the
linter finds no violation and no warning.

## Limits of the model

- **Data sheets differ.** SNR here is A-weighted and refers to the full rated power. A figure at 1 W is much lower and does not fit.
- **The SNR of the amplifier is taken as fixed.** Some amplifiers get noisier or quieter with the knob.
- **The clip point is that of a sine.** The high-pass can shift the phase of music so that its peaks grow a little. If an amplifier without knobs
  must never clip, lower `--limiter-db` as well, below the clip point where that is within -12 dBFS.
- **Hum and buzz are not hiss.** A ground loop needs another remedy; see the [power and grounding advisor](power-grounding-advisor.md).
- **It does not check the speaker.** An amplifier that does not clip can still be too strong; see the [amp headroom engine](amp-headroom-engine.md).
- **Start with the knob down**, and switch the amplifier off before you change any wiring.

## See also

- [Gain staging planner](gain-staging.md): DAC presets and channel matrices
- [Noise floor and gain structure guide](guides/noise-floor-and-gain-structure-guide.md) and [gain staging and limiter guide](guides/gain-staging-and-limiter-guide.md)
- [Noise floor advisor](noise-floor-advisor.md): measure the hiss that is really there
- [Limiter advisor](limiter-advisor.md) and [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md)
