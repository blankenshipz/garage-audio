# First-hour commissioning kit

`run_commissioning_dry_run.py` checks a commissioning plan before anything is played. It needs Python 3 and this
repository, nothing else. It opens no sound device, uses no network, writes no file and applies nothing.

It is the offline companion of the [first-hour commissioning guide](../../docs/FIRST_HOUR_COMMISSIONING_GUIDE.md).

**A pass does not make your speakers safe.** It says only that the numbers in your plan, and the CamillaDSP
configuration built from them, are inside the bounds below. It cannot see your wiring, which output feeds which driver,
your amplifier gain, the volume controls, or the files on your host.

## Run it

From the repository root:

```sh
python3 examples/first-hour-kit/run_commissioning_dry_run.py --list-presets
python3 examples/first-hour-kit/run_commissioning_dry_run.py --preset 2ch-bookshelf
python3 examples/first-hour-kit/run_commissioning_dry_run.py --preset 2.1-ported-sub --json
python3 examples/first-hour-kit/run_commissioning_dry_run.py --plan my-plan.json
```

| Preset | What it is | Exit status |
| --- | --- | --- |
| `2ch-bookshelf` | Two sealed full-range speakers | 0 |
| `2.1-ported-sub` | Two satellites and a ported subwoofer | 0 |
| `biamp-tweeter-woofer` | Active two-way speakers | 0 |
| `unsafe-commissioning` | Breaks bounds on purpose | 2 |

Exit status 0 means every stage passed. 2 means a stage failed, the plan could not be read, or the arguments were wrong.

The preset numbers (frequencies, port tuning, delays) are examples. Take yours from the data sheets of your drivers and
enclosures.

## The five stages

| Stage | Passes when |
| --- | --- |
| 1. Pins and safety contract | `audio_boot_mode` is `"0600"`, `docker_device_mode` is `"0444"`, `systemd_restart` is `"no"`, `play_cap_minutes` is 1 to 240 |
| 2. Channel identify level | `identify_dbfs` is -20 or lower |
| 3. Measurement sweep level | `sweep_dbfs` is -12 or lower |
| 4. CamillaDSP configuration | `garage_audio.dsp_linter` finds no violation and every bound below holds |
| 5. Rollback manifest | Stages 1 to 4 passed; it gives the SHA-256 of the built configuration |

Stages 1 to 3 check what you wrote in the plan. They do not read the host: check the real files as the guide says.

Bounds of stage 4:

* A hard limiter of -12.0 to -0.1 dBFS is the last filter of every output.
* No processors (so no `Compressor`), no gain filters, and no mixer source above 0 dB. A summed subwoofer takes each
  input at -6.02 dB.
* Equalizers and shelves only cut, from -12 to 0 dB, at most 6 bands per output. A `Peaking` band has Q 0.5 to 10 at
  20 to 1000 Hz. A shelf has Q 0.4 to 0.7071; a `Lowshelf` is at 20 to 500 Hz, a `Highshelf` at 1000 to 16000 Hz, at
  most one of each. On `sub_1` nothing is above 300 Hz and there is no `Highshelf`.
* Crossover corners are the ones the device worker accepts: the `sub_1` low-pass is 40 to 200 Hz, a `low_left` or
  `low_right` low-pass 400 to 8000 Hz, a tweeter high-pass 8000 Hz at most, and a `main_left` or `main_right` high-pass
  in `2.1` 40 to 160 Hz.
* Delays are 0 to 20 ms.
* A tweeter output (`high_left`, `high_right`) has a high-pass of 800 Hz or more. That is a floor, not a
  recommendation: most tweeters need much more.
* A ported enclosure has a high-pass of at least `max(18, 0.75 * port_tuning_hz)` Hz.
* Protective high-passes are not checked against the ranges of the tuning policy (sub 10-40 Hz, mains 20-120 Hz), so a
  plan can pass with a corner that the policy would not accept.
* `sub_1`, `low_left` and `low_right` have a low-pass.

The digest of stage 5 identifies the configuration the dry run built. It is not a backup and not the state of your
device: save a real snapshot as the guide says.

## Your own plan

A plan is one JSON object. Every key shown is needed except `name`; `highpass_hz`, `lowpass_hz` and `eq` are optional
unless a bound above needs them. Unknown keys, repeated keys, `NaN`, `Infinity`, `true` for a number and numbers
written as text are refused.

```json
{
  "schema_version": 1,
  "name": "my-garage",
  "layout": "2.1",
  "sample_rate_hz": 48000,
  "contract": {"audio_boot_mode": "0600", "docker_device_mode": "0444", "systemd_restart": "no",
               "play_cap_minutes": 240},
  "identify_dbfs": -30,
  "sweep_dbfs": -18,
  "limiter_dbfs": -3,
  "outputs": {
    "main_left": {"enclosure": "sealed", "highpass_hz": 80, "delay_ms": 0.5},
    "main_right": {"enclosure": "sealed", "highpass_hz": 80, "delay_ms": 0.5},
    "sub_1": {"enclosure": "ported", "port_tuning_hz": 32, "highpass_hz": 25, "lowpass_hz": 80, "delay_ms": 0,
              "eq": [{"type": "Peaking", "freq": 45, "q": 4, "gain_db": -4}]}
  }
}
```

| `layout` | Outputs, all required, no others |
| --- | --- |
| `stereo` | `main_left`, `main_right` |
| `2.1` | `main_left`, `main_right`, `sub_1` |
| `bi-amp` | `high_left`, `high_right`, `low_left`, `low_right` |

* Every output except a tweeter needs `enclosure`: `"sealed"` or `"ported"`. A ported one also needs `port_tuning_hz`
  (5 to 200). Declaring a ported box as `sealed` removes the subsonic check, and nothing here can detect that.
* `sample_rate_hz` is 44100, 48000, 88200 or 96000.
* `eq` takes up to 6 bands of `Peaking`, `Lowshelf` or `Highshelf`, each with `type`, `freq`, `q` and `gain_db`.
* High-pass and low-pass filters are fourth-order Linkwitz-Riley.

**The device is less protective than this configuration.** The worker's protective sub and mains high-pass is a single
second-order filter, 12 dB per octave, not the 24 dB per octave the kit builds. Below its tuning frequency a ported
driver therefore gets less protection on the device than the kit's configuration suggests: one octave below the corner
the cut is about 12 dB, not about 24 dB.

With `--json`, a passing report also has the built configuration under `config` (a failing one has `null`). Its device
names are placeholders. It is for review: this kit does not install it anywhere, and the Garage Audio device worker
takes its own settings format, not this file.

## Problems

Report them in [Issues](https://github.com/blankenshipz/garage-audio/issues) without host names, addresses or other private
details. See [CONTRIBUTING.md](../../CONTRIBUTING.md).
