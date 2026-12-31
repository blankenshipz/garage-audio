# Self-hosting operations runbook

How to deploy a release of Garage Audio on your own server so that you can go back, keep its security pins honest, and look after it from
day 2 on. It comes with a script that audits a deployment bundle before you install it.

| You want to | Go to |
|---|---|
| Check a bundle before a deploy | [Preflight](#preflight-before-every-deploy) |
| Stage a release, or go back | [Release and rollback](#release-and-rollback) |
| Update a pin after a binary changed | [Security and hardware pinning](#security-and-hardware-pinning) |
| Know why the service stays stopped | [Fail-closed safety policies](#fail-closed-safety-policies) |
| Do the regular checks, or reconnect the DAC | [Day-2 maintenance](#day-2-maintenance) |

**How far this is tested.** The preflight and its output were run for this page. The commands that need root, Docker, systemd or a DAC were
not: they come from the source and the existing guides. The Docker stack has not been verified on a second host; see the
[known gaps](operations/install.md#known-gaps).

This page explains the reasons and the order. The [release upgrade procedure](guides/deployment-and-operations.md#release-upgrades) has every
command, and the [operations, backup and seasonal runbook](DEPLOYMENT_OPERATIONS_RUNBOOK.md) has the checklists.

Placeholders: `<sha>` is the commit of the new release, `<prior-sha>` that of the working one, `<BACKUP_DIR>` a directory that only root can
read, `<INSTALL_ROOT>` your install root.

## Preflight before every deploy

[`ops_preflight.py`](../examples/ops-runbook-kit/ops_preflight.py) reads a directory with five files and makes five checks. It changes nothing
and needs no root, so run it on any computer with a checkout.

| Check | Passes if |
|---|---|
| `unit-restart` | The unit, with its drop-ins, has `Restart=no` and retries at most exit status 75 |
| `play-cap` | `play_cap_minutes` is 1 to 240 |
| `pins-and-modes` | The boot configuration has the schema of the runtime, all release files come from one release, and no declared mode is too broad |
| `device-outputs` | The device policy is valid, and the CamillaDSP configuration feeds exactly its outputs |
| `dsp-safety` | The [DSP linter](dsp-linter.md) and the [tighter limits below](#speaker-protection-limits) accept the configuration |

A healthy bundle:

```console
$ python3 examples/ops-runbook-kit/ops_preflight.py --bundle examples/ops-runbook-kit/bundles/healthy-release
Bundle: healthy-release
[PASS] unit-restart: Restart=no, 0 drop-in(s)
[PASS] play-cap: play_cap_minutes=240, limit 240
[PASS] pins-and-modes: 8 frozen files pinned, 3 installed modes declared
[PASS] device-outputs: outputs [1, 2, 3, 4] of 8 channels
[PASS] dsp-safety: linter verdict pass, 4 outputs
Result: PASS (0 violations, 0 warnings)
```

A bundle that must not be installed. The exit status is 1:

```console
$ python3 examples/ops-runbook-kit/ops_preflight.py --bundle examples/ops-runbook-kit/bundles/misconfigured-release
Bundle: misconfigured-release
[FAIL] unit-restart: Restart=always, 0 drop-in(s)
  violation restart_policy: Restart=always restarts after a security, DAC or policy stop. Required: Restart=no.
[FAIL] play-cap: play_cap_minutes=480, limit 240
  violation play_cap: play_cap_minutes is 480. Required: a whole number from 1 to 240.
[FAIL] pins-and-modes: 8 frozen files pinned, 3 installed modes declared
  violation mode_too_broad: audio-boot.json: mode 0644 is broader than 0600.
  violation mode_too_broad: docker-device.json: mode 0666 is broader than 0444.
[PASS] device-outputs: outputs [1, 2, 3, 4] of 8 channels
[FAIL] dsp-safety: linter verdict fail, 4 outputs
  violation linter_cut_only: Output 2: the chain reaches +10.27 dB at 44.94 Hz; the limit is 0 dB. Output 3: the chain reaches +10.27 dB at 44.94 Hz; the limit is 0 dB. Output 2: Filter woofer_eq boosts by 10.27 dB on its own. Output 3: Filter woofer_eq boosts by 10.27 dB on its own.
  violation linter_limiter: Output 0: the limiter allows +3 dBFS. Output 1: the limiter allows +3 dBFS. Output 2: the limiter allows +3 dBFS. Output 3: the limiter allows +3 dBFS.
  violation limiter_range: output_limiter: clip_limit 3.0 dBFS is outside -12.0 to -0.1 dBFS.
  violation eq_boost: woofer_eq: gain +9 dB. EQ and trims only cut (0 dB or less).
  violation shelf_q: woofer_eq: Q 1.2 overshoots. A shelf needs a Q of 0.7071 or less (slope 12 dB/octave).
Result: FAIL (9 violations, 0 warnings)
```

The self-test, which fails if a check stops catching what it should:

```console
$ python3 examples/ops-runbook-kit/ops_preflight.py --verify
[OK] healthy-release: 0 violations (expected 0), 0 warnings (expected 0)
[OK] misconfigured-release: 9 violations (expected 9), 0 warnings (expected 0)
  unit-restart: restart_policy
  play-cap: play_cap
  pins-and-modes: mode_too_broad, mode_too_broad
  dsp-safety: linter_cut_only, linter_limiter, limiter_range, eq_boost, shelf_q
Verify: PASS
```

To audit your own files, see [the kit](../examples/ops-runbook-kit/README.md#audit-your-own-bundle). Keep that bundle out of the repository.
`policy.json` belongs to the kit: the service never reads it.

**A pass is about form.** It does not prove that a hash is the right one, that an image exists, or that a cable is in the right socket.

## Release and rollback

**A release is a directory that never changes.** An upgrade adds a new one and points the host to it:

```text
/opt/garage-audio/releases/<prior-sha>/   the working release: do not touch
/opt/garage-audio/releases/<sha>/         the new release: root-owned, not group or world writable
/etc/garage-audio/audio-boot.json         pins the files and images of ONE release
.../garage-audio-network.service.d/       recovery.conf: ExecStart names the same release
<BACKUP_DIR>/                             host files, state, images, ROLLBACK.md
```

The boot configuration pins every Compose file, the environment file and the DHCP hook by sha256, and every image by id. If you edit a release
in place, the next start refuses it with `frozen input changed`, and you no longer have a version that is known to work.

### 1. Stage, while the music plays

- [ ] Tag and save the running images **before** you build new ones: a build moves the `:local` tag. Use the
      [script in the upgrade guide](guides/deployment-and-operations.md#1-prepare-while-the-music-plays), which writes `images.txt` and
      `images.tar`.
- [ ] Build the new images and note their ids.
- [ ] Create `/opt/garage-audio/releases/<sha>/` as in [install steps 7 and 8](operations/install.md#7-frozen-inputs-and-boot-configuration).
- [ ] Write the new boot configuration as a candidate **outside** `/etc/garage-audio`.
- [ ] Audit it, first the bundle, then with the validator of the new checkout:

  ```sh
  python3 examples/ops-runbook-kit/ops_preflight.py --bundle <your-private-bundle>
  python3 scripts/check-host-config \
    --boot-config <your-private-bundle>/audio-boot.json --device-policy <your-private-bundle>/docker-device.json
  ```

- [ ] Copy [`ROLLBACK.example.md`](../examples/deploy/ROLLBACK.example.md) to `<BACKUP_DIR>/ROLLBACK.md` and fill in the record: both releases,
      the four prior image ids, and whether the network helper, the Music Assistant image or the wiring changes. **Write it now.** During an
      outage you will not remember which image was the good one.

### 2. Stop, then back up

Turn the amplifier down, stop the service, and check that `docker ps --filter label=garage.audio.generation` shows no rows. Then save these
parts with the [backup commands](guides/deployment-and-operations.md#2-stop-and-back-up):

| Part | Why |
|---|---|
| `garage-audio backup` archive | Rooms, measurements and profiles. Check it with `garage-audio backup verify` |
| `<INSTALL_ROOT>/state/ma` | Accounts, queues and the Spotify login. A copy made while Music Assistant runs may be inconsistent |
| `/etc/garage-audio`, the unit with its drop-ins, the network helper | The host files the prior release ran with |
| `release.sha256` | Shows later that nobody changed the prior release |

**The backup holds credentials.** Keep it root-only, and a second, encrypted copy on another machine.

### 3. Switch, start once, listen

- [ ] Install `audio-boot.json` and change `ExecStart` in the recovery drop-in **together**. One release cannot always read the configuration
      of another.
- [ ] Run `systemctl daemon-reload`, then check the installed files, including owner and mode:

  ```sh
  sudo python3 scripts/check-host-config --installed \
    --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json
  ```

- [ ] Start once with `sudo systemctl start garage-audio-network.service`. **This can make sound**, because Spotify can resume by itself.
- [ ] Do the [health checks](guides/deployment-and-operations.md#routine-health-checks) and listen to every speaker at a low volume.
- [ ] Keep the prior release, its images and the backup until the new one has survived a reboot and some days of use.

### 4. Go back

Go back if the state is `terminal` or `exhausted` **because of the new release**, or if playback or a safety limit is wrong. Do not go back for
`waiting_for_dhcp` or `waiting_for_device`: those are the router and the DAC.

Follow your `ROLLBACK.md` in order. Two points matter most:

- **Do not simply copy `docker-device.json` back.** If it differs from the backup, check every speaker cable first. A wrong output order can
  destroy a tweeter.
- Check with the **prior** checkout, then start once.

The [rollback contract](docker-rollback.md) says what a rollback has to preserve.

### Do not prune, and do not restart the Docker daemon

A home server usually runs more than this. Both commands act on the whole host.

**`docker system prune`**

- While the service is stopped, nothing protects its containers and networks.
- After an upgrade, no container uses the prior images, so `--all` deletes exactly the ones you need to go back. Without `--all`, images that
  lost their tag are deleted.
- The service never downloads an image, and a rebuild has another id. Without the pinned images it cannot start.
- A volume prune can delete the accepted DSP configuration, and any prune also reaches your other applications.

**Restarting the Docker daemon**

- Containers of every application on the host normally stop with it, unless live restore is on.
- The unit has `Requires=docker.service`, so systemd stops the audio service too, or restarts it with Docker. A start can make sound.
- It does not repair a pin, DAC or policy problem.

If the disk is full, look with `sudo docker system df` and remove **single** images by id, after you compare them with `audio-boot.json` and
`<BACKUP_DIR>/images.txt`. If Docker itself needs a restart, plan it: amplifier off, audio service stopped, other applications considered.

## Security and hardware pinning

Two files exist only on your host. They are not in Git, and a deploy must not replace them with a template.

| File | Owner, mode | What it pins | With a release |
|---|---|---|---|
| `/etc/garage-audio/audio-boot.json` | root, **0600** | Release files, image ids, the network identity and the receiver binary | Changes |
| `/etc/garage-audio/docker-device.json` | root, **0444** | The one DAC that may be opened, and which outputs are wired | Stays, unless DAC or wiring change |

- The service refuses an `audio-boot.json` with any group or world permission.
- The worker reads `docker-device.json` as another user, so it is readable for all, but writable for nobody. The runtime refuses a file that
  group or world can write.
- Never publish either file. In an issue, replace the values with `<placeholders>`.

### What the receiver pin does

The Spotify Connect receiver is a third-party binary that is not in this repository. It can change without a change of yours, for example
through an update of Music Assistant.

`receiver_binary_sha256` closes that gap. The lifecycle owner finds the process that really owns the receiver's control socket, hashes the
**executable of that process**, and compares. If it differs, it stops with `actual public receiver binary pin differs`. A swapped binary
therefore cannot silently get network access and the control of your playback.

**Limits:** the pin says "the same file as the one you accepted". It does not say that the file was good when you accepted it.

### Update a pin safely

A pin that no longer matches is a question: *who changed this binary?* **Do not answer it by copying the new hash from the host into the
configuration.** That would accept whatever is there.

1. **Leave the service stopped.** Save the journal and the newest receipt.
2. **Find the reason.** Did you update Music Assistant or its image, or start a new download of the receiver? If nothing explains the change,
   treat it as a possible compromise: do not start, and keep the file as evidence.
3. **Get the expected hash from somewhere else.** Download the same version from its publisher on another machine, and compare with a checksum
   or signature of the publisher if there is one. This project cannot give you a hash: it does not document the
   [origin and version of the binary](operations/install.md#known-gaps). If you cannot confirm it independently, go back to the prior binary.
4. **Hash the file on the host,** without starting it:

   ```sh
   sudo sha256sum <INSTALL_ROOT>/state/ma/soloist/soloist
   ```

   This is the documented path. That the plugin runs exactly this file is not verified for a fresh installation, but the owner checks the
   running process anyway.
5. **Continue only if both hashes are equal.** Compare all 64 characters with a command, not by eye:

   ```sh
   [ "<sha256-from-publisher>" = "<sha256-on-host>" ] && echo same || echo DIFFERENT
   ```

6. **Change only this key,** in a candidate that only root can read, and look at the difference:

   ```sh
   sudo install -o root -g root -m 0600 /etc/garage-audio/audio-boot.json <BACKUP_DIR>/audio-boot.previous.json
   sudo install -o root -g root -m 0600 /etc/garage-audio/audio-boot.json <BACKUP_DIR>/audio-boot.candidate.json
   sudoedit <BACKUP_DIR>/audio-boot.candidate.json
   sudo diff <BACKUP_DIR>/audio-boot.previous.json <BACKUP_DIR>/audio-boot.candidate.json    # expect: one line changed
   sudo python3 scripts/check-host-config --boot-config <BACKUP_DIR>/audio-boot.candidate.json
   ```

7. **Install it, check, and start once** with the amplifier down:

   ```sh
   sudo install -o root -g root -m 0600 <BACKUP_DIR>/audio-boot.candidate.json /etc/garage-audio/audio-boot.json
   sudo python3 scripts/check-host-config --installed --boot-config /etc/garage-audio/audio-boot.json
   sudo systemctl start garage-audio-network.service
   ```

8. **Write down** the date, the version, the source of the hash and the reason.

For `docker-device.json`, do not edit a serial until it works. Use the [device bootstrap](operations/install.md#5-device-bootstrap), and
[changing the speaker layout](hardware-profiles.md#changing-the-speaker-layout) if the wiring changed.

## Fail-closed safety policies

The rule behind all of them: **if it is not known to be safe, it stays silent until a person has looked.**

### `Restart=no`

systemd sees an exit status, not a reason. It cannot tell a crash from another DAC on the same port, a changed binary or a broken policy. A
restart loop would repeat the fault, and each start can open the DAC and make sound.

| Exit | Meaning | Who acts |
|---|---|---|
| **1** | Security, ownership, DAC identity, permission or policy stop, an unknown failure, or used-up retries | You |
| **75** | A temporary problem while starting, such as Docker or the network not being ready | systemd, through `RestartForceExitStatus=75` in the recovery drop-in: after 60 seconds, at most 4 starts in 30 minutes |

A missing DHCP lease, or a DAC that is off at the start, is no exit at all: the service waits inside and continues by itself.

- **Never add `Restart=always` or `Restart=on-failure`,** also not in a drop-in, and no watchdog or Compose restart policy.
- After an exit 1, read `journalctl -u garage-audio-network.service -n 50 --no-pager`, fix the cause, and start **once**.

`systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus` should print `Restart=no` and `RestartForceExitStatus=75`.
More: [why systemd is not the safety net](audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

### The 4-hour play cap

Playback ends after at most **240 minutes**, so a forgotten system does not play all night. The worker enforces it (`MAX_PLAY` in
`garage_audio/audio_container.py`). No setting, scene or tool extends it, and a pause does not either. A sleep timer can only be shorter.

It is not a limit per day: a new Play starts a new 4 hours. The `play_cap_minutes` of a bundle records your plan and changes nothing on the host.
A plan above 240 is refused, because someone then relies on something that will not happen.

### Speaker protection limits

| Limit | Value | Preflight |
|---|---|---|
| Limiter, last on every output | -12.0 to -0.1 dBFS | Yes |
| EQ | Cut only, 0 dB or less | Yes |
| Shelf Q | 0.7071 or less. Above that, a shelf overshoots, which is a boost | Yes |
| Tweeter high-pass in a bi-amp system | Mandatory, 800 Hz or higher | Yes, for the tweeters you name |
| Sub delay | 0 to 20 ms, never negative | Yes, for every delay filter |
| High-pass of a ported sub | At least max(18.0 Hz, 0.7 × Fb), where Fb is the tuning of the port | Yes, if you name the sub and its tuning |

Know where each one applies:

- **The live worker enforces the first five itself,** whatever a client asks for.
- **The ported-sub limit is yours to set.** The worker does not know that your sub has a port, and its default high-pass is 20 Hz. For a port at
  35 Hz you need at least 24.5 Hz: set `sub_highpass_hz` in the
  [owner's policy](SPEAKER_SAFETY_ARCHITECTURE.md#5-subsonic-protection-for-ported-subs). The preflight is stricter here than the linter alone, which
  asks for 0.65 × Fb.
- **800 Hz is a floor, not a recommendation.** Many tweeters need 2000 Hz or more. Take the value from the data sheet and set it as
  `tweeter_hpf_floor_hz`.
- **The worker builds its own CamillaDSP configuration.** `camilladsp.yml` in a bundle is a file for review; installing it is not a step of a
  deploy.

Do not loosen a limit to make a check pass. Details: [speaker safety architecture](SPEAKER_SAFETY_ARCHITECTURE.md).

## Day-2 maintenance

### Before every deploy

- [ ] `python3 examples/ops-runbook-kit/ops_preflight.py --verify` passes in the **new** checkout.
- [ ] `--bundle <your-private-bundle>` shows 0 violations, and you can explain every warning.
- [ ] `ROLLBACK.md` is filled in, and the prior images are in `images.tar`.

In a script, let the exit status decide:

```sh
python3 examples/ops-runbook-kit/ops_preflight.py --bundle <your-private-bundle> || exit 1
```

### Every month: disk and logs

These commands only read:

```sh
df -h / /var/lib/docker
sudo docker system df
sudo du -sh /var/lib/garage-audio-network
journalctl --disk-usage
journalctl -u garage-audio-network.service --since "30 days ago" -p warning --no-pager
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus
```

| What grows | What to do |
|---|---|
| Receipts in `/var/lib/garage-audio-network` | Usually nothing: old ones are removed at the next start |
| Images of earlier builds | Remove single ones by id, never the running or the prior release |
| Backups | Keep the last known-good one, and one copy on another machine |
| The system journal | Limit it for the whole host with `SystemMaxUse=` in `journald.conf` |

More: [the disk fills up](guides/everyday-operations.md#the-disk-fills-up). Also run and verify a `garage-audio backup`.

### USB DAC reconnect checklist

- [ ] Turn the amplifier **off** first. Plugging in a DAC can send a loud pop to the speakers.
- [ ] Use the same USB port and cable. A policy can be bound to a port.
- [ ] Switch the DAC on and check that the system sees it: `cat /proc/asound/cards`. The card number may change; the service does not use it.
- [ ] Compare the speaker cables with `outputs` in `docker-device.json`. The sockets count from 1.
- [ ] Read the state, then act:

  | State | What to do |
  |---|---|
  | `waiting_for_device` | Wait up to 5 minutes. The service continues by itself |
  | Playback stopped with `device_missing` | Restart the service **once**: `sudo systemctl restart garage-audio-network.service`. It can still say `ready` |
  | `terminal` | Stop. Another device, serial, port or permission was found: [device identity failures](guides/troubleshooting.md#device-identity-failures) |

- [ ] Turn the amplifier on at a low volume, and listen to each speaker.

### Share what you learned

Few people run this on hardware of their own, so your report helps the next one: a DAC that works, a step that was missing, or a rollback you
really had to do.

- **A bug, a question or a deployment tip:** [open an issue](https://github.com/blankenshipz/garage-audio/issues).
- **A correction or a new example bundle:** [open a pull request](https://github.com/blankenshipz/garage-audio/pulls). See
  [contributing](../CONTRIBUTING.md).

Leave out IP addresses, serials, MAC addresses, user names, tailnet names, tokens and real hashes. Never attach a receipt, `audio-boot.json` or
a backup. Report a security problem privately, as described in the [security policy](../SECURITY.md).

## Related

- [Deployment and operations](guides/deployment-and-operations.md): every command of an upgrade
- [Operations, backup, rollback and seasonal maintenance](DEPLOYMENT_OPERATIONS_RUNBOOK.md): checklists over the year
- [Frozen boot transaction](audio-boot.md): what the lifecycle owner does with the boot configuration
- [Audio recovery](audio-recovery.md): states, retries and notifications
- [Troubleshooting](guides/troubleshooting.md): from a message to a cause
