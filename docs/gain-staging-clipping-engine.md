# Gain staging and clipping engine

Every box between the music file and your ears has a level at which it is happy. If the DAC is too hot for the amplifier, the amplifier clips
while the player still shows a harmless level. If the amplifier has too much gain, you hear hiss. This engine follows one signal through the
whole chain and says where it clips, how many watts reach the speaker, how loud the hiss is, and which CamillaDSP settings are safe. The code is
in `garage_audio/gain_staging_clipping_engine.py` (standard library only).

```text
source dBFS -> CamillaDSP trim, EQ, limiter -> DAC Vrms -> amplifier attenuator, gain -> speaker W -> dB SPL at your seat
```

It plays nothing, opens no device and applies nothing. It writes a file only with `--write-config`, and never replaces one. **It is a calculation
from the data-sheet values you type in, not a measurement.**

Related pages: the [gain staging planner](gain-staging.md) assigns channels and audits a plan, the [limiter advisor](limiter-advisor.md) looks at
attack, release and excursion, and the [thermal compression advisor](thermal-compression-advisor.md) at how hot a voice coil gets.

## Quick start

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset hot_consumer_dac_class_d
Gain chain: WARN (hot_consumer_dac_class_d)
  DAC at 0 dBFS      2.100 Vrms (+8.66 dBu), SNR 108 dB
  Amplifier          100 W into 8 ohm (28.28 Vrms), gain 30.97 dB, attenuator 0.0 dB
  Amp clips from     -8.38 dBFS (input overloaded by 8.38 dB at 0 dBFS)
Speaker:
  Trim and limiter   -8.9 dB, -8.9 dBFS (0.52 dB below clipping)
  DAC at the limiter 0.754 Vrms (-0.24 dBu)
  Peak power         177.5 W of 250 W, 101.5 dB SPL at 2.5 m
  Continuous power   28.1 W of 80 W at 8 dB crest, thermal margin 4.54 dB
     3 dB sine sweep         89.0 W, margin -0.46 dB
     8 dB compressed pop     28.1 W, margin 4.54 dB
    14 dB dynamic music       7.1 W, margin 10.54 dB
  Without the DSP    up to 200.0 W peak, 200.0 W continuous
  Hiss               3.3 dB SPL at 2.5 m (inaudible), mostly from the AMP
Recommended:
  Speaker            trim -8.9 dB, limiter -8.9 dBFS
  Amp attenuator     -8.9 dB (gain 22.07 dB): no clipping at 0 dBFS even without the DSP
Checks:
  [WARN] SWEEP_OVERHEATS: The settings are for 8 dB crest. A full-scale sine sweep would put 89.0 W into the speaker, rated 80 W.
  [WARN] DSP_IS_THE_ONLY_GUARD: Without CamillaDSP, 0 dBFS drives the amplifier 8.38 dB into clipping: set the amplifier attenuator to -8.9 dB or lower.
  [PASS] NO_CLIPPING: At the limiter ceiling the amplifier does not clip, and every speaker is within its peak and thermal rating.
  DSP linter: pass, 0 violations, 0 warnings
Not applied: this is a calculation from stated values, not a measurement. Check the levels with a meter and start quietly.
```

Read it from the top. The DAC gives 2.1 Vrms, but the amplifier is at full power with 0.8 Vrms: everything above -8.38 dBFS clips. The limiter goes
to -8.9 dBFS, at least 0.5 dB lower, and the trim to the same level so that the limiter has little to do. A status of `WARN` is
safe as configured, but there is something to know.

## Garage gain staging, step by step

1. **Look up four numbers**: the output of the DAC at 0 dBFS, the input sensitivity and rated power of the amplifier, and the continuous and peak
   rating of the speaker. For a level in dBu: `Vrms = 0.7746 * 10^(dBu / 20)`, so +4 dBu is 1.23 Vrms and +24 dBu is 12.3 Vrms.
2. **Run the engine** with them and look at `Amp clips from`.
3. **Turn the amplifier down** to `Amp attenuator`. This is the better fix: at that setting the amplifier cannot clip even if CamillaDSP is
   bypassed, and the hiss of the DAC goes down too. Many attenuators have no exact scale; measure with a quiet test tone and a multimeter.
4. **Run it again** with `--amp-attenuator-db`. The trim and the limiter can now be higher.
5. **Load the configuration** only after you have replaced the device placeholders and checked it. Start quietly.

If the amplifier has no attenuator, the trim and the limiter do the work alone. They are then the only guard, and the report says so.

After step 3 the example above looks like this:

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset hot_consumer_dac_class_d --amp-attenuator-db -8.9
Gain chain: WARN (hot_consumer_dac_class_d)
  DAC at 0 dBFS      2.100 Vrms (+8.66 dBu), SNR 108 dB
  Amplifier          100 W into 8 ohm (28.28 Vrms), gain 30.97 dB, attenuator -8.9 dB
  Amp clips from     0.52 dBFS (never reached: the input has that much margin at 0 dBFS)
Speaker:
  Trim and limiter   -0.1 dB, -0.1 dBFS (0.62 dB below clipping)
  DAC at the limiter 2.076 Vrms (+8.56 dBu)
  Peak power         173.5 W of 250 W, 101.4 dB SPL at 2.5 m
  Continuous power   27.5 W of 80 W at 8 dB crest, thermal margin 4.64 dB
     3 dB sine sweep         87.0 W, margin -0.36 dB
     8 dB compressed pop     27.5 W, margin 4.64 dB
    14 dB dynamic music       6.9 W, margin 10.64 dB
  Without the DSP    up to 177.5 W peak, 28.1 W continuous
  Hiss               1.4 dB SPL at 2.5 m (inaudible), mostly from the AMP
Recommended:
  Speaker            trim -0.1 dB, limiter -0.1 dBFS
  Amp attenuator     -8.9 dB (gain 22.07 dB): no clipping at 0 dBFS even without the DSP
Checks:
  [WARN] SWEEP_OVERHEATS: The settings are for 8 dB crest. A full-scale sine sweep would put 87.0 W into the speaker, rated 80 W.
  [PASS] NO_CLIPPING: At the limiter ceiling the amplifier does not clip, and every speaker is within its peak and thermal rating.
  DSP linter: pass, 0 violations, 0 warnings
Not applied: this is a calculation from stated values, not a measurement. Check the levels with a meter and start quietly.
```

## How it calculates

| Value | Formula |
|---|---|
| dBu | `20 * log10(Vrms / 0.7746)` |
| DAC output at a level | `Vmax * 10^(dBFS / 20)` |
| Amplifier clipping voltage | `sqrt(rated W * load ohm)` |
| Amplifier gain, if not stated | `20 * log10(clipping voltage / sensitivity)` |
| Clipping onset in dBFS, the same as the input overload margin | `20 * log10(sensitivity / Vmax) - attenuator dB` |
| Peak power | `2 * V^2 / speaker ohm`, `V` is the RMS voltage of a sine with the same peaks |
| Continuous power | `peak power * 10^(-crest factor / 10)` |
| Thermal margin | `10 * log10(thermal rating / continuous power)` |
| Hiss | `sensitivity + 10 * log10(noise V^2 / ohm) - 20 * log10(distance)` |

0 dBFS is a full-scale sine. An onset above 0 dBFS cannot be reached. If you state both the sensitivity and the gain and they do not agree, the
worse one counts.

The two settings have different jobs:

- The **limiter ceiling** guarantees the peak: it is 0.5 dB below the clipping onset and the peak rating, rounded down to 0.1 dB.
- The **trim** sets the average, which is the heat. It is never above the ceiling, and lower if the thermal rating needs that.

### Crest factor

The crest factor is the distance from the peaks to the average. With the same peaks, a sine sweep heats a speaker 12 times as much as dynamic
music does:

| Signal | Crest factor | Share of the peak power |
|---|---|---|
| Sine sweep | 3 dB | 50 % |
| Compressed pop | 8 dB | 16 % |
| Dynamic music | 14 dB | 4 % |

The report shows all three. The settings are for the one in `--crest-factor-db` (default 8). Use 3 before you run a measurement sweep; for
small speakers the trim is then far below the limiter, as in the preset `sine_sweep_small_speaker`.

## Amplifier clipping and dead tweeters

The usual story is that a small amplifier kills tweeters because clipping makes treble. That is only half of it:

- Clipping does add harmonics, and in a passive speaker they go to the tweeter.
- The larger part is compression. Whoever turns up a clipping amplifier does not get higher peaks, but the quiet parts keep getting louder. The
  crest factor falls from 14 dB towards 3 dB or less, and the average power in **every** driver rises. A tweeter that is made for a few watts
  fails first.

`Without the DSP` in the report is that upper bound: the average power can reach that of a square wave, twice the rated power.

The limiter of CamillaDSP also flattens peaks if it is driven hard. It protects the amplifier and holds the peak voltage, but it does not
keep the crest factor. That is why the trim is recommended together with it, and why a trim above the ceiling is reported as
`LIMITER_CLIPS_PEAKS`.

### Bi-amped tweeters

In an active speaker the tweeter is wired directly to its amplifier, so nothing but the DSP protects it. A compression tweeter with 106 dB over a
woofer with 94 dB also needs 12 dB less voltage. The engine cuts the louder driver, never boosts the other one, and gives the tweeter
its own limiter and a mandatory high-pass:

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset active_biamp_tweeter_mismatch
Gain chain: WARN (active_biamp_tweeter_mismatch)
  DAC at 0 dBFS      4.000 Vrms (+14.26 dBu), SNR 114 dB
  Amplifier          100 W into 8 ohm (28.28 Vrms), gain 27.45 dB, attenuator -6.0 dB
  Amp clips from     -4.46 dBFS (input overloaded by 4.46 dB at 0 dBFS)
Woofer:
  Trim and limiter   -5.0 dB, -5.0 dBFS (0.54 dB below clipping)
  DAC at the limiter 2.249 Vrms (+9.26 dBu)
  Peak power         176.5 W of 600 W, 106.9 dB SPL at 3 m
  Continuous power   7.0 W of 150 W at 14 dB crest, thermal margin 13.29 dB
     3 dB sine sweep         88.5 W, margin 2.29 dB
     8 dB compressed pop     28.0 W, margin 7.29 dB
    14 dB dynamic music       7.0 W, margin 13.29 dB
  Without the DSP    up to 200.0 W peak, 22.2 W continuous
  Hiss               1.5 dB SPL at 3 m (inaudible), mostly from the AMP
Tweeter:
  Trim and limiter   -17.0 dB, -6.0 dBFS (1.54 dB below clipping)
  DAC at the limiter 2.005 Vrms (+8.26 dBu)
  Peak power         140.2 W of 160 W, 117.9 dB SPL at 3 m
  Continuous power   0.4 W of 25 W at 14 dB crest, thermal margin 17.51 dB
     3 dB sine sweep          5.6 W, margin 6.51 dB
     8 dB compressed pop      1.8 W, margin 11.51 dB
    14 dB dynamic music       0.4 W, margin 17.51 dB
  Without the DSP    up to 200.0 W peak, 22.2 W continuous
  Hiss               13.5 dB SPL at 3 m (low), mostly from the AMP
Recommended:
  Woofer             trim -5.0 dB, limiter -5.0 dBFS
  Tweeter            trim -17.0 dB, limiter -6.0 dBFS
  Amp attenuator     -12.0 dB (gain 15.45 dB): no clipping at 0 dBFS even without the DSP
Checks:
  [WARN] DSP_IS_THE_ONLY_GUARD: Without CamillaDSP, 0 dBFS drives the amplifier 4.46 dB into clipping: set the amplifier attenuator to -12.0 dB or lower.
  [PASS] NO_CLIPPING: At the limiter ceiling the amplifier does not clip, and every speaker is within its peak and thermal rating.
  DSP linter: pass, 0 violations, 0 warnings
Not applied: this is a calculation from stated values, not a measurement. Check the levels with a meter and start quietly.
```

Outputs 0 and 1 are the woofers, 2 and 3 the tweeters. A stated `--digital-trim-db` is the trim of the driver that needs no level match; the other
one gets its cut on top. A stated `--limiter-dbfs` counts for all outputs. A capacitor in series with the tweeter is still a good idea: it also
works while the DSP boots.

## Hiss

Hiss is there without music, and **a digital trim does not lower it**: the noise is made after the trim.

1. Look at which box the report names, `mostly from the DAC` or `mostly from the AMP`.
2. Check it: turn the amplifier off and on without the DAC connected, with the inputs shorted. Hiss that stays comes from the amplifier.
3. **DAC**: turn the amplifier attenuator down by the recommended amount, and undo as much of the trim. The music stays as loud, and the hiss of
   the DAC falls by those dB.
4. **Amplifier**: an attenuator at its input does not help. A quieter amplifier, a less sensitive speaker or more distance does.
5. A hum at 50 or 60 Hz or a buzz is no hiss. See the [power and grounding advisor](power-grounding-advisor.md).

| SPL at your seat | Risk |
|---|---|
| Below 10 dB | inaudible |
| Below 20 dB | low |
| Below 30 dB | moderate |
| 30 dB and more | audible |

These are rules of thumb; a garage with a running fan hides much more. `horn_hiss_at_the_bench` is an example with 37.9 dB SPL.

## Safety bounds

| Setting | Allowed |
|---|---|
| Limiter ceiling | -12.0 to -0.1 dBFS |
| Trim, EQ and shelf gain, amplifier attenuator | 0.0 dB or less |
| Shelf Q | 0.7071 or less |
| Tweeter high-pass of a bi-amped speaker | mandatory, 800 Hz or more |
| Delays | 0.0 ms or more |

Outside these bounds, or if the stated settings would clip the amplifier or exceed the peak or thermal rating of a speaker, the engine
refuses: one line on stderr, exit status 2 and no configuration. Nothing is silently corrected.

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset unsafe_overdriven_class_d
error: limiter_dbfs: at -0.1 dBFS the amplifier is driven 8.28 dB into clipping, which starts at -8.38 dBFS; set the limiter to -8.9 dBFS or lower
```

The limiter cannot hold back everything. If it had to be below -12 dBFS, only the attenuator helps:

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset unsafe_pro_level_into_consumer_amp
error: limiter_dbfs: this chain needs a ceiling of -24.6 dBFS, below the bound of -12 dBFS; set the amplifier attenuator to -24.6 dB or lower
```

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset balanced_usb_pro_amp --limiter-dbfs 0
error: limiter_dbfs: 0 is refused, it must be from -12 to -0.1 dBFS
```

Every configuration is also checked by `garage_audio.dsp_linter` and refused with any violation or warning.

## Presets

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --list-presets
Presets:
  balanced_usb_pro_amp                balanced USB interface (4 Vrms) into a 300 W pro power amp and PA tops
  hot_consumer_dac_class_d            hot consumer DAC (2.1 Vrms) into a high-gain Class-D amp and bookshelf speakers
  active_biamp_tweeter_mismatch       active bi-amp: 106 dB compression tweeter over a 94 dB woofer
  phone_dongle_vintage_amp            USB dongle (1 Vrms) that cannot drive an old integrated amp to clipping
  sine_sweep_small_speaker            measurement sweep (3 dB crest) into small speakers: the heat sets the trim
  horn_hiss_at_the_bench              sensitive horn 1 m from the workbench on a noisy amp: hiss
  unsafe_overdriven_class_d           REFUSED: the Class-D chain with the trim at 0 dB and the limiter at -0.1 dBFS
  unsafe_pro_level_into_consumer_amp  REFUSED: 12.3 Vrms (+24 dBu) into a 0.775 Vrms input, more than the limiter can hold back
  unsafe_sweep_overheats_tweeter      REFUSED: the bi-amp chain with a sweep (3 dB crest) at a trim meant for music
  invalid_limiter_full_scale          REFUSED: limiter at 0 dBFS, above the -0.1 dBFS bound
  invalid_limiter_too_low             REFUSED: limiter at -18 dBFS, below the -12 dBFS bound
  invalid_tweeter_highpass            REFUSED: bi-amp tweeter with a high-pass at 500 Hz
```

| Preset | Exit status | Shows |
|---|---|---|
| `balanced_usb_pro_amp` | 0 | A healthy speaker, but an amplifier that needs its attenuator |
| `hot_consumer_dac_class_d` | 0 | An overload of 8.38 dB that the limiter can hold back |
| `active_biamp_tweeter_mismatch` | 0 | Level match, own limiter and high-pass of a tweeter |
| `phone_dongle_vintage_amp` | 0 | A chain that never clips |
| `sine_sweep_small_speaker` | 0 | A trim set by heat |
| `horn_hiss_at_the_bench` | 0 | Audible hiss |
| `unsafe_overdriven_class_d` | 2 | Clipping |
| `unsafe_pro_level_into_consumer_amp` | 2 | More overload than the limiter may take |
| `unsafe_sweep_overheats_tweeter` | 2 | Too much heat |
| `invalid_limiter_full_scale` | 2 | Limiter above -0.1 dBFS |
| `invalid_limiter_too_low` | 2 | Limiter below -12 dBFS |
| `invalid_tweeter_highpass` | 2 | High-pass below 800 Hz |

The presets are classes of equipment, not products. Every option replaces a value of the preset.

## Commands

| Option | What it does |
|---|---|
| `--preset NAME` | starts from a preset |
| `--list-presets` | lists them, with `--json` including their values |
| `--json` | prints the whole report as JSON |
| `--yaml` | prints only the configuration |
| `--write-config DIR` | also writes `gain-staging-<preset>.yml`, or `gain-staging-custom.yml`, into an existing directory |
| `--help` | lists every value with its unit and bounds |

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --preset balanced_usb_pro_amp --yaml
title: "Safe gain staging, cut-only"
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  speaker_trim:
    type: Gain
    parameters:
      gain: -9.7
      inverted: false
      mute: false
  speaker_limiter:
    type: Limiter
    parameters:
      clip_limit: -9.7
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [speaker_trim, speaker_limiter]
```

`hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER` have to be replaced by your own devices.

Your own equipment, without a preset:

```console
$ python3 -m garage_audio.gain_staging_clipping_engine --dac-max-vrms 2 --dac-snr-db 110 --amp-sensitivity-vrms 1.2 --amp-rated-w 80 --speaker-sensitivity-db 89 --speaker-max-rms-w 100 --speaker-max-peak-w 300 --crest-factor-db 14
Gain chain: WARN
  DAC at 0 dBFS      2.000 Vrms (+8.24 dBu), SNR 110 dB
  Amplifier          80 W into 8 ohm (25.30 Vrms), gain 26.48 dB, attenuator 0.0 dB
  Amp clips from     -4.44 dBFS (input overloaded by 4.44 dB at 0 dBFS)
Speaker:
  Trim and limiter   -5.0 dB, -5.0 dBFS (0.56 dB below clipping)
  DAC at the limiter 1.125 Vrms (+3.24 dBu)
  Peak power         140.5 W of 300 W, 102.5 dB SPL at 2.5 m
  Continuous power   5.6 W of 100 W at 14 dB crest, thermal margin 12.52 dB
     3 dB sine sweep         70.4 W, margin 1.52 dB
     8 dB compressed pop     22.3 W, margin 6.52 dB
    14 dB dynamic music       5.6 W, margin 12.52 dB
  Without the DSP    up to 160.0 W peak, 17.7 W continuous
  Hiss               1.1 dB SPL at 2.5 m (inaudible), mostly from the AMP
Recommended:
  Speaker            trim -5.0 dB, limiter -5.0 dBFS
  Amp attenuator     -5.0 dB (gain 21.48 dB): no clipping at 0 dBFS even without the DSP
Checks:
  [WARN] DSP_IS_THE_ONLY_GUARD: Without CamillaDSP, 0 dBFS drives the amplifier 4.44 dB into clipping: set the amplifier attenuator to -5.0 dB or lower.
  [PASS] NO_CLIPPING: At the limiter ceiling the amplifier does not clip, and every speaker is within its peak and thermal rating.
  DSP linter: pass, 0 violations, 0 warnings
Not applied: this is a calculation from stated values, not a measurement. Check the levels with a meter and start quietly.
```

### Exit status

| Status | Meaning |
|---|---|
| 0 | Safe, `PASS` or `WARN` |
| 2 | Refused: unsafe or invalid values, wrong arguments, or a file that cannot be written |

With `--json` a refusal also prints `{"code", "message"}` on stdout.

## From Python

```python
from garage_audio.gain_staging_clipping_engine import GainChainError, analyze

try:
    report = analyze('hot_consumer_dac_class_d', crest_factor_db=14)
    print(report['recommended']['limiter_dbfs'], report['camilladsp_yaml'])
except GainChainError as error:
    print(error.code, error.message)
```

## Limitations

- A speaker is not a resistor. Its impedance can dip well below the nominal value, and an amplifier can run out of current before it runs out of
  voltage.
- A crossover or an EQ cut takes power away from a driver. That is not credited, so the calculated power is on the high side.
- Peaks between the samples can be higher than the limiter ceiling. The margin of 0.5 dB covers only part of that.
- In some amplifiers the input stage comes before the attenuator and can overload on its own. Compare the DAC output with the maximum input level
  in the data sheet; if it is higher, use a pad at the input instead.
- Cone excursion is not calculated: a small woofer can hit its limit at low frequencies with little power.
- Data-sheet noise is often A-weighted, and several speakers add up. Real hiss can be a few dB louder.
- The volume of CamillaDSP is limited to 0 dB in the configuration. A volume control after the DAC is not known to the engine.
