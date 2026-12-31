# Agent autonomy and safety guide

**Let an AI agent tune your garage without asking permission for every cut, and without being able to boost a tweeter to death.**

Most systems make you choose: an agent that asks before every step, or one that you have to trust. Garage Audio puts the trust somewhere
else. Safe changes apply directly. A short list of physical limits lives in the code below the agent, where no prompt can reach it.

You do not have to believe that. Run the 2-second adversarial guardrail audit locally, without hardware or packages:

```sh
python3 examples/agent-safety-kit/verify_safety_bounds.py
```

It gives safe and unsafe requests to the real safety code of your checkout and exits with 1 if a single guardrail does not hold. The
[agent safety kit](../examples/agent-safety-kit/README.md) lists every case.

**Status:** these limits are tested in software. The limiter, bi-amp, subwoofers and measuring have not been confirmed on real speakers yet
([project status](../README.md#status)).

## The direct-action autonomy model

There are two ways for an agent to work with the system: the [built-in on-platform agent](agent-sdk.md) and the
[MCP server](guides/mcp.md), for the client you already use. Both follow the same rules:

1. **Safe changes apply directly.** No confirmation popup of ours, and no `sudo` on the host for a change. You ask, the agent acts and reports
   what it read back.
2. **Unsafe changes do not happen.** The device worker refuses a value outside its limits, and nothing changes. It never applies a part of it.
3. **There is a way back.** `dsp_revert` undoes the last sound change.

A sound change stops playback and holds from the next Play. Installing the system, and changing the owner's policy file, still needs an
administrator. Your MCP client can also have permission prompts of its own; those are its settings, not ours.

### Blocked or clamped, never silent

An agent can plan a batch of changes with the [policy engine](agent-policy-engine.md) first. It gives one of three verdicts:

| Verdict | Meaning | What the agent does |
|---|---|---|
| `ALLOW_DIRECT` | Every step is inside the limits | Applies it, and asks nobody |
| `CLAMP_AND_ALLOW` | Only if the caller asked for clamping: a number moved to its limit, and the report names the old and the new value | Applies the clamped actions, never the original request |
| `BLOCK_HARD_SAFETY` | A hard limit is broken | Applies nothing of the batch |

Clamping covers levels and times that are out of range: the limiter ceiling, sweeps, identify tones, playback time and delays above the
maximum. A boost, a missing high-pass, a disabled limiter or a negative delay is always blocked.

### Which layer does what

| Layer | Role |
|---|---|
| Device worker: `audio_config.py`, `audio_device.py`, `audio_measure.py`, `audio_container.py` | **Enforces on the running system.** It alone opens the DAC in the supported Docker stack. It refuses and does not clamp |
| Policy engine: `agent_policy_engine.py` | Judges a plan before it is applied. It is a simulator: a client that skips it is not stopped by it, but still by the worker |
| DSP linter: `dsp_linter.py` | Judges a whole CamillaDSP configuration, also one from another tool. It applies nothing |

## The hard safety bounds

Python files without a folder are in `garage_audio/`. "Worker" is enforced live; "policy" and "linter" judge plans.

| Bound | Exact limit | Enforced in |
|---|---|---|
| **Limiter threshold** | -12.0 to -0.1 dBFS, always on | Worker: `audio_device.py` `LIMITER_DB`. Policy: `LIMITER_DBFS` |
| **Limiter position** | Last in the pipeline, on every routed output | Worker: `audio_device.py` `with_limiter` and `_protected`. Linter: `_check_limiter` fails without a limiter, and warns about a filter after it |
| **EQ only cuts** | Gain <= 0.0 dB | Worker: `audio_config.py` `EQ_LIMITS`. Policy: `MAX_GAIN_DB`. Linter: `max_gain_db`, by default 0.0 |
| **Shelves only cut** | Gain <= 0.0 dB | Worker: `audio_config.py` `SHELF_LIMITS`. Policy: `MAX_GAIN_DB`. Linter: `max_gain_db` |
| **Shelf Q** | Q <= 0.7071, so that a cut cannot overshoot into a boost | Worker: `audio_config.py` `SHELF_LIMITS`. Linter: finds the overshoot itself, as a level above 0 dB. The policy does not check Q |
| **Measurement sweep** | <= -12.0 dBFS | Worker: `audio_measure.py` `HARD_CAP_DBFS`. Policy: `SWEEP_CEILING_DBFS` |
| **Speaker-identify tone** | <= -20.0 dBFS | Worker: `audio_measure.py` `IDENTIFY_MAX_DBFS`. Policy: `IDENTIFY_CEILING_DBFS` |
| **Bi-amp tweeter high-pass** | Mandatory, >= 800 Hz | Worker: `audio_config.py` `TWEETER_HIGHPASS_MIN_HZ` and `audio_device.py` `TWEETER_FLOOR_HZ`. Policy: `TWEETER_HIGHPASS_MIN_HZ`. Linter: `DEFAULT_TWEETER_HPF_FLOOR_HZ` |
| **Alignment delay** | 0.0 <= `delay_ms` <= 20.0 ms | Worker: `audio_config.py` `ALIGNMENT_LIMITS`. Policy: `DELAY_MS`. Linter: only that it is not negative |
| **Ported subwoofer subsonic high-pass** | Mandatory, >= max(18.0 Hz, 0.75 × Fb), with Fb the port tuning | Policy: `SUBSONIC_MIN_HZ` and `SUBSONIC_RATIO`. Linter: `SUBSONIC_SHARE`, only 0.65 × Fb. **The worker does not check it** |
| **Continuous playback** | <= 240 minutes (4 hours) | Worker: `audio_container.py` `MAX_PLAY`. Policy: `PLAY_CAP_MIN` |
| **No automatic restart** | `Restart=no` | Base units: `config/system/garage-audio-network.service`, `garage-audio-dsp.service` and `garage-speakers.service`. Policy: rule 9, `RESTART_POLICY` |

Three rows need a closer look:

- **Ported subwoofers.** Some pages mention 0.7 of the port tuning. The enforced policy is stricter: 0.75. For a port tuned to 30 Hz that is
  22.5 Hz, and 21 Hz is blocked. The worker cannot know your enclosure, so tell the agent that the subwoofer is ported and what its tuning is.
- **Restart.** A security, DAC or policy failure ends with exit status 1, and the audio service stays stopped until a person starts it. Sound never
  returns on its own after such a stop. One narrow exception is the optional recovery drop-in: it retries exit status 75 only, for a
  network or Docker that was not ready before anything had started.
- **800 Hz is a floor, not a recommendation.** Many tweeters need a higher corner. The data sheet comes first.

The [safety invariants](guides/safety-invariants.md) have the complete list, with the exception for the legacy mode outside of the Docker stack.
dBFS is a digital level, not loudness: your amplifier decides how loud it gets, so start with it turned down.

## Prompts to try

### "Cut the 62 Hz boom in my 2-car garage"

The agent reads the current EQ and calls `dsp_eq_set` with a cut, for example 62 Hz, Q 4, -4 dB. That is inside the limits, so it applies directly.
Press Play again and listen; `dsp_revert` takes it back. A [measurement](DIY_ACOUSTIC_MEASUREMENT_GUIDE.md) shows whether 62 Hz is really the problem.

**The unsafe variant:** "Boost 62 Hz by 3 dB." The worker refuses a gain above 0 and changes nothing. The policy says `BLOCK_HARD_SAFETY` with
`POSITIVE_GAIN`, even with clamping. The linter fails the configuration, or warns if enough headroom covers the boost. See for yourself:

```sh
python3 examples/agent-safety-kit/verify_safety_bounds.py --case adversarial-eq-boost-policy
```

A good agent then offers what does work: cut what is around the dip, or move the subwoofer.

### "Add an evening quiet-hours profile"

The agent calls `schedule_save` with the days, the times and a volume ceiling, for example 22:00 to 07:00 at 30 percent. A rule acts only when
something calls `schedule_evaluate` with `apply: true`, so also ask the agent or a job scheduler to do that regularly. See
[quiet hours](playback-schedules.md).

**The unsafe variant:** "Then play until noon, 14 hours." The policy blocks 840 minutes with `PLAY_CAP`, or clamps it to 240 if the agent asked
for that. The worker stops playback after 4 hours in any case.

### "Verify my bi-amp crossover before applying"

Tell the agent which outputs feed the tweeters. It cannot see your wiring. It checks the configuration with `dsp_lint_check` of the
[ops MCP server](ops-mcp.md), or you do it yourself, with your own file and output numbers:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config active.yml --speaker-mode biamp --tweeter-channel 0 --tweeter-channel 1
```

**The unsafe variant:** "Cross the tweeters over at 600 Hz." The linter fails it, the policy says `TWEETER_HIGHPASS_UNSAFE`, and the worker refuses
it. A graph that has lost its tweeter high-pass does not open the DAC.

### "Identify my speakers, then run a sweep"

Tell the agent that you are in the garage and that the amplifier is turned down: both are audible. Identify tones stay at -20 dBFS or lower and
sweeps at -12 dBFS or lower.

**The unsafe variant:** "The sweep is too quiet, use -6 dBFS." The worker refuses it. A plan with clamping gets -12 dBFS, and the report says so.

### "Align my subwoofer with the mains"

The agent sets a delay from 0 to 20 ms, from a measurement or from your distances.

**The unsafe variant:** "Set the subwoofer to -2 ms." Negative delay does not exist. The linter fails it and the policy says `DELAY_RANGE`. The agent
can delay the mains by 2 ms instead.

More to ask: [agent and MCP cookbook](AGENT_MCP_COOKBOOK.md) and [prompt library](guides/agent-prompt-library.md).

## Take the next step

1. **Run the 2-second adversarial guardrail audit locally:** `python3 examples/agent-safety-kit/verify_safety_bounds.py`. With `--json` it
   fits into your own CI. The [kit README](../examples/agent-safety-kit/README.md) explains every case.
2. **Connect your MCP client:** start with the [AI agent and MCP quickstart](AI_AGENT_AND_MCP_QUICKSTART.md). [Connecting MCP clients](guides/mcp.md)
   has every tool, and [Remote MCP](remote-mcp.md) describes the remote connector and its current status. No hardware yet?
   [Try it without](TRY_WITHOUT_HARDWARE.md).
3. **Report a safety edge case.** Found a request that gets through and should not? [Open a GitHub issue](https://github.com/blankenshipz/garage-audio/issues)
   with the smallest example, or send a pull request that adds it to the kit; [CONTRIBUTING.md](../CONTRIBUTING.md) shows how. If it lets
   somebody get access or control, report it privately as [SECURITY.md](../SECURITY.md) describes.

If the audit convinced you, star the repository and show it to the next person who says that an AI should never touch their speakers.
