# What an agent can help you do

This page was moved out of the top-level README. It describes how an MCP-capable assistant
is meant to be used with the **dashboard MCP server** (`garage_audio/mcp_server.py`). For the
other two servers and how to connect a client, see the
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

## What stays with you

The agent coordinates the workflow; **you wire the system, place and calibrate the
microphone, authorize accounts and attend any sound-producing test**. It cannot
infer physical distances from a room photo, self-approve a test or turn a synthetic
render into a room measurement. Hardware apply and end-to-end acoustic correction
remain unaccepted; the useful planning, import and analysis work does not depend on them.

## The embedded chat tab is not an assistant

The embedded OpenAI Agents SDK scaffold currently has inference disabled
(`garage_audio/agent_runtime.py`: "The release policy is code-owned and has no
environment/configuration enable switch"). Use an external MCP client for this
assistance, or use the manual dashboard without an agent.

## Agent instructions shipped with the repository

Agent instructions for the dashboard MCP server live in
[`skills/garage-audio/SKILL.md`](../../skills/garage-audio/SKILL.md). Running
`sh scripts/install-agent-skill` symlinks every directory under `skills/` into
`~/.claude/skills` and `~/.config/opencode/skills` on the machine you run it on. It does
not touch the audio host.

## Related

* [Measure, improve, verify, roll back](measure-improve-verify.md)
* [Agent guide (dashboard MCP contract)](../agents.md)
* [Ops MCP server](../ops-mcp.md)
