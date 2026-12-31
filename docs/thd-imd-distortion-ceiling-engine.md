# Distortion ceiling engine

How loud does a speaker play before it stops sounding clean? This engine calculates the harmonic distortion (H2, H3, THD, SINAD) and the
intermodulation distortion (IMD) of one driver at the SPL you want, the SPL at which it reaches 1, 3 and 10 % THD, and the high-pass, cut and
limiter that keep it below that point. The code is in `garage_audio/thd_imd_distortion_ceiling_engine.py` (standard library only).

It is read-only: it opens no file or device, does not use the network, plays nothing and applies nothing. Every report is marked
`"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** The distortion of real drivers of the same size can differ several times
over. Use the engine to compare settings, and read the [limits of the model](#limits-of-the-model).

## Why speakers sound harsh before they blow

Damage needs heat or a hard mechanical stop. Harshness starts long before either:

- The motor is only linear near the rest position. As the cone moves out, the coil leaves the magnetic gap and the suspension stiffens. The
  output is no longer a copy of the input, and harmonics appear. Xmax is usually defined as the excursion at which that is about 10 %.
- Bass and voices share one cone. While it is far out for a bass note, it also plays the voice with less force, so the voice gets louder and
  quieter in the rhythm of the bass. This is **amplitude intermodulation**. Its tones are not in harmony with the music, so they sound rough.
- The same cone moves towards you and away from you while it plays the voice. That shifts its pitch up and down: **Doppler distortion**.

So harshness is an early warning. Turning up a harsh speaker adds distortion faster than level: H2 rises with the pressure and H3 with its square.

## Why a high-pass on small mains cuts midrange IMD

At the same SPL a cone has to move four times as far for every octave down. A 5.25 inch woofer that hardly moves at 200 Hz is close to Xmax at
50 Hz, and everything else that it plays is modulated by that. A high-pass at 80 to 100 Hz with a subwoofer below it takes that movement away.
The voice at 1 kHz passes the filter unchanged and still gets cleaner.

In the two examples below, the same bookshelf speaker plays 80 dB at 2 m, first alone and then with a high-pass at 80 Hz.

## Examples

Run every command from the root of the checkout. The outputs are complete and unchanged.

### A 5.25 inch bookshelf that plays the bass itself: WARN

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --preset compact_5in_fullrange_imd_warning; echo "exit $?"
```

```text
Distortion ceiling: WARN (compact_5in_fullrange_imd_warning)
  Driver             midwoofer, Sd 90 cm2, Xmax 4 mm, high-pass none
  Target             80 dB at 2 m, 3 % THD, lowest tone 50 Hz
  Excursion          3.33 mm at 50 Hz, X/Xmax 0.83
  Harmonics          H2 5.26 %, H3 5.62 %, THD 7.69 % at 50 Hz, SINAD 22.3 dB
  IMD                28.43 % at 1000 Hz (amplitude 28.10 %, Doppler 4.32 %)
  Clean from         73 Hz at the target SPL
  Ceilings           65.4 dB (1 %), 74.0 dB (3 %), 81.4 dB (10 %)
  Headroom           -6.0 dB to 3 % THD, amplifier up to 97.0 dB
  High-pass relief   none -> 80 Hz: X/Xmax 0.83 -> 0.23, IMD 28.43 -> 4.96 %
                     Doppler 4.32 -> 1.19 %, clean SPL +10.7 dB
  Safe settings      high-pass 80 Hz, shelf 0 dB, trim -12.3 dB, limiter -12.0 dBFS
  DSP linter         0 violations, 0 warnings
  Tone Hz   X/Xmax    THD %  ceiling dB
  20         5.210   219.50        58.4
  31.5       2.100    37.62        66.2
  40         1.303    15.84        70.3
  50         0.834     7.69        74.0
  63         0.525     4.09        77.9
  80         0.326     2.39        81.7
  100        0.208     1.56        85.1
  125        0.133     1.07        88.1
  250        0.033     0.46        94.3
  500        0.008     0.31        95.8
  1000       0.002     0.27        96.1
  2000       0.001     0.26        96.2
  4000       0.000     0.26        96.2
  8000       0.000     0.26        96.2
  16000      0.000     0.26        96.2
  20000      0.000     0.26        96.2
Checks:
  [WARN] THD_ABOVE_TARGET: 80 dB at 2 m gives 7.69 % THD at 50 Hz, the target is 3 %.
  [WARN] EXCURSION_HIGH: The cone moves 3.33 mm at 50 Hz, 83 % of its Xmax of 4 mm.
  [WARN] IMD_HIGH: The bass modulates a tone at 1000 Hz by 28.43 %, of which 4.32 % is Doppler.
  [PASS] AMPLIFIER_OK: The amplifier can do 97.0 dB.
  [PASS] LIMITS_OK: The limiter, the EQ and the high-passes are within the safe bounds.
Recommendations:
  - Set the high-pass to 80 Hz and leave what is below it to a subwoofer.
  - As it is, stay at or below 74.0 dB for 3 % THD.
Assumptions:
  - The harmonics follow a simple polynomial with typical factors. A real driver can be several times better or worse; only a measurement shows it.
  - Every tone is at the target SPL, also the lowest one. Music with less bass is cleaner than calculated here.
  - One speaker in half space without a room. A second speaker and the room gain add SPL without more excursion.
  - A ported box is calculated like a closed one. Near its tuning the cone moves less, below it far more, which is why the subsonic high-pass is mandatory.
  - Above Xmax the figures only say that it is too much. They are no forecast.
CamillaDSP snippet with the safe settings (cut-only, not applied):
  filters:
    distortion_trim:
      type: Gain
      parameters:
        gain: -12.3
        scale: dB
    excursion_highpass:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 80.0
        order: 4
    distortion_limiter:
      type: Limiter
      parameters:
        clip_limit: -12.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]  # midwoofer
      names: [distortion_trim, excursion_highpass, distortion_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker sounds harsh, turn it down. Check any snippet before you load it.
exit 0
```

`High-pass relief` compares the same SPL without and with the recommended high-pass. `Clean from` is the frequency from which every tone up to
20 kHz is within the THD target. In the table, `ceiling dB` is the clean SPL for a tone at that frequency, at most what the amplifier can do.

### The same speaker with a subwoofer: PASS

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --preset compact_5in_with_80hz_sub_hpf; echo "exit $?"
```

```text
Distortion ceiling: PASS (compact_5in_with_80hz_sub_hpf)
  Driver             midwoofer, Sd 90 cm2, Xmax 4 mm, high-pass 80 Hz
  Target             80 dB at 2 m, 3 % THD, lowest tone 50 Hz
  Excursion          0.92 mm at 80 Hz, X/Xmax 0.23
  Harmonics          H2 1.57 %, H3 0.46 %, THD 1.63 % at 82 Hz, SINAD 35.8 dB
  IMD                4.96 % at 1000 Hz (amplitude 4.82 %, Doppler 1.19 %)
  Clean from         50 Hz at the target SPL
  Ceilings           76.0 dB (1 %), 84.7 dB (3 %), 92.3 dB (10 %)
  Headroom           +4.7 dB to 3 % THD, amplifier up to 97.0 dB
  High-pass relief   none -> 80 Hz: X/Xmax 0.83 -> 0.23, IMD 28.43 -> 4.96 %
                     Doppler 4.32 -> 1.19 %, clean SPL +10.7 dB
  Safe settings      high-pass 80 Hz, shelf 0 dB, trim -12.3 dB, limiter -12.0 dBFS
  DSP linter         0 violations, 0 warnings
  Tone Hz   X/Xmax    THD %  ceiling dB
  20         0.020     0.12        97.0
  31.5       0.050     0.31        97.0
  40         0.081     0.51        94.4
  50         0.126     0.80        90.5
  63         0.188     1.26        86.8
  80         0.230     1.63        84.7
  100        0.193     1.43        85.7
  125        0.132     1.06        88.3
  250        0.033     0.46        94.3
  500        0.008     0.31        95.8
  1000       0.002     0.27        96.1
  2000       0.001     0.26        96.2
  4000       0.000     0.26        96.2
  8000       0.000     0.26        96.2
  16000      0.000     0.26        96.2
  20000      0.000     0.26        96.2
Checks:
  [PASS] THD_OK: 80 dB at 2 m gives 1.63 % THD at 82 Hz, the target is 3 %.
  [PASS] EXCURSION_OK: The cone moves 0.92 mm at 80 Hz, 23 % of its Xmax of 4 mm.
  [PASS] IMD_OK: The bass modulates a tone at 1000 Hz by 4.96 %, of which 1.19 % is Doppler.
  [PASS] AMPLIFIER_OK: The amplifier can do 97.0 dB.
  [PASS] LIMITS_OK: The limiter, the EQ and the high-passes are within the safe bounds.
Assumptions:
  - The harmonics follow a simple polynomial with typical factors. A real driver can be several times better or worse; only a measurement shows it.
  - Every tone is at the target SPL, also the lowest one. Music with less bass is cleaner than calculated here.
  - One speaker in half space without a room. A second speaker and the room gain add SPL without more excursion.
  - A ported box is calculated like a closed one. Near its tuning the cone moves less, below it far more, which is why the subsonic high-pass is mandatory.
  - Above Xmax the figures only say that it is too much. They are no forecast.
CamillaDSP snippet with the safe settings (cut-only, not applied):
  filters:
    distortion_trim:
      type: Gain
      parameters:
        gain: -12.3
        scale: dB
    excursion_highpass:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 80.0
        order: 4
    distortion_limiter:
      type: Limiter
      parameters:
        clip_limit: -12.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]  # midwoofer
      names: [distortion_trim, excursion_highpass, distortion_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker sounds harsh, turn it down. Check any snippet before you load it.
exit 0
```

### Too loud: FAIL

A status of `FAIL` gives exit status 1. The high-pass goes up as far as is usual, and a low shelf cuts on top:

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --preset compact_5in_with_80hz_sub_hpf --target-spl-db 95; echo "exit $?"
```

```text
Distortion ceiling: FAIL (compact_5in_with_80hz_sub_hpf)
  Driver             midwoofer, Sd 90 cm2, Xmax 4 mm, high-pass 80 Hz
  Target             95 dB at 2 m, 3 % THD, lowest tone 50 Hz
  Excursion          5.18 mm at 80 Hz, X/Xmax 1.29
  Harmonics          H2 8.80 %, H3 14.40 %, THD 16.88 % at 82 Hz, SINAD 15.6 dB
  IMD                66.15 % at 1000 Hz (amplitude 65.81 %, Doppler 6.71 %)
  Clean from         307 Hz at the target SPL
  Ceilings           76.0 dB (1 %), 84.7 dB (3 %), 92.3 dB (10 %)
  Headroom           -10.3 dB to 3 % THD, amplifier up to 97.0 dB
  High-pass relief   none -> 150 Hz: X/Xmax 4.69 -> 0.37, IMD 758.98 -> 12.70 %
                     Doppler 24.29 -> 1.91 %, clean SPL +18.9 dB
  Safe settings      high-pass 150 Hz, shelf -3 dB, trim 0 dB, limiter -4.0 dBFS
  DSP linter         0 violations, 0 warnings
  Tone Hz   X/Xmax    THD %  ceiling dB
  20         0.114     0.70        97.0
  31.5       0.284     1.85        97.0
  40         0.457     3.29        94.4
  50         0.707     6.02        90.5
  63         1.060    11.51        86.8
  80         1.295    16.84        84.7
  100        1.085    13.53        85.7
  125        0.740     8.54        88.3
  250        0.188     3.36        94.3
  500        0.047     2.57        95.8
  1000       0.012     2.42        96.1
  2000       0.003     2.39        96.2
  4000       0.001     2.38        96.2
  8000       0.000     2.38        96.2
  16000      0.000     2.38        96.2
  20000      0.000     2.38        96.2
Checks:
  [FAIL] THD_SEVERE: 95 dB at 2 m gives 16.88 % THD at 82 Hz, the target is 3 %.
  [FAIL] EXCURSION_OVER_XMAX: The cone moves 5.18 mm at 80 Hz, 129 % of its Xmax of 4 mm.
  [WARN] IMD_HIGH: The bass modulates a tone at 1000 Hz by 66.15 %, of which 6.71 % is Doppler.
  [PASS] AMPLIFIER_OK: The amplifier can do 97.0 dB.
  [PASS] LIMITS_OK: The limiter, the EQ and the high-passes are within the safe bounds.
Recommendations:
  - Set the high-pass to 150 Hz and leave what is below it to a subwoofer.
  - Also with these settings 95 dB is not clean: play at most 92.9 dB, sit closer or use a larger driver.
  - As it is, stay at or below 84.6 dB for 3 % THD.
Assumptions:
  - The harmonics follow a simple polynomial with typical factors. A real driver can be several times better or worse; only a measurement shows it.
  - Every tone is at the target SPL, also the lowest one. Music with less bass is cleaner than calculated here.
  - One speaker in half space without a room. A second speaker and the room gain add SPL without more excursion.
  - A ported box is calculated like a closed one. Near its tuning the cone moves less, below it far more, which is why the subsonic high-pass is mandatory.
  - Above Xmax the figures only say that it is too much. They are no forecast.
CamillaDSP snippet with the safe settings (cut-only, not applied):
  filters:
    excursion_highpass:
      type: BiquadCombo
      parameters:
        type: ButterworthHighpass
        freq: 150.0
        order: 4
    bass_relief_shelf:
      type: Biquad
      parameters:
        type: Lowshelf
        freq: 300.0
        gain: -3.0
        q: 0.7071
    distortion_limiter:
      type: Limiter
      parameters:
        clip_limit: -4.0
        soft_clip: false
  pipeline:
    - type: Filter
      channels: [0, 1]  # midwoofer
      names: [excursion_highpass, bass_relief_shelf, distortion_limiter]
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. If a speaker sounds harsh, turn it down. Check any snippet before you load it.
exit 1
```

### Unsafe settings: refused

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --preset unsafe_tweeter_hpf_500hz; echo "exit $?"
```

```text
error: tweeter_hpf_hz: must be a finite number from 800 to 10000 Hz
exit 2
```

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --preset unsafe_limiter --json; echo "exit $?"
```

```text
{
  "code": "unsafe_config",
  "message": "limiter_dbfs: must be a finite number from -12 to -0.1 dBFS"
}
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
exit 2
```

With `--json` the refusal is also on stdout as `{"code", "message"}`; the `error:` line goes to stderr.

### Presets

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --list-presets; echo "exit $?"
```

```text
Presets:
  compact_5in_fullrange_imd_warning  5.25 inch bookshelf that plays the bass itself, 80 dB at 2 m
  compact_5in_with_80hz_sub_hpf      the same bookshelf with a subwoofer and a high-pass at 80 Hz
  pro_12in_pa_high_spl               ported 12 inch PA woofer above a subwoofer, 100 dB at 3 m
  biamp_horn_tweeter_clean_ceiling   bi-amped 1 inch compression driver on a horn, crossed at 1600 Hz
  unsafe_tweeter_hpf_500hz           REFUSED: the same horn crossed at 500 Hz
  unsafe_limiter                     REFUSED: the bookshelf with its limiter at 0 dBFS
exit 0
```

`--all` audits all of them and lists the unsafe ones as refused, without counting that as an error. Other options replace the values of a preset.

### Your own speaker

The first seven options are required without a preset. `--help` explains all of them.

```sh
python3 -m garage_audio.thd_imd_distortion_ceiling_engine --driver-class midwoofer --sd-cm2 135 --xmax-mm 5 \
  --sensitivity-db-1w1m 87 --amp-power-w 80 --knee-spl-db-1m 98 --target-spl-db 84 --hpf-hz 100 --json
```

`Sd`, `Xmax` and the sensitivity are in the data sheet. `--knee-spl-db-1m` is the SPL at 1 m at which the driver has 1 % THD in the midrange, where
the cone hardly moves; take it from a published distortion measurement. About 95 dB for a small woofer and 110 dB for a PA driver are rough
starting points.

## Which ceiling to use

| Ceiling | For |
|---|---|
| 1 % THD | Critical listening |
| 3 % THD, the default of `--target-thd-pct` | A loud garage that still sounds clean |
| 10 % THD | The limit for bass and subwoofers, where the ear is less sensitive; about Xmax |

| Result | WARN | FAIL |
|---|---|---|
| THD at the target SPL | above `--target-thd-pct` | above 10 % |
| Excursion | above 70 % of Xmax | above Xmax |
| IMD | above 10 %, a practical choice of this engine | never |
| Amplifier | too small for the target SPL | never |

Exit status: 0 for `PASS` and `WARN`, 1 for `FAIL`, 2 for invalid or unsafe values and wrong arguments.

## The formulas

| Quantity | Formula |
|---|---|
| SPL at 1 m | `L + 20 log10(distance)` |
| Peak excursion x | `sqrt(2) * p * 1 m * abs(H(f)) / (2 pi * 1.2 * f^2 * Sd)`, less the gain of a horn |
| H2, H3 in % | `6 u + 0.8 g` and `8 u^2 + 0.6 g^2`, with `u = x / Xmax` and `g` the pressure relative to the knee |
| THD | `sqrt(H2^2 + H3^2)`: 10 % at Xmax from the excursion alone, 1 % at the knee from the motor alone |
| SINAD | `10 log10((1 + d^2) / d^2)`, with d from the THD and a noise of 0.01 % |
| Amplitude IMD | `sqrt((2 sqrt(2) H2)^2 + (3 sqrt(2) H3)^2)`, from the same polynomial |
| Doppler IMD in % | `100 * sqrt(2) * pi * probe * x / 343` |
| IMD | `sqrt(amplitude^2 + Doppler^2)` |

The ceilings are solved by bisection for the worst tone from `--bass-hz` to 20 kHz. THD rises strictly with the SPL, so the 1 % ceiling is never
above the 3 % one, nor that above the 10 % one.

## Safety bounds

Anything outside these is refused with exit status 2, also if it comes from a preset:

- The limiter is from -12.0 to -0.1 dBFS and the last filter on every output.
- EQ only cuts: no gain above 0.0 dB, and a shelf Q of at most 0.7071, because a higher one boosts next to its corner.
- A tweeter, or a bi-amped speaker, has a tweeter high-pass of at least 800 Hz.
- A ported box (`--port-tuning-hz`) has a subsonic high-pass of at least 18 Hz and 0.7 times the tuning.
- NaN, infinities, texts, booleans and values out of range are no numbers.

Every snippet is checked with the [DSP linter](dsp-linter.md) and is only printed with 0 violations and 0 warnings. The settings are chosen so that
a sine at 0 dBFS stays below the THD target. If the limiter would have to be below -12 dBFS for that, a trim lowers the signal by the whole amount.
**The trim then has to stay**: the limiter alone would let the speaker get louder than its ceiling. Turning down the gain of the amplifier is the better
way, because the trim costs resolution.

The snippet has no `devices` section and is not a complete configuration. Check the channel numbers before you use it: 0 and 1 for a stereo pair,
or 0 for the woofer and 1 for the tweeter of a bi-amped speaker.

## Limits of the model

- Every tone is at the target SPL, also the lowest one. Music with less bass is cleaner.
- It is one speaker in half space. A second speaker and the room add level without more excursion.
- A ported box is calculated like a closed one. The [port velocity advisor](port-velocity-advisor.md) covers the port itself.
- Heat is not included; see the [thermal compression advisor](thermal-compression-advisor.md). The
  [driver excursion advisor](driver-excursion-advisor.md) covers the mechanical limits.
- Above Xmax the figures only say that it is too much.
