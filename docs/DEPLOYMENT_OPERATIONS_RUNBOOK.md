# Self-Hosted Operations, Backup, Rollback & Seasonal Maintenance Runbook

Day-2 checklists for people who keep Garage Audio running for months or years on a dedicated Linux mini-PC: upgrade with a way back,
handle a stopped service, look after the hardware through the seasons, and ask for help without publishing private details.

| You want to | Go to |
|---|---|
| Upgrade, or go back | [Safe upgrade and rollback](#safe-upgrade-and-rollback) |
| Deal with a service that stays stopped | [Why `Restart=no` exists](#why-restartno-exists) |
| Prepare for summer or winter, or check for drift | [Seasonal garage maintenance](#seasonal-garage-maintenance) |
| Post a log or open an issue | [Safe support and bug reports](#safe-support-and-bug-reports) |

This page is the short version. The linked pages have the full procedures, and they win where a detail is missing here.

## Before you rely on this page

**Garage Audio is an early project that has run on one installation.** See the [status table](../README.md#status).

- **Nobody has run the full Docker stack on a second system.** Getting it onto your host is a porting job. Start with the
  [install procedure](operations/install.md) and its [known gaps](operations/install.md#known-gaps).
- **Only amd64 Linux is supported.** arm64 and other operating systems are not, and no images are published: you build your own.
- **Some features are implemented but unverified on real hardware:** agent tuning, worker-run measurement sweeps, applying a DSP
  configuration, the protection limiter and room-correction results.
- **The steps below that need root, Docker, systemd or a DAC were not run for this page.** They come from the source, the unit files and
  the existing guides.

| Works offline today, from a checkout | Needs the ported stack on amd64 Linux |
|---|---|
| The `environment`, `rack-thermal`, `maintenance` and `loudness` commands, and the thermal compression advisor | Upgrade, rollback and everything with `systemctl` or `docker` |
| `garage-audio backup verify`, and `doctor` for a first look at a host | Recovery states, and the MCP tools that read the live system |
| `garage-audio support-bundle` | Measurement sweeps and saved DSP snapshots |

The examples use `garage-audio`. Without an installed command, run `PYTHONPATH=. python3 -B -m garage_audio.cli` from the root of the
checkout instead ([getting the command](guides/cli.md#getting-the-command)).

Placeholders: `<prior-release>` and `<new-release>` are release directory names, `<BACKUP_DIR>` is a new directory that only root can
read, and `/srv/garage-audio` is the install root.

## Safe upgrade and rollback

**An upgrade is a new release directory next to the old one. Never edit a release in place.** The boot configuration pins its input files
by sha256 and its images by id, so the next start refuses a changed file. The old directory, the old images and the backup are your way
back.

Full procedure: [release upgrades](guides/deployment-and-operations.md#release-upgrades).

### 1. Prepare while the music plays

- [ ] Read the [changelog](../CHANGELOG.md) and [host configuration migration](operations/host-config-migration.md).
- [ ] Tag and save the known-good images **before** you build new ones. A new build moves the `:local` tag. The
      [upgrade guide](guides/deployment-and-operations.md#1-prepare-while-the-music-plays) has a script that reads the ids from
      `audio-boot.json`, tags each image as `garage-audio-rollback:<prior-release>-<n>`, and writes `images.txt` and `images.tar` with
      `docker image save`.
- [ ] Check that this covers every role, also the carrier and the patched Music Assistant image. No registry has them, and a rebuild
      gives a different id.
- [ ] Build the new images and create the new release directory. Leave the old one alone.
- [ ] Write the new boot configuration as a candidate outside `/etc/garage-audio`, and check it from the **new** checkout:

  ```sh
  python3 scripts/check-host-config \
    --boot-config /path/to/audio-boot.json --device-policy /path/to/docker-device.json
  ```

- [ ] Copy [`ROLLBACK.example.md`](../examples/deploy/ROLLBACK.example.md) to `<BACKUP_DIR>/ROLLBACK.md` and fill in the record: both
      release names, the prior image ids, and whether the network helper, the Music Assistant image or the wiring changes. Do this now,
      not when something is broken.

### 2. Stop, then make a timestamped backup

`garage-audio backup` puts the UTC time into the file name. It does **not** save everything, so copy the other parts next to it.

Turn the amplifier down. Then, in a root shell (`sudo -i`):

```sh
PRIOR=<prior-release>
BACKUP=<BACKUP_DIR>          # the directory that already holds images.txt and images.tar
umask 077

systemctl stop garage-audio-network.service
docker ps --filter label=garage.audio.generation          # expect: no rows

/path/to/.venv/bin/garage-audio backup --state /srv/garage-audio/state/dashboard/data --output "$BACKUP"
/path/to/.venv/bin/garage-audio backup verify "$BACKUP"/garage-audio-backup-<UTC>.tar.gz

install -d -m 0700 "$BACKUP/systemd" "$BACKUP/libexec"
cp -a /srv/garage-audio/state/ma "$BACKUP/ma"
cp -a /etc/garage-audio "$BACKUP/etc-garage-audio"
cp -a /etc/systemd/system/garage-audio-network.service \
  /etc/systemd/system/garage-audio-network.service.d "$BACKUP/systemd/"
cp -a /usr/local/libexec/garage-audio-network "$BACKUP/libexec/"
find "/opt/garage-audio/releases/$PRIOR" -type f -exec sha256sum {} + > "$BACKUP/release.sha256"
```

`backup verify` exits with 0 if the archive is intact and 1 if it is not. Example output:

```text
garage-audio-backup-<UTC>.tar.gz: OK
1 files, 21 bytes, created 2026-12-30T20:50:24Z by version 0.1.0.
```

| What you saved | Why it matters |
|---|---|
| The `garage-audio backup` archive | Rooms, measurements, profiles and saved DSP snapshots, plus the host policies |
| `ma` | Music Assistant's accounts, queues and Spotify login. The archive leaves them out. Copy them only while the service is stopped |
| `etc-garage-audio`, `systemd`, `libexec` | The exact host files that the prior release ran with |
| `images.tar`, `release.sha256` | The images, and proof that the old release is unchanged |

**This directory holds credentials and is not encrypted.** Keep it root-only, and keep an encrypted copy on another machine. More:
[backup and restore](operations/backup-restore.md).

### 3. Keep the host policies intact

| File | Owner, mode | If you get it wrong |
|---|---|---|
| `/etc/garage-audio/audio-boot.json` | root, **0600** | The service refuses a file with any group or world permission. It pins release inputs and images, so it **does change** with a release |
| `/etc/garage-audio/docker-device.json` | root, **0444** | It names the one DAC that may be opened and which output feeds which speaker. An upgrade normally leaves it alone. **A wrong output order can destroy a tweeter** |
| `/etc/garage-audio/tuning/tuning.json`, if you have one | root, 0644 | **Losing it loosens your rules.** Without the file, agents may change the DSP and measure directly, and a raised tweeter high-pass floor is gone |

- [ ] Install the new boot configuration and point `ExecStart` in the recovery drop-in to the new release. **These two change together.**
- [ ] Check owner, mode and contents from the new checkout. Add `--tuning /etc/garage-audio/tuning/tuning.json` if you use that file:

  ```sh
  sudo python3 scripts/check-host-config --installed \
    --boot-config /etc/garage-audio/audio-boot.json --device-policy /etc/garage-audio/docker-device.json
  ```

  Every line must start with `ok`. That is about form: it does not prove that the images exist or that the DAC is attached.

### 4. Start once, then look and listen

- [ ] Turn the amplifier down. **Starting can make sound**, because Spotify can resume a session by itself.
- [ ] `sudo systemctl daemon-reload`, then `sudo systemctl start garage-audio-network.service`.
- [ ] Run the [routine health checks](guides/deployment-and-operations.md#routine-health-checks), which include
      `garage-audio doctor --phase running`.
- [ ] Play something quietly and listen to every speaker.
- [ ] Keep the old release, its images and the backup until the new one has survived a reboot and some days of normal use.

### 5. Roll back if you have to

Follow the `ROLLBACK.md` that you filled in: keep the evidence, stop, check the old images, put the old configuration, unit and helper
back, check with the **old** checkout, and start once.

- **Roll back** if the state is `terminal` or `exhausted` because of the new release, or if playback or a safety limit no longer works.
- **Do not roll back** for `waiting_for_dhcp` or `waiting_for_device`. Those are the router and the DAC.
- **Do not use `scripts/rollback` or `scripts/admin-dac-rollback`.** They belong to the legacy native installation, not to the Docker
  stack.
- **If the wiring or `docker-device.json` changed**, do not just copy the old file back. Follow
  [changing the speaker layout](hardware-profiles.md#changing-the-speaker-layout).

### Never prune blindly

Do not run `docker system prune`, `docker image prune --all` or `docker volume prune` on this host, least of all during an upgrade:

- While the service is stopped, nothing protects its containers, networks and images.
- After an upgrade no container uses the old images, so `--all` deletes exactly the ones you need to go back. A tag does not help
  against `--all`.
- The service never downloads an image. If the images are gone, it cannot start.
- A volume prune can delete the accepted DSP configuration, and any prune also reaches other applications on the host.

If the disk is full, look first with `sudo docker system df`, then remove single old images by id. See
[the disk fills up](guides/everyday-operations.md#the-disk-fills-up).

## Why `Restart=no` exists

Most services should come back after a crash. This one drives amplifiers and speakers, so **when the reason for a stop is not known to be
harmless, it stays silent until a person has looked.**

systemd sees only an exit status. It cannot tell a slow network from a different DAC, or from a stranger's device that uses the system's
MAC address. A blind restart would repeat the fault, and could play sound each time. So the service decides for itself what is worth
retrying, and leaves the rest to you:

| What happened | What the service does | Exit |
|---|---|---|
| No DHCP lease (`waiting_for_dhcp`), or the DAC is absent or off at the start (`waiting_for_device`) | Waits and resumes by itself: after 5, 30, 60 and 120 seconds, then every 300, without a limit | None |
| Container crash, stalled guard, driver timeout, changed address (`backoff`) | Retries after 5, 30 and 120 seconds | **1** when the retries are used up (`exhausted`) |
| Docker, network or name resolution not ready | The same three retries | **75** when they are used up |
| Security, ownership, DAC identity or device policy, permission or policy problem, or anything unknown (`terminal`) | Stops for a person | **1** at once |

- **The base unit has `Restart=no`**, so exit 1 stays stopped.
- **The recovery drop-in adds `RestartForceExitStatus=75`.** systemd retries only that status, after 60 seconds and with at most 4 starts
  in 30 minutes.

> **Never add `Restart=always` or `Restart=on-failure`**, in a drop-in, a watchdog script or through an agent. **Never start or restart
> the containers by hand** either: they have `restart: "no"` for the same reason.

The full reasoning: [audio recovery](audio-recovery.md#why-systemd-restart-is-not-the-safety-net) and the
[security policy](../SECURITY.md#a-stop-that-needs-a-person-stays-stopped).

### When the USB DAC goes away

"The DAC is gone" can mean three things:

| Situation | What you see | What you do |
|---|---|---|
| **Off or unplugged when the service starts** | `waiting_for_device`. Not a fault | Switch it on. The service continues within 5 minutes |
| **Lost while the service runs** | Playback stops with `device_missing`, or the next Play is refused. The service can still say `ready` | Switch it on, turn the amplifier down, restart the service, press Play. **It does not recover by itself** |
| **Attached, but the identity, port, format or permissions do not match** | `terminal`, exit 1 | Find out why. See [device identity failures](guides/troubleshooting.md#device-identity-failures) |

### Inspect without changing anything

```sh
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus
systemctl status garage-audio-network.service --no-pager
journalctl -u garage-audio-network.service -n 50 --no-pager
sudo PYTHONPATH=/opt/garage-audio/releases/<release> python3 -B -m garage_audio.audio_recovery status
```

The first command should print this. If it says `Restart=on-failure`, you have an early version of the base unit: replace it.

```text
Restart=no
RestartForceExitStatus=75
```

An MCP client can ask the same questions with three read-only tools of the Garage Audio server. None of them takes an argument:

| Tool | What it tells you |
|---|---|
| `health_check` | A diagnosis in plain words, with next steps. Start here |
| `recovery_status` | The recovery state, and whether it `recovers_by_itself` |
| `hardware_inspect` | Whether the DAC is present and open, and which output feeds which speaker. It never opens the device |

**After an exit 1 these tools are often unreachable**, because the usual connection runs inside the dashboard container, which stops with
the stack. Inside that container, `recovery_status` can also answer `unavailable`. Use the commands above, or the
[status page](guides/cli.md#status-page), which works while the dashboard is down:

```sh
sudo "$(command -v garage-audio)" status-page --once
```

### Recover cleanly

- [ ] Read the state. In `starting`, `backoff` or `waiting_for_dhcp`, **wait**. In `waiting_for_device`, switch the DAC on.
- [ ] For `terminal` or `exhausted`, find the message in [troubleshooting](guides/troubleshooting.md#symptom-table) and fix the cause.
- [ ] Copy the newest failed receipt if you may want to report the problem. Receipts are private.
- [ ] Check that nothing is left running: `sudo docker ps --filter label=garage.audio.generation` shows no rows.
- [ ] Turn the amplifier down.
- [ ] Start **once**: `sudo systemctl start garage-audio-network.service`.
- [ ] If it stops again with the same message, the cause is still there. Do not loop.

If systemd refuses because of the start limit, fix the cause first. Then run
`sudo systemctl reset-failed garage-audio-network.service` and start once more.

**After operating system updates:** `needrestart` can restart the service after a library upgrade, which can make sound. Install the
[shipped exception](guides/troubleshooting.md#the-owner-was-restarted-by-a-package-upgrade).

## Seasonal garage maintenance

The advisors in this section calculate from the values you type in. **They read no sensor, play nothing and change nothing**, so you can
use them on any computer with a checkout. A trim they recommend is advice: you apply it yourself, and it is always a cut.

Each command takes a JSON file and exits with 0 for `PASS` or `WARN`, 1 for `FAIL`, and 2 for a refused value. Some of the linked advisor
pages still say that there is no command; `garage-audio environment --help` shows the current state.

### Every month

- [ ] Test the GFCI outlet, with the system shut down first. If it does not trip, stop using it and call an electrician.
- [ ] Run `garage-audio backup`, verify it, and copy it to another machine.
- [ ] Run the [routine health checks](guides/deployment-and-operations.md#routine-health-checks).

Let the schedule tell you what is due. Save this as `schedule.json`, with your own numbers of days:

```json
{"days_since_gfci_test": 12, "days_since_config_backup": 95, "days_since_terminal_check": 95,
 "days_since_amp_dust_clean": 80, "days_since_baseline_sweep": 120,
 "environment_class": "unconditioned_dusty_humid"}
```

```sh
garage-audio maintenance schedule schedule.json
```

The start of the real output, which exits with 1 because a safety task is overdue:

```text
Environment: unconditioned dusty humid
  1. config backup (safety): due now, 95 days ago, every 90 days
  2. terminal check: due now, 95 days ago, every 90 days
  3. amp dust clean: due soon, 80 days ago, every 90 days
  4. gfci test (safety): up to date, 12 days ago, every 30 days
  5. baseline sweep: up to date, 120 days ago, every 182.5 days
Verdict: safety task due
```

A task without a record counts as due. Nothing reminds you, so put the dates into your calendar.

### Summer heat checkup

Heat costs you twice: the amplifier has less thermal reserve, and a hot voice coil plays quieter at the same volume setting.

- [ ] Measure the temperature **at the rack** in the hottest hour of the day. Do not use the weather report.
- [ ] Ask how far to hold the level back. Save this as `summer.json`:

  ```json
  {"ambient_temp_c": 36, "relative_humidity_pct": 45, "amp_max_ambient_c": 40, "ventilation_clearance_cm": 15}
  ```

  ```sh
  garage-audio environment evaluate summer.json
  ```

  Excerpt of the real output:

  ```text
  Power on allowed: yes
  Recommended trim: -3.979 dB
  Warning: At 36 degrees C the heatsink has 40 % of its thermal headroom.
  Status: WARN
  ```

  This is the project's ambient derating: a level cut in dB that starts above 30 °C for an amplifier rated for 40 °C. Above
  `amp_max_ambient_c`, power-on is not allowed. Take the limit from the data sheet.
- [ ] Check the airflow of the rack. Save this as `rack.json`, with your own devices:

  ```json
  {"devices": [{"kind": "amp_class_ab", "name": "Main amplifier", "rated_output_w": 400, "efficiency": 0.27}],
   "ambient_c": 36, "intake_exhaust_layout": "active_exhaust", "dust_filter_class": "merv8", "fan_cfm": 120}
  ```

  ```sh
  garage-audio rack-thermal ventilation rack.json
  ```

  Excerpt of the real output:

  ```text
  Airflow needed: 29.4 CFM (49.9 m3/h), 39.2 CFM in free air before the filter
  Airflow planned: 90.0 CFM behind the filter
  Temperature inside: 38.9 C, target 45 C
  Verdict: suitable
  ```

- [ ] Confirm it with a thermometer in the closed rack after some hours of music. Plan for 45 °C or less inside. **50 °C is the hard
      ceiling.**
- [ ] Clean the dust filter, clear the vents **from outside**, and keep at least 10 cm of clearance. Do not open an amplifier.
- [ ] Look at a preset close to your woofer, then enter the values of your own driver:

  ```sh
  PYTHONPATH=. python3 -B -m garage_audio.thermal_compression_advisor --list-presets
  PYTHONPATH=. python3 -B -m garage_audio.thermal_compression_advisor --preset summer_garage_40c_sub_edm
  ```

- [ ] Check that your target level leaves headroom. `garage-audio loudness budget --thermal-watts <W>` adds the thermal limit of the
      speaker. It does not know the temperature of the room.
- [ ] **If the bass fades during a long session, turn down, not up.** Turning up heats the coil further. At a hot smell, stop.

Depth: [rack thermal](rack-thermal-advisor.md), [thermal compression](thermal-compression-advisor.md),
[heat in the environment advisor](environment-advisor.md#heat) and the [loudness planner](loudness-planner.md).

### Winter cold and condensation checkup

Warm, humid air condenses on cold metal. The risky moment is often not the coldest night but the hour after you **switch on the heating**:
the air is warm, and the amplifier is still cold.

- [ ] Before you power anything, measure the air temperature, the relative humidity and the **surface temperature of the amplifier**. If
      you leave the surface out, it counts as warm as the air, which hides exactly this risk.
- [ ] Run the check. Save this as `winter.json`:

  ```json
  {"ambient_temp_c": 12, "relative_humidity_pct": 85, "equipment_surface_temp_c": 3}
  ```

  ```sh
  garage-audio environment evaluate winter.json; echo "exit $?"
  ```

  Excerpt of the real output:

  ```text
  Power on allowed: no
  Dew point: 9.6 C, margin -6.6 C
  Recommended trim: -3.5 dB
  Warm-up: 24 minutes
  Status: FAIL
  exit 1
  ```

- [ ] **If power-on is not allowed, leave the equipment off and unplugged** until it is at least 3 °C above the dew point, and dry inside
      and outside. The trim does not make it safe to switch on early.
- [ ] After a pass, start quietly and keep heavy bass out for the warm-up time. Count it from when the garage is above 10 °C.
- [ ] Do not make up for a thin, cold sound with EQ or gain.

| Margin between the coldest surface and the dew point | Result |
|---|---|
| 0 °C or less | Fail: do not switch on |
| Less than 3 °C | Warning |

If the dew point is below 0 °C, the margin counts from the **frost point**, which is a little higher. An air or surface temperature below
`amp_min_operating_c` (default -10 °C), or below -20 °C in any case, also fails.

**This check is not an interlock.** Nothing stops the amplifier from being switched on. If the service starts at boot, use a physical
switch for the amplifier.

Depth: [thresholds](environment-advisor.md#thresholds) and the [limits of the model](environment-advisor.md#limitations).

### Quarterly acoustic drift check

Compare a quick sweep of today with the baseline you saved after an accepted tuning. The advisor's own interval for this is 182.5 to 365
days, depending on the garage. Every quarter is a stricter habit that fits the seasons.

> **Measurements are audible, and worker-run sweeps are unverified on real hardware.** Tell people in the room, protect your ears, and
> start low.

**The level.** -15 dBFS is below the fixed ceiling of -12 dBFS, but **a default setup refuses it**:

| Where the limit comes from | Limit |
|---|---|
| Fixed in the device worker, no setting can raise it | -12 dBFS |
| `measurement_max_dbfs` in `tuning.json`. Also applies when there is no such file | -18 dBFS by default |
| `sweep_level_max_dbfs` of the ops MCP server | -18 dBFS by default |
| `measurement_start` when you give no level | It plays at -30 dBFS |

So use -15 dBFS only if you have deliberately raised the limits that apply, and if the baseline was made at -15 dBFS too. A baseline at
-20 dBFS is just as useful. **The same level both times matters more than the number.**

- [ ] Put the microphone where it was for the baseline. Use the same level, channel, sweep range and profile, close the same doors, and
      note the temperature: about 10 °C moves a room mode by 1.8 %.
- [ ] Ask your agent for `dsp_snapshot_list`. The snapshot you tuned with should show `matches_active: true`. If it does not, you would be
      measuring a changed setting, not drift. A DSP snapshot holds **settings**, not a measurement.
- [ ] Stop the music and make the sweep, for example with `measurement_start`:

  ```json
  {"channel": "left", "kind": "sweep", "level_dbfs": -20}
  ```

  By default this bypasses the correction EQ (`bypass_correction: true`). Use the same choice as for the baseline. The tool only plays:
  record with a microphone on the host or in REW. See [built-in measurements](ops-mcp-measurement.md).
- [ ] Check that the sweep is good enough to compare: [measurement QA](measurement-qa.md).
- [ ] Record the response in the [acoustic history](acoustic-history.md) and ask for drift: the operations `acoustic.record` and
      `acoustic.drift` through `garage_operation`, or `acoustic_history_record` and `acoustic_history_drift` of the ops MCP server. **The
      two keep separate histories**, so stay with one. The default threshold for a single band is 3 dB.
- [ ] Compare the summary values offline. Save this as `drift.json`:

  ```json
  {"baseline": {"spl_db": 85, "channel_balance_db": 0.2, "noise_floor_dbfs": -78},
   "current": {"spl_db": 83.2, "channel_balance_db": -1.4, "noise_floor_dbfs": -77}}
  ```

  ```sh
  garage-audio maintenance drift drift.json
  ```

  Excerpt of the real output:

  ```text
    Reference level: 85 to 83.2 dB, -1.8: warn
    Noise floor: -78 to -77 dBFS, +1: ok
    Channel balance: 0.2 to -1.4 dB, -1.6: warn
  Verdict: monitor
  ```

- [ ] If something drifted, work through the printed inspection list. **Unplug the system before you touch any wiring.**
- [ ] Do not hide a drift with EQ or gain, and do not save the drifted values as the new baseline. Find the cause first.

Depth: [maintenance advisor](maintenance-advisor.md#thresholds).

## Safe support and bug reports

### Start with a support bundle

On the audio host:

```sh
garage-audio support-bundle          # setup checks, status and the last recorded state
garage-audio support-bundle --logs   # also the last 300 journal lines of the audio service
```

It writes one new file with mode 0600 and sends nothing anywhere. With `sudo` it can read more, and the file then belongs to root.

- **It masks** IP and MAC addresses, tailnet names, serial numbers, labelled tokens, passwords and keys, credentials in URLs, e-mail
  addresses, long hexadecimal strings, home directories, this machine's host name and your user name.
- **It does not recognise** names of rooms, people, network interfaces or other accounts, or a secret that nothing labels as one.
- If something it should have masked is still there, it writes nothing and exits with 1.

**Read the whole file before you attach it.** Details: [`support-bundle`](guides/cli.md#support-bundle).

### Never attach

- [ ] A **backup**, or anything from `<BACKUP_DIR>`. It holds your device serial, network interface and conversations, and the `ma` copy
      holds credentials
- [ ] Token files, `.env` files, the frozen environment file or `audio-boot.json`
- [ ] `lease.json`, `generation.env`, `dhcp-packets.txt`, `retained-settings-before.json` or Music Assistant settings

### Scrub what you paste by hand

Work on a copy, and use the same placeholder for the same thing, so that the log stays readable:

- [ ] **LAN and public IP addresses**, IPv6 too: `<ip>`
- [ ] **MAC addresses**, also the carrier's: `<mac>`
- [ ] **Tailnet names** (anything ending in `.ts.net`) and tailnet addresses (`100.x.y.z`): `<tailnet-host>`
- [ ] **Host names, user names and home directories**: `<audio-host>`, `<user>`. Shell prompts and `uname -a` contain them
- [ ] **Spotify account names and tokens**, and Music Assistant, dashboard and MCP tokens: `<redacted>`
- [ ] **AI provider keys**, cookies, passwords and `Authorization` headers: `<redacted>`
- [ ] **Serial numbers** of the DAC and the measurement microphone, also in USB listings and in the names of calibration files:
      `<SERIAL>`
- [ ] **Names of rooms, players, people and Wi-Fi networks**
- [ ] **Screenshots and photos**: the address bar, open tabs, labels on the devices

Then search the copy for what you missed:

```sh
grep -nEi '([0-9]{1,3}\.){3}[0-9]{1,3}|([0-9a-f]{2}:){5}[0-9a-f]{2}|\.ts\.net|/(home|users)/|token|secret|passw|serial|bearer|spotify:user' report.txt
```

No output does not prove that the file is clean. The search does not know your host name, your user name or IPv6 addresses, so look for those
yourself.

**If you have already posted a secret, replace it at its source first**, then edit the issue. Deleting the text is not enough.

### What a useful report contains

- [ ] The commit (`git rev-parse --short HEAD`) or release tag, the distribution, and the output of `uname -sr`
- [ ] The state, the exact message and the exit status
- [ ] The DAC model **without** its serial number
- [ ] What you expected, what happened, and **whether there was unexpected sound**

The bug report form asks for the rest. See [what to put in a bug report](guides/troubleshooting.md#what-to-put-in-a-bug-report).

### Security problems do not go into an issue

Use the repository's **Security** tab and choose **Report a vulnerability**. That opens a private advisory. If the button is missing, open
a public issue that says only "I have a security report and need a private channel", with no details, or use the contact information on the
repository owner's GitHub profile.

A way to get sound at an unexpected volume, or past a live speaker-safety limit, counts too, also when no attacker is involved. Only the
latest release is supported, and there is no guaranteed response time. The full policy: [SECURITY.md](../SECURITY.md).

## Help the next person

The project has run on one installation, so **your experience is the evidence it lacks most**.

- **Star the repository** if this is useful to you, so that others find it.
- **Report an upgrade or a rollback in an issue**, also one that went wrong or stopped halfway. Say which step, which release and which
  DAC model, and redact it as described above.
- **Fix this page** if a step was missing or wrong on your host. Start with [CONTRIBUTING.md](../CONTRIBUTING.md).
