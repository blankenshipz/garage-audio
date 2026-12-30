# DSP migrator

You want to change a CamillaDSP configuration that is playing: a deeper cut on a room mode, another subwoofer delay, a new crossover, another
sample rate. The migrator compares the old file with the new one, blocks the change if it takes away a protection, and prints the
steps of a silent cutover together with the way back. The code is in `garage_audio/dsp_migrator.py` (standard library only) and is used as
a [command](#quickstart) or [from Python](#from-python).

**It is read-only.** It reads two files and prints. It opens no audio device, uses no network, writes nothing and applies nothing. Every
report is marked `"applied": false` and `"live_sound_changed": false`.

## Why this exists

A configuration is a text file, and one wrong number in it can destroy a tweeter. A plain text diff shows that `2000` became `500`. It does
not say that this was the high-pass of the tweeter. The migrator does:

| Your edit | What can go wrong unnoticed | What the migrator does |
|---|---|---|
| Room EQ | A dip is "corrected" with a boost, and the amplifier clips | `FAIL` for every gain above 0 dB |
| Subwoofer delay | A sign error, or milliseconds mixed up with samples | `FAIL` outside 0 to 20 ms, whatever the unit |
| Crossover | The tweeter gets bass, or LR4 becomes LR2 and the polarity is wrong | `FAIL` for the high-pass, `WARN` for the slope |
| Sample rate | The source still runs at the old rate | `WARN` without a resampler |
| Tidying up the pipeline | The limiter or the subsonic high-pass is gone | `FAIL` if an output lost its limiter or a ported subwoofer its high-pass |
| Any reload | A thump, or no known good file to return to | A muted [cutover and a rollback](#cutover-and-rollback), both tied to hashes |

An agent can use the exit status as a gate: `1` and `2` mean stop. A `WARN` also exits with `0`, so an agent should read `verdict` and show
the warnings to a person.

Related pages:

- The [DSP linter](dsp-linter.md) judges one configuration in depth and sweeps the frequency response of every output. Use both: the migrator
  for the change, the linter for [what it cannot see](#limits).
- The [active bi-amp crossover guide](guides/active-biamp-crossover-guide.md) covers the protection of the tweeter, and the
  [amplifier sequencing guide](guides/amp-sequencing-and-thump-prevention-guide.md) thumps from the amplifiers themselves.
- The [sample rate advisor](sample-rate-advisor.md) and the
  [source switching guide](guides/source-switching-and-sample-rate-guide.md) help with another sample rate.
- The [safety invariants](guides/safety-invariants.md) are the rules behind the gate.

## Quickstart

Run every command from the root of the checkout. The outputs on this page are complete and unchanged.

### Presets

Eight made-up changes to a bi-amped system with a ported subwoofer show what the gate does:

```sh
python3 -m garage_audio.dsp_migrator --list-presets
```

```text
room-eq-cut-update                   PASS  Room correction with other cuts
sub-delay-refinement                 PASS  Subwoofer delay from 1.0 to 3.25 ms
sample-rate-switch                   WARN  From 48 to 96 kHz without a resampler
crossover-slope-lr4-to-lr2           WARN  Subwoofer crossover from LR4 to LR2, which needs one side inverted
positive-eq-boost                    FAIL  A dip filled with +2 dB
limiter-removed                      FAIL  The limiter is gone from every output
tweeter-hpf-lowered                  FAIL  Tweeter high-pass from 2000 down to 500 Hz
negative-delay-and-subsonic-missing  FAIL  A delay of -2.5 ms, and a ported subwoofer without its subsonic high-pass
```

`--preset NAME` runs one and `--all` runs every one. `--all` exits with `1`, because some of them are meant to fail.

### Your own files

Copy the current configuration, edit the copy, and compare. This is a small bi-amped system with a ported subwoofer, `before.yml`:

```yaml
devices:
  samplerate: 48000
  chunksize: 1024
  capture: {type: Alsa, channels: 2, device: CAPTURE_PLACEHOLDER, format: S32_LE}
  playback: {type: Alsa, channels: 3, device: PLAYBACK_PLACEHOLDER, format: S32_LE}
filters:
  tweeter_highpass: {type: BiquadCombo, parameters: {type: LinkwitzRileyHighpass, freq: 2000, order: 4}}
  woofer_lowpass: {type: BiquadCombo, parameters: {type: LinkwitzRileyLowpass, freq: 2000, order: 4}}
  sub_subsonic: {type: BiquadCombo, parameters: {type: ButterworthHighpass, freq: 25, order: 4}}
  sub_room_mode: {type: Biquad, parameters: {type: Peaking, freq: 41, q: 5.0, gain: -3.0}}
  sub_delay: {type: Delay, parameters: {delay: 1.0, unit: ms}}
  output_limiter: {type: Limiter, parameters: {clip_limit: -1.0, soft_clip: false}}
mixers:
  route:
    channels: {in: 2, out: 3}
    labels: [tweeter, woofer, sub]
    mapping:
      - {dest: 0, sources: [{channel: 0, gain: -6.02}, {channel: 1, gain: -6.02}]}
      - {dest: 1, sources: [{channel: 0, gain: -6.02}, {channel: 1, gain: -6.02}]}
      - {dest: 2, sources: [{channel: 0, gain: -6.02}, {channel: 1, gain: -6.02}]}
pipeline:
  - {type: Mixer, name: route}
  - {type: Filter, channels: [0], names: [tweeter_highpass, output_limiter]}
  - {type: Filter, channels: [1], names: [woofer_lowpass, output_limiter]}
  - {type: Filter, channels: [2], names: [sub_subsonic, sub_room_mode, sub_delay, output_limiter]}
```

Two edits, a deeper cut and a longer delay, make `after.yml`:

```sh
sed -e 's/gain: -3.0/gain: -5.0/' -e 's/delay: 1.0/delay: 3.5/' before.yml > after.yml
python3 -m garage_audio.dsp_migrator --before before.yml --after after.yml \
  --biamp --port-tune-hz 28 --play-cap-min 240 --systemd-restart no; echo "exit $?"
```

```text
PASS: 0 violation(s), 0 warning(s); the cutover is allowed
  before  d07c2d7225e326848ce52168a25332d1826dc26ee4cfe9240acf223519feb8cb
  after   12f75c81dfbe53422ca457c1262c75f6740124d546faaaea14b48730bb2aaf6d
Changes:
  - filter 'sub_delay': 'delay' 1.0 -> 3.5
  - filter 'sub_room_mode': 'gain' -3.0 -> -5.0
Findings:
  none
Cutover:
  1. snapshot_current_sha256: Verify that the live configuration has before_sha256, and write a backup of it.
  2. mute_outputs: Mute outputs 0, 1, 2 before anything is reloaded, so that nothing thumps.
  3. write_candidate_atomic: Write the candidate to a temporary file, fsync it, rename it over the live one and verify after_sha256.
  4. camilladsp_check: Validate the candidate with camilladsp --check.
  5. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  6. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Rollback:
  1. mute_outputs: Mute outputs 0, 1, 2 before anything is reloaded, so that nothing thumps.
  2. restore_snapshot_atomic: Replace the candidate (after_sha256) by the backup through a temporary file, fsync and rename, and verify before_sha256.
  3. camilladsp_check: Validate the restored configuration with camilladsp --check.
  4. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  5. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Read-only: nothing was applied, and the live sound was not changed.
exit 0
```

JSON files work in the same way, and one of the two may be YAML and the other JSON.

**Always say what is connected.** The four options describe your system, and a rule without its value is weaker or is not checked at all:

| Option | Say it if | Without it |
|---|---|---|
| `--biamp` | Tweeters have amplifiers of their own | A tweeter is known only by labels and filter names |
| `--port-tune-hz HZ` | The subwoofer is ported | A missing subsonic high-pass is at most a `WARN`, and the minimum is 18 Hz |
| `--play-cap-min MIN` | There is a play cap | The play cap is not checked |
| `--systemd-restart VALUE` | A systemd unit plays; give the value of its `Restart=` | The unit is not checked |

`--metadata PATH` (a YAML or JSON file) and `--metadata-json JSON` take the same as `biamp`, `port_tune_hz`, `play_cap_min` and
`systemd_restart`, and some more:

- `tweeter_channels` and `sub_channels` list the outputs, counted from 0. That is safer than `--biamp`, which alone is content with a
  sufficient high-pass on any output.
- `require_limiter: true` asks for a limiter on every routed output, even if the old configuration had none.
- `ported_sub: true` is for a ported subwoofer whose tuning you do not know. `title` and `notes` are texts for the report.

The options replace `--metadata-json`, and that replaces `--metadata`. An unknown key is an error, so a typing mistake cannot switch off a check.

### Output formats

Without an option you get text for the terminal. `--json` prints the [whole report](#json) for programs and agents, and `--emit-markdown` prints
Markdown for a pull request or a log:

```sh
python3 -m garage_audio.dsp_migrator --before before.yml --after after.yml --biamp --port-tune-hz 28 --emit-markdown > migration.md
```

## Examples

### Room EQ with deeper cuts: PASS

```sh
python3 -m garage_audio.dsp_migrator --preset room-eq-cut-update; echo "exit $?"
```

```text
Preset room-eq-cut-update
PASS: 0 violation(s), 0 warning(s); the cutover is allowed
  before  a8014e0b37b2daf7d4f7a693cb7afa180ee8b0c96a1cec526cd809c28e964e62
  after   e0a94daa266af55564a0d7608c3f2c094503c39e1bf346549af2a0c44e8aed42
Changes:
  - filter 'sub_peq_1': 'gain' -4.0 -> -6.0, 'q' 5.0 -> 4.0
  - filter 'woofer_peq_1': 'freq' 125 -> 118, 'gain' -3.0 -> -4.5
Findings:
  none
Cutover:
  1. snapshot_current_sha256: Verify that the live configuration has before_sha256, and write a backup of it.
  2. mute_outputs: Mute outputs 0, 1, 2, 3, 4 before anything is reloaded, so that nothing thumps.
  3. write_candidate_atomic: Write the candidate to a temporary file, fsync it, rename it over the live one and verify after_sha256.
  4. camilladsp_check: Validate the candidate with camilladsp --check.
  5. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  6. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Rollback:
  1. mute_outputs: Mute outputs 0, 1, 2, 3, 4 before anything is reloaded, so that nothing thumps.
  2. restore_snapshot_atomic: Replace the candidate (after_sha256) by the backup through a temporary file, fsync and rename, and verify before_sha256.
  3. camilladsp_check: Validate the restored configuration with camilladsp --check.
  4. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  5. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Read-only: nothing was applied, and the live sound was not changed.
exit 0
```

### Crossover from LR4 to LR2: WARN

At its corner an LR4 crossover is in phase, but the two sides of an LR2 are 180° apart. If neither side is inverted, there is a hole
at the crossover. The migrator cannot hear that, so it asks you to check:

```sh
python3 -m garage_audio.dsp_migrator --preset crossover-slope-lr4-to-lr2; echo "exit $?"
```

```text
Preset crossover-slope-lr4-to-lr2
WARN: 0 violation(s), 2 warning(s); the cutover is allowed after a review
  before  a8014e0b37b2daf7d4f7a693cb7afa180ee8b0c96a1cec526cd809c28e964e62
  after   ba814c06abc783976079dbf20e31dab749854f72afcdda97ce7d8727c773bfaa
Changes:
  - filter 'sub_lowpass': 'order' 4 -> 2
  - filter 'woofer_highpass': 'order' 4 -> 2
Findings:
  [WARN] CROSSOVER_SLOPE_CHANGE: filter 'sub_lowpass' goes from LR4 to LR2; check polarity and phase at the crossover
  [WARN] CROSSOVER_SLOPE_CHANGE: filter 'woofer_highpass' goes from LR4 to LR2; check polarity and phase at the crossover
Cutover:
  1. snapshot_current_sha256: Verify that the live configuration has before_sha256, and write a backup of it.
  2. mute_outputs: Mute outputs 0, 1, 2, 3, 4 before anything is reloaded, so that nothing thumps.
  3. write_candidate_atomic: Write the candidate to a temporary file, fsync it, rename it over the live one and verify after_sha256.
  4. camilladsp_check: Validate the candidate with camilladsp --check.
  5. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  6. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Rollback:
  1. mute_outputs: Mute outputs 0, 1, 2, 3, 4 before anything is reloaded, so that nothing thumps.
  2. restore_snapshot_atomic: Replace the candidate (after_sha256) by the backup through a temporary file, fsync and rename, and verify before_sha256.
  3. camilladsp_check: Validate the restored configuration with camilladsp --check.
  4. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  5. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Read-only: nothing was applied, and the live sound was not changed.
exit 0
```

### Tweeter high-pass lowered: FAIL

```sh
python3 -m garage_audio.dsp_migrator --preset tweeter-hpf-lowered; echo "exit $?"
```

```text
Preset tweeter-hpf-lowered
FAIL: 1 violation(s), 0 warning(s); the cutover is blocked
  before  a8014e0b37b2daf7d4f7a693cb7afa180ee8b0c96a1cec526cd809c28e964e62
  after   0c7747d23958bbe72f5bb6e72296346a2f340008f184172e755696b41a5c108f
Changes:
  - filter 'tweeter_highpass': 'freq' 2000 -> 500
Findings:
  [FAIL] TWEETER_HPF_TOO_LOW: tweeter high-pass 'tweeter_highpass' is at 500 Hz; at least 800 Hz is required
Cutover (BLOCKED, do not carry out):
  1. snapshot_current_sha256: Verify that the live configuration has before_sha256, and write a backup of it.
  2. mute_outputs: Mute outputs 0, 1, 2, 3, 4 before anything is reloaded, so that nothing thumps.
  3. write_candidate_atomic: Write the candidate to a temporary file, fsync it, rename it over the live one and verify after_sha256.
  4. camilladsp_check: Validate the candidate with camilladsp --check.
  5. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  6. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Rollback:
  1. mute_outputs: Mute outputs 0, 1, 2, 3, 4 before anything is reloaded, so that nothing thumps.
  2. restore_snapshot_atomic: Replace the candidate (after_sha256) by the backup through a temporary file, fsync and rename, and verify before_sha256.
  3. camilladsp_check: Validate the restored configuration with camilladsp --check.
  4. reload_and_zero_check: Reload CamillaDSP while muted. Verify silence at the outputs and an active limiter.
  5. unmute_ramp: Unmute with a slow ramp up to the headroom of the configuration, never above 0 dB.
Read-only: nothing was applied, and the live sound was not changed.
exit 1
```

A blocked report still has the steps, so that you can see what was planned. They are marked, and in JSON `cutover_plan.allowed` is `false`.

### JSON

The whole report is long. This prints what a gate needs, with only the names of the steps:

```sh
python3 -m garage_audio.dsp_migrator --preset tweeter-hpf-lowered --json | python3 -c '
import json, sys
report = json.load(sys.stdin)
plan = report["cutover_plan"]
for key in ("steps", "rollback"):
    plan[key] = [step["action"] for step in plan[key]]
keys = ("verdict", "blocked", "before_sha256", "after_sha256", "findings", "cutover_plan", "applied", "live_sound_changed")
print(json.dumps({key: report[key] for key in keys}, indent=2))'
```

```json
{
  "verdict": "FAIL",
  "blocked": true,
  "before_sha256": "a8014e0b37b2daf7d4f7a693cb7afa180ee8b0c96a1cec526cd809c28e964e62",
  "after_sha256": "0c7747d23958bbe72f5bb6e72296346a2f340008f184172e755696b41a5c108f",
  "findings": [
    {
      "severity": "FAIL",
      "code": "TWEETER_HPF_TOO_LOW",
      "message": "tweeter high-pass 'tweeter_highpass' is at 500 Hz; at least 800 Hz is required"
    }
  ],
  "cutover_plan": {
    "allowed": false,
    "blocked": true,
    "verdict": "FAIL",
    "hash": "sha256 of the canonical JSON",
    "before_sha256": "a8014e0b37b2daf7d4f7a693cb7afa180ee8b0c96a1cec526cd809c28e964e62",
    "after_sha256": "0c7747d23958bbe72f5bb6e72296346a2f340008f184172e755696b41a5c108f",
    "steps": [
      "snapshot_current_sha256",
      "mute_outputs",
      "write_candidate_atomic",
      "camilladsp_check",
      "reload_and_zero_check",
      "unmute_ramp"
    ],
    "rollback": [
      "mute_outputs",
      "restore_snapshot_atomic",
      "camilladsp_check",
      "reload_and_zero_check",
      "unmute_ramp"
    ]
  },
  "applied": false,
  "live_sound_changed": false
}
```

The report also has `preset` (only with a preset), `schema_version`, `kind`, `diff`, `metadata`, `summary` and `safety_note`. With `--all` it is a list of reports.

## The gate

Only the new configuration is judged by the `FAIL` limits, so you can always repair an unsafe old one.

A protection counts only if it is in the pipeline, is not bypassed and still works at the output. A mixer that adds up several channels
undoes a limiter in front of it.

### FAIL: the cutover is blocked

| Code | Rule |
|---|---|
| `POSITIVE_GAIN_VIOLATION` | Cut-only: no gain above 0 dB in a filter, a mixer source or the makeup gain of a compressor. Exactly 0 dB is allowed, and linear gains are converted. |
| `LIMITER_THRESHOLD_OUT_OF_BOUNDS` | The `clip_limit` of every limiter is from -12.0 to -0.1 dBFS. |
| `LIMITER_REMOVED` | An output lost its limiter because it was removed, bypassed or undone by a mixer, or a new output has none although the old configuration used limiters. With `require_limiter`: any routed output without one. |
| `TWEETER_HPF_TOO_LOW`, `TWEETER_HPF_MISSING` | Every tweeter output has an active high-pass of at least 800 Hz. That is a floor for the gate and not a recommendation; the data sheet of the tweeter decides. |
| `SUBSONIC_HPF_TOO_LOW`, `SUBSONIC_HPF_MISSING` | A ported subwoofer has an active high-pass of at least max(18 Hz, 0.75 × port tuning). At 28 Hz that is 21 Hz. A subsonic high-pass below 18 Hz fails on any subwoofer. |
| `DELAY_OUT_OF_BOUNDS` | Every delay filter is from 0 to 20 ms. Samples, microseconds and millimetres are converted. |
| `PLAY_CAP_EXCEEDED` | The stated play cap is at most 240 minutes. |
| `SYSTEMD_RESTART_UNSAFE` | The stated `Restart=` is `no`, so that nothing starts to play again by itself. |

### WARN: allowed after a review

| Code | Rule |
|---|---|
| `SAMPLERATE_CHANGE_NO_RESAMPLER` | Another sample rate, and the new configuration has no resampler. |
| `LARGE_GAIN_JUMP` | A filter or a mixer source changes the level by more than 6 dB in one step, up or down. A filter that is added, removed or bypassed counts with its whole gain. |
| `CHANNEL_COUNT_CHANGED` | Another number of capture or playback channels. Check the routing again. |
| `CROSSOVER_SLOPE_CHANGE` | Another slope or order, such as LR4 to LR2. Check polarity and phase. |
| `SUBSONIC_HPF_REMOVED` | A subsonic high-pass is gone, but no ported subwoofer was stated. If yours is ported, say so with `--port-tune-hz`, and this becomes a `FAIL`. |

`GAIN_NOT_JUDGED` is an `INFO`. It does not change the verdict and is explained under [limits](#limits).

### Exit status

| Status | Meaning |
|---|---|
| `0` | `PASS` or `WARN` |
| `1` | `FAIL`: the cutover is blocked. With `--all`: at least one preset failed. |
| `2` | Wrong arguments or invalid input, such as a missing file, broken YAML, or JSON that is nested deeper than 32 levels. There is one line on stderr that starts with `error:`, and nothing on stdout. |

If the reader of the output stops early, as `head` does, there is no traceback and the status is still that of the verdict. In a pipe your
shell reports the status of the last command, so use `set -o pipefail` or write to a file first.

## Cutover and rollback

`cutover_plan` lists the steps for whoever applies the change, an apply worker or you. The migrator carries out none of them. The order
is what prevents a thump: outputs are muted before anything is replaced, and opened again only after a check.

| Step | Action | Why | If it fails |
|---|---|---|---|
| 1 | `snapshot_current_sha256` | The live configuration must be the `before` that was judged; back it up. | `abort`: nothing was changed yet |
| 2 | `mute_outputs` | A reload can click. | `rollback` |
| 3 | `write_candidate_atomic` | Temporary file, fsync, rename: a power cut leaves the old file or the new one, never half of one. | `rollback` |
| 4 | `camilladsp_check` | CamillaDSP itself has to accept the file. | `rollback` |
| 5 | `reload_and_zero_check` | Reload while muted. The outputs must be silent and the limiter active. | `rollback` |
| 6 | `unmute_ramp` | A slow ramp, never above 0 dB. | `rollback` |

The rollback has five steps, and it keeps the outputs muted until the old configuration is proven to be back:

| Step | Action | If it fails |
|---|---|---|
| 1 | `mute_outputs` | `power_off_amplifiers` |
| 2 | `restore_snapshot_atomic`: replace `after_sha256` by the backup and verify `before_sha256` | `stay_muted` |
| 3 | `camilladsp_check` | `stay_muted` |
| 4 | `reload_and_zero_check` | `stay_muted` |
| 5 | `unmute_ramp` | `stay_muted` |

In JSON every step has `step`, `action`, `description` and `on_failure`, and where it applies `expected_sha256` or `outputs`.

**The hash is not that of `sha256sum`.** It is the SHA-256 of the canonical JSON of the configuration. So comments, key order and YAML or JSON make no
difference, while every value does, even `1` against `1.0`. Calculate it for a file like this:

```sh
python3 -c 'from garage_audio import dsp_migrator as dm; print(dm.config_sha256(dm.load_dsp_config_file("before.yml")))'
```

```text
d07c2d7225e326848ce52168a25332d1826dc26ee4cfe9240acf223519feb8cb
```

If step 1 finds another hash, somebody changed the live file since. Stop, and compare again with the current one.

## From Python

`load_dsp_config` takes a dict, a `Path`, or the YAML or JSON text itself. Everything invalid raises `DspMigratorError`, a `ValueError`. This uses the two files from
[above](#your-own-files):

```python
from pathlib import Path
from garage_audio.dsp_migrator import (
    assert_cut_only, build_cutover_plan, diff_dsp_configs, evaluate_migration, load_dsp_config)

before = load_dsp_config(Path('before.yml'))
after = load_dsp_config(Path('after.yml'))

for item in diff_dsp_configs(before, after)['filters']['modified']:
    print(item['name'], item['gain_delta_db'], item['delay_delta_ms'])

assert_cut_only(after)                      # raises DspMigratorError if anything is above 0 dB

report = evaluate_migration(before, after, {
    'tweeter_channels': [0], 'sub_channels': [2], 'port_tune_hz': 28.0, 'require_limiter': True})
print(report.verdict, report.blocked, report.codes())

plan = build_cutover_plan(before, after, verdict=report.verdict,
                          before_sha256=report.before_sha256, after_sha256=report.after_sha256)
print(plan == report.cutover_plan, [step['action'] for step in plan['steps']])
```

```text
sub_delay None 2.5
sub_room_mode -2.0 None
PASS False []
True ['snapshot_current_sha256', 'mute_outputs', 'write_candidate_atomic', 'camilladsp_check', 'reload_and_zero_check', 'unmute_ramp']
```

`evaluate_migration` already includes the plan. `build_cutover_plan` alone does not judge anything: it trusts the verdict it is given, but refuses hashes
that do not belong to the configurations. `report.to_dict()` is the same as `--json`, apart from `preset`.

## Limits

**A `PASS` means that no rule was broken. It does not mean that the change sounds good, or that it is safe at any volume.**

- **It believes what you say.** The configuration does not state what is connected. Speaker roles come from the metadata, the labels of the last
  mixer and the names of filters. A tweeter on an output called `out_3` without any of these is not protected by the gate.
- **It does not calculate a frequency response.** It judges each gain on its own. Two mixer sources of 0 dB each are not blocked, but add up to as much as +6 dB, and overlapping filters can
  add up too. Several delays on one output are not added up either. The [DSP linter](dsp-linter.md) sweeps the response of the whole chain.
- **Some filters cannot be judged.** `Conv` (FIR) and the `Free` biquad have arbitrary coefficients that are not swept. The same goes for `DiffEq`,
  `GeneralNotch`, `Volume`, a biquad high-pass or low-pass with a Q above that of a Butterworth, and types that are not known here. If they are new or changed, the report
  has the `INFO` `GAIN_NOT_JUDGED`, and the verdict can still be `PASS`. Measure them, or use the linter.
- **Files that a configuration names are not read.** If only the coefficients in the file of a `Conv` filter change, the hash stays the same, and the
  migrator finds no difference.
- **It reads a subset of YAML.** Anchors, aliases, tags, merge keys, block texts (`|` and `>`), keys that are there twice, tabs in the indentation
  and more than one document are refused with status `2`, and never guessed. A file has at most 512 KiB and 32 levels.
- **It does not replace CamillaDSP.** It does not call `camilladsp`, so a file that passes can still be refused there. That is why the plan has `camilladsp_check`.
- **It is offline.** It opens no ALSA device or DAC and does not know what is playing. The plan is a description for an apply worker or a person,
  and only as good as the way it is carried out.
- **It does not know your amplifiers.** Muting in CamillaDSP does not prevent the thump of an amplifier that is switched on or off.
