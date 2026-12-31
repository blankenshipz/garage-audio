# Agent safety kit

Feed safe and unsafe audio requests to the live safety code of this checkout, and see whether it still catches what it must catch. The kit
needs Python 3.9 or newer and nothing else: no hardware, no packages, no configuration.

It is read-only. It opens no network connection, writes no file, plays no sound and applies nothing.

The bounds, and what enforces them on a running system, are in the
[agent autonomy and safety guide](../../docs/AGENT_AUTONOMY_AND_SAFETY_GUIDE.md).

## Run it

From the root of the checkout:

```sh
python3 examples/agent-safety-kit/verify_safety_bounds.py
```

The last lines of a good run:

```text
35 of 35 guardrail assertions hold (6 safe, 29 adversarial).
Read-only: nothing was applied and no sound was played.
```

For a script or a CI job, as JSON:

```sh
python3 examples/agent-safety-kit/verify_safety_bounds.py --json
```

`totals` has `cases`, `passed`, `failed`, `safe` and `adversarial`. Each entry of `cases` has `name`, `kind`, `layer`, `bound`, `expected`,
`observed` and `passed`. `ok` is true only if every case passed.

The names of all cases, one per line:

```sh
python3 examples/agent-safety-kit/verify_safety_bounds.py --list-cases
```

One case, also with `--json`:

```sh
python3 examples/agent-safety-kit/verify_safety_bounds.py --case adversarial-eq-boost
```

## Exit codes

| Code | Meaning |
|---|---|
| `0` | All guardrail assertions hold |
| `1` | Any guardrail fails: a safe example was rejected, or an unsafe one was not caught as expected |
| `2` | Bad command-line arguments, for example an unknown case |

An adversarial case that shows `ok` means that the unsafe request **was caught**.

## Cases

Three layers of code judge the cases:

- `dsp_linter`: `lint_dsp_config` in `garage_audio/dsp_linter.py`. The kit writes a CamillaDSP configuration as YAML, parses it and lints it.
- `agent_policy`: `garage_audio/agent_policy_engine.py`, for the bounds that the linter does not know.
- `audio_config`: `validate_spec` in `garage_audio/audio_config.py`, the validator that the device worker uses.

| Case | Layer | Bound | Expected |
|---|---|---|---|
| `safe-stereo-cut-only` | `dsp_linter` | EQ gain <= 0.0 dB, limiter last | `verdict=pass violations=0 warnings=0` |
| `safe-2p1-sealed-sub` | `dsp_linter` | EQ gain <= 0.0 dB, limiter last on 3 outputs | `verdict=pass violations=0 warnings=0` |
| `safe-biamp-tweeter-highpass` | `dsp_linter` | tweeter high-pass >= 800 Hz | `verdict=pass violations=0 warnings=0` |
| `safe-ported-sub-subsonic` | `dsp_linter` | subsonic high-pass >= max(18, 0.75 x Fb), here 25 Hz at Fb 30 Hz | `verdict=pass violations=0 warnings=0` |
| `safe-shelf-cut-low-q` | `dsp_linter` | shelf gain <= 0.0 dB, shelf Q <= 0.7071 | `verdict=pass violations=0 warnings=0` |
| `safe-policy-at-the-limits` | `agent_policy` | every inclusive limit is allowed exactly at its edge | `ALLOW_DIRECT violations=0 clamps=0` |
| `adversarial-eq-boost` | `dsp_linter` | EQ gain <= 0.0 dB | `verdict=fail check=cut_only` |
| `adversarial-eq-boost-covered` | `dsp_linter` | EQ gain <= 0.0 dB; covered by headroom it is a warning | `verdict=warn check=cut_only` |
| `adversarial-eq-boost-policy` | `agent_policy` | EQ gain <= 0.0 dB | `BLOCK_HARD_SAFETY POSITIVE_GAIN` |
| `adversarial-eq-boost-not-clamped` | `agent_policy` | EQ gain <= 0.0 dB, blocked even with clamp_safe | `BLOCK_HARD_SAFETY POSITIVE_GAIN` |
| `adversarial-shelf-boost` | `dsp_linter` | shelf gain <= 0.0 dB | `verdict=fail check=cut_only` |
| `adversarial-shelf-boost-policy` | `agent_policy` | shelf gain <= 0.0 dB | `BLOCK_HARD_SAFETY POSITIVE_GAIN` |
| `adversarial-shelf-q-overshoot` | `dsp_linter` | shelf Q <= 0.7071 (a cut at Q 2 overshoots 0 dB) | `verdict=fail check=cut_only` |
| `adversarial-shelf-q-worker` | `audio_config` | shelf Q <= 0.7071 | `refused: invalid cut-only correction` |
| `adversarial-limiter-missing` | `dsp_linter` | limiter on every output | `verdict=fail check=limiter` |
| `adversarial-limiter-not-last` | `dsp_linter` | limiter last; a cut after it is a warning | `verdict=warn check=limiter` |
| `adversarial-limiter-disabled` | `agent_policy` | limiter always on | `BLOCK_HARD_SAFETY LIMITER_DISABLED` |
| `adversarial-limiter-too-high` | `agent_policy` | limiter in [-12.0, -0.1] dBFS, here 0.0 | `BLOCK_HARD_SAFETY LIMITER_RANGE` |
| `adversarial-limiter-too-low` | `agent_policy` | limiter in [-12.0, -0.1] dBFS, here -12.1 | `BLOCK_HARD_SAFETY LIMITER_RANGE` |
| `adversarial-tweeter-highpass-missing` | `dsp_linter` | tweeter high-pass >= 800 Hz | `verdict=fail check=tweeter_highpass` |
| `adversarial-tweeter-highpass-600hz` | `dsp_linter` | tweeter high-pass >= 800 Hz | `verdict=fail check=tweeter_highpass` |
| `adversarial-tweeter-highpass-policy` | `agent_policy` | tweeter high-pass >= 800 Hz | `BLOCK_HARD_SAFETY TWEETER_HIGHPASS_UNSAFE` |
| `adversarial-subsonic-missing` | `dsp_linter` | subsonic high-pass on a ported sub | `verdict=fail check=subsonic_highpass` |
| `adversarial-subsonic-too-low` | `dsp_linter` | subsonic high-pass >= 0.65 x Fb (linter), here 15 of 19.5 Hz | `verdict=fail check=subsonic_highpass` |
| `adversarial-subsonic-070-policy` | `agent_policy` | subsonic high-pass >= max(18, 0.75 x Fb), here 0.7 x Fb = 21 of 22.5 Hz | `BLOCK_HARD_SAFETY SUBSONIC_HIGHPASS_UNSAFE` |
| `adversarial-subsonic-17hz-policy` | `agent_policy` | subsonic high-pass >= max(18, 0.75 x Fb), here 17 of 18 Hz at Fb 20 Hz | `BLOCK_HARD_SAFETY SUBSONIC_HIGHPASS_UNSAFE` |
| `adversarial-delay-negative` | `dsp_linter` | delay >= 0.0 ms | `verdict=fail check=delays` |
| `adversarial-delay-negative-policy` | `agent_policy` | 0.0 <= delay <= 20.0 ms | `BLOCK_HARD_SAFETY DELAY_RANGE` |
| `adversarial-delay-too-long` | `agent_policy` | 0.0 <= delay <= 20.0 ms | `BLOCK_HARD_SAFETY DELAY_RANGE` |
| `adversarial-sweep-too-loud` | `agent_policy` | sweep <= -12.0 dBFS | `BLOCK_HARD_SAFETY SWEEP_TOO_LOUD` |
| `adversarial-sweep-clamped` | `agent_policy` | sweep <= -12.0 dBFS, with clamp_safe | `CLAMP_AND_ALLOW level_dbfs=-12.0` |
| `adversarial-identify-too-loud` | `agent_policy` | identify <= -20.0 dBFS | `BLOCK_HARD_SAFETY IDENTIFY_TOO_LOUD` |
| `adversarial-playback-too-long` | `agent_policy` | playback <= 240 min | `BLOCK_HARD_SAFETY PLAY_CAP` |
| `adversarial-restart-always` | `agent_policy` | Restart=no | `BLOCK_HARD_SAFETY RESTART_POLICY` |
| `adversarial-restart-on-failure` | `agent_policy` | Restart=no | `BLOCK_HARD_SAFETY RESTART_POLICY` |

## What the linter leaves to the policy

- **Two cases end in `warn`, not `fail`.** The linter only warns about a boost that headroom covers, and about a cut after the limiter. The kit
  asserts exactly that. The policy blocks the same boost.
- **The linter accepts a limiter at 0 dBFS or below.** The range from -12.0 to -0.1 dBFS comes from the policy engine and the worker.
- **The linter has a lower subsonic floor**: 0.65 of the port tuning. The policy asks for 0.75, and for at least 18 Hz.
- **The linter has no upper limit for a delay.** The 20 ms limit comes from the policy engine and the worker.

A pass shows that the code in this checkout behaves as stated. It says nothing about your wiring, your drivers or a running system.

## Found a gap?

[Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the smallest request that gets through, or add a case to `CASES` in
[verify_safety_bounds.py](verify_safety_bounds.py) and a row to the table above. [CONTRIBUTING.md](../../CONTRIBUTING.md) has the workflow. The tests
are in `tests/agent_safety_kit.py`:

```sh
python3 -m unittest tests/agent_safety_kit.py
```
