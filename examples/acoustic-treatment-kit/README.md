# Acoustic treatment kit: plan before you buy

Three DIY packages, at about $60, $220 and $480, and a script that estimates what each one does to the echo in **your**
garage. Python 3 and a checkout are enough: no hardware, no network, no sound, and it writes no file.

```sh
python3 examples/acoustic-treatment-kit/treatment_planner.py --length-m 6.5 --width-m 6.5 --height-m 2.7
```

Read the [DIY garage acoustic treatment guide](../../docs/DIY_GARAGE_ACOUSTIC_TREATMENT_GUIDE.md) for the packages, the
safety rules and how to read the numbers.

## Options

| Option | Effect |
|---|---|
| `--length-m`, `--width-m`, `--height-m` | Room size in meters. The garage door is in a wall of the given width. Default: 6.5 x 6.5 x 2.7 |
| `--package ID` | Only one package. Default: all three |
| `--list` | The packages with their approximate costs |
| `--emit-dsp` | The cut-only CamillaDSP YAML for `--package`. It does not depend on the room size |
| `--json` | JSON instead of text, not with `--emit-dsp` |
| `--verify` | Check the package data and run the [DSP linter](../../docs/dsp-linter.md) on all three configurations |

Save a configuration outside the repository, then replace both device names in it:

```sh
python3 examples/acoustic-treatment-kit/treatment_planner.py --package workshop-broadband-panels --emit-dsp > ../garage-dsp.yaml
```

Exit status: 0 done, 1 unusable package data or a failed verification, 2 wrong arguments.

## What the numbers are

- [`packages.json`](packages.json) holds approximate planning values, not lab results or quotes. Edit the costs to match
  your local prices.
- RT60 comes from the Sabine and Eyring formulas. Both assume evenly spread sound, which a garage does not have in the bass.
- Flutter-echo risk and cost per millisecond are heuristics for comparing packages.
- The DSP files are starting points for full-range stereo speakers. Only a measurement can tell what your room needs.
