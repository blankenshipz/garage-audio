# Diagnostics kit

`doctor.py` audits a CamillaDSP configuration and says in plain English what is wrong, why it matters and how to fix it. It needs Python 3.13
and this checkout: no audio hardware, no packages, no sound. It works from any directory.

```sh
python3 examples/diagnostics-kit/doctor.py --verify                          # do all bundled fixtures give the known result?
python3 examples/diagnostics-kit/doctor.py --scenario 01-boosted-eq-broken   # explain one of them
```

## Audit your own configuration

Say what your outputs feed, counted from 0. Without that, the high-pass checks are listed under `Not checked`:

```sh
python3 examples/diagnostics-kit/doctor.py --config <config.yml>
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --tweeter-channel 2 --tweeter-channel 3
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --ported-sub-channel 2 --port-tuning-hz 32 --json > report.json
```

- `[linter]` findings come from `garage_audio.dsp_linter`. `[bounds]` findings are limits of Garage Audio that the linter leaves out or sets wider.
- Exit status: 0 for `PASS` or `WARN`, 1 for `FAIL`, 2 for a wrong argument or a file that cannot be read.
- It reads JSON and plain YAML. Anchors, tags, text blocks and lists over several lines in brackets are refused, never guessed.
- The JSON report has no path, host name or user name of its own, but it quotes your filter and mixer names. Read it before you post it.
- `PASS` is not a permission to play loud: the tool cannot see your drivers, amplifier or wiring.

## Fixtures

| Broken | What is wrong | Fixed |
|---|---|---|
| [01](fixtures/01-boosted-eq-broken.yml) | A +6 dB boost fills a dip | [01](fixtures/01-boosted-eq-fixed.yml) |
| [02](fixtures/02-unsafe-limiter-broken.yml) | The limiter allows +3 dBFS, and the sub has none | [02](fixtures/02-unsafe-limiter-fixed.yml) |
| [03](fixtures/03-biamp-tweeter-broken.yml) | Tweeters without a high-pass, and a shelf with a Q of 1.2 | [03](fixtures/03-biamp-tweeter-fixed.yml) |

They are synthetic examples, not tunings for your room.

## Contribute a fixture

1. Add `NN-name-broken.yml` and `NN-name-fixed.yml` to `fixtures/`. Use placeholders for every device name.
2. Add both to `SCENARIOS` in `doctor.py`, with the exact violations of the broken one, and correct the count in the last line of `--verify`.
3. Run `--verify`, update the transcript in the runbook, and open a [pull request](https://github.com/blankenshipz/garage-audio/pulls).

Symptoms, limits and full transcripts: [troubleshooting and diagnostics runbook](../../docs/TROUBLESHOOTING_AND_DIAGNOSTICS.md).
