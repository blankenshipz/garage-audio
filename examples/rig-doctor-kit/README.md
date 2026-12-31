# Rig Doctor kit

Check a written-down snapshot of your audio rig for the usual causes of silence and for unsafe settings. It needs Python 3.13 and a checkout of
this repository. It uses the standard library only, runs offline and is read-only: it opens no connection, runs no command, changes no file and
plays no sound.

**What it does not do:** it does not look at your host. It judges the values that you record. A healthy report is not proof that the live
system is healthy, and it is no substitute for `garage-audio doctor`. The [troubleshooting and recovery guide](../../docs/TROUBLESHOOTING_AND_RECOVERY_GUIDE.md)
says what to do about each finding.

## Run it

From the root of the checkout:

```sh
python3 examples/rig-doctor-kit/run_rig_doctor.py --list-presets
python3 examples/rig-doctor-kit/run_rig_doctor.py --preset healthy
python3 examples/rig-doctor-kit/run_rig_doctor.py --preset pin-mismatch --json
python3 examples/rig-doctor-kit/run_rig_doctor.py --bundle my-rig.json
```

| Preset | What it shows | Exit |
|---|---|---|
| `healthy` | Every check passes | 0 |
| `pin-mismatch` | The receiver binary changed, and the owner stopped with exit 1 | 2 |
| `unsafe-dsp` | A boost, a Compressor and a tweeter without a high-pass | 2 |
| `dac-missing` | The pinned USB DAC is not attached | 2 |

**Exit status:** 0 means that no check failed (there can be warnings). 2 means that a check failed, or that the input cannot be used. Each
finding has a severity (`ok`, `warn` or `fail`); the failures are listed as root causes, with the steps to fix them.

## Write your own bundle

A bundle is one strict JSON object. Duplicate keys, `NaN`, unknown keys, wrong types and missing sections all fail. **It holds private values**
(your network address, serial number and release paths). Keep it out of git and public issues, and delete it when you are done.

| Key | Required | Content |
|---|---|---|
| `audio_boot` | yes | `file_owner`, `file_mode`, `contract`, `expected_sha256`, `observed_sha256`, `play_cap_minutes` |
| `docker_device` | yes | `file_owner`, `file_mode`, `policy` |
| `usb_devices` | yes | A list of the attached USB audio devices: `vendor`, `product`, `serial`, `alsa_card`, and `port` for a pin bound to a USB port. `[]` if there are none |
| `systemd` | yes | `unit`, `restart`, `restart_force_exit_status`, `active_state`, `exec_main_status` |
| `camilladsp_config` | no | A mapping, or JSON or YAML text. Without it, the report warns that the DSP was not checked |
| `speakers` | with the configuration | `speaker_mode`, `tweeter_channels`, `ported_sub_channels`, `port_tuning_hz` |

Only `contract` and `policy` are copies of real files. `file_owner`, `file_mode`, `expected_sha256`, `observed_sha256` and `play_cap_minutes` are fields of this
kit: the live boot file holds the pin as `receiver_binary_sha256`, and the play cap is fixed in the software, not set in a file.

### Collect the values

These commands only read. Run them on the audio host.

```sh
sudo stat -c '%U %a %n' /etc/garage-audio/audio-boot.json /etc/garage-audio/docker-device.json
sudo cat /etc/garage-audio/audio-boot.json      # contract (private)
sudo cat /etc/garage-audio/docker-device.json   # policy (private)
sudo sha256sum <install-root>/state/ma/soloist/soloist   # observed_sha256
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus -p ActiveState -p ExecMainStatus
cat /proc/asound/cards                          # the ALSA card ids
lsusb                                           # vendor and product ids
```

* `expected_sha256` is the `receiver_binary_sha256` of the contract.
* Take `file_owner` and `file_mode` from `stat`, as text: `"600"` and `"0600"` are both read.
* `restart_force_exit_status` is the text of `RestartForceExitStatus`: `"75"` or `""`.
* `active_state` is `ActiveState`, `exec_main_status` is `ExecMainStatus`, `restart` is `Restart`, and `unit` is `garage-audio-network.service`.
* Write `play_cap_minutes` as 240 unless your software says otherwise.
* Read the USB serial from the `serial` file of the device below `/sys/bus/usb/devices/`; the directory name, such as `1-2.3`, is its `port`.
  Use `""` for a device without a serial.

### Speakers and channels

`speaker_mode` must match the layout of the device pin: `stereo` (2.0), `2.1`, `2.2` or `biamp` (bi-amp). Channels in `tweeter_channels` and
`ported_sub_channels` are CamillaDSP outputs, which count from 0, while `outputs` in the device pin counts sockets from 1. Both lists hold numbers, not labels. Name
tweeters only for `biamp`: they are the first two pinned outputs. `ported_sub_channels` is either all the subwoofer (2.1, 2.2) or woofer
(bi-amp) outputs together with `port_tuning_hz`, or `[]` and `null` when none has a port. The kit cannot see what
is wired to a socket, so a wrong statement here gives a wrong answer.

## What is checked

| Area | Fails when |
|---|---|
| Boot contract | The schema is not exact; the file is not root's or its mode is not 0600; the pin and the observed hash differ; the cap is not above 0 and at most 240 minutes |
| Device pin | The policy is refused; the file is not root's or its mode is not 0444; the pinned DAC is missing or ambiguous, or has another ALSA card id |
| Service | The unit is not `garage-audio-network.service`; `Restart` is not `no`; a forced restart for a status other than 75; a terminal exit 1 or another failure |
| Limiter | Not defined with a `clip_limit` in [-12.0, -0.1] dBFS, an output without such a limiter, or anything after the limiter |
| Level | A boost in any filter or mixer, `Volume`, `Loudness`, `Conv` with coefficients, `Free`, any processor (Compressor), a missing or positive `volume_limit`, a resonant filter that boosts |
| Filters | A shelf Q above 0.7071, a delay below 0 or above 20 ms, a bi-amp tweeter high-pass below 800 Hz, or one the loader refuses: only `Biquad` `Highpass` filters in the first step after the `route` mixer count (not `HighpassFO` or `BiquadCombo`) |
| Ported subwoofer | A subsonic high-pass below max(18 Hz, 0.75 x port tuning) |
| Routing | A declared socket gets no signal or an undeclared one does; `playback.channels` differs from the pin; keys beside a `config` wrapper |

The configuration also has to pass [`garage_audio.dsp_linter`](../../docs/dsp-linter.md). Filters that the pipeline does not use are checked too.

The kit is stricter than some parts of the software on purpose: the subwoofer floor is 0.75 x tuning (the linter uses 0.65, and the multi-sub
optimizer 0.7), the policy mode must be 0444 (the loader only refuses a file that the group or others can write), and `Free`, `Conv` and
`Volume` filters fail because a cut-only level cannot be proven for them.

## Test

```sh
python3 -m unittest tests/rig_doctor_kit.py
```
