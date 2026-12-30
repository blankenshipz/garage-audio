# Self-hosted deployment recipes

Your garage, your hardware, your music system: no cloud service of ours, no account with us. This page helps you choose one of three
deployment profiles, check your host, and upgrade with a way back.

> **Honest status.** Garage Audio is one person's working installation, published as source. The recipes were written from the code and
> checked with a validator; no container was started for them. Nobody has completed the full audio installation on a second host yet.
> **You can be the first**, and [a report of where it stopped](#help-the-next-person) is worth as much as a success.

## Choose your profile

| | [1. Garage mini-PC](#profile-1-dedicated-mini-pc-with-a-usb-dac) | [2. Headless server](#profile-2-headless-server-with-remote-mcp) | [3. Home Assistant](#profile-3-home-assistant-companion) |
|---|---|---|---|
| You want | Spotify to the garage speakers, with DSP and protection | An AI client that plans and calculates for your garage | The door and the lights to change the sound |
| You need | Linux x86_64, root, a USB DAC, a wired LAN port | Linux x86_64 with Docker | A running dashboard, Home Assistant |
| Makes sound | Yes | No | No. It can only change or stop it |
| Effort | A porting job of days | Building one image, then minutes | About an hour, with the login and the scenes |
| Recipe | [`01-dedicated-mini-pc-usb-dac.yml`](../examples/docker-compose-recipes/01-dedicated-mini-pc-usb-dac.yml), **review only** | [`02-headless-server-remote-mcp.yml`](../examples/docker-compose-recipes/02-headless-server-remote-mcp.yml) | [`03-home-assistant-bridge.yml`](../examples/docker-compose-recipes/03-home-assistant-bridge.yml) |

**Not sure?** Start with profile 2: it touches no sound device. Or try the
[offline planners](guides/quickstart.md#try-the-offline-planners), which need only Python. The commands for each recipe are in the
[recipe README](../examples/docker-compose-recipes/README.md).

## Pre-flight checklist

For every profile:

- [ ] The host is Linux x86_64. The CamillaDSP binary in the images is [amd64 only](operations/porting.md#amd64-only)
- [ ] The recipes pass: `python3 examples/docker-compose-recipes/validate_recipes.py`
- [ ] Your values are in a private file outside the checkout, mode 600
- [ ] Images are local `sha256:` ids or pinned digests, never `latest`
- [ ] Tokens are in files of their own, mode 600, and not in the environment file
- [ ] No router port forward and no public tunnel leads to the host

For profile 1 also:

- [ ] `garage-audio doctor --phase preinstall` reports no failure
- [ ] You have read [porting](operations/porting.md) and the [known gaps](operations/install.md#known-gaps)
- [ ] `python3 scripts/bootstrap-container-audio.py --inspect` lists the DAC, and no desktop audio service uses it
- [ ] You know which output feeds which speaker. **A wrong order can destroy a tweeter**
- [ ] The amplifier is off, or at minimum, for every first start

## Profile 1: dedicated mini-PC with a USB DAC

```text
Spotify app -> Music Assistant -> Squeezelite -> PipeWire -> CamillaDSP -> USB DAC -> amplifier
               (own LAN address)  (audio-transport)          (audio-device, no network)
```

**The recipe is a map, not a launcher.** It shows every container, mount and account of the audio stack in one file and lets Compose check
your values. All its services have a profile, so a plain `docker compose up` starts nothing.

The running stack is owned by `garage-audio-network.service`. At every start it creates the private network, checks the DAC against your
policy, and starts all roles in order. The shipped `compose.audio-network.yaml` is marked "unactivated" and `compose.audio-hardware.yaml`
"release-gated" for that reason: on their own they lack those checks. Never use `docker compose up` for this stack.

The supported path:

1. [Build the three images](operations/install.md#2-build-the-three-images) and note their ids.
2. Prepare the [state directories and the environment](operations/install.md#3-state-directories-and-environment). Give the dashboard's
   data directory mode **0700**: the application refuses one that a group can read.
3. Check the values with recipe 01.
4. [Bootstrap the DAC](operations/install.md#5-device-bootstrap), which writes `/etc/garage-audio/docker-device.json`.
5. [Freeze the six Compose files](operations/install.md#7-frozen-inputs-and-boot-configuration) and write
   `/etc/garage-audio/audio-boot.json`. Use the originals, not the recipe.
6. [Install the unit](operations/install.md#8-owner-unit-and-drop-ins), then do the [first start](operations/install.md#9-first-start) with
   the amplifier off. Enable it at boot only if you accept that [Spotify can resume by itself](audio-recovery.md#startup-sound-risk-important-activation-prerequisite).

**The largest open step** is Music Assistant with Spotify Connect: there is
[no supported path for a fresh host](operations/install.md#4-music-assistant-spotify-connect-and-tokens). Read it before you buy hardware.

**What protects your speakers:** only `audio-device` can open the DAC, and it has no network. It enforces the limiter, cut-only EQ and the
4-hour play cap. See [safety invariants](guides/safety-invariants.md).

## Profile 2: headless server with remote MCP

The dashboard and the Garage Audio MCP server run on a host without sound hardware. Your AI client can plan rooms and scenes and use the
calculators. Tools that need the audio worker or Music Assistant say that it is unavailable.

Follow [the README](../examples/docker-compose-recipes/README.md#4-start-recipe-02) to start it. Both ports, 8098 for the dashboard and 8770
for MCP, are published on `127.0.0.1` only.

**On a host with the audio stack, do not use this recipe.** Port 8098 is taken there, and MCP is already available through SSH without an
open port. Use [`scripts/dashboard-mcp`](guides/mcp.md#over-stdio-default) with `GARAGE_MCP_CONTAINER=garage-audio-next-dashboard`.

### Connect an AI client

Tailscale or WireGuard makes the server reachable for your own devices, and SSH carries the traffic. On your computer:

```sh
ssh -N -L 8770:127.0.0.1:8770 -L 8098:127.0.0.1:8098 <user>@<audio-host>
```

Then print the entry for your client, and merge it into the client's own file:

```sh
garage-audio mcp-config --client claude-desktop --transport http --url http://127.0.0.1:8770/mcp
garage-audio mcp-config --client cursor --transport http --url http://127.0.0.1:8770/mcp
```

| Client | How |
|---|---|
| Claude Desktop | The entry runs the third-party `mcp-remote` bridge through `npx`, which needs Node.js |
| Cursor | URL and header in `~/.cursor/mcp.json` |
| Claude Code | `--client claude-code`. The token comes from a variable, so it stays out of the project's `.mcp.json` |
| Grok Bot and others | Any client on your computer that supports MCP Streamable HTTP with an `Authorization: Bearer` header. Not tested by us |

**A bot that runs in its provider's cloud cannot reach this server**, and that is on purpose. Do not open a port for it. The separate
[OAuth connector](remote-oauth.md) for that case is source only and not activated.

### Token and security notes

- **Two different tokens.** `mcp-http-token` is for the client. `dashboard-token` is for the dashboard login and never belongs in a client
  file or a prompt.
- **The MCP token is full access.** By default changes apply directly, without an approval step. With an audio stack behind it, the client
  could also start playback, inside the fixed limits.
- **There is no TLS.** Keep the ports on loopback and use the tunnel. Never use Tailscale Funnel, a port forward or a public proxy.
- **To revoke access,** replace the token file and restart the `mcp-http` container.
- **No answer on port 8770 after a reboot?** `mcp-http` shares the network of the dashboard container. Run the `up -d` command again.
- **Answers go to your AI provider.** They can contain room names and notes.
- **Use an ordinary SSH account** without `sudo`. Membership of the `docker` group is equivalent to root.

More: [remote access](guides/deployment-and-operations.md#remote-access-over-tailscale) and the [security policy](../SECURITY.md).

## Profile 3: Home Assistant companion

| Trigger | Time | Example scene | Effect |
|---|---|---|---|
| The workshop light goes on | 06:00 to 11:00 | `morning_workshop` | Less rumble and treble, ceiling 45 % |
| The garage door opens | 06:00 to 21:00 | `driveway_mode` | Less bass, ceiling 55 % |
| The garage door opens or closes | 21:00 to 06:00 | `quiet_night` | Much less bass, ceiling 25 % |

**These scenes are examples, not built-in ones.** [Save them first](../examples/docker-compose-recipes/README.md#example-scenes-for-recipe-03),
with values for your garage. Until then, Home Assistant shows a notification that the scene was not confirmed.

What to expect:

- **The music stops when a scene changes the sound settings.** A person presses Play to continue. If that annoys you when you drive in, leave
  that automation out.
- **Home Assistant never starts sound here.** Keep it that way: an automation does not know whether an ear is at the speaker.
- **The 4-hour play cap, the limiter and the cut-only EQ stay intact.** The audio worker enforces them, not Home Assistant.
- **A volume ceiling works once.** Somebody can turn it up again a minute later.
- **A session lasts one hour.** The
  [session refresh](guides/home-assistant-and-webhooks.md#install-the-package) is part of the setup, not an option.
- **Home Assistant holds a powerful token.** Everybody who can read its configuration or backups has it. LAN HTTP is not encrypted, so use a
  LAN you trust or a tailnet.

There is no Garage Audio add-on, webhook or MQTT client. What exists is in the
[Home Assistant guide](guides/home-assistant-and-webhooks.md).

## Upgrade safely

### Profiles 2 and 3

1. Note the image ids that run now, and keep those images.
2. Stop the recipe with `docker compose ... stop` and copy its data directory. Keep the copy private: it can hold credentials.
3. Put the new image id into your private file. Run the validator and `docker compose ... config --quiet`.
4. Start it with `up -d` and repeat the checks.
5. To go back, stop it, put the old id back, and restore the copy if the new version changed the data. Then start it again.

### Profile 1

The full commands are in [release upgrades](guides/deployment-and-operations.md#release-upgrades). The order matters:

1. **Prepare while the music plays.** Tag and save the running images, build the new ones, and create a **new** release directory. Never edit
   the old one: its files are pinned by sha256.
2. **Fill in your rollback page** from [`ROLLBACK.example.md`](../examples/deploy/ROLLBACK.example.md) before you stop anything.
3. **Turn the amplifier down and stop the service.** Confirm that no container is left:

   ```sh
   sudo systemctl stop garage-audio-network.service
   sudo docker ps --filter label=garage.audio.generation     # expect: no rows
   ```

4. **Back up the host files.** Do this in a root shell, with `BACKUP` set to a new root-only directory (mode 0700):

   ```sh
   cp -a /etc/garage-audio "$BACKUP/etc-garage-audio"
   ```

   That directory has the two files that bind the installation to your host:

   | File | Owner, mode | On an upgrade |
   |---|---|---|
   | `/etc/garage-audio/audio-boot.json` | root, 0600 | Gets new paths, hashes and image ids. Change it together with the release in the recovery drop-in |
   | `/etc/garage-audio/docker-device.json` | root, 0444 | Stays as it is, unless the DAC or the wiring changes |

   Also back up the Music Assistant state, the dashboard data, the unit with its drop-ins and the network helper, as
   [the full procedure](guides/deployment-and-operations.md#2-stop-and-back-up) shows.
5. **Check, then start once:**

   ```sh
   sudo python3 scripts/check-host-config --installed \
     --boot-config /etc/garage-audio/audio-boot.json \
     --device-policy /etc/garage-audio/docker-device.json
   sudo systemctl daemon-reload
   sudo systemctl start garage-audio-network.service         # can make sound
   ```

6. **Listen to every speaker at a low volume.** Keep the old release, images and backup until the new one has survived a reboot and some days
   of use.

## Roll back

Go back when the state is `terminal` or `exhausted` because of the new release, or when playback or a limit is wrong. **Do not go back for
`waiting_for_dhcp` or `waiting_for_device`:** those are the router and the DAC, and the service continues by itself.

1. Turn the amplifier off. Save the journal, then stop the service.
2. Check that the old images are still there. The service never downloads one.
3. Put back `audio-boot.json` with owner root and mode 0600, and the unit with its drop-ins.
4. **Compare `docker-device.json` with the backup; do not simply copy it back.** If it differs, check every speaker cable first and follow
   [changing the speaker layout](hardware-profiles.md#changing-the-speaker-layout).
5. Run `check-host-config --installed` from the **old** checkout, then start the service once.

The commands are in [`ROLLBACK.example.md`](../examples/deploy/ROLLBACK.example.md). The [rollback contract](docker-rollback.md) says what a
rollback must preserve; it is not a procedure, and neither has been verified on a second host.

## Two rules that keep you out of trouble

### Respect `Restart=no`

Exit 1 of `garage-audio-network.service` means that a person has to look: it covers security, DAC and policy stops, and retries that are used
up. The base unit has `Restart=no`, and the recovery drop-in lets systemd retry **only exit 75**, a temporary start problem.

- Never add `Restart=always` or `Restart=on-failure`, a watchdog, or a Compose restart policy to the audio stack.
- Never start one of its containers by hand.
- After exit 1, find the cause in `journalctl -u garage-audio-network.service`, then start it once.

```sh
systemctl show garage-audio-network.service -p Restart -p RestartForceExitStatus
```

Expect `Restart=no` and `RestartForceExitStatus=75`. [Why](audio-recovery.md#why-systemd-restart-is-not-the-safety-net).

The containers of recipes 02 and 03 use `unless-stopped`. They own no DAC and no audio network, so a restart cannot repeat a sound.

### Never prune Docker blindly

`docker system prune`, `docker image prune --all` and `docker volume prune` can delete what you need to go back: the stopped containers, the
images of the old release, which no registry has, and the volume with the accepted DSP configuration. Look with `sudo docker system df`, and
remove single images by id once you no longer need them.
[Details](guides/deployment-and-operations.md#never-prune-a-shared-audio-host-blindly).

## Help the next person

This project has run on one host. Every other garage teaches us something, and you do not need to write code:

- **Got it running?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with your DAC model, distribution and Docker
  version. A second working installation would be news.
- **Got stuck?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) too, with the step where it stopped and the message.
- **Improved a recipe?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls). Run the validator first, and read
  [CONTRIBUTING.md](../CONTRIBUTING.md).
- **Found a security problem or a way past a speaker limit?** Do not open a public issue. Follow [SECURITY.md](../SECURITY.md).

Leave addresses, serial numbers, tokens and account names out of a report.

## Related

- [Recipe README](../examples/docker-compose-recipes/README.md) and [deployment and operations](guides/deployment-and-operations.md)
- [Install procedure](operations/install.md), [porting](operations/porting.md) and [backup and restore](operations/backup-restore.md)
- [Connecting MCP clients](guides/mcp.md) and [listening scenes](listening-scenes.md)
- [Troubleshooting](guides/troubleshooting.md)
