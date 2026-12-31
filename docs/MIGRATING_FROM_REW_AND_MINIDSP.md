# Migrating from REW and miniDSP

You have speakers tuned with [Room EQ Wizard](https://www.roomeqwizard.com/) (REW), perhaps through a miniDSP 2x4 HD, and want to try
Garage Audio. This page takes your filters along and leaves the dangerous parts behind. The first run takes about five minutes and
needs only a checkout and Python 3.13.

| You have | Go to |
|---|---|
| Five minutes | [Try it](#try-it) |
| A REW filter export | [From a REW export](#from-a-rew-export) |
| A miniDSP 2x4 HD | [From a miniDSP 2x4 HD](#from-a-minidsp-2x4-hd) |
| A boost that disappeared | [Why boosts are removed](#why-boosts-are-removed) |
| A tweeter crossover that moved | [Why a tweeter needs 800 Hz or more](#why-a-tweeter-needs-800-hz-or-more) |

> **Status:** Garage Audio is an early project with one reference installation. Subs, bi-amp and the limiter are tested in software only;
> see the [status table](../README.md#status). The YAML from this kit has passed the linter, but it has not been loaded into CamillaDSP
> or played on speakers.

## Why add Garage Audio

**You do not have to give anything up.** REW stays your measuring program, and a miniDSP that works can stay where it is. If you want a
box that runs without a computer, [it is the better choice](guides/comparing-garage-audio.md#rew-with-a-minidsp).

| Reason | What it means in practice |
|---|---|
| **Room to grow** | CamillaDSP on Linux has no fixed number of biquad or FIR stages. The limits are your CPU, the latency you accept and the outputs of your interface |
| **Speaker protection in code** | EQ only cuts, every output ends in a limiter, and a bi-amp tweeter needs a high-pass. The Garage Audio worker checks this again before it opens the DAC |
| **An agent can operate it** | Typed [MCP tools](guides/mcp.md) with fixed limits, instead of clicking through a plugin. The limits hold for the agent too |
| **No proprietary dongle** | Open-source software, text files you can compare and keep in Git, and an audio interface of your choice |

**The freedom and the protection are not in the same place.** A CamillaDSP that you run yourself takes any number of filters, and you look
after its safety. Garage Audio's own Docker stack is stricter: at most four outputs, at most six EQ cuts and two shelves per
speaker, and no FIR. Only the [supported stack](guides/safety-invariants.md) enforces the limits while music plays.

## Try it

Run this from the root of the checkout. It plays nothing and applies nothing:

```sh
python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py
```

This is the complete output:

```text
Garage Audio migration check: nothing is played or applied.

01-rew-generic-peq-export.txt
  Before FAIL  4 violations, 2 warnings, highest level +4.42 dB
    REMOVED  Peaking 62 Hz: +5.5 dB is a boost; EQ is cut-only
    ADDED    a limiter as the last step: -1 dBFS
    KEPT     4 EQ cuts; 1 switched off and skipped
  After  PASS  0 violations, 0 warnings, highest level +0.00 dB

02-minidsp-2x4hd-two-way-garage.json
  Before FAIL  3 violations, 2 warnings, highest level -1.94 dB
    CLAMPED  left: Highshelf 8000 Hz: shelf Q 0.9 -> 0.7071; a steeper shelf overshoots
    REMOVED  sub: Peaking 34 Hz: +3 dB is a boost; EQ is cut-only
    ADDED    a limiter as the last step: left -1, right -1, sub -3 dBFS
    KEPT     4 EQ cuts; 1 switched off and skipped
  After  PASS  0 violations, 0 warnings, highest level -2.00 dB

03-rew-biamp-tweeter-safety-check.txt
  Before FAIL  6 violations, 0 warnings, highest level +0.00 dB
    CLAMPED  tweeter high-pass 500 -> 800 Hz; 800 Hz is the floor for a tweeter
    ADDED    LR4 slopes at 800 Hz: tweeter high-pass, woofer low-pass
    ADDED    a limiter as the last step: -1 dBFS
    KEPT     3 EQ cuts; 0 switched off and skipped
  After  PASS  0 violations, 0 warnings, highest level +0.00 dB

3 of 3 files converted; every YAML passed the DSP linter with 0 warnings.
Use --yaml to print the YAML, or --output-dir DIR to write it.
```

How to read it:

- **Before** is the linter's verdict on the settings as they were. None of them had a limiter, so all three fail.
- **REMOVED** and **CLAMPED** are changes to your tuning. Read each one. **ADDED** is protection that was not there.
- **After** is the verdict on the finished YAML, which is read back from the text first. A single warning refuses the file.
- **Highest level** is the highest gain at any frequency. In the first file, the boost would have put it at +4.42 dB.

In the second file, the 3 dB boost does not show in the level, because the output gain hides it. The linter warns about it anyway: that
headroom is gone as soon as somebody raises the gain.

## From a REW export

1. **Match the filters for cuts.** In the EQ window of REW, choose the equaliser **Generic**, and set the maximum boost to 0 dB. Allow at
   most six filters. [Import EQ from REW](guides/rew-and-autoeq-interop.md#from-rew) has more about the settings.
2. **Export the filter settings as text.** Do not use the export of the measurement, the `.req` file or biquad coefficients.
   Coefficients belong to one sample rate, and the converter refuses them.
3. **Convert it.** This applies the same EQ to left and right:

   ```sh
   python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py --rew my-export.txt --yaml
   ```

4. **Read the audit.** If a boost was removed, the result is not what REW predicted. Match again without boosts, or accept the dip.
5. **Continue with [after the conversion](#after-the-conversion).**

For the tweeters of a bi-amp system, use `--rew-tweeter` instead. The file needs exactly one high-pass. The converter writes a layout
with four outputs, puts the EQ on the tweeters only, and uses LR4 slopes for both drivers at the same frequency, whatever slope
the export had. Check level, delay and polarity again after that.

## From a miniDSP 2x4 HD

**The converter does not read files saved by miniDSP software.** You type your settings into a small JSON file, which is a layout made for
this kit. For a 2.1 setup that is about ten values per output.

1. **Keep a way back.** Save your configuration in the miniDSP software, and take screenshots of every page.
2. **Copy the example** [`02-minidsp-2x4hd-two-way-garage.json`](../examples/migrating-from-rew-minidsp/02-minidsp-2x4hd-two-way-garage.json)
   and replace the values:

   | On the miniDSP screen | In the JSON |
   |---|---|
   | Output gain, delay and inverted polarity | `gain_db`, `delay_ms`, `invert` |
   | Crossover type, slope and frequency | `high_pass` and `low_pass` with `type`, `slope_db_per_oct`, `freq_hz` |
   | PEQ band: type, frequency, gain, Q, bypass | One entry in `peq` |
   | PEQ on an input | An entry in `peq` of every output that this input feeds |
   | Compressor | Not taken over. Choose a peak limiter with `limiter_dbfs` |

   The [README of the kit](../examples/migrating-from-rew-minidsp/README.md#the-minidsp-json-is-a-transcription) lists every key and range.
3. **Convert it:**

   ```sh
   python3 examples/migrating-from-rew-minidsp/convert_rew_to_camilladsp.py --minidsp my-minidsp.json --yaml
   ```

4. **Do not process twice.** If the miniDSP stays in the signal path, set its crossover, EQ and delays to neutral first. For a bi-amp
   system, keep a protective high-pass on the tweeters until the new one has been checked.

FIR filters, custom biquads, bi-amp and other routing are not covered by the JSON.

## Three typical cases

| You have | What to do | What to watch |
|---|---|---|
| **Two speakers and a REW export with boosts** | `--rew`. The cuts stay, the boosts go | A dip that is left is often a cancellation. Try moving the speaker or the seat |
| **Two speakers and a sub on a 2x4 HD** | Type in the settings, then `--minidsp` | You need an interface with three outputs. A ported sub needs its subsonic high-pass |
| **Bi-amped speakers with a low crossover** | `--rew-tweeter`. A corner below 800 Hz is raised | 800 Hz is a floor, not a recommendation. Take the crossover from the data sheet of the tweeter |

## Why boosts are removed

REW can propose a boost to fill a dip. Garage Audio removes every EQ gain above 0 dB, for three reasons:

- **It costs power.** +5.5 dB needs about 3.5 times the amplifier power at that frequency, and more cone movement in the bass, where a
  driver has the least to spare.
- **It often does not help.** Where a reflection cancels the direct sound, more level also makes the reflection louder. The dip stays.
- **It clips.** Music that is already near 0 dBFS has no room for a boost. The limiter then works all the time.

Shelves have a related limit: above a Q of 0.7071 they overshoot, so even a shelf that cuts boosts a little next to its corner. The
converter lowers such a Q to 0.7071.

To make a weak range relatively louder, cut what is around it and turn up the volume.
[What to do instead of a boost](guides/rew-and-autoeq-interop.md#what-to-do-instead-of-a-boost) has more ideas.

## Why a tweeter needs 800 Hz or more

In a bi-amp system, the amplifier is wired straight to the tweeter. No passive crossover is left to hold back the bass, so the high-pass
in the DSP is what protects it. Below its range, a tweeter moves too far and heats up without getting much louder. It can fail
within seconds.

- **No high-pass:** the file is refused. The converter does not guess a crossover.
- **Below 800 Hz:** it is raised to 800 Hz, and the audit says so. With `--strict`, the file is refused.
- **On the supported stack:** the worker refuses to open the DAC for a bi-amp layout without such a high-pass.

**800 Hz is still too low for many tweeters.** Many dome tweeters need 2000 Hz or more. Use the data sheet, and read the
[bi-amp recipe](recipes/bi-amp.md) before you connect one.

## After the conversion

The YAML can be used in two ways:

- **In a CamillaDSP that you run yourself.** Add the `devices` section for your interface, with 48000 Hz, and run
  `camilladsp --check <file>`. Lint it again [as JSON](dsp-linter.md) after every edit. The play cap in the comment is only a
  reminder there: CamillaDSP does not stop by itself.
- **On the Garage Audio stack.** Do not load the YAML; the worker builds its own configuration. Give it the
  [cuts through its tools](guides/rew-and-autoeq-interop.md#use-the-cuts-in-garage-audio-itself), which have tighter ranges. It enforces the
  limiter, the tweeter high-pass and a play cap of 240 minutes. The full stack is a
  [porting job](guides/quickstart.md#path-3-the-full-audio-stack-is-a-porting-job) today.

Before the first sound, in both cases:

1. Do the [pre-power-on checklist](guides/hardware-wiring-and-safety.md#pre-power-on-checklist).
2. Turn the amplifiers down, and check every output with the tweeters disconnected.
3. Measure again with REW, and compare with your old measurement.

## Help the next person

This kit was built with synthetic files, so real ones are the most useful thing you can bring:

- **Something was refused or converted wrongly?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the smallest
  export that shows it. Remove names and notes first.
- **It worked on your hardware?** [Tell us in an issue](https://github.com/blankenshipz/garage-audio/issues) which interface and layout you
  used. The project has very few such reports.
- **You want another layout or DSP box?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls), with a small example
  file. [CONTRIBUTING.md](../CONTRIBUTING.md) says how.

If this saved you an evening, a star on the repository helps other REW and miniDSP users to find it.
