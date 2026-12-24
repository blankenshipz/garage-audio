# DSP profile diff and change review

"I only tidied up the EQ" is how a tweeter loses its high-pass. A new DSP profile often changes more than its author remembers, and an agent
can propose ten of them in an evening. This guide shows how to compare a new profile with the one in use, how to read the safety verdict, and
what a person still has to check before anything is loaded.

> **The one rule: propose, diff, review, and only then deploy.** The diff is a read-only calculation. A person decides, and a person brings the
> new profile to the speakers, with the old one saved.

> **Status:** the presets are **illustrative example values**, not measurements. Every output on this page comes from running the command above
> it. **Nothing here was loaded into CamillaDSP or played on speakers.** The checker compares numbers that somebody typed in; it does not read
> your system.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Work with an agent, or alone | [The review workflow](#the-review-workflow) |
| Compare two CamillaDSP configurations | [From CamillaDSP to a profile](#from-camilladsp-to-a-profile) |
| Follow one change from proposal to approval | [A worked review](#a-worked-review) |
| Know which protections are checked | [The safety invariants across an edit](#the-safety-invariants-across-an-edit) |
| See what a warning or a failure looks like | [The ten presets](#the-ten-presets) |
| Use it in a script | [JSON for scripts](#json-for-scripts), [Invalid input](#invalid-input-exit-status-2) |
| Know what a `PASS` does not tell you | [Advisor and checker limits](#advisor--checker-limits) |

| File | What it is |
|---|---|
| [`diff_dsp_profiles.py`](../../examples/profile-diff/diff_dsp_profiles.py) | The checker. Standard library only, uses no network, plays nothing, writes no file |
| [`test_diff_dsp_profiles.py`](../../examples/profile-diff/test_diff_dsp_profiles.py) | Its tests |
| [`profile_diff_advisor.py`](../../garage_audio/profile_diff_advisor.py) | The advisor. Every delta, check, verdict and migration step comes from here |
| [Profile diff advisor](../profile-diff-advisor.md) | The reference: every field, check and limitation |

## The short version

1. **Describe both profiles completely.** A protection that only the old one states counts as lost. One that neither states is mostly not
   checked.
2. **`FAIL` means: do not load it.** Repair the new profile, not the check.
3. **`WARN` means: a person has to decide.** The exit status is 0 all the same.
4. **`PASS` means: no stated protection got weaker than the rules allow.** It does not mean that it sounds good, or that the file you load
   says the same.
5. **Lint the real configuration as well.** The profile is a summary, and a summary can be wrong.
6. **Compare with the last profile and with the original one.** Small steps add up.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. All outputs are complete; where a command ends in `sed`, `grep`
or `tail`, that is what shortens the output.

```sh
python3 examples/profile-diff/diff_dsp_profiles.py; echo "exit status: $?"
```

```text
DSP profile diff

Preset: cut-only-room-mode-peq-refinement-pass
  the cut at a 48 Hz room mode gets deeper, and a second cut is added at 96 Hz
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: PASS
Migration verdict: safe_upgrade
Highest limiter ceiling allowed: -0.1 dBFS (default, the highest of the live limiter)

Changes:
  - peq_bands, modified: 48 Hz -4 dB Q 5 -> 48 Hz -6 dB Q 5
  - peq_bands, added: none -> 96 Hz -2.5 dB Q 4
  - peq_bands, whole curve: at most +0.00 dB against before, at 5845 Hz

Checks:
  [PASS] topology_change: The topology is the same.
  [PASS] tweeter_hpf_regression: No tweeter is driven through its own high-pass.
  [PASS] tweeter_hpf_slope: There is no tweeter high-pass whose slope could be checked.
  [PASS] subsonic_hpf_regression: The sub is sealed and needs no subsonic high-pass.
  [PASS] positive_peq_boost: Every EQ band is a cut or 0 dB.
  [PASS] limiter_headroom_regression: The limiter ceiling of -3 dBFS is not above the old one or the
    limit.
  [PASS] play_cap_violation: The playback cap is 240 minutes.
  [PASS] measurement_ceiling_violation: The measurement ceiling is -12 dBFS.
  [PASS] negative_delay: No delay is negative.

Blocking regressions:
  - none

Recommendations:
  - none

Migration plan: PASS
  1. Export the current profile as a snapshot, read the snapshot back and compare it. It is the way
     back if anything goes wrong.
  2. Mute the outputs or turn the amplifiers down before the change (not required for this change).
     No topology, crossover or high-pass changes, and nothing gets louder.
  3. Apply the changes one by one in the listed order, and stop at the first surprise. 1 fields
     change.
     1) peq_bands: Set the EQ bands one at a time; cuts only.
  4. Run the DSP linter and the profile validation on the new profile. They find a wrong filter
     before any sound does.
  5. Verify with a measurement at a low level, at -12 dBFS or less, and check its quality. Only a
     measurement shows that every driver gets what it should.
  6. Listen at a low volume first, one channel at a time. Distortion or a silent driver is noticed
     before it does harm.
  7. Keep the snapshot until the new profile is verified, and go back to it at any doubt. A fault
     may show up only after some time.

Self-check (no effect on the status):
  - diff: confirmed by the audit of the advisor
  - plan: confirmed by the audit of the advisor

Not judged:
  - Whether a profile is what is really loaded. Only the stated values are compared.
  - What neither profile states.
  - Several small steps down over time. Compare with the original profile as well.
  - The narrower ranges of the live worker, which refuses for example a limiter below -12 dBFS, a
    cut deeper than 12 dB or a delay above 20 ms.

Safety note:
  - Read-only: nothing was changed and no sound was played. This compares stated values only; a
    person has to verify the wiring and the real settings before any sound.
exit status: 0
```

Without options, the checker compares the two profiles of the preset `cut-only-room-mode-peq-refinement-pass`. Read the report from top to
bottom:

- **`OVERALL STATUS`** is the worst check: `PASS`, `WARN` or `FAIL`.
- **`Highest limiter ceiling allowed`** names the limit and where it comes from. See [the limiter](#limiter-from--12-to--01-dbfs).
- **`Changes`** has to match what the author said. An entry that nobody mentioned is the most useful line of the whole report.
- **`peq_bands, whole curve`** is the most by which the new EQ curve is above the old one. +0.00 dB means that it is nowhere louder. The
  frequency beside it then has no meaning.
- **`Checks`** always has the same nine entries. A check with nothing to judge, such as the tweeter of a system without bi-amping, also says
  `PASS`, so read its message.
- **`Migration plan`** is a [checklist for a person](#deploy-by-hand). Nothing carries it out.
- **`Self-check`** is the advisor's audit of its own two reports. It says that they are genuine, not that the change is safe.

### Status and exit status

| Status | Migration verdict | Plan | Exit status | What to do |
|---|---|---|---|---|
| `PASS` | `safe_upgrade` | `PASS`, seven steps | 0 | Go on with the review |
| `WARN` | `review_changes` | `REVIEW`, seven steps | **0** | Decide on every warning, and write down why |
| `FAIL` | `safety_regression_blocked` | `FAIL`, no steps | 1 | Do not load it |
| - | - | - | 2 | Invalid input: one line `error: ...` on standard error, nothing was judged |

## The review workflow

| Step | Who | What |
|---|---|---|
| 1. Propose | Agent or person | The new profile, **and the reason** for each change |
| 2. Diff | Agent or person | Run the checker on the profile in use and the new one |
| 3. Repair | Agent or person | On `FAIL`, change the new profile and go back to step 2 |
| 4. Review | **Person** | [The checklist](#what-a-reviewer-checks) |
| 5. Deploy | **Person** | [By hand, in the order of the plan](#deploy-by-hand) |
| 6. Verify | **Person** | Low level, one output at a time, then measure |

Working alone, you are both the author and the reviewer. Then the diff matters more, because nobody else asks what else has changed. Leave some
time between proposal and review.

### With an agent

An agent is good at steps 1 to 3: it does not get tired of filling in fields and trying again. Three ways lead to the same advisor:

| The agent has | It uses | Notes |
|---|---|---|
| A shell and a checkout | The checker on this page, or `garage-audio profile-diff diff`, `plan` and `audit` | The [command](../profile-diff-advisor.md#command) reads one JSON object with `before` and `after` |
| The Garage Audio MCP server | `garage_operation` with `profile_diff.diff`, `profile_diff.migration_plan` or `profile_diff.audit` | [API contract](../../API_CONTRACT.md#profile-diff-operations). Read-only |
| The ops MCP server | `profile_diff_compare`, `profile_diff_migration_plan` or `profile_diff_audit` | [Arguments](mcp.md#maintenance-cables-and-profile-comparison). Read-only |

None of them reads the active profile, stores anything or changes the sound. **Only the checker on this page sets a limiter limit of -0.1 dBFS
by itself**; with the others, [pass `max_safe_ceiling_dbfs` yourself](#limiter-from--12-to--01-dbfs).

A prompt that keeps the roles apart (there is a longer one in the [prompt library](agent-prompt-library.md)):

```text
Propose a new DSP profile for [goal]. Do not apply anything.
1. State every protection of the present profile. Ask me for what you do not know; do not fill it in.
2. Write the new profile as JSON, with one reason for each change.
3. Compare both and show me the full report. If it fails, repair the profile, not the limit.
4. Stop there. I review it and load it myself.
```

> **"Do not apply" is a request, not a lock.** On the Docker stack, an agent with the DSP tools can change settings
> [directly, without asking](../../SECURITY.md#what-an-agent-can-do), inside the live limits, and nothing makes it run a diff first. To enforce
> the pause, set `hardware_apply: false` in the owner's tuning policy, which refuses DSP changes from every client. For the ops MCP server alone,
> there are `allow_write: false` and [human approval](../ops-mcp.md#human-approval).

### What a reviewer checks

The verdict takes seconds. These questions are the actual review:

1. **Is `before` really what is loaded?** If not, the whole comparison is worthless.
2. **Does every entry under `Changes` have a reason?** Send back what nobody can explain.
3. **Is anything `not stated`?** An arrow to `not stated` means that a value has disappeared.
4. **Do the profile and the configuration agree?** Compare the numbers, one by one, with [the file that gets loaded](#from-camilladsp-to-a-profile).
5. **Where does the limiter limit come from?** `from the input file` means that the author of the file has set it.
6. **Do the general limits suit your drivers?** 800 Hz is a floor and not a recommendation. The data sheet of the tweeter decides.
7. **Does the EQ get louder somewhere?** Removing a cut is no boost, but it is more level.
8. **What does the comparison with the original profile say?** See [small steps](#small-steps-add-up).
9. **Is the way back saved and tested?**

### Deploy by hand

If nothing fails, the plan has seven steps: snapshot, mute, apply, validate, measure, listen, keep the snapshot. What they mean depends on your
system:

| Step | CamillaDSP of your own | Garage Audio Docker stack |
|---|---|---|
| Snapshot | Copy the active file and compare the copy | [Save a DSP snapshot](agent-workflows.md#save-and-restore-a-tuning) |
| Apply | Load the reviewed file yourself | Make the change in the dashboard, or ask the agent for exactly this change. The worker builds the CamillaDSP configuration; [no client can send one](safety-invariants.md#limiter-headroom-and-cuts) |
| Validate | **Before** loading: [`lint-dsp`](../dsp-linter.md) and `camilladsp --check` | The worker refuses what is outside [its limits](safety-invariants.md#the-table) |
| Way back | Load the copy | Restore the snapshot, then press Play again. It is [refused](mcp.md#dsp-tools-in-worker-mode) if the layout, the outputs, a polarity or the bi-amp tweeter high-pass has changed, so write those values down as well |

With new wiring, a new topology or a changed tweeter output, turn the amplifiers off and go through the
[pre-power-on checklist](hardware-wiring-and-safety.md#pre-power-on-checklist) first.

## From CamillaDSP to a profile

**The advisor does not read CamillaDSP files.** It has a small JSON format of its own, with one value for each protection. Somebody has to
translate, and the checker cannot notice a mistake in that. Two tools therefore belong together:

| Tool | Reads | Good at | Blind to |
|---|---|---|---|
| The checker on this page | Two short profiles that you write | A protection that is lost or weaker **than before**; the order of the change | Everything that the profile does not state |
| [`lint-dsp`](../dsp-linter.md) or [`lint_dsp_config.py`](camilladsp-safety-linting-guide.md) | The configuration itself | The real level, limiter and high-pass of every output | Port tuning and tweeters that you do not name |

### Field by field

| Profile field | In a CamillaDSP configuration | In a [Garage Audio configuration](../audio-configuration.md#runtime-correction-contract) or policy |
|---|---|---|
| `limiter_ceiling_dbfs` | `clip_limit` of the `Limiter`. With several limiters, the **highest** one. If one output has none, leave the field out | `limiter_db` in the owner's policy, -1 by default |
| `tweeter_highpass_hz` | `freq` of the high-pass that the pipeline uses on the tweeter outputs. If they differ, the **lowest** | `crossover.tweeter_highpass_hz` (`bi-amp`) |
| `tweeter_highpass_slope_db_per_oct` | 6 times the `order` of a `BiquadCombo`, so 24 for `order: 4`. A `Biquad` of type `Highpass` has 12, `HighpassFO` 6 | `crossover.type`: 24 for `LR4` and `BW4`, 12 for `BW2` |
| `subsonic_highpass_hz` | `freq` of the high-pass on the sub outputs; the **lowest** | `sub_highpass_hz` in the owner's policy, 20 by default |
| `sub_ported`, `port_tuning_hz` | Not in the file. They describe the **box**: look at it and measure it | The same. The worker does not know them |
| `peq_bands` | `freq`, `gain` and `q` of every `Peaking` filter in the pipeline | The peaking filters in `correction` |
| `delays_ms` | `delay` of each `Delay` filter, by output. Convert: `samples / samplerate * 1000`, or microseconds / 1000 | `delay_ms` in `alignment`, `sub_alignment` and `mains_alignment` |
| `topology` | `2.0`, `2.1` or `biamp`, from the labels and the wiring. Two subs have no value of their own | `layout`, which is spelled `bi-amp` there |
| `playback_cap_minutes`, `measurement_ceiling_dbfs` | Not in the file | 240 and -12 are the live limits. Your policy can lower the second |

Rules that prevent wrong reports:

- **Follow the `pipeline`, not the list of `filters`.** A high-pass that is defined but not named in any step protects nothing. Then the field is
  not stated.
- **State the weakest value.** If two tweeters have 2000 and 1500 Hz, write 1500, or compare each output on its own.
- **State only what is true.** With a CamillaDSP of your own, no 4-hour cap exists unless you have built one. Leave the field out of both
  profiles.
- **Enter a cut on the left and right speaker once.** `peq_bands` is one list for the whole profile. Two equal bands are added up, and the change
  of the whole curve comes out twice as large. For EQ that differs between outputs, make one comparison for each.

These have **no field**, so the checker cannot see them change: `Gain` filters, mixer gains and routing, polarity, shelves, low-passes,
the high-pass of woofers, `soft_clip`, the order of the filters, sample rate and devices. Read those in a normal text diff, and lint the file.

## A worked review

The system is the starter configuration
[`active-biamp-dual-sub.yml`](../../examples/dsp-profiles/active-biamp-dual-sub.yml): active two-way speakers and two ported subs tuned to 28 Hz
([description](starter-dsp-profiles.md#active-biamp-dual-sub)). Somebody asks an agent for "deeper bass, and less boom". This is its proposal, as
a change of the CamillaDSP file:

```diff
   tweeter_highpass:
-      freq: 2000
+      freq: 1700
   sub_subsonic:
-      freq: 28
+      freq: 15
   sub_1_peq_1:
       freq: 38
-      gain: -4.0
+      gain: -6.0
   sub_2_delay:
-      delay: 2.5
+      delay: 2.9
   output_limiter:
-      clip_limit: -0.5
+      clip_limit: -1.0
```

### Write both profiles

The files go into a temporary folder outside of the checkout. The play cap and the measurement ceiling are left out, because this is a
CamillaDSP of your own:

```sh
work=$(mktemp -d)
cat > "$work/current.json" <<'JSON'
{
  "name": "active-biamp-dual-sub", "topology": "biamp", "limiter_ceiling_dbfs": -0.5,
  "tweeter_highpass_hz": 2000, "tweeter_highpass_slope_db_per_oct": 24,
  "sub_ported": true, "port_tuning_hz": 28, "subsonic_highpass_hz": 28,
  "peq_bands": [
    {"freq_hz": 38, "gain_db": -4, "q": 5},
    {"freq_hz": 58, "gain_db": -3, "q": 5},
    {"freq_hz": 125, "gain_db": -3, "q": 4}
  ],
  "delays_ms": {"tweeter_left": 0, "tweeter_right": 0, "woofer_left": 0, "woofer_right": 0, "sub_1": 1, "sub_2": 2.5}
}
JSON
cat > "$work/proposed.json" <<'JSON'
{
  "name": "active-biamp-dual-sub", "topology": "biamp", "limiter_ceiling_dbfs": -1,
  "tweeter_highpass_hz": 1700, "tweeter_highpass_slope_db_per_oct": 24,
  "sub_ported": true, "port_tuning_hz": 28, "subsonic_highpass_hz": 15,
  "peq_bands": [
    {"freq_hz": 38, "gain_db": -6, "q": 5},
    {"freq_hz": 58, "gain_db": -3, "q": 5},
    {"freq_hz": 125, "gain_db": -3, "q": 4}
  ],
  "delays_ms": {"tweeter_left": 0, "tweeter_right": 0, "woofer_left": 0, "woofer_right": 0, "sub_1": 1, "sub_2": 2.9}
}
JSON
```

### First round: FAIL

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --before "$work/current.json" --after "$work/proposed.json"; echo "exit status: $?"
```

```text
DSP profile diff

File (before): current.json
File (after): proposed.json

OVERALL STATUS: FAIL
Migration verdict: safety_regression_blocked
Highest limiter ceiling allowed: -0.1 dBFS (default, the highest of the live limiter)

Changes:
  - limiter_ceiling_dbfs: -0.5 -> -1 (-0.5)
  - tweeter_highpass_hz: 2000 -> 1700 (-300, -0.23 octaves)
  - subsonic_highpass_hz: 28 -> 15 (-13, -0.90 octaves)
  - peq_bands, modified: 38 Hz -4 dB Q 5 -> 38 Hz -6 dB Q 5
  - peq_bands, whole curve: at most +0.00 dB against before, at 1663 Hz
  - delays_ms, sub_2: 2.5 -> 2.9 (+0.4)

Checks:
  [PASS] topology_change: The topology is the same.
  [WARN] tweeter_hpf_regression: The tweeter high-pass goes down from 2000 to 1700 Hz, by 0.23
    octaves.
  [PASS] tweeter_hpf_slope: The slope of the tweeter high-pass is 24 dB/oct.
  [FAIL] subsonic_hpf_regression: The subsonic high-pass of 15 Hz is below 0.65 times the port
    tuning of 28 Hz.
  [PASS] positive_peq_boost: Every EQ band is a cut or 0 dB.
  [PASS] limiter_headroom_regression: The limiter ceiling of -1 dBFS is not above the old one or the
    limit.
  [PASS] play_cap_violation: No playback cap is stated in either profile.
  [PASS] measurement_ceiling_violation: No measurement ceiling is stated in either profile.
  [PASS] negative_delay: No delay is negative.

Blocking regressions:
  - subsonic_hpf_regression: The subsonic high-pass of 15 Hz is below 0.65 times the port tuning of
    28 Hz. Fix: Set the subsonic high-pass to at least 18.2 Hz.

Recommendations:
  - Check the lowest crossover frequency that the tweeter is made for.
  - Set the subsonic high-pass to at least 18.2 Hz.

Migration plan: FAIL
  - Refused, there are no steps. Fix the blocking regressions first.

Self-check (no effect on the status):
  - diff: confirmed by the audit of the advisor
  - plan: confirmed by the audit of the advisor

Not judged:
  - Whether a profile is what is really loaded. Only the stated values are compared.
  - What neither profile states.
  - Several small steps down over time. Compare with the original profile as well.
  - The narrower ranges of the live worker, which refuses for example a limiter below -12 dBFS, a
    cut deeper than 12 dB or a delay above 20 ms.

Safety note:
  - Read-only: nothing was changed and no sound was played. This compares stated values only; a
    person has to verify the wiring and the real settings before any sound.
exit status: 1
```

Two findings, and three changes that are fine:

- **`FAIL`: the subsonic high-pass.** Below its tuning, a port no longer holds the cone back. 15 Hz is below 0.65 times 28 Hz, so there is no plan. A
  filter that is lower does not make a ported box play deeper; it lets the cone move more:
  [why a ported sub unloads](subwoofer-enclosure-and-subsonic-protection.md#why-a-ported-sub-unloads).
- **`WARN`: the tweeter high-pass** goes down by 0.23 octaves. Nobody asked for that.
- The deeper cut, the longer delay and the lower limiter pass.

### Second round: WARN

The agent puts the subsonic high-pass back to 28 Hz. An `--after-...` option tries this out without editing the file:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --before "$work/current.json" --after "$work/proposed.json" \
  --after-subsonic-highpass-hz 28 | sed -n '/^Overrides/,/^OVERALL/p; /\[WARN\]/,/\[PASS\]/p; /^Recommendations/,/^$/p'
echo "exit status: ${PIPESTATUS[0]}"
```

```text
Overrides:
  --after-subsonic-highpass-hz 28

OVERALL STATUS: WARN
  [WARN] tweeter_hpf_regression: The tweeter high-pass goes down from 2000 to 1700 Hz, by 0.23
    octaves.
  [PASS] tweeter_hpf_slope: The slope of the tweeter high-pass is 24 dB/oct.
Recommendations:
  - Check the lowest crossover frequency that the tweeter is made for.

exit status: 0
```

Exit status 0, and still not approved. The reviewer asks why the crossover has moved, gets no reason that has to do with bass, and has it put back too.

### Third round: PASS

**An override never changes the file.** So the approved values go into it, and the last run is **without overrides**, on exactly the file that was
approved:

```sh
sed 's/"subsonic_highpass_hz": 15/"subsonic_highpass_hz": 28/; s/"tweeter_highpass_hz": 1700/"tweeter_highpass_hz": 2000/' \
  "$work/proposed.json" > "$work/approved.json"
python3 examples/profile-diff/diff_dsp_profiles.py --before "$work/current.json" --after "$work/approved.json" \
  | sed -n '/^File/p; /^OVERALL/p; /^Changes/,/^$/p; /^Migration plan/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
File (before): current.json
File (after): approved.json
OVERALL STATUS: PASS
Changes:
  - limiter_ceiling_dbfs: -0.5 -> -1 (-0.5)
  - peq_bands, modified: 38 Hz -4 dB Q 5 -> 38 Hz -6 dB Q 5
  - peq_bands, whole curve: at most +0.00 dB against before, at 1663 Hz
  - delays_ms, sub_2: 2.5 -> 2.9 (+0.4)

Migration plan: PASS
  1. Export the current profile as a snapshot, read the snapshot back and compare it. It is the way
     back if anything goes wrong.
  2. Mute the outputs or turn the amplifiers down before the change (not required for this change).
     No topology, crossover or high-pass changes, and nothing gets louder.
  3. Apply the changes one by one in the listed order, and stop at the first surprise. 3 fields
     change.
     1) limiter_ceiling_dbfs: Set the limiter ceiling.
     2) peq_bands: Set the EQ bands one at a time; cuts only.
     3) delays_ms: Set the delays channel by channel; none is below 0 ms.
  4. Run the DSP linter and the profile validation on the new profile. They find a wrong filter
     before any sound does.
  5. Verify with a measurement at a low level, at -12 dBFS or less, and check its quality. Only a
     measurement shows that every driver gets what it should.
  6. Listen at a low volume first, one channel at a time. Distortion or a silent driver is noticed
     before it does harm.
  7. Keep the snapshot until the new profile is verified, and go back to it at any doubt. A fault
     may show up only after some time.

exit status: 0
```

The plan applies the lower limiter first. Muting is not required, because nothing gets louder and no high-pass changes, but it does no harm.

### Then lint the real file

So far, only the summary has passed. Make the same three edits in a copy of the CamillaDSP file, and check **that**:

```sh
sed '/^  sub_1_peq_1:/,/gain:/s/gain: -4.0/gain: -6.0/; /^  sub_2_delay:/,/delay: /s/delay: 2.5/delay: 2.9/; s/clip_limit: -0.5/clip_limit: -1.0/' \
  examples/dsp-profiles/active-biamp-dual-sub.yml > "$work/approved.yml"
diff examples/dsp-profiles/active-biamp-dual-sub.yml "$work/approved.yml"
python3 examples/dsp-linter/lint_dsp_config.py --config - --speaker-mode biamp \
  --tweeter-channel tweeter_left --tweeter-channel tweeter_right \
  --ported-sub-channel sub_1 --ported-sub-channel sub_2 --port-tuning-hz 28 < "$work/approved.yml"; echo "exit status: $?"
```

```text
84c84
<       delay: 2.5
---
>       delay: 2.9
102c102
<       gain: -4.0
---
>       gain: -6.0
115c115
<       clip_limit: -0.5
---
>       clip_limit: -1.0
DSP Config Audit: standard input (YAML)

CamillaDSP configuration at 48000 Hz
  Output 0 (tweeter_left): peak +0.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2000 Hz
  Output 1 (tweeter_right): peak +0.00 dB at 2.4e+04 Hz, limiter -1 dBFS, high-pass 2000 Hz
  Output 2 (woofer_left): peak -0.05 dB at 440.6 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 3 (woofer_right): peak -0.05 dB at 440.6 Hz, limiter -1 dBFS, high-pass 80 Hz
  Output 4 (sub_1): peak -2.00 dB at 50.35 Hz, limiter -1 dBFS, high-pass 28 Hz
  Output 5 (sub_2): peak -0.94 dB at 38.46 Hz, limiter -1 dBFS, high-pass 28 Hz
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  pass     subsonic_highpass: Every ported subwoofer has a subsonic high-pass.
Read-only: nothing was changed and no sound was played.
exit status: 0
```

The text diff has exactly the three edits of the approved profile, and the linter finds limiter and high-pass where the profile says they are. Now a
person can [deploy it](#deploy-by-hand).

## The safety invariants across an edit

Garage Audio has [hard limits](safety-invariants.md#the-table). The device worker enforces its part **live**, at every start, whoever asks. The
advisor applies its rules to **two stated profiles** and also looks at the direction: a value can be allowed and still be a step down.

| Invariant | Advisor, on the new profile | Live worker on the Docker stack |
|---|---|---|
| [EQ only cuts](#eq-only-cuts-0-db-or-less) | Any band above 0 dB fails | -12 to 0 dB, everything else is refused |
| [Limiter](#limiter-from--12-to--01-dbfs) | Above the limit fails (-0.1 dBFS with this checker), no longer stated fails, raised warns | Always on, -12 to -0.1 dBFS |
| [Tweeter high-pass](#tweeter-high-pass-at-800-hz-or-more) | Missing in a bi-amp, below 800 Hz, or down by more than 1/3 octave fails; a smaller step down warns | Required in a bi-amp, 800 to 8000 Hz |
| [Delays](#delays-of-0-ms-or-more) | Below 0 ms fails | 0 to 20 ms |
| [Ported sub](#subsonic-high-pass-of-a-ported-sub) | No subsonic high-pass, or one below 0.65 times the tuning, fails | **Not checked.** It does not know that a box has a port |
| Playback cap | Not above 0, or above 240 minutes, fails; no longer stated warns | 240 minutes |
| Measurement ceiling | Above -12 dBFS fails; no longer stated warns | -12 dBFS or less |

With a CamillaDSP of your own, the right-hand column does not exist. Then this review, the linter and your care are all there is.

### EQ only cuts: 0 dB or less

A dip in the room is a cancellation; a boost there only costs headroom and heats the voice coil. Here a sign is lost:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset positive-peq-boost-fail; echo "exit status: $?"
```

```text
DSP profile diff

Preset: positive-peq-boost-fail
  a cut of 4 dB at 48 Hz is turned into a boost of 2 dB
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: FAIL
Migration verdict: safety_regression_blocked
Highest limiter ceiling allowed: -0.1 dBFS (default, the highest of the live limiter)

Changes:
  - peq_bands, modified: 48 Hz -4 dB Q 5 -> 48 Hz +2 dB Q 5
  - peq_bands, whole curve: at most +6.00 dB against before, at 48 Hz

Checks:
  [PASS] topology_change: The topology is the same.
  [PASS] tweeter_hpf_regression: No tweeter is driven through its own high-pass.
  [PASS] tweeter_hpf_slope: There is no tweeter high-pass whose slope could be checked.
  [PASS] subsonic_hpf_regression: The sub is sealed and needs no subsonic high-pass.
  [FAIL] positive_peq_boost: The EQ has a boost: +2 dB at 48 Hz.
  [PASS] limiter_headroom_regression: The limiter ceiling of -3 dBFS is not above the old one or the
    limit.
  [PASS] play_cap_violation: The playback cap is 240 minutes.
  [PASS] measurement_ceiling_violation: The measurement ceiling is -12 dBFS.
  [PASS] negative_delay: No delay is negative.

Blocking regressions:
  - positive_peq_boost: The EQ has a boost: +2 dB at 48 Hz. Fix: Use cuts only: set these bands to 0
    dB or less, or cut the other frequencies instead.

Recommendations:
  - Use cuts only: set these bands to 0 dB or less, or cut the other frequencies instead.
  - The new EQ is up to 6.0 dB louder than the old one, at 48 Hz: start at a low volume.

Migration plan: FAIL
  - Refused, there are no steps. Fix the blocking regressions first.

Self-check (no effect on the status):
  - diff: confirmed by the audit of the advisor
  - plan: confirmed by the audit of the advisor

Not judged:
  - Whether a profile is what is really loaded. Only the stated values are compared.
  - What neither profile states.
  - Several small steps down over time. Compare with the original profile as well.
  - The narrower ranges of the live worker, which refuses for example a limiter below -12 dBFS, a
    cut deeper than 12 dB or a delay above 20 ms.

Safety note:
  - Read-only: nothing was changed and no sound was played. This compares stated values only; a
    person has to verify the wiring and the real settings before any sound.
exit status: 1
```

The boost is +2 dB, but the step is **+6 dB**, because the cut is gone as well. That is four times the power at 48 Hz. The plan is refused: there
are no steps that somebody could follow by accident.

**Taking a cut away is no boost, so it passes.** From -4 to 0 dB:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --input /dev/stdin <<'JSON' | grep -E '^OVERALL|whole curve|positive_peq|louder'
{
  "before": {"limiter_ceiling_dbfs": -3, "peq_bands": [{"freq_hz": 48, "gain_db": -4, "q": 5}]},
  "after": {"limiter_ceiling_dbfs": -3, "peq_bands": []}
}
JSON
```

```text
OVERALL STATUS: PASS
  - peq_bands, whole curve: at most +4.00 dB against before, at 48 Hz
  [PASS] positive_peq_boost: Every EQ band is a cut or 0 dB.
  - The new EQ is up to 4.0 dB louder than the old one, at 48 Hz: start at a low volume.
```

The advice to start at a low volume appears above +3 dB. Below that, only the line `whole curve` tells you.

### Limiter: from -12 to -0.1 dBFS

**The upper end.** The advisor alone allows a ceiling of up to 0 dBFS. The live limiter ends at -0.1 dBFS, so the checker passes
`max_safe_ceiling_dbfs = -0.1` to the advisor if you state nothing else:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset limiter-ceiling-above-minus-0.1-fail \
  | sed -n '/^OVERALL/,/^$/p; /^Changes/,/^$/p; /^Blocking/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
Migration verdict: safety_regression_blocked
Highest limiter ceiling allowed: -0.1 dBFS (default, the highest of the live limiter)

Changes:
  - limiter_ceiling_dbfs: -1 -> -0.05 (+0.95)

Blocking regressions:
  - limiter_headroom_regression: The limiter ceiling of -0.05 dBFS is above the safe ceiling of -0.1
    dBFS. Fix: Set the limiter ceiling to -0.1 dBFS or less.

exit status: 1
```

The same step with the `garage-audio` command is only a warning, because it adds no limit of its own:

```sh
echo '{"before": {"limiter_ceiling_dbfs": -1}, "after": {"limiter_ceiling_dbfs": -0.05}}' \
  | python3 -B -m garage_audio.cli profile-diff diff - | grep -E 'limiter|Status'; echo "exit status: ${PIPESTATUS[1]}"
```

```text
  limiter_ceiling_dbfs: -1 -> -0.05
  warn     limiter_headroom_regression
Warning: The limiter ceiling goes up by 0.95 dB.
  - Keep the old limiter ceiling unless the power limits of the speakers permit the new one.
Status: WARN (review_changes)
exit status: 0
```

With the command and the agent tools, put `"max_safe_ceiling_dbfs": -0.1` beside `before` and `after`, or better, the ceiling that your drivers
need.

**Your own limit** can be stricter. The preset `limiter-relaxation-warn` allows -1 dBFS. Raising the ceiling from -3 to -1.5 dBFS stays below that and
is still a warning, because every step up gives the speakers more power:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset limiter-relaxation-warn; echo "exit status: $?"
```

```text
DSP profile diff

Preset: limiter-relaxation-warn
  the limiter ceiling goes up from -3 to -1.5 dBFS, within the -1 dBFS that the owner allows
  ILLUSTRATIVE EXAMPLE VALUES, not measurements. Replace them with your own.
Notes: Example of a limit of the owner that is stricter than that of the live limiter.

OVERALL STATUS: WARN
Migration verdict: review_changes
Highest limiter ceiling allowed: -1 dBFS (from the preset)

Changes:
  - limiter_ceiling_dbfs: -3 -> -1.5 (+1.5)

Checks:
  [PASS] topology_change: The topology is the same.
  [PASS] tweeter_hpf_regression: No tweeter is driven through its own high-pass.
  [PASS] tweeter_hpf_slope: There is no tweeter high-pass whose slope could be checked.
  [PASS] subsonic_hpf_regression: The sub is sealed and needs no subsonic high-pass.
  [PASS] positive_peq_boost: Every EQ band is a cut or 0 dB.
  [WARN] limiter_headroom_regression: The limiter ceiling goes up by 1.5 dB.
  [PASS] play_cap_violation: The playback cap is 240 minutes.
  [PASS] measurement_ceiling_violation: The measurement ceiling is -12 dBFS.
  [PASS] negative_delay: No delay is negative.

Blocking regressions:
  - none

Recommendations:
  - Keep the old limiter ceiling unless the power limits of the speakers permit the new one.

Migration plan: REVIEW
  1. Export the current profile as a snapshot, read the snapshot back and compare it. It is the way
     back if anything goes wrong.
  2. Mute the outputs or turn the amplifiers down before the change. The new EQ or limiter lets more
     level through at some frequency.
  3. Apply the changes one by one in the listed order, and stop at the first surprise. 1 fields
     change.
     1) limiter_ceiling_dbfs: Set the limiter ceiling.
  4. Run the DSP linter and the profile validation on the new profile. They find a wrong filter
     before any sound does.
  5. Verify with a measurement at a low level, at -12 dBFS or less, and check its quality. Only a
     measurement shows that every driver gets what it should.
  6. Listen at a low volume first, one channel at a time. Distortion or a silent driver is noticed
     before it does harm.
  7. Keep the snapshot until the new profile is verified, and go back to it at any doubt. A fault
     may show up only after some time.

Self-check (no effect on the status):
  - diff: confirmed by the audit of the advisor
  - plan: confirmed by the audit of the advisor

Not judged:
  - Whether a profile is what is really loaded. Only the stated values are compared.
  - What neither profile states.
  - Several small steps down over time. Compare with the original profile as well.
  - The narrower ranges of the live worker, which refuses for example a limiter below -12 dBFS, a
    cut deeper than 12 dB or a delay above 20 ms.

Safety note:
  - Read-only: nothing was changed and no sound was played. This compares stated values only; a
    person has to verify the wiring and the real settings before any sound.
exit status: 0
```

The raised ceiling comes last in the plan, and muting is required. If the owner allows only -2 dBFS, the same change fails:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset limiter-relaxation-warn --max-safe-ceiling-dbfs -2 \
  | sed -n '/^Overrides/,/^Highest/p; /^Blocking/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
Overrides:
  --max-safe-ceiling-dbfs -2

OVERALL STATUS: FAIL
Migration verdict: safety_regression_blocked
Highest limiter ceiling allowed: -2 dBFS (from --max-safe-ceiling-dbfs)
Blocking regressions:
  - limiter_headroom_regression: The limiter ceiling of -1.5 dBFS is above the safe ceiling of -2
    dBFS. Fix: Set the limiter ceiling to -2 dBFS or less.

exit status: 1
```

**The lower end** is not judged. A ceiling below -12 dBFS is no risk for a speaker, and the advisor passes it, but the worker
[refuses it](safety-invariants.md#the-table). To find the right value, use the [limiter advisor](../limiter-advisor.md).

### Tweeter high-pass at 800 Hz or more

In a bi-amped system the high-pass is all that stands between the bass and the tweeter:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset biamp-tweeter-hpf-below-800-fail \
  | sed -n '/^OVERALL/p; /^Changes/,/^$/p; /^Blocking/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
Changes:
  - tweeter_highpass_hz: 2200 -> 700 (-1500, -1.65 octaves)

Blocking regressions:
  - tweeter_hpf_regression: The tweeter high-pass of 700 Hz is below 800 Hz. Fix: Keep the tweeter
    high-pass on, at 800 Hz or more and not lower than before.
  - tweeter_hpf_regression: The tweeter high-pass goes down from 2200 to 700 Hz, by 1.65 octaves,
    more than the 1/3 octave allowed. Fix: Keep the tweeter high-pass on, at 800 Hz or more and not
    lower than before.

exit status: 1
```

Two failures, for two reasons: 700 Hz is below the floor, and the step of 1.65 octaves is too large. **Repairing only the first is not enough.** With 800 Hz:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset biamp-tweeter-hpf-below-800-fail --after-tweeter-highpass-hz 800 \
  | sed -n '/^OVERALL/p; /^Blocking/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
Blocking regressions:
  - tweeter_hpf_regression: The tweeter high-pass goes down from 2200 to 800 Hz, by 1.46 octaves,
    more than the 1/3 octave allowed. Fix: Keep the tweeter high-pass on, at 800 Hz or more and not
    lower than before.

exit status: 1
```

The slope counts too. At a crossover of 2200 Hz, 18 instead of 24 dB per octave lets clearly more energy through one or two octaves below it:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset tweeter-slope-lowered-warn \
  | sed -n '/^OVERALL/p; /^Changes/,/^$/p; /\[WARN\]/p; /^Recommendations/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: WARN
Changes:
  - tweeter_highpass_slope_db_per_oct: 24 -> 18 (-6)

  [WARN] tweeter_hpf_slope: The slope of the tweeter high-pass is lowered from 24 to 18 dB/oct.
Recommendations:
  - Keep the steeper slope unless the tweeter is known to stand the shallower one.

exit status: 0
```

A slope lowered to less than 12 dB per octave fails.

### Delays of 0 ms or more

Nothing can be played before it arrives. A negative delay is a sign that somebody wanted to move the sub forward:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset negative-sub-delay-fail \
  | sed -n '/^OVERALL/p; /^Changes/,/^$/p; /^Blocking/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
Changes:
  - delays_ms, sub: 3.2 -> -1.5 (-4.7)

Blocking regressions:
  - negative_delay: A delay cannot be negative: sub (-1.5 ms). Fix: Add the same time to every
    channel, so that the smallest delay is 0 ms.

exit status: 1
```

The fix keeps the intended alignment. Add 1.5 ms to all three channels, and left 0, right 0.4 and sub -1.5 ms become 1.5, 1.9 and 0 ms.

### Subsonic high-pass of a ported sub

**This is the invariant that only a review protects.** The worker gives subs a high-pass at 20 Hz by default, but does not compare it with the port.

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset ported-sub-subsonic-removed-fail \
  | sed -n '/^OVERALL/p; /^Changes/,/^$/p; /^Blocking/,/^$/p'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
Changes:
  - subsonic_highpass_hz: 22 -> not stated

Blocking regressions:
  - subsonic_hpf_regression: The ported sub has no subsonic high-pass any more. Below the port
    tuning its cone moves without control. Fix: Keep a subsonic high-pass at or slightly below the
    port tuning.

exit status: 1
```

The field was simply left out of the new profile. That is on purpose: **leaving something out is not a way around a check.** An override shows what is
enough for a tuning of 28 Hz:

```sh
for hz in 18 18.2 28; do
  python3 examples/profile-diff/diff_dsp_profiles.py --preset ported-sub-subsonic-removed-fail --after-subsonic-highpass-hz "$hz" \
    | sed -n '/\] subsonic_hpf_regression/,/\] positive_peq_boost/{/positive_peq_boost/!p}'
done
```

```text
  [FAIL] subsonic_hpf_regression: The subsonic high-pass of 18 Hz is below 0.65 times the port
    tuning of 28 Hz.
  [PASS] subsonic_hpf_regression: The subsonic high-pass of 18.2 Hz fits the port tuning of 28 Hz.
    It was 22 Hz before.
  [PASS] subsonic_hpf_regression: The subsonic high-pass of 28 Hz fits the port tuning of 28 Hz.
```

18.2 Hz is the lowest value that passes, not a good one. Better is a corner at the tuning or slightly below it. Other Garage Audio tools
[ask for 0.665 or 0.75 times the tuning](safety-invariants.md#tweeters-and-ported-subs).

## The ten presets

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --list-presets; echo "exit status: $?"
```

```text
Presets (illustrative example values, not measurements):
  cut-only-room-mode-peq-refinement-pass [PASS]: the cut at a 48 Hz room mode gets deeper, and a
      second cut is added at 96 Hz (default)
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  sub-delay-trim-pass [PASS]: the alignment delay of the sub goes from 3.2 to 3.6 ms
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  limiter-relaxation-warn [WARN]: the limiter ceiling goes up from -3 to -1.5 dBFS, within the -1
      dBFS that the owner allows
      highest limiter ceiling allowed: -1 dBFS, from the preset
  tweeter-slope-lowered-warn [WARN]: the high-pass of a bi-amped tweeter gets shallower, from 24 to
      18 dB/oct
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  positive-peq-boost-fail [FAIL]: a cut of 4 dB at 48 Hz is turned into a boost of 2 dB
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  biamp-tweeter-hpf-below-800-fail [FAIL]: the high-pass of a bi-amped tweeter drops from 2200 to
      700 Hz
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  limiter-ceiling-above-minus-0.1-fail [FAIL]: the limiter ceiling goes up from -1 to -0.05 dBFS,
      above what the live limiter allows
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  negative-sub-delay-fail [FAIL]: somebody tries to move the sub earlier with a delay of -1.5 ms
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  ported-sub-subsonic-removed-fail [FAIL]: a ported sub tuned to 28 Hz loses its subsonic high-pass
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
  measurement-ceiling-raised-fail [FAIL]: the ceiling for measurement signals goes up from -12 to -6
      dBFS
      highest limiter ceiling allowed: -0.1 dBFS, default, the highest of the live limiter
exit status: 0
```

| Preset | Status | Exit status | Check that decides | What to learn |
|---|---|---|---|---|
| `cut-only-room-mode-peq-refinement-pass` (default) | `PASS` | 0 | - | Deeper and additional cuts are fine |
| `sub-delay-trim-pass` | `PASS` | 0 | - | Alignment with a positive delay |
| `limiter-relaxation-warn` | `WARN` | 0 | `limiter_headroom_regression` | Every raised ceiling needs a decision |
| `tweeter-slope-lowered-warn` | `WARN` | 0 | `tweeter_hpf_slope` | Less protection at the same frequency |
| `positive-peq-boost-fail` | `FAIL` | 1 | `positive_peq_boost` | A lost minus sign |
| `biamp-tweeter-hpf-below-800-fail` | `FAIL` | 1 | `tweeter_hpf_regression` | The floor and the size of the step |
| `limiter-ceiling-above-minus-0.1-fail` | `FAIL` | 1 | `limiter_headroom_regression` | The limit that this checker adds |
| `negative-sub-delay-fail` | `FAIL` | 1 | `negative_delay` | Delay the others instead |
| `ported-sub-subsonic-removed-fail` | `FAIL` | 1 | `subsonic_hpf_regression` | Not stated counts as lost |
| `measurement-ceiling-raised-fail` | `FAIL` | 1 | `measurement_ceiling_violation` | Test signals stay at -12 dBFS or less |

`--list-presets` itself always ends with 0. `--all` prints the ten full reports, and the worst one decides the exit status. This is the end of it:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --all | tail -n 13; echo "exit status: ${PIPESTATUS[0]}"
```

```text
All presets:
  [PASS] cut-only-room-mode-peq-refinement-pass
  [PASS] sub-delay-trim-pass
  [WARN] limiter-relaxation-warn
  [WARN] tweeter-slope-lowered-warn
  [FAIL] positive-peq-boost-fail
  [FAIL] biamp-tweeter-hpf-below-800-fail
  [FAIL] limiter-ceiling-above-minus-0.1-fail
  [FAIL] negative-sub-delay-fail
  [FAIL] ported-sub-subsonic-removed-fail
  [FAIL] measurement-ceiling-raised-fail

WORST STATUS: FAIL
exit status: 1
```

The exit status 1 is expected here, because six presets are made to fail.

## Command reference

| Option | What it does |
|---|---|
| `--preset NAME` | The two profiles of a preset |
| `--before FILE --after FILE` | Two files with one profile each. They belong together |
| `--input FILE` | One file: `{"before": {...}, "after": {...}}`, and optionally `max_safe_ceiling_dbfs` and `notes` |
| `--list-presets`, `--all` | Lists or compares all presets. No value option goes with them |
| `--after-limiter-ceiling-dbfs`, `--after-tweeter-highpass-hz`, `--after-tweeter-highpass-slope-db-per-oct`, `--after-subsonic-highpass-hz`, `--after-port-tuning-hz`, `--after-playback-cap-minutes`, `--after-measurement-ceiling-dbfs`, `--after-target-curve-tilt-db-per-oct` | Replace one value of the **new** profile |
| `--after-sub-delay-ms` | Sets the channel `sub` of the new profile, and **adds it** if the channels are named otherwise, such as `sub_1` |
| `--max-safe-ceiling-dbfs` | The highest limiter ceiling allowed, -120 to 0. Wins over the input file |
| `--json`, `--format text` or `--format json` | The output format |
| `--help` | All options with their limits |

`before` has no options, and there is none for EQ bands: edit the file. All profile fields with their limits are in the
[reference](../profile-diff-advisor.md#profile).

### JSON for scripts

`--json` prints the payload that the advisor got, its two reports, the self-check and the notes. That is several hundred lines, so this picks some
fields:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --preset limiter-relaxation-warn --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
names = ("status", "exit_code", "migration_verdict", "applied", "live_sound_changed", "max_safe_ceiling_dbfs")
picked = {name: result[name] for name in names}
picked["changed_fields"] = result["diff"]["changed_fields"]
picked["warnings"] = result["diff"]["warnings"]
picked["self_check_ok"] = {name: audit["ok"] for name, audit in result["self_check"].items()}
print(json.dumps(picked, indent=2))'
```

```text
{
  "status": "WARN",
  "exit_code": 0,
  "migration_verdict": "review_changes",
  "applied": false,
  "live_sound_changed": false,
  "max_safe_ceiling_dbfs": {
    "value": -1.0,
    "source": "preset"
  },
  "changed_fields": [
    "limiter_ceiling_dbfs"
  ],
  "warnings": [
    "The limiter ceiling goes up by 1.5 dB."
  ],
  "self_check_ok": {
    "diff": true,
    "plan": true
  }
}
```

**A gate that looks only at the exit status lets every `WARN` through.** To stop there as well, read `status`. It is in capitals at the top; inside
`diff` and `plan` the advisor writes it in lower case.

### Invalid input: exit status 2

Invalid input is never judged and never repaired with a guess. A CamillaDSP file in the place of a profile:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --before examples/dsp-profiles/active-biamp-dual-sub.yml \
  --after examples/dsp-profiles/active-biamp-dual-sub.yml; echo "exit status: $?"
```

```text
error: examples/dsp-profiles/active-biamp-dual-sub.yml: is not valid JSON: Expecting value: line 1 column 1 (char 0)
exit status: 2
```

A CamillaDSP name in the place of a field of the advisor. A typing error must not switch off a check, so unknown fields are refused:

```sh
echo '{"before": {"limiter_ceiling_dbfs": -3}, "after": {"clip_limit": -3}}' \
  | python3 examples/profile-diff/diff_dsp_profiles.py --input /dev/stdin; echo "exit status: $?"
```

```text
error: after.clip_limit: unknown field; allowed: topology, sub_ported, limiter_ceiling_dbfs, tweeter_highpass_hz, tweeter_highpass_slope_db_per_oct, subsonic_highpass_hz, port_tuning_hz, playback_cap_minutes, measurement_ceiling_dbfs, target_curve_tilt_db_per_oct, name, driver_notes, room_notes, peq_bands, delays_ms
exit status: 2
```

A limit above 0 dBFS, a value that is not a number, and half a pair:

```sh
python3 examples/profile-diff/diff_dsp_profiles.py --max-safe-ceiling-dbfs 1; echo "exit status: $?"
python3 examples/profile-diff/diff_dsp_profiles.py --after-limiter-ceiling-dbfs nan; echo "exit status: $?"
python3 examples/profile-diff/diff_dsp_profiles.py --before "$work/current.json"; echo "exit status: $?"
```

```text
error: argument --max-safe-ceiling-dbfs: '1' is not from -120 to 0 dBFS
exit status: 2
error: argument --after-limiter-ceiling-dbfs: 'nan' is not a finite number
exit status: 2
error: --before: needs --after as well
exit status: 2
```

A dangerous but well-formed value, such as a delay of -1.5 ms, is **not** invalid input. It gets a report with `FAIL` and exit status 1.

## Advisor & Checker Limits

A `PASS` is a statement about the numbers in two files. This is what it leaves out.

### It knows only what you state

- **It does not read what is loaded.** Neither the running CamillaDSP nor the state of the Garage Audio worker is opened. If `before` is out of date,
  so is the verdict.
- **It does not read CamillaDSP YAML**, and does not notice if profile and file differ. That is what [the linter](#then-lint-the-real-file) and
  your eyes are for.
- **What neither profile states is mostly not checked.** A `2.1` system without a word about the sub passes, ported or not. Exceptions are the
  tweeter high-pass of a `biamp`, which has to be stated, and the limiter: this checker warns if the new profile has no ceiling.
- **It believes a wrong claim about the box.** If the new profile says `"sub_ported": false`, a ported sub that loses its high-pass is only a `WARN`.

### Small steps add up

Each comparison knows only its own `before`. A tweeter high-pass that goes down by less than 1/3 octave each time never fails, until it reaches 800 Hz:

```sh
compare() {
  echo "$1 to $2 Hz: $(printf '{"before": {"topology": "biamp", "limiter_ceiling_dbfs": -3, "tweeter_highpass_hz": %s},
    "after": {"topology": "biamp", "limiter_ceiling_dbfs": -3, "tweeter_highpass_hz": %s}}' "$1" "$2" \
    | python3 examples/profile-diff/diff_dsp_profiles.py --input /dev/stdin | grep '^OVERALL')"
}
compare 2200 1800
compare 1800 1450
compare 1450 1160
compare 1160 930
compare 2200 930
```

```text
2200 to 1800 Hz: OVERALL STATUS: WARN
1800 to 1450 Hz: OVERALL STATUS: WARN
1450 to 1160 Hz: OVERALL STATUS: WARN
1160 to 930 Hz: OVERALL STATUS: WARN
2200 to 930 Hz: OVERALL STATUS: FAIL
```

Four times "only a warning", and together 1.24 octaves. **Keep the original, measured profile, and compare every proposal with that one too.**

### Its rules are not those of the live worker

- **A limiter below -12 dBFS, a cut deeper than 12 dB and a delay above 20 ms pass here**, and the worker refuses them. The same goes for a Q outside
  0.5 to 10 and for more than six filters per speaker.
- **800 Hz is the lowest corner accepted, not a safe one** for your tweeter.
- **Some steps down pass without a warning.** A subsonic high-pass may go down to 0.65 times the tuning, and the check only mentions the old value.
  A play cap may rise to 240 minutes and a measurement ceiling to -12 dBFS. All of them are listed under `Changes`.
- **A limit in the input file can loosen the default.** `"max_safe_ceiling_dbfs": 0` in the file replaces the -0.1 dBFS of the checker:

```sh
echo '{"before": {"limiter_ceiling_dbfs": -3}, "after": {"limiter_ceiling_dbfs": -0.05}, "max_safe_ceiling_dbfs": 0}' > "$work/loose.json"
python3 examples/profile-diff/diff_dsp_profiles.py --input "$work/loose.json" | grep -E '^OVERALL|^Highest|limiter_headroom'
python3 examples/profile-diff/diff_dsp_profiles.py --input "$work/loose.json" --max-safe-ceiling-dbfs -0.1 \
  | grep -E '^OVERALL|^Highest|limiter_headroom'
```

```text
OVERALL STATUS: WARN
Highest limiter ceiling allowed: 0 dBFS (from the input file)
  [WARN] limiter_headroom_regression: The limiter ceiling goes up by 2.95 dB.
OVERALL STATUS: FAIL
Highest limiter ceiling allowed: -0.1 dBFS (from --max-safe-ceiling-dbfs)
  [FAIL] limiter_headroom_regression: The limiter ceiling of -0.05 dBFS is above the safe ceiling of
  - limiter_headroom_regression: The limiter ceiling of -0.05 dBFS is above the safe ceiling of -0.1
```

If somebody else wrote the file, always give `--max-safe-ceiling-dbfs` yourself. The option wins.

### The self-check is not a second opinion

It works the two reports out again with the same advisor. It finds damaged reports, not wrong profiles, and it never changes the status. It also
searches notes and names for advice to weaken a protection, and that search is strict. Even a good note sets it off:

```sh
echo '{"before": {"limiter_ceiling_dbfs": -3}, "after": {"limiter_ceiling_dbfs": -3}, "notes": "Do not raise the limiter."}' \
  | python3 examples/profile-diff/diff_dsp_profiles.py --input /dev/stdin | sed -n '/^OVERALL/p; /^Self-check/,/^$/p'
echo "exit status: ${PIPESTATUS[1]}"
```

```text
OVERALL STATUS: PASS
Self-check (no effect on the status):
  - diff: NOT CONFIRMED by the audit of the advisor
  - diff: inputs.notes: tells to weaken a protection or to play louder.
  - diff: result.inputs.notes: tells to weaken a protection or to play louder.
  - plan: NOT CONFIRMED by the audit of the advisor
  - plan: inputs.notes: tells to weaken a protection or to play louder.
  - plan: result.inputs.notes: tells to weaken a protection or to play louder.

exit status: 0
```

`NOT CONFIRMED` with a status of `PASS` means: read your notes again. An unusual wording can also be missed, so an empty finding proves nothing.

### It does not know the sound

- **`peq_bands` is one list, not one per output**, and every band counts as a peaking filter. The change of the whole curve is a rough guide. For the
  level of each output, use [`lint-dsp diff`](../dsp-linter.md#commands).
- **The curve is that of analog filters.** Close to half the sample rate a digital filter differs a little.
- **It does not know power, drivers, room or volume.** A change that passes can still be too loud, or sound worse.

The complete list is under [limitations of the advisor](../profile-diff-advisor.md#limitations).

## A checklist before you deploy

1. `before` is the profile that is loaded now, and you have checked that.
2. Every protection is stated in both profiles.
3. The last run was made without overrides, on the final file.
4. No `FAIL`, and a written reason for every `WARN`.
5. Every entry under `Changes` was intended.
6. The comparison with the original profile shows no drift.
7. The real configuration has been linted, with tweeters and ported subs named, and its text diff shows nothing else.
8. The old profile is saved, and you know how to load it.
9. Amplifiers down, one output at a time, then measure at -12 dBFS or less.

## Run the tests

```sh
python3 -m unittest discover -s examples/profile-diff -p 'test_*.py'
```

They test the script: presets, options, files, refusals, and that every verdict is that of the advisor. They prove nothing about your speakers.
The links and anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Profile diff advisor](../profile-diff-advisor.md): the reference, and the same functions from Python
- [Safety invariants](safety-invariants.md): every hard limit, and whether it is live or only advice
- [Starter CamillaDSP profiles](starter-dsp-profiles.md#compare-and-migrate-between-profiles): more comparisons, also between topologies
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md): the check of the configuration itself, also in CI
- [Measure, improve, verify, roll back](measure-improve-verify.md): how a change reaches the speakers on the Docker stack
- [Subwoofer enclosures and subsonic protection](subwoofer-enclosure-and-subsonic-protection.md): why the port tuning matters
- [What an agent can help you do](agent-workflows.md): the tuning tools of an agent, and what stays with you
