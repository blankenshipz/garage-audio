# Commissioning suite

You have wired the rig, loaded the DSP and are about to turn it up. Or you have swapped the DAC and wonder whether everything still holds. The
commissioning suite takes the evidence that you collected, judges it through **seven gates in a fixed order**, and prints one certificate:
`CERTIFIED`, `CERTIFIED_WITH_WARNINGS` or `BLOCKED`. Run it **before the first playback at full volume, and again after every hardware swap**.

The code is in `garage_audio/commissioning_suite.py`. It needs Python 3.13 and nothing else.

**It judges what you state and measures nothing.** It opens no audio device and no network connection, plays nothing and applies nothing. A wrong
statement gives a wrong certificate: read the [suite limits](#suite-limits).

| You want to | Go to |
|---|---|
| See it work, without hardware | [Quickstart](#quickstart) |
| Commission your own rig | [Your own rig](#your-own-rig) |
| Know why a gate is `SKIPPED_BLOCKED` | [The seven gates](#the-seven-gates) |
| Compare before and after a swap, or gate a CI job | [Compare two certificates](#compare-two-certificates) |
| Call it from a script or an agent | [CLI reference](#cli-reference) |

This page is about the sign-off. The [commissioning runbook](guides/commissioning-runbook.md) is the order of the day with the hands-on steps,
and the [first-time setup checklist](guides/first-time-setup-checklist.md) starts before that, at power and wiring.

## Quickstart

Run every command from the root of the checkout. The outputs on this page are complete and unchanged, unless it says otherwise.

```sh
python3 -m garage_audio.commissioning_suite --preset clean-2-1-rig; echo "exit $?"
```

```text
Commissioning of clean-2-1-rig: CERTIFIED
  7 PASS, 0 WARN, 0 FAIL, 0 SKIPPED_BLOCKED
  1. host_policy_gate           PASS
  2. dac_clock_gate             PASS
  3. dsp_safety_gate            PASS
  4. zero_check_gate            PASS
  5. channel_identify_gate      PASS
  6. sweep_calibration_gate     PASS
  7. playback_acceptance_gate   PASS
SHA-256: 607d314ad5667bc3b9939437e07296cb8cae5715f7f7057e15c10116dcd6a9f3
Read-only: judged from the stated evidence; nothing was played, measured or applied.
exit 0
```

A preset is an invented example, not your rig. List them all:

```sh
python3 -m garage_audio.commissioning_suite --list-presets
```

```text
Presets:
  clean-2-1-rig                stereo mains and a ported subwoofer, everything in order
  biamp-4ch-rig                active 4-channel bi-amp with a tweeter high-pass at 2200 Hz
  fresh-install-warnings       works, but 44100 Hz is resampled, some idle noise and a low SNR
  biamp-missing-tweeter-hpf    bi-amp with the tweeter high-pass at only 400 Hz
  excessive-sweep-level        measurement sweep at -6.0 dBFS
  restart-always-policy        Restart=always and a play cap of 360 min
  excessive-identify-level     channel identify at -14.0 dBFS
  boost-eq-and-bad-limiter     EQ boost of 3 dB, limiter at 0.0 dBFS and a negative subwoofer delay
```

### Presets

| Preset | Scenario | Verdict | Exit code |
|---|---|---|---|
| `clean-2-1-rig` | Stereo mains and a ported subwoofer, everything in order | `CERTIFIED` | 0 |
| `biamp-4ch-rig` | Active 4-channel bi-amp, tweeter high-pass at 2200 Hz | `CERTIFIED` | 0 |
| `fresh-install-warnings` | 44100 Hz is resampled, noise floor at -65 dBFS, SNR of 27 dB | `CERTIFIED_WITH_WARNINGS` | 0 |
| `biamp-missing-tweeter-hpf` | Bi-amp with the tweeter high-pass at only 400 Hz | `BLOCKED` at gate 3 | 1 |
| `excessive-sweep-level` | Measurement sweep at -6 dBFS | `BLOCKED` at gate 6 | 1 |
| `restart-always-policy` | `Restart=always` and a play cap of 360 min | `BLOCKED` at gate 1 | 1 |
| `excessive-identify-level` | Channel identify at -14 dBFS | `BLOCKED` at gate 5 | 1 |
| `boost-eq-and-bad-limiter` | EQ boost of 3 dB, limiters at 0 dBFS, subwoofer delay of -1.5 ms | `BLOCKED` at gate 3 | 1 |

`--all` runs all eight. Its exit code is 1, because five of them are blocked on purpose.

## The seven gates

The gates always run in this order. A gate can only be judged if all of its prerequisites are `PASS` or `WARN`.

| # | Gate | Prerequisites | If it is `FAIL`, these are `SKIPPED_BLOCKED` |
|---|---|---|---|
| 1 | `host_policy_gate` | None | 7 |
| 2 | `dac_clock_gate` | None | 4, 5, 6, 7 |
| 3 | `dsp_safety_gate` | None | 4, 5, 6, 7 |
| 4 | `zero_check_gate` | `dac_clock_gate`, `dsp_safety_gate` | 5, 6, 7 |
| 5 | `channel_identify_gate` | `dsp_safety_gate`, `zero_check_gate` | 6, 7 |
| 6 | `sweep_calibration_gate` | `channel_identify_gate` | 7 |
| 7 | `playback_acceptance_gate` | `host_policy_gate`, `sweep_calibration_gate` | None |

| Status | Meaning | Blocks later gates |
|---|---|---|
| `PASS` | Every check passed | No |
| `WARN` | It works, but something should be better | No |
| `FAIL` | At least one check failed, or its evidence is missing | **Yes** |
| `SKIPPED_BLOCKED` | A prerequisite is `FAIL` or itself `SKIPPED_BLOCKED`, so nothing was judged | **Yes** |

Any `FAIL` or `SKIPPED_BLOCKED` makes the verdict `BLOCKED`. Otherwise any `WARN` makes it `CERTIFIED_WITH_WARNINGS`.

**The order is the protection.** On a bi-amped rig without a verified tweeter high-pass, no channel may be identified, because the tone could go to
a bare tweeter. Without a channel map, no sweep may run. `SKIPPED_BLOCKED` is not a pass and says nothing about that gate, so **do not carry out its step**. Fix
the gate behind it, then run the suite again.

### What each gate wants to see

These are the fields of the specification. Every one of them is evidence that you state.

| Gate | Field | `PASS` | `WARN` |
|---|---|---|---|
| 1 | `restart_policy` | `no` | |
| 1 | `play_cap_minutes` | Above 0, at most 240 | |
| 1 | `host_pin_present`, `host_pin_mode` | `true`, and `0600` or `0444` | |
| 1 | `host_pin_owner_root` | `true` | Anything else |
| 2 | `dac_enumerated`, `dac_name` | `true`, and a name | |
| 2 | `dac_channels`, `required_outputs` | At least 2 required, and at least as many channels | |
| 2 | `sample_rate_hz` | 48000 or 96000 | 44100, which is resampled |
| 2 | `clock_locked`, `xrun_count`, `clock_slip_count` | `true`, 0 and 0 | |
| 3 | `config_syntax_valid` | `true` | |
| 3 | `eq_filters`, `max_eq_gain_db` | Every gain at most 0 dB. The list may be empty, but not missing; the maximum is optional | |
| 3 | `routed_channels` | Each output once, at least the required ones, no more than the DAC has | |
| 3 | `limiter_ceilings_dbfs` | -12.0 to -0.1 dBFS on **every** routed channel | |
| 3 | `biamp_enabled`, `tweeter_hpf_hz` | `false`, or a high-pass of at least 800 Hz | |
| 3 | `ported_sub_enabled`, `ported_sub_fb_hz`, `subsonic_hpf_hz` | `false`, or a high-pass of at least 0.75 of the port tuning | |
| 3 | `sub_delay_ms`, `driver_delays_ms` | 0 to 20 ms, at least one stated | |
| 4 | `idle_noise_floor_dbfs` | At most -70 | Up to -60 |
| 4 | `dc_offset_mv` | Within 5 mV of zero | Within 15 mV |
| 4 | `zero_signal_verified`, `amps_muted_during_check` | `true` | |
| 5 | `identify_includes_tweeter` | On a bi-amped rig, or if `true`: a tweeter high-pass of at least 800 Hz | |
| 5 | `identify_level_dbfs` | At most -20 | |
| 5 | `channel_map_verified`, `polarity_verified` | `true` | |
| 5 | `polarity_inverted_channels` | Empty or not stated | |
| 6 | `sweep_level_dbfs` | At most -12 | |
| 6 | `mic_cal_loaded` | `true` | |
| 6 | `mic_cal_sha256` | 64 hexadecimal digits | Not stated |
| 6 | `snr_db` | At least 30 | From 25 |
| 6 | `peak_dbfs` | Below -0.5 | |
| 7 | `source_routing_healthy`, `active_audio_path_confirmed`, `rollback_snapshot_recorded` | `true` | |
| 7 | `backup_sources_degraded` | `false` | Anything else |

- **Missing evidence never passes.** A field that is left out or `null` fails its check. Only `host_pin_owner_root`, `mic_cal_sha256` and
  `backup_sources_degraded` warn instead. `max_eq_gain_db`, `identify_includes_tweeter`,
  `polarity_inverted_channels` and one of the two kinds of delay may be left out.
- **A value outside of the bounds is a `FAIL`,** with exit code 1. An unknown field or a wrong type, such as `"48000"` in quotes, is an error
  with exit code 2, so a typing mistake cannot go unnoticed.
- **800 Hz is the lowest corner the project accepts, not a recommendation.** Take the real one from the data sheet of the tweeter.

The limits follow the [safety invariants](guides/safety-invariants.md) of the project.

## Your own rig

**1. Make an empty specification.** All fields are `null`, so nothing passes before you have looked:

```sh
python3 -c 'import json; from garage_audio.commissioning_suite import validate_spec; print(json.dumps(validate_spec({"rig_name": "my-garage"}), indent=2))' > my-garage.json
```

Do not start from a copy of `clean-2-1-rig`. Its values pass, and one that you forget to replace would be certified as yours. Keep the file outside
of the checkout, and use a neutral `rig_name` and `dac_name`: they are printed in the certificate, so leave out serial numbers, host names and
addresses.

**2. Fill it in gate by gate, and run it after each one.**

```sh
python3 -m garage_audio.commissioning_suite --input my-garage.json
```

Gates 1 to 3 need no sound. As long as gate 4 is not filled in, it is `FAIL`, gates 5 to 7 are `SKIPPED_BLOCKED` and the exit code is 1. That is
right: the rig is not finished. Go on to the next physical step only when every gate before it is `PASS` or `WARN`.

| Gate | Where the evidence comes from |
|---|---|
| 1 | The unit and the pin files on the audio host: [pin files](guides/first-time-setup-checklist.md#the-two-host-local-pin-files). If there are two, state what holds for both |
| 2 | `aplay -l`, the DAC itself, and the counters after a soak |
| 3 | `camilladsp --check` and the [DSP linter](dsp-linter.md) on the configuration that is really loaded. For bi-amp, the [crossover guide](guides/active-biamp-crossover-guide.md) |
| 4 | A meter at the DAC outputs, amplifiers muted: [noise floor](noise-floor-advisor.md) |
| 5 | Quiet tones, one output at a time: [channel identification](guides/commissioning-runbook.md#3-amplifier-gain-and-channel-identification) |
| 6 | The first sweep: [microphone check](guides/commissioning-runbook.md#4-microphone-check-and-first-sweep) and [measurement QA](measurement-qa.md) |
| 7 | A source at **low** level, and a recorded snapshot: [play cap and rollback](guides/commissioning-runbook.md#5-play-cap-and-rollback) |

**3. Keep the certificate** as the baseline for the next change:

```sh
python3 -m garage_audio.commissioning_suite --input my-garage.json --json > before.json
```

### For agents

- Use `--json`, and read `verdict`, `summary` and `remediation_plan`. There is no MCP tool for the suite; run the command or
  [import it](#from-python).
- **Leave what you could not verify as `null`, and never fill in a value to make a gate pass.** Tell the user which evidence is missing.
- Polarity, the channel map and muted amplifiers need a person at the rig. Ask.
- A certificate is no permission to play, to raise the volume or to change a setting. The rules for that are in the
  [agent guide](agents.md).

## A blocked rig

`biamp-missing-tweeter-hpf` has a tweeter high-pass at 400 Hz, half of the minimum. `--emit-markdown` prints a certificate to paste into an issue
or a build log. Here one failed check in gate 3 holds back four gates:

```sh
python3 -m garage_audio.commissioning_suite --preset biamp-missing-tweeter-hpf --emit-markdown; echo "exit $?"
```

```text
# Commissioning Acceptance Certificate

**Verdict: `BLOCKED`**

| Field | Value |
| --- | --- |
| Rig | biamp-missing-tweeter-hpf |
| Suite | garage-audio-commissioning-acceptance 1.0 |
| Exit code | 1 |
| Gates | 2 PASS, 0 WARN, 1 FAIL, 4 SKIPPED_BLOCKED |
| SHA-256 | `a9e39d5becc40120f3a6a13a2647eb1111dca08b9ee61b314e053e9bdf2c286a` |

## Gates

| # | Gate | Status | Blocked by |
| --- | --- | --- | --- |
| 1 | `host_policy_gate` | PASS | - |
| 2 | `dac_clock_gate` | PASS | - |
| 3 | `dsp_safety_gate` | FAIL | - |
| 4 | `zero_check_gate` | SKIPPED_BLOCKED | `dsp_safety_gate` |
| 5 | `channel_identify_gate` | SKIPPED_BLOCKED | `dsp_safety_gate`, `zero_check_gate` |
| 6 | `sweep_calibration_gate` | SKIPPED_BLOCKED | `channel_identify_gate` |
| 7 | `playback_acceptance_gate` | SKIPPED_BLOCKED | `sweep_calibration_gate` |

## Findings

### 1. `host_policy_gate`: PASS

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `restart_policy` | PASS | The unit has Restart=no. | `no` | `no` |
| `play_cap` | PASS | The play cap is 240 min. | `240.0` | `> 0 and <= 240 min` |
| `host_pin_present` | PASS | The host-pin file is present. | `true` | `true` |
| `host_pin_mode` | PASS | The mode of the host-pin file is 0600. | `0600` | `0600 or 0444` |
| `host_pin_owner_root` | PASS | The host-pin file belongs to root. | `true` | `true` |

### 2. `dac_clock_gate`: PASS

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `dac_enumerated` | PASS | The USB DAC is enumerated. | `{"dac_enumerated": true, "dac_name": "Example USB DAC"}` | `dac_enumerated true and a dac_name` |
| `dac_channels` | PASS | The DAC has 8 channels for 4 required outputs. | `{"dac_channels": 8, "required_outputs": 4}` | `dac_channels >= required_outputs >= 2` |
| `sample_rate` | PASS | The sample rate is 48000 Hz. | `48000` | `48000 or 96000 Hz (44100 Hz warns)` |
| `clock_locked` | PASS | The clock is locked. | `true` | `true` |
| `xrun_count` | PASS | 0 xruns were counted. | `0` | `0` |
| `clock_slip_count` | PASS | 0 clock slips were counted. | `0` | `0` |

### 3. `dsp_safety_gate`: FAIL

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `config_syntax` | PASS | The CamillaDSP configuration is valid. | `true` | `true` |
| `eq_cut_only` | PASS | All 2 EQ filters only cut, at most -4 dB. | `{"eq_filters": [{"channel": "woofer_left", "type": "Peaking", "freq_hz": 95.0, "q": 3.0, "gain_db": -4.0}, {"channel": "woofer_right", "type": "Peaking", "freq_hz": 95.0, "q": 3.0, "gain_db": -4.0}], "max_eq_gain_db": -4.0}` | `every gain <= 0.0 dB` |
| `routed_channels` | PASS | 4 channels are routed. | `{"routed_channels": ["woofer_left", "tweeter_left", "woofer_right", "tweeter_right"], "required_outputs": 4, "dac_channels": 8}` | `each routed output once, at least the required and at most the channels of the DAC` |
| `limiter_ceilings` | PASS | Every routed channel has a limiter within the bounds. | `{"tweeter_left": -6.0, "tweeter_right": -6.0, "woofer_left": -1.0, "woofer_right": -1.0}` | `-12.0 to -0.1 dBFS on every routed channel` |
| `tweeter_hpf` | FAIL | The tweeter high-pass is at 400 Hz. | `{"biamp_enabled": true, "tweeter_hpf_hz": 400.0}` | `>= 800.0 Hz if bi-amped` |
| `subsonic_hpf` | PASS | There is no ported subwoofer, so no subsonic high-pass is required. | `{"ported_sub_enabled": false, "ported_sub_fb_hz": null, "subsonic_hpf_hz": null}` | `>= 0.75 * ported_sub_fb_hz if ported` |
| `delays` | PASS | All delays are within the bounds. | `{"sub_delay_ms": null, "driver_delays_ms": {"tweeter_left": 0.12, "tweeter_right": 0.12, "woofer_left": 0.0, "woofer_right": 0.0}}` | `0.0 to 20.0 ms` |

### 4. `zero_check_gate`: SKIPPED_BLOCKED

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `idle_noise_floor` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `-92.0` | `<= -70.0 dBFS (up to -60.0 warns)` |
| `dc_offset` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `1.2` | `within 5.0 mV (up to 15.0 warns)` |
| `zero_signal` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |
| `amps_muted` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |

### 5. `channel_identify_gate`: SKIPPED_BLOCKED

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `tweeter_protection` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `{"biamp_enabled": true, "identify_includes_tweeter": true, "tweeter_hpf_verified": false}` | `a verified tweeter high-pass >= 800.0 Hz before a tweeter identify` |
| `identify_level` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `-30.0` | `<= -20.0 dBFS` |
| `channel_map` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |
| `polarity` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `{"polarity_verified": true, "polarity_inverted_channels": []}` | `verified and no inverted channel` |

### 6. `sweep_calibration_gate`: SKIPPED_BLOCKED

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `sweep_level` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `-18.0` | `<= -12.0 dBFS` |
| `mic_cal_loaded` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |
| `mic_cal_sha256` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef` | `64 hexadecimal digits` |
| `snr` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `42.0` | `>= 30.0 dB (from 25.0 warns)` |
| `peak` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `-9.0` | `< -0.5 dBFS` |

### 7. `playback_acceptance_gate`: SKIPPED_BLOCKED

| Check | Status | Finding | Observed | Expected |
| --- | --- | --- | --- | --- |
| `source_routing` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |
| `active_audio_path` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |
| `rollback_snapshot` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `true` | `true` |
| `backup_sources` | SKIPPED_BLOCKED | Not judged, a prerequisite is blocking. | `false` | `false` |

## Remediation checklist

- [ ] `dsp_safety_gate`: State biamp_enabled and, for a bi-amped rig, set the high-pass of every tweeter to the crossover frequency of the driver, never below 800 Hz. Keep the tweeter amplifiers off until then.
- [ ] `zero_check_gate`: Resolve dsp_safety_gate (FAIL), then run zero_check_gate again.
- [ ] `channel_identify_gate`: Resolve dsp_safety_gate (FAIL) and zero_check_gate (SKIPPED_BLOCKED), then run channel_identify_gate again.
- [ ] `sweep_calibration_gate`: Resolve channel_identify_gate (SKIPPED_BLOCKED), caused by dsp_safety_gate, then run sweep_calibration_gate again.
- [ ] `playback_acceptance_gate`: Resolve sweep_calibration_gate (SKIPPED_BLOCKED), caused by dsp_safety_gate, then run playback_acceptance_gate again.

_Read-only: judged from the stated evidence; nothing was played, measured or applied._
exit 1
```

A blocked gate still shows under `Observed` what was stated, but **not whether it is good**. More failures can appear once the first is fixed.

### What if

The [overrides](#overrides) replace one value for a quick question. With a high-pass at 2200 Hz the same rig passes:

```sh
python3 -m garage_audio.commissioning_suite --preset biamp-missing-tweeter-hpf --tweeter-hpf-hz 2200; echo "exit $?"
```

```text
Commissioning of biamp-missing-tweeter-hpf: CERTIFIED
  7 PASS, 0 WARN, 0 FAIL, 0 SKIPPED_BLOCKED
  1. host_policy_gate           PASS
  2. dac_clock_gate             PASS
  3. dsp_safety_gate            PASS
  4. zero_check_gate            PASS
  5. channel_identify_gate      PASS
  6. sweep_calibration_gate     PASS
  7. playback_acceptance_gate   PASS
SHA-256: 0dbf626b5b35b56cc3a3caa3e9012b4438829bde735a50702814b4dcf4e02f5e
Read-only: judged from the stated evidence; nothing was played, measured or applied.
exit 0
```

This only changes the number that is judged, never the DSP. **Do not sign off a rig with overrides:** the certificate does not mark them.

## The certificate

`--json` prints the whole certificate:

| Field | Content |
|---|---|
| `schema_version`, `suite_name` | `1.0` and `garage-audio-commissioning-acceptance` |
| `rig_name` | The name that you gave |
| `verdict`, `exit_code` | The [verdict](#the-seven-gates), and 1 for `BLOCKED` or else 0 |
| `summary` | The number of gates for each status, `total_gates`, and the lists `failed_gates`, `warning_gates` and `blocked_gates` |
| `gates` | Always all seven, in order |
| `gates[].gate_id`, `order`, `status`, `prerequisites`, `blocked_by` | As above. `blocked_by` lists the prerequisites that block |
| `gates[].checks` | `check_id`, `status`, `message`, `observed` and `expected` of each check |
| `gates[].details` | `tweeter_hpf_verified` for `dsp_safety_gate`, otherwise empty |
| `gates[].remediation` | What to do about each check that did not pass, or which gate to resolve first |
| `remediation_plan` | The same of all gates in one list |
| `content_sha256` | The digest of everything else |

### The same evidence gives the same digest

`content_sha256` is the SHA-256 of the certificate as compact JSON with sorted keys, without the digest itself. There is no time stamp, no host name
and no random value in it. So:

- The same specification gives the same digest every time, on every machine with the same version of the suite. The indentation and the order of the
  keys do not matter, and 240 equals 240.0.
- Any other value changes it, also the `rig_name`.
- `--diff` calculates it again and refuses a file that no longer fits, with exit code 2.

**Note the date yourself**, for example in the file name. The certificate does not know when it was made.

## Compare two certificates

`--diff PREV CURR` answers the question after a swap: is anything worse than before? Each side is a saved certificate, `-` for stdin or the name of a
preset. It is the output of `--json`, not the specification.

Here a bi-amp rig is certified. Then the DSP configuration is replaced, and the tweeter high-pass ends up at 400 Hz:

```sh
python3 -m garage_audio.commissioning_suite --preset biamp-4ch-rig --json > before.json
python3 -m garage_audio.commissioning_suite --preset biamp-missing-tweeter-hpf --json > after.json
python3 -m garage_audio.commissioning_suite --diff before.json after.json; echo "exit $?"
```

```text
Regressions found
  Verdict: CERTIFIED -> BLOCKED (regressed)
  Digest: changed
  1. host_policy_gate           PASS -> PASS (unchanged)
  2. dac_clock_gate             PASS -> PASS (unchanged)
  3. dsp_safety_gate            PASS -> FAIL (regressed)
  4. zero_check_gate            PASS -> SKIPPED_BLOCKED (regressed)
  5. channel_identify_gate      PASS -> SKIPPED_BLOCKED (regressed)
  6. sweep_calibration_gate     PASS -> SKIPPED_BLOCKED (regressed)
  7. playback_acceptance_gate   PASS -> SKIPPED_BLOCKED (regressed)
Configuration drift:
  dsp_safety_gate.tweeter_hpf: {"biamp_enabled": true, "tweeter_hpf_hz": 2200.0} -> {"biamp_enabled": true, "tweeter_hpf_hz": 400.0}
  channel_identify_gate.tweeter_protection: {"biamp_enabled": true, "identify_includes_tweeter": true, "tweeter_hpf_verified": true} -> {"biamp_enabled": true, "identify_includes_tweeter": true, "tweeter_hpf_verified": false}
exit 1
```

The first lines are the result. The drift at the end names the cause: 2200 Hz became 400 Hz. After the repair, the other direction:

```sh
python3 -m garage_audio.commissioning_suite --diff after.json before.json; echo "exit $?"
```

```text
No regressions
  Verdict: BLOCKED -> CERTIFIED (improved)
  Digest: changed
  1. host_policy_gate           PASS -> PASS (unchanged)
  2. dac_clock_gate             PASS -> PASS (unchanged)
  3. dsp_safety_gate            FAIL -> PASS (newly_fixed)
  4. zero_check_gate            SKIPPED_BLOCKED -> PASS (newly_fixed)
  5. channel_identify_gate      SKIPPED_BLOCKED -> PASS (newly_fixed)
  6. sweep_calibration_gate     SKIPPED_BLOCKED -> PASS (newly_fixed)
  7. playback_acceptance_gate   SKIPPED_BLOCKED -> PASS (newly_fixed)
Configuration drift:
  dsp_safety_gate.tweeter_hpf: {"biamp_enabled": true, "tweeter_hpf_hz": 400.0} -> {"biamp_enabled": true, "tweeter_hpf_hz": 2200.0}
  channel_identify_gate.tweeter_protection: {"biamp_enabled": true, "identify_includes_tweeter": true, "tweeter_hpf_verified": false} -> {"biamp_enabled": true, "identify_includes_tweeter": true, "tweeter_hpf_verified": true}
exit 0
```

| Classification | From, to | Exit code |
|---|---|---|
| `regressed` | A worse status. `PASS` to `WARN` counts too | 1 |
| `newly_fixed` | A better status | 0 |
| `still_failing` | `FAIL` or `SKIPPED_BLOCKED` before and after. These two count as equally bad | **0** |
| `unchanged` | The same `PASS` or `WARN` | 0 |

`Configuration drift` lists every check with another observed value, also in gates that still pass. Read it even without a regression: a limiter that
moved from -6 to -1 dBFS passes both times.

### After a hardware swap

1. Turn the volume down and switch the amplifiers off. Keep `before.json`.
2. Do the swap. Then **collect the evidence again**, at least for the gate that you touched and all that depend on it. A new DAC means gates
   2 to 7, because its outputs can be in another order. Set those fields to `null` first, so that no old value is certified again.
3. Run `--input my-garage.json --json > after.json`, then `--diff before.json after.json`.
4. Turn it up again only if the new certificate is not `BLOCKED` and you can explain every line of the drift.

### As a CI sign-off

**Check both exit codes.** The comparison alone is not enough: a rig that was blocked before and still is has no regression, so `--diff` exits with 0.

```sh
cert=0; diff=0
python3 -m garage_audio.commissioning_suite --input my-garage.json --json > after.json || cert=$?
python3 -m garage_audio.commissioning_suite --diff before.json after.json || diff=$?
[ "$cert" -eq 0 ] && [ "$diff" -eq 0 ]
```

The last line succeeds only if the rig is certified and no gate got worse. The job checks the stated evidence. It cannot see the rig.

## CLI reference

```text
python3 -m garage_audio.commissioning_suite (--preset NAME | --all | --input PATH | --diff PREV CURR | --list-presets)
                                            [--json | --emit-markdown] [overrides]
```

| Option | Meaning |
|---|---|
| `--preset NAME` | Judge a [preset](#presets) |
| `--all` | Judge every preset |
| `--input PATH` | Judge a JSON specification of at most 1 MiB; `-` reads stdin |
| `--diff PREV CURR` | [Compare two certificates](#compare-two-certificates). Only one of them can be `-` |
| `--list-presets` | Print the presets; with `--json`, with their full specification |
| `--json` | Print JSON |
| `--emit-markdown` | Print Markdown |
| `-h`, `--help` | Print the help |

Exactly one of the first five is required. Options cannot be shortened.

### Overrides

They replace values of `--preset`, `--all` or `--input`. With `--diff` or `--list-presets` they are refused.

| Option | Replaces |
|---|---|
| `--restart-policy NAME` | `restart_policy` |
| `--play-cap-minutes N` | `play_cap_minutes` |
| `--sample-rate N` | `sample_rate_hz` |
| `--tweeter-hpf-hz N` | `tweeter_hpf_hz` |
| `--limiter-ceiling-dbfs N` | `limiter_ceilings_dbfs`, the same value for every routed channel |
| `--identify-level-dbfs N` | `identify_level_dbfs` |
| `--sweep-level-dbfs N` | `sweep_level_dbfs` |
| `--max-eq-gain-db N` | `max_eq_gain_db`. The gain of each filter is still checked |
| `--sub-delay-ms N` | `sub_delay_ms` |

### Exit codes

| Code | A certificate | `--diff` |
|---|---|---|
| 0 | `CERTIFIED` or `CERTIFIED_WITH_WARNINGS` | No gate got worse |
| 1 | `BLOCKED`; with `--all`, at least one preset is | At least one gate got worse |
| 2 | Invalid values or arguments, an unreadable file, or an output that cannot be written | The same, or a certificate that is incomplete or was changed |

An error is one line on stderr, `error: ...`. With `--json`, an invalid value is also printed on stdout as an object with `code` and `message`. A
wrong option is not: it only prints the line on stderr.

**A closed pipe is not an error.** If the reader stops early, as `head` can, the `BrokenPipeError` is caught: no traceback, and the exit code is still
that of the verdict. The shell reports the exit code of the last command in a pipe, though, so `... | head` hides a `BLOCKED`. Use
`set -o pipefail` in bash, or write to a file first. Any other failure to write, such as a full disk, is exit code 2, because the certificate is lost.

### From Python

```python
from garage_audio.commissioning_suite import diff_certificates, evaluate_commissioning, preset_spec

spec = preset_spec('clean-2-1-rig')
before = evaluate_commissioning(spec)
after = evaluate_commissioning({**spec, 'sweep_level_dbfs': -6.0})
print(after['verdict'], after['summary']['failed_gates'], after['summary']['blocked_gates'])
print(diff_certificates(before, after)['regressions'])
```

```text
BLOCKED ['sweep_calibration_gate'] ['playback_acceptance_gate']
['sweep_calibration_gate', 'playback_acceptance_gate']
```

An invalid value raises `CommissioningError`, a `ValueError` with `code` and `message`. `render_markdown` and `render_diff_markdown` make the
Markdown, and `validate_spec`, `apply_overrides`, `canonical_sha256` and `list_presets` are the other parts.

## Suite Limits

**It checks declarations, not hardware.** The suite never asks the DAC, systemd or CamillaDSP. `"clock_locked": true` passes even if no DAC is
connected. A certificate means "the stated evidence is within the limits", not "this rig is safe". The
[pre-flight check](guides/commissioning-runbook.md#1-offline-pre-flight) reads the real configuration files, but not the hardware either.

**The digest is no signature.** It finds a damaged file or a careless edit. It does not prove who made the certificate, when, or that it is true:
anybody can change a value and calculate a new digest. If you need proof of origin, sign the file with a tool made for that.

**It does not notice old evidence.** Without a time stamp, a specification from last year gives a perfect certificate today. Only you know what has
changed since.

**The exit code of `--diff` follows the status of the gates, not of the checks.** A second failure in a gate that is already `FAIL` is
`still_failing`, with `No regressions` and exit code 0. If its observed value differs, it is in the drift. A gate that goes from `SKIPPED_BLOCKED`
to `FAIL` is no regression either. So always look at the [new certificate](#as-a-ci-sign-off) as well.

**Blocked gates hide problems.** Their values are shown but not judged, so one run may not find everything.

**Only what you list is checked.** An EQ filter or an output that is missing from the specification is not missed. There is one `tweeter_hpf_hz` for
all tweeters: state the lowest. Channel names are only labels, and the suite does not know which one is a tweeter. The gain of each filter is checked
alone, not the response of the whole chain; the [DSP linter](dsp-linter.md) does that.

**The limits are floors for the project, not for your drivers.** A `PASS` says nothing about power, excursion, impedance or mains safety, and nothing
about the level at your ears: see the [hearing safety advisor](hearing-safety-advisor.md). Raise the volume slowly, also with a certificate.

**The presets are invented.** They show how the suite judges, and are no measurements of a real rig.

## Related

- [Commissioning runbook](guides/commissioning-runbook.md): the hands-on steps of day 0
- [First-time setup checklist](guides/first-time-setup-checklist.md): from the box to the first sound
- [Safety invariants](guides/safety-invariants.md): the limits, and where the code enforces them
- [Active bi-amp crossover commissioning](guides/active-biamp-crossover-guide.md): the tweeter high-pass in detail
- [Measurement QA](measurement-qa.md): whether a sweep can be trusted
