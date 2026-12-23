# Ops MCP room-correction workflow

How an agent uses the [ops MCP server](ops-mcp.md) to turn measurements into bounded
CamillaDSP corrections for the left and right speakers and any subs, in every layout: 2.0, 2.1,
2.2 and bi-amp. Measurements come from either:

* **the server's own measurement engine** ([ops MCP measurement](ops-mcp-measurement.md)):
  the agent runs a guided session (mic
  placement, noise check, level check, log sweeps per channel, averaging across positions)
  and the averaged results land in the same history as imports. Steps 1–2 below are then
  replaced by `measure_session_*`; or
* **a person with REW**, exporting text files that the agent imports (steps 1–2).

With `allow_measure: false` the server never plays a test signal. It never moves the microphone:
a person does, after the agent explains where.

**Two paths.** On the Docker stack the server runs in **worker mode** (`worker.url` set):
the device worker is the only DSP writer, a correction is a worker configuration
proposal, and it applies directly. On a legacy native install the server writes
to CamillaDSP's websocket. Steps 1–6 are the same; step 7 differs. See
[two modes](ops-mcp.md#two-modes-worker-docker-stack-and-legacy) and
the optional [human approval](ops-mcp.md#human-approval). Start with `tuning_status`: it
reports the mode, what is allowed, the protection and any pending trial.

The dashboard's own [measurement workflow](measurement-workflow.md) and calibration
records are separate; see [the dashboard's own correction](#the-dashboards-own-correction). This workflow keeps its own history in the ops
server's `state_dir`. It reuses the repository's REW text parser
(`garage_audio/calibration.py`) so both accept the same export format.

## Before you start

* Reading and proposing need no write permission. Applying needs `allow_write`,
  which is on by default.
* **Worker mode:** if the owner has a root-owned tuning policy file, it must say
  `"hardware_apply": true` (`tuning_status` shows `dsp_write_allowed`). Channels are the worker's
  `left`, `right` and `sub`; `camilladsp.channels` is not used for the apply. Which
  speakers a channel drives depends on the layout; see the next section.
* **Legacy mode:** map pipeline channels in the config: `camilladsp.channels` =
  `{"left": 2, "right": 3, "sub": 4}` for a graph that routes interface outputs 3/4/5
  (your indexes may differ; an index the live `route` mixer does not feed is refused
  with `channel_not_routed`). Proposals for an unmapped channel can be previewed but not
  applied. The CamillaDSP websocket must be reachable from the ops server.
* Note the current state first: `tuning_status`, `dsp_get_filters` (worker mode: the
  accepted configuration) and, in legacy mode, `dsp_list_backups`.
* **Fit only on sweeps taken without the correction.** `measure_sweep` defaults to
  `bypass_correction=true`. In worker mode a measurement taken with the correction
  active, an imported REW measurement, or one taken before a crossover, routing or
  headroom change is refused as a fitting basis (`verification_only_measurement`).
  Applying `left` does not invalidate the `right` sweep from the same session.

## Which speakers a correction reaches

In worker mode a proposal for a channel goes to every speaker that channel drives:

| Layout | `left` / `right` | `sub` |
|---|---|---|
| `2.0` | the left / right main | no sub: refused |
| `2.1` | the left / right main | the sub |
| `2.2` | the left / right main | the same filters on both subs |
| `bi-amp` | the same filters on the tweeter and the woofer of that side | no sub: refused |

* The same filters on both ways of a bi-amped side act like one filter on the full-range signal,
  so measure the whole side, not one driver.
* A correction changes only the `correction` key. Crossover, tweeter high-pass, trims, delays,
  polarity and the limiter stay as they are. The filters are cuts between 20 and 1000 Hz (sub:
  20 to 300 Hz) and come after the tweeter high-pass, so they cannot weaken it.
* A role name (`sub_2`, `high_left`, …) as `channel` in `room_propose_peq` corrects one speaker.
* Filters for a channel without a speaker are refused, never dropped. On a system without a sub,
  measure only `left` and `right`.

## 1. Measure and export (person, in REW)

1. Measure each channel separately from the listening position, at a safe level.
   Use the same microphone position for every channel and for re-measurements.
2. Export each measurement with *File > Export > Export measurement as text*.
   The file has optional `*` header lines, then `frequency magnitude [phase]` rows.
3. If you want timing alignment from measurements, note each channel's impulse peak
   time (ms) from REW's impulse view, using the same timing reference for all
   channels. Otherwise measure each speaker's distance to the listening position.

## 2. Import

`room_import_measurement` with `channel` (`left` | `right` | `sub`) and `text` (the
whole export, up to 256 KiB). Optionally add `label`, `distance_m` and `notes`.

* Returns `measurement_id`, point count, frequency and level range, and a SHA-256 of
  the input.
* Microphone calibration is **not** applied by this import. Export the measurement
  with the calibration already applied in REW.
* `room_list_measurements` shows the history (newest first). Retention is bounded
  by `room_correction.history_retention`.

## 3. Compare to a target

`room_compare_to_target` with `measurement_id`, and optionally `freq_min_hz`,
`freq_max_hz`, `smoothing_octaves`, `tolerance_db` and `target`.

* The `target` object takes `tilt_db_per_octave` (−3 to +3) and `bass_shelf_db`
  (−12 to +12) at `bass_shelf_hz`. The default target is flat.
* The comparison is relative: a level reference is removed, so only the *shape*
  matters, not the absolute level.

**Level reference.** The 0 dB reference comes from the speaker's passband, not from
the fit range, so a crossover roll-off inside the range is not mistaken for the level
(which would turn the flat part of the response into a peak). For `left`/`right`
measurements that cover 200–2000 Hz it is the median deviation over 200–2000 Hz
(`reference_method: "passband_200_2000"`). For `sub` measurements, and for mains
measured only in the bass, it is the median over the plateau: the points whose
1-octave-smoothed level is within 3 dB of its maximum (`"plateau"`). The requested
range is then clipped to where the 1-octave-smoothed response stays within 6 dB of
that level, and `range_clipped` (`low` / `high`) reports which edge moved. Next to a
clipped edge the fit places no filter within 1/6 octave and no boost within 1/2
octave or on a dip that runs into the edge: that is the speaker's roll-off, not a
dip. Both `room_compare_to_target` and `room_propose_peq` return `reference_method`
and `reference_band_hz`; a range that lies entirely in the roll-off is refused
with `measurement_range`.
* Positive deviation means louder than target. Those are cut candidates.
* Negative deviation means a dip. Dips are often room nulls (cancellation) that EQ
  cannot fix. Boosting them wastes amplifier headroom and can stress drivers.

**Plotting the comparison.** Besides the deviation (`curve`), the result has the absolute curves on
the same grid (`grid_points_per_octave`: 12): `target_curve` (`target_db` = `reference_offset_db` +
the target shape) and `measured_curve` (`measured_db`, smoothed by `smoothing_octaves`), both in
`curve_units`. Measured minus target is the deviation. `target_name` is `flat`, `tilt`,
`bass_shelf` or `tilt+bass_shelf`, and `target_description` gives the values. `reference_method`
says how the target was placed on the measurement; the measured curve itself is not shifted.

## 4. Propose PEQ (cut-biased)

`room_propose_peq` with `measurement_id`, and optionally `max_filters`,
`max_boost_db` and the same range, smoothing and target options.

The algorithm is a greedy fit on a log-frequency grid:

1. Smooth the response (default 1/6 octave).
2. Find the largest peak above `tolerance_db` and place a Peaking cut on it. The
   width comes from the half-height bandwidth, and Q is clamped to the limits.
3. Keep a filter only if it lowers the RMS deviation. Stop at `max_filters` or
   when nothing above tolerance remains.

Boosts are only considered when `max_boost_db > 0`. Even then they are limited to
half the dip and must be worth twice a cut to be chosen.

Bounds, all of which can only be tightened:

* Range defaults to 25–300 Hz (`room_correction.freq_min_hz` / `freq_max_hz`): room
  modes, where EQ helps most.
* `room_correction.max_boost_db` defaults to **0**, which means cut-only.
* `room_correction.max_filters` defaults to 6 per channel.
* Every filter is checked against the speaker-protection limits (gain, Q,
  frequency) before the proposal is stored.
* **Worker mode is cut-only and tighter:** at most 6 filters per channel, gain −12 to
  0 dB, Q 0.5 to 10, and `max_boost_db` is forced to 0. There is no boost on the worker
  path; a proposal with a positive gain is refused at apply.

The result includes the filters plus RMS deviation, worst peak and worst dip before
and after, as predicted by the filter math. It is stored as a proposal
(`proposal_id`) and **does not change DSP**.

## 5. Propose mains and sub alignment

`room_propose_alignment` takes any of:

* `measurement_ids`: two or three `measure_sweep` results (one each for left, right, sub,
  from the same position, e.g. the session's `main_position_measurement_ids`). Their arrival
  times are used after removing the `ops_<channel>_delay` delays that were active while
  measuring. Loopback timing gives `timing_confidence=high`; acoustic-reference timing gives
  `low`. Mixed timing sources or references are refused. Cannot be combined with
  `impulse_peaks_ms` or `distances_m`.
* `impulse_peaks_ms` per channel (preferred, measured with a shared timing
  reference). Every channel is delayed to match the latest arrival.
* `distances_m` per channel. Delay = (farthest − this distance) / 343 m/s.
  Use this when you have no timing reference.
* `levels_db` per channel: level trims that bring every channel **down** to the
  quietest one. Trims are never positive.

Results are checked against `delay_max_ms` and the channel-gain limits, then stored
as a proposal. Distance-based delay ignores the sub's own processing latency. Confirm
the crossover region by measurement (step 8). Polarity is not changed by this tool.

In worker mode an alignment proposal becomes worker configuration keys, not filters:
a trim and a delay for every speaker (`mains_alignment` and `sub_alignment`, or `alignment`
by role in a [role-based configuration](audio-configuration.md#role-based-topologies)).

* The proposal must cover every routed speaker. A single main value is used for both mains,
  with a note. `2.0` needs no sub.
* Every trim is a cut. If the sub is the quietest speaker, both mains are trimmed down to it.
* A value outside −24–0 dB or 0–20 ms is refused, never clamped. The error lists each
  `channel`, `field`, `value` and `limit` in `incompatibilities`.
* `left`, `right` and `sub` name channels. In `2.2` and `bi-amp`, where a channel drives two
  speakers, both move together. Name the roles (`sub_1`, `high_left`, …) to set them apart.
  A measurement always plays the whole channel, so it cannot separate those two speakers.
* Trims replace the ones already set. Take `levels_db` with the current trims at 0, or subtract
  the current trims from the readings first.

The crossover is the configuration's `crossover` key (default LR4 at 80 Hz); it is not set
by this tool. Worker-mode timing is acoustic and low
confidence (no loopback; a USB mic runs on its own clock), so treat a measured delay as
a starting point and check the summation at the crossover by sweep. See
[audio configuration](audio-configuration.md) for the keys.

## 6. Preview

`room_preview_yaml` with `proposal_id` returns a CamillaDSP YAML fragment:

* the filters, named `ops_rc_<channel>_<n>` for PEQ, or `ops_<channel>_delay` and
  `ops_<channel>_gain` for alignment
* `Filter` pipeline steps on the mapped channel indexes
* any unmapped channels

Review it, or merge it by hand through your normal configuration process.

## 7. Apply

### Worker mode

`room_apply_correction` with `proposal_id`:

1. The proposal is refused if any gain is above 0 or outside the worker limits, or if
   its source measurement is verification-only.
2. The server builds a new worker configuration: the accepted one with
   `correction[channel]` replaced (the other channels are kept), then proposes and
   validates it with the worker. Validation compiles a file graph with the policy's
   protection; nothing is loaded.
3. It applies the configuration directly. **Playback was stopped**; the new graph loads at
   the next Play. Ask the user to press Play again, then verify (step 8).
   `room_revert_correction` with the `worker_proposal_id` undoes it.

With `require_approval: true`, step 3 is different:

1. Without an approval the tool returns `status: "awaiting_human_approval"` with
   `worker_proposal_id` (64 hex characters), the diff and the exact command:

   ```
   sudo scripts/approve-audio-change apply <worker_proposal_id>
   ```

   A human runs it on the audio host, from the root-owned release copy, after comparing
   the id with the dashboard's **Tuning** panel. The record is valid for one apply of
   exactly that proposal, 10 minutes by default. The agent cannot run the command and
   must not try. Then call `room_apply_correction` again with the same `proposal_id`.
2. On success the result has `trial_expires_in_seconds`. **Playback was stopped**; the
   new graph loads at the next Play. Ask the user to press Play again.
3. The change is a **trial**. Verify (step 8), then `room_confirm_correction` with the
   `worker_proposal_id` to keep it, or `room_revert_correction` to undo it. Without a
   confirm the worker reverts by itself when the window ends, and stops playback again.
   **Confirm is not an approval**: it only keeps what a human already approved. Get the
   user's agreement first.

Refusals: `hardware_apply_disabled` (the owner's policy switch is off or policy unusable),
`trial_pending` (confirm or revert the earlier trial first), `trial_expired`,
`verification_only_measurement`, `worker_rejected` with a reason such as
`stale_proposal` (the configuration changed; propose again) or
`outputs_differ_from_policy` or `layout_differs_from_policy`.

What the worker adds to every graph, whatever the proposal says: the root policy's
protection (`mains_highpass_hz`, `sub_highpass_hz`) and, last on every routed output,
the limiter. The limiter is a clipper at `limiter_db` (default −1 dBFS), not a
look-ahead limiter. The 4-hour play cap is unchanged.

### Legacy mode

`room_apply_correction` with `proposal_id`:

1. Every filter is re-checked against the **current** limits and room bounds.
2. A PEQ proposal replaces earlier `ops_rc_<channel>_*` filters for that channel, so
   applying again does not stack corrections. An alignment proposal sets the
   `ops_<channel>_delay` and `ops_<channel>_gain` filters.
3. The change goes through the shared DSP write path: limit check, CamillaDSP
   validation, **automatic backup**, apply, readback. The result includes `backup_id`.
4. With `require_approval: true` it also needs a valid human `dsp` approval record
   (`sudo scripts/approve-audio-change dsp`), and the write is a trial: without `dsp_confirm_change` within `limits.confirm_seconds`
   (default 300) the configuration from before the first unconfirmed write is restored.

## 8. Verify and roll back

Re-measure each channel at the **same** microphone position (or the same session plan with
`measure_session_start`) and import the new measurements if they came from REW. In worker
mode sweep with `bypass_correction=false`, so the correction is in the path; such a
sweep is for verification only and cannot be fitted on. Then run
`room_compare_to_target` on old and new and compare `rms_deviation_db`. Listen at a
modest level.

* **Worker mode:** better: nothing to do, the change stays. Worse or unsure:
  `room_revert_correction` (playback stops, press Play again).
* **Legacy mode:** better: nothing to do. Worse: `dsp_restore_backup` with the
  `backup_id` from step 7. The restore is validated and backed up too.
* **With `require_approval`:** keep a better result with `room_confirm_correction` (worker)
  or `dsp_confirm_change` (legacy). Doing nothing reverts it at the end of the trial.

Iterate in small steps: one channel at a time, sub first (largest modal problems),
then the mains, then alignment. Predicted improvements are filter math on one
measurement position, not proof of what you hear.

## The dashboard's own correction

The dashboard tools `room_correction_propose`, `room_correction_apply`, `calibration_apply` and
`listening_profile_activate` map channels to speakers in the same way.

* On a system without a sub, plan `["left", "right"]` in `calibration_start`, and give the
  listening profile `"channels": ["left", "right"]`. The default is all three channels.
* Refusals: `channel_not_routed` (filters for a channel without a speaker),
  `correction_not_supported` (a filter or the active configuration is outside the worker limits;
  the message gives up to three reasons) and `layout_not_supported`.
* `dsp_revert` also undoes this correction. `calibration_status` then shows the transaction as
  `rolled_back` with `rolled_back_by: "worker_revert"`, and the correction can be applied again.
* If the worker refuses the apply, the transaction returns to `prepared`: fix the cause and apply again.
  `correction_not_applied` from a rollback means that there is nothing to undo.
* `apply_requested` that stays after an interrupted call means the correction was accepted but the
  answer was lost. Roll it back; it is never applied a second time.
* If a different configuration was applied afterwards, or the worker was reset to its default
  configuration, the transaction shows `superseded`. It can no longer be rolled back. A new
  correction can be prepared once no correction filters are active.
* The attended microphone job (hardware measurement jobs) records one output at a time. It refuses
  a channel that drives two speakers: `sub` in `2.2`, `left` and `right` in `bi-amp`. Use the
  worker's sweep (`measurement_start` or `measure_sweep`) for those.
