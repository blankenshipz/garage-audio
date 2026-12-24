# The `garage-audio` command

It checks a host, says how far its setup is, writes configuration candidates for you to
review, backs up the host's records, and collects diagnostics for a bug report. Eleven more commands
[plan and keep records offline](#offline-planners-and-records): room tuning, bundles, routing rules, target
curves, room modes, decay, multiple subwoofers, loudness, zone sync, gain staging and measurement QA (microphone and
sweeps). It needs only Python 3.13 or newer, without the project's dependencies. It does not install, start or stop the audio stack: that is the
[install procedure](../operations/install.md).

| Command | What it does | Writes |
|---|---|---|
| `garage-audio version` | Prints the package version | Nothing |
| `garage-audio doctor` | Checks the host and says how to fix what is missing | Nothing |
| `garage-audio status` | Shows the setup mode, the next steps and the audio service's last recorded state | Nothing |
| `garage-audio status-page` | Serves a read-only page with the last recorded state and what to do | Nothing |
| `garage-audio init` | Writes configuration candidates | One directory, `./garage-audio-setup` by default |
| `garage-audio backup` | Saves dashboard records and host policies | One new file in the current directory by default |
| `garage-audio backup verify` | Checks a backup against its own manifest | Nothing |
| `garage-audio restore` | Checks a backup and unpacks it for review | One new directory |
| `garage-audio support-bundle` | Collects redacted diagnostics for an issue | One new file in the current directory by default |
| [`garage-audio tune`](#tune) | Guided room tuning: from a measurement to proposed cuts, a comparison and a saved profile | The session and its profiles, in the state directory |
| [`garage-audio bundle`](#bundle) | Moves scenes, DSP snapshots, room profiles and tuning profiles between systems | `export`: one new file. `import` and `rollback`: a backup, then the stored records |
| [`garage-audio routing`](#routing) | Rules that choose a scene and limits by source and time | `add`, `remove`, `enable`, `disable`: the rules file |
| [`garage-audio target`](#target) | Target curves, and a cut-only EQ plan from a measurement | `save`, `delete`: the custom curves |
| [`garage-audio room-modes`](#room-modes) | Room modes, boundary nulls and placement | Nothing |
| [`garage-audio decay`](#decay) | Reverberation time, clarity and acoustic treatment | Nothing |
| [`garage-audio multisub`](#multisub) | Aligns 2 to 4 subwoofers for 1 to 6 seats | Nothing |
| [`garage-audio loudness`](#loudness) | Cut-only loudness compensation (ISO 226) and the headroom of amplifier and speakers | Nothing |
| [`garage-audio sync`](#sync) | Delays that line up 2 to 16 zones | Nothing |
| [`garage-audio gain-staging`](#gain-staging) | Matches a DAC to an amplifier and lays out its channels | Nothing |
| [`garage-audio mic-check`](#mic-check) | Checks a microphone calibration file, a sweep, and how well repeated sweeps agree | Nothing |
| `garage-audio mcp-config` | Prints the entry that connects an MCP client | Nothing |

Every command has `--help`.

## Getting the command

From a checkout, `scripts/install.sh --venv .venv` creates a virtual environment, installs
the command as `.venv/bin/garage-audio`, and then runs the steps
[below](#scriptsinstallsh). In an environment you already have:

```sh
python3 -m pip install --no-deps -e .
```

Without installing anything:

```sh
PYTHONPATH=. python3 -B -m garage_audio.cli doctor
```

## `doctor`

```sh
garage-audio doctor                       # readable report
garage-audio doctor --phase preinstall    # before anything is installed
sudo "$(command -v garage-audio)" doctor  # also reads the root-only configuration
garage-audio doctor --json                # for scripts and agents
```

It looks at Python, Docker and Compose, sound cards, the boot configuration, the device
policy, Music Assistant and MCP addresses if this environment names any, group membership
and free space. It opens no sound device and never reads credential files. MAC and IP
addresses, USB serials and home directory names are masked in its output.

| Result | Meaning |
|---|---|
| `pass` | Checked and fine |
| `warn` | Worth a look; may be fine for your setup |
| `fail` | Must be fixed. Only this changes the exit status |
| `skip` | Not checked. Not the same as fine |

Everything except `pass` comes with a reason, a fix and a documentation page.

| Option | Effect |
|---|---|
| `--phase preinstall` | Skips the service checks |
| `--phase installed` | A missing boot configuration is a failure, not a warning |
| `--phase running` | As `installed`, and a configured service that does not answer is a failure |
| `--config PATH` | Checks this boot configuration instead of `GARAGE_AUDIO_BOOT_CONFIG` or `/etc/garage-audio/audio-boot.json` |
| `--json` | Prints one JSON object |

The JSON object has `ok`, `mode`, `summary` (the number of each result) and `checks`. Each
check has `id`, `status`, `summary`, `evidence`, `reason`, `fix` and `docs`.

## `status` and setup modes

`garage-audio status [--json]` exits with 0 in every mode; read `mode` to tell them apart.
It shows the last state the audio service recorded, which does not prove that the service is
running.

### Setup modes

| Mode | Meaning | Next |
|---|---|---|
| `setup_required` | There is no boot configuration | `garage-audio doctor --phase preinstall`, then `garage-audio init` |
| `config_invalid` | The service would refuse the boot configuration: its contents, owner or mode | `garage-audio doctor` names the problem |
| `dac_missing` | There is a boot configuration, but no USB DAC is attached | Attach it, or use the dashboard alone |
| `configured` | Both are there, but something is missing or could not be checked, for example without root | Follow the printed steps |
| `ready` | Boot configuration, device policy and supported DAC are in place. Not proof that the service runs or that you hear anything | [First start](../operations/install.md#9-first-start), which can make sound |
| `unknown` | A check could not finish | `garage-audio doctor` |

## `status-page`

```sh
sudo "$(command -v garage-audio)" status-page          # http://127.0.0.1:8099/ until Ctrl-C
sudo "$(command -v garage-audio)" status-page --once   # print the HTML and exit
```

While the audio service waits for the network or the DAC, or has given up, the dashboard is
down too. This page still answers, because it needs neither Docker nor the dashboard. It
normally needs root, because the state directory is readable by root only; without access the
page says `unknown` and that the state could not be read.

| | |
|---|---|
| **Shows** | The last recorded state, what it means and what to do; retries used and remaining; network and device outage attempts; the time in this state and since the last heartbeat; notes on what the record cannot tell |
| **Never shows** | The state directory's path, generation and invocation identifiers, receipt names, details of recorded failures, logs, configuration or credentials |

The page is **read-only**: no request can start, stop or change anything. It shows what the
audio service last recorded, which **does not prove that the service is running** or that you
hear anything. Check that with `systemctl status garage-audio-network.service`.

| Option | Effect |
|---|---|
| `--bind IP` | Address to listen on. Default `127.0.0.1`, this host only. Must be a literal loopback or private (RFC 1918) IPv4 address; `0.0.0.0`, public addresses and host names are refused |
| `--port PORT` | 1024 to 65535. Default 8099 |
| `--root DIR` | State directory. Default `/var/lib/garage-audio-network` |
| `--dashboard-url URL` | Links the dashboard while the recorded state is `ready`. An `http` or `https` address without credentials |
| `--once` | Prints the page once and exits. Listens on nothing |

The page reloads itself every 10 seconds. `/status.json` has the same values as JSON, and
`/healthz` answers `ok` while the page itself runs, whatever the audio service does.

### Keeping it running

[`garage-audio-status.service.example`](../../config/system/garage-audio-status.service.example)
is an optional systemd unit. Nothing installs or enables it: copy it by hand, replace its
placeholders and read its comments first. It is independent of the audio service, so
starting, stopping or losing one does not affect the other.

It listens on loopback only. To open the page from other devices, set `--bind` to the audio
host's LAN address, such as 192.0.2.10. The page has **no login and no encryption**: anyone
who can reach that address can read it. Do not forward the port to the internet.

## `init`

```sh
garage-audio init --dry-run
garage-audio init --lan-ip 192.0.2.10 --parent-interface <PARENT_INTERFACE>
```

It fills in the tracked examples and writes `audio-boot.json`, `deployment.env`,
`docker-device.json`, `tuning.json`, `answers.json` and `NEXT-STEPS.md`. It needs a checkout
for the examples, but no root and no DAC, and refuses to write below `/etc`. **The result is
not ready to install:** image IDs, file hashes and the release name stay as placeholders, and
`NEXT-STEPS.md` lists them.

On a terminal it asks for missing values. Otherwise, and with `--answers` or `--json`, it
uses the documented defaults and lists them as assumed.

| Option | Effect |
|---|---|
| `--output DIR` | Where to write |
| `--dry-run` | Shows what would be written; writes nothing |
| `--dashboard-only` | See [below](#without-a-dac-the-dashboard-alone) |
| `--install-root`, `--parent-interface`, `--lan-ip`, `--carrier-mac` | The values of this host. Without a carrier MAC, one is generated and reused by later runs |
| `--answers FILE` | Reads those values from a JSON object with the keys `install_root`, `parent_interface`, `lan_ip` and `carrier_mac`. Options win over the file |
| `--force` | Replaces files that `init` wrote earlier, including your edits to them. Files it did not write are never replaced |
| `--json` | Prints JSON and asks nothing |
| `--source DIR` | The checkout to take the examples from |

If an existing file differs, `init` shows the difference, changes nothing and exits with 1.
Values on lines that look like a token, password or API key are masked in that output.

### Without a DAC: the dashboard alone

```sh
garage-audio init --dashboard-only --lan-ip 192.0.2.10   # use this host's real address
```

This writes `dashboard.env` and `DASHBOARD-NEXT-STEPS.md`, and prints the commands that build
the image, create the state directories and the access token, and start only the dashboard.
It runs none of them. They need Docker and `sudo`, and have not been tried yet. The dashboard
gets no sound device, cannot play anything, and shows audio and Music Assistant as
unavailable until the full stack runs.

## `backup` and `restore`

```sh
sudo "$(command -v garage-audio)" backup --state /srv/garage-audio/state/dashboard/data --output /root
sudo "$(command -v garage-audio)" backup verify /root/garage-audio-backup-<UTC>.tar.gz
sudo "$(command -v garage-audio)" restore /root/garage-audio-backup-<UTC>.tar.gz --output /root/garage-audio-restored
```

`backup` needs root to include every host policy. `restore` never writes into a live system: it
unpacks into a directory it creates and prints the steps you then do by hand. What a backup
contains, what it leaves out (Music Assistant's own data and all credentials) and those steps:
[backup and restore](../operations/backup-restore.md).

| Option | Applies to | Effect |
|---|---|---|
| `--state DIR` | `backup` | Dashboard state directory. Default: `GARAGE_DASHBOARD_DATA_DIR` |
| `--config-dir DIR` | `backup` | Host policies. Default: `/etc/garage-audio`, as far as it is readable |
| `--worker-evidence DIR` | `backup` | Also saves the accepted DSP configuration and its audit log |
| `--output DIR` | `backup` | Existing directory for the new file |
| `--output DIR` | `restore` | Directory to create. Required; it must not exist |
| `--json` | All | Prints JSON |

## `support-bundle`

```sh
garage-audio support-bundle          # doctor, status and the last recorded state
garage-audio support-bundle --logs   # also the last 300 journal lines of the audio service
```

It writes one JSON file, `garage-audio-support-<UTC>.json` or the one named with `--output`,
with mode 0600. It never replaces a file and sends nothing anywhere. **Review the file before
attaching it to an issue.**

It masks MAC and IP addresses, serial numbers, passwords, tokens and keys, credentials in URLs,
e-mail addresses, long hexadecimal strings, home directories, and this machine's host name and
your own user name. It does not recognise other names, such as those of rooms, network
interfaces, people or other accounts, including account names that are not part of an e-mail
address, or a secret that nothing labels as one. If something it should have masked is still
there, it writes nothing, names the kind of value and exits with 1.

Clock times such as `12:34:56` and four-part version numbers look like addresses and become
`<ip>` too.

Docker, Music Assistant and MCP addresses are not contacted, so those checks are `skip` in the
file; add the output of `garage-audio doctor` if they matter. With `sudo`, more can be read, and
the file belongs to root. `--json` prints JSON about the written file, not its contents.

## Offline planners and records

These eleven commands calculate, or change stored records. **None of them plays sound, sets a volume or changes the
sound configuration in use**, and EQ they propose only cuts. They measure nothing: you supply the
values or a file with a measurement. Results are predictions, tested with synthetic data only; measure again to see what
the room really does.

`tune`, `bundle`, `routing` and `target` take `--state-dir DIR`. The default is `GARAGE_DASHBOARD_DATA_DIR` if it is
set, otherwise `./state`. Every action of all eleven takes `--json`.

### `tune`

```sh
garage-audio tune start --profile-name evening
garage-audio tune next --input measurement.json
garage-audio tune status
```

A tuning session that can stop after any step and continue later.

| Action | Effect |
|---|---|
| `start` | Starts a session and records the baseline |
| `status` | Shows the session and the next step; writes nothing |
| `next` | Runs the current step and moves on. `--input FILE` gives it a measurement, an analysis or a candidate |
| `ab baseline`, `ab candidate` | Selects one of the two during the audition; offline, so you hear no difference |
| `commit` | Saves the candidate as a profile and ends the session |
| `rollback` | Restores the baseline in the session and ends it |
| `cancel` | Ends the session, with the baseline restored if the candidate is active |

A committed profile is a record; it is not applied to the speakers. Phases, input files and refusals:
[guided room tuning](../guided-room-tuning.md).

### `bundle`

```sh
garage-audio bundle export --name workshop --output ./workshop.json
garage-audio bundle diff ./workshop.json
garage-audio bundle import ./workshop.json
```

| Action | Effect |
|---|---|
| `export --output PATH` | Writes the stored records to a new file, without host-specific values |
| `validate PATH` | Checks a bundle; needs no state directory and writes nothing |
| `diff PATH` | Shows what an import would change; writes nothing |
| `import PATH` | Makes a backup, then stores the records. `--mode merge` (default) adds and updates; `replace` also deletes what the bundle does not have |
| `rollback BACKUP_ID` | Restores the files as they were before an import |

It is not a [backup](#backup-and-restore) of the system. Format, safety rules and refusals:
[profile bundles](../profile-bundles.md).

### `routing`

```sh
garage-audio routing add --template late-night-spotify
garage-audio routing evaluate --source spotify --time 23:30 --day fri
```

| Action | Effect |
|---|---|
| `list`, `templates` | Show the rules in the order in which they are tried, or the built-in templates; write nothing |
| `add` (or `upsert`) | Saves a rule from options, `--template` or `--file`; replaces one with the same id |
| `remove`, `enable`, `disable` | Delete a rule, use it again, or keep it unused |
| `evaluate` | Shows which rule applies to a source; writes nothing |
| `conflicts` | Finds rules that tie or can never win; writes nothing |
| `simulate` | Shows the result for several sources and times; writes nothing |

**Nothing applies the rules by itself yet.** Rule fields, limits and storage: [source routing](../source-routing.md).

### `target`

```sh
garage-audio target list
garage-audio target synthesize --measurement ./measurement.json --target harman-garage
```

| Action | Effect |
|---|---|
| `list`, `show` | Show the built-in and custom curves, or one curve with its points; write nothing |
| `save --file PATH` | Saves a custom curve, replacing one with the same id |
| `delete` | Deletes a custom curve |
| `synthesize` | Works out peaking cuts that bring the peaks of a measurement down to a curve; writes and applies nothing |

For the tweeter of a bi-amp system, pass `--tweeter-floor`. Curves, file formats and the limits of a plan:
[target curves](../target-curves.md).

### `room-modes`

```sh
garage-audio room-modes analyze --length 6 --width 4 --height 3
garage-audio room-modes sbir --front-wall 0.6 --side-wall 1.0
```

| Action | Effect |
|---|---|
| `analyze` | Modes, proportions and placement suggestions for a room |
| `sbir` | The first null and reinforcement of each boundary |
| `classify --measurement PATH` | Says what the peaks and dips of a measurement probably are |

Read-only. Lengths are in metres; `--units ft` changes that. The physics and its limits:
[room modes, boundary nulls and placement](../room-acoustics.md).

### `decay`

```sh
garage-audio decay analyze --input ./impulse.json --room-type garage
garage-audio decay compare --before ./before.json --after ./after.json
```

| Action | Effect |
|---|---|
| `analyze` | Decay (EDT, T20, T30, RT60) and clarity (C50, C80, D50) from a file, or an estimate from the room dimensions |
| `compare` | What changed between two measurements |
| `treatment` | What is wrong with the decay and what to change in the room |

Read-only. Input files, targets per room type and advice: [room decay](../room-decay.md).

### `multisub`

```sh
garage-audio multisub optimize --preset garage_dual_corners
garage-audio multisub optimize --file ./responses.json --ported-tuning-hz 30 --json > plan.json
garage-audio multisub audit --file plan.json --ported-tuning-hz 30
```

| Action | Effect |
|---|---|
| `optimize` | Finds a delay, polarity and trim per sub that make the bass from 20 to 120 Hz more alike at the seats. Needs `--file`, `--preset` or `--room` |
| `simulate` | Shows how even the bass is at the seats, with `--plan` or without one |
| `audit --file PATH` | Checks a plan against the safety limits |

Read-only: it writes nothing and applies nothing. **Give `--ported-tuning-hz` for every ported sub:** without it, the
plan has no subsonic high-pass and the audit only warns. A preset calculates a room; for a real alignment, supply
measured responses with phase. Input files, limits and metrics: [multi-subwoofer optimizer](../multisub-optimizer.md).

### `loudness`

```sh
garage-audio loudness contour --listening-spl 60
garage-audio loudness budget --sensitivity 88 --amp-watts 100 --distance-m 3
garage-audio loudness plan --preset late_night
```

| Action | Effect |
|---|---|
| `contour` | The cuts that keep the tonal balance at a low listening level (ISO 226:2003), as a curve and as filters |
| `budget` | How loud the system gets at the seat, and with how much headroom |
| `plan` | Both in one plan, with a safety audit |

Read-only: it writes nothing and applies nothing. No filter is above 0 dB: the bass stays and the rest comes down, so
turning the volume up again sends more bass to the speakers. The levels are estimates, and a passed audit does not
protect your hearing. Presets, calculation and limits: [loudness planner](../loudness-planner.md).

### `sync`

```sh
garage-audio sync plan --preset-demo
garage-audio sync calibrate --measurements-json ./offsets.json
garage-audio sync audit --plan-json ./plan.json
```

| Action | Effect |
|---|---|
| `plan` | Delays from the latency of every zone. Needs `--zones-json` or `--preset-demo` |
| `calibrate --measurements-json PATH_OR_JSON` | Delays from arrival times that you measured |
| `audit --plan-json PATH_OR_JSON` | Checks a plan or a calibration against the safety limits |

Read-only: it writes nothing and applies nothing. The slowest zone gets 0 ms and the others wait for it, at most
1000 ms. A fixed delay does not correct clocks that drift apart. Zone files, transport presets and sound through
doorways: [zone sync planner](../zone-sync.md).

### `gain-staging`

```sh
garage-audio gain-staging analyze --dac-preset consumer_2vrms --amp-sensitivity 1.4
garage-audio gain-staging matrix --topology 2.1 --dac-channels 4 --json > matrix.json
garage-audio gain-staging audit --plan-json matrix.json
```

| Action | Effect |
|---|---|
| `analyze` | Whether the DAC overdrives the amplifier, the headroom, and how loud the hiss is at the seat |
| `matrix` | Which DAC channel plays what, as a CamillaDSP mixer preview |
| `audit --plan-json PATH_OR_JSON` | Checks an analysis, a matrix or both against the safety limits |

Read-only: it writes nothing and applies nothing. No trim, pad, limiter ceiling or mixer gain is above 0 dB. **The mixer
preview has no crossover, high-pass or limiter:** every tweeter channel needs a high-pass of at least 800 Hz, which you
set yourself before you play anything. The results come from data sheet values, not from a measurement. DAC presets,
topologies and calculation: [gain staging planner](../gain-staging.md).

### `mic-check`

```sh
garage-audio mic-check calibration --file ./umik-90deg.txt --expected-orientation 90deg
garage-audio mic-check sweep --playback-level-dbfs -18 --peak-input-dbfs -14 --noise-floor-dbfs -58
garage-audio mic-check session --session-json ./session.json --calibration-file ./umik-90deg.txt
```

| Action | Effect |
|---|---|
| `calibration --file PATH` | Checks a microphone calibration file: format, range, offsets and orientation (0° or 90°) |
| `sweep` | Checks the levels, noise and timing of one sweep. Needs `--sweep-json`, or `--playback-level-dbfs` and `--peak-input-dbfs` |
| `session --session-json JSON_OR_PATH` | Checks 2 to 16 sweeps of the same setup, and whether they agree well enough for an EQ plan |

Read-only: it plays, records, writes and applies nothing. **A sweep played above -12 dBFS always fails**, and no option
raises that ceiling. It judges the numbers you give it; a value you leave out is reported as `skipped`, not as passed.
Input files, checks and limits: [measurement QA](../measurement-qa.md).

## `mcp-config`

```sh
garage-audio mcp-config --ssh-host '<user>@<audio-host>'
garage-audio mcp-config --client cursor --transport http --url https://192.0.2.10:8443/mcp
```

It prints one JSON object, `{"mcpServers": {...}}`, to standard output and names the file to
merge it into on standard error. It writes no file and contacts nothing. What the entries
look like: [connecting MCP clients](mcp.md#generating-a-client-entry).
`garage-audio mcp config` is the same command.

| Option | Applies to | Effect |
|---|---|---|
| `--client` | Both | `claude-code` (default), `claude-desktop` or `cursor` |
| `--transport` | Both | `stdio` (default) runs `scripts/dashboard-mcp` over SSH; `http` connects to a URL with a bearer token |
| `--name NAME` | Both | Server name in the client. 1 to 64 letters, digits, `_` or `-`; default `garage-audio` |
| `--ssh-host USER@HOST` | stdio | SSH target of the audio host. ASCII letters, digits and `_.@:[]-`; the user and host must not start with `-`. Default: the placeholder `<user>@<audio-host>` |
| `--container NAME` | stdio | Dashboard container. Default `garage-audio-dashboard`; with the full stack it is `garage-audio-next-dashboard` |
| `--script PATH` | stdio | `scripts/dashboard-mcp` on the machine that runs the client. Default: the one in this checkout, or a placeholder path when there is none. A relative path is made absolute |
| `--url URL` | http | The endpoint. Default: the placeholder `https://<garage-audio-host>:<port>/mcp`. Credentials, a query or a fragment in it are refused |

An option for the other transport is a usage error. **There is no option for the token**,
because arguments end up in shell history and process lists. The HTTP entry for `claude-code`
contains `${GARAGE_AUDIO_MCP_TOKEN}`: export that variable where you start Claude Code, and
keep the token out of `.mcp.json`, which is normally committed. The entries for
`claude-desktop` and `cursor` contain `<YOUR_BEARER_TOKEN>`: replace it in the client's own
file, and keep that file private and out of version control.

## `scripts/install.sh`

```sh
scripts/install.sh [--venv DIR] [--dry-run] [INIT OPTIONS]
```

From a checkout, it runs `garage-audio init` and then `garage-audio doctor --phase
preinstall`. It never uses `sudo` and starts nothing. `--venv DIR` also installs the command
into a virtual environment there. `--dry-run` writes nothing and skips the checks. All other
options go to `init`. `PYTHON` selects the interpreter.

Its exit status is that of the first step that failed. A 1 from the checks still leaves the
candidates written.

## Exit status

| Status | `doctor` | `status`, `version` | `status-page` | `init` | `mcp-config` |
|---|---|---|---|---|---|
| 0 | No check failed; warnings do not count | Success, in every setup mode | Printed with `--once`, in every state | Written, unchanged or dry run | Printed |
| 1 | At least one check failed | | Cannot listen on the address | Existing files differ and were left alone | |
| 2 | Usage error | Usage error | Usage error or invalid value | Usage error, invalid value or a directory it cannot use | Usage error or invalid value |

| Status | `backup` | `backup verify` | `restore` | `support-bundle` |
|---|---|---|---|---|
| 0 | Written | Intact | Unpacked | Written, also when the journal could not be read |
| 1 | | Not intact | Not intact; nothing is left behind | Something could not be masked; nothing is written |
| 2 | Usage error, or something cannot be backed up | Usage error or no such file | Usage error, no such file or a directory it cannot use | Usage error or a file it cannot create |

| Status | `tune` | `bundle` | `routing` | `target` | `room-modes`, `decay` |
|---|---|---|---|---|---|
| 0 | Done | Done; for `validate`, the bundle is valid | Done, also with conflicts or when no rule matches | Done, also for a plan without cuts | Done, whatever the result says |
| 1 | The step is refused | The bundle or the change is refused | A rule, value or file is refused or not found | A file or the state directory cannot be used | An input file cannot be read or is not JSON |
| 2 | Usage error or invalid value | Usage error or a file it cannot open | Usage error | Usage error or refused value, including an unknown curve | Usage error or refused value |

| Status | `multisub` | `loudness` | `sync` | `gain-staging` | `mic-check` |
|---|---|---|---|---|---|
| 0 | Done; for `audit`, the plan is safe, possibly with warnings | Done; `budget` also when it finds a risk | Done, possibly with warnings | Done, possibly with warnings; `analyze` also when it finds clipping | Done, also with warnings |
| 1 | `audit` finds a violation, or an input file cannot be read or is not JSON | The plan of `plan` fails its safety audit | A plan fails the safety audit, or an input file cannot be read or is not JSON | `audit` finds a violation, or an input file cannot be read or is not JSON | A check fails, a file cannot be read, or the JSON is invalid, also on the command line |
| 2 | Usage error or refused value | Usage error or refused value | Usage error or refused value, including invalid JSON on the command line | Usage error or refused value, including invalid JSON on the command line | Usage error or refused value |

Any command exits with 130 when interrupted and 141 when its output is cut off by a closed
pipe.
