# Starter CamillaDSP profiles

Three complete CamillaDSP configurations to copy, adapt and check. Each one only cuts, protects its drivers with the right
high-pass, and ends every output with a limiter.

| Profile | For | Outputs |
|---|---|---|
| [20-nearfield-workbench](#20-nearfield-workbench) | Two monitors on a workbench | 2 |
| [21-bookshelf-sealed-sub](#21-bookshelf-sealed-sub) | Two bookshelf speakers and one sealed sub | 3 |
| [active-biamp-dual-sub](#active-biamp-dual-sub) | Active two-way speakers and two ported subs | 6 |

> **A pass is not a permission to play loud.** The linter knows the configuration, not your speakers, amplifiers, wiring or volume.
> Start with the amplifiers turned down, and go through the
> [pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) first.

- **These are starting points, not tuned systems.** Every PEQ band and delay is a placeholder. Nobody has measured or heard them.
- **They are for a CamillaDSP that you run yourself.** The Garage Audio device worker builds its own configuration and does not load
  these files; see [audio configuration](../audio-configuration.md).
- **Nothing on this page plays or applies anything.** All commands only read files and print text.

## What all three share

| Invariant | In the file |
|---|---|
| **Limiter on every output, as the last filter** | `clip_limit: -0.5` (dBFS) and `soft_clip: true` |
| **Cuts only** | No PEQ band has a gain above 0 dB, and no output gets above 0 dB at any frequency |
| **No bass boost from the mono sum** | Each sub takes L and R at -6.02 dB, so equal bass in both adds up to 0 dB |
| **No negative delay** | Every delay is 0 ms or more |
| **No host values** | `hw:CAPTURE_PLACEHOLDER` and `hw:PLAYBACK_PLACEHOLDER` instead of real devices |

The limiter catches peaks. At -0.5 dBFS it does not protect a driver from too much power: work out the ceiling for your driver and
amplifier with the [limiter advisor](../limiter-advisor.md), and lower it if needed.

Outputs are counted from 0. All crossovers are fourth-order Linkwitz-Riley filters (24 dB per octave), so both sides are 6 dB down
at the crossover frequency.

## The profiles

### 20-nearfield-workbench

File: [20-nearfield-workbench.yml](../../examples/dsp-profiles/20-nearfield-workbench.yml). Stereo in, two full-range monitors out.
There is no mixer and no crossover.

| Output | Label | Driver | Filters, in order |
|---|---|---|---|
| 0 | None (left) | Left monitor | Three PEQ cuts, limiter |
| 1 | None (right) | Right monitor | Three PEQ cuts, limiter |

The placeholder cuts are -4 dB at 55 Hz (Q 5), -3 dB at 110 Hz (Q 4) and -2 dB at 180 Hz (Q 3).

**Not protected here:** the monitors get the whole range. The file has no high-pass, so small monitors depend on their own
protection and on a moderate level.

### 21-bookshelf-sealed-sub

File: [21-bookshelf-sealed-sub.yml](../../examples/dsp-profiles/21-bookshelf-sealed-sub.yml). Stereo in, 2.1 out.

| Output | Label | Driver | Range | Filters, in order |
|---|---|---|---|---|
| 0 | `bookshelf_left` | Left bookshelf | From 80 Hz | High-pass, PEQ cut, limiter |
| 1 | `bookshelf_right` | Right bookshelf | From 80 Hz | High-pass, PEQ cut, limiter |
| 2 | `sub` | Sealed sub, L+R mono | 20 to 80 Hz | Subsonic high-pass, low-pass, two PEQ cuts, delay, limiter |

- **Crossover:** Linkwitz-Riley, fourth order, 80 Hz.
- **Subsonic high-pass:** Butterworth, fourth order, 20 Hz.
- **Placeholders:** -3 dB at 125 Hz (Q 4) on the bookshelves, -4 dB at 32 Hz (Q 5) and -3 dB at 58 Hz (Q 5) on the sub, and
  1 ms of delay on the sub.

Is your sub ported? Then the 20 Hz high-pass may be too low. Set it for the port tuning, and lint with `--ported-sub-channel sub` and
`--port-tuning-hz`.

### active-biamp-dual-sub

File: [active-biamp-dual-sub.yml](../../examples/dsp-profiles/active-biamp-dual-sub.yml). Stereo in, one amplifier channel for each
driver.

| Output | Label | Driver | Range | Filters, in order |
|---|---|---|---|---|
| 0 | `tweeter_left` | Left tweeter | From 2000 Hz | High-pass, limiter |
| 1 | `tweeter_right` | Right tweeter | From 2000 Hz | High-pass, limiter |
| 2 | `woofer_left` | Left woofer | 80 to 2000 Hz | High-pass, low-pass, PEQ cut, limiter |
| 3 | `woofer_right` | Right woofer | 80 to 2000 Hz | High-pass, low-pass, PEQ cut, limiter |
| 4 | `sub_1` | First ported sub, L+R mono | 28 to 80 Hz | Subsonic high-pass, low-pass, PEQ cut, delay, limiter |
| 5 | `sub_2` | Second ported sub, L+R mono | 28 to 80 Hz | Subsonic high-pass, low-pass, PEQ cut, delay, limiter |

- **Crossovers:** Linkwitz-Riley, fourth order, 2000 Hz and 80 Hz.
- **Subsonic high-pass:** Butterworth, fourth order, 28 Hz, for ports tuned to 28 Hz.
- **Placeholders:** -3 dB at 125 Hz (Q 4) on the woofers, -4 dB at 38 Hz (Q 5) on `sub_1`, -3 dB at 58 Hz (Q 5) on `sub_2`, and
  delays of 1 ms and 2.5 ms on the subs.

> **A wrong channel order sends bass to a tweeter and can destroy it at once.** Leave the tweeters disconnected until every output
> is identified, and put a capacitor in series with each: [protect the tweeters](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters).

Check 2000 Hz against the data sheet of your tweeter, and 28 Hz against the tuning of your subs. The levels of the drivers are not
matched either: turn the louder ones **down** with a negative `Gain` before the limiter.

## Check a profile

You need a checkout and Python 3.13 or newer. `lint-dsp` reads JSON only, so convert the YAML first. That needs a Python with
[PyYAML](https://pypi.org/project/PyYAML/), for example in a virtual environment; Garage Audio itself does not need it. Run this in
the root of the checkout:

```sh
garage-audio() { PYTHONPATH=. python3 -B -m garage_audio.cli "$@"; }
yaml_python=python3     # a Python that has PyYAML
work=$(mktemp -d)       # outside of the checkout

for name in 20-nearfield-workbench 21-bookshelf-sealed-sub active-biamp-dual-sub; do
  "$yaml_python" -c 'import json, sys, yaml; json.dump(yaml.safe_load(open(sys.argv[1])), open(sys.argv[2], "w"), indent=2)' \
    "examples/dsp-profiles/$name.yml" "$work/$name.json"
done
```

Then check each one. All three end with exit status 0. The last line, which repeats that nothing was changed, is left out here.

**20-nearfield-workbench:**

```sh
garage-audio lint-dsp check "$work/20-nearfield-workbench.json" --speaker-mode stereo
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
  Output 1: peak +0.00 dB at 0 Hz, limiter -0.5 dBFS
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

**21-bookshelf-sealed-sub:**

```sh
garage-audio lint-dsp check "$work/21-bookshelf-sealed-sub.json" --speaker-mode 2.1
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0 (bookshelf_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 1 (bookshelf_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 2 (sub): peak -1.35 dB at 25.19 Hz, limiter -0.5 dBFS, high-pass 20 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

**active-biamp-dual-sub:** name every tweeter and every ported sub, or their high-pass filters are not properly checked.

```sh
garage-audio lint-dsp check "$work/active-biamp-dual-sub.json" --speaker-mode biamp \
  --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 1 (tweeter_right): peak +0.00 dB at 2.4e+04 Hz, limiter -0.5 dBFS, high-pass 2000 Hz
  Output 2 (woofer_left): peak -0.05 dB at 440.6 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 3 (woofer_right): peak -0.05 dB at 440.6 Hz, limiter -0.5 dBFS, high-pass 80 Hz
  Output 4 (sub_1): peak -1.73 dB at 48.84 Hz, limiter -0.5 dBFS, high-pass 28 Hz
  Output 5 (sub_2): peak -0.94 dB at 38.46 Hz, limiter -0.5 dBFS, high-pass 28 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
```

**`skipped` does not mean passed.** The first two profiles have no output that feeds only a tweeter, and no ported sub, so there is
nothing to check. The linter does not judge the 20 Hz high-pass of the sealed sub; it only lists it.

To see the crossover, look at the response:

```sh
garage-audio lint-dsp response "$work/21-bookshelf-sealed-sub.json" --frequencies-hz 20 --frequencies-hz 80 --frequencies-hz 1000
```

```text
Response at 48000 Hz
Output 0 (bookshelf_left): peak +0.00 dB at 2.4e+04 Hz, lowest -152.25 dB at 1 Hz
       Hz        dB  degrees
       20    -48.20    -42.1
       80     -6.23    175.0
     1000     -0.00     13.6
Output 1 (bookshelf_right): peak +0.00 dB at 2.4e+04 Hz, lowest -152.25 dB at 1 Hz
       Hz        dB  degrees
       20    -48.20    -42.1
       80     -6.23    175.0
     1000     -0.00     13.6
Output 2 (sub): peak -1.35 dB at 25.19 Hz, lowest -300.00 dB at 2.352e+04 Hz
       Hz        dB  degrees
       20     -3.23    124.7
       80     -6.32   -163.0
     1000    -87.80     16.4
```

An agent on the [ops MCP server](mcp.md#ops-mcp) uses `dsp_lint_check`. It takes the configuration itself, not the path of a file:

```json
{
  "config": {"devices": {}, "filters": {}, "mixers": {}, "pipeline": []},
  "speaker_mode": "biamp",
  "tweeter_channels": ["tweeter_left", "tweeter_right"],
  "ported_sub_channels": ["sub_1", "sub_2"],
  "port_tuning_hz": 28
}
```

Put the whole converted JSON in the place of `config`. All checks and options: [DSP linter](../dsp-linter.md).

## Compare and migrate between profiles

There are two comparisons, and they answer different questions:

| Command | Compares | Answers |
|---|---|---|
| `lint-dsp diff` | Two CamillaDSP configurations | Which output gets louder, and is there a new violation? |
| `profile-diff` | Two short descriptions that you write | Is a protection lost, and in which order do I make the change? |

### Compare two configurations

```sh
garage-audio lint-dsp diff "$work/20-nearfield-workbench.json" "$work/21-bookshelf-sealed-sub.json" --speaker-mode 2.1
```

```text
Before: PASS, after: PASS
  Output 0 (bookshelf_left): at most +1.56 dB louder and -120.00 dB quieter
  Output 1 (bookshelf_right): at most +1.56 dB louder and -120.00 dB quieter
  Output 2 (sub): at most +118.65 dB louder and +0.00 dB quieter
Safer or equal: no
Verdict: WARN
  pass     after_config: The new configuration passes every check.
  warn     level
  pass     limiter: No limiter allows a higher level than before.
Warning: Output 0: up to 1.56 dB louder, at 182.3 Hz.
Warning: Output 1: up to 1.56 dB louder, at 182.3 Hz.
Warning: Output 2: up to 118.65 dB louder, at 25.29 Hz.
Recommended:
  - Start at a low volume after a change that makes an output louder.
```

The exit status is 0. The warnings are expected: output 2 did not exist before, and other PEQ cuts are used. Outputs are compared by
number, so this is most useful for **two versions of the same profile**, before and after an edit.

### Compare two descriptions

[`profile-diff`](../profile-diff-advisor.md) does not read CamillaDSP files. It reads one JSON object with `before` and `after`, and
judges only what you state there. Write down everything you know, and keep it in step with the real configuration.

From the workbench monitors to 2.1:

```sh
cat > "$work/20-to-21.json" <<'JSON'
{
  "before": {
    "name": "20-nearfield-workbench", "topology": "2.0", "limiter_ceiling_dbfs": -0.5,
    "peq_bands": [
      {"freq_hz": 55, "gain_db": -4, "q": 5},
      {"freq_hz": 110, "gain_db": -3, "q": 4},
      {"freq_hz": 180, "gain_db": -2, "q": 3}
    ]
  },
  "after": {
    "name": "21-bookshelf-sealed-sub", "topology": "2.1", "limiter_ceiling_dbfs": -0.5,
    "sub_ported": false, "subsonic_highpass_hz": 20,
    "peq_bands": [
      {"freq_hz": 32, "gain_db": -4, "q": 5},
      {"freq_hz": 58, "gain_db": -3, "q": 5},
      {"freq_hz": 125, "gain_db": -3, "q": 4}
    ],
    "delays_ms": {"bookshelf_left": 0, "bookshelf_right": 0, "sub": 1}
  }
}
JSON
garage-audio profile-diff diff "$work/20-to-21.json"
```

```text
Changed fields: 6
  topology: 2.0 -> 2.1
  sub_ported: not stated -> no
  subsonic_highpass_hz: not stated -> 20
  name: 20-nearfield-workbench -> 21-bookshelf-sealed-sub
  peq_bands: -4 dB at 55 Hz (Q 5), -3 dB at 110 Hz (Q 4), -2 dB at 180 Hz (Q 3) -> -4 dB at 32 Hz (Q 5), -3 dB at 58 Hz (Q 5), -3 dB at 125 Hz (Q 4)
  delays_ms: not stated -> bookshelf_left 0, bookshelf_right 0, sub 1
  warn     topology_change
  pass     tweeter_hpf_regression
  pass     tweeter_hpf_slope
  pass     subsonic_hpf_regression
  pass     positive_peq_boost
  pass     limiter_headroom_regression
  pass     play_cap_violation
  pass     measurement_ceiling_violation
  pass     negative_delay
Warning: The topology changes from 2.0 to 2.1.
Recommended:
  - Check the wiring of every output with the amplifiers off before the new topology is used.
Status: WARN (review_changes)
```

`plan` puts the change in order:

```sh
garage-audio profile-diff plan "$work/20-to-21.json"
```

```text
1. Export the current profile as a snapshot, read the snapshot back and compare it. It is the way back if anything goes wrong.
2. Mute the outputs or turn the amplifiers down before the change. These change what reaches the drivers: topology, subsonic_highpass_hz.
3. Apply the changes one by one in the listed order, and stop at the first surprise. 6 fields change.
   1) sub_ported: not stated -> no. Record the type of the box; this changes no sound.
   2) subsonic_highpass_hz: not stated -> 20. Set the subsonic high-pass and read it back.
   3) topology: 2.0 -> 2.1. Change the topology with the amplifiers off, and check the wiring of every output.
   4) peq_bands: -4 dB at 55 Hz (Q 5), -3 dB at 110 Hz (Q 4), -2 dB at 180 Hz (Q 3) -> -4 dB at 32 Hz (Q 5), -3 dB at 58 Hz (Q 5), -3 dB at 125 Hz (Q 4). Set the EQ bands one at a time; cuts only.
   5) delays_ms: not stated -> bookshelf_left 0, bookshelf_right 0, sub 1. Set the delays channel by channel; none is below 0 ms.
   6) name: 20-nearfield-workbench -> 21-bookshelf-sealed-sub. Update this text; it changes no sound.
4. Run the DSP linter and the profile validation on the new profile. They find a wrong filter before any sound does.
5. Verify with a measurement at a low level, at -12 dBFS or less, and check its quality. Only a measurement shows that every driver gets what it should.
6. Listen at a low volume first, one channel at a time. Distortion or a silent driver is noticed before it does harm.
7. Keep the snapshot until the new profile is verified, and go back to it at any doubt. A fault may show up only after some time.
... (shortened)
Verdict: REVIEW (review_changes)
```

From 2.1 to active bi-amping with two ported subs:

```sh
cat > "$work/21-to-biamp.json" <<'JSON'
{
  "before": {
    "name": "21-bookshelf-sealed-sub", "topology": "2.1", "limiter_ceiling_dbfs": -0.5,
    "sub_ported": false, "subsonic_highpass_hz": 20,
    "peq_bands": [
      {"freq_hz": 32, "gain_db": -4, "q": 5},
      {"freq_hz": 58, "gain_db": -3, "q": 5},
      {"freq_hz": 125, "gain_db": -3, "q": 4}
    ],
    "delays_ms": {"bookshelf_left": 0, "bookshelf_right": 0, "sub": 1}
  },
  "after": {
    "name": "active-biamp-dual-sub", "topology": "biamp", "limiter_ceiling_dbfs": -0.5,
    "tweeter_highpass_hz": 2000, "tweeter_highpass_slope_db_per_oct": 24,
    "sub_ported": true, "port_tuning_hz": 28, "subsonic_highpass_hz": 28,
    "peq_bands": [
      {"freq_hz": 38, "gain_db": -4, "q": 5},
      {"freq_hz": 58, "gain_db": -3, "q": 5},
      {"freq_hz": 125, "gain_db": -3, "q": 4}
    ],
    "delays_ms": {
      "tweeter_left": 0, "tweeter_right": 0, "woofer_left": 0, "woofer_right": 0, "sub_1": 1, "sub_2": 2.5
    }
  }
}
JSON
garage-audio profile-diff diff "$work/21-to-biamp.json"
garage-audio profile-diff plan "$work/21-to-biamp.json"
```

The end of the comparison:

```text
... (shortened)
Warning: The topology changes from 2.1 to biamp.
Recommended:
  - Check the wiring of every output with the amplifiers off before the new topology is used.
  - The new EQ is up to 3.0 dB louder than the old one, at 32 Hz: start at a low volume.
Status: WARN (review_changes)
```

And the order of the changes in the plan, with the tweeter high-pass first:

```text
... (shortened)
3. Apply the changes one by one in the listed order, and stop at the first surprise. 9 fields change.
   1) tweeter_highpass_hz: not stated -> 2000. Set the tweeter high-pass and read it back before the tweeter gets a signal.
   2) tweeter_highpass_slope_db_per_oct: not stated -> 24. Set the slope of the tweeter high-pass and read it back.
   3) port_tuning_hz: not stated -> 28. Record the port tuning; this describes the box and changes no sound.
   4) sub_ported: no -> yes. Record the type of the box; this changes no sound.
   5) subsonic_highpass_hz: 20 -> 28. Set the subsonic high-pass and read it back.
   6) topology: 2.1 -> biamp. Change the topology with the amplifiers off, and check the wiring of every output.
   7) peq_bands: -4 dB at 32 Hz (Q 5), -3 dB at 58 Hz (Q 5), -3 dB at 125 Hz (Q 4) -> -4 dB at 38 Hz (Q 5), -3 dB at 58 Hz (Q 5), -3 dB at 125 Hz (Q 4). Set the EQ bands one at a time; cuts only.
   8) delays_ms: bookshelf_left 0, bookshelf_right 0, sub 1 -> sub_1 1, sub_2 2.5, tweeter_left 0, tweeter_right 0, woofer_left 0, woofer_right 0. Set the delays channel by channel; none is below 0 ms.
   9) name: 21-bookshelf-sealed-sub -> active-biamp-dual-sub. Update this text; it changes no sound.
... (shortened)
Verdict: REVIEW (review_changes)
```

All four commands have exit status 0. `WARN` and `REVIEW` are right here: a new topology means new wiring, and a person has to check
that. A lost protection, such as a tweeter high-pass that is no longer stated, gives `FAIL`, exit status 1 and no steps.

- **`peq_bands` is one list for the whole profile.** It does not know that a cut is only on one output, so its total gain is a rough
  guide. Use `lint-dsp diff` for the level of each output.
- **The plan is a checklist.** Nothing carries it out.

On the ops MCP server, `profile_diff_compare` and `profile_diff_migration_plan` take the same object as their arguments, for example
the content of `20-to-21.json`:

```json
{
  "before": {"topology": "2.0", "limiter_ceiling_dbfs": -0.5},
  "after": {"topology": "2.1", "limiter_ceiling_dbfs": -0.5, "sub_ported": false, "subsonic_highpass_hz": 20}
}
```

Both are read-only.

## Adapt device names on your host

**Edit a copy outside of the repository, never the files in `examples/`:**

```sh
mkdir -p ../my-dsp-profiles
cp examples/dsp-profiles/21-bookshelf-sealed-sub.yml ../my-dsp-profiles/
```

In your copy:

1. **Replace both device names.** `aplay -l` lists the playback devices of an ALSA system, and `arecord -l` the capture devices. A
   card name such as `hw:CARD=<NAME>` is safer than a number, which can change after a restart.
2. **Set `format`, `samplerate` and the channel counts** to what your interface supports. Many multichannel interfaces open only with
   all their channels. Then set `playback: channels` **and** `out` in the mixer to that number. Outputs without a mapping stay silent.
3. **Check the clocks.** If capture and playback are different devices, their clocks drift apart. See the CamillaDSP documentation for
   `enable_rate_adjust` and resampling; the profiles use neither.
4. **Convert and lint your copy again**, with the options for its topology.

The linter does not look at devices, formats or buffers. Check those with CamillaDSP itself: `camilladsp --check <file>`.

**Never commit device names of your host, serial numbers, IP addresses or user names.** Before you commit anything to this
repository, run this. `git add -N` makes new files visible to the check:

```sh
git add -N .
python3 scripts/check-no-host-values.py
```

The script knows only certain patterns. It does not recognize **your** device names or serial number, so also read your diff.

## Replace the placeholder EQ

The PEQ values are examples of the format, not a recommendation for your room. A cut at a frequency where you have no peak makes the
sound worse.

1. Set all PEQ gains to 0, or take the bands out of `filters` and `pipeline`.
2. Measure at a low level, at several positions: [DSP workflow](dsp-workflow-end-to-end.md).
3. Cut only clear peaks. **Keep every gain at 0 dB or below**, and do not fill a dip: move the speaker or the seat instead.
4. Measure the delays too. A delay is never negative: if a sub arrives late, delay the other outputs.
5. **Run the linter again after every edit**, and compare with the last version by `lint-dsp diff`.

A new filter goes before the limiter, never after it.

## What is verified and what is not

- **Verified:** the linter and comparison commands on this page were run, and the output is real; shortened parts are marked.
- **Not verified:** the profiles were not loaded into CamillaDSP, and not played on real speakers.

## Where next

- [DSP linter](../dsp-linter.md) and [profile diff advisor](../profile-diff-advisor.md): every check and its limits
- [Crossover advisor](../crossover-advisor.md): other crossover frequencies, and the delay of a sub
- [Garage build blueprints](garage-build-blueprints.md): power, wiring and room for five example systems
- [Safety invariants](safety-invariants.md): what the project enforces, and where
