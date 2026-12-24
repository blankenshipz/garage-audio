# Measure, improve, verify, roll back

This page was moved out of the top-level README. It describes the intended workflow for
room measurement and correction through the **dashboard application and its MCP server**.

> **Status.** The software paths (room and profile records, REW text import, analysis,
> cut-only proposals, correction prepare/apply/rollback/verify) are implemented and
> exercised by local tests and file renders. They are **not acoustic proof**. Agents apply
> changes directly, inside the fixed limits; the approval records and trials on this page
> apply only with `require_approval: true` on the ops server (see
> [ops MCP](../ops-mcp.md#human-approval)). No qualified live microphone
> is established, and no capture → correction → remeasurement improvement is claimed.

The ops MCP server has its own, separate measurement and correction tools. Those are
described in [ops MCP room correction](../ops-mcp-room-correction.md) and
[ops MCP measurement](../ops-mcp-measurement.md), and are likewise verified only against a
simulated room and a fake worker. On the Docker stack they are the practical route to a
measured correction; see [How a change reaches the speakers](#how-a-change-reaches-the-speakers)
and the [commissioning order](#commissioning-order-l1-to-l7) below.

## How a change reaches the speakers

There is one path. The device worker is the only process that opens the DAC, so it is the
only DSP writer and the only source of measurement sound:

```
agent -> ops MCP (host) -> dashboard (loopback) -> device worker
```

CamillaDSP's websocket is not used on the Docker stack and must not be published.

* **Owner policy.** `hardware_apply: false` or `measurement: false` in the root-owned tuning
  policy (`/etc/garage-audio/tuning/tuning.json`) switches direct changes or measurements off.
  Without that file they are allowed.
* **Approval (only with `require_approval`).** The policy must then allow the action **and** a
  root-written record must exist: `sudo scripts/approve-audio-change measure` for a measurement session,
  `sudo scripts/approve-audio-change apply <proposal id>` for one apply. A human runs
  these on the audio host from the root-owned release copy. The agent cannot write the
  records, and no tool argument, browser button or chat reply counts. Compare the
  proposal id with the dashboard's **Tuning** panel before approving.
* **Trial and automatic revert (only with `require_approval`).** An applied configuration is a trial (`confirm_seconds`,
  default 900). Confirm keeps it; revert, or doing nothing until the deadline, returns to
  the previous configuration. **Confirm is not an approval** and can be sent by the
  agent. **Apply, revert and expiry all stop playback: press Play again.**
* **Limits.** Correction is cut-only: at most 6 filters per channel, −12 to 0 dB, no
  boost. The sub is on output 5 when the device policy routes `[3, 4, 5]`, with the
  `crossover` (default LR4 at 80 Hz), `sub_alignment` (`trim_db`, `delay_ms`, `invert`)
  and `mains_alignment` (`left`, `right`) keys. Protection (`limiter_db`, `soft_clip`, `mains_highpass_hz`,
  `sub_highpass_hz`) comes from the root policy. The limiter is a clipper, not a
  look-ahead limiter; it does not replace sensible amplifier gain.
* **Microphone.** For a USB calibrated mic install both calibration files (0° and 90°)
  and point the mic to match the file in use (90°: straight up). SPL figures are
  estimates (`nominal_unverified`), not calibrated levels.
* **The 4-hour play cap is unchanged.**

## A worked example

Suppose bass sounds boomy at your workbench but thin at a nearby chair.
Rather than asking an agent to "fix the bass" from that description alone:

1. **Plan the question.** Ask it to create a room record and listening plan for those
   positions, identify the channels to measure and retain separate verification
   positions. You confirm the physical layout and microphone placement; a photo
   annotation is not a distance measurement.
2. **Bring real data.** Take attended measurements with a calibrated microphone and
   export REW text responses. Ask the agent to import each with its channel, position,
   sample rate and calibration provenance. Inspect the same curves in the dashboard.
   Automated capture through the dashboard's measurement jobs is only an option when the
   server reports hardware readiness. The ops MCP server can run sweeps through the
   device worker.

   Text imports accept columns separated by whitespace, commas or semicolons, with one
   optional trailing separator, and files that use a decimal comma throughout. Header
   rows before the data, such as quoted or unit headers, and comment lines starting with
   `*`, `#`, `;`, `//` or `!` are not read as data. Numbers must be plain ASCII. To see
   whether a file would be accepted, or which line is refused and why, run
   `python3 -m garage_audio.calibration --check FILE` from the checkout; add
   `--format mic-calibration` for a microphone file. It writes nothing.

3. **Review a correction, not a promise.** Ask for an analysis of the imported peaks
   and conservative cut-only EQ. Inspect the proposed filters and electrical preview.
   Do not boost a null or infer delay from data with unknown timing. A useful result
   may be "leave this unchanged" rather than inventing an improvement.
4. **Prepare and apply only where supported.** Have the agent show the exact prepared
   correction, current configuration and rollback path. It must report missing
   authority rather than treating your chat reply as a sound grant. A hardware apply stops
   playback and never starts it; `dsp_revert` undoes it.
5. **Remeasure and decide.** After an authorized physical change, acquire matching
   new measurements and compare them using the verification workflow. Keep the change
   only on actual evidence; otherwise use the supported, freshly validated rollback.
   Originals and history remain available. Cancel stops owned test work, not history.

Subwoofer routing follows the same principle: a saved crossover or trim does not
verify a cable, commission a jack or prove better bass.

### How the dashboard fits the cuts

`calibration.propose` works in two steps, for each channel:

1. **Greedy pass.** It places at most four cuts, one at a time, on peaks that all positions share.
2. **Joint refinement.** It then tunes those cuts together. Each pass tries a small step up and down
   for every filter: frequency by 1/24 octave, Q by a factor of 1.12, gain by 0.25 dB. It stops after
   a pass without an improvement, or after 8 passes.

A step is kept only if the overall RMS deviation falls **and no measured position gets worse**.
The refinement never adds or removes a filter and stays inside these limits:

| Value | Limit |
|---|---|
| Gain | −6 to 0 dB, so never a boost |
| Q | 0.5 to 10 |
| Frequency | 20 to 1000 Hz (sub: 20 to 300 Hz) |
| Distance between two filters | at least half an octave |

The electrical headroom check then runs on the refined filters, as before. The same measurements
always give the same proposal. The improvement is a prediction from the imported curves; only a new
measurement shows what changed in the room. The ops MCP tool `room_propose_peq` has its own fit
and does not use this refinement.

## Commissioning order (L1 to L7)

Do these in order on a new installation. Each level has a pass criterion; do not go on
until it passes. **None of these levels has been run by the project on real hardware**:
this is the order in which to find out, not a record of results. L1–L3 and the loopback
parts are done by hand with your own recording tool; the ops MCP tools are named where
they apply. Keep the amplifier at minimum until L4.
The approval, trial and confirm steps in L4, L5 and L7 exist only with `require_approval: true`; without it
a change applies directly and stays until `room_revert_correction`.

| Level | Do | Pass | If it fails |
|---|---|---|---|
| **L1** Capture works | With playback idle, record 5 s from the capture device (all channels of the interface, or the USB mic) with nothing connected | The file has the expected channel count; every channel is quiet (under about −80 dBFS RMS); no overruns | An open error: check the capture node's permissions and group. Never change the ownership of the playback or control nodes |
| **L2** Electrical loopback | Split one speaker output into a line input (no phantom power on that input). Play music at low volume and record. Repeat while music plays | The loopback channel follows the programme, peaks under −6 dBFS, other inputs silent; capture and playback coexist at 48 kHz | Speakers may stay disconnected. Make sure the interface's direct-monitor mix does not feed inputs back to outputs |
| **L3** Microphone | Connect the mic: gain at minimum, then phantom on (XLR mic only, never on the loopback input), raise the gain. Then `measure_noise_check` | Steady noise floor well below a normal-level signal; a clap is visible; no clipping. For a USB mic: both calibration files installed, `measure_status` shows the mic ready | Hum, DC or a poor signal-to-noise ratio: fix gain or placement first |
| **L4** First measurement | With `require_approval`, a human `measure` approval; `measure_level_check`, then `measure_sweep` per channel at three or more positions (a guided session) | Repeat sweeps agree within about ±1 dB; calibration applied; left and right plausibly similar; `room_propose_peq` returns only cuts | Sweeps that do not repeat, or low SNR in the bass: lower the noise or redo; do not EQ from them |
| **L5** Hardware apply | If there is a tuning policy file, `hardware_apply: true` in it. Propose **one** cut of −3 dB, Q 2 at a measured peak; `room_apply_correction`; with `require_approval`, a human `apply` approval; Play; verify with `measure_sweep bypass_correction=false`; then revert | The response shows about −3 dB at that frequency only, nowhere louder; `room_revert_correction` restores the earlier response within about ±0.5 dB; with `require_approval`, letting a second trial expire reverts by itself | Any level increase anywhere: revert and stop |
| **L6** Sub | Device policy `outputs: [3, 4, 5]`, the sub's own gain at minimum, its low-pass fully open, phase 0, auto-standby off. Check output 5 electrically first, then acoustically (`measure_sweep` on `sub`) | Output 5 carries only content below the crossover; the mains are high-passed; sub level matched within about 3 dB; polarity gives summation at the crossover | Keep sub signals under 200 Hz; stop on port noise or bottoming |
| **L7** Correction | Full per-channel proposal, apply, re-measure the same positions with `bypass_correction=false` | Deviation from the target falls clearly (aim for 30 % RMS or more over 40–300 Hz), nothing above 300 Hz gets worse by more than 1 dB, a listening check passes; only then keep it (`room_confirm_correction` with `require_approval`) | Otherwise `room_revert_correction` and record "not improved" |

Promotion: microphone capture after L1–L3; configuration apply after L5; the sub after
L6; room correction after L4 and L7.

What the levels cannot show with the current tools: worker-mode timing is acoustic and
low confidence (no loopback channel; a USB mic runs on its own clock), so fine delay
alignment needs an independent check of the summation at the crossover. Whether the
limiter keeps the DAC's clip counter at zero was inferred from source, not measured.

## Offline helpers

These calculate or keep records and change no sound. They fit around the workflow above:

* **Before:** [room modes, boundary nulls and placement](../room-acoustics.md), and
  [room decay and treatment](../room-decay.md), show what EQ cannot fix.
* **Planning cuts:** [target curves](../target-curves.md) work out a cut-only plan;
  [guided room tuning](../guided-room-tuning.md) leads through one session step by step.
* **Afterwards:** [acoustic history](../acoustic-history.md) compares measurements and reports drift.

## When something goes wrong in a measurement job

Use Stop first. Read status and its exact error; preserve private logs and original
measurement/configuration evidence. Missing microphone/calibration needs physical
setup; `human_approval_required` needs independent approved authority; version or
generation conflicts need fresh readback/replanning. Never retry old grants.
Restart invalidates nonterminal tests and cannot authorize automatic test sound.

For the ops MCP path: `approval_required` means a human must run the command the tool
returned; `measurement_disabled` or `hardware_apply_disabled` means the root policy
switch is off; `calibration_required` means the calibration file for the mic orientation
is missing; a measurement that ended with `measurement_preempted_by_play` was stopped
because someone pressed Play, which always wins. If the sound changed back by itself and
playback stopped, the trial expired (`configuration_trial_expired`). See
[troubleshooting](troubleshooting.md#tuning-approval-trial-and-measurement-refusals).

## Read before using these experimental paths

* [Audio configuration](../audio-configuration.md)
* [Measurement workflow](../measurement-workflow.md)
* [Measurement jobs](../measurement-jobs.md)
* [API contract](../../API_CONTRACT.md) and [room/profile API](../../API_CONTRACT_ROOM.md)
* [What an agent can help you do](agent-workflows.md)
