# The 30-second Garage Audio tour

Five real engines, five questions every garage has, no hardware. The tour needs Python 3.13 or newer and a checkout: no install, account,
network or sound card. It plays no sound, writes no file and applies nothing.

From the root of the checkout:

```sh
python3 examples/interactive-demos/tour.py
```

| Stage | Question | Engine |
|---|---|---|
| 1 | Why is the speaker in the corner boomy? | [Baffle step and boundary](../../docs/baffle-step-boundary-engine.md) |
| 2 | Can two subs sound even at every seat? | [Multi-sub optimizer](../../docs/multisub-optimizer-engine.md) |
| 3 | What may an AI agent change? | [Agent policy](../../docs/agent-policy-engine.md) |
| 4 | How loud is too loud, and for how long? | [Listening fatigue and hearing](../../docs/listening-fatigue-hearing-engine.md) |
| 5 | Is this configuration safe for the speakers? | [DSP linter](../../docs/dsp-linter.md) |

Every stage also gives its engine something unsafe on purpose. `REFUSED` means that nothing was made or allowed for it, and `FLAGGED` that
the engine judged it as failed. Both are what you want to see. What each stage means is in the
[showcase guide](../../docs/GARAGE_AUDIO_SHOWCASE_AND_DEMOS.md).

## Options

| Option | What it does |
|---|---|
| `--stage 3` | One stage, `1` to `5`; `all` is the default |
| `--json` | The same results as JSON, with the checks and the complete CamillaDSP configurations |
| `--verify` | Self-check of all stages; with `--json` also as JSON |

The exit status is 0 if every check passed, 1 if one failed or a stage crashed, and 2 for wrong arguments.

One stage on its own:

```console
$ python3 examples/interactive-demos/tour.py --stage 3
Garage Audio tour: real engines, example rooms, no sound, nothing applied.

[3/5] Keep an AI agent on a leash  (garage_audio.agent_policy_engine)
  An AI agent asks to change the sound. The policy engine answers:
  Bi-amp tuning in 4 steps -> ALLOW_DIRECT, with 4 rollback actions ready
  Limiter and 5 hours of music -> CLAMP_AND_ALLOW
    set_limiter.ceiling_dbfs: -15 -> -12
    start_playback.duration_min: 300 -> 240
  REFUSED: boost 60 Hz by +3.5 dB -> BLOCK_HARD_SAFETY (POSITIVE_GAIN)
  REFUSED: bi-amp with the tweeter high-pass at 500 Hz -> BLOCK_HARD_SAFETY (IDENTIFY_TWEETER_UNPROTECTED, TWEETER_HIGHPASS_UNSAFE)
  REFUSED: restart forever and play for 6 hours -> BLOCK_HARD_SAFETY (PLAY_CAP, RESTART_POLICY)
  PASS: 7 of 7 checks

PASS: 1 of 1 stage passed.
```

## Check it yourself

```console
$ python3 examples/interactive-demos/tour.py --verify
PASS  stage 1: Tame a boomy corner
PASS  stage 2: Even bass at every seat
PASS  stage 3: Keep an AI agent on a leash
PASS  stage 4: Protect your ears
PASS  stage 5: Lint before you listen
PASS  the audit catches unsafe configurations
PASS  finished within 30 s
VERIFIED: every stage exits cleanly and stays within the safety limits.
```

`--verify` runs every stage twice, each time in a process of its own. It fails if a stage

- exits with an error, prints to the error output or gives unusable JSON;
- gives two different results for the same input;
- allows one of the unsafe requests, or leaves one out;
- makes a configuration with a boost, a limiter outside -12 to -0.1 dBFS, an output without a limiter at its end, a delay outside 0 to
  20 ms, or a bi-amped tweeter without a high-pass at 800 Hz or above.

The last point is checked by a small audit in `tour.py` with its own copy of the limits, not by the engines themselves. The audit is tested
too: it has to find three configurations that were made unsafe on purpose.

## Next

- Read the [showcase guide](../../docs/GARAGE_AUDIO_SHOWCASE_AND_DEMOS.md), with the full output and the safety overview.
- Something wrong or unclear? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the output of `--verify` and your Python version.
- Have a better example room? [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls); [CONTRIBUTING.md](../../CONTRIBUTING.md) says how.
