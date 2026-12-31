# Can people understand you in your garage?

Estimate the speech intelligibility of a garage, woodshop or home gym from a few numbers: for a podcast, an audiobook, a
workshop video, coaching or sports commentary. You get STI, SII, a rating, what holds you back (noise or
reverberation) and a voice EQ that only cuts. You need Python 3 and nothing else. Nothing is played or changed.

This is an **estimate from the values you enter**, not a certified measurement. Do not use it for alarm or evacuation
systems.

For a quick single-number check with named speakers and noises, use the [speech clarity advisor](speech-clarity-advisor.md).
Use this engine when reverberation or noise differs between octave bands, for example fan rumble or a ringing concrete
wall.

## Quick start

From the repository root:

```console
$ python3 -m garage_audio.speech_intelligibility_sti_engine analyze --preset podcast-treated-corner
Speech intelligibility: podcast-treated-corner
  Status           pass
  STI              0.987  EXCELLENT
  SII (simplified) 1.000
  Bottleneck       none
  Without noise    STI 0.987
  Without reverb   STI 1.000
  Distance         0.3 m; critical distance at 1 kHz 1.14 m
  At the listener  speech 75.9 dBA, noise 31.3 dBA
  Hz    RT60 s  SNR dB   D_c m    MTI
  125     0.50    38.8    0.88  0.946
  250     0.45    44.8    0.93  0.958
  500     0.35    47.0    1.06  0.981
  1000    0.30    44.9    1.14  0.991
  2000    0.30    42.9    1.14  0.991
  4000    0.30    40.9    1.14  0.991
  8000    0.25    38.9    1.25  0.998
Voice EQ (cut only):
  rumble_highpass  Highpass 80 Hz, Q 0.7071
Recommendations:
  - The EQ only cuts. It is not part of the estimate and is not claimed to raise the STI.
Estimate from entered values, not a certified IEC 60268-16 or ANSI S3.5 measurement. Not for alarm or evacuation systems. Nothing was played or changed.
```

See every preset, and compare them all:

```sh
python3 -m garage_audio.speech_intelligibility_sti_engine presets
python3 -m garage_audio.speech_intelligibility_sti_engine compare --all
```

`compare --all` ends with exit status 1 if any setup has the status `fail`.

## Use your own room

Save this as `room.json`:

```json
{
  "volume_m3": 80,
  "distance_m": 0.5,
  "rt60_s": [1.4, 1.3, 1.2, 1.1, 1.0, 0.9, 0.7],
  "noise_db": [50, 46, 42, 38, 34, 30, 26]
}
```

```sh
python3 -m garage_audio.speech_intelligibility_sti_engine analyze --input room.json
```

Every list has seven values, for 125, 250, 500, 1000, 2000, 4000 and 8000 Hz.

| Field | Meaning | Range | Default |
|---|---|---|---|
| `volume_m3` | Room volume | 1 to 100000 | required |
| `distance_m` | Speaker or mouth to listener or microphone | 0.1 to 200 | required |
| `rt60_s` | Reverberation time, one number or seven | 0.05 to 20 | required |
| `noise_db` | Octave-band noise in dB SPL, unweighted, seven values | 0 to 130 | required |
| `q` | Directivity of the voice or speaker, one number or seven | 0.1 to 100 | 2 |
| `speech_dba_1m` | Speech level at 1 m | 30 to 110 | 65 |
| `limiter_dbfs` | Limiter ceiling | -12.0 to -0.1 | -1 |
| `sweep_dbfs` | Level limit you use for measurement sweeps | -80 to -12 | -18 |
| `identify_dbfs` | Level limit you use to identify speakers | -80 to -20 | -30 |
| `play_cap_min` | Longest play time in minutes | 1 to 240 | 240 |
| `tweeter_hpf_hz` | Crossover of a bi-amp tweeter; adds woofer and tweeter outputs | 800 to 10000 | none |
| `sub_delay_ms` | Subwoofer delay; adds a subwoofer output | 0 to 20 | none |

`sweep_dbfs`, `identify_dbfs` and `play_cap_min` are checked and listed under `inputs` in the `--json` report. This
command plays nothing, and they do not appear in the CamillaDSP configuration.

With `--preset` and `--input` together, the fields of the file replace those of the preset. `--input -` reads standard
input. A file may be at most 65536 bytes and 8 levels deep; unknown or repeated keys, `NaN` and `Infinity` are refused.

## Walkthrough: a garage podcast

1. Start from the hard room: `analyze --preset podcast-bare-concrete`. Read the STI and the bottleneck.
2. Move the microphone closer and see what changes:

   ```sh
   echo '{"distance_m": 0.2}' | python3 -m garage_audio.speech_intelligibility_sti_engine analyze --preset podcast-bare-concrete --input -
   ```

3. Compare with a treated corner:

```console
$ python3 -m garage_audio.speech_intelligibility_sti_engine compare --preset podcast-bare-concrete --preset podcast-treated-corner
Name                             STI  Rating      SII  Bottleneck    Status
podcast-bare-concrete          0.527  FAIR      1.000  reverberation warn
podcast-treated-corner         0.987  EXCELLENT 1.000  none          pass
Highest STI: podcast-treated-corner
Estimate from entered values, not a certified IEC 60268-16 or ANSI S3.5 measurement. Not for alarm or evacuation systems. Nothing was played or changed.
```

4. A box fan running? Try `podcast-box-fan`, then enter the noise you measured. For an audiobook, start from
   `audiobook-closet-booth`.

## Walkthrough: a woodshop

1. Instruction over the dust collector: `analyze --preset woodshop-dust-collector`.
2. Narration with the machines off: `analyze --preset woodshop-bench-narration`.
3. Put both side by side:

```console
$ python3 -m garage_audio.speech_intelligibility_sti_engine compare --preset woodshop-dust-collector --preset woodshop-bench-narration
Name                             STI  Rating      SII  Bottleneck    Status
woodshop-dust-collector        0.116  BAD       0.182  noise         fail
woodshop-bench-narration       0.845  EXCELLENT 1.000  none          pass
Highest STI: woodshop-bench-narration
Estimate from entered values, not a certified IEC 60268-16 or ANSI S3.5 measurement. Not for alarm or evacuation systems. Nothing was played or changed.
```

This ends with exit status 1, because the first setup fails.

Do not try to drown a loud machine with a speaker. Stop it while you talk, and wear hearing protection near it.

For a talk between hard walls use `concrete-wall-workshop-talk`. For commentary use `sports-commentary-garage` or
`gym-pa-commentary`, and for coaching `garage-gym-coach`.

## Get a CamillaDSP configuration

```console
$ python3 -m garage_audio.speech_intelligibility_sti_engine dsp-config --preset garage-gym-coach
# Cut-only voice EQ for CamillaDSP 4.1. Set the devices before use. Not applied.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: F32_LE
  playback:
    type: Stdout
    channels: 5
    format: F32_LE
mixers:
  outputs:
    channels:
      in: 2
      out: 5
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: 0.0
      - dest: 1
        sources:
          - channel: 1
            gain: 0.0
      - dest: 2
        sources:
          - channel: 0
            gain: 0.0
      - dest: 3
        sources:
          - channel: 1
            gain: 0.0
      - dest: 4
        sources:
          - channel: 0
            gain: -6.1
          - channel: 1
            gain: -6.1
filters:
  rumble_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 80.0
      q: 0.7071
  boom_cut:
    type: Biquad
    parameters:
      type: Peaking
      freq: 160.0
      q: 1.0
      gain: -4.0
  low_shelf_cut:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 120.0
      q: 0.7071
      gain: -2.0
  limiter:
    type: Limiter
    parameters:
      clip_limit: -1.0
  woofer_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 2000.0
      order: 4
  tweeter_highpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyHighpass
      freq: 2000.0
      order: 4
  sub_highpass:
    type: Biquad
    parameters:
      type: Highpass
      freq: 30.0
      q: 0.7071
  sub_lowpass:
    type: BiquadCombo
    parameters:
      type: LinkwitzRileyLowpass
      freq: 80.0
      order: 4
  sub_delay:
    type: Delay
    parameters:
      delay: 4.0
      unit: ms
pipeline:
  - type: Mixer
    name: outputs
  - type: Filter
    channels: [0, 1]
    names: [rumble_highpass, boom_cut, low_shelf_cut, woofer_lowpass, limiter]
  - type: Filter
    channels: [2, 3]
    names: [tweeter_highpass, limiter]
  - type: Filter
    channels: [4]
    names: [sub_highpass, sub_lowpass, sub_delay, limiter]
```

It prints CamillaDSP 4.1 YAML with placeholder devices (standard input and output at 48 kHz). Set your devices, review
it and check it with the [DSP linter](../garage_audio/dsp_linter.py) before use. It contains:

- an 80 Hz high-pass against rumble;
- a cut at 160 or 250 Hz if RT60 at 125 or 250 Hz is above 0.6 s, and a low shelf cut at 120 Hz if RT60 at 125 Hz is
  above 1.5 s;
- a limiter as the last step of every output.

No filter boosts. The EQ is **not** part of the estimate: it is not claimed to raise the STI, and a cut can lower the
speech level against the noise in that band.

## Reading the result

| STI | Rating |
|---|---|
| 0.75 and above | EXCELLENT |
| 0.60 up to 0.75 | GOOD |
| 0.45 up to 0.60 | FAIR |
| 0.30 up to 0.45 | POOR |
| below 0.30 | BAD |

A value exactly on a boundary gets the better rating. The rating uses the unrounded STI, and a printed STI is never
rounded across a boundary.

The **bottleneck** compares two what-ifs: the STI without the noise, and without the reverberation. The larger gain
names it. Within 0.005 STI it is `both`; from 0.75 it is `none`. The **critical distance** is where direct and
reverberant sound are equally loud; beyond it the room dominates.

**Status** is `fail` for BAD or from 95 dBA at the listener, `warn` for POOR, FAIR or from 85 dBA, else `pass`.

| Exit status | Meaning |
|---|---|
| 0 | pass or warn; also `dsp-config`, `presets`, `thresholds` |
| 1 | at least one result is `fail` |
| 2 | invalid values or arguments: one line on standard error, and with `--json` a JSON error |

A reader that stops early, such as `head`, does not change the exit status.

## Safety bounds

| Setting | Bound |
|---|---|
| EQ and shelf gain | at most 0.0 dB (cut only) |
| High-pass and shelf Q | at most 0.7071 |
| Limiter | -12.0 to -0.1 dBFS |
| Sweep level | at most -12.0 dBFS |
| Identify level | at most -20.0 dBFS |
| Bi-amp tweeter high-pass | at least 800 Hz |
| Subwoofer delay | 0.0 to 20.0 ms |
| Play cap | at most 240 minutes |

`thresholds` prints these, the ratings and the input ranges.

## How it calculates

STI follows the method of IEC 60268-16: 14 modulation frequencies in seven octave bands, the direct-to-reverberant ratio,
reverberation and noise in one modulation transfer function, and the male band weights. The speech level at the listener
is the direct sound plus the room. SII weighs the audibility of each band from 250 Hz to 8 kHz with the octave-band
importance of ANSI S3.5.

## Limitations

- Not a certified IEC 60268-16 or ANSI S3.5 measurement. Nothing is measured.
- No auditory masking, hearing threshold, level distortion, echoes or flutter.
- The SII is simplified: reverberant speech counts as speech, and reverberation does not lower it.
- One diffuse room and a listener on the axis of the speaker. A small, very dead or half-open garage is not diffuse.
- Preset values are plausible examples, not measurements of your room.

## Help improve it

Measured a real garage and got a different answer? Open a
[GitHub issue](https://github.com/blankenshipz/garage-audio/issues) with your numbers, or send a pull request with a better
preset. See [Contributing](../CONTRIBUTING.md).
