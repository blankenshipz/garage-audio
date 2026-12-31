# Migration kit: your PEQ, cut-only, in one command

`migrate_peq.py` reads a REW or AutoEQ text export, or miniDSP settings that you typed into a small JSON file. It prints a CamillaDSP 4.1
configuration that only cuts and has a limiter on every output, and says line by line what it changed. It plays nothing, writes no
file and applies nothing.

The full story, with playbooks and complete output, is in the
[migration guide and 15-minute quickstart](../../docs/MIGRATION_AND_15_MIN_QUICKSTART.md).

## Quickstart

You need Python 3.13 or newer and a checkout. Run everything from its root; there is nothing to install.

```sh
python3 examples/migration-kit/migrate_peq.py --verify                 # do the three samples pass?
python3 examples/migration-kit/migrate_peq.py                          # what was changed in them?
python3 examples/migration-kit/migrate_peq.py --input my-export.txt    # and in your own file?
python3 examples/migration-kit/migrate_peq.py --input my-export.txt --emit-dsp > ../my-camilladsp.yml
```

The YAML has **placeholders** for the audio interface (`hw:CARD=Device`). Replace the devices, formats and channel counts, then lint
the file again:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config ../my-camilladsp.yml
```

For a ported sub, add `--ported-sub-channel sub --port-tuning-hz <Fb>`: the linter cannot see the port in the YAML.

## Options

| Option | What it does |
|---|---|
| `--input PATH` | The file to migrate. Without it, the three samples are audited |
| `--format auto\|rew\|minidsp\|autoeq` | Format of the input. `auto` (default) takes JSON for miniDSP, text with a `Preamp:` line for AutoEQ, and other text for REW |
| `--emit-dsp` | Print only the YAML, with the audit as comments at the top. Needs `--input` |
| `--json` | Print a machine-readable report. With `--emit-dsp`, it includes the YAML as `camilladsp_yaml` |
| `--verify` | Migrate and lint the three samples, with one line for each |
| `--help` | Show the options |

**Exit status:** 0 on success, 1 if a file cannot be read or migrated safely, 2 on a usage error.

## Samples

All three are **synthetic**. None is a measurement of a real room or speaker.

| File | What it shows |
|---|---|
| [`rew_garage_21.txt`](samples/rew_garage_21.txt) | REW "Generic" filter settings: narrow bass cuts, and two boosts that are dropped |
| [`minidsp_2x4hd_export.json`](samples/minidsp_2x4hd_export.json) | A 2.1 system: a boosting low shelf, steep high shelves, a positive sub gain, and a ported sub whose subsonic high-pass is too low |
| [`autoeq_bookshelf.txt`](samples/autoeq_bookshelf.txt) | AutoEQ-style text: a preamp that is kept as a trim, two boosts that are dropped, and a steep shelf |

A text export gives the **same** filters to left and right. It has no crossover, so the result is a two-channel configuration, also when
you measured with a sub.

## The miniDSP JSON is typed by hand

**miniDSP software does not export this file, and the tool does not read the files that it saves.** Copy the sample and enter the values
from your screen. Unknown keys are refused, so a typing error cannot drop a setting.

| Key | Value |
|---|---|
| `format`, `version` | `"garage-audio-migration-kit-minidsp"` and `1` |
| `device`, `notes` | Optional text for yourself |
| `outputs` | One entry each for `left` and `right`, and optionally `sub` |

In each output:

| Key | Value |
|---|---|
| `role` | `left`, `right` or `sub` |
| `gain_db`, `delay_ms` | Numbers |
| `high_pass`, `low_pass` | `null`, or `type` (`LR` or `BW`), `slope_db_per_oct` and `freq_hz`. A sub needs a `low_pass`; on left and right it must be `null` |
| `peq` | A list of filters with `type` (`PEAK`, `LOW_SHELF`, `HIGH_SHELF`), `freq_hz`, `gain_db`, `q` and optionally `bypass` |
| `invert` | Optional, `true` or `false` |
| `limiter_dbfs` | Optional. Without it, the limiter is at -1 dBFS |
| `enclosure`, `port_tuning_hz` | Optional, for the sub: `sealed`, or `ported` with the tuning of the port. **State them if the box has a port**: without them there is no subsonic check, only a note |

PEQ on a miniDSP **input** goes into every output that this input feeds. Bi-amp layouts, FIR filters and biquad coefficients are not
supported. For a bi-amp tweeter, see the [other converter](../migrating-from-rew-minidsp/README.md).

## Safety rules

| In the source | In the result |
|---|---|
| A PEQ or shelf above 0 dB | Dropped, so there is no boost |
| A shelf with a Q above 0.7071 | Q 0.7071, because a steeper shelf overshoots |
| A preamp or output gain above 0 dB | 0 dB |
| A preamp or output gain below 0 dB | Kept, but not below -24 dB |
| A delay outside 0 to 20 ms | The nearest limit. Check the alignment again |
| A ported sub with a missing, low or shallow subsonic high-pass | At least max(18 Hz, 0.7 x Fb), 24 dB per octave |
| No limiter | -1 dBFS, as the last step on every output |
| A limiter outside -12 to -0.1 dBFS | The nearest limit |

The finished YAML is read back and checked with [`garage_audio.dsp_linter`](../../docs/dsp-linter.md). One violation or warning, and
you get an error instead of a configuration. A filter that the tool cannot read is also an error; it is never skipped.

**A pass is not permission to play loud.** The linter does not know your drivers, amplifier or room. The YAML is for a CamillaDSP that
you run yourself. The Garage Audio Docker stack builds its own configuration and does not load it: see
[after the migration](../../docs/MIGRATION_AND_15_MIN_QUICKSTART.md#after-the-migration).

## Tell us what happened

Did your export fail, or lose something it should not? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the
smallest file that shows it, without names and notes. A new sample is a welcome
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
