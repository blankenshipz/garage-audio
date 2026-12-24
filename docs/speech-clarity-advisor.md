# Speech clarity advisor

A voice that is clear in the living room can turn to mush in a garage. Bare concrete makes every syllable ring into the next one, and a dust
collector covers the rest. The speech clarity advisor estimates how well speech can be followed for one room, one speaker, one listener and
one noise. It says whether the room, the distance or the noise is the problem, and suggests a voice EQ that only cuts. The code is in
`garage_audio/speech_clarity_advisor.py` (standard library only) and is used [from Python](#quickstart) or as a
[command](#command-line).

It is read-only: it opens no file or device, does not use the network, records and plays nothing, writes nothing and applies nothing. Every
report is marked `"applied": false` and `"live_sound_changed": false`.

**It is no measurement.** The STI here is a proxy, calculated from the values you type in. It is no certified measurement after IEC 60268-16.
Read the [limitations](#limitations) first. To find out how long your room rings, see [room decay](room-decay.md). For the noise itself, see
the [noise floor advisor](noise-floor-advisor.md). To write an advisor of your own, see
[Contribute an advisor](guides/contributing-advisors.md).

## Safety

- **Never use it for alarm or evacuation systems.** Those need certified equipment, a qualified designer and a real measurement.
- **Do not drown out tools with speakers.** The advisor never tells you to turn up if that takes the speech to 85 dBA or more.
- **The total level counts for your ears**, so the direct sound plus the reverberation of the room. From 85 dBA in total the report warns,
  and from 95 dBA it fails. See [Speech level](#speech-level).
- **Wear hearing protection near loud tools**, also while you listen to something.
- **Keep warnings independent of the speakers.** A person with ear muffs next to a saw may not hear an intercom, whatever the numbers say.
- **An open microphone near a speaker can feed back** and get very loud at once. Start with the level all the way down.

## Functions

| Function | What it does |
|---|---|
| `audit_speech_clarity(...)` | Judges the whole situation and returns the [report](#report). Most people only need this |
| `room_volume(length_m, width_m, height_m)` | The volume of a rectangular room in m³ |
| `critical_distance(volume_m3, rt60_s, q)` | The distance in m at which direct and reverberant sound are equally loud |
| `direct_to_reverberant_ratio(critical_distance_m, distance_m)` | The DRR in dB |
| `modulation_transfer(modulation_hz, rt60_s, snr_db, drr_db=None)` | How much of one modulation frequency is left, 0 to 1 |
| `compute_sti(rt60_s, snr_db, drr_db=None)` | The STI proxy, 0 to 1 |
| `rate_sti(sti)` | The [rating](#ratings) of an STI |
| `compute_d50(rt60_s, drr_db)` | The D50 in percent |
| `plan_speech_level(ambient_dba, target_snr_db=15.0, distance_m=1.0)` | The speech level that is needed over a noise |
| `recommend_speech_eq(rt60_s, mode='podcast', harsh_highs=False)` | The [voice EQ](#voice-eq) |
| `assert_cut_only(filters)` | Returns CamillaDSP filters unchanged, or raises if one could boost or is outside the safety bounds |
| `speaker_q(preset)`, `noise_level(preset)`, `list_presets()` | The [presets](#presets) |
| `error_payload(error)` | Turns a refusal into `{"code", "message"}` |
| `main(argv)` | The [command line](#command-line) |

## Quickstart

Run the examples from the root of the checkout, the Python ones with `PYTHONPATH=. python3 -B`. The block after each example is its output.
All rooms are made up.

```python
from garage_audio import speech_clarity_advisor as advisor

report = advisor.audit_speech_clarity(
    length_m=6, width_m=6, height_m=3, rt60_s=1.2, distance_m=2, speaker='coaxial_monitor', noise='hvac_fan')
print(report['status'], report['sti'], report['iec_rating'])
print('critical distance', report['critical_distance_m'], 'm, DRR', report['drr_db'], 'dB, D50', report['d50_pct'], '%')
for check in report['checks']:
    print(check['name'], check['status'])
for text in report['recommendations']:
    print('*', text)
```

```text
warn 0.541647 fair
critical distance 1.26817 m, DRR -3.957051 dB, D50 59.865957 %
intelligibility warn
signal_to_noise pass
playback_level pass
early_energy pass
geometry pass
* Add about 15 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 1.20 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
* The listener is at 2.00 m, outside the critical distance of 1.27 m. Move the speaker or the listener closer, or add a second speaker near the listener.
* Use a more directional speaker, such as a horn, and point it at the listener. Q 12 instead of 5.5 raises the direct-to-reverberant ratio by 3.4 dB.
```

The noise is no problem here; the room is. It rings for 1.2 s, and the listener sits outside the critical distance, so most of what arrives is
reverberation. Turning up does not help, because the reverberation gets louder too.

The functions can be used on their own:

```python
from garage_audio import speech_clarity_advisor as advisor

volume = advisor.room_volume(6, 6, 3)
for name, q in advisor.list_presets()['speakers'].items():
    critical = advisor.critical_distance(volume, 1.2, q)
    drr = advisor.direct_to_reverberant_ratio(critical, 2)
    print(f'{name}: d_c {critical:.2f} m, DRR {drr:+.1f} dB, D50 {advisor.compute_d50(1.2, drr):.1f} %, '
          f'STI {advisor.compute_sti(1.2, 20):.3f}, with direct sound {advisor.compute_sti(1.2, 20, drr):.3f}')

plan = advisor.plan_speech_level(62, target_snr_db=10, distance_m=3)
print(plan['status'], plan['required_spl_dba'], 'dBA at the listener,', round(plan['required_level_1m_dba'], 1), 'dBA at 1 m')
```

```text
bookshelf_wide: d_c 0.76 m, DRR -8.4 dB, D50 50.9 %, STI 0.540, with direct sound 0.553
in_ceiling: d_c 1.01 m, DRR -5.9 dB, D50 55.2 %, STI 0.540, with direct sound 0.569
coaxial_monitor: d_c 1.27 m, DRR -4.0 dB, D50 59.9 %, STI 0.540, with direct sound 0.590
horn_pa: d_c 1.87 m, DRR -0.6 dB, D50 70.0 %, STI 0.540, with direct sound 0.643
pass 72.0 dBA at the listener, 81.5 dBA at 1 m
```

## Command line

```sh
python3 -m garage_audio.speech_clarity_advisor --rt60 0.5 --distance 1 --length 6 --width 6 --height 3
```

```text
Speech clarity: PASS
  STI (proxy)        0.736  good
  with direct sound  0.814  excellent
  D50                89.5 %
  Critical distance  1.18 m
  DRR                +1.5 dB
  SNR                +40.0 dB
  Direct speech      75.0 dBA at the listener
  Total speech       77.3 dBA at the listener (direct + reverberant)
  Required speech    50.0 dBA at the listener
Checks:
  [pass] intelligibility: The estimated STI is 0.736, rated good.
  [pass] signal_to_noise: The speech is 40.0 dB above the noise; the target is 15 dB.
  [pass] playback_level: The target needs 50.0 dBA at the listener.
  [pass] early_energy: 89.5 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 80 Hz, Q 0.7071
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
```

| Option | Python name | Meaning |
|---|---|---|
| `--rt60` | `rt60_s` | Midband RT60 in s, required |
| `--distance` | `distance_m` | From the speaker to the listener in m, required |
| `--volume` | `volume_m3` | Volume of the room in m³ |
| `--length`, `--width`, `--height` | `length_m`, `width_m`, `height_m` | Sides of the room in m, all three, instead of `--volume` |
| `--speaker` | `speaker` | A [speaker preset](#speakers), default `bookshelf_wide` |
| `--q` | `q` | The directivity factor, instead of `--speaker` |
| `--noise` | `noise` | A [noise preset](#workshop-noise), default `quiet_garage` |
| `--ambient` | `ambient_dba` | The noise at the listener in dBA, instead of `--noise` |
| `--speech-level-1m` | `speech_level_1m_dba` | Speech at 1 m from the speaker in dBA, default 75 |
| `--speech-spl` | `speech_spl_dba` | Speech measured at the listener in dBA, room included, instead of the level at 1 m |
| `--snr` | `snr_db` | Speech over noise at the listener in dB, room included, instead of a speech level |
| `--target-snr` | `target_snr_db` | The wanted speech over noise in dB, default 15 |
| `--mode` | `mode` | `podcast`, `sports` or `pa`, default `podcast`. Only changes the EQ |
| `--harsh-highs` | `harsh_highs` | Also cut sibilance and hiss |
| `--json` | | Print the whole [report](#report) as JSON |
| `--list-presets` | | Print the presets and exit |

`--list-presets` works together with `--json`:

```sh
python3 -m garage_audio.speech_clarity_advisor --list-presets
```

```text
Speakers (Q):
  bookshelf_wide   2
  in_ceiling       3.5
  coaxial_monitor  5.5
  horn_pa          12
Noises:
  quiet_garage     35 dBA
  hvac_fan         48 dBA
  rain_metal_roof  62 dBA
  dust_collector   72 dBA
  shop_vac         78 dBA
  air_compressor   82 dBA
Modes (high-pass):
  podcast          80 Hz
  sports           100 Hz
  pa               120 Hz
```

| Exit status | Meaning |
|---|---|
| 0 | `pass` or `warn`, and for `--list-presets` |
| 1 | `fail`: speech that cannot be followed, or that is a hazard to hearing |
| 2 | A [refused value](#input-limits-and-errors) or wrong arguments |

**A `warn` also exits with 0.** To stop on warnings too, look at `status` in the JSON report:

```sh
python3 -m garage_audio.speech_clarity_advisor --volume 108 --rt60 1.2 --distance 2 --json | python3 -c 'import json, sys; print(json.load(sys.stdin)["status"])'
python3 -m garage_audio.speech_clarity_advisor --volume 108 --rt60 1.2 --distance 2 --snr -5 > report.txt; echo "exit $?"
python3 -m garage_audio.speech_clarity_advisor --volume 108 --rt60 0 --distance 2; echo "exit $?"
```

```text
warn
exit 1
error: rt60_s: must be a finite number from 0.05 to 20 s
exit 2
```

## Formulas

### Direct and reverberant sound

```text
d_c = 0.057 * sqrt(Q * V / RT60)        critical distance in m, V in m^3, RT60 in s
DRR = 20 * log10(d_c / d)               direct-to-reverberant ratio in dB, at the distance d in m
```

At the critical distance the direct sound of the speaker and the reverberation of the room are equally loud, and the DRR is 0 dB. Closer, the
speaker wins; farther away, the room does. Each doubling of the distance costs 6 dB. Four times the Q, or a quarter of the RT60, doubles the
critical distance.

Q is how much a speaker concentrates the sound on its axis. The numbers are for a listener on that axis. Off the axis the DRR is lower.

### STI proxy

```text
x    = 2 * pi * F * RT60 / 13.8
m(F) = 1 / sqrt(1 + x^2)  *  1 / (1 + 10^(-SNR / 10))
aSNR = 10 * log10(m / (1 - m)), limited to -15 to +15 dB
STI  = (mean aSNR + 15) / 30, limited to 0 to 1
```

Speech is a sound whose loudness goes up and down a few times per second. `m(F)` is how much of that movement is left at the listener: the
first factor is what the reverberation blurs, the second what the noise fills up. The mean is over 14 modulation frequencies `F` from 0.63 to
12.5 Hz. This follows Houtgast and Steeneken.

`sti` counts all sound as reverberant. That is cautious for a listener near the speaker, and **the Q of the speaker does not change it.**
`sti_with_direct_sound` counts the direct sound too, with the first factor

```text
g = 10^(DRR / 10)
abs(g + 1 / (1 + j * x)) / (g + 1)
```

It is never lower than `sti`. **The status is judged by the cautious `sti`.** Near the speaker, look at both. If they are far apart, the
speaker is close enough to beat the room.

A longer RT60 or a louder noise lowers both. So does a longer distance, if you state the speech at 1 m. If you state it at the listener with
`speech_spl_dba` or `snr_db`, the distance only changes `sti_with_direct_sound`.

**Octave bands:** in Python `snr_db` can also be a dict from octave band to SNR. The bands 125, 250, 500, 1000, 2000, 4000 and 8000 Hz are
weighted 0.13, 0.14, 0.11, 0.12, 0.19, 0.17 and 0.14. Bands that you leave out are not counted, and the other weights are scaled up. The STI
uses each band, and everything else the weighted mean.

```python
from garage_audio import speech_clarity_advisor as advisor

rumble = {125: 0, 250: 5, 500: 15, 1000: 20, 2000: 20, 4000: 20, 8000: 20}
hiss = {125: 20, 250: 20, 500: 20, 1000: 15, 2000: 5, 4000: 0, 8000: 0}
for name, snr in (('rumble', rumble), ('hiss', hiss)):
    report = advisor.audit_speech_clarity(volume_m3=108, rt60_s=0.5, distance_m=1, snr_db=snr)
    print(name, report['snr_db'], 'dB', report['sti'], report['iec_rating'])
```

```text
rumble 14.75 dB 0.65949 good
hiss 10.35 dB 0.595603 fair
```

### Ratings

| STI | `iec_rating` | Status |
|---|---|---|
| Below 0.30 | `bad` | `fail` |
| 0.30 to below 0.45 | `poor` | `warn` |
| 0.45 to below 0.60 | `fair` | `warn` |
| 0.60 to below 0.75 | `good` | `pass` |
| 0.75 and above | `excellent` | `pass` |

These are the bands of IEC 60268-16. A value exactly on a boundary has the better rating.

### D50

```text
direct = 10^(DRR / 10)
late   = exp(-13.8 * 0.05 / RT60)
D50    = 100 * (direct + 1 - late) / (direct + 1)
```

D50 is the share of the energy that arrives within the first 50 ms. The ear adds that part to the voice; what comes later blurs it. Below
50 % warns.

### Speech level

```text
direct speech      = level at 1 m - 20 * log10(d)
reverberant speech = direct speech - DRR
total speech       = direct speech + 10 * log10(1 + 10^(-DRR / 10))
SNR                = direct speech - noise
required speech    = noise + target SNR
```

The total is the energy sum of the direct sound and the reverberant field. At the critical distance it is 3 dB above the direct sound. Far
outside, the room is nearly all of it: at a DRR of -12 dB the total is 12.3 dB above the direct sound.

If you state the speech at the listener, with `speech_spl_dba` or `snr_db`, that level already contains the room. It is the total itself,
and nothing is added. `total_speech_source` in the [report](#report) says which of the two it was.

- **The target is 15 dB over the noise** unless you give another one. 10 to 15 dB is recommended, and below 10 dB the report says that the
  target is low.
  A target that is missed by less than 0.05 dB counts as reached.
- **For the SNR and the STI only the direct sound counts**, if you state the level at 1 m. That is cautious, because reverberation
  adds level but little clarity.
- **For your ears the total counts.** Leaving out the room would not be cautious there.

| Total speech at the listener | `playback_level` | Exit status from this check |
|---|---|---|
| Below 85 dBA | `pass` | 0 |
| 85 to below 95 dBA | `warn`: tiring and, over hours, harmful | 0 |
| 95 dBA and above | `fail`: a hazard to hearing | 1 |

A required speech level above 85 dBA warns too, however quiet the speech is now. With a target of 15 dB, that is any noise above 70 dBA.

**When the advice is to raise the speech:** only if the total at the listener then stays below 85 dBA. If you state the level at 1 m, that
one has to stay below 85 dBA too, for anyone near the speaker. Otherwise the advice is less noise, a shorter distance, absorption or a more
directional speaker, and never to turn up.

## Presets

### Speakers

| `speaker` | Q | What it stands for |
|---|---|---|
| `bookshelf_wide` | 2 | A bookshelf speaker with wide dispersion, the default |
| `in_ceiling` | 3.5 | A speaker built into the ceiling |
| `coaxial_monitor` | 5.5 | A coaxial monitor |
| `horn_pa` | 12 | A PA speaker with a horn |

These are typical midband values. If the data sheet of your speaker states Q, give that as `q`. If it states the directivity index DI in dB,
Q is `10^(DI / 10)`.

### Workshop noise

The last two columns are the level plus 10 and 15 dB:

| `noise` | Level | Speech needed for +10 dB | Speech needed for +15 dB |
|---|---|---|---|
| `quiet_garage` | 35 dBA | 45 dBA | 50 dBA |
| `hvac_fan` | 48 dBA | 58 dBA | 63 dBA |
| `rain_metal_roof` | 62 dBA | 72 dBA | 77 dBA |
| `dust_collector` | 72 dBA | 82 dBA | 87 dBA, warns |
| `shop_vac` | 78 dBA | 88 dBA, warns | 93 dBA, warns |
| `air_compressor` | 82 dBA | 92 dBA, warns | 97 dBA, warns |

They are typical values, and many machines are louder. A sound level meter at the place of the listener is better: give its reading as
`ambient_dba`.

## Voice EQ

`eq` in the report, or `recommend_speech_eq` on its own, gives up to three filters. **None of them ever boosts.**

| Filter | When | Setting |
|---|---|---|
| `speech_highpass` | Always | Second-order high-pass at 80 Hz (`podcast`), 100 Hz (`sports`) or 120 Hz (`pa`). 20 Hz higher if RT60 is above 0.8 s, but never above 120 Hz |
| `speech_mud_cut` | RT60 above 0.6 s | Peaking cut at 250 Hz (`podcast`) or 300 Hz, Q 1. 1 dB, plus 3 dB per second of RT60 above 0.6 s, at most 4 dB |
| `speech_harshness_cut` | Only with `harsh_highs` | High shelf of -3 dB at 10 kHz |

The advisor cannot hear sibilance, so the high shelf comes only if you ask for it.

| Field of `eq` | Meaning |
|---|---|
| `mode` | The mode it was made for |
| `cut_only`, `max_gain_db` | Always `true` and 0 |
| `filters`, `names` | CamillaDSP filters by name, and their order for the pipeline |
| `reasons` | Why each filter is there, by name |
| `correction` | The cuts without the high-pass, in the form that a Garage Audio [correction](audio-configuration.md) takes for one main speaker |
| `notes` | How to use it |

Every filter is inside the speaker safety bounds of `garage_audio/audio_config.py`. `assert_cut_only` checks your own filters against them:
gains from -12 to 0 dB, and only high-pass, peaking and high-shelf biquads.

### A voice mode for CamillaDSP

This is for a CamillaDSP that you run yourself. The example puts the filters into a small stereo configuration with a limiter at the end, and
has the [DSP linter](dsp-linter.md) check it:

```python
import json
from garage_audio import dsp_linter
from garage_audio import speech_clarity_advisor as advisor

eq = advisor.recommend_speech_eq(1.1, mode='sports', harsh_highs=True)
config = {
    'devices': {'samplerate': 48000},
    'filters': {**eq['filters'], 'limit': {'type': 'Limiter', 'parameters': {'clip_limit': -1.0, 'soft_clip': False}}},
    'pipeline': [{'type': 'Filter', 'channels': [0, 1], 'names': [*eq['names'], 'limit']}],
}
print(json.dumps(eq['filters'], indent=2))
print(json.dumps(config['pipeline']))
report = dsp_linter.lint_dsp_config(config)
print(report['verdict'], report['warnings'], report['violations'])
```

```text
{
  "speech_highpass": {
    "type": "Biquad",
    "parameters": {
      "type": "Highpass",
      "freq": 120.0,
      "q": 0.7071067811865476
    }
  },
  "speech_mud_cut": {
    "type": "Biquad",
    "parameters": {
      "type": "Peaking",
      "freq": 300.0,
      "q": 1.0,
      "gain": -2.5
    }
  },
  "speech_harshness_cut": {
    "type": "Biquad",
    "parameters": {
      "type": "Highshelf",
      "freq": 10000.0,
      "q": 0.7071,
      "gain": -3.0
    }
  }
}
[{"type": "Filter", "channels": [0, 1], "names": ["speech_highpass", "speech_mud_cut", "speech_harshness_cut", "limit"]}]
pass [] []
```

`devices` still needs your own capture and playback devices.

- **Make a second configuration for speech** and switch to it, instead of changing the one for music. The high-pass and the cuts make music
  thin.
- **Keep the limiter last** on every output, and keep any higher high-pass that protects a speaker.
- **With a subwoofer, put the high-pass before the crossover.** Otherwise the subwoofer goes on booming.
- **If the voice is dull, cut less.** Do not boost the highs: that costs headroom and makes sibilance and feedback worse. The way to more
  presence is less mud and less distance.
- **EQ does not shorten the reverberation.** It only feeds less energy to the range that rings most. Absorption and distance do the real work.
- **Turn the volume down before you switch**, and compare at the same loudness.

## Garage use cases

### A podcast at the workbench

A small coaxial monitor stands 0.6 m away in a two-car garage that rings for 0.9 s. A fan runs, and the "s" sounds are sharp:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 6 --width 6 --height 3 --rt60 0.9 --distance 0.6 --speaker coaxial_monitor --noise hvac_fan --harsh-highs
```

```text
Speech clarity: PASS
  STI (proxy)        0.612  good
  with direct sound  0.876  excellent
  D50                93.3 %
  Critical distance  1.46 m
  DRR                +7.7 dB
  SNR                +31.4 dB
  Direct speech      79.4 dBA at the listener
  Total speech       80.1 dBA at the listener (direct + reverberant)
  Required speech    63.0 dBA at the listener
Checks:
  [pass] intelligibility: The estimated STI is 0.612, rated good.
  [pass] signal_to_noise: The speech is 31.4 dB above the noise; the target is 15 dB.
  [pass] playback_level: The target needs 63.0 dBA at the listener.
  [pass] early_energy: 93.3 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 100 Hz, Q 0.7071
  speech_mud_cut: Peaking 250 Hz, Q 1, -1.9 dB
  speech_harshness_cut: Highshelf 10000 Hz, Q 0.7071, -3 dB
Recommendations:
  - Add about 10 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 0.90 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
```

The room is too live, and still it passes. The listener sits well inside the critical distance of 1.46 m, so the voice reaches the ear before
the room can blur it. **For one person at a bench, a small speaker nearby beats a large one at the other end.** It can also play quietly: the
target only needs 63 dBA. The absorption is a bonus that helps the rest of the garage.

### The game with friends

Rain drums on a metal roof, and the TV speakers hang 4 m from the chairs:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 7 --width 6 --height 3 --rt60 1.1 --distance 4 --noise rain_metal_roof --mode sports
```

```text
Speech clarity: WARN
  STI (proxy)        0.370  poor
  with direct sound  0.372  poor
  D50                49.0 %
  Critical distance  0.86 m
  DRR                -13.3 dB
  SNR                +1.0 dB
  Direct speech      63.0 dBA at the listener
  Total speech       76.5 dBA at the listener (direct + reverberant)
  Required speech    77.0 dBA at the listener
Checks:
  [warn] intelligibility: The estimated STI is 0.370, rated poor.
  [warn] signal_to_noise: The speech is 1.0 dB above the noise; the target is 15 dB.
  [pass] playback_level: The target needs 77.0 dBA at the listener.
  [warn] early_energy: 49.0 % of the energy arrives within 50 ms (D50); at least 50 % is recommended.
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 120 Hz, Q 0.7071
  speech_mud_cut: Peaking 300 Hz, Q 1, -2.5 dB
Recommendations:
  - Add about 16 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 1.10 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
  - Reduce the noise by 14.0 dB at its source, or move the speaker and the listener closer together, or add absorption, which lowers the reverberant level. More level is no way out: the total speech level at the listener would be 90.5 dBA, and it takes 89.0 dBA at 1 m, which is too loud for anyone near the speaker.
  - The listener is at 4.00 m, outside the critical distance of 0.86 m. Move the speaker or the listener closer, or add a second speaker near the listener.
  - Use a more directional speaker, such as a horn, and point it at the listener. Q 12 instead of 2 raises the direct-to-reverberant ratio by 7.8 dB.
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
```

The commentary drowns twice, in the rain and in the room. Turning up alone would take 89 dBA at 1 m, too loud for whoever sits in front, and
the room would make it 90.5 dBA in total at the chairs. So change three things: the panels, a more directional speaker 1.5 m from the
chairs, and only then 81 dBA at 1 m instead of 75.

```sh
python3 -m garage_audio.speech_clarity_advisor --length 7 --width 6 --height 3 --rt60 0.6 --distance 1.5 --speaker coaxial_monitor --noise rain_metal_roof --speech-level-1m 81 --mode sports
```

```text
Speech clarity: PASS
  STI (proxy)        0.670  good
  with direct sound  0.768  excellent
  D50                88.1 %
  Critical distance  1.94 m
  DRR                +2.2 dB
  SNR                +15.5 dB
  Direct speech      77.5 dBA at the listener
  Total speech       79.5 dBA at the listener (direct + reverberant)
  Required speech    77.0 dBA at the listener
Checks:
  [pass] intelligibility: The estimated STI is 0.670, rated good.
  [pass] signal_to_noise: The speech is 15.5 dB above the noise; the target is 15 dB.
  [pass] playback_level: The target needs 77.0 dBA at the listener.
  [pass] early_energy: 88.1 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 100 Hz, Q 0.7071
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
```

**Two smaller speakers near the chairs do more than one loud one at the TV.** The advisor looks at one listener and one speaker, so run it for
the seat that is farthest from its speaker. The seats next to a speaker get more level: check that nobody sits in front of one. If the speakers
are fed separately from the TV, check the [lip-sync](latency-codec-advisor.md#lip-sync) too.

### An intercom over the dust collector

A horn hangs 6 m from the bench in a larger shop, and plays at a loud 95 dBA at 1 m:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 10 --width 8 --height 4 --rt60 1.4 --distance 6 --speaker horn_pa --noise dust_collector --speech-level-1m 95 --mode pa
```

```text
Speech clarity: WARN
  STI (proxy)        0.447  poor
  with direct sound  0.477  fair
  D50                51.0 %
  Critical distance  2.99 m
  DRR                -6.1 dB
  SNR                +7.4 dB
  Direct speech      79.4 dBA at the listener
  Total speech       86.5 dBA at the listener (direct + reverberant)
  Required speech    87.0 dBA at the listener
Checks:
  [warn] intelligibility: The estimated STI is 0.447, rated poor.
  [warn] signal_to_noise: The speech is 7.4 dB above the noise; the target is 15 dB.
  [warn] playback_level: The total speech level at the listener is 86.5 dBA (direct + reverberant; the direct sound alone is 79.4 dBA). From 85 dBA it is tiring and, over hours, harmful. The target needs 87.0 dBA at the listener, above the 85 dBA at which listening gets tiring and, over hours, harmful.
  [pass] early_energy: 51.0 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 120 Hz, Q 0.7071
  speech_mud_cut: Peaking 300 Hz, Q 1, -3.4 dB
Recommendations:
  - Add about 50 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 1.40 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
  - Do not turn up to 87.0 dBA. Reduce the noise at its source to at most 70.0 dBA at the listener: switch the machine off while you listen, move it to another room or into a ventilated enclosure, or put it on a remote switch.
  - Move the speaker closer to the listener, so that it can play at a lower level for everyone else.
  - Use a more directional speaker that points at the listener and away from walls and microphones.
  - If the noise has to stay, wear hearing protection, with a headset for speech.
  - Turn down the speech to less than 85 dBA in total at the listener. To still follow it, reduce the noise, move the speaker and the listener closer together, or add absorption. Wear hearing protection for as long as it is this loud.
  - The listener is at 6.00 m, outside the critical distance of 2.99 m. Move the speaker or the listener closer, or add a second speaker near the listener.
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
```

Even the horn is not enough, and the target would need 87 dBA at the bench. The direct sound is only 79.4 dBA there, but with the room it is
86.5 dBA in total, which already warns. **The fix is not a bigger amplifier.** With the wide default
speaker at its default level, the same shop fails:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 10 --width 8 --height 4 --rt60 1.4 --distance 6 --noise dust_collector --mode pa --json > report.json; echo "exit $?"
python3 -c 'import json; r = json.load(open("report.json")); print(r["sti"], r["iec_rating"], r["snr_db"], "dB"); print("\n".join(r["violations"]))'
```

```text
exit 1
0.01916 bad -12.563025 dB
The estimated STI is 0.019, rated bad.
The speech is 12.6 dB below the noise; the target is 15 dB.
```

Now the collector stands in a ventilated enclosure, and a meter at the bench reads 60 dBA. Panels bring the RT60 down to 0.7 s, and the horn
hangs 3 m away and plays 10 dB quieter:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 10 --width 8 --height 4 --rt60 0.7 --distance 3 --speaker horn_pa --ambient 60 --speech-level-1m 85 --mode pa
```

```text
Speech clarity: PASS
  STI (proxy)        0.639  good
  with direct sound  0.762  excellent
  D50                87.5 %
  Critical distance  4.22 m
  DRR                +3.0 dB
  SNR                +15.5 dB
  Direct speech      75.5 dBA at the listener
  Total speech       77.2 dBA at the listener (direct + reverberant)
  Required speech    75.0 dBA at the listener
Checks:
  [pass] intelligibility: The estimated STI is 0.639, rated good.
  [pass] signal_to_noise: The speech is 15.5 dB above the noise; the target is 15 dB.
  [pass] playback_level: The target needs 75.0 dBA at the listener.
  [pass] early_energy: 87.5 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 120 Hz, Q 0.7071
  speech_mud_cut: Peaking 300 Hz, Q 1, -1.3 dB
Recommendations:
  - Add about 13 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 0.70 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
```

- **Quiet the machine first.** Every dB less noise is a dB less that the speaker has to play. An enclosure needs ventilation, because motors
  overheat; follow the instructions of the maker.
- **A switch is the cheapest fix.** Stop the collector for the announcement, or have the intercom flash a light so that somebody stops it.
- **With ear muffs on, use a headset** made for that, not a louder speaker.
- **Do not rely on it for emergencies.** See [Safety](#safety).

### A horn down a long bay

A horn plays 106 dBA at 1 m to somebody at the other end of a narrow bay, 12 m away. Nothing else runs:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 12 --width 4 --height 2.5 --rt60 0.5 --distance 12 --speaker horn_pa --speech-level-1m 106 --mode pa; echo "exit $?"
```

```text
Speech clarity: FAIL
  STI (proxy)        0.736  good
  with direct sound  0.737  good
  D50                76.4 %
  Critical distance  3.06 m
  DRR                -11.9 dB
  SNR                +49.4 dB
  Direct speech      84.4 dBA at the listener
  Total speech       96.6 dBA at the listener (direct + reverberant)
  Required speech    50.0 dBA at the listener
Checks:
  [pass] intelligibility: The estimated STI is 0.736, rated good.
  [pass] signal_to_noise: The speech is 49.4 dB above the noise; the target is 15 dB.
  [fail] playback_level: The total speech level at the listener is 96.6 dBA (direct + reverberant; the direct sound alone is 84.4 dBA). From 95 dBA it is a hazard to hearing.
  [pass] early_energy: 76.4 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 120 Hz, Q 0.7071
Recommendations:
  - Turn down the speech to less than 85 dBA in total at the listener. To still follow it, reduce the noise, move the speaker and the listener closer together, or add absorption. Wear hearing protection for as long as it is this loud. 50.0 dBA of direct sound reaches the target.
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
exit 1
```

**Every word is clear, and it still fails.** The direct sound is 84.4 dBA, which looks just about fine. But the listener is far outside the
critical distance, so the room adds 12.2 dB, and 96.6 dBA reach the ears. In the quiet bay 50 dBA of direct sound is enough, so turn it
down.

## Report

| Field | Meaning |
|---|---|
| `schema_version`, `kind` | 1 and `speech_clarity_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `status`, `verdict` | `pass`, `warn` or `fail`. Both are the same |
| `ok` | `false` only if the status is `fail` |
| `sti`, `iec_rating` | The cautious STI proxy, which is judged, and its [rating](#ratings) |
| `sti_with_direct_sound`, `iec_rating_with_direct_sound` | The same with the direct sound. Only reported |
| `d50_pct` | The D50 in percent |
| `critical_distance_m`, `drr_db` | See [Formulas](#direct-and-reverberant-sound) |
| `snr_db`, `speech_spl_dba` | The speech at the listener, over the noise and as a level: the direct sound, or the level that you stated there |
| `total_speech_spl_dba` | The speech at the listener with the room, which is judged for loudness. See [Speech level](#speech-level) |
| `reverberant_speech_spl_dba` | The part of the total that comes from the room. For a stated level it is the share that follows from the DRR |
| `total_speech_source` | `direct_plus_reverberant` if it was calculated from the level at 1 m, `stated_at_listener` if you stated `speech_spl_dba` or `snr_db` |
| `required_spl_dba`, `required_level_1m_dba` | The speech that the target needs, at the listener and at 1 m from the speaker |
| `inputs` | The values used, with the defaults. `speaker` or `noise` is `null` if you gave a number instead. `speech_source` names the field that the speech level came from |
| `eq` | The [voice EQ](#voice-eq) |
| `checks` | Each with `name`, `status` and `message` |
| `issues` | Every check that warns or fails, with `check`, `severity`, `message` and `recommendation` |
| `recommendations` | What to do, the advice for failures first. A `pass` can have some too |
| `warnings`, `violations` | The messages that warn or fail |
| `safety_note` | What the report is not |

Calculated values are rounded to 6 decimals and judged as reported.

### Status rules

| Check | Fails | Warns |
|---|---|---|
| `intelligibility` | `sti` below 0.30 | `sti` below 0.60 |
| `signal_to_noise` | The speech is below the noise | The speech misses the target by 0.05 dB or more |
| `playback_level` | The total speech is 95 dBA or more at the listener | The total speech is 85 dBA or more, or the required speech is above 85 dBA |
| `early_energy` | | D50 below 50 % |
| `geometry` | | The distance is longer than the diagonal of the room. Only checked if you give the three sides |

The worst check decides the status. Exactly at a limit, the milder one holds: speech as loud as the noise warns, and a required level of
exactly 85 dBA passes. **The total speech level is the exception:** exactly 85 dBA warns, and exactly 95 dBA fails.

## Input limits and errors

All limits are inclusive:

| Value | From | To |
|---|---|---|
| `length_m`, `width_m`, `height_m` | 0.5 m | 200 m |
| `volume_m3`, also if calculated from the sides | 1 m³ | 100000 m³ |
| `rt60_s` | 0.05 s | 20 s |
| `q` | 0.1 | 100 |
| `distance_m` | 0.1 m | 200 m |
| `ambient_dba`, `speech_level_1m_dba`, `speech_spl_dba` | 0 dBA | 140 dBA |
| `snr_db`, also each octave band | -60 dB | 100 dB |
| `target_snr_db` | 0 dB | 30 dB |

Whatever is invalid raises `SpeechClarityAdvisorError`, a `ValueError` with a `message` and a `code`. The message starts with the name of the
value.

| `code` | When |
|---|---|
| `invalid_argument` | A wrong type, NaN, an infinity, a value outside the table, or an unknown preset or mode |
| `missing_field` | `rt60_s`, `distance_m`, the volume or one of the sides is missing |
| `conflict` | Two values that exclude each other: `volume_m3` and a side, `speaker` and `q`, `noise` and `ambient_dba`, or two of the speech levels |
| `unsafe_filter` | Only from `assert_cut_only`: a filter that boosts, is outside the bounds or is of another type |

`True` and `"2"` are not numbers, and `1` is not `True`. Names have to be written exactly as in the tables.

```python
from garage_audio import speech_clarity_advisor as advisor

room = {'volume_m3': 108, 'rt60_s': 0.8, 'distance_m': 2}
for change in ({'rt60_s': float('nan')}, {'distance_m': True}, {'q': 0}, {'noise': 'leaf_blower'}, {'rt60_s': None},
               {'speaker': 'horn_pa', 'q': 10}):
    try:
        advisor.audit_speech_clarity(**{**room, **change})
    except advisor.SpeechClarityAdvisorError as error:
        print(advisor.error_payload(error))

boost = {'presence': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 1000, 'q': 1, 'gain': 3}}}
try:
    advisor.assert_cut_only(boost)
except ValueError as error:
    print(error)
```

```text
{'code': 'invalid_argument', 'message': 'rt60_s: must be a finite number from 0.05 to 20 s'}
{'code': 'invalid_argument', 'message': 'distance_m: must be a finite number from 0.1 to 200 m'}
{'code': 'invalid_argument', 'message': 'q: must be a finite number from 0.1 to 100'}
{'code': 'invalid_argument', 'message': 'noise: must be one of quiet_garage, hvac_fan, rain_metal_roof, dust_collector, shop_vac, air_compressor'}
{'code': 'missing_field', 'message': 'rt60_s: is required'}
{'code': 'conflict', 'message': 'q: cannot be given together with speaker'}
filters.presence.gain: must be from -12 to 0; this EQ only cuts
```

The command prints the message to the standard error, or with `--json` the code and the message to the standard output. Text that is no
number at all is refused with the usage.

## Limitations

- **The STI is a proxy.** It comes from one RT60 for all bands. Echoes, masking between bands, the hearing threshold, distortion and the kind
  of voice are not modelled. Listeners with hearing loss or in a second language need more.
- **The room is assumed to be diffuse.** A small, very dry or half-open garage is not, and with the bay door open the RT60 says little. Take
  the critical distance as a guide there.
- **The RT60 is what you state.** Everything depends on it, so [measure it](room-decay.md) instead of guessing.
- **One speaker and one listener.** Several speakers add reverberation, and arrive at different times. That is not counted.
- **The listener is on the axis of the speaker.** Q changes with frequency, and here it is one number.
- **The noise is one steady level in dBA.** Bangs, tones and a noise that comes and goes are not judged. Use octave bands for `snr_db` if the
  noise is mostly low or mostly high.
- **The absorption area is an estimate after Sabine** for 0.6 s. It is the area times the absorption coefficient, so real panels need more
  square metres.
- **The total level is calculated, not measured.** It assumes the same diffuse field, and it is the speech alone: the noise comes on top at
  the ear. Check it with a sound level meter.
- **85 dBA is a warning, not a dose.** How long you can listen safely is a matter for the [noise floor advisor](noise-floor-advisor.md).

## Related pages

- [Room decay](room-decay.md) and [treatment planner](treatment-planner.md): how long the room rings, and what to do about it
- [Noise floor advisor](noise-floor-advisor.md): shop noise, masking and exposure
- [Coverage advisor](coverage-advisor.md) and [placement advisor](placement-advisor.md): where the speakers go
- [Outdoor zone advisor](outdoor-zone-advisor.md): speakers on a patio or driveway
- [DSP linter](dsp-linter.md) and [limiter advisor](limiter-advisor.md): checks before a configuration plays
- [Safety invariants](guides/safety-invariants.md): the rules that every part of this project keeps
