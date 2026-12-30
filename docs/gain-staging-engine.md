# Gain staging and noise-floor engine

Hiss from the tweeters while nothing plays, or harsh peaks at half volume, often have the same cause: the levels between the DAC, the amplifier and
the speaker do not fit together. This engine follows signal and noise from 0 dBFS to your ear. It names the stage that clips first, estimates the
hiss at the seat in dB SPL, and tells you how much to attenuate, where, and in which order.

The code is in `garage_audio/gain_staging_engine.py` (standard library only). It is read-only: it plays nothing, opens no audio device and applies
nothing. **It is a calculation from the values you type in, not a measurement.**

## Run this before you power up

| You are about to | What can go wrong | Start with |
|---|---|---|
| Connect a PA amplifier with its input controls fully open | It amplifies the noise of the DAC by 36 dB, and a deep digital trim does not lower that noise | [`wide-open-pa-amp-hiss`](#a-pa-amplifier-at-full-gain-warn) |
| Replace a consumer DAC with a pro interface | +18 dBu drives a 0.775 Vrms input 17.9 dB too hot | [`hot-dac-clips-amp-input`](#a-pro-dac-into-a-consumer-input-fail) |
| Put a horn or compression driver on the amplifier you have | At 104 dB sensitivity you hear the noise of the amplifier itself | [`high-eff-horn-tweeter-hiss`](#a-high-efficiency-horn-fail) |
| Commission a balanced 2.1 system | Usually nothing, and now you know the margin | [`balanced-pro-21-garage`](#a-balanced-garage-system-pass) |

**Do it now:** run the preset closest to your system, then [enter your own data sheet values](#your-own-system). It takes no hardware, and a FAIL on
the screen is cheaper than one in a tweeter.

## Quick start

Run the commands from the root of the checkout. The text outputs on this page are complete and unchanged.

```sh
python3 -m garage_audio.gain_staging_engine --list-presets
```

```text
balanced-pro-21-garage           Balanced 4.9 Vrms interface, 26 dB amplifier and 89 dB mains of a 2.1 garage system
consumer-rca-bookshelf           2.0 Vrms RCA DAC, integrated amplifier and garage bookshelf speakers
wide-open-pa-amp-hiss            36 dB PA amplifier at full gain behind -28 dB of digital trim
hot-dac-clips-amp-input          +18 dBu interface straight into a 0.775 Vrms consumer amplifier input
high-eff-horn-tweeter-hiss       104 dB compression driver on a noisy 32 dB amplifier
positive-digital-boost-refused   The balanced garage chain at low amplifier gain with a +4 dB digital boost
unsafe-limiter-0dbfs             The balanced garage chain with a limiter that does nothing
play-cap-exceeded-300m           The balanced garage chain with a play cap of 5 hours
```

The last three presets break a safety rule on purpose, to show what a refusal looks like.

### A balanced garage system: PASS

```sh
python3 -m garage_audio.gain_staging_engine --preset balanced-pro-21-garage; echo "exit $?"
```

```text
PASS  balanced-pro-21-garage
  Digital peak     -12.0 dBFS       quantization floor -146.3 dBFS
  DAC output       1.23 Vrms        +4.0 dBu, noise -104.0 dBu
  Amp input        1.23 Vrms        clips at 1.42 Vrms, margin +1.2 dB
  Amp output       24.6 Vrms        clips at 28.3 Vrms, headroom +1.2 dB
  Amp noise        133 uV           mostly upstream
  Speaker          75.4 W           thermal margin +3.0 dB
  Clean maximum    102.5 dB SPL     at 0 dBFS now 101.2 dB SPL
  Hiss at the ear  -4.1 dB SPL      INAUDIBLE, system SNR 106.6 dB
  Tightest stage   amp_clip         +1.2 dB
  Recommendation: First attenuate by 9.8 dB with a pad or the input control of the power amplifier, then set the digital trim to -1.0 dB: 102.4 dB SPL peak with -7.0 dB SPL hiss (2.9 dB less).
exit 0
```

**Tightest stage** is the one that clips first when you turn up. **Clean maximum** is the loudest peak before the amplifier clips or the speaker is
above its continuous rating. A negative hiss level is far below what anybody hears.

### A PA amplifier at full gain: WARN

```sh
python3 -m garage_audio.gain_staging_engine --preset wide-open-pa-amp-hiss; echo "exit $?"
```

```text
WARN  wide-open-pa-amp-hiss
  Digital peak     -28.0 dBFS       quantization floor -146.3 dBFS
  DAC output       0.159 Vrms       -13.7 dBu, noise -93.7 dBu
  Amp input        0.159 Vrms       clips at 0.897 Vrms, margin +15.0 dB
  Amp output       10 Vrms          clips at 56.6 Vrms, headroom +15.0 dB
  Amp noise        1066 uV          mostly upstream
  Speaker          12.6 W           thermal margin +13.8 dB
  Clean maximum    119.8 dB SPL     at 0 dBFS now 106.0 dB SPL
  Hiss at the ear  26.5 dB SPL      AUDIBLE_HISS_WARN, system SNR 93.2 dB
  Tightest stage   speaker_thermal  +13.8 dB
  [WARN] EXCESSIVE_DIGITAL_ATTENUATION_WARN: -28 dB digital trim in front of 36 dB amplifier gain gives away signal-to-noise ratio. Attenuate at the amplifier instead.
  [WARN] AUDIBLE_HISS_WARN: 26.5 dB SPL of hiss at the listening position, mostly from the stages before the amplifier.
  Recommendation: First attenuate by 28.0 dB with a pad or the input control of the power amplifier, then set the digital trim to -1.0 dB: 105.0 dB SPL peak with 17.1 dB SPL hiss (9.5 dB less).
exit 0
```

The digital trim made the music quieter, but not the noise of the DAC. With the cut at the amplifier instead, the hiss falls by 9.5 dB at nearly the
same peak level.

### A pro DAC into a consumer input: FAIL

```sh
python3 -m garage_audio.gain_staging_engine --preset hot-dac-clips-amp-input; echo "exit $?"
```

```text
FAIL  hot-dac-clips-amp-input
  Digital peak     -0.1 dBFS        quantization floor -146.3 dBFS
  DAC output       6.08 Vrms        +17.9 dBu, noise -100.0 dBu
  Amp input        6.08 Vrms        clips at 0.775 Vrms, margin -17.9 dB
  Amp output       216 Vrms         clips at 28.3 Vrms, headroom -17.7 dB
  Amp noise        395 uV           mostly amp_self
  Speaker          100 W            thermal margin -16.9 dB
  Clean maximum    101.2 dB SPL     at 0 dBFS now 101.5 dB SPL
  Hiss at the ear  4.4 dB SPL       INAUDIBLE, system SNR 96.9 dB
  Tightest stage   amp_clip         -17.9 dB
  [FAIL] AMP_INPUT_CLIP_FAIL: The amplifier gets 6.08 Vrms and clips from 0.775 Vrms, 17.9 dB too hot.
  [WARN] AMP_CLIP_WARN: The output would need 216 Vrms and clips at 28.3 Vrms. A clipped amplifier can put more than its rated power into a tweeter.
  Recommendation: First attenuate by 17.9 dB with a pad or the input control of the power amplifier, then set the digital trim to -0.1 dB: 101.2 dB SPL peak with 1.5 dB SPL hiss (2.8 dB less).
exit 1
```

Here use a pad **in front of** the amplifier. The input control of many amplifiers sits behind the input stage, so turning it down does not stop that
stage from clipping.

### A high-efficiency horn: FAIL

```sh
python3 -m garage_audio.gain_staging_engine --preset high-eff-horn-tweeter-hiss; echo "exit $?"
```

```text
FAIL  high-eff-horn-tweeter-hiss
  Digital peak     -12.0 dBFS       quantization floor -146.3 dBFS
  DAC output       0.502 Vrms       -3.8 dBu, noise -101.8 dBu
  Amp input        0.502 Vrms       clips at 0.71 Vrms, margin +3.0 dB
  Amp output       20 Vrms          clips at 28.3 Vrms, headroom +3.0 dB
  Amp noise        1521 uV          mostly amp_self
  Speaker          50 W             thermal margin +2.0 dB
  Clean maximum    120.0 dB SPL     at 0 dBFS now 118.0 dB SPL
  Hiss at the ear  35.6 dB SPL      EXCESSIVE_HISS_FAIL, system SNR 84.4 dB
  Tightest stage   speaker_thermal  +2.0 dB
  [FAIL] EXCESSIVE_HISS_FAIL: 35.6 dB SPL of hiss at the listening position, mostly from the amplifier itself.
  Recommendation: First attenuate by 7.0 dB with a pad or the input control of the power amplifier, then set the digital trim to -3.0 dB: 120.0 dB SPL peak with 35.5 dB SPL hiss (0.1 dB less). The hiss left is the noise of the amplifier itself: only a quieter amplifier or a less sensitive speaker helps.
exit 1
```

No setting fixes this one: attenuation at the input gains only 0.1 dB, because the noise is made behind it. Use a quieter amplifier, or a suitable
L-pad between amplifier and driver. To estimate the L-pad, lower the sensitivity by its attenuation.

## Apply the recommendation

**Attenuate analog first, then set the digital trim.** The new trim is usually higher than the old one. Without the attenuator in place, raising it
makes the system louder at once, by 27 dB in the PA example.

1. Stop playback, turn the volume down and switch the amplifier off.
2. Fit the pad or turn down the input control of the amplifier by `analog_attenuator_db`. It comes **on top of** what is there now. Go by the dB scale
   or a measurement; "half way" is no dB value.
3. Set the digital trim to `digital_trim_db`. It **replaces** the old trim. Keep the limiter behind it. For the PA example in CamillaDSP:

   ```yaml
   filters:
     gain_staging_trim:
       type: Gain
       parameters:
         gain: -1.0        # never above 0
         scale: dB
     safety_limiter:
       type: Limiter
       parameters:
         clip_limit: -1.0  # from -12.0 to -0.1
         soft_clip: false
   pipeline:
     - type: Filter
       channels: [0, 1]    # the outputs that play these speakers
       names: [gain_staging_trim, safety_limiter]
   ```

   This is a fragment. Merge it into your configuration, and keep every crossover and protective high-pass filter.
4. Switch on at low volume, listen for hiss at the seat, then turn up slowly.
5. Enter the new values and [run the engine again](#your-own-system).

Without `target_spl_db` the recommendation aims at the **loudest clean level**, which can be louder than now. State a target if you do not want that,
and see the [hearing safety advisor](hearing-safety-advisor.md) for how long you can listen at it.

## Your own system

This is the PA example after both steps. The pad is entered as a passive preamp stage:

```sh
python3 -m garage_audio.gain_staging_engine --input - <<'JSON'; echo "exit $?"
{
  "digital_trim_db": -1.0, "limiter_ceiling_dbfs": -1.0,
  "dac_max_vrms": 4.0, "dac_dynamic_range_db": 108.0, "output_topology": "balanced_trs_xlr",
  "preamp_enabled": true, "preamp_gain_db": -28.0,
  "amp_gain_db": 36.0, "amp_rated_watts": 400.0, "load_impedance_ohm": 8.0, "amp_snr_db": 104.0,
  "speaker_sensitivity_db_1w1m": 98.0, "speaker_max_continuous_watts": 300.0,
  "listening_distance_m": 2.0, "target_spl_db": 105.0
}
JSON
```

```text
PASS  custom
  Digital peak     -1.0 dBFS        quantization floor -146.3 dBFS
  DAC output       3.57 Vrms        +13.3 dBu, noise -93.7 dBu
  Preamp output    0.142 Vrms       -28.0 dB, noise 0.634 uV
  Amp input        0.142 Vrms       clips at 0.897 Vrms, margin +16.0 dB
  Amp output       8.95 Vrms        clips at 56.6 Vrms, headroom +16.0 dB
  Amp noise        359 uV           mostly amp_self
  Speaker          10 W             thermal margin +14.8 dB
  Clean maximum    119.8 dB SPL     at 0 dBFS now 105.0 dB SPL
  Hiss at the ear  17.1 dB SPL      INAUDIBLE, system SNR 102.7 dB
  Tightest stage   dac              +1.0 dB
  Recommendation: Set the digital trim to -1.0 dB and add no attenuation: 105.0 dB SPL peak with 17.1 dB SPL hiss (0.0 dB less).
exit 0
```

If the chain already has a preamp, lower `amp_gain_db` by the pad instead, and raise `amp_input_sensitivity_vrms`, if given, by the same ratio.

| Field | Value |
|---|---|
| `limiter_ceiling_dbfs` | **Required.** Ceiling of the digital limiter |
| `dac_max_vrms`, `dac_dynamic_range_db` | **Required.** Output at 0 dBFS, and dynamic range |
| `output_topology` | **Required.** `balanced_trs_xlr` or `unbalanced_rca`. A label only: enter the voltage that your cable really delivers |
| `amp_gain_db`, `amp_rated_watts`, `load_impedance_ohm` | **Required.** The rated power has to be the one at this load |
| `speaker_max_continuous_watts`, `listening_distance_m` | **Required** |
| `speaker_sensitivity_db_1w1m` or `speaker_sensitivity_db_283v1m` | **Exactly one.** Take the one your data sheet states |
| `source_peak_dbfs`, `digital_trim_db`, `eq_max_cut_db`, `room_gain_db` | Default 0 |
| `bit_depth`, `num_speakers` | 16, 24 (default) or 32; default 2 speakers, each with its own amplifier channel |
| `amp_snr_db`, `amp_output_noise_uv` | Noise of the amplifier. Without either, an SNR of 105 dB is assumed |
| `amp_input_sensitivity_vrms` | Input voltage from which the amplifier clips. Can only lower the limit that follows from power and gain |
| `preamp_enabled` | `true` for a preamp or pad. Required for the four fields below |
| `preamp_gain_db`, `preamp_max_input_vrms`, `preamp_max_output_vrms`, `preamp_ein_dbu` | Gain (negative for a pad), limits and input noise of that stage |
| `sweep_level_dbfs`, `identify_level_dbfs`, `play_cap_minutes` | Checked against the safety limits if given |
| `target_spl_db` | Wanted peak level at the seat |

Unknown fields, numbers in quotes, NaN and values out of range are refused with exit status 2.

## Safety rules

Each of these is a FAIL, also if the rest of the chain is fine. The physics are still calculated.

| Rule | Limit | Code |
|---|---|---|
| Digital trim and EQ only cut | `<= 0.0 dB` | `POSITIVE_DIGITAL_GAIN_FORBIDDEN` |
| A limiter ceiling is required | -12.0 to -0.1 dBFS | `UNSAFE_LIMITER_CEILING`; exit status 2 if it is missing |
| Measurement sweep | `<= -12.0 dBFS` | `UNSAFE_MEASUREMENT_LEVEL` |
| Speaker identification | `<= -20.0 dBFS` | `UNSAFE_MEASUREMENT_LEVEL` |
| Play cap | `<= 240 minutes` | `PLAY_CAP_EXCEEDED` |

The recommendation keeps to them too: neither its trim nor its attenuator is ever above 0 dB, and its limiter is always within the range.

| Finding | Severity | Meaning |
|---|---|---|
| `DAC_CLIP_FAIL` | FAIL | The level behind the limiter is above 0 dBFS. That takes both a boost and an unsafe limiter |
| `PREAMP_INPUT_CLIP_FAIL`, `PREAMP_OUTPUT_CLIP_FAIL` | FAIL | The preamp is driven above a stated limit |
| `AMP_INPUT_CLIP_FAIL` | FAIL | The amplifier input gets more than it takes |
| `EXCESSIVE_HISS_FAIL` | FAIL | Hiss above 32 dB SPL at the seat |
| `AUDIBLE_HISS_WARN` | WARN | Hiss above 25 and up to 32 dB SPL. From 18 to 25 is `FAINT`, below that `INAUDIBLE` |
| `AMP_CLIP_WARN` | WARN | The output would have to deliver more than the rated power |
| `SPEAKER_THERMAL_WARN` | WARN | The amplifier can put more than the continuous rating into the speaker, and the signal does |
| `EXCESSIVE_DIGITAL_ATTENUATION_WARN` | WARN | Trim below -24 dB in front of 26 dB or more amplifier gain |

## Physics

| Value | Calculation |
|---|---|
| Peak level | `min(source_peak_dbfs + digital_trim_db, limiter_ceiling_dbfs)`. EQ cuts are not counted, since they lower only their own band |
| Quantization floor | `-(6.0206 * bits + 1.7609)` dBFS |
| Noise | Uncorrelated sources add as the root of the sum of squares (RSS). The gain of a stage applies to all noise at its input |
| Amplifier noise | From the SNR relative to rated power, or from the stated uV. **If both are given, the larger one counts**; they are not added |
| Sensitivity | `S(1 W) = S(2.83 V) - 10 * log10(8 / Z)`: 3.01 dB lower at 4 ohm, 1.25 dB lower at 6 ohm, the same at 8 ohm, 3.01 dB higher at 16 ohm |
| SPL at the seat | `S(1 W) + 10 * log10(V^2 / Z) - 20 * log10(distance) + 10 * log10(speakers) + room gain` |

The trim is the smallest cut that keeps the source below the limiter and the preamp from clipping. The rest of the cut goes to the input of the
amplifier, where it lowers signal and noise together.

**Limits of the model.** Peaks count as continuous sine levels. Noise is unweighted, and the speaker counts as flat. The recommendation holds for
programme that peaks at `source_peak_dbfs`: leave it at 0 unless you are sure. Ground-loop hum, cable loss, thermal compression, hearing exposure and
cone excursion are not judged. A PASS does not replace a careful first start.

## Command line

| Option | What it does |
|---|---|
| `--preset NAME` | Evaluates one preset |
| `--all` | Evaluates every preset, with a summary at the end. Exits with 1, because some presets fail on purpose |
| `--list-presets` | Lists the presets |
| `--input PATH` | Evaluates a JSON object of at most 1 MiB; `-` is standard input |
| `--json` | Prints JSON; can be added to each of the others |

Give exactly one of the first four.

| Exit status | Meaning |
|---|---|
| 0 | PASS or WARN |
| 1 | FAIL |
| 2 | Invalid input or wrong arguments |

**WARN also exits with 0**, so a script that has to stop at warnings must read `status` in the JSON. A reader that leaves early, as in `| head`, does not
change the exit status of the engine.

From Python, `evaluate_preset(name)` and `evaluate_chain(fields)` return the same report; `to_dict()` gives the JSON.

## Related pages

- The [gain staging planner](gain-staging.md) assigns DAC channels and audits a plan. This page adds the noise and the acoustics.
- The [noise floor advisor](noise-floor-advisor.md) covers the noise of the room, which decides whether you hear the hiss at all.
- The [limiter advisor](limiter-advisor.md) calculates the ceiling that protects a driver, and [amplifier matching](amp-matching.md) the power you need.
- For hum instead of hiss, see the [power and grounding advisor](power-grounding-advisor.md) and the [cabling advisor](cabling-advisor.md).
