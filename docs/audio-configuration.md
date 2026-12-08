# Configuration milestone (private alpha)

Setup contains an Audio configuration panel. `audio.config.get`, `.propose`,
`.validate`, `.apply`, `.rollback`, `.confirm` and `.revert` use the same strict app/MCP schemas. Named
SDK tools expose these operations without raw DSP, paths or arbitrary argument JSON.

Proposals carry exact content identity, base revision, compiler/binding/capability
revisions and a before/after diff. Validate the exact proposal before accepting it.
Rollback requires a **fresh proposal** of the previous accepted configuration and
the same validation and authorization rules. Stale proposals cannot apply.

A server-owned, declared virtual FILE binding applies without approval. Hardware apply
is off by default and is gated in the worker itself (see
[Hardware apply](#hardware-apply)): no trusted-LAN session, browser button, chat “yes”
or agent assertion counts as approval, and nothing here verifies cabling or powered-sub
compatibility. The hardware layout still follows the root-owned device policy (see
[Powered sub on OUT5](#powered-sub-on-out5)).

## Hardware apply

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

Compiler `layout-cut-peq-v3` retains the existing configuration fields and adds an
optional `correction` object with exactly `left`, `right`, `sub` arrays. Each has
at most six `{freq,q,gain}` filters: 20–1000 Hz (sub: 20–300), Q 0.5–10,
gain −12–0 dB. These limits come from one table, `audio_config.EQ_LIMITS`; the
gain maximum is exactly 0, so no boost can be expressed. Extra fields, nonfinite
numbers and sub filters without a routed sub are rejected. Omission means no
correction, preserving old clients and state. These are electrical declarations,
not measurement provenance.

Three more optional keys are valid only when a sub is routed; saved state without
them still loads:

| Key | Fields | Bounds |
|---|---|---|
| `crossover` | `mains_highpass_hz`, `sub_lowpass_hz` | 40–160 Hz and 40–200 Hz. Absent: both equal `crossover_hz`. LR4 each side |
| `sub_alignment` | `trim_db`, `delay_ms`, `invert` | −24–0 dB, 0–20 ms, boolean |
| `mains_delay_ms` | number | 0–20 ms |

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
Hardware apply and rollback need the root policy switch and a root-held approval record
([Hardware apply](#hardware-apply)); nothing here opens a device. All sound still requires fresh receiver admission and
existing network/device/watchdog safeguards. No acoustic verification is implied.

Acceptance is **for next Play**, not a playback command. Desired/accepted state,
validation, process-launched loaded state, and physical verification are distinct.
The worker does not claim DSP readback from process launch. FILE measurements are
synthetic electrical software proof, not room improvement or hardware proof.
Stop bypasses app persistence and long worker command locks. Staging/fsync cannot
delay Stop's state transition; its generation prevents a later interrupted commit.

Inference stays unconditionally OFF before credential lookup/provider creation.
Named tools are implemented; an actual model-agent journey still requires separate
provider/budget authorization; the app now enters the guarded runner outside its
global persistence lock, and the unconditional gate prevents all provider work. No canned reply is
presented as a model result. This remains a private alpha, not a portability,
license-completeness or novel-acoustic-algorithm claim.

## Powered sub on OUT5

The root-owned policy mounted at `/device-policy.json` (host
`/etc/garage-audio/docker-device.json`) admits exactly two layouts
(`audio_device.load_policy`):

| `outputs` | Hardware graph |
|---|---|
| `[3, 4]` | Stereo, full range on OUT3/4. |
| `[3, 4, 5]` | `powered-sub-2.1`: OUT3/4 LR4 high-pass at 80 Hz; OUT5 gets L+R at −6.02 dB each, LR4 low-pass at 80 Hz. |

Headroom stays −6 dB in both. Until an approved apply, the worker's hardware
configuration starts from the policy (`audio_config.default_configuration`), not from
a proposal. A saved hardware configuration whose route differs from the
policy fails closed at start. Status `outputs` reports the loaded route.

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
2.1 layout then no longer matches the policy and fails closed at start: go back to stereo
with an approved proposal first, or have the owner remove the saved state. Set the sub's level and phase by
measurement.

