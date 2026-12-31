# Garage calibration workflow playbook

From an unopened UMIK-1 and USB DAC to a tuned garage system that you have checked with a blind test.

You will set safe limits, measure several positions, cut the peaks, align the delay, lint the DSP configuration and then
find out if you can hear the difference. Three rules hold all the way:

- **Measurement sweeps stay at or below -12 dBFS.** Speaker identification stays at or below -20 dBFS.
- **EQ only cuts.** A null is never filled.
- **Nothing is applied before the DSP linter passes with 0 warnings.**

> **Status:** the numbers and console output on this page are from **synthetic** fixtures. Nobody measured these rooms or
> took these listening tests. Your own values will differ.

- [Try it first, without hardware](#try-it-first-without-hardware)
- [Unbox and connect](#unbox-and-connect)
- [Step 1: pre-flight safety](#step-1-pre-flight-safety)
- [Step 2: measure several positions](#step-2-measure-several-positions)
- [Step 3: cut the peaks, leave the nulls](#step-3-cut-the-peaks-leave-the-nulls)
- [Step 4: align the delay](#step-4-align-the-delay)
- [Step 5: lint, apply and verify with ABX](#step-5-lint-apply-and-verify-with-abx)
- [Work with an AI agent](#work-with-an-ai-agent)
- [If a step stops you](#if-a-step-stops-you)
- [Share your garage](#share-your-garage)

## Try it first, without hardware

From a checkout, with Python 3 and nothing else:

```sh
python3 examples/calibration-playbooks/run_calibration_dryrun.py
```

It takes three garages through all five steps with the real modules. It plays nothing and applies nothing. This is the
complete output:

```console
$ python3 examples/calibration-playbooks/run_calibration_dryrun.py
[1] Two-car concrete garage, 2.1 with a ported subwoofer (SYNTHETIC)
  1 pre-flight  PASS  sweep -18 dBFS (ceiling -12), SNR 44.1 dB, mic file 31 points
  2 measure     PASS  5 positions, 15 takes, worst repeat spread 0.29 dB
  3 cut peaks   PASS  2 cuts, highest peak +6.2 -> +1.2 dB against harman-garage
                         50.3 Hz   -6.16 dB  Q 4.03
                         44.9 Hz   -2.31 dB  Q 8.00
                      null at 135 Hz: -13.5 dB, EQ -0.08 dB, not filled
  4 align       PASS  sub to mains: main 0.000 ms, sub 5.651 ms
                      polarity normal, summation loss 16.48 -> 0.00 dB
  5 lint        PASS  dsp_linter: 0 violations, 0 warnings, 3 outputs
    ABX               level match: before -1.5 dB, after +0.0 dB
                      14/16 right (12 needed), p = 0.0021: statistically significant

[2] Woodshop bench, nearfield stereo without a subwoofer (SYNTHETIC)
  1 pre-flight  PASS  sweep -20 dBFS (ceiling -12), SNR 46.1 dB, mic file 31 points
  2 measure     PASS  3 positions, 9 takes, worst repeat spread 0.23 dB
  3 cut peaks   PASS  2 cuts, highest peak +6.8 -> +0.3 dB against flat-reference
                        159.6 Hz   -6.84 dB  Q 3.55
                         79.9 Hz   -2.97 dB  Q 4.61
                      null at 230 Hz: -8.2 dB, EQ -0.95 dB, not filled
  4 align       PASS  left to right (no subwoofer): left 0.612 ms, right 0.000 ms
                      polarity normal, summation loss 9.24 -> 0.00 dB
  5 lint        PASS  dsp_linter: 0 violations, 0 warnings, 2 outputs
    ABX               level match: before -0.5 dB, after +0.0 dB
                      9/16 right (12 needed), p = 0.4018: inconclusive

[3] Active bi-amped two-way monitors with a horn tweeter (SYNTHETIC)
  1 pre-flight  PASS  sweep -20 dBFS (ceiling -12), SNR 46.1 dB, mic file 31 points
  2 measure     PASS  4 positions, 12 takes, worst repeat spread 0.35 dB
  3 cut peaks   PASS  2 cuts, highest peak +3.2 -> +0.0 dB against harman-garage
                         63.4 Hz   -3.17 dB  Q 7.12
                        126.7 Hz   -1.84 dB  Q 8.00
                      null at 190 Hz: -10.3 dB, EQ -0.05 dB, not filled
  4 align       PASS  woofer to tweeter (no subwoofer): woofer 0.131 ms, tweeter 0.000 ms
                      polarity normal, summation loss 2.65 -> 0.00 dB
  5 lint        PASS  dsp_linter: 0 violations, 0 warnings, 4 outputs
    ABX               level match: before -1.2 dB, after +0.0 dB
                      13/16 right (12 needed), p = 0.0106: statistically significant

OK: 3 of 3 fixtures passed. Nothing was played, recorded or applied.
```

How to read it:

- **Highest peak** is the largest excess over the target curve inside the EQ range, before and after the cuts.
- **Null** shows how far the dip is below the target, and what the EQ does there. The small negative value is the skirt of
  a neighbouring cut.
- **Summation loss** is the level lost where the two sources overlap, before and after the delay. It is calculated for
  ideal sources, so a real room will not reach 0.00 dB. For left and right it is the value at 1 kHz.
- **Garage 2 is inconclusive** in the ABX test. That is a valid result, not an error: 9 of 16 is close to guessing.

The self-check also tries unsafe variants and expects a refusal:

```console
$ python3 examples/calibration-playbooks/run_calibration_dryrun.py --verify
[1] 01-two-car-concrete-2p1.json
  PASS  five steps pass, linter has 0 warnings
  PASS  same input, same report
  PASS  no output above 0 dB at any listed frequency
  PASS  sweep at -6 dBFS is refused
  PASS  delay above 20 ms is refused
  PASS  boost of +6 dB is refused
  PASS  missing limiter is refused
[2] 02-woodshop-nearfield-stereo.json
  PASS  five steps pass, linter has 0 warnings
  PASS  same input, same report
  PASS  no output above 0 dB at any listed frequency
  PASS  sweep at -6 dBFS is refused
  PASS  delay above 20 ms is refused
  PASS  boost of +6 dB is refused
  PASS  missing limiter is refused
[3] 03-active-biamp-monitor.json
  PASS  five steps pass, linter has 0 warnings
  PASS  same input, same report
  PASS  no output above 0 dB at any listed frequency
  PASS  sweep at -6 dBFS is refused
  PASS  delay above 20 ms is refused
  PASS  boost of +6 dB is refused
  PASS  missing limiter is refused
  PASS  missing tweeter high-pass is refused
OK: 3 of 3 fixtures passed. Nothing was played, recorded or applied.
```

`--fixture 1` runs one garage, and `--json` adds the CamillaDSP configuration that was linted. The
[example's README](../examples/calibration-playbooks/README.md) describes the fixtures and options.

## Unbox and connect

You need a measurement microphone such as the UMIK-1, a USB DAC with one output per amplifier channel, a microphone stand
and a tape measure. For choices, see the [hardware buyer's guide](HARDWARE_BUYERS_GUIDE.md).

1. **Download the calibration files of your microphone** from the manufacturer, using its serial number. Use the 0° file
   if the microphone points at the speaker, and the 90° file if it points at the ceiling.
2. **Keep the amplifiers off.** Connect the DAC to the host, then the DAC to the amplifiers.
3. **Write down which DAC output feeds which driver.** A tweeter on a full-range output can be destroyed in seconds.
4. **Turn the amplifier gain down**, then switch the amplifiers on last. When you finish, switch them off first.
5. **Install Garage Audio** with the [Docker guide](docker-install.md), if you have not done so.

For an active bi-amped speaker, fit a protection capacitor in series with each tweeter as well. A DSP high-pass does not
help while the DSP is not running. See [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Step 1: pre-flight safety

Check these before any sound:

| Check | Limit |
|---|---|
| Measurement sweep level | At most -12 dBFS |
| Speaker identification level | At most -20 dBFS |
| Effective signal-to-noise ratio | 25 dB or more; 35 dB is better |
| Microphone file | 20 Hz to 20 kHz, 20 points or more |
| Tweeter high-pass | 800 Hz or higher, and never below what the driver's data sheet allows |

Check the microphone file:

```sh
garage-audio mic-check calibration --file umik-90deg.txt --expected-orientation 90deg
```

Start quieter than the ceiling. The fixtures use -18 and -20 dBFS. Close the garage door, and switch off compressors, fans
and dust collection. If the signal-to-noise ratio is too low, use a longer sweep or more averages before you use more
level. Wear hearing protection if you stay in the room.

## Step 2: measure several positions

One microphone position describes one point. A null there can be gone 20 cm away, and an EQ for it would be wrong
everywhere else.

1. Measure your main position first, with the microphone at ear height.
2. **Take two or three sweeps without moving anything.** They should agree within 1.5 dB. If not, look for noise or a
   loose stand.
3. Move the microphone to the other places where you listen: 3 to 5 for a garage, or about 15 cm to each side for a
   workbench.
4. **Average the positions by power**, and use only that average for EQ.

Compare repeated takes only within one position. Levels at different positions are supposed to differ. The dry run does the
same: `measurement_qa` judges the takes of each position, and the power average is the one that the ops MCP server uses.

[Measurement through the ops MCP server](ops-mcp-measurement.md) and the
[DIY measurement guide](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) explain how to record real sweeps.

> A USB microphone has its own clock and usually no loopback input. Its levels are fine for EQ, but do not trust absolute
> arrival times from it. For step 4, start with a tape measure.

## Step 3: cut the peaks, leave the nulls

A **peak** is energy that the room adds. A cut removes it and saves amplifier power.

A **null** is a cancellation: the reflection arrives in opposite phase. A boost raises the direct sound and the reflection
together, so the null stays. You only use up headroom and heat the driver: +10 dB takes ten times the power.

- `synthesize_cut_only_peq` in [target curves](target-curves.md) returns bands from -12 to 0 dB and nothing above.
- Correct the bass first. The fixtures stop at 300 Hz in a room and 500 Hz in the nearfield, because above that the curve
  changes with every small movement.
- A few wide cuts are better than many narrow ones. The fixtures allow five, and need only two.

To fix a null, move the speaker, the subwoofer or the seat, or treat the surface that reflects. See
[room acoustics](room-acoustics.md) and [treatment plans](DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md).

## Step 4: align the delay

**Delay the source that arrives first.** Sound travels about 34 cm per millisecond. A delay is never negative, and this
workflow accepts 0 to 20 ms. If you need more, check the distances.

| System | What to align | Module | In the dry run |
|---|---|---|---|
| With a subwoofer | Subwoofer to mains, at the crossover | `crossover_advisor` | Garage 1 |
| Stereo without a subwoofer | Left to right, at the main position | `phase_advisor` | Garage 2 |
| Active bi-amp without a subwoofer | Woofer to tweeter, at the crossover | `phase_advisor` | Garage 3 |

In garage 1 the subwoofer is 1.7 m closer than the mains, which is 4.956 ms. A phase difference of 20° remains at 80 Hz and
adds 0.694 ms, so the subwoofer gets 5.651 ms.

1. Measure the distance from each source to the main position with a tape measure.
2. Calculate the delay. For a phase or polarity check, see the [phase advisor](phase-advisor.md).
3. Set it, then measure both sources together around the crossover.
4. Invert the polarity of one source. The dip at the crossover should become **deeper**. Then change the polarity back.

If the inverted setting is louder at the crossover, the polarity or the delay is wrong. More on subwoofers is in the
[crossover advisor](crossover-advisor.md).

## Step 5: lint, apply and verify with ABX

### Lint

```sh
garage-audio lint-dsp check new.json --speaker-mode 2.1 --ported-sub-channel 2 --port-tuning-hz 28
garage-audio lint-dsp check new.json --speaker-mode biamp --tweeter-channel 1 --tweeter-channel 3
```

Channels count from 0. **Name your tweeters and ported subwoofers.** The linter cannot see what is connected, and skips
those checks otherwise. A warning still has exit status 0, so read the verdict. For this workflow, go on only with `pass` and
no warnings.

The [DSP linter](dsp-linter.md) checks for boosts, limiters, high-pass filters, delays and unstable filters. It does not
know your amplifier gain, so start quietly after every change.

### Apply

Save a snapshot of the current settings, so that you can go back. Then apply the change and measure again. Keep the result
only if the peaks are lower and nothing else got worse.

### ABX

A louder version nearly always sounds better, so match the levels first.

1. Measure the level of both versions at the listening position. **Turn the louder one down**, never the quieter one up.
2. Decide on the number of trials before you start. With 16 trials, 12 right answers are needed at a 5 % limit.
3. Let a helper or a script pick the hidden version. The listener must not see the answer key.
4. Score the test once, after the last trial.

A significant result says that the difference is **audible**, not that it is better. For that, run a blind preference test.
If the result is inconclusive, keep the simpler setting. See
[blind ABX calibration verification](BLIND_ABX_CALIBRATION_VERIFICATION.md) for worksheets and scoring.

## Work with an AI agent

The [ops MCP server](ops-mcp.md) offers the same checks as tools. The first two prompts are for calculation only and the
third one is for a real system.

**Check my measurements**

```text
Use mic_calibration_audit on my microphone file and measurement_session_audit on the three takes per position.
Tell me which takes to repeat. Do not play anything and do not propose EQ until every position is ready for PEQ.
```

**Plan the correction**

```text
Use target_peq_synthesize with the harman-garage target from 30 to 300 Hz. Cuts only: list the nulls and leave them alone.
Then use phase_crossover_align for my subwoofer and mains at 80 Hz, with 0 to 20 ms of delay.
Check the complete configuration with dsp_lint_check. Stop if there is any violation or warning. Apply nothing.
```

**Go live, with my approval**

```text
Read the current settings with dsp_get_config and save them with dsp_snapshot_save.
Show me each change and wait for my yes before you apply it. Keep sweeps at or below -12 dBFS.
Afterwards use abx_level_match and abx_test_plan for a 16-trial test, and abx_test_score when I give you my answers.
```

An agent can misread a room as easily as a person can. Ask for the tool results, not only for the summary. The
[MCP guide](guides/mcp.md) lists every tool, and the [agent cookbook](AGENT_MCP_COOKBOOK.md) has more prompts.

## If a step stops you

| Message or symptom | What to do |
|---|---|
| The sweep is above the ceiling | Lower it. No setting lifts this limit |
| Low signal-to-noise ratio | Make the garage quieter, use a longer sweep or more averages |
| Takes do not repeat | Fix the stand, wait for traffic to pass, and measure that position again |
| A peak remains after the cuts | It may differ between positions. Move the speaker before adding more bands |
| A delay above 20 ms | Check the distances and units, then the latency of wireless or processed speakers |
| The linter warns about a boost | Remove the boost. Do not hide it behind a lower gain |
| ABX is inconclusive | Keep the simpler setting, or plan a new test with more trials |

The [troubleshooting decision tree](TROUBLESHOOTING_DECISION_TREE.md) covers missing sound, noise and connection problems.

## Share your garage

This project gets better with every real room. **If the dry run worked for you, take one of these next steps today:**

- **Calibrated a garage?** Post your [build blueprint](https://github.com/blankenshipz/garage-audio/issues/new?template=garage_build_blueprint.yml):
  room size, speakers, DAC, what you cut and what ABX said. Inconclusive results help too.
- **Tried a new DAC or microphone?** Send an [install report](https://github.com/blankenshipz/garage-audio/issues/new?template=install_report.yml),
  so that the next person knows what works.
- **Got stuck or found a mistake?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the step and the
  message.
- **Have a kind of garage that is missing?** Add a synthetic fixture in a
  [pull request](https://github.com/blankenshipz/garage-audio/pulls). [Contributing](../CONTRIBUTING.md) explains how.
- **Know somebody with a boomy garage?** Send them the one-line dry run. It needs no hardware.

Remove serial numbers, addresses and host names before you post.
