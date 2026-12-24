# Configuration milestone (private alpha)

Setup contains an Audio configuration panel. `audio.config.get`, `.propose`,
`.validate`, `.apply`, `.rollback`, `.confirm` and `.revert` use the same strict app/MCP schemas. Named
SDK tools expose these operations without raw DSP, paths or arbitrary argument JSON.

Proposals carry exact content identity, base revision, compiler/binding/capability
revisions and a before/after diff. Validate the exact proposal before accepting it.
Rollback requires a **fresh proposal** of the previous accepted configuration and
the same validation and authorization rules. Stale proposals cannot apply.

A server-owned, declared virtual FILE binding applies without approval. The `.apply`
operation is off by default on hardware and is gated in the worker itself (see
[Hardware apply](#hardware-apply)): no trusted-LAN session, browser button, chat “yes”
or agent assertion counts as approval, and nothing here verifies cabling or powered-sub
compatibility. The hardware layout still follows the root-owned device policy (see
[Powered sub on OUT5](#powered-sub-on-out5)).

## Hardware apply

> **Two ways to apply.** This section describes `.apply`, which needs an approval record. The
> [agent tools](agent-tools.md) and the dashboard's Sound card use `audio.config.apply_direct`, which
> needs neither a record nor a confirmation. It is allowed when there is no tuning policy file and
> refused when the file says `hardware_apply: false` or is unusable. All other checks are the same.

In hardware mode the worker checks, in this order, on every `.apply` (and `.rollback`):

1. The root-owned tuning policy (`/etc/garage-audio/tuning/tuning.json`, mounted
   read-only) has `hardware_apply: true`. Absent, `false` or unusable file: refused.
2. The proposal is validated, its base revision is current and no trial is pending.
3. The proposed outputs equal the device policy's `outputs`.
4. A root-written approval record for exactly this proposal id exists in
   `/var/lib/garage-audio/approvals` (written by `scripts/approve-audio-change apply
   <proposal_id>` run as root from a root-owned copy). Arguments sent by a client are
   never approval.
5. The record is consumed (one use, recorded durably), then the configuration is
   committed. Playback halts; the new graph loads on the next Play.

The committed configuration is a **trial**. Unless `audio.config.confirm {proposal_id}`
arrives within the policy's `confirm_seconds` (default 900), the worker halts playback
and returns to the previous configuration (reason `configuration_trial_expired`). The
deadline is stored with the accepted state, so a worker restart does not extend it.
`audio.config.revert {proposal_id}` returns to the configuration before the last apply
at any time and needs no approval; a reverted configuration cannot be brought back
without a new approval. `.validate` is allowed in hardware mode: it compiles to a file
graph with the policy's protection and loads nothing.

`audio.config.get` reports `hardware_apply_available`, `tuning_policy_status`
(`absent`, `present`, `invalid`), `approval_requirement: root-held-record`, the pending
`trial` (proposal id and seconds remaining) and `pending` (at most four validated
proposals with their diffs). Each hardware apply, confirm, revert and expiry appends one
line to `tuning-audit.jsonl` in the worker's evidence volume.

## Worker-run measurement signal

The device worker is the only process that opens the DAC, so it also plays the measurement
signal. A client sends a short *program* of numbers (never samples, paths or DSP fragments);
the worker renders it and feeds it into a three-input copy of the production graph (logical
left, right, sub) ahead of the same crossover, protection and limiter that music uses.

| Operation | Arguments | Result |
|---|---|---|
| `audio.measure.start` | `program`, `bypass_correction` | `run_id`, `seconds`, `config_revision`, `correction` (`active`, `bypassed` or `none`), `program_sha256`. Returns once the signal is launched |
| `audio.measure.status` | none | `state` (`idle`, `running`, `complete`, `aborted`, `failed`), `run_id`, `reason`, `clipped` |
| `audio.measure.abort` | none | the status after stopping. `audio.stop` also stops a measurement |

A program is a list of 1 to 4 segments, in time order, not overlapping, at most 45 s in total:

```json
[{"kind": "sweep", "start_s": 0, "f1": 20, "f2": 20000, "seconds": 5,
  "level_dbfs": -20, "channels": [0, 1]}]
```

`kind` is `sweep` or `tone` (`f2` is `null` for a tone), frequencies are 10 to 22000 Hz, and a
segment that includes channel 2 (the sub) stays at or below 300 Hz. `bypass_correction: true`
removes only the correction filters; everything else in the chain stays.

In hardware mode the worker checks on every start, in this order:

1. the root-owned tuning policy has `"measurement": true`;
2. a root-written `measure` approval record is valid
   (`sudo <release>/scripts/approve-audio-change measure`); one record allows up to 200 runs
   until it expires;
3. every level is at or below the lowest of the worker's hard cap (-12 dBFS), the policy's
   `measurement_max_dbfs` and the record's cap;
4. nothing is playing, paused or starting. The worker never interrupts music to measure;
5. at least 2 s have passed since the last run.

FILE mode needs no policy or approval (it makes no sound) and uses the -12 dBFS cap.

While a run is active the worker state is `measuring`. A fresh Play from the receiver stops
the measurement first and then starts music as usual. A run also ends at its own deadline
(its length plus 3 s), on Stop, on a device or network guard, or when the configuration
changes. The 4-hour playback cap is separate and unchanged. Each run writes a start and an
end line to `tuning-audit.jsonl` in the worker's evidence volume.

## Runtime correction contract

Compiler `layout-cut-peq-v4` retains the existing configuration fields and adds an
optional `correction` object with exactly `left`, `right`, `sub` arrays. Each has
at most six `{freq,q,gain}` filters, each with an optional `type`:

| `type` | `freq` | `q` | `gain` | Per speaker |
|---|---|---|---|---|
| absent or `Peaking` | 20–1000 Hz (sub: 20–300) | 0.5–10 | −12–0 dB | up to six |
| `Lowshelf` | 20–500 Hz (sub: 20–300) | 0.4–0.7071 | −12–0 dB | at most one |
| `Highshelf` | 1000–16000 Hz (not on a sub) | 0.4–0.7071 | −12–0 dB | at most one |

```json
{"type": "Highshelf", "freq": 4000, "q": 0.7, "gain": -3}
```

Shelves count towards the six filters. The peaking limits come from
`audio_config.EQ_LIMITS` and the shelf limits from `audio_config.SHELF_LIMITS`. The gain
maximum is exactly 0 in both, so no boost can be expressed. A second-order shelf with a
higher Q overshoots: a cut would rise above 0 dB next to its corner. At Q 0.7071 or below
it is monotonic, so a shelf never raises the level at any frequency.

An absent `type` means `Peaking` and is not added to the configuration. Configurations
without `type` compile to the same graph as under `layout-cut-peq-v3`. Extra fields, other
types, nonfinite numbers and sub filters without a routed sub are rejected. Omission of
`correction` means no correction, preserving old clients and state. These are electrical
declarations, not measurement provenance.

The agent tools `dsp_eq_set` and `dsp_filters_apply` still accept peaking filters only.
Shelves can be set only through `audio.config.propose` for now.

**Rebuild the dashboard and worker images together** when the compiler revision changes.
With a v4 dashboard and a v3 worker (or the reverse):

- The attended microphone job refuses to start, before it opens a device. Its internal reason is
  `correction compiler superseded`; the job reports only `hardware_prerequisites_required`.
- The v3 side refuses any configuration that has a `type` field.

Correction bindings stored under v3, and before/after verification pairs that span the upgrade,
are refused safely: run a fresh measurement and verification after upgrading.

A v3 worker also sets aside a saved state that has a `type` field, in the accepted **or the
previous** configuration, as invalid, and starts from the policy default. Check the amplifier
level before the next Play after such a downgrade.

More optional keys; saved state without them still loads. All but `mains_alignment` are
valid only when a sub is routed:

| Key | Fields | Bounds |
|---|---|---|
| `crossover` | `mains_highpass_hz`, `sub_lowpass_hz` | 40–160 Hz and 40–200 Hz. Absent: both equal `crossover_hz`. LR4 each side |
| `sub_alignment` | `trim_db`, `delay_ms`, `invert` | −24–0 dB, 0–20 ms, boolean |
| `mains_delay_ms` | number | 0–20 ms |
| `mains_alignment` | `left` and `right`, each `trim_db`, `delay_ms` | −24–0 dB, 0–20 ms. Not together with `mains_delay_ms` |

`garage_audio/dsp_model.py` converts saved profiles (`profile.to_worker_spec`) and room proposals
into these configurations. It returns the configuration and a diff, or the list of values the
worker cannot express. It changes nothing by itself. Differences from the profile's own graph:

- A muted sub becomes a stereo layout, which plays the mains **full range** (the profile's graph
  high-passes them at `crossover_hz`). It is refused if the base configuration routes a sub.
- A muted or inverted main is refused, as is anything outside the limits above.
- Headroom, outputs and layout come from the base configuration.

The layout names `2.0` and `2.1` are accepted as synonyms of `stereo` and `powered-sub-2.1`.

### Role-based topologies

Instead of `left`/`right`/`sub`, a configuration may name an output for every speaker role.
Required keys: `layout`, `outputs`, `headroom_db`. `schema` is optional and must be `2`.

| `layout` | Roles, in routing order (aliases) | Feed |
|---|---|---|
| `2.0`, `stereo` | `main_left`, `main_right` (`left`, `right`) | full range |
| `2.1`, `powered-sub-2.1` | mains, `sub_1` (`sub`) | sub: L+R at −6.02 dB each |
| `2.2` | mains, `sub_1`, `sub_2` (`sub_left`, `sub_right`) | `sub_feed`: `mono` (default, as 2.1) or `stereo` (`sub_1` left, `sub_2` right) |
| `bi-amp` | `high_left`, `high_right`, `low_left`, `low_right` | active two-way |

```json
{"schema": 2, "layout": "bi-amp", "headroom_db": -9,
 "outputs": {"high_left": 3, "high_right": 4, "low_left": 5, "low_right": 6},
 "crossover": {"tweeter_highpass_hz": 2500, "woofer_lowpass_hz": 2500, "type": "LR4"},
 "alignment": {"high_left": {"trim_db": -3, "delay_ms": 0.2}}}
```

- `alignment` and `correction` are objects keyed by role; roles may be left out. Limits are the
  ones above, shelves included. Only subs may set `invert`.
- With a sub, `crossover_hz` (default 80) and `crossover` work as in the older form.
- `bi-amp` requires `crossover.tweeter_highpass_hz`, 800–8000 Hz. `woofer_lowpass_hz`
  (400–8000 Hz) defaults to it. `type` is `LR4` (default), `BW2` or `BW4`. A `BW2` pair wired
  in phase has a null at the crossover frequency; prefer `LR4`.
- The tuning policy may add `protection.tweeter_highpass_hz` (800–8000) to raise the tweeter
  floor. A configuration below the floor does not compile, so it is neither validated nor played.
  The policy's mains high-pass applies to the `low_*` outputs.
- In hardware mode, `2.2` and `bi-amp` need a version 2 device policy with four `outputs` and a
  matching `layout` ([hardware profiles](hardware-profiles.md)). A proposal with another layout is
  refused with `layout_differs_from_policy`.
- With a `2.2` policy, the default before the first apply is playable: −6 dB headroom, 80 Hz
  crossover, both subs fed L+R. With a `bi-amp` policy **Play is refused**
  (`speaker_layout_unconfigured`) until a configuration with an explicit
  `crossover.tweeter_highpass_hz` is applied; no tweeter corner is guessed.
  `audio.config.get` reports `policy_layout` and `configuration_required`.
- With a `bi-amp` policy, `hardware_graph` also checks the finished graph: the first filter step
  on both tweeter outputs must be a high-pass at 800 Hz or above, else
  `tweeter protection missing`.
- [Measured room correction](ops-mcp-room-correction.md#which-speakers-a-correction-reaches) works in
  every layout. A channel's filters go to every speaker it drives and change only `correction`.
- Four-output playback has been tested with fakes only, not on real hardware.

Every compiled graph applies, per output channel and in this order: headroom and
the route mixer, the crossover, the protective high-pass filters, alignment
(trim/delay), the cut-only correction filters, then the protection limiter
`protect_limiter` as the last stage on every routed output. The protection values
(limiter level −12…−0.1 dBFS, soft clip, optional mains high-pass, sub subsonic
high-pass) come from the root-owned tuning policy in hardware mode and from the
defaults (−1 dBFS, no mains high-pass, 20 Hz sub high-pass) in FILE mode or when
the policy file is absent. The limiter cannot be disabled. It is CamillaDSP's
`Limiter`, a memoryless clamp: it bounds the output level and distorts on overs;
it is not a look-ahead limiter. `hardware_graph` refuses any graph whose final
pipeline step is not that limiter on exactly the routed outputs
(`speaker protection missing`). A tuning policy file that exists but is unusable
refuses playback with reason `tuning_policy_invalid`.

Use existing `audio.config.propose {configuration}` → `.validate {proposal_id}` →
`.apply {proposal_id}`. The exact correction is included in proposal identity,
diff, persistent accepted state and next-start graph. Removing correction appears
in the diff too. `.rollback` requires a freshly validated proposal of the complete
previous state, including its correction. Readback adds
`correction_verification: electrical-declaration-only-not-acoustic-proof`.

Both FILE and hardware startup compile accepted routing/correction. Before device
admission, `hardware_graph` requires the compiled route to equal the device policy's
`outputs` exactly; any other route is rejected, not silently truncated. FILE state
cannot migrate to hardware because binding differs.
On hardware, `.apply` and `.rollback` need the root policy switch and a root-held approval record;
`audio.config.apply_direct` does not ([Hardware apply](#hardware-apply)). Nothing here opens a device. All sound still requires fresh receiver admission and
existing network/device/watchdog safeguards. No acoustic verification is implied.

Acceptance is **for next Play**, not a playback command. Desired/accepted state,
validation, process-launched loaded state, and physical verification are distinct.
The worker does not claim DSP readback from process launch. FILE measurements are
synthetic electrical software proof, not room improvement or hardware proof.
Stop bypasses app persistence and long worker command locks. Staging/fsync cannot
delay Stop's state transition; its generation prevents a later interrupted commit.

The [on-platform agent](agent-sdk.md) runs outside the application's persistence lock and is
off until a provider is configured. This remains a private alpha, not a portability,
license-completeness or novel-acoustic-algorithm claim.

## Powered sub on OUT5

The root-owned policy mounted at `/device-policy.json` (host
`/etc/garage-audio/docker-device.json`), in its UMC1820 form (version 1), admits exactly two layouts
(`audio_device.load_policy`):

| `outputs` | Hardware graph |
|---|---|
| `[3, 4]` | Stereo, full range on OUT3/4. |
| `[3, 4, 5]` | `powered-sub-2.1`: OUT3/4 LR4 high-pass at 80 Hz; OUT5 gets L+R at −6.02 dB each, LR4 low-pass at 80 Hz. |

Headroom stays −6 dB in both. Until a configuration is applied, the worker's hardware
configuration starts from the policy (`audio_config.default_configuration`), not from
a proposal. Status `outputs` reports the loaded route.

At worker start, a saved hardware configuration whose route or layout differs from the policy is renamed
to `accepted-configuration.json.superseded-<revision>`. An unreadable or invalid one, or one
with another binding, becomes `accepted-configuration.json.invalid-<unix time>`. The worker then
starts from the policy default, **including its −6 dB headroom and without the old correction and
trims**, so check the amplifier level before the next Play. `audio.config.get` reports
`reset_reason` (`configuration_reset_policy_outputs_changed` or `configuration_reset_invalid`)
until the next apply or worker restart; hardware mode also writes it to `tuning-audit.jsonl`.

The policy is an operator wiring statement, not acoustic verification. Wire OUT5
to the sub's line/LFE input with a balanced-to-unbalanced 1/4-inch-to-RCA lead, sub
gain at minimum and its own low-pass fully open. Then:

- Write the policy with `scripts/bootstrap-container-audio.py --apply --sub-output …`
  (without `--sub-output` it writes stereo), or edit `outputs` in place (root, 0444).
- If the running audio-device or dashboard image changes, update its image ID and
  the hashes of any changed frozen inputs in `/etc/garage-audio/audio-boot.json`;
  `audio_boot.load_config` refuses mismatches.
- Restart `garage-audio-network`. The next Play loads the 2.1 graph.

To roll back, write `outputs: [3, 4]` and restart. A saved accepted configuration with the
2.1 layout then no longer matches the policy; it is set aside at start and the stereo default
is used. Set the sub's level and phase by
measurement.

