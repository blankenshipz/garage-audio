# Real-world calibration case studies

Four garages and workshops, four typical problems, and the whole way from "it booms" to a checked plan: diagnosis, commands, numbers, and
the things that would have made it worse.

> **These are illustrative worked examples, not measurements of real installations.** The rooms, the measurement files and the
> loudspeakers are made up. Every "after" value is a prediction of a planner in this repository, or simple arithmetic. Nobody has built these
> four systems for this page, and nothing here was played through a loudspeaker. Your room will give other numbers.

| Case study | The problem | What solves it | Main tools |
|---|---|---|---|
| [1. Two-car concrete garage](#case-study-1-two-car-bare-concrete-garage) | Boom at 58 and 116 Hz, 1.4 s of ringing | Panels, traps, two cuts, a sub delay | `room-modes`, `treatment`, `target`, `phase` |
| [2. Woodworking shop](#case-study-2-woodworking-shop) | Tool noise, a ported sub, muddy voices | A subsonic filter, one cut, listening close by | `noise-floor`, `limiter`, `lint-dsp` |
| [3. Home gym](#case-study-3-home-gym) | Bass at the treadmill, none at the rack | Aligning two opposing subs | `multisub`, `loudness` |
| [4. Active bi-amp basement](#case-study-4-basement-workshop-with-active-bi-amping) | Leaving the passive crossover without killing a tweeter | LR4, a mandatory high-pass, limiters | `limiter`, `lint-dsp`, `examples/active-biamp` |

In a hurry? Read the case that looks like your room, then go to [apply this to your space](#apply-this-to-your-space).

## How to follow along

Everything runs on an ordinary computer with Python 3, without a DAC, a microphone or a running system. Run the commands from the root of a
checkout, in one shell:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
work=$(mktemp -d)
```

The first line is only needed if the `garage-audio` command is not installed. The JSON files of the examples go into `$work`.

**The planners only calculate.** They play nothing, apply nothing and change no live sound. They write nothing either; the few files here come
from the shell, with `>`. Outputs are shortened to the lines that matter.

### The rules that every case keeps

| Rule | What the code does |
|---|---|
| **EQ only cuts** | A correction filter has a gain of -12 to 0 dB. A boost is refused |
| **A null is never boosted** | It is reported as `do not boost`. Move the speaker, the sub or the seat |
| **A tweeter has a high-pass of at least 800 Hz** | Required. Most tweeters need a higher one |
| **A ported sub gets a subsonic high-pass** | Required by the planners, but [not by the live worker](#which-subsonic-corner) |
| **Every output ends with a limiter** | From -12 to -0.1 dBFS in the live system, -1 dBFS by default |
| **Delays are 0 to 20 ms** | The multi-sub planner goes up to 25 ms, and warns that more than 20 cannot be stored |

The full list, with the place in the code, is in the [safety invariants](guides/safety-invariants.md#the-table).

## Case study 1: two-car bare concrete garage

### The space and the problem

A 2.1 system in an empty two-car garage, 5.91 x 5.40 x 2.96 m (19.4 x 17.7 x 9.7 ft), with bare concrete on all sides. One bass note is
twice as loud as the others, kick drums run into each other, and a hand clap answers with a metallic flutter.

| Assumed for this example | Value |
|---|---|
| Decay time (RT60) at 500 and 1000 Hz | 1.4 s |
| Peaks at the seat | 58 Hz and 116 Hz |
| Speakers | 0.48 m from the front wall, 2.6 m from the seat |
| Sub | Sealed, 1.4 m from the seat, crossover at 80 Hz |

### Diagnosis: the room is twice as long as it is high

An axial mode between two walls is at `f = n * 343 / (2 * L)`:

| Dimension | n = 1 | n = 2 | n = 4 |
|---|---|---|---|
| Height, 2.96 m | **57.9 Hz** | **115.9 Hz** | 231.8 Hz |
| Length, 5.91 m | 29.0 Hz | **58.0 Hz** | **116.1 Hz** |

The length is almost exactly twice the height, so two modes land on each problem frequency and add up. The planner finds the same:

```sh
garage-audio room-modes analyze --length 5.91 --width 5.4 --height 2.96 --rt60 1.4 --max-freq 130
```

```text
Room 5.91 m (19.4 ft) x 5.40 m (17.7 ft) x 2.96 m (9.7 ft), 94.5 m3
Schroeder frequency: 243 Hz (RT60 1.4 s, given)
Proportions: 1 : 1.82 : 2.00 is outside the approximate Bolt area. This says how evenly the lowest modes are spread, not whether the room sounds good.
  - The length is about 2 times height: their axial modes pile up at the same frequencies.
  - Axial modes (0,0,1) and (2,0,0) are close at 57.94 Hz and 58.04 Hz.
  - Axial modes (0,0,2) and (4,0,0) are close at 115.88 Hz and 116.07 Hz.
```

Is that what the microphone hears? Save this made-up measurement as `$work/garage.json`:

<!-- file: garage.json -->
```json
{
  "freqs_hz": [20, 25, 29, 32, 36, 40, 45, 50, 54, 58, 62, 66, 72, 80, 90, 100, 108, 116, 124, 132, 145, 160, 180, 200, 250, 315,
               400, 500, 630, 800, 1000, 1250, 1600, 2000],
  "db": [71, 73, 75, 76, 76, 76, 77, 79, 83, 86, 83, 79, 77, 76, 75, 76, 79, 82, 79, 76, 75, 74, 68, 73, 74, 74,
         75, 74, 75, 74, 74, 75, 74, 74]
}
```

```sh
garage-audio room-modes classify --measurement "$work/garage.json" --length 5.91 --width 5.4 --height 2.96 \
  --front-wall 0.48 --side-wall 0.9 --rt60 1.4
```

```text
3 clear peaks or dips found. Nothing was applied.
      58.0 Hz    +9.4 dB  room_mode_peak  -> cut_only_peq_candidate
     116.0 Hz    +6.3 dB  room_mode_peak  -> cut_only_peq_candidate
     180.0 Hz    -6.1 dB  sbir_null  -> reposition_only (do not boost)
```

Two peaks near predicted modes that may be cut, and one dip that may not: the planner explains it by the wall 0.48 m behind the speakers. The difference decides everything that follows.

### Step 1: treat the room first

EQ makes a note quieter. It does not make the room stop ringing. Twenty 100 mm (4 inch) broadband panels with an air gap of 100 mm go on the side walls and
the ceiling, and six membrane traps for 58 Hz into the corners. Save as `$work/treatment.json`:

<!-- file: treatment.json -->
```json
{
  "room_dimensions_m": [5.91, 5.4, 2.96],
  "surface_preset": "garage_concrete",
  "baseline_rt60_s": 1.4,
  "target_rt60_s": 0.6,
  "target_mode_hz": 58,
  "panels": [
    {"name": "Side walls and ceiling", "preset": "mineral_wool_45kg", "thickness_mm": 100, "air_gap_mm": 100,
     "width_m": 0.6, "height_m": 1.2, "count": 20,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false, "near_heat_source": false}
  ],
  "bass_traps": [
    {"name": "58 Hz corner traps", "trap_type": "membrane", "depth_mm": 150,
     "width_m": 0.6, "height_m": 1.2, "count": 6, "placement": "corner", "fire_rated": true,
     "blocks_egress": false, "blocks_ventilation": false, "blocks_electrical": false, "near_heat_source": false}
  ]
}
```

```sh
garage-audio treatment plan --plan-json "$work/treatment.json"
```

```text
Room of 94.5 m3: 18.7 m2 of treatment covers 18.9 % of the walls and the ceiling
       Hz  Sabine before  after  Eyring before  after  (RT60 in s)
       63           3.13   1.55           3.13   1.50
      125           3.05   1.17           3.05   1.12
      250           2.89   0.91           2.89   0.86
      500           1.44   0.69           1.44   0.64
     1000           1.36   0.66           1.36   0.61
     2000           1.23   0.62           1.23   0.57
     4000           0.67   0.45           0.67   0.41
  500 and 1000 Hz: 1.40 s before, 0.62 s after, target 0.6 s
Verdict: WARN
Warning: The bass (125 and 250 Hz) lasts 1.6 times as long as the mid and high frequencies: the room sounds boomy.
```

**Read the warning.** The middle is where it should be, but the bass still rings longer than the rest. That is honest: 100 mm of wool does little at
58 Hz. The next step would be deeper corner traps, not more thin panels. The four `false` values are statements about *your* garage: exits, vents,
the electrical panel and heaters must really be clear.

**The flutter** comes from two bare walls that face each other. Put the panels so that no bare spot faces another. `garage-audio decay treatment --input` says where,
from a file with your own [decay measurement](room-decay.md).

### Step 2: move what cannot be equalized

The dip at 180 Hz is a reflection from the wall behind the speakers. Closer to the wall, it moves up, to where a panel works well:

```sh
garage-audio room-modes sbir --front-wall 0.48
garage-audio room-modes sbir --front-wall 0.2
```

```text
  front wall  0.48 m (1.6 ft)     null   178.7 Hz  reinforcement   357.3 Hz
  front wall  0.20 m (0.7 ft)     null   428.8 Hz  reinforcement   857.5 Hz
```

### Step 3: align the sub

The sub is 1.2 m closer than the main speakers, so its sound arrives 1.2 / 343 = 3.5 ms early:

```sh
echo '{"pair": "sub_main", "crossover_topology": "LR4", "crossover_hz": 80, "delay_ms": 3.5}' |
  garage-audio phase summation -
```

```text
Sum of sub and main at 80 Hz: -3.9 dB, 3.9 dB below an in-phase sum, -101 degrees apart
With the recommended change: +0.0 dB, 0.0 dB below an in-phase sum
  - Add 3.5 ms of delay to the sub channel.
```

### Step 4: cut what is left

```sh
garage-audio target synthesize --measurement "$work/garage.json" --target harman-garage --max-bands 6 --max-freq 300
```

```text
Cut-only plan for harman-garage: 2 bands. Nothing was applied.
       58.0 Hz   -8.00 dB  Q 5.77
      116.0 Hz   -4.44 dB  Q 8.00
RMS error 3.41 -> 2.59 dB, highest peak +8.00 -> +0.27 dB (predicted).
```

Two narrow cuts, and no band at 180 Hz. In reality you would measure again after steps 1 to 3 and make the plan from that, because the peaks will be smaller.

### Step 5: check the configuration

The plan as a CamillaDSP configuration, saved as `$work/garage-dsp.json`. The two cuts are on all three outputs, so that they act on the sum
of sub and mains:

<!-- file: garage-dsp.json -->
```json
{
  "devices": {"samplerate": 48000, "chunksize": 1024,
    "capture": {"type": "Stdin", "channels": 2, "format": "S32_LE"},
    "playback": {"type": "Stdout", "channels": 3, "format": "S32_LE"}},
  "filters": {
    "headroom": {"type": "Gain", "parameters": {"gain": -6}},
    "cut_58": {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 58, "q": 5.77, "gain": -8}},
    "cut_116": {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 116, "q": 8, "gain": -4.44}},
    "mains_hp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80, "order": 4}},
    "sub_lp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80, "order": 4}},
    "sub_delay": {"type": "Delay", "parameters": {"delay": 3.5, "unit": "ms"}},
    "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1}}
  },
  "mixers": {
    "to_2_1": {
      "channels": {"in": 2, "out": 3}, "labels": ["left", "right", "sub"],
      "mapping": [
        {"dest": 0, "sources": [{"channel": 0, "gain": 0}]},
        {"dest": 1, "sources": [{"channel": 1, "gain": 0}]},
        {"dest": 2, "sources": [{"channel": 0, "gain": -6.02}, {"channel": 1, "gain": -6.02}]}
      ]}},
  "pipeline": [
    {"type": "Filter", "channels": [0, 1], "names": ["headroom", "cut_58", "cut_116"]},
    {"type": "Mixer", "name": "to_2_1"},
    {"type": "Filter", "channels": [0, 1], "names": ["mains_hp", "limiter"]},
    {"type": "Filter", "channels": [2], "names": ["sub_lp", "sub_delay", "limiter"]}
  ]
}
```

```sh
garage-audio lint-dsp check "$work/garage-dsp.json" --speaker-mode 2.1
```

```text
  Output 0 (left): peak -6.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 1 (right): peak -6.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 2 (sub): peak -6.00 dB at 0 Hz, limiter -1 dBFS
Verdict: PASS
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

`skipped` is not `pass`: this sub is sealed, so there is no port to name. If yours has a port, go to [case study 2](#case-study-2-woodworking-shop).

### Before and after

**Illustrative numbers.** "After" is what the planners predict, not a measurement.

| | Before | After | From |
|---|---|---|---|
| Highest peak above the target curve | +8.0 dB, at 58 Hz | +0.3 dB | `target synthesize` |
| RT60 at 500 and 1000 Hz | 1.40 s | 0.62 s | `treatment plan` |
| RT60 at 125 Hz | 3.05 s | 1.12 s, still long | `treatment plan` |
| Sub and mains at 80 Hz | 3.9 dB lost | 0.0 dB lost | `phase summation` |
| First null of the wall behind the speakers | 179 Hz | 429 Hz | `room-modes sbir` |

After the real treatment, compare two measured decay files with `garage-audio decay compare --before … --after …`.

### What not to do

- **Do not boost 180 Hz.** The reflection gets louder together with the direct sound and still cancels it. Only the headroom is gone.
- **Do not expect EQ to cure 1.4 s of ringing.** A cut is right at one seat. The room rings as before.
- **Do not cover the walls with thin foam.** It takes the treble and leaves the boom.
- **Do not hang anything in front of an exit, a vent, a heater or the electrical panel.**

**Read more:** [room acoustics](room-acoustics.md), [room decay](room-decay.md), [treatment planner](treatment-planner.md),
[target curves](target-curves.md), [DIY acoustic panels](guides/diy-acoustic-panels.md), the [2.1 recipe](recipes/sub-2.1.md).

## Case study 2: woodworking shop

### The space and the problem

A shop of 7.5 x 5.5 x 2.8 m with a table saw and a dust collector. Two monitors hang at the far end, with a ported sub on the floor. Podcasts are hard
to follow, so the volume creeps up all day. The cone of the sub flaps visibly on some tracks.

| Assumed for this example | Value |
|---|---|
| Decay time (RT60) | 0.9 s, and 0.6 s with panels |
| Listening distance | 3.5 m, and 1 m if the monitors move to the bench |
| Sub | Ported at **32 Hz**, 300 W into 8 ohm |
| Amplifier of the sub | 300 W, voltage gain 29 dB |

### Diagnosis 1: noise that no loudspeaker should fight

```sh
echo '{"preset": "dust_collector", "target_listening_dba": 75, "session_minutes": 60}' |
  garage-audio noise-floor floor -
```

```text
Background noise: 86.7 dBA (typical estimate)
With music at 75 dBA: 87.0 dBA, 19.9 % of the daily noise dose in 60 minutes
Pause the music
Status: FAIL
```

The exit status is 1. That is the answer, not an error: **while the collector runs, there is no safe volume that helps.** With the preset
`mini_split_hvac` and music at 72 dBA, the status is `PASS`.

So this is a system for the time *between* the cuts. The presets are typical estimates; measure your own tools with a sound level meter.

### Diagnosis 2: the monitors are too far away

```sh
python3 -B examples/speech-clarity/plan_workshop_pa.py --length 7.5 --width 5.5 --height 2.8 \
  --rt60 0.9 --distance 3.5 --speaker bookshelf_wide --noise hvac_fan
python3 -B examples/speech-clarity/plan_workshop_pa.py --length 7.5 --width 5.5 --height 2.8 \
  --rt60 0.6 --distance 1 --speaker coaxial_monitor --noise hvac_fan
```

```text
  STI (proxy)             0.497, fair
  D50                     56.5 %
  Critical distance       0.91 m
  Speech at the listener  54.1 dBA, SNR +6.1 dB
Result: WARN
  STI (proxy)             0.679, good
  D50                     92.9 %
  Critical distance       1.85 m
  Speech at the listener  65.0 dBA, SNR +17.0 dB
Result: PASS
```

At 3.5 m, mostly the room arrives. With panels, and monitors 1 m from the ears, the speech gets clearer at a level that still leaves the ears alone.

### Step 1: protect the ported sub

Below its tuning, the air in the port no longer holds the cone. It moves further and further while you hear less and less. A subsonic high-pass is the cure:

```sh
garage-audio limiter design --driver-type subwoofer --enclosure ported --port-tuning-hz 32 \
  --rms-power 300 --impedance 8 --amp-power 300 --amp-gain-db 29
```

```text
  Limiter ceiling  -4.23 dBFS, set by the thermal limit with a margin of 3.01 dB
  High-pass        24 Hz, 24 dB/octave (subsonic_hpf, required)
Safety audit: passed
Warning: No subsonic high-pass was given for the ported box: the plan adds one at 24 Hz. Below the port tuning, the air no longer holds the cone back.
```

#### Which subsonic corner?

"At least 0.7 times the port tuning" is a common rule, and close to what the code asks. But **there is no single number in the code**. Each
tool has its own limit. For this port at 32 Hz:

| Tool | Lowest corner it accepts | At 32 Hz | What it chooses itself |
|---|---|---|---|
| [`limiter`](limiter-advisor.md#high-pass-filters) | 0.75 x tuning, at least 15 Hz | 24.0 Hz | The same |
| [`multisub`](multisub-optimizer.md#subsonic-protection) and the [crossover advisor](crossover-advisor.md#ported-subs) | 0.665 x tuning (0.7 with 5 % tolerance) | 21.3 Hz | 0.7 x tuning, 22.4 Hz |
| [`lint-dsp`](dsp-linter.md#high-pass-filters) | 0.65 x tuning | 20.8 Hz | It only checks |
| [`enclosure`](enclosure-advisor.md#subsonic-filter) | 0.65 x tuning | 20.8 Hz | 0.8 x tuning, 25.6 Hz |

**26 Hz satisfies all of them**, and it is what this example uses.

> **The live worker does not know your port.** It gives every sub a general high-pass, at 20 Hz by default. For this sub, that is too low. The owner can set it
> from 10 to 40 Hz with `protection.sub_highpass_hz` in the [tuning policy](operations/install.md#10b-tuning-policy). It has 12 dB per octave, half as steep as the
> filter in the plans here, so the filter of the sub amplifier is a useful addition. Set both before the first note.

### Step 2: a curve for voices

A made-up measurement at the bench, with a hump from the bench top. Save as `$work/shop.json`:

<!-- file: shop.json -->
```json
{
  "freqs_hz": [40, 50, 63, 80, 100, 125, 140, 160, 180, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500,
               3150, 4000, 5000, 6300, 8000],
  "db": [70, 72, 73, 74, 75, 77, 80, 82, 80, 77, 75, 75, 74, 75, 74, 74, 75, 74, 74, 75, 76, 78, 76, 74, 73, 72]
}
```

```sh
garage-audio target synthesize --measurement "$work/shop.json" --target voice-clarity --max-bands 6 --max-freq 1000
```

```text
Cut-only plan for voice-clarity: 1 band. Nothing was applied.
      160.0 Hz   -7.00 dB  Q 2.76
RMS error 2.55 -> 0.72 dB, highest peak +7.00 -> +0.52 dB (predicted).
```

The `voice-clarity` curve is level in the middle and falls below 80 Hz. The result is one cut in the mud, and **no boost for "presence"**.
`--max-bands 6 --max-freq 1000` keeps the plan within what the live system accepts for the main speakers. First try to get rid of the hump by moving the
monitors off the bench top or tilting them.

### Step 3: check it, and see it fail

The configuration is that of [case study 1](#step-5-check-the-configuration) with other filters. This writes it as `$work/shop-dsp.json`:

```sh
python3 - "$work" <<'EOF'
import json, sys
work = sys.argv[1]
config = json.load(open(work + '/garage-dsp.json'))
config['filters'].update({
    'voice_cut': {'type': 'Biquad', 'parameters': {'type': 'Peaking', 'freq': 160, 'q': 2.76, 'gain': -7}},
    'sub_subsonic': {'type': 'BiquadCombo', 'parameters': {'type': 'ButterworthHighpass', 'freq': 26, 'order': 4}},
    'sub_limiter': {'type': 'Limiter', 'parameters': {'clip_limit': -4.23}}})
for unused in 'cut_58', 'cut_116', 'sub_delay':
    del config['filters'][unused]
config['pipeline'][0]['names'] = ['headroom', 'voice_cut']
config['pipeline'][3]['names'] = ['sub_subsonic', 'sub_lp', 'sub_limiter']
json.dump(config, open(work + '/shop-dsp.json', 'w'), indent=1)
EOF
```

The sub gets its own limiter here. The live system has one limiter level for all outputs, so there the lowest value counts for all.

**Name the port**, or the check that matters is skipped. The second check is the same configuration with a corner of 20 Hz:

```sh
garage-audio lint-dsp check "$work/shop-dsp.json" --speaker-mode 2.1 --ported-sub-channel sub --port-tuning-hz 32
sed 's/"freq": 26,/"freq": 20,/' "$work/shop-dsp.json" > "$work/shop-20hz.json"
garage-audio lint-dsp check "$work/shop-20hz.json" --speaker-mode 2.1 --ported-sub-channel sub --port-tuning-hz 32
```

```text
  Output 2 (sub): peak -6.70 dB at 37.54 Hz, limiter -4.23 dBFS, high-pass 26 Hz
Verdict: PASS
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
  Output 2 (sub): peak -6.36 dB at 31.46 Hz, limiter -4.23 dBFS, high-pass 20 Hz
Verdict: FAIL
  fail     subsonic_highpass
Violation: Output 2 feeds a ported subwoofer and has a high-pass at only 20 Hz; at least 20.8 Hz is needed for a port tuned to 32 Hz.
```

### Step 4: put the hardware where the dust is not

- **Keep amplifiers and the DAC out of the dust**: in another room or a cabinet with a filtered intake, away from the saw and not at floor level.
- **A closed box without airflow is no solution.** Class AB amplifiers bake in it. The [rack guide](guides/amp-rack-thermal-and-power-guide.md#sawdust-and-filters) has a
  planner for filters and fans.
- **Dust and heat together are a fire risk.** Clean the vents and the filter regularly, with the power off.
- **Mount the monitors above the chip line**, with a rated bracket and a safety cable: see [speaker mounting](guides/speaker-mounting-and-vibration-safety.md).
- **Give the audio its own circuit if you can.** A saw and a dust collector on the same breaker are too much:
  [one breaker, one saw](guides/amp-rack-thermal-and-power-guide.md#one-breaker-one-saw).

`garage-audio maintenance schedule` reminds you of the cleaning. It knows the class `unconditioned_dusty_humid`.

### Before and after

**Illustrative numbers**, predicted by the planners:

| | Before | After | From |
|---|---|---|---|
| Speech intelligibility, STI proxy | 0.497, fair | 0.679, good | `plan_workshop_pa.py` |
| Early energy, D50 | 56.5 % | 92.9 % | `plan_workshop_pa.py` |
| Hump at 160 Hz | +7.0 dB | +0.5 dB at most | `target synthesize` |
| Subsonic corner | 20 Hz: `fail` | 26 Hz: `pass` | `lint-dsp check` |
| Limiter of the sub | -1 dBFS | -4.23 dBFS | `limiter design` |
| Music while the collector runs | Turned up | **Paused** | `noise-floor floor` |

### What not to do

- **Do not turn up against a tool.** It adds to the dose of your ears and masks what the machine is telling you.
- **Do not "fix" weak bass below the port tuning with EQ.** That is exactly where the cone has no control.
- **Do not wear hearing protection for the saw and take it off for loud music.** The day has one dose:
  see the [hearing safety advisor](hearing-safety-advisor.md).

**Read more:** [noise floor advisor](noise-floor-advisor.md), [speech clarity](speech-clarity-advisor.md),
[subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md), [limiter advisor](limiter-advisor.md).
To pause the music when a tool starts, use [recipe 2 of the automation page](HOME_AUTOMATION_AND_VOICE_RECIPES.md#recipe-2-the-saw-or-the-dust-collector-runs).

## Case study 3: home gym

### The space and the problem

A garage gym of 6.4 x 4.8 x 2.7 m with a rubber floor. Two sealed subs stand opposite each other, in the middle of the front and the rear wall. On the treadmill the bass
is fine. At the rack it is gone. On the mat one note drones.

A rubber floor changes little of that. It is good against dropped weights, but a few centimetres of rubber absorb next to nothing at
50 Hz. **Do not count it as a bass trap.**

### Diagnosis: every zone hears another sum

Save the room as `$work/gym.json`. The three seats are the rack, the treadmill and the mat, in this order, with the ears at 1.6, 1.7 and 0.6 m:

<!-- file: gym.json -->
```json
{
  "dimensions_m": [6.4, 4.8, 2.7],
  "subs_m": [[0.3, 2.4, 0.3], [6.1, 2.4, 0.3]],
  "seats_m": [[1.5, 1.2, 1.6], [4.8, 1.4, 1.7], [3.52, 3.6, 0.6]],
  "rt60_s": 0.5
}
```

```sh
garage-audio multisub simulate --file "$work/gym.json"
```

```text
Between seats: 3.08 dB (standard deviation), 7.05 dB from loudest to quietest
  seat_1: -15.8 dB at 68 Hz to 11.2 dB at 107 Hz
  seat_2: -1.9 dB at 120 Hz to 11.3 dB at 107 Hz
  seat_3: -2.0 dB at 113 Hz to 16.9 dB at 83 Hz
```

There is the dead spot: the rack (`seat_1`) falls to -15.8 dB at 68 Hz. The mat (`seat_3`) has a peak of 16.9 dB at 83 Hz. No EQ can fix both, because EQ
changes all three places alike.

### Step 1: align the subs with each other

```sh
garage-audio multisub optimize --file "$work/gym.json" --max-peq 2 --json > "$work/gym-plan.json"
garage-audio multisub optimize --file "$work/gym.json" --max-peq 2
garage-audio multisub simulate --file "$work/gym.json" --plan "$work/gym-plan.json"
```

```text
  sub_1: delay 0.00 ms, normal polarity, trim -2.25 dB
  sub_2: delay 5.35 ms, normal polarity, trim 0.00 dB
  EQ for all subs: 26.6 Hz, -9 dB, Q 3
  EQ for all subs: 67.9 Hz, -5 dB, Q 10
Between seats: 3.08 dB -> 2.14 dB
Flatness: 2.38 dB -> 2.80 dB
Level: -3.56 dB relative to the unaligned subs
Safety audit: passed
  seat_1: -8.0 dB at 96 Hz to 8.1 dB at 81 Hz
  seat_2: -13.4 dB at 120 Hz to 7.9 dB at 81 Hz
  seat_3: -6.7 dB at 93 Hz to 10.9 dB at 53 Hz
```

**It is a compromise, and the output says so.** The lowest point of the rack is almost 8 dB higher, and the peak at the mat is 6 dB lower. The treadmill
had the best place before, and now has a dip at 120 Hz, the upper end of what the subs play. The average curve got a little
less flat. If the treadmill matters most, move a sub and try again.

The delay of 5.35 ms is well inside the 20 ms that a stored configuration accepts. Not every room is that kind: if the plan has more, the audit
warns, and another place for a sub is the better answer.

### Step 2: is "invert one sub" quicker?

It is the usual advice from a forum, so simulate it:

```sh
echo '[{"polarity": "normal"}, {"polarity": "inverted"}]' > "$work/gym-inverted.json"
garage-audio multisub simulate --file "$work/gym.json" --plan "$work/gym-inverted.json"
```

```text
Between seats: 5.25 dB (standard deviation), 11.42 dB from loudest to quietest
  seat_1: -8.2 dB at 98 Hz to 21.2 dB at 27 Hz
  seat_2: -15.5 dB at 74 Hz to 20.8 dB at 27 Hz
  seat_3: -9.6 dB at 50 Hz to 7.7 dB at 27 Hz
```

Much more uneven: 5.25 dB between the seats instead of 3.08 dB. In another room, inverting can be right. The optimizer tries both
polarities, so there is no need to guess.

### Step 3: audit the plan

```sh
garage-audio multisub audit --file "$work/gym-plan.json"
```

```text
Plan is safe: checked 2 subs and 2 EQ bands
Warning: subwoofers[0]: it is not stated whether this sub is ported; a ported one needs a subsonic high-pass.
Warning: subwoofers[1]: it is not stated whether this sub is ported; a ported one needs a subsonic high-pass.
```

These subs are sealed, so the warnings are answered. **For ported subs, add `--ported-tuning-hz` with the tuning, to `optimize` and to `audit`.** The plan then contains the high-pass.

This plan comes from a calculated, empty box, without a rack in it. For your own room, measure each sub alone at every zone, with one timing reference. The
[multi-sub walkthrough](guides/multi-sub-walkthrough.md) shows how, and the [2.2 recipe](recipes/dual-sub-2.2.md) how to set the delay and the trim.

### Step 4: a full sound at a safe level

At a moderate level, bass seems to disappear first. The loudness contour brings the balance back, and only by lowering the rest. The
budget then says whether the speakers can also do a louder session:

```sh
garage-audio loudness contour --listening-spl 68 --reference-spl 80
garage-audio loudness budget --sensitivity 90 --amp-watts 150 --distance-m 3 --target-spl 80 --thermal-watts 100
```

```text
       63 Hz    -1.3 dB
     1000 Hz    -4.7 dB
     8000 Hz    -4.6 dB
  Filter: Highshelf, 50 Hz, -2 dB, Q 0.607
  Filter: Highshelf, 175.1 Hz, -1.43 dB, Q 0.707
  Filter: Peaking, 1264.1 Hz, -1.44 dB, Q 0.5
  Filter: Peaking, 5176.4 Hz, -1.44 dB, Q 0.745
  Maximum: 103.5 dB continuous, 105.2 dB peak
  Target: 80 dB average, 92 dB peak
  Headroom margin: 13.2 dB
  Clipping risk: no. Thermal overload risk: no
```

13 dB of headroom are left at 80 dB. **That is a reserve for peaks, not an invitation.** The contour of this example belongs to 68 dB. Take it out
or calculate it again for another level, and turn the volume down before you do.

### Before and after

**Illustrative numbers** for a calculated room:

| | Before | After | From |
|---|---|---|---|
| Difference between the zones (standard deviation) | 3.08 dB | 2.14 dB | `multisub optimize` |
| Loudest to quietest zone, on average | 7.05 dB | 5.05 dB | `multisub simulate` |
| Rack, lowest point | -15.8 dB at 68 Hz | -8.0 dB at 96 Hz | `multisub simulate` |
| Mat, highest point | +16.9 dB at 83 Hz | +10.9 dB at 53 Hz | `multisub simulate` |
| Treadmill, lowest point | -1.9 dB at 120 Hz | **-13.4 dB at 120 Hz: worse** | `multisub simulate` |
| Flatness of the average | 2.38 dB | **2.80 dB: a little worse** | `multisub optimize` |
| Average bass level | 0 dB | -3.56 dB | `multisub optimize` |

### What not to do

- **Do not boost 68 Hz for the rack.** The treadmill and the mat get the same boost, and the sub wastes its headroom on sound that cancels.
- **Do not make up for the lost 3.56 dB with gain.** Lower the main speakers instead.
- **Do not put a sub or a speaker where a barbell can hit it**, and keep the cables out of the walkways.
- **Do not let the volume follow the effort.** Hard training makes loud music feel normal. Set a limit before you start.

**Read more:** [multi-sub optimizer](multisub-optimizer.md), [loudness planner](loudness-planner.md), [vibration advisor](vibration-advisor.md),
[coverage advisor](coverage-advisor.md), and [`examples/multi-sub`](../examples/multi-sub/optimize_garage_subs.py) with a file of example measurements.

## Case study 4: basement workshop with active bi-amping

### The space and the problem

A pair of two-way speakers with simple passive crossovers without a tweeter pad, plus a sub, in a basement workshop. The tweeters are 5 dB more sensitive than the woofers, and somebody has "fixed" that with
the treble control. The plan is to remove the passive crossovers and give every driver its own amplifier channel.

> **This is the one project on this page that can destroy a driver in a second.** In a passive speaker, a part protects the tweeter. In an active one, a line
> in a file does, and a swapped cable goes around it. Read [two protections](guides/active-biamp-crossover-guide.md#two-protections) first.

| Assumed for this example | Value |
|---|---|
| Tweeter | Resonance (Fs) 950 Hz, 93 dB, 8 ohm, 60 W |
| Woofer | 88 dB |
| Sub | Sealed, 88 dB, crossover at 80 Hz |
| Amplifier of the tweeters | 100 W, voltage gain 26 dB |
| Crossover | 2200 Hz, LR4 (24 dB per octave) |

**What the live system can do today:** Garage Audio has a `bi-amp` layout for two speakers with four outputs, and layouts with subs, but
[no layout with both](audio-configuration.md#role-based-topologies). Four outputs have been tested with fakes only, not on real hardware. This case study is therefore a **plan for a CamillaDSP
configuration of your own**. Without the sub, follow the [bi-amp recipe](recipes/bi-amp.md).

### Step 1: verify the crossover on paper

```sh
python3 -B examples/active-biamp/verify_biamp_crossover.py --topology 2way-sub --xo-hz 2200 --slope LR4 \
  --tweeter-fs-hz 950 --tweeter-ohm 8 --protection-cap-uf 22 --tweeter-sens-db 93 --woofer-sens-db 88 \
  --sub-sens-db 88 --sub-xo-hz 80 --limiter-dbfs -1 --tweeter-delay-ms 0.1
```

```text
  [PASS] tweeter_highpass: The tweeter high-pass at 2200 Hz is within 800 to 8000 Hz.
  [PASS] tweeter_resonance: 2200 Hz is 2.32 x the Fs of 950 Hz; LR4 (24 dB/octave) needs 2 x.
  [PASS] protection_cap: 22 uF into 8 ohm have a corner at 904 Hz and cost 0.68 dB at the crossover, 1 to 2 octaves below it. It never replaces the high-pass.
  [PASS] sensitivity_trim: Cut-only and matched to the least sensitive driver: tweeter -5 dB, woofer 0 dB, sub 0 dB.
  [PASS] summing_polarity: The normal tweeter polarity is right for LR4: the ways of LR4 are in phase, so neither is inverted, and the sum is 0 dB.
  [PASS] limiter: tweeter -1 dBFS, woofer -1 dBFS, sub -1 dBFS: within -12.0 to -0.1 dBFS.
Status: PASS
```

What this says in plain words:

- **800 Hz is the floor, not the goal.** This tweeter wants at least twice its resonance, 1900 Hz. 2200 Hz is above both.
- **The tweeter comes down by 5 dB; the woofer does not go up.** That is what replaces the treble control.
- **LR4 adds up to 0 dB with normal polarity.** An LR2 crossover would need an inverted tweeter.
- **The capacitor stays in the wire.** It is the only protection against direct current, a turn-on thump and a wrong cable.

### Step 2: find the right limiter

A ceiling of -1.0 dBFS is a good last line for a digital signal. **It does not automatically protect a driver.** That depends on the amplifier:

```sh
garage-audio limiter design --driver-type tweeter --rms-power 60 --impedance 8 --amp-power 100 \
  --amp-gain-db 26 --tweeter-hpf-hz 2200
```

```text
  Driver           60 W into 8 ohm: at most 21.91 Vrms, peaks of 87.22 V
  0 dBFS           2.000 Vrms from the DAC, 39.91 Vrms at the driver before the amplifier clips
  Limiter ceiling  -8.22 dBFS, set by the thermal limit with a margin of 3.01 dB
  High-pass        2200 Hz, 24 dB/octave (tweeter_hpf, required)
Safety audit: passed
```

With 26 dB of gain, -1.0 dBFS would be 7 dB too high. There are two ways out: a ceiling of -8.22 dBFS, or less gain. With the level control of the amplifier at
18 dB of gain, there is also less hiss:

```sh
garage-audio limiter design --driver-type tweeter --rms-power 60 --impedance 8 --amp-power 100 \
  --amp-gain-db 18 --tweeter-hpf-hz 2200 --json > "$work/tweeter-limiter.json"
grep -E 'clip_limit|driver_full_scale_vrms' "$work/tweeter-limiter.json"
garage-audio limiter audit --plan-json "$work/tweeter-limiter.json"
```

```text
      "driver_full_scale_vrms": 15.8865647,
      "clip_limit": -0.22,
            "clip_limit": -0.22,
Safety audit: passed
```

The plan has a ceiling of -0.22 dBFS (`clip_limit`), so **-1.0 dBFS is the stricter one, and this example uses it**. Do the same for the woofer and the sub, and take the lower value each
time. This only holds while nobody turns the level control up again: mark its position.

And a lower crossover? With `--tweeter-hpf-hz 700`, `limiter design` refuses: `must be at least 800 Hz [hpf_too_low]`.

### Step 3: write the configuration and lint it

One speaker with the sub, so that the file stays short: a pair needs a second woofer and tweeter, and five outputs. Save as `$work/active.json`:

<!-- file: active.json -->
```json
{
  "devices": {"samplerate": 48000, "chunksize": 1024,
    "capture": {"type": "Stdin", "channels": 1, "format": "S32_LE"},
    "playback": {"type": "Stdout", "channels": 3, "format": "S32_LE"}},
  "filters": {
    "headroom": {"type": "Gain", "parameters": {"gain": -6}},
    "sub_lp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80, "order": 4}},
    "woofer_hp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80, "order": 4}},
    "woofer_lp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 2200, "order": 4}},
    "tweeter_hp": {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 2200, "order": 4}},
    "tweeter_trim": {"type": "Gain", "parameters": {"gain": -5}},
    "tweeter_delay": {"type": "Delay", "parameters": {"delay": 0.1, "unit": "ms"}},
    "limiter": {"type": "Limiter", "parameters": {"clip_limit": -1.0}}
  },
  "mixers": {
    "split": {
      "channels": {"in": 1, "out": 3}, "labels": ["sub", "woofer", "tweeter"],
      "mapping": [
        {"dest": 0, "sources": [{"channel": 0, "gain": 0}]},
        {"dest": 1, "sources": [{"channel": 0, "gain": 0}]},
        {"dest": 2, "sources": [{"channel": 0, "gain": 0}]}
      ]}},
  "pipeline": [
    {"type": "Filter", "channels": [0], "names": ["headroom"]},
    {"type": "Mixer", "name": "split"},
    {"type": "Filter", "channels": [0], "names": ["sub_lp", "limiter"]},
    {"type": "Filter", "channels": [1], "names": ["woofer_hp", "woofer_lp", "limiter"]},
    {"type": "Filter", "channels": [2], "names": ["tweeter_hp", "tweeter_trim", "tweeter_delay", "limiter"]}
  ]
}
```

Check it, then break it on purpose with the tweeter high-pass at 600 Hz:

```sh
garage-audio lint-dsp check "$work/active.json" --speaker-mode biamp --tweeter-channel tweeter
sed '/"tweeter_hp": /s/2200/600/' "$work/active.json" > "$work/active-600.json"
garage-audio lint-dsp check "$work/active-600.json" --speaker-mode biamp --tweeter-channel tweeter
```

```text
  Output 2 (tweeter): peak -11.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2200 Hz
Verdict: PASS
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  Output 2 (tweeter): peak -11.00 dB at 2.285e+04 Hz, limiter -1 dBFS, high-pass 600 Hz
Verdict: FAIL
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  fail     tweeter_highpass
Violation: Output 2 feeds a tweeter and has a high-pass at only 600 Hz; at least 800 Hz is needed.
```

The second exit status is 1, so a script can stop there. For this tweeter you can ask for more than the floor: `--tweeter-hpf-floor 1900`. The option can only raise
the 800 Hz, never lower it.

### Step 4: the first power-on

1. Leave the tweeters **disconnected**. Amplifiers off, or at minimum.
2. Check every output with a cheap full-range speaker at a very low level. The tweeter output must have no bass.
3. Switch everything off. Connect the tweeters, each with its series capacitor.
4. Amplifiers on last, and off first. Start at a very low volume.
5. Measure at the seat, then correct the delay and the trim. The 0.1 ms is an assumption.

The [bi-amp recipe](recipes/bi-amp.md#safe-first-power-on) has the full list.

### Before and after

**Illustrative numbers** from the planners and from the data sheet values assumed above:

| | Before: passive | After: active plan | From |
|---|---|---|---|
| Tweeter compared with woofer | +5 dB | 0 dB, with a trim of -5 dB | Sensitivities |
| Slope of both ways | That of the passive parts | LR4, sum 0 dB | `verify_biamp_crossover.py` |
| Tweeter high-pass | A passive part | 2200 Hz, checked, plus a capacitor | `lint-dsp check` |
| Highest peak at the woofer output | Not checked | -6.0 dB, limiter at -1.0 dBFS | `lint-dsp check` |
| Voltage at the tweeter at 0 dBFS | 39.9 Vrms, limit 21.9 | 15.9 Vrms, limit 21.9 | `limiter design` |

### What not to do

- **Do not leave the passive crossover in the path.** Two crossovers in a row fit neither calculation.
- **Do not use the 800 Hz floor as the crossover of a small dome.** The software accepts it, the tweeter may not.
- **Do not trust the limiter with a thump.** It cannot see what happens after the DAC: see
  [amplifier sequencing](guides/amp-sequencing-and-thump-prevention-guide.md).
- **Do not fill a dip at the crossover with EQ.** Check the polarity and the delay with `garage-audio phase summation`.

**Read more:** [active bi-amp crossover guide](guides/active-biamp-crossover-guide.md), [crossover advisor](crossover-advisor.md),
[DSP linter](dsp-linter.md), [DAC channel mapping](guides/dac-channel-mapping-and-routing-guide.md),
[`examples/active-biamp`](../examples/active-biamp/verify_biamp_crossover.py).

## What the four have in common

| Order | Do this | Why at this point |
|---|---|---|
| 1 | **Protect** the drivers and your ears | A mistake here cannot be undone |
| 2 | **Move** speakers, subs and seats | Free, and the only cure for a null |
| 3 | **Treat** the room | The only cure for ringing |
| 4 | **Align** delay, polarity and level | EQ cannot separate two sources that cancel each other |
| 5 | **Cut** the peaks that are left | Small and narrow, because little is left |
| 6 | **Check** with `lint-dsp` and the audits, then **measure again** | A prediction is not a result |

## Apply this to your space

Fifteen minutes with a tape measure are enough to start:

1. **Measure the room** and find its modes. Use your numbers, or `--units ft` for feet:

   ```sh
   garage-audio room-modes analyze --length 6 --width 5.5 --height 2.7
   ```

2. **Clap your hands** where you listen. If it zings, begin with case study 1.
3. **Look at the sub.** Is there a port? Find its tuning in the data sheet before anything else, and read [which subsonic corner](#which-subsonic-corner).
4. **Measure the response at the seat** with the [measurement workflow](measurement-workflow.md), or import one from
   [REW](guides/rew-and-autoeq-interop.md).
5. **Copy the case that is closest**, put in your values, and run the audits. Change one thing at a time.
6. **Measure again**, at the same place and level. If it is not better, go back.

No garage system yet? The [quickstart](guides/quickstart.md) runs without audio hardware. To do all this together with an agent, see the
[agent prompt library](guides/agent-prompt-library.md). When the sound is right, let the garage switch scenes by itself with the
[home automation and voice recipes](HOME_AUTOMATION_AND_VOICE_RECIPES.md).

## Share your own case study

These four are calculated. **The fifth should be real, and it could be yours.** A sloped ceiling, a metal building, a boat shed, a sub that would not behave:
what you learned saves the next person a weekend.

| You have | Go here |
|---|---|
| A question, a planner result that looks wrong, or a story to tell | [Open an issue](https://github.com/blankenshipz/garage-audio/issues) |
| A finished case study or a correction | [Open a pull request](https://github.com/blankenshipz/garage-audio/pulls), after a look at [contributing](../CONTRIBUTING.md) |

A useful case study has:

- the room dimensions and surfaces, and what bothered you;
- a measurement before and one after, at the same place and level, and what you measured with;
- the commands you ran, and **what did not work**. A failed attempt is worth as much as a good curve;
- what was measured and what was calculated, clearly apart.

**Keep it anonymous.** Leave out names, addresses, host names, IP addresses, serial numbers, tokens, and photos that show where you live. Room
dimensions and frequencies are all that is needed.

If a planner helped you, tell someone with a booming garage about it. If it did not, [tell us](https://github.com/blankenshipz/garage-audio/issues).
