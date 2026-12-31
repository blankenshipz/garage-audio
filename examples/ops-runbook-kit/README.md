# Ops runbook kit

Audit a deployment bundle **before** you install it on the audio host. `ops_preflight.py` needs Python 3 and a checkout of
this repository, and nothing else: no network, root, Docker or DAC. It only reads.

The background and the whole procedure are in the
[self-hosting operations runbook](../../docs/SELF_HOSTING_OPERATIONS_RUNBOOK.md).

## Quickstart

From the root of the checkout:

```sh
python3 examples/ops-runbook-kit/ops_preflight.py --verify
python3 examples/ops-runbook-kit/ops_preflight.py --bundle examples/ops-runbook-kit/bundles/healthy-release
```

The second command prints:

```text
Bundle: healthy-release
[PASS] unit-restart: Restart=no, 0 drop-in(s)
[PASS] play-cap: play_cap_minutes=240, limit 240
[PASS] pins-and-modes: 8 frozen files pinned, 3 installed modes declared
[PASS] device-outputs: outputs [1, 2, 3, 4] of 8 channels
[PASS] dsp-safety: linter verdict pass, 4 outputs
Result: PASS (0 violations, 0 warnings)
```

`--json` prints the same result for a script. Exit status: **0** without violations (warnings are possible), **1** with
violations or a failed `--verify`, **2** for a usage error.

## The example bundles

Both are synthetic. The hashes are those of made-up strings, and the identities belong to no real device.

| Bundle | Expected result |
|---|---|
| [`healthy-release`](bundles/healthy-release) | 0 violations, 0 warnings |
| [`misconfigured-release`](bundles/misconfigured-release) | 9 violations: `Restart=always`, a play cap of 480 minutes, two modes that are too broad, and a CamillaDSP configuration with a boost and a limiter above full scale. **Never install it** |

## Audit your own bundle

Keep it **outside the repository**, because it holds the values of your host.

1. Copy `healthy-release` to a private directory.
2. Replace these files with your candidates:

   | File | What it is |
   |---|---|
   | `audio-boot.json` | Candidate for `/etc/garage-audio/audio-boot.json` |
   | `docker-device.json` | Copy of `/etc/garage-audio/docker-device.json` |
   | `garage-audio-network.service` | The base unit. Put your drop-ins in `garage-audio-network.service.d/*.conf`: they can override `Restart=no`, so they are read too |
   | `camilladsp.yml` | The CamillaDSP configuration to check, as YAML or JSON |
   | `policy.json` | Read only by this kit, see below |

3. Edit `policy.json`, then run `--bundle <dir>`.

### policy.json

**The service does not read this file.** It records what you intend, so that it can be checked:

| Key | Meaning |
|---|---|
| `play_cap_minutes` | The longest playback you plan for, 1 to 240. The worker has its own fixed cap of 4 hours |
| `installed_files` | Owner and mode of each installed file. Git does not keep modes, so they are written down here |
| `speakers` | The options of the [DSP linter](../../docs/dsp-linter.md): `speaker_mode`, `tweeter_channels`, `tweeter_hpf_floor_hz`, `ported_sub_channels`, `port_tuning_hz`. Channels count from 0. An empty list means "none"; a missing key gives a warning |

## What a pass does not prove

- That a hash or an image id is the **right** one. Only the form is checked.
- That the files on the host have the declared modes. Run `sudo python3 scripts/check-host-config --installed` there.
- That the cables match `outputs`, or that your speakers take the level.

Found a gap? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) or a
[pull request](https://github.com/blankenshipz/garage-audio/pulls), without values of your host.
