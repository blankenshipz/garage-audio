# Add a second subwoofer

How to go from one subwoofer to two in a 2-car or 3-car garage: where to put them, how to measure them, how to calculate delay, polarity
and trim, and how to protect ported subs and the garage door. A small script does the calculation and checks the result.

> **Status:** the example data is **synthetic**: calculated for an empty rectangular room, not measured. **Nothing on this page was played
> on speakers or loaded into CamillaDSP.** The index in [docs/README.md](../README.md) does not list this page yet.

| File | What it is |
|---|---|
| [`optimize_garage_subs.py`](../../examples/multi-sub/optimize_garage_subs.py) | The script. Python 3.13, no other packages |
| [`example-dual-sub-measurements.json`](../../examples/multi-sub/example-dual-sub-measurements.json) | Synthetic data: two ported subs and two seats in a 2-car garage |
| [`test_multi_sub_example.py`](../../examples/multi-sub/test_multi_sub_example.py) | Its tests |
| [`active-biamp-dual-sub.yml`](../../examples/dsp-profiles/active-biamp-dual-sub.yml) | The [starter profile](starter-dsp-profiles.md#active-biamp-dual-sub) that takes the result |

- **Nothing here plays or applies anything.** The script reads one file and prints text.
- **Only cuts.** Trims and EQ stay at or below 0 dB, delays from 0 to 25 ms.
- **A pass is not a permission to play loud.** Do the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) first.

## Try it

Run every command from the root of the checkout:

```sh
python3 examples/multi-sub/optimize_garage_subs.py
```

A part of the output:

```text
rear_right_sub
  delay_ms        17.50
  polarity        inverted
  trim_db         -8.00
  subsonic HPF    ButterworthHighpass, order 4, 19.6 Hz (port tuned to 28 Hz)

Seat to seat      3.66 -> 1.92 dB: 1.75 dB less (47.7 %)
Flatness          5.26 -> 3.19 dB
Level             -6.86 dB relative to the unaligned subs
```

`front_left_sub` stays at 0 ms, normal polarity and 0 dB. **Do not copy these values:** they belong to a calculated room.

## Why two subs

Below about 100 Hz, the room decides the bass. Standing waves make a note loud at the workbench and weak two steps away.

- **EQ cannot fix that.** It changes all seats alike, so a cut for one seat also removes bass at the other.
- **A second sub can.** It excites the same modes from another place. Delay, polarity and trim decide how the two add up at each seat.
- **The goal is less difference, not more level.** The number to watch is `seat_std_db`, the standard deviation between the seats, averaged
  over the frequencies. In the example the subs even get 6.86 dB quieter. Lower the main speakers to match; do not boost the subs.

More: [how the optimizer works](../multisub-optimizer.md#how-it-works).

## 1. Place the subs

Try these positions in this order, with both subs on the floor and of the same type:

| Placement | Good for | Watch out for |
|---|---|---|
| **Midpoints of opposite walls** | The most even bass: the odd modes between these walls cancel | The middle of the garage door is not usable, so use the side walls |
| **Diagonal corners** | A garage where the middle of the walls is full | One sub can end up next to the door |
| **Both front corners** | Most output, away from the door | The seats can differ more before the alignment |

Then compare them for your own garage and seats. For these two garages, with two seats each, the optimizer predicts:

| Placement | 2-car, 6.1 x 6.1 m | 3-car, 9.1 m wide, 6.1 m deep |
|---|---|---|
| Midpoints of the side walls | 2.73 -> 2.33 dB | 3.91 -> 1.77 dB |
| Diagonal corners | 2.59 -> 1.65 dB | 1.74 -> 1.58 dB |
| Front corners | 3.93 -> 1.79 dB | 3.57 -> 2.38 dB |

These are values of `seat_std_db`, before and after the alignment. **No placement wins everywhere**, and other seats change the order.
They are calculated at 24 points per octave, so the 2-car diagonal differs a little from the example file, which has one point per hertz.

- **2-car garage:** the room is almost square, so length and width modes fall on the same frequencies. Start with the side walls, and try the
  diagonal if the workbench still differs.
- **3-car garage:** the seats are further apart and the lowest mode is near 19 Hz. Start with the middle of the two side walls. If one bay
  still has weak bass, three or four subs help more than settings; the optimizer takes up to 4.
- **Keep both subs out of the way** of cars, doors, the opener and heaters, and the cables off the driving path.

To calculate your own garage, write its size, subs and seats in metres into a file. Positions are `[x, y, z]` from one floor corner. Here `x`
runs from the front wall to the door:

```sh
echo '{"dimensions_m": [6.1, 9.1, 2.7], "subs_m": [[3.05, 0.4, 0.35], [3.05, 8.7, 0.35]], "seats_m": [[1.6, 3.4, 1.2], [3.4, 6.0, 1.2]]}' > /tmp/three-car.json
python3 -m garage_audio.cli multisub optimize --file /tmp/three-car.json --ported-tuning-hz 28
```

For the modes of the room and more placement advice:

```sh
python3 -m garage_audio.cli room-modes analyze --length 6.1 --width 9.1 --height 2.7 --subs 2
```

A calculation helps to choose where to start. It does not replace the measurement.

## 2. Measure each sub alone

You need one curve for every sub at every seat, with level **and** phase: 2 subs and 2 seats make 4 sweeps. Use a program that exports phase
and has a timing reference.

1. **Protect the subs first.** Set the subsonic high-pass of every ported sub, and keep the limiters. Use the same high-pass on both subs, so
   that it does not change the difference between them.
2. **Set the subs to neutral:** no delay, trim, EQ or inverted polarity. Give each its own output, and do not change a gain until the last
   sweep is done.
3. **Mute everything except one sub.**
4. **Play the sweep at -12 dBFS or below.** That is a ceiling, not a target: start much lower. If the microphone hears too little, raise its
   preamp gain.
5. **Keep one timing reference for all sweeps**, such as a loopback or the same main speaker as acoustic reference. It must not move.
6. **Measure at ear height at the first seat, then at the next one**, with the microphone in exactly the same place for each sub.
7. **Repeat for the other sub.** Then measure one sweep again: if it differs, start over.

> **Keep the arrival time in the phase.** Do not shift each measurement to its own start, and do not export minimum phase. Both remove the
> time difference that the alignment is about. The script cannot notice this.

How to handle the microphone and check the sweeps: [measurement walkthrough](measurement-walkthrough.md#safety-first) and
[measurement QA](../measurement-qa.md).

## 3. Write your file

Copy [the example](../../examples/multi-sub/example-dual-sub-measurements.json) to a place outside the repository and replace every value.

| Key | Required | Content |
|---|---|---|
| `measurement` | Yes | [Measured responses](../multisub-optimizer.md#measured-responses): `freqs_hz`, `sub_names`, `seat_names` and `responses[sub][seat]`. A curve has `mag_db` and `phase_deg`, or `re` and `im` |
| `subs` | Yes | For each sub, in the order of `sub_names`: `name`, `enclosure` (`ported` or `sealed`), and `port_tuning_hz` if it is ported |
| `subs[].cabinet` | No | `preset` or `driver`, `vb_liters`, `port` and `input_power_watts`, as for the [enclosure advisor](../enclosure-advisor.md#driver) |
| `garage` | No | [Rattle input](../vibration-advisor.md#rattle-input) |
| `isolation_mounts` | No | [Mount input](../vibration-advisor.md#mount-input) |
| `mains_alignment` | No | `main_distance_m`, `sub_distance_m` and `crossover_hz`, as for the [crossover advisor](../crossover-advisor.md#subwoofer-delay) |
| `description` | No | One line of text |

For measured data, **remove `source` and `room` from `measurement`**. Otherwise the report still calls it synthetic. An unknown key is refused.

**State `ported` and the tuning correctly.** Nothing in a measurement tells the script that a sub has a port.

## 4. Calculate and check

With your own file, give its path as the first argument. As JSON, for a script or an agent:

```sh
python3 examples/multi-sub/optimize_garage_subs.py examples/multi-sub/example-dual-sub-measurements.json --json > /tmp/multi-sub-report.json
```

`--max-peq` sets how many cuts for all subs are allowed, from 0 to 6. The default is 2. Cuts make the bass flatter, not more alike at the
seats, and they cost level. Without any:

```sh
python3 examples/multi-sub/optimize_garage_subs.py --max-peq 0
```

| Exit status | Meaning |
|---|---|
| 0 | Every safety limit is kept. A rattle or a cabinet warning can still need work |
| 1 | A safety violation: a delay outside 0 to 25 ms, a gain above 0 dB, a ported sub without its subsonic high-pass, or a cabinet check that fails |
| 2 | The file is missing, is not JSON or has missing or wrong fields, or an option is wrong |

Errors go to standard error. Read the notes of the report too: they say what got worse.

The built-in command does the same alignment for the bare measurement, without the cabinet and rattle checks. It can also audit the
report that you just saved:

```sh
python3 -c 'import json; print(json.dumps(json.load(open("examples/multi-sub/example-dual-sub-measurements.json"))["measurement"]))' > /tmp/multi-sub-measurement.json
python3 -m garage_audio.cli multisub optimize --file /tmp/multi-sub-measurement.json --ported-tuning-hz 28 --max-peq 2
python3 -m garage_audio.cli multisub audit --file /tmp/multi-sub-report.json --ported-tuning-hz 28
```

All options: [`multisub` in the CLI guide](cli.md#multisub).

## 5. Put it into CamillaDSP

This is for a CamillaDSP that you run yourself. Work in a copy of
[`active-biamp-dual-sub.yml`](../../examples/dsp-profiles/active-biamp-dual-sub.yml), outside the repository. In the report, preview channel 0
is the first sub and 1 the second. In this profile they are **outputs 4 and 5**. Outputs 0 and 1 are the tweeters: never put a sub filter
or a sub cable there.

Replace the placeholders `sub_1_delay`, `sub_2_delay`, `sub_1_peq_1` and `sub_2_peq_1`. With the values of the example, the changed filters
are:

```yaml
filters:
  sub_subsonic:                 # one filter for both subs, see "Protect ported subs"
    type: BiquadCombo
    parameters: {type: ButterworthHighpass, freq: 22.4, order: 4}
  sub_1_trim:
    type: Gain
    parameters: {gain: 0.0, inverted: false, scale: dB}
  sub_2_trim:                   # trim and polarity in one filter
    type: Gain
    parameters: {gain: -8.0, inverted: true, scale: dB}
  sub_2_delay:
    type: Delay
    parameters: {delay: 17.5, unit: ms, subsample: true}
  sub_peq_1:                    # the same cuts on both subs
    type: Biquad
    parameters: {type: Peaking, freq: 56, gain: -7.5, q: 8.0}
  sub_peq_2:
    type: Biquad
    parameters: {type: Peaking, freq: 29, gain: -5.5, q: 3.0}
  mains_delay:                  # see "Align the group with the mains"
    type: Delay
    parameters: {delay: 2.33, unit: ms, subsample: true}
```

Keep the other filters of the profile. The steps of the pipeline become:

```yaml
  - type: Filter
    channels: [0]
    names: [tweeter_highpass, mains_delay, output_limiter]
  - type: Filter
    channels: [1]
    names: [tweeter_highpass, mains_delay, output_limiter]
  - type: Filter
    channels: [2]
    names: [woofer_highpass, woofer_lowpass, woofer_peq_1, mains_delay, output_limiter]
  - type: Filter
    channels: [3]
    names: [woofer_highpass, woofer_lowpass, woofer_peq_1, mains_delay, output_limiter]
  - type: Filter
    channels: [4]
    names: [sub_subsonic, sub_lowpass, sub_1_trim, sub_peq_1, sub_peq_2, output_limiter]
  - type: Filter
    channels: [5]
    names: [sub_subsonic, sub_lowpass, sub_2_trim, sub_2_delay, sub_peq_1, sub_peq_2, output_limiter]
```

- **`output_limiter` stays last** on every output. Put everything else before it.
- **A trim is a `Gain` in dB**, at 0 or below. `inverted: true` turns the polarity. Do not swap the cable as well.
- **A sub with 0 ms needs no delay filter.**

Then [lint your copy](starter-dsp-profiles.md#check-a-profile) with both tweeters, both ported subs and the port tuning named. Start with
the amplifiers turned down.

### Align the group with the mains

The delays of the plan are **relative to each other**. They say nothing about the main speakers. The report gives a first value from the
distances:

```text
Delay for the mains        2.33 ms
Extra delay for every sub  0.00 ms
```

| What is late | What to do |
|---|---|
| The mains | Add the same delay to **every** sub, so that their difference stays. The total for each sub must not exceed 25 ms |
| The subs | Delay all other outputs instead: 0 to 3 in this profile, tweeters and woofers alike |

**Never use a negative delay**: nothing can be played before it arrives. If the polarity of the group has to change, turn **every** sub
around.

The distance ignores the filters, the cabinets and the electronics. With a long delay on one sub, "the distance of the subs" is also only
a rough idea. So measure the mains and the aligned group around the crossover and use the [phase advisor](../phase-advisor.md). A
[stored configuration](../audio-configuration.md) of Garage Audio accepts at most 20 ms, less than the 25 ms of the plan.

## 6. Protect ported subs

Below the port tuning, the air in the port no longer holds the cone back. The cone then moves much further and can be damaged. Every ported
sub therefore needs a subsonic high-pass. Three parts of the project look at it, with different numbers. For a port tuned to 28 Hz:

| Who | Rule | At 28 Hz |
|---|---|---|
| Optimizer | Sets 0.7 x tuning, Butterworth, 24 dB per octave | 19.6 Hz |
| [Enclosure advisor](../enclosure-advisor.md#subsonic-filter) | Recommends 0.8 x tuning, warns below 0.75, fails below 0.65 | 22.4, 21 and 18.2 Hz |
| Starter profile | Placeholder at the tuning | 28 Hz |

So `warn` for both cabinets is **expected** in the example. A `fail` is a safety violation, and the script then ends with exit status 1.

**22.4 Hz is the better choice here:** it satisfies all of them, and gives up only a little of the lowest bass. Use the same corner on both
subs. The same filter on both changes nothing between them, but a different one on each shifts their phase and spoils the alignment.
If the two subs have different ports, protect both for the higher tuning, and measure them with that filter on.

The filter limits the cone travel below the tuning, not the power. See the [limiter advisor](../limiter-advisor.md).

## 7. Stop the garage door from rattling

In the example, `rear_right_sub` stands near the door, at a peak level of 104 dB. The report says:

```text
Mounts: ok
Rattle: action_required
```

That is **advice, not a safety violation**, so the exit status is still 0. It does mean that there is work to do, in this order:

1. **Fix the loose parts.** Nylon rollers, tight bolts on tracks, brackets and hinges, and a good weatherstrip. Line and latch the drawers of
   the tool chest. **Leave the springs and cables of the door to a professional.**
2. **Move the sub away from the door.** Then measure again and calculate a new plan, because the old one is for the old position.
3. **Lower the level** until the parts are fixed.

**Isolation mounts do not stop this.** They act on vibration in the floor, but the door rattles from bass in the air, mostly from 35 to
80 Hz. On a concrete slab, mounts mainly stop the cabinet from creeping. They are "ok" here because they do not make anything worse. More:
[vibration advisor](../vibration-advisor.md#rattle-sources).

## 8. Verify by measuring

1. Keep the profile that works now, so that you can go back.
2. Load the new one with the amplifiers turned down, and check with a quiet signal that each output drives the right speaker.
3. Measure **both subs together** at every seat, at -12 dBFS or below.
4. Compare the curves of the seats with each other. They should be closer together, about as much as predicted.
5. If they are not, go back. The usual causes are a lost timing reference, swapped outputs and a polarity turned twice.

**Do not boost a dip that remains.** Move a sub or a seat. Pass criteria: [measure, improve, verify](measure-improve-verify.md).

## Ask an agent

The [ops MCP server](mcp.md#ops-mcp) has these tools, all read-only. [Connect your client](mcp-client-setup.md) first.

| Tool | For |
|---|---|
| `multisub_optimize`, `multisub_simulate`, `multisub_audit` | Alignment, prediction and safety check |
| `enclosure_design` | A ported cabinet with its subsonic filter |
| `crossover_plan_generate`, `crossover_plan_audit` | Crossover, and the delay between mains and subs |

There is **no MCP tool for vibration**. Only an agent with a shell in the checkout can run that part.

**Compare placements before you move anything:**

```text
Use only read-only tools. Apply nothing and play nothing.

Garage: 6.1 x 6.1 x 2.7 m. Seats at [1.6, 3.4, 1.2] and [3.4, 2.7, 1.2].
Two ported subs, both tuned to 28 Hz.

Call multisub_optimize three times with dimensions_m, seats_m and ported_tuning_hz 28, and these subs_m:
1. side walls: [[3.05, 0.4, 0.35], [3.05, 5.7, 0.35]]
2. diagonal corners: [[0.5, 0.5, 0.35], [5.6, 5.6, 0.35]]
3. front corners: [[0.5, 0.5, 0.35], [0.5, 5.6, 0.35]]
Show seat_std_db before and after, headroom_delta_db, and the delay, polarity and trim of each sub in a table.
Say clearly that this is a calculated room and not a measurement.
```

**Align from measurements:**

```text
Use only read-only tools. Apply nothing and play nothing.

Read examples/multi-sub/example-dual-sub-measurements.json. From "measurement", take only freqs_hz, sub_names, seat_names and
responses, and give them to multisub_optimize as the argument responses, with ported_tuning_hz 28 and max_peq 2.

1. Check the plan with multisub_audit, again with ported_tuning_hz 28. If safe is false, stop and show the violations.
2. Confirm seat_std_db with multisub_simulate, with the same responses and the plan as alignment.
3. List delay, polarity, trim and subsonic filter of each sub, and every note of the plan.
Never suggest a boost or a negative delay. The data is synthetic, so do not call the result ready for use.
```

**Check the ported cabinets:**

```text
Use only read-only tools.

Call enclosure_design with preset ported_sub_15in, alignment ported, vb_liters 150, fb_hz 28, input_power_watts 100 and
port {"port_diameter_mm": 150, "flared": true}. Do it twice: with subsonic_hpf_hz 19.6 and with 22.4.
Compare the verdict, the warnings and max_safe_power_watts, and explain the difference. A verdict of fail means STOP.
```

**Align the subs with the mains:**

```text
Use only read-only tools. Apply nothing.

Call crossover_plan_generate with topology 2.2, requested_main_sub_hz 80, main_distance_m 2.4 and sub_distance_m 3.2, and
sub_driver {"enclosure": "ported", "port_tuning_hz": 28}. Then check the plan with crossover_plan_audit.
My second sub already has 17.5 ms more delay than the first. Tell me which outputs get more delay. If it is the subs, add it to
both and keep the total at or below 25 ms. If it is the mains, delay every main output. Never use a negative delay.
```

The first and second prompt give slightly different results for the same positions, because the frequencies are not the same. More prompts are
in the [agent prompt library](agent-prompt-library.md).

## Run the tests

```sh
python3 -m unittest examples/multi-sub/test_multi_sub_example.py -v
```

## Where next

- [Multi-subwoofer optimizer](../multisub-optimizer.md): every metric, limit and file format
- [Room modes, boundary nulls and placement](../room-acoustics.md)
- [Starter CamillaDSP profiles](starter-dsp-profiles.md): the complete profile, and how to lint it
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md)
