# Hardware sizing kit

Estimate in seconds whether a class of computer fits your garage audio system. `sizing_check.py` needs Python 3.9 or newer and nothing
else: no network, root, Docker or DAC. It reads only `profiles.json`, and does not inspect your computer.

> **Every figure is an estimate, not a measurement.** No machine of any tier was benchmarked. The full stack runs on Linux x86_64 only, so
> **no Raspberry Pi can run it**.

Background: [performance and hardware sizing](../../docs/PERFORMANCE_AND_HARDWARE_SIZING.md) and
[benchmarks and system sizing](../../docs/BENCHMARKS_AND_SYSTEM_SIZING.md).

## Quickstart

Run everything from the root of the checkout.

```console
$ python3 examples/hardware-sizing-kit/sizing_check.py --list-tiers
rpi4_4gb          Raspberry Pi 4 4GB         not for the full stack
rpi5_8gb          Raspberry Pi 5 8GB         not for the full stack
intel_n100_16gb   Intel N100 Mini-PC 16GB    full stack possible, not tested
x86_desktop_16gb  x86 Quad-Core+ Host 16GB   full stack possible, not tested
```

Four channels on an N100, with the full stack:

```console
$ python3 examples/hardware-sizing-kit/sizing_check.py --tier intel_n100_16gb --channels 4 --samplerate 48000
intel_n100_16gb (Intel N100 Mini-PC 16GB): PASS
  workload:  4 ch at 48000 Hz, 8 biquads and 0 FIR taps per channel
  software:  full stack with Music Assistant
  DSP CPU:   3.36 % of one core
  RAM:       2301 MB, operating system included
  USB audio: 6.14 Mbit/s
  try first: chunksize 1024, queuelimit 2, resampler AsyncSinc Balanced (up to 42.7 ms of buffer)
Planning estimates, not measurements. Nothing was played or changed.
```

A Pi 4 with a CamillaDSP that you manage yourself, as JSON:

```console
$ python3 examples/hardware-sizing-kit/sizing_check.py --tier rpi4_4gb --channels 4 --samplerate 48000 --json
{
  "tier": "rpi4_4gb",
  "tier_name": "Raspberry Pi 4 4GB",
  "channels": 4,
  "samplerate": 48000,
  "biquads_per_channel": 8,
  "fir_taps": 0,
  "with_music_assistant": false,
  "estimated_dsp_cpu_percent": 7.1,
  "total_stack_ram_mb": 415,
  "usb_audio_bandwidth_mbps": 6.144,
  "recommended": {
    "chunksize": 1024,
    "queuelimit": 4,
    "resampler": "AsyncSinc Fast"
  },
  "buffer_latency_ms": 85.33,
  "verdict": "PASS",
  "notes": [],
  "basis": "estimate"
}
```

The full stack on a Pi always gets `OVERLOAD`, however small the load is:

```console
$ python3 examples/hardware-sizing-kit/sizing_check.py --tier rpi5_8gb --with-ma
rpi5_8gb (Raspberry Pi 5 8GB): OVERLOAD
  workload:  2 ch at 48000 Hz, 8 biquads and 0 FIR taps per channel
  software:  full stack with Music Assistant
  DSP CPU:   5.01 % of one core
  RAM:       1951 MB, operating system included
  USB audio: 3.07 Mbit/s
  try first: chunksize 1024, queuelimit 4, resampler AsyncSinc Balanced (up to 85.3 ms of buffer)
  - The full stack runs on Linux x86_64 (amd64) only, so it cannot run on this tier.
Planning estimates, not measurements. Nothing was played or changed.
```

## Options

| Option | Values | Default |
|---|---|---|
| `--tier` | An id from `--list-tiers` | Required |
| `--channels` | 2 to 16 output channels | 2 |
| `--samplerate` | 44100, 48000, 88200, 96000, 176400, 192000 | 48000 |
| `--biquads-per-ch` | 0 to 256 | 8 |
| `--fir-taps` | 0 to 1048576, on each channel | 0 |
| `--with-ma` | The full stack: CamillaDSP, Music Assistant, dashboard, agent and MCP | On x86_64 tiers |
| `--no-ma` | Only a CamillaDSP that you manage yourself | On Pi tiers |
| `--json` | One JSON object. Also works with `--list-tiers` | Off |

`--with-ma` and `--no-ma` exclude each other.

## Verdicts

The worst rule wins, and `notes` names each rule that applied.

| Verdict | When | What to do |
|---|---|---|
| `PASS` | None of the rules below applies | Try it, then watch the real load |
| `WARN` | DSP load above 50 % of one core, RAM above 75 %, more channels or a higher rate than suggested for the tier, or the full stack with more than four outputs | Reduce the load, move up a tier, or use your own CamillaDSP configuration |
| `OVERLOAD` | DSP load above 80 % of one core, RAM above 90 %, or the full stack on a Pi | Do not build it like this |

More load never improves a verdict. To compare two tiers, give both the same `--with-ma` or `--no-ma`, because their defaults differ.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | A valid run, **also for `WARN` and `OVERLOAD`**. A script must read `verdict` |
| 2 | Refused arguments: unknown tier, a value out of range, or a missing `--tier` |

## How it estimates

- **CPU** uses the cost assumptions of the [DSP pipeline budget engine](../../docs/dsp-pipeline-budget-engine.md#cpu-estimate), for a stereo
  source. It always includes the recommended resampler, and always counts chunks of 1024 frames. FIR filters count as FFT convolution. The
  result is a share of **one core**, for the DSP alone.
- **RAM** adds the budgets in `profiles.json`, the operating system included, to the buffers and FIR filters.
- **USB** is channels x 4 bytes x sample rate x 8. USB adds overhead.
- **`buffer_latency_ms`** is chunksize x queuelimit / sample rate. FIR filters, the resampler and the DAC add more.

A `PASS` is not a promise that there will be no dropouts. Heat, USB trouble and other programs are not in the model.

## Improve a tier

Ran one of these computers? Read [CONTRIBUTING](../../CONTRIBUTING.md) and open a pull request with your numbers, or
[open an issue](https://github.com/blankenshipz/garage-audio/issues). Remove host names, addresses and serial numbers first.

Run the tests with `python3 -m unittest tests/hardware_sizing_kit.py`.
