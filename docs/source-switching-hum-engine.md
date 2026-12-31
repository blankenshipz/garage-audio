# Source switching and hum engine

Switch from streaming to the turntable and the garage goes quiet; switch back and it jumps at you. And when the shop charger is on, one of the
inputs hums. This engine calculates how loud every source arrives, which **cut** makes them all equally loud, and what a measured hum pattern points
to. It writes a cut-only CamillaDSP configuration for the source you name. The code is in `garage_audio/source_switching_hum_engine.py` (standard
library only).

It opens no device, does not use the network, plays nothing and applies nothing. **It calculates from the levels you type in; it does not measure.**

> **Never lift or remove the protective earth of a mains plug to stop hum.** It is what keeps a faulty amplifier case from killing somebody. A ground
> lift belongs in the audio line only. See the [safety rules of the power and grounding advisor](power-grounding-advisor.md#safety-rules).

## Level matching

Three scales meet at the input of a USB interface:

| Level | Volts RMS | What it is |
|---|---|---|
| 0 dBu | 0.7746 V, the square root of 0.6 | the reference of professional gear |
| 0 dBV | 1.0 V | the reference of consumer gear |
| -10 dBV | 0.3162 V | nominal consumer line level, RCA |
| +4 dBu | 1.228 V | nominal professional line level, balanced |
| 0 dBFS | what `--adc-max-dbu` says | the ADC clips. The default is +18 dBu, 6.153 V |

+4 dBu is **11.78 dB** above -10 dBV (11.79 dB with the rounded volts), and not 14 dB, because dBu and dBV have different references.

For every source the engine gives:

- **nominal** and **peak** level in dBFS. Analog: `20 * log10(Vrms / Vrms at the clip point)`. Digital: as stated. The peak is the nominal level plus
  the crest.
- **headroom**, 0 minus the peak: **warn** below 6 dB, **critical** below 1 dB. An analog source that clips the ADC has to be turned down
  *before* it, at its output or with a pad. A digital trim cannot undo clipping.
- **SNR**, the nominal level minus the noise floor of the ADC (`--adc-noise-dbfs`, default -108).
- **trim**, the nominal level of the quietest source minus its own. It is never above 0 dB. After it all nominal levels are equal, so switching
  gives 0.0 dB of jump. Make up the level at the amplifier or volume control, not with digital gain.

Digital sources do not pass the ADC, but get the same numbers and the same limits. Streaming peaks near -1 dBFS, so it nearly always shows a headroom
**warn**. That is no fault: it is a reminder that there is no room for digital gain.

The trims match *nominal* levels. Records, films and playlists still differ from each other.

### Source kinds and defaults

| Kind | Path | Nominal | Crest | Peak |
|---|---|---|---|---|
| `digital_stream` | digital | -14 dBFS | 13 dB | -1 dBFS |
| `consumer_rca_minus10dbv` | analog | -10 dBV | 14 dB | +4 dBV |
| `pro_balanced_plus4dbu` | analog | +4 dBu | 20 dB | +24 dBu |
| `turntable_phono_preamp` | analog | -10 dBV | 16 dB | +6 dBV |
| `tv_optical_dac` | digital | -24 dBFS | 20 dB | -4 dBFS |
| `bluetooth_receiver` | digital | -16 dBFS | 14 dB | -2 dBFS |

These are typical values, not those of your gear. Replace them with the data sheet or a measurement. A Bluetooth receiver or TV that you connect by its
analog output is a `consumer_rca_minus10dbv`. With the defaults, +4 dBu with 20 dB of crest **clips** an interface that takes +18 dBu.

## Commands

Run them from the root of the checkout. The outputs on this page are complete and unchanged.

| Option | What it does |
|---|---|
| `--preset NAME`, `--list-presets` | start from a preset, or list them. Other options replace its values; `--source` replaces all of its sources |
| `--source KIND[,KEY=VALUE...]` | one source; repeat it for each. Keys: `name`, one of `dbu`, `dbv`, `vrms` (analog) or `dbfs` (digital), `crest`, and `gain`, a cut the source gets at least |
| `--adc-max-dbu`, `--adc-noise-dbfs` | clip point and noise floor of the interface |
| `--mains-hz` | 50 or 60 (default 60) |
| `--hum F1,F2,F3,F5` | hum peaks. If the first one is negative, write `--hum=-3,...` |
| `--hum-notches`, `--notch-q`, `--notch-gain-db` | the [temporary notches](#temporary-notches) |
| `--active-source NAME` | the source the configuration is for. Default: the first, or with hum peaks the first analog one |
| `--limiter-dbfs` | the limiter (default -1) |
| `--json`, `--yaml` | the whole report as JSON, or only the configuration |

Exit status: **0** pass, **1** warn or critical, **2** refused or invalid, with one line on standard error.

```sh
python3 -m garage_audio.source_switching_hum_engine --list-presets
```

```text
Presets:
  mixed_spotify_turntable_tv         streaming, a turntable and the TV on one system
  pro_balanced_and_consumer_rca_rig  a balanced mixer with a limited output and a consumer CD player, on a +24 dBu interface
  ground_loop_60hz_shop_charger      a workbench PC on the outlet of the shop charger, 60 Hz ground loop
  noisy_wallwart_120hz_ripple        a phono preamp on a cheap wall-wart, 120 Hz ripple
  ground_loop_50hz_eu_garage         a CD player and a mixer on two circuits, 50 Hz ground loop
  led_dimmer_buzz_180hz              a phone dock next to an LED dimmer, 180 and 300 Hz buzz
  unsafe_positive_source_boost       a request to boost the turntable by 6 dB, which is refused
  unsafe_invalid_mains_hz            a mains frequency of 55 Hz, which is refused
```

### A mixer and a CD player

A balanced mixer whose output is limited to 14 dB of crest, and a consumer CD player, on an interface that takes +24 dBu:

```sh
python3 -m garage_audio.source_switching_hum_engine --preset pro_balanced_and_consumer_rca_rig
```

```text
Source switching and hum: PASS
  ADC clips at 24 dBu (12.277 V RMS), noise floor -108 dBFS
  source     nominal    peak  headroom    SNR    trim  aligned
  mixer       -20.00   -6.00      6.00   88.0  -11.78   -31.78
  cd player   -31.78  -17.78     17.78   76.2    0.00   -31.78
Configuration for mixer (print it with --yaml)
Findings:
  [pass] mixer: 6.00 dB of headroom.
  [pass] cd player: 17.78 dB of headroom.
  [pass] Every source is at -31.78 dBFS nominal after its trim: 0.0 dB of level jump.
  [pass] The DSP linter says pass: 0 violations, 0 warnings.
Read-only: nothing was changed and no sound was played. Never remove the protective earth of a mains plug to stop hum.
```

### Your own sources

A mixer at full professional level into a +18 dBu interface is too much:

```sh
python3 -m garage_audio.source_switching_hum_engine --source pro_balanced_plus4dbu,name=mixer --source consumer_rca_minus10dbv,name=phone,vrms=0.25
```

```text
Source switching and hum: CRITICAL
  ADC clips at 18 dBu (6.153 V RMS), noise floor -108 dBFS
  source  nominal    peak  headroom    SNR    trim  aligned
  mixer    -14.00    6.00     -6.00   94.0  -13.82   -27.82
  phone    -27.82  -13.82     13.82   80.2    0.00   -27.82
Configuration for mixer (print it with --yaml)
Findings:
  [critical] mixer: peaks are 6.00 dB above the clip point of the ADC.
  [pass] phone: 13.82 dB of headroom.
  [pass] Every source is at -27.82 dBFS nominal after its trim: 0.0 dB of level jump.
  [pass] The DSP linter says pass: 0 violations, 0 warnings.
What to do:
  - mixer: lower the output of the source, or use a pad, by at least 12.00 dB. A digital trim comes after the ADC and cannot undo clipping.
Read-only: nothing was changed and no sound was played. Never remove the protective earth of a mains plug to stop hum.
```

## Diagnosing hum

Connect the source, keep it silent, record the input and look at the spectrum. Read how far the peaks at 1, 2, 3 and 5 times the mains
frequency stand above the noise floor beside them, in dB. On a 60 Hz grid these are 60, 120, 180 and 300 Hz, on a 50 Hz grid 50, 100, 150 and 250 Hz.

| Diagnosis | Pattern | Usual cause | First fix |
|---|---|---|---|
| `ground_loop_hum` | f1 at least 10 dB, and not below f2 | two pieces of gear earthed at different places | balanced TRS or XLR, an isolation transformer in the audio line, one shared outlet strip |
| `power_supply_rectifier_ripple` | f2 at least 10 dB, and more than 3 dB above f1 | a worn or cheap wall-wart | a linear or clean supply |
| `dimmer_or_motor_buzz` | f3 or f5 at least 10 dB, and above f1 | LED dimmer, fluorescent light, motor, charger | another circuit, away from those loads |
| `unclassified_hum` | a peak of at least 10 dB, but none of the above | several causes at once | unplug the sources one by one |
| `no_significant_hum` | every peak below 10 dB | | |

If more than one pattern fits, the one with the highest peak of its own wins, and a tie goes to the upper row. The others are in `also_fits` in the JSON
report. The diagnosis says where to look first; it is no proof.

Why 60 Hz against 120 Hz: a ground loop carries the mains current itself, so its hum is at the mains frequency. A rectifier uses both half waves, so
what its worn capacitors let through is at twice that.

The [power and grounding advisor](power-grounding-advisor.md#diagnosing-hum) goes on from here, with the circuits and the earthing.

### A ground loop at 60 Hz

```sh
python3 -m garage_audio.source_switching_hum_engine --preset ground_loop_60hz_shop_charger
```

```text
Source switching and hum: WARN
  ADC clips at 18 dBu (6.153 V RMS), noise floor -108 dBFS
  source        nominal    peak  headroom    SNR    trim  aligned
  workbench pc   -25.78  -11.78     11.78   82.2    0.00   -25.78
  spotify        -14.00   -1.00      1.00   94.0  -11.78   -25.78
Hum: ground_loop_hum
  60 Hz +24 dB, 120 Hz +12 dB, 180 Hz +9 dB, 300 Hz +5 dB
Configuration for workbench pc (print it with --yaml)
  TEMPORARY notch at 60 Hz: -18 dB, Q 30
  TEMPORARY notch at 120 Hz: -12 dB, Q 30
Findings:
  [pass] workbench pc: 11.78 dB of headroom.
  [warn] spotify: digital peaks are 1.00 dB below full scale. They do not pass the ADC, so it cannot clip on them.
  [pass] Every source is at -25.78 dBFS nominal after its trim: 0.0 dB of level jump.
  [warn] Hum: the mains frequency itself dominates, which points to a ground loop.
  [pass] The DSP linter says pass: 0 violations, 0 warnings.
What to do:
  - spotify: never add digital gain to this source.
  - Connect the source with a balanced TRS or XLR cable where both ends have it.
  - Otherwise put an isolation transformer or a signal ground lift into the audio line. Never lift or remove the protective earth of a mains plug.
  - Feed the source, the interface and the amplifier from one shared outlet strip.
  - The hum notches are a TEMPORARY mitigation and also cut music there. Fix the cause and remove them.
Read-only: nothing was changed and no sound was played. Never remove the protective earth of a mains plug to stop hum.
```

### Ripple at 120 Hz

```sh
python3 -m garage_audio.source_switching_hum_engine --source turntable_phono_preamp,name=turntable --hum 8,26,6,4
```

```text
Source switching and hum: WARN
  ADC clips at 18 dBu (6.153 V RMS), noise floor -108 dBFS
  source     nominal    peak  headroom    SNR    trim  aligned
  turntable   -25.78   -9.78      9.78   82.2    0.00   -25.78
Hum: power_supply_rectifier_ripple
  60 Hz +8 dB, 120 Hz +26 dB, 180 Hz +6 dB, 300 Hz +4 dB
Configuration for turntable (print it with --yaml)
Findings:
  [pass] turntable: 9.78 dB of headroom.
  [pass] Every source is at -25.78 dBFS nominal after its trim: 0.0 dB of level jump.
  [warn] Hum: twice the mains frequency dominates, which points to ripple of a power supply.
  [pass] The DSP linter says pass: 0 violations, 0 warnings.
What to do:
  - Run the source from a battery or another supply for a moment: if the hum goes, the supply is the cause.
  - Replace the noisy wall-wart or switching supply by a linear or clean, regulated one.
Read-only: nothing was changed and no sound was played. Never remove the protective earth of a mains plug to stop hum.
```

## Temporary notches

`--hum-notches` adds a very narrow cut at f1 and f2, each only if its peak is at least 10 dB. It is as deep as the peak, at most 18 dB, with a Q of 30.

**This is a TEMPORARY mitigation.** The loop is still there, the notch also cuts bass notes at that frequency, and it leaves the harmonics above f2 alone.
Fix the wiring, measure again and remove it. A notch only works on hum that comes in through the capture input. Hum that enters after the DAC, in the
amplifier or its cable, is out of its reach, so a digital active source gets no notch.

```sh
python3 -m garage_audio.source_switching_hum_engine --preset noisy_wallwart_120hz_ripple --yaml
```

```yaml
# Cut-only trim for the source: turntable
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: "Alsa"
    channels: 2
    format: "S32_LE"
    device: "hw:CHANGE_ME_CAPTURE"
  playback:
    type: "Alsa"
    channels: 2
    format: "S32_LE"
    device: "hw:CHANGE_ME_PLAYBACK"
filters:
  source_trim:
    type: "Gain"
    parameters:
      gain: 0.0
  # TEMPORARY: remove this notch once the cause of the hum is fixed.
  TEMPORARY_hum_notch_120hz:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 120.0
      q: 30.0
      gain: -18.0
  limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
pipeline:
  - {"type": "Filter", "channels": [0, 1], "names": ["source_trim", "TEMPORARY_hum_notch_120hz", "limiter"]}
```

The configuration is for **one** source, the active one. Write one for each with `--active-source` and load the one that fits when you switch. Replace the
`CHANGE_ME` devices, and check the file with `camilladsp --check` before you load it. It has passed the [DSP linter](dsp-linter.md) with no violation
and no warning; the result is under `lint` in the JSON report.

## Safety bounds

Values outside these are refused with exit status 2.

| What | Bound |
|---|---|
| Digital gain: trims, requested gains, notches | 0 dB or less |
| Limiter, always the last filter of every output | -12 to -0.1 dBFS |
| Notch Q | 12 to 100 |
| Notch gain | -24 to 0 dB |
| Shelves | not accepted |
| Mains frequency | exactly 50 or 60 Hz |
| Sources | 1 to 16, each of a known kind and with its own name |
| Volts | above 0 |
| Every number | finite |

```sh
python3 -m garage_audio.source_switching_hum_engine --preset unsafe_positive_source_boost
```

```text
error: positive_gain: source 2 requested_gain_db: only cuts are allowed, 0 dB or less
```

## From Python

```python
from garage_audio import source_switching_hum_engine as engine

report = engine.analyze([{'kind': 'digital_stream', 'name': 'spotify'},
                         {'kind': 'consumer_rca_minus10dbv', 'name': 'cd player', 'dbv': -8.0}],
                        hum=(24, 12, 9, 5), notches=True)
print(report['status'], [(row['name'], row['trim_db']) for row in report['sources']])
```

A refusal raises `SourceSwitchingHumError` with a stable `code`, such as `positive_gain`, `invalid_mains_hz`, `empty_sources`, `unknown_source_kind`,
`non_positive_vrms`, `limiter_out_of_bounds`, `unsafe_q` or `non_finite_number`.

See also the [gain staging planner](gain-staging.md), for the way from the DAC to the amplifier, and the
[analog input advisor](analog-input-advisor.md).
