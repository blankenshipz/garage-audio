# Calibration playbooks: a dry run in five steps

One script takes three **synthetic** garages through a complete calibration: pre-flight, measurement, cut-only EQ, delay,
then DSP lint and a blind test. The figures and the verdicts come from the modules in `garage_audio`.

```sh
python3 examples/calibration-playbooks/run_calibration_dryrun.py
```

Python 3 and a checkout are enough. It plays and records nothing, uses no network, writes no file and applies nothing.

The guide for real hardware is the [calibration workflow playbook](../../docs/CALIBRATION_WORKFLOW_PLAYBOOK.md).

## Fixtures

All values are made up, including the microphone calibration and the ABX answers. Do not use them for your own room.

| No. | File | Setup | What step 4 aligns |
|---|---|---|---|
| 1 | [`01-two-car-concrete-2p1.json`](01-two-car-concrete-2p1.json) | Two-car concrete garage, 2.1, ported subwoofer | Subwoofer to mains |
| 2 | [`02-woodshop-nearfield-stereo.json`](02-woodshop-nearfield-stereo.json) | Woodshop bench, nearfield stereo | Left to right: there is no subwoofer |
| 3 | [`03-active-biamp-monitor.json`](03-active-biamp-monitor.json) | Active two-way monitors, one amplifier channel per driver | Woofer to tweeter: there is no subwoofer |

## Options

| Option | Effect |
|---|---|
| `--fixture all`, `1`, `2` or `3` | Which fixture. Default: `all` |
| `--json` | Print JSON, including the CamillaDSP configuration that was linted |
| `--verify` | Repeat every run, and check that unsafe variants are refused |

Exit status: 0 if every check passed, 1 if one failed or a fixture cannot be used, 2 for a usage error.

## Modules

| Step | Modules | It stops if |
|---|---|---|
| 1 Pre-flight | `sweep_advisor`, `measurement_qa` | The sweep is above -12 dBFS, the SNR is low, or the microphone file has gaps |
| 2 Measure | `measurement_qa`, `ops_mcp.measure_session` | The takes at one position do not repeat |
| 3 Cut peaks | `target_curves` | Any band or the total would raise the level |
| 4 Align | `crossover_advisor`, `phase_advisor` | A delay is outside 0 to 20 ms |
| 5 Lint, ABX | `dsp_linter`, `listening_test_advisor` | The linter has any warning, or the blind test is badly planned |

An inconclusive ABX result does not fail the run. It is a valid answer, and fixture 2 shows one.

## Try your own numbers

Copy a fixture over one of the three in a scratch checkout and change the distances, the levels or the crossover.
`"synthetic": true` is required, because this script is for dry runs only.

Did it help, or is something wrong? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) or send a
[pull request](https://github.com/blankenshipz/garage-audio/pulls) with a fixture for your kind of garage.
