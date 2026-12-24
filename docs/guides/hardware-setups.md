# Hardware blueprints: four systems to build

Four example systems, from a stereo pair to a garage and a patio in step. Each one has a parts list, the signal flow, safety
notes, and commands that check the plan before you buy or wire anything.

**These are intended blueprints with synthetic example numbers, not measured results.** The parts are classes of devices, not
products. Only stereo playback has been reported to work, on one reference system ([status](../../README.md#status)).
Replace every number with the one from your data sheet or your own measurement.

| Blueprint | DAC | Can the Docker stack of this project play it? |
|---|---|---|
| [1. Budget 2.0 garage stereo](#blueprint-1-budget-20-garage-stereo) | 2 channels | Yes, layout `2.0` |
| [2. 2.1 active subwoofer workshop](#blueprint-2-21-active-subwoofer-workshop) | 4 channels | Yes, layout `2.1`; not yet verified on real hardware |
| [3. Active bi-amp 2-way with two subs](#blueprint-3-active-bi-amp-2-way-with-two-subs) | 6 to 8 channels | **No.** A layout has at most four outputs. You need a CamillaDSP configuration of your own |
| [4. Garage and patio in step](#blueprint-4-garage-and-patio-in-step) | One player per zone | The garage only. The patio needs its own player |

## Before you start

You need a checkout and Python 3.13 or newer, but no audio hardware and no network. Run this once in the checkout. It defines
the command for this terminal and moves to a practice directory outside the repository:

```sh
export PYTHONPATH="$PWD"
garage-audio() { python3 -B -m garage_audio.cli "$@"; }
mkdir -p ../garage-audio-practice
cd ../garage-audio-practice
```

- **Every other block needs only this one.** It creates its own files and exits with 0.
- **The commands play nothing and apply nothing.** A file such as `matrix.json` exists only because the shell saves the output
  there.
- `analyze` and `budget` calculate and do not judge: they exit with 0 even if they find clipping. `audit` judges, and exits
  with 1 for an unsafe plan.
- The output shown is shortened.

### Safety rules for every blueprint

- Wire with everything switched off. Switch amplifiers and powered subs **on last and off first**, with the volume at minimum.
- Check which output drives which speaker at a low level, before you play music.
- EQ and trims only cut. Do not fill a dip with a boost: move the speaker or the seat.
- Keep a limiter as the last step on every output. The Docker stack enforces this; in a CamillaDSP configuration of your own,
  it is your job.
- A passed audit says that the plan is within the limits. It does not say that the wiring is right or that the level is safe for
  your ears. See [what the limits do not promise](../../README.md#hard-speaker-safety-guarantees).

## Blueprint 1: Budget 2.0 garage stereo

**Who it is for:** you want music in the garage from two speakers, with as few parts as possible. Start here if you are not
sure: you can add a sub later, but then you need a DAC with more outputs.

### Parts

| Part | Generic class |
|---|---|
| DAC | 2-channel USB DAC, class-compliant, with line outputs |
| Amplifier | Stereo amplifier, about 50 W per channel, with a volume knob you can reach |
| Speakers | Two passive bookshelf speakers (about 86 dB at 1 W and 1 m), or two passive PA mains (about 95 dB) |
| Pads | Two inline attenuators, if the DAC is too hot for the amplifier |
| Host | Linux x86_64 computer; see [what else you need](../hardware-compatibility.md#what-else-you-need) |

### Signal flow

```
Player -> cut-only EQ -> limiter -> USB DAC out 1 -> pad -> amplifier L -> left speaker
                                    USB DAC out 2 -> pad -> amplifier R -> right speaker
```

### Check it

Does the DAC overdrive the amplifier? Here the amplifier needs 1 Vrms for full power, and the DAC delivers 2:

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.0
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.0 --analog-pad-db -7
```

```text
  Amplifier input  1.000 Vrms (+2.22 dBu) for full power: CLIPS from -6.02 dBFS up (6.02 dB too much)
```

```text
  Amplifier input  1.000 Vrms (+2.22 dBu) for full power: no clipping, 0.98 dB of margin
```

A pad is better than a digital trim, because it lowers the hiss too.

Is 50 W enough? Compare the two kinds of speakers at the same level:

```sh
garage-audio loudness budget --sensitivity 86 --amp-watts 50 --thermal-watts 40 --distance-m 3 --target-spl 80
garage-audio loudness budget --sensitivity 95 --amp-watts 50 --thermal-watts 40 --distance-m 3 --target-spl 80
```

```text
  Headroom margin: 4.5 dB
```

```text
  Headroom margin: 13.5 dB
```

Both reach 80 dB. The PA mains have 9 dB more to spare, because they are 9 dB more sensitive. That often helps more than a
bigger amplifier.

Where do the speakers go? A wall behind or beside a speaker causes a dip in the bass:

```sh
garage-audio room-modes sbir --front-wall 0.6 --side-wall 1.0
```

```text
  front wall  0.60 m (2.0 ft)     null   142.9 Hz  reinforcement   285.8 Hz
  side wall   1.00 m (3.3 ft)     null    85.8 Hz  reinforcement   171.5 Hz
```

Try other distances, and avoid the same distance to both walls: the two dips would then fall on the same frequency.

### Safety notes

- **Small speakers have no protection from deep bass here.** Without a sub, they get the full range. If the cones move a lot,
  turn down.
- PA mains are loud with little power. Start lower than you would with bookshelf speakers.
- Give the thermal limit of the speaker with `--thermal-watts`, not only the power of the amplifier.
- Many garages have dust, moisture and power tools. Keep the electronics off the floor, and never turn up to drown out a tool:
  wear hearing protection.

Wiring and first power-on: [stereo recipe](../recipes/stereo-2.0.md). EQ comes last, and only after
[checking the microphone and the sweeps](use-cases.md#5-check-the-microphone-and-the-sweeps-before-any-eq).

## Blueprint 2: 2.1 active subwoofer workshop

**Who it is for:** you have a workshop with two main speakers and want real bass from one powered sub, without strain on the
mains.

### Parts

| Part | Generic class |
|---|---|
| DAC | 4-channel USB audio interface with four separate line outputs |
| Amplifier | Stereo power amplifier for the mains |
| Mains | Two passive bookshelf speakers |
| Subwoofer | One powered 12-inch sealed sub with a line or LFE input |
| Pads | One per output that is too hot: studio interfaces usually are |
| Microphone (optional) | USB measurement microphone with its calibration file |

### Signal flow

```
                +-> high-pass 80 Hz -----------> limiter -> out 1 -> pad -> amplifier L -> left main
Player -> EQ ---+-> high-pass 80 Hz -----------> limiter -> out 2 -> pad -> amplifier R -> right main
                +-> L+R -> low-pass 80 Hz -----> limiter -> out 3 -> pad -> powered sub
                           + trim + delay                   out 4    not used
```

On the sub itself: gain at minimum, low-pass fully open or bypassed, phase 0, auto-standby off. Otherwise there are two
crossovers in a row.

### Match the levels and lay out the channels

A studio interface can deliver +16 dBu, far more than many amplifiers take:

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4 --analog-pad-db -12
```

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: CLIPS from -10.86 dBFS up (10.86 dB too much)
```

```text
  Amplifier input  1.400 Vrms (+5.14 dBu) for full power: no clipping, 1.14 dB of margin
```

Run it again with the input sensitivity of the sub: it has its own amplifier. Then save the plan and audit both parts:

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4 --analog-pad-db -12 --json > gain.json
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --trims-json '{"sub": -1}'
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --trims-json '{"sub": -1}' --json > matrix.json
garage-audio gain-staging audit --plan-json gain.json
garage-audio gain-staging audit --plan-json matrix.json
```

```text
  left   DAC channel 0 (output 1 counted from 1), from left 0.00 dB
  right  DAC channel 1 (output 2 counted from 1), from right 0.00 dB
  sub    DAC channel 2 (output 3 counted from 1), from left -7.02 dB + right -7.02 dB
```

The sub gets left and right, each 6.02 dB lower so that the sum stays below full scale. The other 1 dB is the trim from the
next step. **The matrix contains no crossover and no limiter.**

### Choose the crossover and align the sub

The [crossover advisor](../crossover-advisor.md) has no command, so this uses Python. In this example the mains are 3 m from the
seat and the sub is 2 m away:

```sh
python3 -B - <<'EOF'
from garage_audio.crossover_advisor import advise_crossover, advise_subwoofer_alignment, audit_crossover_plan

plan = advise_crossover('2.1', main_driver='bookshelf-6.5', sub_driver='sealed-sub-12', requested_main_sub_hz=80)
print('crossover', plan['crossovers'], 'trims', plan['trims_db'])
print('safe:', audit_crossover_plan(plan)['safe'])

start = advise_subwoofer_alignment(3.0, 2.0, 80)
print('from the distances:', start['total_delay_ms'], start['recommended_polarity'])

# After a measurement: with the first delay active, the sub still leads by 30 degrees at 80 Hz.
final = advise_subwoofer_alignment(3.0, 2.0, 80, measured_phase_diff_deg=30)
print('with the measured phase:', final['total_delay_ms'], final['recommended_polarity'])
EOF
```

```text
crossover {'main_sub_hz': 80.0} trims {'main': 0.0, 'sub': -1.0}
safe: True
from the distances: {'main': 0.0, 'sub': 2.9155} normal
with the measured phase: {'main': 0.0, 'sub': 3.9572} normal
```

The closer speaker waits for the farther one. **The distances are only a start:** the electronics in a powered sub can add delay
of their own. The trim assumes the same amplifier gain for mains and sub, which is rarely true for a powered sub. Set the gain on
the sub by ear or with a measurement.

### Safety notes

- **Use the line or LFE input of the sub** for a DAC output, never its speaker-level input.
- **For a ported sub, use a different driver in the plan.** Below its port tuning the cone is not protected and needs a subsonic
  high-pass. The preset `ported-sub-15` adds one. For your own sub, give `enclosure` and `port_tuning_hz`, as in the
  [advisor examples](../crossover-advisor.md#driver-archetypes).
- Leave output 4 unconnected. It is silent only as long as no other configuration uses it.
- If the bass is thin near 80 Hz, compare both polarities at the seat. Do not turn the sub up to fill a cancellation.

Wiring and first power-on: [2.1 recipe](../recipes/sub-2.1.md). EQ for the room:
[cookbook recipe 1](use-cases.md#cut-the-peaks-of-the-room).

## Blueprint 3: Active bi-amp 2-way with two subs

**Who it is for:** you have built systems before, your speakers have separate connections for woofer and tweeter, and you can
write and check a CamillaDSP configuration yourself.

> **The Docker stack cannot play this system.** Its layouts have at most four outputs, and bi-amp with a subwoofer is
> [not supported](../recipes/README.md#not-supported). Nothing in this project then enforces the tweeter high-pass or the
> limiter for you. If you want that protection, build the four-output [bi-amp recipe](../recipes/bi-amp.md) without subs.

### Parts

| Part | Generic class |
|---|---|
| DAC | 6-channel or 8-channel USB audio interface; all outputs on **one** device, so that they share a clock |
| Amplifiers | Four channels of the same model: two for the woofers, two for the tweeters |
| Mains | Two 2-way speakers, for example a 10-inch PA woofer and a 1-inch compression driver, **with the passive crossover removed or bypassed** |
| Tweeter protection | Two non-polarised series capacitors, as a second line of defence |
| Subwoofers | Two powered subs of the same model. This example uses ported ones, tuned to 35 Hz |
| Microphone | Measurement microphone and a timing reference (loopback or acoustic) |

### Signal flow

```
         +-> band-pass 80 to 1600 Hz ------------------> limiter -> out 1, 2 -> amplifier -> woofers L, R
Player --+-> HIGH-PASS 1600 Hz -> trim ----------------> limiter -> out 3, 4 -> amplifier -> capacitor -> tweeters L, R
         +-> L+R -> subsonic -> low-pass 80 Hz --+-----> limiter -> out 5 -> powered sub 1
                                                 +-----> limiter -> out 6 -> powered sub 2
                                                   (each sub: own trim, polarity and delay)
```

### Fix the tweeter high-pass first

**A tweeter high-pass of at least 800 Hz is mandatory**, and 800 Hz is too low for many tweeters. The limit is the highest of
800 Hz, twice the resonance of the tweeter, and the lowest crossover its maker allows. The first two are calculated; the third
you must look up:

```sh
python3 -B - <<'EOF'
from garage_audio.crossover_advisor import advise_crossover, audit_crossover_plan

drivers = {'main_driver': 'garage-pa-10', 'tweeter_driver': 'compression-driver-1in', 'sub_driver': 'ported-sub-15'}

too_low = advise_crossover('biamp-2way-sub', requested_tweeter_hz=500, **drivers)
print(too_low['safety_enforced'])

plan = advise_crossover('biamp-2way-sub', requested_tweeter_hz=1600, requested_main_sub_hz=80, **drivers)
print(plan['crossovers'], 'subsonic', plan['subsonic_hpf_hz'], 'Hz')
print('trims', plan['trims_db'])
print('safe:', audit_crossover_plan(plan)['safe'])

# What the audit says if somebody removes the high-pass:
plan['bands']['tweeter'].remove('tweeter_highpass')
print('safe without the high-pass:', audit_crossover_plan(plan)['safe'])
EOF
```

```text
['Tweeter high-pass raised from the requested 500 Hz to the protection floor of 1000 Hz.']
{'main_sub_hz': 80.0, 'tweeter_hz': 1600.0} subsonic 24.5 Hz
trims {'main': 0.0, 'tweeter': -12.0, 'sub': 0.0}
safe: True
safe without the high-pass: False
```

The tweeter is 12 dB more sensitive than the woofer in this example, so it gets -12 dB. It also makes the hiss of the DAC more
audible:

```sh
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4 --speaker-sensitivity 107 --distance-m 1.5
garage-audio gain-staging analyze --dac-preset studio_interface_16dbu --amp-sensitivity 1.4 --speaker-sensitivity 107 --distance-m 1.5 --analog-pad-db -12
```

```text
  DAC noise        19.8 dB SPL at 1 m, 16.2 dB SPL at 1.5 m: low
```

```text
  DAC noise        7.8 dB SPL at 1 m, 4.2 dB SPL at 1.5 m: inaudible
```

A pad lowers the hiss, a digital trim does not. Use the same pads on the woofers, or correct the trims for the difference.

### Align the two subs

This calculates two subs in the front corners of an empty room:

```sh
garage-audio multisub optimize --preset garage_dual_corners --ported-tuning-hz 35
garage-audio multisub optimize --preset garage_dual_corners --ported-tuning-hz 35 --json > subs.json
garage-audio multisub audit --file subs.json --ported-tuning-hz 35
```

```text
  sub_1: delay 0.00 ms, normal polarity, trim -5.00 dB, subsonic high-pass 24.5 Hz
  sub_2: delay 12.95 ms, inverted polarity, trim 0.00 dB, subsonic high-pass 24.5 Hz
Between seats: 3.96 dB -> 3.02 dB
```

**Do not copy these values to a real system.** Measure each sub alone at every seat, with phase and one timing reference, and
use [your own file](use-cases.md#use-your-own-measurements). Always give the port tuning: without it the plan has no subsonic
high-pass. Afterwards, align both subs **as a group** with the mains: add the same extra delay to both, or delay the woofers and
tweeters together.

### Lay out the DAC channels

The planner has a topology for bi-amp with **one** sub, not two. So plan it once for each sub, each time with that sub's channel
and trim, and combine the two mixers by hand:

```sh
garage-audio gain-staging matrix --topology biamp_2way_sub --dac-channels 8 --index-base 1 \
  --map-json '{"woofer_left": 1, "woofer_right": 2, "tweeter_left": 3, "tweeter_right": 4, "sub": 5}' \
  --trims-json '{"tweeter_left": -12, "tweeter_right": -12, "sub": -5}' --json > matrix-sub-1.json
garage-audio gain-staging matrix --topology biamp_2way_sub --dac-channels 8 --index-base 1 \
  --map-json '{"woofer_left": 1, "woofer_right": 2, "tweeter_left": 3, "tweeter_right": 4, "sub": 6}' \
  --trims-json '{"tweeter_left": -12, "tweeter_right": -12, "sub": 0}' --json > matrix-sub-2.json
garage-audio gain-staging audit --plan-json matrix-sub-1.json
garage-audio gain-staging audit --plan-json matrix-sub-2.json
python3 -B - <<'EOF'
import json

channels = {}
for name in ('matrix-sub-1.json', 'matrix-sub-2.json'):
    with open(name) as file:
        for channel in json.load(file)['matrix']['channels']:
            channels[channel['dac_channel_1based']] = channel
for output, channel in sorted(channels.items()):
    floor = f"high-pass of at least {channel['min_hpf_hz']:g} Hz" if channel['is_tweeter'] else ''
    print(f"output {output}  {channel['role']:<14} trim {channel['trim_db']:6.2f} dB  {floor}".rstrip())
EOF
```

```text
output 1  woofer_left    trim   0.00 dB
output 2  woofer_right   trim   0.00 dB
output 3  tweeter_left   trim -12.00 dB  high-pass of at least 800 Hz
output 4  tweeter_right  trim -12.00 dB  high-pass of at least 800 Hz
output 5  sub            trim  -5.00 dB
output 6  sub            trim   0.00 dB
```

A 6-channel interface works too: use `--dac-channels 6`. The combined mixer itself was not audited, only its two halves, so
check that no output appears twice. Each sub also needs its own polarity and delay, which are not in the matrix.

### Safety notes

- **The matrix contains no high-pass.** It only says where one is required. With that mixer alone, the tweeters get full bass and
  are destroyed.
- **The order of the outputs is not the same everywhere.** This planner puts the woofers first. The `bi-amp` layout of the Docker
  stack lists the [**tweeters first**](../hardware-profiles.md#3-write-the-policy). Never carry a channel list from one to the
  other without checking every cable.
- **Test with the tweeters disconnected.** Check the finished configuration with a cheap speaker on the tweeter outputs first.
- **A player without your configuration sends the full range to outputs 1 and 2.** That is why the tweeters are not there. Other
  software may use other outputs, so keep the series capacitors.
- The capacitors are a second line of defence against direct current and thumps. They do not replace the high-pass.
- Remove the metal links between the speaker terminals before you connect two amplifiers.

Details on capacitors, links and amplifier noise: [protect the tweeters first](../recipes/bi-amp.md#protect-the-tweeters-first).

## Blueprint 4: Garage and patio in step

**Who it is for:** you want the same music in the garage and on the patio next to it, without an echo, and without annoying the
neighbors at night.

> **Not verified on real hardware.** The Docker stack plays the garage only. The patio is a separate player that Music Assistant
> can group with it. The stack [does not support](../recipes/README.md#not-supported) two zones on one DAC.

### Parts

| Part | Generic class |
|---|---|
| Garage | The system of blueprint 1 or 2 |
| Patio player | A network player that Music Assistant can group with the garage player, with its own 2-channel DAC or built-in outputs |
| Patio amplifier | Stereo amplifier with its own volume knob, indoors or in a weatherproof enclosure |
| Patio speakers | Two weather-resistant passive speakers |
| Network | Wired to both players if you can; jitter on Wi-Fi makes a fixed delay unreliable |

### Signal flow

```
                      +-> garage player -> DSP (long FIR filter) -> DAC -> amplifier -> garage speakers
Music Assistant group-+                                                                    | open door
                      +-> patio player --> delay --------------> DAC -> amplifier -> patio speakers
```

### Compensate the latency

The garage is later because of its FIR filter and a longer buffer. The planner lets the patio wait:

```sh
garage-audio sync plan --mode open_doorway --zones-json '{
  "zones": [
    {"zone_id": "garage", "preset": "snapcast_local", "fir_taps": 4097, "acoustic_distance_m": 3},
    {"zone_id": "patio", "preset": "snapcast_local", "snapcast_buffer_ms": 380, "acoustic_distance_m": 4}
  ],
  "adjacent_pairs": [{"zone_a": "garage", "zone_b": "patio", "doorway_distance_m": 4}]
}'
```

```text
  garage  latency   482.75 ms, delay 0.00 ms (0 samples at 48000 Hz), slowest
  patio   latency   423.00 ms, delay 59.75 ms (2868 samples at 48000 Hz)
Group latency: 482.75 ms, set by garage
Doorway garage - patio: 4 m, sound arrives 11.66 ms apart
```

That is an estimate from settings. For the real value, play a click in both zones and record it with one microphone at the same
distance from both, at least 3 times. Enter how much **later** than the garage the patio was heard; earlier is negative:

```sh
garage-audio sync calibrate --measurements-json '{
  "reference_zone": "garage",
  "measurements": {"patio": [-58.2, -57.9, -58.0, -58.1, -57.8]}
}' --json > offsets.json
garage-audio sync audit --plan-json offsets.json
garage-audio sync calibrate --measurements-json '{
  "reference_zone": "garage",
  "measurements": {"patio": [-58.2, -57.9, -58.0, -58.1, -57.8]}
}'
```

```text
  garage  reference zone, delay 0.00 ms (0 samples at 48000 Hz), slowest
  patio   offset -58.00 ms (MAD 0.10 ms, 5 of 5 trials, high confidence), delay 58.00 ms (2784 samples at 48000 Hz)
```

You set the delay yourself, in the patio player or its DSP, **in one place only**. It comes on top of any delay that was active
during the measurement. Measure again after a change of buffer, filter or network. If the trials vary by several milliseconds, a
fixed delay will not hold.

### At the door

In the doorway you hear both zones, even if they are in perfect sync, because one of them is farther away:

| Arrival apart | What you hear |
|---|---|
| Below 1 ms (0.34 m) | One sound |
| 1 to 30 ms (0.34 to 10.3 m) | One sound, but coloured: some frequencies cancel (comb filtering) |
| Above 30 ms (10.3 m) | A separate echo, because the ear no longer fuses both (Haas effect) |

The 4 m of this example are in the second row. If the patio speakers are at the far end, it becomes the third:

```sh
garage-audio sync plan --mode open_doorway --zones-json '{
  "zones": [
    {"zone_id": "garage", "preset": "snapcast_local", "acoustic_distance_m": 3},
    {"zone_id": "patio", "preset": "snapcast_local", "acoustic_distance_m": 4}
  ],
  "adjacent_pairs": [{"zone_a": "garage", "zone_b": "patio", "doorway_distance_m": 12}]
}'
```

```text
Doorway garage - patio: 12 m, sound arrives 34.99 ms apart
```

**No delay fixes this for both sides:** what helps one makes the other worse. Align the zones for the places where people sit.
Then lower the zone you hear less of, turn its speakers away from the door, put patio speakers near the door instead of far from
it, or close the door.

### Quiet hours and a sleep timer

On the running system, a rule caps the volume at night and a timer ends playback. This block tries both offline, without storing
anything:

```sh
python3 -B - <<'EOF'
from datetime import datetime, timedelta, timezone
from garage_audio.playback_schedules import create_rule, create_timer, evaluate

night = create_rule('night', 'Night', 'all', '22:00', '07:00', max_volume_pct=30)
evening = datetime(2026, 7, 3, 21, 30, tzinfo=timezone.utc)
timer = create_timer(evening.timestamp(), 60, action='stop')

for minutes in (0, 45, 60):
    moment = evening + timedelta(minutes=minutes)
    result = evaluate({'rules': [night], 'sleep_timer': timer}, moment)
    print(moment.strftime('%H:%M'), 'ceiling', result['volume_ceiling_pct'], 'action', result['playback_action'])
EOF
```

```text
21:30 ceiling None action None
22:15 ceiling 30 action None
22:30 ceiling 30 action stop
```

On the real system, ask an agent, or use the tools `schedule_save` and `playback_sleep_timer_set`:

- **A rule does nothing by itself.** Something must call `schedule_evaluate` with `apply: true` regularly, for example every
  minute.
- **`playback_sleep_timer_set` stops playback on its own**, but a dashboard restart drops it. The stored timer of
  `sleep_timer_set` survives a restart and acts only through `schedule_evaluate`.
- **The volume ceiling is for the garage player.** Set the patio volume in Music Assistant or on its amplifier, and check once
  that the patio also stops when the timer ends.

More: [quiet hours](../playback-schedules.md), and
[how to keep quiet music from sounding thin](use-cases.md#3-listen-late-at-night-without-losing-the-bass).

### Safety notes

- **Outdoor mains power is dangerous.** Use an outlet with residual-current protection (RCD or GFCI) and equipment rated for the
  place. If in doubt, ask an electrician.
- Outdoors there are few walls to support the bass, and it sounds thinner. Do not make up for it with a boost or more volume.
- Lower the patio first at night: sound outside reaches the neighbors directly.
- Sync only delays, from 0 to 1000 ms. It changes no level.

## Where next

- [Real-world use-case cookbook](use-cases.md): the same planners by task, and what an agent does for you
- [Quickstart](quickstart.md): what you can run today, and what the full stack still needs
- [The `garage-audio` command](cli.md): every command and its exit status
- [Connecting MCP clients](mcp.md): let an agent use these planners
- [Recipes](../recipes/README.md): wiring, configuration and first power-on for 2.0, 2.1, 2.2 and bi-amp
- [Hardware compatibility](../hardware-compatibility.md) and [hardware profiles](../hardware-profiles.md): choose and describe
  your DAC
- [Measurement QA](../measurement-qa.md): check the microphone and the sweeps before any EQ
- [Profile bundles](../profile-bundles.md): move a finished setup to another system
- The planners in detail: [gain staging](../gain-staging.md), [crossover advisor](../crossover-advisor.md),
  [multi-subwoofer optimizer](../multisub-optimizer.md), [zone sync](../zone-sync.md), [loudness](../loudness-planner.md)
