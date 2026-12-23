# Backup and restore

`garage-audio backup` saves this host's own records and policies into one private file.
`garage-audio restore` checks such a file and unpacks it into a new directory; you then put
the files into place by hand. Neither command stops a service, starts one or makes sound.

Tested with synthetic data only. The steps under [After restoring](#after-restoring) have not
been run on a real installation.

## What is in a backup

| In the archive | Comes from | Contents |
|---|---|---|
| `state/` | The dashboard state directory, `GARAGE_DASHBOARD_DATA_DIR` | Rooms, measurements, listening profiles, saved sound profiles, agent conversations and other dashboard records |
| `config/` | `/etc/garage-audio` | `audio-boot.json`, `docker-device.json` and `tuning/tuning.json`, if they exist and are readable |
| `worker/` | Only with `--worker-evidence DIR` | The accepted DSP configuration and the tuning audit log |
| `manifest.json` | Written by the command | Size and SHA-256 of every file, and the list of what was skipped |

**Keep the archive private.** It contains your device serial, network interface and
conversations. It is not encrypted; its mode is 0600.

## What is not in a backup

- **Music Assistant's own data**: its accounts, library, players, queues and settings, and the
  Spotify Connect login. Music Assistant keeps them in the directory named by
  `GARAGE_MA_STATE_DIR` in your environment file, which is `/data` in its container. For
  example: `/srv/garage-audio/state/ma`. Save that directory separately, while Music Assistant
  is stopped. It contains credentials.
- **Your music files** (`GARAGE_MUSIC_DIR`).
- **Credentials**: the dashboard token, Music Assistant tokens and agent keys. Everything in a
  directory named `auth` or `approvals` is left out, and so is every file or directory whose
  name:
  - contains `token`, `secret`, `password`, `passwd`, `passphrase`, `credential`, `human`,
    `api-key` or `private-key` (also written with `_`, `.` or nothing in place of the hyphen);
  - ends in `.key`, `.pem`, `.p12` or `.pfx`, also with `~` or one more extension after it;
  - starts with `id_rsa`, `id_dsa`, `id_ecdsa` or `id_ed25519`;
  - is `.env` or starts with `.env.`, or is `netrc`, `.netrc` or `_netrc`;
  - is `auth`, `oauth`, `authorization`, `bearer`, `cookie` or `cookies`, with or without one
    extension.

  Only names are checked: a credential in a file with another name, or a secret typed into a
  conversation, is saved.
- The environment file, Compose files, images and systemd units.
- Links, sockets, devices, lock files and temporary files.

The command lists what it skipped below those directories. Read that list once.

## Making a backup

```sh
sudo "$(command -v garage-audio)" backup --state /srv/garage-audio/state/dashboard/data --output /root
```

**A full backup normally needs root**, because `audio-boot.json` is readable only by root.
Without root and without `--config-dir`, unreadable policies are skipped and reported, and the
command still succeeds. With `--config-dir`, an unreadable policy is an error.

The command never replaces a file, and nothing over 16 MiB per file, 512 MiB in total or
20,000 files is accepted. To be sure that no record changes halfway, make the backup while
nobody uses the dashboard.

For the DSP records, find the evidence volume with `docker volume ls` (its name ends in
`audio-evidence`) and its directory with `docker volume inspect`, and pass that directory as
`--worker-evidence`.

Check the file, and copy it to another machine:

```sh
sudo "$(command -v garage-audio)" backup verify /root/garage-audio-backup-<UTC>.tar.gz
```

The check finds damage. It does not prove who made the file, so restore only archives you
kept yourself.

## Restoring

```sh
sudo "$(command -v garage-audio)" restore /root/garage-audio-backup-<UTC>.tar.gz --output /root/garage-audio-restored
```

The command verifies the archive, creates the directory (mode 0700, files 0600), checks every
file again while writing it, and prints the next steps. It refuses:

- a directory that exists. There is no `--force`;
- a directory below `/etc`, `/var/lib/docker` or `GARAGE_DASHBOARD_DATA_DIR`;
- a directory inside any dashboard state directory, recognised by its `application.lock` or
  `control-audit.jsonl`. This also works under `sudo`, which normally drops the variable;
- an archive with any mismatch, without files, or with a manifest schema it does not know;
- an archive with a name that no version of `backup` writes: a name containing `token`,
  `secret`, `password`, `credential` or `human` or ending in `.key`, anything in a directory
  named `auth` or `approvals`, and lock and temporary files. `backup verify` refuses these too.

Again, only names are checked, not what the files contain. Names that only newer versions of
`backup` leave out, such as `.env`, are still accepted, so that older archives can be restored.
A file in `config/` or `worker/` that this version does not know gives a warning and is
unpacked. Check it before you use it.

`backup --output` refuses the same live locations. Docker's storage is recognised only at
`/var/lib/docker`: a custom `data-root` or rootless Docker is not detected, so do not name a
directory inside it.

After a failure the new directory is removed. An archive written by a newer version gives a
warning and is unpacked.

### After restoring

Nothing below is done for you. `<state-dir>` is your `GARAGE_DASHBOARD_DATA_DIR`.

1. Stop the dashboard. Dashboard alone: `docker stop garage-audio-dashboard`. Full stack:
   `sudo systemctl stop garage-audio-network.service`, which also stops the music.
2. Move the current state aside. Do not delete it:

   ```sh
   sudo mv <state-dir> <state-dir>.before-restore
   ```

3. Copy the records into place with the dashboard's uid, 1000:

   ```sh
   sudo install -d -o 1000 -g 1000 -m 0750 <state-dir>
   sudo cp -R /root/garage-audio-restored/state/. <state-dir>/
   sudo chown -R 1000:1000 <state-dir>
   ```

4. Compare each file in `config/` with the installed one, and install only what you want back.
   The serial, network interface and image IDs must match this host. For example:

   ```sh
   sudo install -o root -g root -m 0600 /root/garage-audio-restored/config/audio-boot.json \
     /etc/garage-audio/audio-boot.json
   ```

   Use mode 0444 for `docker-device.json`. Then check them, from a checkout:

   ```sh
   sudo scripts/check-host-config --installed --boot-config /etc/garage-audio/audio-boot.json \
     --device-policy /etc/garage-audio/docker-device.json
   ```

   Add `--tuning /etc/garage-audio/tuning/tuning.json` if you use that file.
5. **Do not copy the DSP configuration into the worker.** Restore a snapshot with the agent
   tool `dsp_snapshot_restore` if your version has it, or apply the settings again through the
   agent. The worker then checks every limit, including cut-only EQ, the limiter and the tweeter
   high-pass. `worker/accepted-configuration.json` is there for reference.
6. Turn the amplifiers down, then start again what you stopped. Starting the full stack
   [can make sound](install.md#9-first-start).

On a new host, complete the [install procedure](install.md) first. It creates the credentials,
which no backup contains.

If something is wrong afterwards, stop the dashboard again and move
`<state-dir>.before-restore` back.

## Support bundle

To report a problem, do not attach a backup. Use
[`garage-audio support-bundle`](../guides/cli.md#support-bundle), which writes a redacted file.
