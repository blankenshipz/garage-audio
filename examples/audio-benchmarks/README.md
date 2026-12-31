# Audio benchmarks

How long do this project's checks and calculations take on a computer? `run_benchmarks.py` answers that for the
computer you run it on. It opens no audio device and no network connection, and it plays nothing.

The sizing tables that go with it are in [benchmarks and system sizing](../../docs/BENCHMARKS_AND_SYSTEM_SIZING.md).

## Files

| File | What it is |
|---|---|
| `run_benchmarks.py` | The benchmark. Standard library and `garage_audio` only |
| `hardware-tiers.json` | Five host computer tiers. Each figure says `vendor` (with a source URL) or `estimate` |

No machine of any of those tiers was benchmarked, so no figure there says `measured`.

## Run it

You need a checkout and Python 3.13 or newer. Run this in the root of the checkout:

```console
$ python3 examples/audio-benchmarks/run_benchmarks.py --verify
PASS  hardware tiers are valid
PASS  stereo: lint verdict is pass
PASS  stereo: lint fails without the limiter
PASS  stereo: response is finite and repeatable
PASS  2.1: lint verdict is pass
PASS  2.1: lint fails without the limiter
PASS  2.1: response is finite and repeatable
PASS  bi-amp: lint verdict is pass
PASS  bi-amp: lint fails without the limiter
PASS  bi-amp: response is finite and repeatable
PASS  biquad loop is finite and repeatable
PASS  room solve is finite and repeatable
PASS  room solve passes its safety audit
PASS  missing CamillaDSP is reported as skipped
SKIP  CamillaDSP --check: no binary
All checks passed.
```

These lines do not depend on speed, so they must match exactly. With a CamillaDSP binary, the `SKIP` line is
replaced by one `PASS` or `FAIL` line for each profile.

| Command | What it does |
|---|---|
| `run_benchmarks.py` | Time everything and print a report |
| `run_benchmarks.py --quick` | Fewer repeats and a shorter signal |
| `run_benchmarks.py --json` | The same report as JSON. It also works with `--verify` and `--tiers` |
| `run_benchmarks.py --verify` | Check the results. A slow computer never fails it |
| `run_benchmarks.py --camilladsp PATH` | Use this CamillaDSP binary. Without it, the script searches `PATH` |
| `run_benchmarks.py --tiers` | Print the hardware tiers. No benchmark runs |

Exit status: 0 for success. 1 if a check fails, or if CamillaDSP rejects a configuration. 2 for an invalid option.

The script runs the CamillaDSP binary that you name, or the one it finds, with `--version` and `--check` only.
Use a binary that you trust.

## What is timed

| Part | Work |
|---|---|
| build config | Compile the configuration of a profile (stereo, 2.1, bi-amp) |
| lint | Run the [DSP linter](../../docs/dsp-linter.md) on it |
| frequency response | Calculate the response of its filter chains |
| CamillaDSP `--check` | Start the binary and read the configuration. Skipped without a binary |
| biquad loop | Filter a test signal in pure Python |
| subwoofer alignment | Solve a synthetic room with two subs and three seats |

The configurations play to a file, not to a device. The report names the system, the processor architecture and
the Python version. It names no host, user, path or device.

The biquad figure is the speed of Python. It is **not** the load of CamillaDSP while it plays.
