# Measure, improve, verify, roll back

This page was moved out of the top-level README. It describes the intended workflow for
room measurement and correction through the **dashboard application and its MCP server**.

> **Status.** The software paths (room and profile records, REW text import, analysis,
> cut-only proposals, correction prepare/apply/rollback/verify) are implemented and
> exercised by local tests and file renders. They are **not acoustic proof**. Applying a
> configuration to real hardware is off by default: it needs the root-owned tuning policy
> switch and a root-written approval record for the exact proposal (see
> [audio-configuration.md](../audio-configuration.md#hardware-apply)); no qualified live microphone
> is established, and no capture → correction → remeasurement improvement is claimed.

The ops MCP server has its own, separate measurement and correction tools. Those are
described in [ops MCP room correction](../ops-mcp-room-correction.md) and
[ops MCP measurement](../ops-mcp-measurement.md), and are likewise verified only against a
simulated room.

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
   Automated capture is only an option when the server reports hardware readiness:
   it needs root-pinned microphone policy, exclusive ownership and independent approval
   of the exact bounded test. Public/container human approval is not currently available.
3. **Review a correction, not a promise.** Ask for an analysis of the imported peaks
   and conservative cut-only EQ. Inspect the proposed filters and electrical preview.
   Do not boost a null or infer delay from data with unknown timing. A useful result
   may be "leave this unchanged" rather than inventing an improvement.
4. **Prepare and apply only where supported.** Have the agent show the exact prepared
   correction, current configuration and rollback path. It must report missing
   authority rather than treating your chat reply as a sound grant. Current file-only
   apply acceptance does not authorize applying to your speakers or starting playback.
5. **Remeasure and decide.** After an authorized physical change, acquire matching
   new measurements and compare them using the verification workflow. Keep the change
   only on actual evidence; otherwise use the supported, freshly validated rollback.
   Originals and history remain available. Cancel stops owned test work, not history.

Subwoofer routing follows the same principle: a saved crossover or trim does not
verify a cable, commission a jack or prove better bass.

## When something goes wrong in a measurement job

Use Stop first. Read status and its exact error; preserve private logs and original
measurement/configuration evidence. Missing microphone/calibration needs physical
setup; `human_approval_required` needs independent approved authority; version or
generation conflicts need fresh readback/replanning. Never retry old grants.
Restart invalidates nonterminal tests and cannot authorize automatic test sound.

## Read before using these experimental paths

* [Audio configuration](../audio-configuration.md)
* [Measurement workflow](../measurement-workflow.md)
* [Measurement jobs](../measurement-jobs.md)
* [API contract](../../API_CONTRACT.md) and [room/profile API](../../API_CONTRACT_ROOM.md)
* [What an agent can help you do](agent-workflows.md)
