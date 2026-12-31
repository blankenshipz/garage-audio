# Agent workflow examples

Four complete tool-call sequences for an AI agent that runs a Garage Audio system over MCP. Each file has a prompt, the exact tools and
arguments, what to check after each call, and how to go back. The guide with client setup and walkthroughs is
[Let an AI agent run your shop audio](../../docs/AGENT_WORKFLOW_EXAMPLES.md).

| Workflow | What it does | Makes sound |
|---|---|---|
| [`01-morning-workshop-warmup.json`](01-morning-workshop-warmup.json) | Quiet music with a cut-only loudness contour, and a two-hour timer | Music |
| [`02-safe-new-speaker-commissioning.json`](02-safe-new-speaker-commissioning.json) | New bi-amped speakers: plan, protect, identify, sweep, save | Test tones and sweeps |
| [`03-driveway-hangout-mode.json`](03-driveway-hangout-mode.json) | Open door: less deep bass, a volume ceiling, a level budget, four hours at most | Music |
| [`04-nightly-drift-health-audit.json`](04-nightly-drift-health-audit.json) | Read-only check of the DAC, the protection, a configuration and drift | No |

## Try it in 60 seconds

You need Python 3 and a checkout. No hardware, no account, no token, nothing to install. From the root of the checkout:

```sh
python3 examples/agent-workflows/validate_examples.py              # check all four files
python3 examples/agent-workflows/validate_examples.py --dry-run    # and print every tool call
python3 examples/agent-workflows/validate_examples.py --self-test  # and prove that unsafe edits are refused
```

The exit status is 0 if everything passes. No mode calls a tool or plays a sound.

**The last check needs Python 3.13**, like Garage Audio itself: it compares every call with the schemas of the real servers. The output says
whether it ran. The safety checks run without it.

## Run one for real

1. Connect the MCP servers that the file names under `servers` ([setup](../../docs/AGENT_WORKFLOW_EXAMPLES.md#connect-your-client)).
2. Read `prerequisites`, and replace the example values with those of your speakers.
3. Give the file to your agent, together with its `prompt`: *"Follow the steps of this file in order. After each call, check `verify`. If a
   check fails, do what `on_fail` says."*

The files are instructions for an agent. No program in this repository executes them.

| Field of a step | Meaning |
|---|---|
| `server`, `tool`, `arguments` | The MCP call, exactly as it is sent |
| `verify` | Paths in the structured result with `equals`, `min` or `max`, and what to do if it does not match |
| `audible`, `ask_user` | A test signal: tell the user before it, and ask this question |
| `optional` | A failure is reported and does not stop the workflow |

`undo` lists calls for going back. Pick what you need.

## What every workflow must respect

The validator checks the arguments of each call, not only the `safety` block. An unknown tool, an unknown argument or a number without a
rule is an error.

| Rule | Bound |
|---|---|
| Protection limiter | -12 to -0.1 dBFS, and read back before the first sound |
| EQ and trims | Cut-only, at most 0 dB |
| Measurement signals | At most -12 dBFS, always stated |
| Identify tones | At most -20 dBFS, always stated |
| Bi-amp tweeter high-pass | At least 800 Hz, and read back before the first sound |
| Ported box | Subsonic high-pass of at least 0.75 times the port tuning |
| Speaker and sub delay | 0 to 20 ms |
| Timers and scenes | At most 240 minutes. Music never starts without a volume and a timer |
| Order | Playback is stopped before a DSP change or a test signal |
| Host values | No addresses, host names, home paths or credentials |

The volume is limited to 60 in these examples. That is a rule of this folder, not of the product.

**The validator checks files, it does not guard your speakers.** On a running system, the device worker enforces the
[live limits](../../docs/guides/safety-invariants.md). It does not know that a box is ported, so that check is yours.

## Add your own

Copy a file, set `id` to the new file name, and run the validator. If your workflow needs a tool that is not in the `TOOLS` table of
`validate_examples.py`, add it there with its access level and arguments. Then open a
[pull request](https://github.com/blankenshipz/garage-audio/pulls), or describe the idea in an
[issue](https://github.com/blankenshipz/garage-audio/issues).
