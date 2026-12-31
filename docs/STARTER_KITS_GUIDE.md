# Garage starter kits guide

Four complete CamillaDSP 4.1 configurations for typical garage systems. Pick the one that matches your speakers, check it in a few
minutes without playing a sound, then adapt a copy to your interface and your room.

Each kit only cuts, has no negative delay, and ends every output with a limiter at -1.0 dBFS. All four pass the project's linter with
no warnings, and CamillaDSP's own check.

> **The kits are starting points, not tuned systems.** Device names, EQ cuts, delays and trims are placeholders. Nobody has measured
> or heard them in your room, and a pass is not permission to play loud.

- [Compare the kits](#compare-the-kits)
- [Pick a kit for your interface](#pick-a-kit-for-your-interface)
- [Check all four kits](#check-all-four-kits)
- [Adapt a kit to your USB DAC](#adapt-a-kit-to-your-usb-dac)
- [Customize after measuring](#customize-after-measuring)
- [Safety](#safety)
- [Try one and share it](#try-one-and-share-it)

## Compare the kits

| | 01 Two-car garage | 02 Woodshop | 03 Home gym | 04 Active bi-amp |
|---|---|---|---|---|
| **Scenario** | Mains and one sealed sub in a concrete garage | Nearfield monitors and one ported sub at a workbench | Mains and two sealed subs on opposite walls | 2-way speakers without passive crossovers |
| **Topology** | 2.1 | 2.1, ported sub | 2.2 | Bi-amp |
| **Playback channels, minimum** | 3 | 3 | 4 | 4 |
| **Output 0** | `main_left` | `monitor_left` | `main_left` | `tweeter_left` |
| **Output 1** | `main_right` | `monitor_right` | `main_right` | `tweeter_right` |
| **Output 2** | `sub` | `sub` | `sub_a` | `woofer_left` |
| **Output 3** | - | - | `sub_b` | `woofer_right` |
| **Crossover (LR4)** | 80 Hz | 80 Hz | 80 Hz | 2200 Hz |
| **Key protection** | 20 Hz subsonic high-pass | 22 Hz subsonic high-pass, for a port tuned to 30 Hz | 20 Hz subsonic high-pass on each sub | 2200 Hz tweeter high-pass, -3 dB tweeter pad |
| **Delay** | Sub 1 ms | Sub 1 ms | Sub A 1 ms, sub B 3 ms | Tweeters 0 ms |
| **Limiter, every output** | -1.0 dBFS | -1.0 dBFS | -1.0 dBFS | -1.0 dBFS |
| **Files** | [README](../examples/garage-starter-kits/01-two-car-garage-2.1/README.md), [YAML](../examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml) | [README](../examples/garage-starter-kits/02-woodshop-nearfield-sub/README.md), [YAML](../examples/garage-starter-kits/02-woodshop-nearfield-sub/camilladsp.yml) | [README](../examples/garage-starter-kits/03-home-gym-dual-sub/README.md), [YAML](../examples/garage-starter-kits/03-home-gym-dual-sub/camilladsp.yml) | [README](../examples/garage-starter-kits/04-active-biamp-2way/README.md), [YAML](../examples/garage-starter-kits/04-active-biamp-2way/camilladsp.yml) |

LR4 is a fourth-order Linkwitz-Riley crossover, 24 dB per octave. All kits take a stereo source. The subs get a mono sum of left and
right at -6.02 dB each, so equal bass in both channels adds up to 0 dB and not +6 dB.

**What each kit is good for:**

- **01:** some bass notes boom at the workbench and others vanish. The crossover takes the low bass off the mains, and cuts tame the
  peaks between hard, parallel walls.
- **02:** podcasts sound boxy at the bench. Two gentle cuts at 250 and 380 Hz clear up voices, and the subsonic high-pass protects
  the ported sub below its tuning.
- **03:** the bass booms at the rack and is gone at the bike. Two subs with their own delay, trim and cut let you even it out across
  the floor.
- **04:** a passive crossover has failed and a 4-channel amplifier is at hand. Each driver gets its own amplifier channel.

## Pick a kit for your interface

Count the **playback** channels that your DAC or interface offers to Linux, not the jacks on the case.

| Playback channels | What fits |
|---|---|
| 2 | Stereo only: use the profile [20-nearfield-workbench](../examples/dsp-profiles/20-nearfield-workbench.yml). These kits need a separate output for each sub or driver, so none of them fits. |
| 3 | Kits 01 and 02. Such interfaces are rare. |
| 4 | All kits. Kits 01 and 02 leave one output unused, and you may have to raise the channel count. |
| More than 4 | All kits, with a raised channel count. For bi-amp plus two subs on 6 outputs, see [active-biamp-dual-sub](guides/starter-dsp-profiles.md#active-biamp-dual-sub). |

**Many multichannel interfaces only open with all their channels.** If yours has 8, raise `playback: channels` **and** the mixer's
`out` to 8 together. Outputs without a mapping stay silent.

Then look at your speakers:

- **Is the sub ported?** Use kit 02 and look up the port tuning. Kits 01 and 03 assume sealed subs.
- **Do your speakers still have their passive crossovers?** Then kit 04 is not for you.

## Check all four kits

Nothing is played and no sound device is opened: both tools only read the files. You need a checkout of this repository, Python 3.13
or newer, and `camilladsp` 4.1. PyYAML is not required: `lint_dsp_config.py` is the YAML front end of `garage_audio.dsp_linter` and
reads the files directly.

**No `camilladsp` on your PATH?** The repository contains the pinned 4.1.3 binary for x86-64 Linux. Extract it, from the root of the
checkout, and use it in this terminal:

```sh
dsp_dir=$(mktemp -d)
tar -xzf vendor/dsp/camilladsp-linux-amd64-v4.1.3.tar.gz -C "$dsp_dir"
PATH="$dsp_dir:$PATH"
```

Then paste this block, also at the root. It runs both tools on every kit, with the options for its topology:

```sh
check_kit() {
  config="examples/garage-starter-kits/$1/camilladsp.yml"
  echo "== $1"
  shift
  python3 examples/dsp-linter/lint_dsp_config.py --config "$config" "$@" | grep -E '^(Verdict|Warning|Violation)'
  camilladsp --check "$config"
}
check_kit 01-two-car-garage-2.1 --speaker-mode 2.1
check_kit 02-woodshop-nearfield-sub --speaker-mode 2.1 --ported-sub-channel sub --port-tuning-hz 30
check_kit 03-home-gym-dual-sub --speaker-mode 2.2
check_kit 04-active-biamp-2way --speaker-mode biamp --tweeter-channel tweeter_left --tweeter-channel tweeter_right
```

Real output, shortened: the `INFO` lines with the version of CamillaDSP are left out.

```text
== 01-two-car-garage-2.1
Verdict: PASS
Config is valid
== 02-woodshop-nearfield-sub
Verdict: PASS
Config is valid
== 03-home-gym-dual-sub
Verdict: PASS
Config is valid
== 04-active-biamp-2way
Verdict: PASS
Config is valid
```

**The options matter.** Without them the linter does not know which output feeds a tweeter or a ported sub, and skips that check. The
full report shows it. This is kit 04, shortened to the verdict and the checks:

```text
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  pass     tweeter_highpass: Every tweeter has a high-pass at 800 Hz or above.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
```

**Run both tools; neither replaces the other.** `camilladsp --check` tells you whether CamillaDSP accepts the file. It also accepts a
boost or a missing limiter, which the linter catches. Neither can see your wiring, or whether your interface supports the format.

## Adapt a kit to your USB DAC

**1. Copy the kit outside the repository**, so your device names are never committed:

```sh
mkdir -p ../my-garage-audio
cp examples/garage-starter-kits/01-two-car-garage-2.1/camilladsp.yml ../my-garage-audio/
```

**2. Replace both device names.** `aplay -l` lists the playback devices and `arecord -l` the capture devices. Put them in place of
`hw:PLAYBACK_PLACEHOLDER` and `hw:CAPTURE_PLACEHOLDER`. Prefer `hw:CARD=<NAME>`, because a card number can change after a restart. Set
`format` and `samplerate` to what the interface supports.

**3. Match the outputs.** CamillaDSP counts from 0, while many cases print numbers from 1: output 2 is often the jack marked 3. These
places belong together:

| Place | Rule |
|---|---|
| `playback: channels` | What the interface needs, and equal to the mixer's `out` |
| Mixer `out` | Equal to `playback: channels` |
| Mixer `labels` | One for each output, in order |
| Mixer `dest` | The output the speaker is connected to |
| Pipeline `channels` | The same output, so that its filters and limiter follow it |

**4. Check your copy** with both tools and the options for its topology.

### Example: move the sub from output 2 to output 3

A 4-channel interface with the sub of kit 01 on the last output. Five lines change:

```diff
   playback:
-    channels: 3
+    channels: 4
 mixers:
   stereo_to_2_1:
     channels:
-      out: 3
+      out: 4
-    labels: [main_left, main_right, sub]
+    labels: [main_left, main_right, unused_2, sub]
     mapping:
-      - dest: 2
+      - dest: 3
 pipeline:
     description: Sealed sub
-    channels: [2]
+    channels: [3]
```

The diff is shortened to the lines around each change. Check the copy:

```sh
python3 examples/dsp-linter/lint_dsp_config.py --config ../my-garage-audio/camilladsp.yml --speaker-mode 2.1
camilladsp --check ../my-garage-audio/camilladsp.yml
```

The linter now reports the sub on output 3, with its limiter and high-pass (shortened):

```text
  Output 3 (sub): peak -1.16 dB at 38.55 Hz, limiter -1 dBFS, high-pass 20 Hz
Verdict: PASS
```

**The easy mistake is to forget the last line.** With the pipeline still at `channels: [2]`, the sub plays full range without its
limiter. `camilladsp --check` still says `Config is valid`; the linter does not (shortened):

```text
  Output 3 (sub): peak +0.00 dB at 1 Hz, limiter missing
Verdict: FAIL
Violation: Output 3 has no limiter.
```

**Keep the labels in sync.** Neither tool notices a wrong or missing label by itself, but `--tweeter-channel tweeter_left` looks up the
output by its label. For more wiring maps, see the [DAC channel mapping guide](guides/dac-channel-mapping-and-routing-guide.md).

## Customize after measuring

1. **Measure** at the listening position. The [measurement walkthrough](guides/measurement-walkthrough.md) shows how.
2. **Replace the EQ cuts** with your own, or remove them. Every gain stays at 0 dB or below. Cut clear peaks; a dip is a
   cancellation, so move the speaker, sub or seat instead of filling it.
3. **Set the delays** between 0 and 20 ms, never negative. If an output arrives too late, delay the others. The linter rejects a
   negative delay, but it does **not** enforce the 20 ms: check that yourself.
4. **Keep `output_limiter` last** in every chain. New filters go before it.
5. **Lint and check again after every edit**, then measure again.

What to set first in each kit:

- **01:** `main_peq_1`, `sub_peq_1` and `sub_peq_2`, then `sub_delay`.
- **02:** `sub_subsonic`, before you play anything: at least 18 Hz **and** at least 0.7 × the port tuning. Pass the real tuning to
  `--port-tuning-hz`.
- **03:** each sub alone, with `sub_a_trim` and `sub_b_trim`; then `sub_a_delay` and `sub_b_delay`; then both together.
- **04:** the crossover frequency, from the data sheets of both drivers. Change `tweeter_highpass` and `woofer_lowpass` together, never
  below 800 Hz. Then set `tweeter_pad` and `tweeter_delay`.

## Safety

- **A pass is not permission to play loud.** It covers the file, not your wiring, amplifiers, speakers or room.
- **Start with every amplifier turned down.** Play quietly and check one output at a time before you raise the level.
- **Mute the amplifiers before you load a changed configuration.** Turn them on last and off first.
- **The limiter only catches peaks.** It does not protect a driver from too much sustained power.
- **Bi-amp: a swapped cable or a wrong channel order can destroy a tweeter at once**, and no filter helps then. Leave the tweeters
  disconnected and check every output with a robust test speaker first. Follow the steps in the
  [README of kit 04](../examples/garage-starter-kits/04-active-biamp-2way/README.md#safety), and repeat them after every change of
  wiring, interface or channel order.

## Try one and share it

1. **Try a kit now.** The [check above](#check-all-four-kits) takes a few minutes and needs no audio hardware.
2. **Star the repository** if it helped: [github.com/blankenshipz/garage-audio](https://github.com/blankenshipz/garage-audio). It helps
   other garage builders find it.
3. **Share your result**, good or bad, in an [issue](https://github.com/blankenshipz/garage-audio/issues). Useful details: the kit,
   room size, speaker and sub types, channel count of the interface, and what the measurement changed.
4. **Contribute a kit.** Is your layout missing? Send a `camilladsp.yml` and a README like those of the four kits as a
   [pull request](https://github.com/blankenshipz/garage-audio/pulls).

Keep device names, serial numbers, host names and IP addresses out of anything you post.

## More

- [Index of the starter kits](../examples/garage-starter-kits/README.md)
- [Starter CamillaDSP profiles](guides/starter-dsp-profiles.md): stereo, 2.1 and bi-amp with two subs
- [CamillaDSP safety linting](guides/camilladsp-safety-linting-guide.md): every rule, and how to fix a failure
- [Subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md)
- [Multi-sub walkthrough](guides/multi-sub-walkthrough.md)
- [Active bi-amp crossover commissioning](guides/active-biamp-crossover-guide.md)
