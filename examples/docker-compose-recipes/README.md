# Docker Compose recipes

Three self-hosting profiles to copy and adapt. The [deployment guide](../../docs/SELF_HOSTED_DEPLOYMENT_RECIPES.md) helps you choose
one, and covers upgrades and rollback.

| Recipe | For | What the file does |
|---|---|---|
| [`01-dedicated-mini-pc-usb-dac.yml`](01-dedicated-mini-pc-usb-dac.yml) | A garage mini-PC with a USB DAC, CamillaDSP and Music Assistant | **Review only.** Shows the audio stack on one page and checks your values. `garage-audio-network.service` starts the real stack |
| [`02-headless-server-remote-mcp.yml`](02-headless-server-remote-mcp.yml) | A server without sound hardware, with the dashboard and MCP for a remote AI client | Starts two containers on loopback |
| [`03-home-assistant-bridge.yml`](03-home-assistant-bridge.yml) | Garage door and workshop light change the listening scene | Starts Home Assistant on loopback and supplies three automations |

> **Status:** written from the source and checked with the validator below. **No container was started and no DAC, Home Assistant or
> AI client was connected for these recipes.** Nobody has completed the full audio installation on a second host
> ([known gaps](../../docs/operations/install.md#known-gaps)).

No images are published. Recipes 01 and 02 need images that you [build yourself](../../docs/operations/install.md#2-build-the-three-images)
on Linux x86_64. That takes longer than the five minutes below, and so does a full audio installation.

## Launch and validate in five minutes

Run everything from the root of the repository.

### 1. Validate the files

Needs Python 3 only, and starts nothing:

```sh
python3 examples/docker-compose-recipes/validate_recipes.py
```

### 2. Write your private environment file

Keep it outside the checkout, for example as `/srv/garage-audio/recipe.env`, with mode 600. Take only the block for your recipe. All
values here are placeholders:

```sh
# Recipe 01
MA_PATCHED_IMAGE=sha256:<patched-music-assistant-image-id>
AUDIO_IMAGE=sha256:<audio-image-id>
DASHBOARD_IMAGE=sha256:<dashboard-image-id>
GARAGE_MA_STATE_DIR=/srv/garage-audio/state/ma
GARAGE_MUSIC_DIR=/srv/garage-audio/state/music
GARAGE_DASHBOARD_DATA_DIR=/srv/garage-audio/state/dashboard/data
GARAGE_DASHBOARD_AUTH_DIR=/srv/garage-audio/state/dashboard/auth
GARAGE_LAN_IP=192.0.2.10
GARAGE_APP_AUTHORITIES=127.0.0.1:8098,localhost:8098,192.0.2.10:8098
GARAGE_TRUSTED_LAN_AUTHORITY=
# For this check only. The service finds the real nodes at every start.
GARAGE_AUDIO_PCM_NODE=/dev/snd/<pcm-node>
GARAGE_AUDIO_CONTROL_NODE=/dev/snd/<control-node>
```

```sh
# Recipe 02
DASHBOARD_IMAGE=sha256:<dashboard-image-id>
GARAGE_DASHBOARD_DATA_DIR=/srv/garage-audio/state/dashboard/data
GARAGE_DASHBOARD_AUTH_DIR=/srv/garage-audio/state/dashboard/auth
GARAGE_APP_AUTHORITIES=127.0.0.1:8098,localhost:8098
```

```sh
# Recipe 03
GARAGE_AUDIO_HOME_ASSISTANT_IMAGE=<image>@sha256:<digest>
GARAGE_AUDIO_HOME_ASSISTANT_CONFIG_DIR=/srv/home-assistant/config
GARAGE_LAN_IP=192.0.2.10
GARAGE_AUDIO_HA_DOOR_ENTITY=binary_sensor.garage_door
GARAGE_AUDIO_HA_LIGHT_ENTITY=light.workshop
```

### 3. Check it with Docker Compose

This prints nothing if the file and your values fit together. It starts nothing:

```sh
RECIPE=examples/docker-compose-recipes/02-headless-server-remote-mcp.yml
docker compose --env-file /srv/garage-audio/recipe.env -f "$RECIPE" config --quiet
```

For recipe 01, add `--profile config-review` before `config`. **Recipe 01 ends here.** Continue with the
[install procedure](../../docs/operations/install.md); never start this file.

### 4. Start recipe 02

Create the two directories and two different tokens. The dashboard refuses a state directory or a token file that others can read:

```sh
sudo install -d -o 1000 -g 1000 -m 0700 /srv/garage-audio/state/dashboard/data /srv/garage-audio/state/dashboard/auth
for name in dashboard-token mcp-http-token; do
  sudo -u '#1000' sh -c 'umask 077; set -C; python3 -c "import secrets; print(secrets.token_urlsafe(48))" > "$1"' \
    sh "/srv/garage-audio/state/dashboard/auth/$name"
done
```

An existing token file is not overwritten. Then start it and look:

```sh
docker compose --env-file /srv/garage-audio/recipe.env -f "$RECIPE" up -d
docker compose --env-file /srv/garage-audio/recipe.env -f "$RECIPE" ps
curl -fsS http://127.0.0.1:8098/healthz                                  # expect: {"ok":true}
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8770/mcp       # expect: 401, because no token was sent
```

`401` is the good answer: the MCP server runs and refuses strangers. How to connect a client is in the
[guide](../../docs/SELF_HOSTED_DEPLOYMENT_RECIPES.md#connect-an-ai-client).

### 5. Start recipe 03

You need a running Garage Audio dashboard with `garage-audio.example.local:8098` in its `GARAGE_APP_AUTHORITIES`.

1. Save the [three example scenes](#example-scenes-for-recipe-03) first.
2. Start it with the command from step 4 and `RECIPE=examples/docker-compose-recipes/03-home-assistant-bridge.yml`. Open
   `http://127.0.0.1:8123` on that host, or through an SSH tunnel, and create the Home Assistant account.
3. Do [Install the package](../../docs/guides/home-assistant-and-webhooks.md#install-the-package), including the session refresh. **Without
   the refresh, everything stops after one hour**, because a Garage Audio session lasts that long.
4. In your copy of that package, delete the automation `garage_audio_door_open_scene`. Recipe 03 has its own for the door.
   Delete `garage_audio_quiet_hours` too if you do not want both.
5. Copy the automations into place. The file is generated from the recipe with your entity ids:

   ```sh
   docker compose --env-file /srv/garage-audio/recipe.env -f "$RECIPE" exec home-assistant \
     cp /garage-audio/scene-pairings.yaml /config/packages/garage_audio_scene_pairings.yaml
   ```

6. Use *Developer tools*, *YAML*, *Check configuration*, then restart Home Assistant.

**You already have Home Assistant?** Do not start another one. Copy the text below `content:` into a file in your packages directory,
remove the six leading spaces, and replace the entity ids.

## Example scenes for recipe 03

`morning_workshop`, `driveway_mode` and `quiet_night` are examples, **not built-in scenes**. The built-in ones are `reference`, `late_night`,
`speech_podcast`, `garage_party` and `background_ambient`. The values below come from the
[scene pack](../scenes/shop-workday-scenes.example.json); they are not measured for your garage.

Give each object to your AI client as the arguments of `scene_save`, or send it to the
[dashboard API](../../docs/guides/home-assistant-and-webhooks.md#try-it-with-curl) as `args` of that operation:

```json
[
  {"id": "morning_workshop", "name": "Morning workshop", "sub_trim_db": -4, "max_volume_pct": 45, "duration_minutes": 120,
   "filters": {"mains": [{"type": "Lowshelf", "freq": 100, "q": 0.7, "gain": -3},
                         {"freq": 400, "q": 0.7, "gain": -2},
                         {"type": "Highshelf", "freq": 4000, "q": 0.7, "gain": -3}],
               "sub": [{"type": "Lowshelf", "freq": 50, "q": 0.7, "gain": -3}]}},
  {"id": "driveway_mode", "name": "Driveway mode", "sub_trim_db": -6, "max_volume_pct": 55, "duration_minutes": 180,
   "filters": {"mains": [{"type": "Lowshelf", "freq": 120, "q": 0.7, "gain": -4}],
               "sub": [{"type": "Lowshelf", "freq": 60, "q": 0.7, "gain": -4}]}},
  {"id": "quiet_night", "name": "Quiet night", "sub_trim_db": -12, "max_volume_pct": 25, "duration_minutes": 90,
   "filters": {"mains": [{"type": "Lowshelf", "freq": 150, "q": 0.7, "gain": -8},
                         {"type": "Highshelf", "freq": 5000, "q": 0.7, "gain": -2}],
               "sub": [{"type": "Lowshelf", "freq": 80, "q": 0.7, "gain": -8}]}}
]
```

- **A scene that changes the sound settings stops the music**, until a person presses Play. No scene starts it.
- **A scene replaces a measured room correction.** `scene_revert` brings it back.
- **The volume ceiling works once**, when the scene is applied, and needs Music Assistant.
- **The 4-hour play cap and the limiter stay as they are.** No scene and no automation can change them.
  `duration_minutes` is information only and stops nothing.

## Customize without committing host values

- **Change values in your private file, not in the recipe.** Compose stops with a clear message if a required one is missing.
- **Prefer a file outside the checkout.** Git ignores `.env` and `.env.*` in this repository, but not other names.
- **Never put a token into it.** Tokens have their own files, with mode 600.
- **Need a different structure?** Copy the recipe to a private directory. The validator checks a copy too:
  `python3 examples/docker-compose-recipes/validate_recipes.py /path/to/that/directory`.
- **Do not paste the output of `docker compose config`** without `--quiet` into an issue: it contains your values.
- **Before you contribute a recipe**, run the validator and, after `git add -N`, `python3 scripts/check-no-host-values.py`.

## What the validator does not prove

It checks structure, hardening, references, credentials and host values. It does not know the full Compose schema, whether an image exists
or whether a container works. Use step 3 for the schema. A pattern check can also miss a credential, so read your diff.

Found a gap, or got one running? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) or
[a pull request](https://github.com/blankenshipz/garage-audio/pulls).
