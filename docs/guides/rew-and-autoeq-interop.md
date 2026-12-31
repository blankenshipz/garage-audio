# Import EQ from REW and AutoEQ

How to bring parametric EQ from [Room EQ Wizard](https://www.roomeqwizard.com/) (REW), or a file in AutoEQ's parametric format, into
CamillaDSP without bringing its boosts along. A small converter reads the text file, keeps the cuts, adds the speaker protection and
checks the result with the [DSP linter](../dsp-linter.md).

> **Status:** the converter is tested with synthetic files and the linter. **No profile from this page has been loaded into CamillaDSP
> or played on speakers**, and the example is not a real REW export: it follows the documented format. The index in
> [docs/README.md](../README.md) does not list this page yet.

| File | What it is |
|---|---|
| [`convert_rew_peq_to_camilladsp.py`](../../examples/rew-interop/convert_rew_peq_to_camilladsp.py) | The converter. Python 3.13, no other packages |
| [`example-rew-generic-peq.txt`](../../examples/rew-interop/example-rew-generic-peq.txt) | Synthetic export with a boost, two shelves and a filter that is off |
| [`test_rew_converter.py`](../../examples/rew-interop/test_rew_converter.py) | Its tests |

- **Nothing here plays or applies anything.** The converter only reads a file and writes text.
- **The profiles are for a CamillaDSP that you run yourself.** The Garage Audio device worker builds its own configuration and does not
  load them. [Garage Audio's own EQ](#use-the-cuts-in-garage-audio-itself) takes the same cuts through its tools.
- **A pass is not a permission to play loud.** Do the [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist)
  first.

## Try it

Run every command from the root of the checkout. This prints a snippet for two speakers:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt
```

The profile goes to standard output. Notes and warnings go to standard error:

```text
Note: Filter 4 is OFF and was skipped.
Note: Filter 6: no Q in the file, so Q 0.7071 is used.
WARNING: Filter 2 (Peaking, 68 Hz, +4 dB) is a boost above 0 dB and was dropped.
```

**A snippet is not safe on its own.** It has no limiter and no crossover. Its comments say how to put it into a complete profile, such
as one of the [starter profiles](starter-dsp-profiles.md): before the limiter, never after it.

## From REW

1. **Measure** with a calibrated microphone, at several positions around the seat. See the
   [measurement walkthrough](measurement-walkthrough.md).
2. **Open the EQ window and choose the equaliser "Generic".** Other equalisers can define Q differently or export another format.
   Set the sample rate to that of your CamillaDSP, if REW lets you choose it.
3. **Allow no boost.** Set the maximum boost of the filter matching to 0 dB, both for one filter and overall. Lower the target until the
   remaining deviations are mostly peaks.
4. **Allow at most 6 filters**, with a Q of 10 or less, and limit the range to the bass. Above a few hundred hertz, one microphone
   position says little about what you hear.
5. **Export the filter settings as text**, from REW's File menu. This is not the export of the measurement, and not REW's own `.req`
   file. Names of menus can differ between versions.
6. **Convert the file.** Convert left, right and sub separately if their filters differ.

## From AutoEQ and Spinorama

[AutoEQ](https://github.com/jaakkopasanen/AutoEq) writes a file whose name ends in `ParametricEQ.txt`, in the format of Equalizer APO:

```text
Preamp: -6.3 dB
Filter 1: ON LSC Fc 105 Hz Gain 6.5 dB Q 0.70
Filter 2: ON PK Fc 125 Hz Gain -2.7 dB Q 0.55
Filter 3: ON HSC Fc 10000 Hz Gain -3.1 dB Q 0.70
```

The converter reads this format too:

```sh
printf 'Preamp: -6.3 dB\nFilter 1: ON LSC Fc 105 Hz Gain 6.5 dB Q 0.70\nFilter 2: ON PK Fc 125 Hz Gain -2.7 dB Q 0.55\n' | python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py /dev/stdin
```

- **AutoEQ's published results are for headphones.** Never use a headphone EQ for speakers. For speakers, use an EQ made from
  measurements of that exact model, such as those behind [Spinorama](https://www.spinorama.org/). Files of that project were not tested
  here; they work only if they have the lines shown above.
- **An EQ for a speaker model does not know your room.** It corrects the speaker, usually over the whole range. Measure the bass at your
  seat afterwards. All filters together count towards the limit of 6 for each speaker.
- **Not supported:** `GraphicEQ`, `FixedBandEQ` files with more than 6 cuts, impulse responses, and Equalizer APO commands such as
  `Channel:` and `Include:`. The converter refuses these commands, because ignoring them would change the result.

## Why only cuts

Garage Audio accepts no EQ gain above 0 dB, from anybody ([safety invariants](safety-invariants.md)):

- **A dip is often a cancellation.** A reflection arrives in opposite phase and removes the direct sound. A boost raises both, so
  [the dip stays](measurement-walkthrough.md#why-the-dips-stay).
- **A boost is expensive.** 6 dB more needs 4 times the amplifier power and, in the bass, twice the cone travel.
- **It uses up headroom.** What was at full scale now hits the limiter, which distorts.

### What to do instead of a boost

In this order:

1. **Move things.** Placement of the speakers, the sub and the seat changes dips that EQ cannot. See
   [room acoustics](../room-acoustics.md) and the [placement advisor](../placement-advisor.md).
2. **Treat the room**, with the [treatment planner](../treatment-planner.md).
3. **Lower the target instead of raising the dip.** If the target is 3 dB lower, a boost of 3 dB becomes no filter at all, and the
   regions around it get cuts. The balance can be the same, only quieter; the volume control makes up for that, as far as your
   amplifier has power left.
4. **Leave it.** A narrow dip is much less audible than a peak.

### What about the preamp?

A negative `Preamp` is not a boost. It lowers the whole level, so that boosts do not go above full scale. A profile with a preamp of
-6 dB and a boost of +4 dB therefore stays below 0 dB, and the linter gives it a warning, not a failure: someone could remove the
preamp later. **The converter does not write such a profile.** It drops the boosts, so a negative preamp is not needed and is left out,
with a note. The music can then be louder than with the original file: turn the volume down before you compare. A positive preamp is
treated like a boost.

### Dropping a boost changes the result

The filters of one file were calculated together. A cut may be there only to correct the edge of a boost next to it. So
**`drop-boosts` is a safe result, but not an equal one.** The better way is to calculate again in REW or AutoEQ with the boost limited
to 0 dB, then convert that file.

| Mode | A boost that is on | Use it for |
|---|---|---|
| `--mode drop-boosts` (default) | Left out, with a warning that names the filter | A first look, or a file that you cannot calculate again |
| `--mode strict` | The whole file is refused with exit status 1, and nothing is written | Scripts, and the final file |

The example has a boost, so strict mode refuses it. A boost that is `OFF` is no problem in either mode.

## Make a complete profile

Two speakers, a limiter on both outputs, checked by the linter:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --lint
```

The last line on standard error is `Verdict: PASS`. If the verdict is `fail`, nothing is written and the exit status is 1.

Another limiter level, and more outputs with the same EQ:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --channels 4 --limiter-db -3 --lint
```

Each output takes the input with the same number, so this profile captures 4 channels.

To write a file, add `--output PATH`. **An existing file is never replaced.** Then set both device names and the formats: `hw:CAPTURE_PLACEHOLDER`
and `hw:PLAYBACK_PLACEHOLDER` do not exist on any system.

### Bi-amped speakers

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --biamp --tweeter-hpf 2500 --woofer-lpf 2500 --lint
```

| Output | Label | Filters, in order |
|---|---|---|
| 0 | `woofer_left` | EQ, low-pass, limiter |
| 1 | `tweeter_left` | EQ, high-pass, limiter |
| 2 | `woofer_right` | EQ, low-pass, limiter |
| 3 | `tweeter_right` | EQ, high-pass, limiter |

The EQ comes before the split, because REW measured the whole speaker. Both crossover filters are fourth-order Linkwitz-Riley.

> **A swapped cable sends bass to a tweeter and can destroy it at once.** This order is not that of the
> [bi-amp starter profile](starter-dsp-profiles.md#active-biamp-dual-sub). Leave the tweeters disconnected until every output is
> identified: [protect the tweeters](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).

A high-pass below 800 Hz is refused. **800 Hz is a limit, not a recommendation:** take the crossover from the data sheet of the tweeter.
The profile does not match the levels or delays of the drivers.

## What the converter accepts

| In the file | In CamillaDSP |
|---|---|
| `PK` | `Peaking` |
| `LS`, `LSC` | `Lowshelf`, with Q 0.7071 if there is none |
| `HS`, `HSC` | `Highshelf`, the same |
| `LS 6dB`, `HS 6dB` | `LowshelfFO`, `HighshelfFO` (first order) |
| `LS 12dB`, `HS 12dB` | `Lowshelf`, `Highshelf`, with Q 0.7071 (second order) |
| `LP`, `LPQ`, `HP`, `HPQ` | `Lowpass`, `Highpass`, with Q 0.7071 if there is none |
| `OFF`, or a gain of 0 dB | Skipped, with a note |
| `ON None` | An empty slot, skipped |

| Value | Allowed |
|---|---|
| Gain | -12 to 0 dB |
| Q of a peaking filter | 0.5 to 10 |
| Q of a shelf | 0.4 to 0.7071. Above that it overshoots, which is a boost |
| Q of a low-pass or high-pass | 0.1 to 0.7071, for the same reason |
| Frequency | 10 to 20000 Hz, and below half the sample rate |
| Cuts, shelves included | At most 6 |
| Limiter | -12 to -0.1 dBFS |
| Tweeter high-pass | 800 to 8000 Hz |

- A Q of 0.71 for a shelf, low-pass or high-pass is read as 0.7071, rounded by the other program.
- **Anything else is refused, not repaired:** a value out of range, NaN, an unknown type, a decimal comma, a filter number that appears
  twice, or a line that looks like a filter but is not complete. The error names the line.
- **Check shelves in the response.** CamillaDSP defines the frequency of a shelf as the point of half its gain. Some programs use the
  corner for `LS` and `HS`, so the shelf can be shifted a little. `LSC` and `HSC` have the same definition as CamillaDSP.

This is a different program from `python3 -m garage_audio.rew`, the importer for the older profile format. That one accepts only `PK` and
refuses every boost.

## Check before and after

### On the command line

The linter reads JSON, not YAML. `--format json` writes the same complete profile as JSON, so no YAML package is needed:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --format json | python3 -m garage_audio.cli lint-dsp check -
```

See what the EQ does at some frequencies:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --format json | python3 -m garage_audio.cli lint-dsp response - --frequencies-hz 42.5 --frequencies-hz 118 --frequencies-hz 1000
```

Compare two versions. Here only the limiter changes:

```sh
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --format json > /tmp/rew-before.json
python3 examples/rew-interop/convert_rew_peq_to_camilladsp.py examples/rew-interop/example-rew-generic-peq.txt --standalone --limiter-db -3 --format json > /tmp/rew-after.json
python3 -m garage_audio.cli lint-dsp diff /tmp/rew-before.json /tmp/rew-after.json
```

If you edited the YAML by hand, lint **that** file, not a new conversion. The
[starter profiles guide](starter-dsp-profiles.md#check-a-profile) shows how to convert YAML to JSON.

### With an agent

The [ops MCP server](mcp.md#ops-mcp) has the same three checks, all read-only. [Connect your client](mcp-client-setup.md) first.

| Tool | Arguments | Answers |
|---|---|---|
| `dsp_lint_check` | `config`; for bi-amp also `speaker_mode` and `tweeter_channels` | Is a protection missing, or is there a boost? |
| `dsp_lint_chain_response` | `config`, optional `frequencies_hz` | What does each output do at these frequencies? |
| `dsp_lint_diff` | `before_config`, `after_config`, and the options of the check | Does an output get louder, or lose protection? |

They take the configuration itself as a JSON object, not the path of a file, and **they do not read the active configuration**. A prompt
to adapt:

```text
Use only read-only tools. Apply nothing and play nothing.

Before: [paste the JSON of the profile I use now]
After: [paste the JSON from the converter]
Bi-amp: [no / yes, the tweeter outputs are tweeter_left and tweeter_right]

1. Check both with dsp_lint_check. If it is bi-amp, set speaker_mode to biamp and name both tweeter outputs.
2. Show the response of the new one at the frequency of every filter, with dsp_lint_chain_response.
3. Compare them with dsp_lint_diff. Tell me every output that gets louder, and at which frequency.
4. Any violation or skipped tweeter check on a bi-amp system means STOP. Do not suggest a boost.
```

More prompts are in the [agent prompt library](agent-prompt-library.md).

### With the microphone

The linter knows the filters, not the room. Only a measurement shows whether the EQ helped:

1. **Before:** measure each speaker at three or more positions. Keep the files.
2. **Keep a way back:** a copy of the profile that works now.
3. **Change one thing.** Amplifiers down, load the new profile, and raise the level slowly.
4. **After:** measure the same positions, with the same microphone direction and volume setting.
5. **Compare.** The peaks should be lower by about the gain of the cuts, and no position louder. Otherwise go back.

Pass criteria and the measuring tools: [measure, improve, verify](measure-improve-verify.md).

## Use the cuts in Garage Audio itself

On the supported stack, do not load a YAML file. Give the cuts to `dsp_eq_set`, which has [tighter ranges](../agent-tools.md) than the
converter: peaking filters from 20 to 1000 Hz (sub to 300 Hz), low shelves from 20 to 500 Hz, high shelves from 1000 to 16000 Hz, and at
most one of each shelf for a speaker. It takes no first-order shelf, and no low-pass or high-pass; the
crossover is a separate setting. A filter outside these ranges is refused and nothing changes.

**This changes the live configuration and stops playback.** `dsp_revert` undoes the last change. The
[DSP workflow](dsp-workflow-end-to-end.md#apply-listen-measure-again) has the order of the steps.

## Run the tests

```sh
python3 -m unittest examples/rew-interop/test_rew_converter.py -v
```

## Where next

- [Starter CamillaDSP profiles](starter-dsp-profiles.md): complete profiles with subs, to paste a snippet into
- [Target curves](../target-curves.md): cut-only plans from a measurement, without REW
- [DSP linter](../dsp-linter.md): every check, and what is not covered
- [Limiter advisor](../limiter-advisor.md): a limiter level that fits your driver and amplifier
