# Rollback: `<new-release>` back to `<prior-release>`

> **Template.** Copy this file out of the repository, to the backup directory, and fill it in **before** you stop the
> service for the upgrade. [Deployment and operations](../../docs/guides/deployment-and-operations.md#release-upgrades)
> makes the backup that this page uses. Written by reading the source; nobody has run it on a real host.
> The filled-in copy names your host's values: keep it private. The links work only in the repository.

## Record

| | |
|---|---|
| Upgrade date, and who did it | `<YYYY-MM-DD>`, `<operator>` |
| Prior release (known good) | `<prior-release>` |
| New release | `<new-release>` |
| Checkout of the prior release | `<PRIOR_CHECKOUT>` |
| Backup directory (root only) | `<BACKUP_DIR>` |
| Copy of the backup on another machine | `<where>` |
| Install root | `<INSTALL_ROOT>` |
| Prior audio image | `sha256:<prior-audio-image-id>` |
| Prior dashboard image | `sha256:<prior-dashboard-image-id>` |
| Prior patched Music Assistant image | `sha256:<prior-music-assistant-image-id>` |
| Prior carrier image | `sha256:<prior-carrier-image-id>` |
| Did the network helper change? | `<yes or no>` |
| Did the Music Assistant image change? | `<yes or no>` |
| Did the device policy or the wiring change? | `<yes or no>` |

## When to roll back

- The state is `terminal` or `exhausted`, and the cause is the new release.
- The service is `ready`, but playback or a safety limit does not work as before.

**Do not roll back** for `waiting_for_dhcp` or `waiting_for_device`. Those are the router and the DAC, and the service
continues by itself. Do not restart in a loop.

## Steps

**Turn the amplifier off first.** Run the steps in a root shell (`sudo -i`), in order. Stop at the first one that fails.

### 1. Set the names

```sh
PRIOR=<prior-release>
PRIOR_CHECKOUT=<PRIOR_CHECKOUT>
BACKUP=<BACKUP_DIR>
INSTALL_ROOT=<INSTALL_ROOT>
UNIT=garage-audio-network.service
umask 077
mkdir "$BACKUP/failed-upgrade"
```

### 2. Keep the evidence, then stop

```sh
journalctl -u "$UNIT" -n 300 --no-pager > "$BACKUP/failed-upgrade/journal.txt"
cp -a "$(ls -td /var/lib/garage-audio-network/generation-* | head -1)" "$BACKUP/failed-upgrade/"
systemctl stop "$UNIT"
systemctl is-active "$UNIT"                              # expect: inactive (or failed)
docker ps --filter label=garage.audio.generation         # expect: no rows
pgrep -af 'garage_audio.audio_network --guard'           # expect: no output
```

Do not continue while a container is listed. See
[confirm that nothing is left running](../../docs/operations/uninstall.md#2-confirm-that-nothing-is-left-running).

### 3. Check that the prior images and files are intact

```sh
while read -r image; do docker image inspect --format '{{.Id}}' "$image"; done < "$BACKUP/images.txt"
sha256sum --check --quiet "$BACKUP/release.sha256" && echo "release files unchanged"
```

If an image is missing, run `docker image load --input "$BACKUP/images.tar"` and check again. The service never
downloads an image.

### 4. Put the boot configuration and the unit back

```sh
mv /etc/garage-audio/audio-boot.json "$BACKUP/failed-upgrade/"
install -o root -g root -m 0600 "$BACKUP/etc-garage-audio/audio-boot.json" /etc/garage-audio/audio-boot.json

mv "/etc/systemd/system/$UNIT" "/etc/systemd/system/$UNIT.d" "$BACKUP/failed-upgrade/"
cp -a "$BACKUP/systemd/$UNIT" "$BACKUP/systemd/$UNIT.d" /etc/systemd/system/
```

**Only if the network helper changed:**

```sh
mv /usr/local/libexec/garage-audio-network "$BACKUP/failed-upgrade/"
cp -a "$BACKUP/libexec/garage-audio-network" /usr/local/libexec/
```

Then load the units and look at the result:

```sh
systemctl daemon-reload
systemctl show "$UNIT" -p Restart -p RestartForceExitStatus -p ExecStart
```

Expect `Restart=no`, `RestartForceExitStatus=75` and the path of `<prior-release>`.

### 5. Compare the other policies

```sh
diff -r "$BACKUP/etc-garage-audio" /etc/garage-audio && echo "policies unchanged"
```

- **`docker-device.json` differs:** do not copy it back. Check every speaker cable, then follow
  [changing the speaker layout](../../docs/hardware-profiles.md#changing-the-speaker-layout). The bootstrap takes the
  old policy with `--policy "$BACKUP/etc-garage-audio/docker-device.json"`; a version 1 policy with a sub also needs
  `--sub-output`. A wrong output order can destroy a tweeter.
- **`tuning/tuning.json` differs:** decide which one you want. Install it root-owned with mode 0644.

### 6. Only if needed: put the data back

If the Music Assistant image changed, the older version may not read data that the newer one has converted. This loses
every Music Assistant change since the upgrade:

```sh
mv "$INSTALL_ROOT/state/ma" "$INSTALL_ROOT/state/ma.failed-upgrade"
cp -a "$BACKUP/ma" "$INSTALL_ROOT/state/ma"
```

For dashboard records, follow [after restoring](../../docs/operations/backup-restore.md#after-restoring). Do not copy a
DSP configuration into the worker's volume.

### 7. Check, then start once

Use the checkout of the **prior** release: another version may accept other keys.

```sh
python3 "$PRIOR_CHECKOUT/scripts/check-host-config" --installed \
  --boot-config /etc/garage-audio/audio-boot.json \
  --device-policy /etc/garage-audio/docker-device.json
```

Both lines must start with `ok`. **The next command can make sound**, because Spotify can resume by itself:

```sh
systemctl start "$UNIT"
```

If systemd refuses because of the start limit, run `systemctl reset-failed "$UNIT"` and start once more.

### 8. Verify

```sh
systemctl is-active "$UNIT"
PYTHONPATH="/opt/garage-audio/releases/$PRIOR" python3 -B -m garage_audio.audio_recovery status
```

- [ ] `active`, `state: ready` and `retries: 0`
- [ ] The dashboard opens, and the token is accepted
- [ ] Play from Spotify at a low volume: every speaker plays what it should
- [ ] `<BACKUP_DIR>` and the failed release are kept until the cause is known

If the prior release does not get to `ready` either, stop the service. The cause is probably not the release: see
[troubleshooting](../../docs/guides/troubleshooting.md).

## Result

| | |
|---|---|
| Rolled back on | `<YYYY-MM-DD hh:mm>` |
| Reason | `<state, failure class or symptom>` |
| Steps skipped, and why | `<...>` |
| Follow-up | `<...>` |
