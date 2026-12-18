# What an agent can help you do

This page was moved out of the top-level README. It describes how an MCP-capable assistant
is meant to be used with the **dashboard MCP server** (`garage_audio/mcp_server.py`), and,
for tuning the speakers, with the **ops MCP server** (see
[Tuning with an agent](#tuning-with-an-agent-ops-mcp)). For how to connect a client, see the
[MCP servers section of the README](../../README.md#mcp-servers) and the
[agent guide](../agents.md).

Connect your preferred MCP-capable assistant to Garage Audio's server. Instead of
asking it to guess a CamillaDSP file, let it discover the deployed capabilities,
read current state and use typed operations. You can inspect its rooms, plans and
proposals in the same web workspace and return to them after reconnecting.

## Example prompts

These are illustrative prompts for an **external MCP-connected agent**, not canned
features of the dashboard's chat tab:

| Ask your agent | Useful work through Garage Audio |
|---|---|
| "Inspect this installation. What is ready, and what is missing before I can listen? Don't start sound." | Read status/capabilities and report the server's device, backend and credential prerequisites, not guess what is physically plugged in. |
| "Explain my left/right routing and headroom. Prepare a 2.1 proposal for review, but don't apply it." | Inspect configuration, propose supported routing/crossover changes and show validation/diffs. A proposal cannot commission an output. |
| "There is no sound. Check the player and audio readiness before suggesting a restart." | Read available MA/player and audio status, distinguish missing prerequisites from playback state, and recommend the next targeted check without unmuting or bypassing DSP. |
| "Create a room plan for my workbench and listening chair. Tell me what to measure at each position." | Create room/listening-profile records and a placement/channel guide; keep fit and held-out verification positions distinct. |
| "Analyze these REW exports. Which peaks are candidates for conservative cuts? Keep the originals." | Import labeled responses, analyze them, prepare cut-only proposals and explain predictions and data-quality warnings. |
| "Show the exact correction, its prerequisites and rollback. Apply only if this deployment supports it and the required approval exists." | Prepare/read the correction and report whether apply is available. After a supported change, guide remeasurement, verification and rollback rather than claiming success from a saved setting. |
| "Check what tuning is allowed right now and what is waiting for me." (ops MCP) | `tuning_status`: mode, policy switches, protection, a pending trial and its time left, proposals awaiting your approval with the exact command. |
| "Measure left, right and sub at my seat and propose cuts. Tell me what I have to approve." (ops MCP) | Guided session, sweeps with the correction bypassed, cut-only proposal, then the proposal id and the `approve-audio-change` command for you to run. |

## Tuning with an agent (ops MCP)

On the Docker stack the ops MCP server runs in worker mode. The agent prepares; the
device worker decides; you approve. In order:

1. **Agent:** `tuning_status`. If the root-owned tuning policy has `hardware_apply` or
   `measurement` off, the agent says so and stops. Only you can change that file.
2. **You:** place the microphone where the agent describes. Install both calibration
   files of a USB measurement mic (0° and 90°).
3. **You, in a host shell:** `sudo scripts/approve-audio-change measure` (from the
   root-owned release copy). Until then every audible step returns `approval_required`.
   Stop music first; pressing Play ends a measurement.
4. **Agent:** level check, sweeps, a cut-only proposal (at most 6 filters per channel,
   −12 to 0 dB, never a boost), then `room_apply_correction`, which answers
   `awaiting_human_approval` with a 64-character proposal id, the diff and a command.
5. **You:** open the dashboard's **Tuning** panel, compare the proposal id and diff
   shown **there** with the command, then run
   `sudo scripts/approve-audio-change apply <id>`. Do not approve an id you only saw in
   the chat.
6. **Agent:** applies. Playback stops; **press Play again**. The change is now a trial
   (15 minutes by default).
7. **Agent and you:** verify with a sweep and by listening. Then the agent calls
   `room_confirm_correction` with your agreement, or `room_revert_correction`. If
   nobody confirms, the worker reverts by itself at the end of the trial and stops
   playback again.

**Why the agent cannot approve.** The approval is a file only root can write, and the
worker reads it from a read-only mount. The ops server and the dashboard, which the agent
can reach, do not decide. The agent must never run the approve command, ask for sudo or
write to the approvals directory. This only holds if the agent's account is not root,
has no passwordless sudo and is not in the `docker` group.

**Confirm is not an approval.** It only keeps a change you already approved. The agent
can call it, so the automatic revert protects you from a lost session, not from an agent
that confirms without asking. Tell it to ask.

The protection limiter at the end of every output is a clipper: it bounds the digital
peak and nothing else. The 4-hour play cap is unchanged by tuning. Reference:
[ops MCP](../ops-mcp.md#human-approval),
[room correction](../ops-mcp-room-correction.md).

## What stays with you

The agent coordinates the workflow; **you wire the system, place and calibrate the
microphone, authorize accounts, approve every measurement session and every hardware
apply as root, and attend any sound-producing test**. It cannot
infer physical distances from a room photo, self-approve a test or turn a synthetic
render into a room measurement. The hardware apply path is implemented and tested against
fakes and file renders only; end-to-end acoustic correction on real speakers remains
unproven. The useful planning, import and analysis work does not depend on it.

## The embedded chat tab is not an assistant

The embedded OpenAI Agents SDK scaffold currently has inference disabled
(`garage_audio/agent_runtime.py`: "The release policy is code-owned and has no
environment/configuration enable switch"). Use an external MCP client for this
assistance, or use the manual dashboard without an agent.

## Agent instructions shipped with the repository

Agent instructions for the dashboard MCP server, and the tuning rules above, live in
[`skills/garage-audio/SKILL.md`](../../skills/garage-audio/SKILL.md). Running
`sh scripts/install-agent-skill` symlinks every directory under `skills/` into
`~/.claude/skills` and `~/.config/opencode/skills` on the machine you run it on. It does
not touch the audio host.

## Related

* [Measure, improve, verify, roll back](measure-improve-verify.md)
* [Agent guide (dashboard MCP contract)](../agents.md)
* [Ops MCP server](../ops-mcp.md)
