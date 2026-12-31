# Migrating from REW and miniDSP: 5-minute kit

Turn a Room EQ Wizard (REW) "Generic" filter export, or miniDSP 2x4 HD settings that you typed into a small JSON file, into
CamillaDSP 4.1 YAML that only cuts, ends in a limiter and passes the Garage Audio [DSP linter](../../docs/dsp-linter.md).

The full guide is [Migrating from REW and miniDSP](../../docs/MIGRATING_FROM_REW_AND_MINIDSP.md).

**Nothing here plays sound or changes a device.** The examples are synthetic, and the YAML has been checked by the linter only: it has
not been loaded into CamillaDSP or played on speakers.

## Try it

You need a checkout and Python 3.13, and no other packages. Run this from the root of the checkout:

```sh
python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py
```

It converts the three examples and prints what it removed, clamped and added:

| File | What it shows |
|---|---|
| [`01-rew-generic-peq-export.txt`](01-rew-generic-peq-export.txt) | Room-mode cuts, and a +5.5 dB boost at 62 Hz that is removed |
| [`02-minidsp-2x4hd-two-way-garage.json`](02-minidsp-2x4hd-two-way-garage.json) | Left, right and a ported sub (2.1): crossover, delays, PEQ, a boost and a shelf that is too steep |
| [`03-rew-biamp-tweeter-safety-check.txt`](03-rew-biamp-tweeter-safety-check.txt) | A tweeter with a dangerous 500 Hz high-pass, which is raised to 800 Hz |

## Convert your own files

```sh
# Room EQ, the same for left and right. --yaml prints the result.
python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py --rew my-export.txt --yaml

# Tweeters of a bi-amp system: the export needs exactly one high-pass (HP or HPQ).
python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py --rew-tweeter my-tweeter.txt --yaml

# A transcribed miniDSP 2.1 setup, written to an existing directory.
python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py --minidsp my-minidsp.json --output-dir .
```

- `--strict` refuses a file instead of removing or clamping anything.
- `--limiter-db` sets the limiter for REW files, -12 to -0.1 dBFS.
- `--play-cap-min` sets the play cap that is noted for REW files, 1 to 240 minutes.
- The exit status is 0 on success, 1 if a file is refused, and 2 on a usage error. If one file is refused, no file is written.

The YAML has filters, mixers and pipeline, but no `devices`: add the section for your own interface, with a sample rate of 48000 Hz.

## The miniDSP JSON is a transcription

**This JSON is not a miniDSP file.** miniDSP software does not write or load it, and the converter does not read files that miniDSP
software saved. It is a layout made for this kit. Open your settings on the screen, copy the example, and type in the values.

At the top: `format`, `version` and `device` as in the example, `play_cap_min` from 1 to 240, and optional `notes`. Then `outputs`, with
exactly one `left`, one `right` and one `sub`. Every output has all of these keys:

| Key | Value |
|---|---|
| `output` | Number of the miniDSP output, 1 to 4. It is for your reference: CamillaDSP always gets left, right, sub |
| `role` | `left`, `right` or `sub` |
| `gain_db` | Output gain, -24 to 0. Lower all outputs by the same amount if one is above 0 |
| `delay_ms` | 0 to 20 |
| `invert` | `true` or `false` |
| `high_pass`, `low_pass` | `null`, or `type` (`LR` 12, 24 or 48; `BW` 6 to 48), `slope_db_per_oct` and `freq_hz`. Main high-pass 40 to 160 Hz; main low-pass always `null`; sub low-pass required, 40 to 200 Hz |
| `peq` | List of bands with `type` (`PEAK`, `LOW_SHELF`, `HIGH_SHELF`), `freq_hz`, `gain_db`, `q` and `bypass` |
| `limiter_dbfs` | -12 to -0.1. A new peak limiter that you choose, not a copy of a miniDSP compressor |
| `enclosure`, `port_tuning_hz` | Sub only: `sealed`, or `ported` with the tuning of the port |

There is no place for these settings, so handle them yourself:

- **Input PEQ:** add the bands to every output that the input feeds.
- **Routing:** left goes to left, right to right, and the mono sum to the sub. A different matrix does not fit.
- **FIR filters, compressors and custom biquads:** not supported.

An unknown or missing key refuses the file, so a typing error cannot drop a setting.

## What refuses a file

- A cut deeper than -12 dB, a peaking Q outside 0.5 to 10, or more than six peaking cuts per speaker.
- An equaliser other than "Generic", a decimal comma, or a filter type that is not PK, LS, LSC, HS, HSC, HP or HPQ.
- A tweeter export without a high-pass, or with one above 8000 Hz.
- A ported sub without a high enough subsonic high-pass for its port.
- Any warning from the linter about the finished YAML.
