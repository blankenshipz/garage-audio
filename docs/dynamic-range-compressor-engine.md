# Late-night dynamic range compressor guide

Hear the quiet brushwork and the whispered dialogue at midnight, **without** the explosion that wakes the house. This engine
judges a compressor setting for your program and your room, answers with PASS, WARN or FAIL and the reason, and writes a
CamillaDSP configuration that can only turn things down.

The code is `garage_audio/dynamic_range_compressor_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens
no audio device, plays nothing and changes no setting. It calculates from the values you type in and measures nothing.

**Three things to do tonight:**

1. [Try the presets](#quick-start). One of them is probably close to your evening.
2. [Run `analyze` on your own late-night setup](#your-own-late-night-setup). It takes five numbers.
3. [Emit a `dsp-config`](#emit-the-configuration), check it with CamillaDSP, and listen at low volume first.

Did it help, or is your case missing? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the command
you ran, or send your preset as a [pull request](https://github.com/blankenshipz/garage-audio/pulls).

## Quick start

Run these from the top folder of the repository:

```sh
python3 -m garage_audio.dynamic_range_compressor_engine presets
python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset late-night-garage-jazz
python3 -m garage_audio.dynamic_range_compressor_engine compare --preset late-night-movie-dialogue
python3 -m garage_audio.dynamic_range_compressor_engine curve --preset late-night-garage-jazz
python3 -m garage_audio.dynamic_range_compressor_engine dsp-config --preset late-night-garage-jazz
```

| Command | Question it answers |
|---|---|
| `analyze` | Is this setting good for this program in this room? |
| `curve` | Which level comes out for which level that goes in? |
| `compare` | What would other ratios do to the same program? |
| `dsp-config` | What is the CamillaDSP configuration for it? |
| `presets` | Which ready-made examples are there? |
| `thresholds` | Which limits are used? |

Every command takes `--json` for scripts. The first four also take `--preset NAME`, `--all` for every preset, or
`--input FILE`. Other options replace the values of a preset, so you can start from one and change only the ratio.

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine presets
PASS  late-night-garage-jazz            Jazz at low volume after the neighbors have gone to bed.
PASS  late-night-movie-dialogue         Movie with loud effects held down to the dialogue, with a subwoofer.
PASS  woodshop-dust-collector-podcast   Podcast over the noise of a dust collector, speech only.
PASS  gentle-workshop-rock-leveler      Rock at working level on bi-amped speakers, gently leveled.
PASS  transparent-audiophile-bypass     Ratio 1: nothing is compressed, only the limiter guards the output.
WARN  sub-heavy-fast-release-pump-warn  Bass-heavy electronic music with a release that is too short.
WARN  overcompressed-squashed-warn      Low threshold and high ratio: over 12 dB of reduction all the time.
FAIL  unsafe-positive-makeup-gain-fail  Makeup gain of +6 dB. It is refused, with exit status 2.
```

Exit status: `0`

## Your own late-night setup

You need five numbers about the program and the room:

| Option | What it is | How to get it |
|---|---|---|
| `--peak-dbfs` | Highest peak | The peak meter of your player or audio editor |
| `--average-dbfs` | Average (RMS) level | The RMS meter of the same tool |
| `--quiet-dbfs` | Level of the quiet passages that you still want to hear | The RMS meter during such a passage |
| `--noise-floor-dba` | Noise of the room | A sound level meter or phone app, everything off but the usual noise |
| `--spl-offset-dba` | dBA at your seat for a level of 0 dBFS | Meter reading minus the RMS level. 60 dBA while the program is at -25 dBFS gives 85 |

Do not play a full-scale tone to find the last one. It is calculated from a comfortable level.

A quiet garage with a volume that is low enough for the neighbors:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --threshold-dbfs -28 --ratio 2 --release-ms 300 --peak-dbfs -3 --average-dbfs -21 --quiet-dbfs -44 --spl-offset-dba 85 --noise-floor-dba 33
Compressor: WARN
  Curve        threshold -28 dBFS, ratio 2, knee 6 dB, makeup 0 dB
  Time         attack 10 ms, release 300 ms
  Peak         -3.0 -> -15.5 dBFS, reduction 12.5 dB
  Average      -21.0 -> -24.5 dBFS, reduction 3.5 dB
  Quiet        -44.0 -> -44.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 3.5 dB, as in CamillaDSP
Checks:
  [WARN] quiet_passage: The quiet passage is 8.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 3.5 dB (at most 12 dB).
  [PASS] plr: The peak to loudness ratio goes from 18.0 to 9.0 dB (at least 6 dB is wanted after compression).
  [PASS] pumping: The release is 300 ms with normal bass.
  [PASS] limiter: The peak comes out at -15.5 dBFS, and the limiter is at -1 dBFS.
Recommendations:
  - Lower the noise or raise the volume at the amplifier. Do not add makeup gain.
Assumed: soft_knee_db, attack_ms, eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, limiter_dbfs, eq_gain_db, shelf_gain_db, shelf_q, sweep_dbfs, identify_dbfs, sub_delay_ms, playback_minutes, bass_content, speaker_mode, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

This is a warning that a compressor cannot solve: the quiet passages are only 8 dB above the noise. Close the door, switch off
the fan, or turn up the amplifier a little. **Do not** reach for makeup gain; [this is why](#why-there-is-no-positive-makeup-gain).

To keep a setup, write it to a file and use `analyze --input my-setup.json`:

```json
{
  "label": "my garage after ten",
  "threshold_dbfs": -28, "ratio": 2, "release_ms": 300,
  "peak_dbfs": -3, "average_dbfs": -21, "quiet_dbfs": -44,
  "spl_offset_dba": 85, "noise_floor_dba": 31
}
```

Several setups go into one file as `{"runs": [{...}, {...}]}`, up to 64.

## Walkthroughs

The outputs in this guide are complete, and a test compares them with the real commands.

### Late night in the garage: jazz

The neighbors are asleep. The brushes should stay audible, and the drum solo should not be heard next door.

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset late-night-garage-jazz
Compressor: PASS (late-night-garage-jazz)
  Curve        threshold -28 dBFS, ratio 2.5, knee 8 dB, makeup 0 dB
  Time         attack 15 ms, release 350 ms
  Peak         -4.0 -> -18.4 dBFS, reduction 14.4 dB
  Average      -22.0 -> -25.6 dBFS, reduction 3.6 dB
  Quiet        -46.0 -> -46.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 3.6 dB, as in CamillaDSP
Checks:
  [PASS] quiet_passage: The quiet passage is 14.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 3.6 dB (at most 12 dB).
  [PASS] plr: The peak to loudness ratio goes from 18.0 to 7.2 dB (at least 6 dB is wanted after compression).
  [PASS] pumping: The release is 350 ms with normal bass.
  [PASS] limiter: The peak comes out at -18.4 dBFS, and the limiter is at -3 dBFS.
Assumed: eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, eq_gain_db, shelf_q, sweep_dbfs, identify_dbfs, sub_delay_ms, bass_content, speaker_mode, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

How to read it:

- The quiet passage is not touched. It is below the knee, so its gain reduction is 0 dB.
- The peak comes down by 14.4 dB. That is what keeps the drum solo from carrying next door.
- The peak to loudness ratio (PLR) stays above 6 dB, so it still sounds like a band and not like a radio advert.

The transfer curve shows the same for every level:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine curve --preset late-night-garage-jazz --step-db 5
Compressor: PASS (late-night-garage-jazz)
  Curve        threshold -28 dBFS, ratio 2.5, knee 8 dB, makeup 0 dB
  Time         attack 15 ms, release 350 ms
   input  output  reduction  hard knee (CamillaDSP)
   -60.0  -60.00       0.00     -60.00
   -55.0  -55.00       0.00     -55.00
   -50.0  -50.00       0.00     -50.00
   -45.0  -45.00       0.00     -45.00
   -40.0  -40.00       0.00     -40.00
   -35.0  -35.00       0.00     -35.00
   -30.0  -30.15       0.15     -30.00
   -25.0  -26.84       1.84     -26.80
   -20.0  -24.80       4.80     -24.80
   -15.0  -22.80       7.80     -22.80
   -10.0  -20.80      10.80     -20.80
    -5.0  -18.80      13.80     -18.80
     0.0  -16.80      16.80     -16.80
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

### Late night in the garage: movie dialogue

Movies have the largest gap between a whisper and an explosion. See what each ratio does before you pick one:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine compare --preset late-night-movie-dialogue
Compressor: PASS (late-night-movie-dialogue)
  Curve        threshold -30 dBFS, ratio 4, knee 6 dB, makeup 0 dB
  Time         attack 5 ms, release 400 ms
   ratio  peak out  avg reduction  PLR out  quiet margin  verdict
       1      -2.0            0.0     25.0          16.0  WARN (limiter)
     1.5     -11.3            1.0     16.7          16.0  PASS
       2     -16.0            1.5     12.5          16.0  PASS
       3     -20.7            2.0      8.3          16.0  PASS
 *     4     -23.0            2.2      6.2          16.0  PASS
       6     -25.3            2.5      4.2          16.0  WARN (plr)
      10     -27.2            2.7      2.5          16.0  FAIL (plr)
* is the stated ratio, which gives the verdict.
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

Ratio 4 is as far as this movie should go. At 6 the PLR gets too small, at 10 it fails. Ratio 1 warns for another reason:
without compression the explosions run into the limiter.

Dialogue is mostly in the middle, the same in both channels. There the detector of CamillaDSP
[reads 6 dB more](#the-detector-hears-the-sum-of-both-channels), and dialogue is compressed more than the table says.

### Noisy woodshop: a podcast over the dust collector

Here the problem is the other way around: the noise is loud and speech has to stay above it.

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset woodshop-dust-collector-podcast
Compressor: PASS (woodshop-dust-collector-podcast)
  Curve        threshold -26 dBFS, ratio 2.4, knee 4 dB, makeup 0 dB
  Time         attack 5 ms, release 200 ms
  Peak         -5.0 -> -17.2 dBFS, reduction 12.2 dB
  Average      -20.0 -> -23.5 dBFS, reduction 3.5 dB
  Quiet        -28.0 -> -28.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 3.5 dB, as in CamillaDSP
Checks:
  [PASS] quiet_passage: The quiet passage is 12.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 3.5 dB (at most 12 dB).
  [PASS] plr: The peak to loudness ratio goes from 15.0 to 6.2 dB (at least 6 dB is wanted after compression).
  [PASS] pumping: The release is 200 ms with light bass.
  [PASS] limiter: The peak comes out at -17.2 dBFS, and the limiter is at -2 dBFS.
Assumed: eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, eq_gain_db, shelf_gain_db, shelf_q, sweep_dbfs, identify_dbfs, sub_delay_ms, speaker_mode, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

The compressor holds down the loud laughs, so that you can set the amplifier for the quiet words.

**Mind your ears.** Speech that is 12 dB above 72 dBA of noise is 84 dBA, and the average comes out at 88.5 dBA. NIOSH
recommends no more than 85 dBA over 8 hours. Keep it short, or wear hearing protection with speakers inside, and see the
[hearing safety advisor](hearing-safety-advisor.md). Quieting the dust collector helps more than any setting here.

### Noisy woodshop: workshop rock

Rock is already dense, so a gentle ratio of 2 is enough. This preset is for bi-amped speakers with a crossover at 2200 Hz:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset gentle-workshop-rock-leveler
Compressor: PASS (gentle-workshop-rock-leveler)
  Curve        threshold -18 dBFS, ratio 2, knee 6 dB, makeup 0 dB
  Time         attack 20 ms, release 300 ms
  Peak         -1.0 -> -9.5 dBFS, reduction 8.5 dB
  Average      -14.0 -> -16.0 dBFS, reduction 2.0 dB
  Quiet        -30.0 -> -30.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 2.0 dB, as in CamillaDSP
Checks:
  [PASS] quiet_passage: The quiet passage is 18.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 2.0 dB (at most 12 dB).
  [PASS] plr: The peak to loudness ratio goes from 13.0 to 6.5 dB (at least 6 dB is wanted after compression).
  [PASS] pumping: The release is 300 ms with normal bass.
  [PASS] limiter: The peak comes out at -9.5 dBFS, and the limiter is at -1 dBFS.
Assumed: eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, limiter_dbfs, eq_gain_db, shelf_gain_db, shelf_q, sweep_dbfs, identify_dbfs, sub_delay_ms, playback_minutes, bass_content, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

With `--speaker-mode biamp` you must state `--tweeter-hpf-hz`, at least 800 Hz. There is no default, because a wrong guess can
destroy a tweeter.

### When it pumps

Heavy bass with a short release makes the whole mix breathe with every kick drum:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset sub-heavy-fast-release-pump-warn
Compressor: WARN (sub-heavy-fast-release-pump-warn)
  Curve        threshold -20 dBFS, ratio 4, knee 0 dB, makeup 0 dB
  Time         attack 2 ms, release 60 ms
  Peak         -1.0 -> -15.2 dBFS, reduction 14.2 dB
  Average      -14.0 -> -18.5 dBFS, reduction 4.5 dB
  Quiet        -30.0 -> -30.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 4.5 dB, as in CamillaDSP
Checks:
  [PASS] quiet_passage: The quiet passage is 23.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 4.5 dB (at most 12 dB).
  [WARN] plr: The peak to loudness ratio goes from 13.0 to 3.2 dB (at least 6 dB is wanted after compression).
  [WARN] pumping: The release is 60 ms with heavy bass, so the level can be heard pumping with the bass notes.
  [PASS] limiter: The peak comes out at -15.2 dBFS, and the limiter is at -1 dBFS.
Recommendations:
  - Lower the ratio to keep the dynamics.
  - Use a release above 100 ms, better 200 ms or more.
Assumed: eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, limiter_dbfs, eq_gain_db, shelf_gain_db, shelf_q, sweep_dbfs, identify_dbfs, playback_minutes, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

Both recommendations together solve it, at a ratio of 2 and a release of 300 ms:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine compare --preset sub-heavy-fast-release-pump-warn --ratio 2 --release-ms 300
Compressor: PASS (sub-heavy-fast-release-pump-warn)
  Curve        threshold -20 dBFS, ratio 2, knee 0 dB, makeup 0 dB
  Time         attack 2 ms, release 300 ms
   ratio  peak out  avg reduction  PLR out  quiet margin  verdict
       1      -1.0            0.0     13.0          23.0  PASS
     1.5      -7.3            2.0      8.7          23.0  PASS
 *     2     -10.5            3.0      6.5          23.0  PASS
       3     -13.7            4.0      4.3          23.0  WARN (plr)
       4     -15.2            4.5      3.2          23.0  WARN (plr)
       6     -16.8            5.0      2.2          23.0  FAIL (plr)
      10     -18.1            5.4      1.3          23.0  FAIL (plr)
* is the stated ratio, which gives the verdict.
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

## Reference tables

These are starting points for listening, not laws. Your ears decide within the [safety bounds](#safety-bounds).

### Soft knee

Below the knee nothing happens, above it the full ratio applies. A soft knee fades between the two over its width.

| Knee | Sounds like | Use for |
|---|---|---|
| 0 dB | A clear start of the compression | Matching exactly what CamillaDSP does |
| 3 to 4 dB | Hardly noticeable start | Speech |
| 6 dB | Gradual, the default | Movies, rock |
| 8 to 12 dB | No audible start | Jazz, acoustic music |

With input `x`, threshold `T`, ratio `R` and knee width `W` in dB:

| Input | Output |
|---|---|
| `x` up to `T - W/2` | `x` |
| between | `x + (1/R - 1) * (x - T + W/2)^2 / (2 * W)` |
| `x` from `T + W/2` | `T + (x - T) / R` |

Value and slope are continuous at both ends of the knee. `W = 0` is the hard knee.

The largest difference between a soft knee and a hard one is at the threshold, `W * (1 - 1/R) / 8` in dB:

| Knee | Ratio 1.5 | Ratio 2 | Ratio 2.5 | Ratio 4 | Ratio 10 |
|---|---|---|---|---|---|
| 3 dB | 0.12 dB | 0.19 dB | 0.22 dB | 0.28 dB | 0.34 dB |
| 6 dB | 0.25 dB | 0.38 dB | 0.45 dB | 0.56 dB | 0.68 dB |
| 8 dB | 0.33 dB | 0.50 dB | 0.60 dB | 0.75 dB | 0.90 dB |
| 12 dB | 0.50 dB | 0.75 dB | 0.90 dB | 1.12 dB | 1.35 dB |

### Attack and release

| Program | Attack | Release | Why |
|---|---|---|---|
| Speech, podcast | 5 ms | 200 ms | Catches a laugh, recovers between sentences |
| Movie | 5 ms | 400 ms | Catches effects, no audible swell of the background after them |
| Rock | 20 ms | 300 ms | Lets the snare through |
| Jazz, acoustic | 15 ms | 350 ms | Keeps transients, hides the recovery |
| Heavy bass | 10 to 30 ms | 200 ms or more | Does not follow single bass notes |

- A release up to 100 ms with heavy bass is a WARN, one below 50 ms is refused.
- The analysis is static. A peak that is over before the attack is reduced **less** than the tables here say. The limiter is
  there for these peaks.

## Safety bounds

Both ends are allowed. A value outside is refused with exit status `2` and never rounded into the range.

| Setting | Field | Allowed | Why |
|---|---|---|---|
| Makeup gain | `makeup_gain_db` | -40 to 0 dB | [See below](#why-there-is-no-positive-makeup-gain) |
| Limiter ceiling | `limiter_dbfs` | -12 to -0.1 dBFS | Always present, last on every output, never at full scale |
| EQ gain | `eq_gain_db` | -40 to 0 dB | Cuts only |
| Low shelf gain | `shelf_gain_db` | -40 to 0 dB | Cuts only |
| Low shelf Q | `shelf_q` | 0.1 to 0.7071 | Above this a shelf overshoots, and a cut would boost next to its corner |
| Sweep level | `sweep_dbfs` | -120 to -12 dBFS | A sweep is a full-power tone at one frequency after the other |
| Identify tone | `identify_dbfs` | -120 to -20 dBFS | It may reach a tweeter without a crossover |
| Tweeter high-pass | `tweeter_hpf_hz` | 800 to 20000 Hz | Bass destroys tweeters. Needed with `biamp` |
| Subwoofer delay | `sub_delay_ms` | 0 to 20 ms | More is a typing error and no alignment |
| Playback time | `playback_minutes` | above 0 to 240 min | Nothing should play all night by accident |

The sweep, the identify tone and the playback time are only checked here. This engine never plays anything.

### Why there is no positive makeup gain

Most compressors turn everything up again after they turned the peaks down. This one refuses to, for three reasons:

1. **Makeup gain raises everything.** That is the quiet passages, the hiss, the hum, and also every peak that is too short for
   the attack. A compressor reduces a level only after it has seen it.
2. **It eats the headroom of the limiter.** With +6 dB, a peak that slips through at -4 dBFS wants to be at +2 dBFS. The
   limiter then clips it, and clipping adds treble energy that tweeters turn into heat.
3. **It raises the average power.** 6 dB are four times the power in the voice coil, for the whole evening.

Downward-only compression can only reduce. If the compressor is wrong, mistuned or idle, the output is never louder than
without it. That is what makes it safe to try. If it is too quiet, turn up the amplifier, where you hear what you do.

The preset `unsafe-positive-makeup-gain-fail` shows the refusal:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset unsafe-positive-makeup-gain-fail
error: makeup_gain_db: must be a finite number from -40 to 0 dB
```

Exit status: `2`

### Verdicts

| Check | WARN | FAIL |
|---|---|---|
| Quiet passage over the noise | below 10 dB | below 0 dB |
| Gain reduction at the average level | above 12 dB | above 24 dB |
| PLR after compression | below 6 dB | below 3 dB |
| Release with heavy bass | 100 ms or less | |
| Peak at the limiter | above its ceiling | |

Exactly on a limit is within it. All limits at once: `python3 -m garage_audio.dynamic_range_compressor_engine thresholds`.

## Emit the configuration

```sh
python3 -m garage_audio.dynamic_range_compressor_engine dsp-config --preset late-night-garage-jazz > night.yml
camilladsp --check night.yml
```

Before you use it:

1. Set the device names. `hw:Loopback,1` and `hw:0` are placeholders.
2. Check the file again with `camilladsp --check`. This was tested with CamillaDSP 4.1.3.
3. Turn the amplifier down, start, and bring the level up slowly.

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine dsp-config --preset late-night-garage-jazz
# Compressor: PASS (late-night-garage-jazz)
#   Curve        threshold -28 dBFS, ratio 2.5, knee 8 dB, makeup 0 dB
#   Time         attack 15 ms, release 350 ms
# The Compressor of CamillaDSP has a hard knee. The soft knee is only modelled in the analysis; at the threshold the difference is 0.60 dB.
# Its detector follows the sum of both channels: the same signal on both reads 6.02 dB higher, so compression can start that much below the threshold. Signals of opposite polarity cancel and are not compressed.
# The DSP linter does not evaluate processors, so it fails the configuration as it is. Its static equivalent, with the highest possible gain of the compressor, passes.
# Set the device names and check with camilladsp --check before use.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:Loopback,1"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:0"
    format: S32_LE
filters:
  low_shelf_cut:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 80.0
      gain: -3.0
      q: 0.7071
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -3.0
      soft_clip: false
processors:
  night_compressor:
    type: Compressor
    parameters:
      channels: 2
      attack: 0.015
      release: 0.35
      threshold: -28.0
      factor: 2.5
      makeup_gain: 0.0
pipeline:
  - type: Filter
    channels: [0]
    names: [low_shelf_cut]
  - type: Filter
    channels: [1]
    names: [low_shelf_cut]
  - type: Processor
    name: night_compressor
  - type: Filter
    channels: [0]
    names: [output_limiter]
  - type: Filter
    channels: [1]
    names: [output_limiter]
```

Exit status: `0`

What is always true for the file:

- The compressor is active, and its makeup gain is 0 dB or below.
- The limiter is the last step of every output, also with a subwoofer or bi-amping.
- No filter, mixer or shelf has a gain above 0 dB, and `volume_limit` is 0 dB.
- EQ and shelf come **before** the compressor. State the levels of your program as they are after them.

There is no configuration for a verdict of FAIL.

## What CamillaDSP does differently

### Its knee is hard

The `Compressor` of CamillaDSP has no knee setting. The soft knee exists **only in the analysis**. At the threshold the real
compressor reduces less, by the amounts in the [table above](#soft-knee), and outside of the knee both are the same.

The engine therefore judges every check with both knees, and the worse verdict counts. Here the soft knee alone would pass:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --threshold-dbfs -20 --ratio 3 --soft-knee-db 12 --peak-dbfs -3 --average-dbfs -20
Compressor: WARN
  Curve        threshold -20 dBFS, ratio 3, knee 12 dB, makeup 0 dB
  Time         attack 10 ms, release 250 ms
  Peak         -3.0 -> -14.3 dBFS, reduction 11.3 dB
  Average      -20.0 -> -21.0 dBFS, reduction 1.0 dB
  Quiet        -45.0 -> -45.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 0.0 dB, as in CamillaDSP
Checks:
  [PASS] quiet_passage: The quiet passage is 15.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 1.0 dB (at most 12 dB).
  [WARN] plr: The peak to loudness ratio goes from 17.0 to 5.7 dB (at least 6 dB is wanted after compression). This is with the hard knee of CamillaDSP.
  [PASS] pumping: The release is 250 ms with normal bass.
  [PASS] limiter: The peak comes out at -14.3 dBFS, and the limiter is at -1 dBFS.
Recommendations:
  - Lower the ratio to keep the dynamics.
Assumed: attack_ms, release_ms, quiet_dbfs, spl_offset_dba, noise_floor_dba, eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, limiter_dbfs, eq_gain_db, shelf_gain_db, shelf_q, sweep_dbfs, identify_dbfs, sub_delay_ms, playback_minutes, bass_content, speaker_mode, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `0`

Use `--soft-knee-db 0` to see only what CamillaDSP does.

### The detector hears the sum of both channels

One detector controls both channels, so the stereo image does not move. It listens to the **sum** of left and right:

| Signal | Detector reads | Effect |
|---|---|---|
| Only in one channel | its level | As analysed |
| The same in both, like dialogue or bass | 6.02 dB more | Compression starts 6.02 dB below the threshold |
| Opposite polarity | nothing | Not compressed at all. Only the limiter acts |

The verdicts do not include this. For mostly mono material, judge the setting with a threshold 6 dB lower. To get the
compression that you analysed, raise the threshold in the end by up to 6 dB.

### The DSP linter fails the file, and that is expected

The [DSP linter](dsp-linter.md) of this repository does not evaluate processors. It fails **every** configuration with an
active one, because it cannot prove its level. This engine does not hide that and does not bypass the compressor to get a green
result. `dsp-config --json` has both reports under `linter`:

| Key | What was checked | Result |
|---|---|---|
| `literal` | The file as it is | `fail`: "The processor night_compressor is not evaluated here." |
| `static_equivalent` | The same with a `Gain` of the makeup gain instead of the compressor | `pass`, without warnings |

The second is a fair worst case: a compressor that only reduces is never louder than its makeup gain. It is still an argument
about the design and no measurement. If a tool of yours needs a pass of the linter for the literal file, this file will not get it.

## Exit status

| Status | Meaning |
|---|---|
| `0` | PASS or WARN |
| `1` | FAIL |
| `2` | Invalid values, wrong arguments, unreadable input, or output that cannot be written |

- Positive makeup gain is a refusal and no mere FAIL. `unsafe-positive-makeup-gain-fail` always gives `2`.
- `--all` therefore gives `2` as well, because it includes that preset. All other presets are still judged. `presets` only
  lists them, and gives `0`.
- With `--json` a refused value is an object on stdout with `"refused": true`, and stderr stays empty. Wrong arguments, like
  an unknown option, are always one line on stderr.
- If the reader stops early, like `| head`, the status is still that of the verdict and nothing is printed on stderr.

A room that is louder than the quiet passages fails:

```console
$ python3 -m garage_audio.dynamic_range_compressor_engine analyze --preset late-night-garage-jazz --noise-floor-dba 60
Compressor: FAIL (late-night-garage-jazz)
  Curve        threshold -28 dBFS, ratio 2.5, knee 8 dB, makeup 0 dB
  Time         attack 15 ms, release 350 ms
  Peak         -4.0 -> -18.4 dBFS, reduction 14.4 dB
  Average      -22.0 -> -25.6 dBFS, reduction 3.6 dB
  Quiet        -46.0 -> -46.0 dBFS, reduction 0.0 dB
  Hard knee    average reduction 3.6 dB, as in CamillaDSP
Checks:
  [FAIL] quiet_passage: The quiet passage is -16.0 dB above the noise floor (at least 10 dB is wanted).
  [PASS] continuous_reduction: The gain reduction at the average level is 3.6 dB (at most 12 dB).
  [PASS] plr: The peak to loudness ratio goes from 18.0 to 7.2 dB (at least 6 dB is wanted after compression).
  [PASS] pumping: The release is 350 ms with normal bass.
  [PASS] limiter: The peak comes out at -18.4 dBFS, and the limiter is at -3 dBFS.
Recommendations:
  - Lower the noise or raise the volume at the amplifier. Do not add makeup gain.
Assumed: eq_freq_hz, eq_q, shelf_freq_hz, sub_crossover_hz, makeup_gain_db, eq_gain_db, shelf_q, sweep_dbfs, identify_dbfs, sub_delay_ms, bass_content, speaker_mode, sample_format, sample_rate_hz
Read-only: nothing was changed and no sound was played.
```

Exit status: `1`

To judge all presets at once and see only the summary:

```sh
python3 -m garage_audio.dynamic_range_compressor_engine analyze --all | tail -n 9
```

## Limits of this engine

- It knows only the numbers you give it. It does not listen to the program or the room.
- It judges one peak, one average and one quiet level, not the program over time.
- It protects against settings that boost, not against an amplifier that is too strong for the speaker. For this see the
  [limiter advisor](limiter-advisor.md) and the [thermal compression advisor](thermal-compression-advisor.md).

## Test it

```sh
python3 scripts/run-synthetic-tests dynamic_range_compressor_engine.py
```

**Next step:** pick a preset, replace its levels with yours, and run `analyze`. If the verdict surprises you,
[tell us](https://github.com/blankenshipz/garage-audio/issues).
