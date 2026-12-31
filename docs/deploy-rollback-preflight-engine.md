# Deploy and rollback preflight engine

Is this release safe to deploy on your own server, and can you get back if it is not? You describe the planned deployment in JSON. The
engine checks the host pins, the restart policy, the candidate DSP and the way back, and writes a rollback checklist. The code is in
`garage_audio/deploy_rollback_preflight_engine.py` and needs only the Python standard library.

**It judges your description, not your host.** It never runs Docker or systemctl, changes no file and plays nothing. If the description
is wrong, so is the result, so [collect the facts](#collect-the-facts) freshly before every deployment.

The procedure around it is in the [deployment operations runbook](DEPLOYMENT_OPERATIONS_RUNBOOK.md).

## Quick start

Run the commands from the root of a full checkout. `...` marks lines that are left out here.

```sh
python3 -m garage_audio.deploy_rollback_preflight_engine --preset clean_release_ready
```

```text
Deploy preflight: READY (clean_release_ready)
  Checks         13 OK, 0 WARN, 0 CRITICAL
  Terminal stop  no (Restart=no)
Findings:
  [OK] host_pins/audio_boot_mode: audio-boot.json has mode 0600.
  [OK] host_pins/docker_device_mode: docker-device.json has the read-only mode 0444.
  [OK] host_pins/receiver_sha256: The receiver binary is the pinned one.
...
Read-only: the description was judged, not the host. Nothing was deployed, changed or played.
exit 0
```

| Status | Meaning | Exit |
|---|---|---|
| `READY` | Every check is OK | 0 |
| `WARN` | At least one warning, nothing critical. Decide yourself | 1 |
| `BLOCKED` | At least one critical finding. Do not deploy | 1 |
| `BLOCKED_PIN_MISMATCH` | The receiver binary is not the pinned one. Wins over `BLOCKED`, and `terminal_stop` is true | 1 |
| `REFUSED` | Unsafe or invalid request, or wrong arguments. Nothing was judged | 2 |

`terminal_stop` is true only for a receiver mismatch. With `--json`, a refusal is a JSON object on stdout. In every output mode it is
also one line on stderr. Wrong command line arguments give only the usage text on stderr.

## Host pins and permissions

| File | Mode | Why |
|---|---|---|
| `/etc/garage-audio/audio-boot.json` | Exactly **0600** | It pins the release, its images and the receiver. The service refuses it if group or others have access |
| `/etc/garage-audio/docker-device.json` | **0444**; 0440 and 0400 are accepted | It names the DAC and which output feeds which speaker. A changed output order can send bass to a tweeter |

Any other mode of the first file is critical. For the second, any write permission is critical, also for the owner, and another
read-only mode is a warning.

```sh
python3 -m garage_audio.deploy_rollback_preflight_engine --preset bad_permissions_world_readable_boot
```

```text
Deploy preflight: BLOCKED (bad_permissions_world_readable_boot)
  Checks         12 OK, 0 WARN, 1 CRITICAL
...
  [CRITICAL] host_pins/audio_boot_mode: audio-boot.json has mode 0644. Group or others have access. It must be exactly 0600.
...
exit 1
```

### When the receiver hash does not match

`receiver_binary_sha256` in `audio-boot.json` pins the program that may feed audio to your amplifiers. A different hash can be a harmless
update of Music Assistant. It can also be a damaged or replaced binary. **The hash cannot tell you which, so a person has to decide:**

1. **Confirm the new binary.** Find out which update brought it and where it comes from. Only then change the pin deliberately.
2. **Or restore the pinned binary**, for example by going back to the preserved image.

The engine never offers the observed hash as the new pin. A script that copies it into the file would accept any binary, and the pin
would protect nothing. See also [troubleshooting](TROUBLESHOOTING_AND_DIAGNOSTICS.md).

```sh
python3 -m garage_audio.deploy_rollback_preflight_engine --preset receiver_sha256_pin_mismatch --json
```

```text
{
  "schema_version": 1,
  "engine": "deploy_rollback_preflight_engine",
  "preset": "receiver_sha256_pin_mismatch",
  "applied": false,
  "status": "BLOCKED_PIN_MISMATCH",
  "ok": false,
  "terminal_stop": true,
  "restart_policy": "Restart=no",
...
exit 1
```

## Why Restart=no matters

The service stops with exit 1 when security, the DAC identity or a policy is in doubt. That stop must last until somebody has looked.
`Restart=always` or `on-failure` would start it again into the same fault, possibly with sound each time. So everything except the exact
text `no` is critical, and `allow_systemd_restart: true` is refused.

The shipped recovery drop-in with `RestartForceExitStatus=75` is fine: it retries only temporary startup failures, and `Restart` stays
`no`. More in the [runbook](DEPLOYMENT_OPERATIONS_RUNBOOK.md#why-restartno-exists).

The play cap is at most 240 minutes. A higher value is refused, a missing one is a warning.

## The candidate DSP configuration

The candidate goes through the [DSP linter](dsp-linter.md), and only a pass **without any warning** is accepted. A boost that headroom
covers is therefore critical here. In addition, every filter in the file has to stay within these bounds, even if it is not in use:

- EQ gain at or below 0.0 dB
- Shelf Q at or below 0.7071
- Every limiter from -12.0 to -0.1 dBFS

**Name your tweeters and ported subwoofers.** The linter cannot see what is connected, and it skips the protection checks for speakers
you do not name. The finding lists what was not checked.

YAML is read by the reader of the [linter example](../examples/dsp-linter/lint_dsp_config.py), which is why a full checkout is needed. It
does not support anchors, tags or block text. What it cannot read is a critical finding. `candidate_dsp_config` takes a JSON object
instead and works without the reader.

## The way back

| Check | OK | Otherwise |
|---|---|---|
| Backup directory | Recorded | Critical |
| `ROLLBACK.md` | Present, from [this template](../examples/deploy/ROLLBACK.example.md) | Critical |
| Prior release | Recorded | Critical |
| Preserved images | At least one tag | Critical. The images are built on the host and cannot be downloaded again |
| Free disk space | 5.0 GB or more | Warning from 2.0 GB, critical below that |

```sh
python3 -m garage_audio.deploy_rollback_preflight_engine --preset missing_rollback_and_low_disk
```

```text
Deploy preflight: BLOCKED (missing_rollback_and_low_disk)
  Checks         10 OK, 0 WARN, 3 CRITICAL
...
  [CRITICAL] rollback/rollback_md: ROLLBACK.md is missing. Write it before the deployment, not when something is broken.
...
  [CRITICAL] rollback/free_disk_gb: 1.5 GB free; 5 GB or more is OK, less than 2 GB blocks. Remove single old images by id; never prune.
...
exit 1
```

### Rollback checklist

`--checklist` prints eight ordered steps with your backup directory, prior release and image tags. Save it next to `ROLLBACK.md`, which
wins if the two differ. What you did not record is marked `NOT RECORDED`. The exit status is still that of the preflight.

```sh
python3 -m garage_audio.deploy_rollback_preflight_engine --preset clean_release_ready --checklist
```

```text
# Rollback checklist

Run the steps in this order, in a root shell. Never prune Docker and never reboot on the way.

## 1. Stop the service

- [ ] Turn the amplifier down first. Afterwards docker ps must show no rows.
...
## 7. Start once with Restart=no
...
systemctl start garage-audio-network.service
...
exit 0
```

## Forbidden commands

A `deploy_plan` with one of these is refused, not only marked:

- **Any Docker or Podman prune**, such as `docker system prune`, `docker image prune` or `docker builder prune`. While the service is
  stopped, nothing protects the old images and volumes.
- **A reboot**: the word `reboot` anywhere, `shutdown -r` or `init 6`. It starts the audio service with nobody watching.

Case, extra spaces, quotes, continued lines and options in between make no difference. The search is strict on purpose: a comment that
mentions a reboot is refused too. **It is a text search, not a sandbox.** It does not look into scripts that the plan calls, and it does
not know other destructive commands such as `docker rmi`.

```sh
python3 -m garage_audio.deploy_rollback_preflight_engine --preset unsafe_docker_prune_in_plan --json
```

```text
{
  "schema_version": 1,
  "engine": "deploy_rollback_preflight_engine",
  "ok": false,
  "status": "REFUSED",
  "error": {
    "code": "forbidden_prune",
    "message": "deploy_plan: command 2 is forbidden: a Docker prune can delete the images and volumes that a rollback needs"
  }
}
refused: deploy_plan: command 2 is forbidden: a Docker prune can delete the images and volumes that a rollback needs
exit 2
```

## Your own deployment

### Collect the facts

These commands only read. Run them on the audio host:

```sh
sudo stat -c '%a %n' /etc/garage-audio/audio-boot.json /etc/garage-audio/docker-device.json
sudo grep receiver_binary_sha256 /etc/garage-audio/audio-boot.json
systemctl show garage-audio-network.service -p Restart
docker image ls
df -h /
```

For `observed_receiver_sha256`, run `sha256sum` on the receiver binary that is really in use. Do not copy the pinned value: that would
make the check pointless.

### Write the input

Use `--input FILE`, or `--input -` for the standard input. **Without `--preset` nothing is assumed**, so leave the preset out for a real
deployment: a field you forget then becomes a finding. With a preset, your fields replace its values, which is useful to try things:

```sh
echo '{"free_disk_gb": 4.99}' | python3 -m garage_audio.deploy_rollback_preflight_engine --preset clean_release_ready --input -
```

```text
Deploy preflight: WARN (clean_release_ready)
  Checks         12 OK, 1 WARN, 0 CRITICAL
...
  [WARN] rollback/free_disk_gb: 4.99 GB free; 5 GB or more is OK, less than 2 GB blocks. Remove single old images by id; never prune.
...
exit 1
```

| Field | Value | If missing |
|---|---|---|
| `audio_boot_mode` | `"0600"`, `"0o600"` or the integer 384. The integer 600 is a different mode | Critical |
| `docker_device_mode` | As above, for example `"0444"` | Critical |
| `pinned_receiver_sha256` | 64 lowercase hexadecimal characters. Uppercase is refused | Refused |
| `observed_receiver_sha256` | As above | Refused |
| `systemd_restart` | `"no"` | Critical |
| `play_cap_minutes` | 1 to 240 | Warning |
| `candidate_dsp_yaml` | The CamillaDSP configuration as text | Critical, unless the next one is given |
| `candidate_dsp_config` | The same as an object. Giving both is refused | See above |
| `speaker_mode` | `stereo`, `2.1`, `2.2` or `biamp`, for the linter | Not used |
| `tweeter_channels` | List of output numbers or labels | High-pass check can be skipped |
| `tweeter_hpf_floor_hz` | 800 to 20000 | 800 |
| `ported_sub_channels` | List of output numbers or labels | Subsonic check is skipped |
| `port_tuning_hz` | 5 to 200 | Not used |
| `backup_dir` | Path of the backup | Critical |
| `rollback_md_present` | `true` or `false` | Critical |
| `prior_release_tag` | Name of the release to go back to | Critical |
| `preserved_image_tags` | List of image tags | Critical |
| `free_disk_gb` | 0 or more. Negative is refused | Critical |
| `deploy_plan` | List of commands, or one string | Warning |
| `bypass_pin_check` | Only `false`; `true` is refused | Not used |
| `allow_systemd_restart` | Only `false`; `true` is refused | Not used |

An unknown field is refused, so that a typing error cannot hide a check.

## Presets

All values are synthetic. `--list-presets` prints this list.

| Preset | Result | Exit |
|---|---|---|
| `clean_release_ready` | `READY` | 0 |
| `receiver_sha256_pin_mismatch` | `BLOCKED_PIN_MISMATCH` | 1 |
| `missing_rollback_and_low_disk` | `BLOCKED` | 1 |
| `bad_permissions_world_readable_boot` | `BLOCKED` | 1 |
| `boosted_eq_candidate` | `BLOCKED` | 1 |
| `tight_disk_space` | `WARN` | 1 |
| `unsafe_bypass_pin_check` | Refused | 2 |
| `unsafe_systemd_restart_always` | Refused | 2 |
| `unsafe_docker_prune_in_plan` | Refused | 2 |

## Safety bounds

These are fixed. No field, preset or option changes them, and every report repeats them in `safety_bounds`.

| Bound | Value |
|---|---|
| `audio-boot.json` | 0600 |
| `docker-device.json` | 0444, 0440 or 0400 |
| systemd | `Restart=no` |
| Play cap | At most 240 minutes |
| EQ gain | At most 0.0 dB |
| Shelf Q | At most 0.7071 |
| Limiter | -12.0 to -0.1 dBFS |
| Free disk space | 5.0 GB OK, below 2.0 GB critical |

`READY` means that the description has no known problem. It does not prove that a backup can be restored, that an image starts or that
the speakers are wired as described. Turn the amplifier down before the first start, and listen to every speaker.
