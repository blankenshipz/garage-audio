# Troubleshooting and recovery guide

Start from what you see or hear, find the cause, and recover without weakening a protection. This page is about **recovery**. For one quick check per
symptom see the [diagnostics runbook](TROUBLESHOOTING_AND_DIAGNOSTICS.md), and for every fault code and state the
[troubleshooting reference](guides/troubleshooting.md).

**What was tested:** the [Rig Doctor kit](../examples/rig-doctor-kit/README.md), with synthetic values. The commands for a live host come from the source and
the other guides; they were not run on audio hardware for this page. Examples use placeholders: `192.0.2.10` for the audio host, `<install-root>`,
`<release>` and a generic USB DAC.

## Before you touch anything

1. **Turn the amplifier off.** Starting `garage-audio-network.service` can make sound, because Spotify may resume by itself
   ([startup sound risk](audio-recovery.md#startup-sound-risk-important-activation-prerequisite)).
2. **Keep the evidence** (see the [backup checklist](#backup-and-rollback-checklist)) before you change a file or restart anything.
3. **Never widen a limit to make an error go away**, and never defeat the mains safety ground.
4. **Do not prune Docker and do not restart the Docker daemon** in the middle of an incident.
5. Do not post your addresses, serial numbers, tokens or boot file in public.

These commands only read. Run them on the host (`ssh <user>@192.0.2.10`), from the root of the checkout:

```sh
garage-audio doctor
systemctl status garage-audio-network.service --no-pager
journalctl -u garage-audio-network.service -n 200 --no-pager
sudo python3 -B -m garage_audio.audio_recovery status --root /var/lib/garage-audio-network
```

To check values that you wrote down, without touching the host, use Rig Doctor. It exits with 0 or 2:

```sh
python3 examples/rig-doctor-kit/run_rig_doctor.py --list-presets
python3 examples/rig-doctor-kit/run_rig_doctor.py --bundle my-rig.json
```

## Symptom index

| Symptom | Go to |
|---|---|
| Spotify Connect is visible, but there is no sound | [Silent playback](#silent-playback) |
| The service is `failed`, and the status says `terminal` or `exhausted` | [Terminal stops](#the-service-stopped-and-stays-stopped) |
| `actual public receiver binary pin differs` | [Receiver pin](#1-receiver-binary-pin-mismatch) |
| The boot file or the device pin is refused | [Contract and pin](#verify-the-boot-contract-and-the-device-pin) |
| A DSP configuration is rejected | [DSP failures](#camilladsp-and-linter-failures) |
| Music stops after 4 hours | [Playback cap](#the-4-hour-playback-cap) |

## Silent playback

Read `reason` in the status first, and look it up in the [playback fault codes](guides/troubleshooting.md#playback-fault-codes). After a fault, the
worker does not resume by itself: fix the cause, then press Play. Then check these, in order.

### 1. Receiver binary pin mismatch

The owner compares the running Spotify receiver with `receiver_binary_sha256` in `/etc/garage-audio/audio-boot.json`. A different binary is refused with
`actual public receiver binary pin differs`, and the stop is terminal.

```sh
sudo sha256sum <install-root>/state/ma/soloist/soloist
sudo grep receiver_binary_sha256 /etc/garage-audio/audio-boot.json
```

1. Find out **why** the binary changed. If you did not update anything, treat it as a security problem: keep the amplifier off, keep the file, and do
   **not** change the pin.
2. If it was your own update and you have verified the new binary, record the new hash in the boot file ([its format](audio-boot.md)). Keep a copy of the old file.
3. [Start the owner once](#start-the-owner-once).

`authorized actual receiver binary digest required` is a different error: the pin is not 64 lowercase hexadecimal characters.

### 2. The DAC or its ALSA card does not match

```sh
cat /proc/asound/cards
lsusb
```

| Message | Meaning | Do |
|---|---|---|
| `configured audio device not present` | The pinned USB DAC is not there | Check power and cable. The state `waiting_for_device` continues by itself |
| `USB identity/capabilities changed; no remap or fallback` | Another device, firmware or format | Attach the pinned DAC |
| `configured USB device has a different ALSA card id than the policy; no remap or fallback` | The card name changed | Find out why before you write a new pin |
| `ambiguous audio device: ...` | More than one device matches | Leave only one attached |

There is no fallback to another card, on purpose. Write a new pin only after you have verified the device **and every speaker cable**, as in
[changing the speaker layout](hardware-profiles.md#changing-the-speaker-layout).

### 3. The status says playing, but the room is silent

1. Check the amplifier: power, input, volume and cables ([silent in the room](guides/troubleshooting.md#playing-according-to-software-silent-in-the-room)).
2. Compare the sockets. `outputs` in the device pin counts sockets from 1; CamillaDSP mixer `dest` counts from 0. So socket 3 is `dest: 2`. A speaker on a
   socket that is not listed gets nothing. A version 1 pin only routes sockets 3 and 4, or 3, 4 and 5.
3. A muted mixer output or source is silent too. Do not raise a gain above 0 dB to compensate: EQ and mixers only cut.
4. Software readback is not proof that a speaker plays.

## The service stopped and stays stopped

The unit has `Restart=no`. An exit status of 1 means a terminal fault or exhausted retries: systemd **never** restarts it, and you must not add
`Restart=always`. Only exit 75, a temporary failure at the start, is retried, by the shipped drop-in (`RestartForceExitStatus=75`, at most 4 starts in 30
minutes). See [automatic recovery](audio-recovery.md).

```sh
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus -p ActiveState -p ExecMainStatus
```

### Start the owner once

Only after the cause is fixed:

1. Turn the amplifier off.
2. If the unit is still `active`, stop it first: `start` does nothing to a running unit.
3. Confirm that no generation container is left. Do not `docker start`, `docker restart` or `docker rm -f` one, and do not give one a restart policy.
4. Start once. Run `reset-failed` only if systemd refuses because of the start limit.

```sh
systemctl is-active garage-audio-network.service
sudo systemctl stop garage-audio-network.service    # only if the line above printed "active"
docker ps --all --filter label=garage.audio.generation
sudo systemctl start garage-audio-network.service
# Only after a start-limit refusal: run the next line, then start once more.
# sudo systemctl reset-failed garage-audio-network.service
```

If it stops again, do not loop. Read the new reason.

## Verify the boot contract and the device pin

| File | Mode to keep | Holds | What the loader refuses |
|---|---|---|---|
| `/etc/garage-audio/audio-boot.json` | root, `0600` | Release files and hashes, image ids, network identity, receiver pin | Not root's, any access for group or others, over 64 KiB, unknown or missing keys |
| `/etc/garage-audio/docker-device.json` | root, `0444` | USB identity, format, output sockets, layout | Not root's, writable by group or others, over 4096 bytes, a policy that does not validate |

```sh
sudo stat -c '%U %a %n' /etc/garage-audio/audio-boot.json /etc/garage-audio/docker-device.json
sudo python3 scripts/check-host-config --installed \
  --boot-config /etc/garage-audio/audio-boot.json \
  --device-policy /etc/garage-audio/docker-device.json
```

Run the check from the checkout of the release that is installed: another version may accept other keys.

**Safe recovery**

- Wrong owner or mode: somebody or something could have rewritten the file. **Compare it with your trusted backup first**:
  `sudo diff <BACKUP_DIR>/etc-garage-audio/<file name> <file>`. Only if they are identical, run `sudo chown root:root <file>`, then `sudo chmod 0600` for
  the boot file or `sudo chmod 0444` for the device pin. If they differ, or you have no trusted backup, keep the amplifier off and keep the file: a new
  owner or mode would approve whatever is in it. Find out who changed it.
- Wrong content of the boot file: restore your backup with `sudo install -o root -g root -m 0600 <BACKUP_DIR>/etc-garage-audio/audio-boot.json /etc/garage-audio/audio-boot.json`.
- A device pin that differs from the backup: **do not copy it back** without checking every cable. A wrong output order can destroy a tweeter.

## CamillaDSP and linter failures

Audit a copy of the configuration. Say what each output feeds, because no tool can see your wiring. Outputs count from 0, so a bi-amp pin
with `outputs` `[1, 2, 3, 4]` has its tweeters on 0 and 1. The first line below is for bi-amp, the second for ported subwoofers.

```sh
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --tweeter-channel 0 --tweeter-channel 1
python3 examples/diagnostics-kit/doctor.py --config <config.yml> --ported-sub-channel 2 --port-tuning-hz 32
```

| Failure | Bound | Fix |
|---|---|---|
| A boost in EQ, a gain or a mixer | At most 0 dB; cuts only | Remove the boost. More headroom does not make it acceptable |
| Shelf too steep | Shelf Q at most 0.7071 | Lower Q |
| Limiter missing or out of range | A limiter with `clip_limit` from -12.0 to -0.1 dBFS, last on every output | Add it at the end of each output chain |
| A `Compressor` or any processor | Forbidden | Remove it; make-up gain adds level behind your back |
| Tweeter high-pass missing or too low | At least 800 Hz on every bi-amp tweeter; the data sheet may ask for more | Use `Biquad` `Highpass` in the first step after the one `route` mixer; the loader accepts no other form there |
| Subsonic high-pass missing on a ported sub | At least max(18 Hz, 0.75 x port tuning) | Add it, with the real tuning frequency |
| Delay negative or too long | 0 to 20 ms | Delay the other channels instead of using a negative value |

Not every tool checks every bound. The [DSP linter](dsp-linter.md) accepts any limiter at 0 dBFS or below and a sub high-pass from 0.65 x tuning, only warns
about a cut filter after the limiter, and does not judge filters that nothing uses. The diagnostics runbook gives 0.7 x tuning. Follow the table above, which is the strictest of these, and see
[the bounds by tool](TROUBLESHOOTING_AND_DIAGNOSTICS.md#the-hard-speaker-protection-bounds). Rig Doctor checks all rows.

## The 4-hour playback cap

Playback is limited to 240 minutes (4 hours). It counts from the first Play after the last stop, and pauses count too.

| What you see | Kind | Do |
|---|---|---|
| `playback_cap_reached` | Expected stop, not a fault | Press Play |
| `pause_expired` | Expected: paused for more than 10 minutes | Press Play |
| `observation_watchdog`, `capture_connect_failed`, `owned_child_exited`, `output_clipped` and other codes | A fault | [Look the code up](guides/troubleshooting.md#playback-fault-codes), fix it, then press Play |
| `device_missing` | A fault: the DAC was unplugged or switched off | Connect it, switch it on, [restart the owner](#start-the-owner-once), then press Play |
| The unit is `failed` with exit 1 | A terminal fault | [Terminal stops](#the-service-stopped-and-stays-stopped) |

No timer, scene or tool extends the cap. Do not look for a way around it.

## Backup and rollback checklist

Before an upgrade, and again **before** you repair an incident:

- [ ] Copy the [rollback template](../examples/deploy/ROLLBACK.example.md) to a root-only backup directory and fill it in; keep your `ROLLBACK.md` with the backup.
- [ ] Save `/etc/garage-audio/`, the unit and its drop-ins, and the [other state](operations/backup-restore.md).
- [ ] Record the image ids, and keep the images themselves (`images.tar`) and the release file hashes.
- [ ] Keep the receiver pin and the device pin that worked.
- [ ] Save the journal and the newest generation directory below `/var/lib/garage-audio-network`.

During the incident:

- [ ] **Never** run `docker system prune`, `docker image prune` or remove images or volumes: a rollback needs the old images, and the service never downloads one.
- [ ] **Never** restart the Docker daemon or add restart policies.
- [ ] Keep the failed release and the evidence until you know the cause.

To roll back, follow the steps of your filled-in `ROLLBACK.md` in order, and stop at the first one that fails.

## Still stuck

Search the project's Issues and open a new one with the symptom, the reason code, the release and what you tried. Send fixes as Pull Requests; see
[CONTRIBUTING.md](../CONTRIBUTING.md). Remove addresses, serial numbers, host names and tokens first.
