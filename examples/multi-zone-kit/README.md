# Multi-zone kit

Several audio zones on one multi-channel USB DAC: three templates, and a script that turns each into a checked CamillaDSP configuration.
**No audio hardware needed.** The script uses only the standard library of Python 3.13 or newer. It writes no file and plays nothing.

## Quick start

From the root of the checkout:

```sh
python3 examples/multi-zone-kit/zone_builder.py --list
python3 examples/multi-zone-kit/zone_builder.py --verify
python3 examples/multi-zone-kit/zone_builder.py --template garage-plus-patio-4ch
python3 examples/multi-zone-kit/zone_builder.py --template garage-plus-patio-4ch --emit-dsp
```

| Template | Zones | DAC channels |
|---|---|---|
| `garage-plus-patio-4ch` | Garage stereo, mono patio | 4 |
| `garage-21-plus-workbench-6ch` | Garage 2.1 with a ported sub, nearfield workbench | 6, one spare |
| `three-zone-shop-patio-shed-8ch` | Garage 2.1 with a ported sub, mono patio, stereo shed | 8, two spare |

| Option | What it does |
|---|---|
| `--list` | Lists the templates |
| `--template NAME` | Chooses one. The default is the first. Alone, it prints the channel map |
| `--emit-dsp` | Prints the CamillaDSP configuration as YAML |
| `--verify` | Builds and checks all templates, whatever `--template` says |
| `--json` | Prints JSON, with any of the above |

**Exit status:** 0 if all is well, 1 if a check fails or `zones.json` cannot be used, 2 for an invalid option or an unknown template.

## Use your own zones

1. Edit [`zones.json`](zones.json): channels, filters, port tuning, trims, delays and limiter ceilings. Channels count from 0.
2. Run `--verify` until it passes. It needs a clean result from the [DSP linter](../../docs/dsp-linter.md), without warnings, and it checks the rules of the kit:

   | Rule | Value |
   |---|---|
   | Subsonic high-pass of a ported sub | At least max(18 Hz, 0.7 × port tuning) |
   | High-pass of an outdoor speaker | At least 60 Hz |
   | Limiter, last on every output | -12 to -0.1 dBFS |
   | Delay | 0 to 20 ms |
   | EQ and trims | Cuts only: EQ -12 to 0 dB, trims -24 to 0 dB |
   | Mono sum | At most -6 dB per source. Use -6.0206: exactly -6 sums to +0.02 dB, which the linter fails unless a later cut covers it |
   | Unused DAC channels | Listed in `spare_channels` |

3. Print the YAML, replace both `hw:` placeholders, and lint the finished file again.

**A pass judges the file, not your wiring or the loudness.** These configurations are for a CamillaDSP that you run yourself, not for the Docker stack, so
no 4-hour play cap protects them. Do the first start with the amplifiers off.

The [multi-zone garage and patio guide](../../docs/MULTI_ZONE_GARAGE_AND_PATIO_GUIDE.md) explains the wiring, the mono patio, quiet nights and agent control.

## Share your setup

Built something with it? [Open an issue](https://github.com/blankenshipz/garage-audio/issues), or send your template as a
[pull request](https://github.com/blankenshipz/garage-audio/pulls). Leave out serial numbers, addresses and host names.
