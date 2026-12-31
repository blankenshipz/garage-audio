# Speaker sensitivity and garage SPL planner

How loud will a speaker be where you stand, how much amplifier does that take, and is it safe for your ears and for the speaker?
This planner estimates all of it from the data sheet and a few facts about the room, and can print a CamillaDSP configuration with
limiters that protect the speaker. The code is in `garage_audio/speaker_sensitivity_spl_planner.py` (standard library and the
repository's DSP linter).

It is read-only: it plays nothing, applies nothing, writes no file and opens no audio device. The results are estimates, not
measurements.

## How to run it

Run every command from the root of the checkout. The commands are `analyze`, `distance`, `watts`, `compare`, `dsp-config`,
`presets` and `thresholds`. All take `--json`. Start from a preset and replace any of its values, or give every value yourself;
`analyze --help` lists them.

```sh
python3 -m garage_audio.speaker_sensitivity_spl_planner presets
python3 -m garage_audio.speaker_sensitivity_spl_planner analyze --sensitivity-db 87 --sensitivity-ref 2.83v \
    --impedance-ohm 4 --rated-power-w 100 --amp-rms-w 80 --layout stereo --placement wall --room-volume-m3 90 \
    --rt60-s 0.8 --directivity-q 3 --distance-m 3 --target-spl-db 83
python3 -m garage_audio.speaker_sensitivity_spl_planner dsp-config --preset bookshelf-workbench-nearfield \
    --dsp-layout 2.1 --sub-rated-w 100 --port-tuning-hz 35
```

| Exit status | Meaning |
|---|---|
| 0 | pass |
| 1 | warn |
| 2 | fail or refused, or wrong arguments |

`distance`, `presets` and `thresholds` judge nothing and end with 0 for valid input. A refused value ends with one line on stderr,
and with `--json` also an object on stdout.

## Examples

A small amplifier on an insensitive pair:

```console
$ python3 -m garage_audio.speaker_sensitivity_spl_planner analyze --preset low-sens-4ohm-amp-warn
Speaker plan: WARN
  Sensitivity 1W/1m     80.98 dB
  Critical distance     1.02 m
  Direct SPL            75.2 dB
  Reverberant SPL       84.5 dB
  Continuous SPL        85.0 dB
  Peak SPL              100.0 dB
  Power per speaker     1.175 W continuous
  Required amplifier    37.15 W RMS per speaker
  Amplifier headroom    +2.08 dB
  Speaker headroom      +20.09 dB
  Most clean level      87.1 dB
  NIOSH daily dose      12.5 % in 60 min
  [warn] AMP_HEADROOM_THIN: Only 2.08 dB of amplifier headroom; keep 3 dB.
Read-only: nothing was changed and no sound was played. This is an estimate; measure before relying on it.
```

The same pair, 5 dB quieter:

```console
$ python3 -m garage_audio.speaker_sensitivity_spl_planner watts --preset low-sens-4ohm-amp-warn --target-spl-db 80
Amplifier sizing: PASS
  Sensitivity 1W/1m     80.98 dB
  Critical distance     1.02 m
  Direct SPL            70.2 dB
  Reverberant SPL       79.5 dB
  Continuous SPL        80.0 dB
  Peak SPL              95.0 dB
  Power per speaker     0.3715 W continuous
  Required amplifier    11.75 W RMS per speaker
  Amplifier headroom    +7.08 dB
  Speaker headroom      +25.09 dB
  Most clean level      87.1 dB
  NIOSH daily dose      3.9 % in 60 min
Read-only: nothing was changed and no sound was played. This is an estimate; measure before relying on it.
```

In a bare concrete garage almost all you hear at 3 m is the room:

```console
$ python3 -m garage_audio.speaker_sensitivity_spl_planner distance --preset reverberant-concrete-dc-check
Critical distance
  Critical distance     0.56 m
  At 3 m                reverberant minus direct is +14.6 dB
Read-only: nothing was changed and no sound was played. This is an estimate; measure before relying on it.
```

Several presets side by side:

```console
$ python3 -m garage_audio.speaker_sensitivity_spl_planner compare --preset high-eff-pa-two-car-bay --preset underpowered-clip-overload-fail --preset unsafe-positive-eq-fail
Plans, the best first: FAIL
  [pass] high-eff-pa-two-car-bay: 84.0 dB, amplifier +24.9 dB, speaker +40.6 dB
  [fail] underpowered-clip-overload-fail: 94.0 dB, amplifier -14.8 dB, speaker -4.6 dB
         94.0 dB is above 85 dBA: NIOSH allows 60 minutes a day.
         The amplifier clips: peaks need 14.82 dB more than its RMS rating.
         The speaker overheats: continuous power is 4.58 dB over its rating.
  [fail] unsafe-positive-eq-fail: refused
         eq_gain_db: must be from -12 to 0 dB
Read-only: nothing was changed and no sound was played. This is an estimate; measure before relying on it.
```

## Formulas

| What | Formula |
|---|---|
| Sensitivity at 1 W from 2.83 V into Z ohm | `S = S_2.83 - 10 log10(2.83² / Z)`: about 0, -1.25 and -3.01 dB at 8, 6 and 4 ohm |
| Critical distance | `Dc = 0.057 sqrt(Q V / RT60)`, metric |
| Source level of N main speakers at P watts each | `L = S + B + 10 log10(P) + 10 log10(N)`, B = 0, +3 or +6 dB |
| Direct sound at r metres | `L - 20 log10(r)` |
| Reverberant sound | `L - 20 log10(Dc)`, the same everywhere in the room |
| Continuous level | the energy sum of both, so +3.01 dB over either at `r = Dc` |
| Peak level | continuous level + crest factor |
| Amplifier needed | continuous watts × `10^(crest / 10)` |
| NIOSH time limit | `8 / 2^((L - 85) / 3)` hours |

## Assumptions

- Sensitivity is on the listening axis. All main speakers are the same, at the same distance, and add as uncorrelated sources:
  +3 dB for a pair.
- Boundary gain (`free-space` 0 dB, `wall` +3, `corner` +6) is added once, to the source level. The direct and the reverberant
  sound both follow from it. Give Q for the speaker itself; do not raise it for the wall as well.
- `--environment free-field` (outdoors) has no reverberant sound and takes no room volume or RT60. A wall behind the speaker can
  still be given as `--placement wall`.
- A sub (`pair+sub`) adds nothing to the level: A-weighting nearly removes its band. Its amplifier and power are not judged by
  `analyze`, only limited by `dsp-config`.
- The amplifier's RMS rating is taken as the most it can give on a signal peak. A sine amplifier can swing 3 dB more for an
  instant; that is kept as margin. The average power it can then play cleanly is its rating divided by `10^(crest / 10)`.
  Clipping is judged on peaks, speaker heating on continuous power. The crest factor is 10 to 20 dB, 14 by default.
- Without `--target-spl-db`, the plan is the amplifier played until its peaks reach its rating.
- The computed level is unweighted. It is compared with the NIOSH limits as if it were dBA, which for music usually errs on the
  safe side.

## Verdicts and limits

- Above 85 dBA is a warning, above 94 dBA is refused. Exactly 85 passes and exactly 94 warns.
- Amplifier clipping or speaker overload fails. Under 3 dB of speaker headroom, or of amplifier headroom for a given target, warns.
- EQ (`--eq-freq-hz`, `--eq-gain-db`) and the low shelf (`--shelf-freq-hz`, `--shelf-gain-db`) only cut; shelf Q is at most
  0.7071. They do not change the estimated level.
- The tweeter high-pass is at least 800 Hz, the sub delay 0 to 20 ms, the subsonic high-pass at least `max(18, 0.7 × port
  tuning)` Hz, the play time at most 240 minutes, the sweep level at most -12 dBFS and the identify level at most -20 dBFS.
- A value out of bounds is refused, never clamped. `thresholds` prints every bound.

## The CamillaDSP configuration

`dsp-config` prints cut-only YAML for `--dsp-layout stereo`, `2.1` or `biamp`, checked by `dsp_linter` with no warning. Outputs 0
and 1 are the speakers or woofers; then 2 and 3 are the tweeters, or 2 is the sub. Bi-amping needs `--tweeter-hpf-hz` and
`--tweeter-rated-w`; 2.1 needs `--sub-rated-w`. Their amplifiers are taken to equal `--amp-rms-w` unless given.

In bi-amp, `--rated-power-w` and `--amp-rms-w` mean the woofer and the woofer's amplifier, not the whole speaker.

`--port-tuning-hz` and `--subsonic-hz` put a subsonic high-pass on these outputs:

| Layout | Outputs | When there is a high-pass |
|---|---|---|
| `stereo` | the speakers, 0 and 1 | if either option is given |
| `biamp` | the woofers, 0 and 1 | if either option is given |
| `2.1` | the sub, 2 | always |

Its corner is `--subsonic-hz`, or else the higher of 20 Hz and `0.7 × port tuning`. It must be below the sub or woofer
crossover. For a ported sub in 2.1, give `--port-tuning-hz`: without it the high-pass is at the 20 Hz default, which may not
protect the sub, and the command says so in its notes.

`dsp-config` refuses a value that would have no effect, and prints no configuration: the `--tweeter-*` options outside `biamp`;
`--sub-rated-w`, `--sub-amp-rms-w`, `--sub-crossover-hz` and `--sub-delay-ms` outside `2.1`; `--play-minutes`,
`--sweep-level-dbfs` and `--identify-level-dbfs` in every layout; `--impedance-ohm` with a `1w1m` sensitivity; and
`--directivity-q` in a free field. Values that come with a preset are not refused.

Each limiter threshold is `10 log10(rated watts / (2 × amplifier watts))`, at most -0.1 dBFS, so that even a fully clipped square
wave stays within the rating. If that would need less than -12 dBFS, or the plan fails, no configuration is printed.

The configuration is **not applied**. Before you use it:

- Set the amplifier gain so that a 0 dBFS sine gives exactly the stated RMS power. With more gain the limiter does not protect.
- Replace the device placeholders and check the channel order with the amplifiers off. A tweeter on the wrong output can be
  destroyed.
- Run `camilladsp --check` on the file.

The limiter guards average heating only. It does not guard cone excursion, and the numbers ignore thermal compression, the
response of the speaker, the shape of the room and near-field effects closer than about a metre.
