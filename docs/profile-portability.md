# Profile portability

You tuned the garage: crossover, delays, limiters, a few cuts for the room. Then the DAC dies, you buy a smaller one, or somebody on GitHub
asks for your settings. This tool turns a profile into a **portable bundle**: one JSON file without the private data of your host, which can be
moved to the channels of another DAC and is checked against every hard speaker-safety limit on the way. The code is in
`garage_audio/profile_portability.py` (standard library only).

It is read-only. It opens no audio device, uses no network and writes no file; it prints to the terminal, and you redirect the output if you want to
keep it. Every report says `"applied": false` and `"live_sound_changed": false`.

This is not the same as [profile bundles](profile-bundles.md), which move the stored scenes, snapshots and room profiles between two Garage Audio
installations. Use this page when the **DAC or its channels differ**, or when the file is to be **public**.

## Quick start

Run the commands from the root of the checkout.

```sh
python3 -m garage_audio.profile_portability --list-presets                      # the built-in examples
python3 -m garage_audio.profile_portability --preset remap_21_8ch_to_4ch        # run one of them
python3 -m garage_audio.profile_portability --export my-garage.json             # check and clean your profile
python3 -m garage_audio.profile_portability --export my-garage.json --json > export.json
python3 -m garage_audio.profile_portability --import export.json --target-channels 4
```

| Option | Use |
|---|---|
| `--list-presets`, `--preset NAME`, `--all` | List the examples, run one, run all |
| `--export JSON` | Clean and check a profile |
| `--import JSON` | Verify a bundle and move it to a DAC. Accepts a bundle, or the `--json` output of `--export` or of an earlier `--import` |
| `--target-channels N` | Output channels of the new DAC (default: those of the source DAC) |
| `--target-rate HZ` | Sample rate of the new DAC (default: that of the bundle) |
| `--channel-map MAP` | `role=channel,...` or a JSON object, counted from 0 (default: automatic) |
| `--json` | The complete report, with the bundle in `bundle` or `remapped_bundle` |
| `--emit-markdown` | The report as Markdown, for an issue or a pull request |

The three options for the target need `--import`.

```sh
python3 -m garage_audio.profile_portability --list-presets; echo "exit $?"
```

```text
remap_21_8ch_to_4ch           PASS  2.1 profile from channels 3 to 5 of an 8-channel DAC onto a 4-channel DAC
remap_biamp_6ch_to_6ch        PASS  Bi-amp profile onto other channels of a 6-channel DAC
export_sanitize_host_data     PASS  Export that removes addresses, paths, names, serials and tokens
resample_48k_to_96k           WARN  48 kHz profile onto a DAC at 96 kHz
tampered_manifest             FAIL  A filter was changed after the export
biamp_onto_2ch_dac            FAIL  Four bi-amp channels onto a stereo DAC
channel_collision             FAIL  A channel map that puts two roles on one output
unsafe_boost_limiter_tweeter  FAIL  A boost, a limiter at 0 dBFS and a tweeter without its high-pass
exit 0
```

## Three common jobs

### Back up a profile

A profile is a JSON file that you write from your settings. This one is a 2.1 system on an 8-channel DAC, saved as `my-garage.json`. It still has
an address and a home path in it:

```json
{
  "name": "Garage 2.1",
  "layout": "2.1",
  "source_dac": {"model": "8-channel USB interface", "channels": 8, "sample_rate_hz": 48000},
  "sample_rate_hz": 48000,
  "channels": {
    "left_main": {"index": 3, "limiter_dbfs": -1.0, "trim_db": -1.5, "delay_ms": 2.1, "highpass_hz": 80},
    "right_main": {"index": 4, "limiter_dbfs": -1.0, "trim_db": -1.0, "delay_ms": 1.8, "highpass_hz": 80},
    "subwoofer": {"index": 5, "limiter_dbfs": -3.0, "trim_db": -3.0, "lowpass_hz": 80}
  },
  "filters": {"subwoofer": [{"type": "Peaking", "freq_hz": 47, "q": 5, "gain_db": -6}]},
  "protection": {"subwoofer": {"enclosure": "ported", "port_tune_hz": 32, "subsonic_hpf_hz": 25}},
  "scenes": [{"name": "Workbench", "trim_db": -6, "duration_min": 120}],
  "play_cap_min": 240,
  "systemd": {"Restart": "no"},
  "host_ip": "192.0.2.10",
  "notes": "Files are in /home/audio-operator/garage-audio."
}
```

```sh
python3 -m garage_audio.profile_portability --export my-garage.json; echo "exit $?"
```

```text
Portable profile export: PASS
  Manifest SHA-256  76320702715b62cf5205b4409cbf4e16ea29e4eddd94a4abd08c3af765dcf5eb
  Removed           2 (home_path 1, ip_address 1)
Checks:
  [PASS] SANITIZED: No host data is left; 2 fields or passages were removed.
  [PASS] CHANNELS_OK: 3 channels with known roles.
  [PASS] LIMITERS_OK: Every channel has a limiter from -12.0 to -0.1 dBFS.
  [PASS] DELAYS_OK: All delays are from 0.0 to 20.0 ms.
  [PASS] CUT_ONLY_OK: No EQ gain or trim is above 0.0 dB.
  [PASS] FILTERS_OK: All filters and crossover corners are valid at both sample rates.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at or above 24 Hz.
  [PASS] PLAY_CAP_OK: Playback ends within 240 minutes.
  [PASS] RESTART_POLICY_OK: Restart=no.
Use --json for the bundle itself.
Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters first, at a low level with the amplifiers turned down before you use a remapped profile.
exit 0
```

Add `--json > export.json` to keep the bundle. An export cleans, but it does not repair: an unsafe profile gives a FAIL and exit status 1, and the
JSON still contains the bundle, which every import then refuses. Keep the original too, because what was removed cannot be restored from a bundle.

### Move to another DAC

From the 8-channel DAC to one with 4 channels, with the subwoofer on the last output:

```sh
python3 -m garage_audio.profile_portability --import export.json --target-channels 4 --channel-map left_main=0,right_main=1,subwoofer=3; echo "exit $?"
```

```text
Portable profile import: PASS
  Target DAC        not named, 4 channels, 48000 Hz
  Manifest          verified
  Channel map       explicit
  Resampling        not needed
  left_main         channel 3 -> 0
  right_main        channel 4 -> 1
  subwoofer         channel 5 -> 3
Checks:
  [PASS] MANIFEST_OK: The SHA-256 digest matches.
  [PASS] SANITIZED: The bundle holds no host data.
  [PASS] CHANNELS_OK: 3 channels with known roles.
  [PASS] LIMITERS_OK: Every channel has a limiter from -12.0 to -0.1 dBFS.
  [PASS] DELAYS_OK: All delays are from 0.0 to 20.0 ms.
  [PASS] CUT_ONLY_OK: No EQ gain or trim is above 0.0 dB.
  [PASS] FILTERS_OK: All filters and crossover corners are valid at both sample rates.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at or above 24 Hz.
  [PASS] PLAY_CAP_OK: Playback ends within 240 minutes.
  [PASS] RESTART_POLICY_OK: Restart=no.
  [PASS] REMAP_OK: Every role has a channel of its own on the target DAC.
  [PASS] SAMPLE_RATE_OK: Both run at 48000 Hz.
Use --json for the bundle itself.
Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters first, at a low level with the amplifiers turned down before you use a remapped profile.
exit 0
```

With `--json`, `remapped_bundle` is the new bundle with its own digest. After any FAIL it is `null`.

The tool stops there on purpose. Nothing in Garage Audio loads this file directly, so enter the values in your
[audio configuration](audio-configuration.md) and add 1 to every channel for its `outputs` ([why](#channels-count-from-0-here)). Then follow the
[DAC channel mapping guide](guides/dac-channel-mapping-and-routing-guide.md) with **the amplifiers off or turned down and the tweeters
disconnected** until each output is confirmed. A correct map on paper does not show a swapped cable.

### Share a profile on GitHub

1. Export with `--json` and look at **Removed** in the text report. Does the count fit what you know is in the profile?
2. Read every name, description and note in the bundle. [Free text has limits](#engine-limits) that no pattern can fix.
3. Publish `export.json`, never the original profile.
4. Add the report from `--emit-markdown`, so readers see the checks and the channels.

Who downloads it runs `--import` with their own channel count. Room EQ belongs to one room: treat a shared profile as a starting point and
[measure again](measurement-workflow.md).

## What the export removes

| Kind | Examples of what is found |
|---|---|
| Addresses | IPv4, IPv6 and MAC addresses |
| Host names | Tailnet names, `.local`, `.lan`, `.internal` and `.home.arpa` names |
| People | Fields such as `username` or `email`, mail addresses, `user@host` logins |
| Paths | Home directories on Linux, macOS and Windows, `/root`, mounts below `/media` |
| Devices | `/dev/...`, ALSA `hw:` names, serial numbers, UUIDs |
| Secrets | Passwords, bearer tokens, JWTs, well-known API key formats, long random strings |

- **A field with such a name is dropped**, whatever it holds. A match **inside a text** becomes a mark such as `[redacted-ipv4]`.
- **Values from host fields are searched for everywhere.** If `username` is `audio_operator`, that name is also masked in the notes.
- **Unknown fields** are cleaned and kept in `metadata.extra` for reading. They are never applied, and the report warns with `FIELDS_NOT_APPLIED`.
- **The result is checked again.** `assert_bundle_sanitized()` searches the finished bundle and raises if anything is left. An import does the same check
  and fails with `HOST_DATA_LEAK`. Messages give the place and the kind, never the value.

This preset has all of it, with documentation addresses:

```sh
python3 -m garage_audio.profile_portability --preset export_sanitize_host_data; echo "exit $?"
```

```text
Portable profile export: PASS (preset export_sanitize_host_data)
  Manifest SHA-256  15c1d1d97b4f000a6e625211f19ca2e9e7f5d862ff7d5c02481348b462e2acd2
  Removed           13 (home_path 2, ip_address 1, ipv4 1, ipv6 1, known_value 1, mac_address 1, serial 2, tailnet_host 2, token 1, username 1)
Checks:
  [PASS] SANITIZED: No host data is left; 13 fields or passages were removed.
  [PASS] CHANNELS_OK: 3 channels with known roles.
  [PASS] LIMITERS_OK: Every channel has a limiter from -12.0 to -0.1 dBFS.
  [PASS] DELAYS_OK: All delays are from 0.0 to 20.0 ms.
  [PASS] CUT_ONLY_OK: No EQ gain or trim is above 0.0 dB.
  [PASS] FILTERS_OK: All filters and crossover corners are valid at both sample rates.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at or above 24 Hz.
  [PASS] PLAY_CAP_OK: Playback ends within 240 minutes.
  [PASS] RESTART_POLICY_OK: Restart=no.
Use --json for the bundle itself.
Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters first, at a low level with the amplifiers turned down before you use a remapped profile.
exit 0
```

## The integrity manifest

`manifest_sha256` is a SHA-256 over everything else in the bundle, written as JSON with sorted keys and no spaces. Indentation and key order do not
matter, but any changed value does.

**The digest catches damage and edits. It does not make a bundle safe.** Whoever changes a bundle on purpose can compute a new digest. That is why
an import never trusts a limit because the digest matches: it checks **every hard speaker-safety limit again**, each time. A bundle with a perfect digest and a boost
of 4 dB is refused.

Do not repair a `MANIFEST_MISMATCH` by hand. Get the file again, or change your source profile and export it once more.

## Moving channels

### Channels count from 0 here

| Where | First output | Example: third output |
|---|---|---|
| `index` in a bundle, `--channel-map`, CamillaDSP | 0 | 2 |
| `outputs` in the Garage Audio configuration, most labels on a DAC | 1 | 3 |

**`outputs` = bundle channel + 1.** Being off by one can put a subwoofer signal on a tweeter, so check this first.

### Automatic or explicit

- **Without `--channel-map`** the source channels are kept if the new DAC has them all (`preserved`). Otherwise the roles fill it from channel 0
  (`packed`) in this order: `left_main`, `right_main`, `subwoofer`, `left_tweeter`, `right_tweeter`, `zone2_left`, `zone2_right`.
- **With `--channel-map`** (`explicit`) every role of the bundle needs a channel. Prefer this for bi-amp systems, and write down what is wired where.

### What is refused

| Finding | Reason |
|---|---|
| `INSUFFICIENT_CHANNELS` | The DAC has fewer channels than the bundle has roles. Nothing is mixed together or left out |
| `CHANNEL_COLLISION` | Two roles on one output |
| `CHANNEL_OUT_OF_RANGE` | The output does not exist on the DAC |
| `ROLE_UNMAPPED`, `MAP_ROLE_UNKNOWN` | The map misses a role, or names one that the bundle does not have |
| `TWEETER_CHANNEL_REFUSED` | No high-pass `>= 800.0 Hz` is stated for this tweeter. If one is stated for the channel and one in the crossover, both must be high enough |

### Bi-amp, 6 to 6 channels

The new amplifier rack is wired to outputs 3 to 6, which are channels 2 to 5:

```sh
python3 -m garage_audio.profile_portability --preset remap_biamp_6ch_to_6ch; echo "exit $?"
```

```text
Portable profile import: PASS (preset remap_biamp_6ch_to_6ch)
  Target DAC        6-channel USB DAC, 6 channels, 48000 Hz
  Manifest          verified
  Channel map       explicit
  Resampling        not needed
  left_main         channel 0 -> 2
  right_main        channel 1 -> 3
  left_tweeter      channel 2 -> 4
  right_tweeter     channel 3 -> 5
Checks:
  [PASS] MANIFEST_OK: The SHA-256 digest matches.
  [PASS] SANITIZED: The bundle holds no host data.
  [PASS] CHANNELS_OK: 4 channels with known roles.
  [PASS] LIMITERS_OK: Every channel has a limiter from -12.0 to -0.1 dBFS.
  [PASS] DELAYS_OK: All delays are from 0.0 to 20.0 ms.
  [PASS] CUT_ONLY_OK: No EQ gain or trim is above 0.0 dB.
  [PASS] TWEETER_HPF_OK: Every tweeter has a high-pass at or above 800.0 Hz.
  [PASS] FILTERS_OK: All filters and crossover corners are valid at both sample rates.
  [PASS] PLAY_CAP_OK: Playback ends within 240 minutes.
  [PASS] RESTART_POLICY_OK: Restart=no.
  [PASS] REMAP_OK: Every role has a channel of its own on the target DAC.
  [PASS] SAMPLE_RATE_OK: Both run at 48000 Hz.
Use --json for the bundle itself.
Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters first, at a low level with the amplifiers turned down before you use a remapped profile.
exit 0
```

### 48 kHz to 96 kHz

Frequencies, Q, gains and delays in ms hold at every rate. Biquad **coefficients** do not, so a new rate is a WARN with instructions. A filter at or above
half of the lower rate fails.

```sh
python3 -m garage_audio.profile_portability --preset resample_48k_to_96k; echo "exit $?"
```

```text
Portable profile import: WARN (preset resample_48k_to_96k)
  Target DAC        4-channel USB DAC, 4 channels, 96000 Hz
  Manifest          verified
  Channel map       packed
  Resampling        48000 to 96000 Hz
  left_main         channel 3 -> 0
  right_main        channel 4 -> 1
  subwoofer         channel 5 -> 2
Checks:
  [PASS] MANIFEST_OK: The SHA-256 digest matches.
  [PASS] SANITIZED: The bundle holds no host data.
  [PASS] CHANNELS_OK: 3 channels with known roles.
  [PASS] LIMITERS_OK: Every channel has a limiter from -12.0 to -0.1 dBFS.
  [PASS] DELAYS_OK: All delays are from 0.0 to 20.0 ms.
  [PASS] CUT_ONLY_OK: No EQ gain or trim is above 0.0 dB.
  [PASS] FILTERS_OK: All filters and crossover corners are valid at both sample rates.
  [PASS] SUBSONIC_OK: The subsonic high-pass is at or above 24 Hz.
  [PASS] PLAY_CAP_OK: Playback ends within 240 minutes.
  [PASS] RESTART_POLICY_OK: Restart=no.
  [PASS] REMAP_OK: Every role has a channel of its own on the target DAC.
  [WARN] RESAMPLE_REQUIRED: The bundle was made at 48000 Hz and the target runs at 96000 Hz. Recompute the biquad coefficients at the rate of the pipeline from the frequencies, Q and gains; never copy coefficients. If the pipeline stays at 48000 Hz, use an asynchronous resampler in CamillaDSP (AsyncSinc) to the target rate.
Use --json for the bundle itself.
Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters first, at a low level with the amplifiers turned down before you use a remapped profile.
exit 0
```

More on rates is in the [sample rate advisor](sample-rate-advisor.md).

## Hard speaker-safety limits

Every import checks all of them again. A value that is missing where it is required, is not a finite number or is a bool counts as a failure.

| What | Limit | Finding |
|---|---|---|
| EQ gains, channel trims, scene trims | `<= 0.0 dB`, cut-only, with `assert_cut_only()` | `NOT_CUT_ONLY` |
| Q of a shelf | `0.1` to `0.7072`. A steeper shelf overshoots next to its corner, which is a hidden boost | `FILTER_INVALID` |
| Q of a peaking filter | `0.1` to `20.0` | `FILTER_INVALID` |
| Limiter, required on every channel | `-12.0` to `-0.1 dBFS`. A global limiter does not replace it | `LIMITER_MISSING`, `LIMITER_OUT_OF_RANGE` |
| Tweeter high-pass, required | `>= 800.0 Hz` | `TWEETER_HPF_MISSING`, `TWEETER_HPF_LOW` |
| Subsonic high-pass of a ported subwoofer, required | `>= 0.75 * port_tune_hz` and `>= 18.0 Hz`. A stated port tuning counts as ported, even next to `sealed` | `SUBSONIC_HPF_MISSING`, `SUBSONIC_HPF_LOW` |
| Delay | `0.0` to `20.0 ms` | `DELAY_OUT_OF_RANGE` |
| Play cap, required, and the duration of a scene | Above 0 and `<= 240 min` (4 hours) | `PLAY_CAP_INVALID` |
| systemd policy, required | `Restart=no`, so that nothing starts to play again after a fault | `RESTART_POLICY_UNSAFE` |
| Filter and crossover frequencies, the subsonic corner | Above 0 and below half of the lower sample rate | `FREQUENCY_INVALID` |
| Fields in the settings that this version does not know | Refused, because their safety cannot be checked | `UNKNOWN_FIELD` |

If the subwoofer enclosure is not stated, or a ported one has no tuning, the report warns with `SUBSONIC_UNVERIFIED`. Take that seriously:
below its tuning a ported woofer is unloaded. See [subwoofer enclosures and subsonic protection](guides/subwoofer-enclosure-and-subsonic-protection.md)
and the [active bi-amp guide](guides/active-biamp-crossover-guide.md) for tweeters.

This is a refusal. The digest is fine, the settings are not:

```sh
python3 -m garage_audio.profile_portability --preset unsafe_boost_limiter_tweeter; echo "exit $?"
```

```text
Portable profile import: FAIL (preset unsafe_boost_limiter_tweeter)
  Target DAC        6-channel USB DAC, 6 channels, 48000 Hz
  Manifest          verified
  Channel map       preserved
  Resampling        not needed
  left_main         channel 0 -> 0
  right_main        channel 1 -> 1
  left_tweeter      channel 2 -> 2
  right_tweeter     channel 3 -> 3
Checks:
  [PASS] MANIFEST_OK: The SHA-256 digest matches.
  [PASS] SANITIZED: The bundle holds no host data.
  [PASS] CHANNELS_OK: 4 channels with known roles.
  [FAIL] LIMITER_OUT_OF_RANGE: channels.left_main.limiter_dbfs must be from -12.0 to -0.1 dBFS; is 0.0.
  [PASS] DELAYS_OK: All delays are from 0.0 to 20.0 ms.
  [FAIL] NOT_CUT_ONLY: filters.left_main[0].gain_db must be a finite number at or below 0.0 dB; is 4.0.
  [FAIL] TWEETER_HPF_MISSING: left_tweeter needs a high-pass at or above 800.0 Hz; stated: none.
  [PASS] FILTERS_OK: All filters and crossover corners are valid at both sample rates.
  [PASS] PLAY_CAP_OK: Playback ends within 240 minutes.
  [PASS] RESTART_POLICY_OK: Restart=no.
  [FAIL] TWEETER_CHANNEL_REFUSED: left_tweeter is not put on channel 2, because no high-pass at or above 800.0 Hz is verified for it.
  [PASS] SAMPLE_RATE_OK: Both run at 48000 Hz.
Read-only: nothing was applied and no sound was played. Check the wiring of every output, tweeters first, at a low level with the amplifiers turned down before you use a remapped profile.
exit 1
```

## Presets

| Preset | Verdict | Exit | What it shows |
|---|---|---|---|
| `remap_21_8ch_to_4ch` | PASS | 0 | 2.1 from channels 3 to 5 of an 8-channel DAC, packed onto 4 channels |
| `remap_biamp_6ch_to_6ch` | PASS | 0 | Bi-amp onto other channels of a 6-channel DAC, with an explicit map |
| `export_sanitize_host_data` | PASS | 0 | Addresses, paths, names, serials and tokens are removed |
| `resample_48k_to_96k` | WARN | 0 | The new DAC runs at another rate |
| `tampered_manifest` | FAIL | 1 | A filter was changed after the export |
| `biamp_onto_2ch_dac` | FAIL | 1 | Four roles do not fit onto a stereo DAC |
| `channel_collision` | FAIL | 1 | Two roles on one output |
| `unsafe_boost_limiter_tweeter` | FAIL | 1 | A boost, a limiter at 0 dBFS and a tweeter without its high-pass |

`--all` runs all eight and exits with 1, because four of them fail on purpose.

## Exit status

| Status | Meaning |
|---|---|
| `0` | PASS or WARN. Read the warnings: a script that looks only at the status misses them |
| `1` | FAIL. There is no remapped bundle |
| `2` | Nothing was judged: wrong arguments, an unreadable file, invalid JSON, more than 64 levels of nesting, or an output that cannot be written (a full disk) |

With status 2 there is exactly one line on stderr, and it starts with `error:`. With `--json`, errors after the arguments are parsed are also printed to stdout as
`{"code", "message"}`. NaN, Infinity and a key that is there twice are invalid JSON here.

```sh
python3 -c 'print("{\"a\":" + "[" * 1000 + "]" * 1000 + "}")' > deep.json
python3 -m garage_audio.profile_portability --import deep.json --target-channels 4; echo "exit $?"
```

```text
error: import: is nested deeper than 64 levels
exit 2
```

If the reader of a pipe stops early, as `head` does, there is no traceback and the status stays that of the verdict. In a pipeline the shell reports the
status of the last command, so use `set -o pipefail` or `${PIPESTATUS[0]}` in bash.

## From Python

```python
from garage_audio.profile_portability import (
    assert_bundle_sanitized, export_portable_bundle, import_and_remap_bundle)

bundle = export_portable_bundle(profile)        # profile: a dict like my-garage.json
assert_bundle_sanitized(bundle)                 # raises ProfilePortabilityError if host data is left
report = import_and_remap_bundle(bundle, {'channels': 4, 'sample_rate_hz': 48000, 'available_channels': [0, 1, 3]})
if report['ok']:
    remapped = report['remapped_bundle']
```

`available_channels` leaves out outputs that are in use for something else; the command line has no option for it.

## Engine limits

- **SHA-256 is integrity, not a signature.** It does not show who made a bundle. Anyone can edit one and compute the digest again, also by exporting it
  once more. Get bundles from a source you trust.
- **Free text needs a human.** A person, street or shop that is named only in a note, a description or a scene name looks like any other word. The same
  goes for a public domain name, `~name` paths or a password without a label. Read all texts before you publish. A field name can be telling too.
- **It can remove too much.** The patterns prefer a false alarm: a version number such as `1.2.3.4` is taken for an address.
- **Channels count from 0**, and `outputs` in the Garage Audio configuration from 1. The tool cannot see which of the two you had in mind.
- **It is offline validation only.** It does not touch or read live ALSA or CamillaDSP, does not detect your DAC and does not know the wiring. A PASS says that the numbers in the
  file are within the limits, not that the running system is safe. It does not replace [commissioning](commissioning.md).
- **It believes what you state.** A tweeter that is called `left_main`, or a ported box called `sealed` without a tuning, gets the wrong checks. 800 Hz is
  the lowest corner that is accepted, not a recommendation: use the data sheet of the driver.
- **The live configuration can be stricter**, for example with EQ of at most 12 dB of cut. It is validated again when you enter the values there.
