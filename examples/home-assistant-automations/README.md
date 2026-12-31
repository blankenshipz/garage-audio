# Home Assistant garage automations

Four [Home Assistant](https://www.home-assistant.io/) blueprints for Garage Audio. The full guide, with the setup they need, is
[Home Assistant garage automations](../../docs/HOME_ASSISTANT_GARAGE_AUTOMATIONS.md).

> **Status:** written from the server code and checked with the validator below. **Not tested in a real Home Assistant, and not with a real
> garage door, smart plug or DAC.**

| Blueprint | What it does |
|---|---|
| [`01-garage-door-scene-switch.yaml`](01-garage-door-scene-switch.yaml) | Room EQ scene when the door is closed, driveway scene when it is open. Does nothing during quiet hours |
| [`02-shop-tool-auto-duck.yaml`](02-shop-tool-auto-duck.yaml) | Lowers or pauses the music when a tool draws more than 400 W. Never raises it again |
| [`03-quiet-hours-neighbor-mode.yaml`](03-quiet-hours-neighbor-mode.yaml) | Quiet scene in the evening, daytime scene in the morning. Reads the limiter, but cannot change it |
| [`04-idle-and-playcap-guard.yaml`](04-idle-and-playcap-guard.yaml) | Tells you before the 4-hour play cap, and stops the sound in an empty garage |

None of them starts playback, raises the volume or extends the play cap. None contains an address or a secret.

## Check the files

From the root of the repository. It needs Python 3 and nothing else:

```sh
python3 examples/home-assistant-automations/validate_automations.py
```

Exit code 0 means that all four passed. It checks the YAML, the keys `alias`, `triggers` and `actions`, the blueprint inputs, the list of
allowed actions, that there is no address or secret, and the limits: cuts of -12 to 0 dB, a limiter from -12 to -0.1 dBFS, and at most
240 minutes. It does not replace *Check configuration* in Home Assistant.

## Import into Home Assistant

You need Home Assistant 2024.10 or newer.

1. **Prepare the connection** as in [the guide](../../docs/HOME_ASSISTANT_GARAGE_AUTOMATIONS.md#set-up-the-connection). Without the
   `rest_command` entries, the blueprints can do nothing.
2. **Copy the four YAML files** to `/config/blueprints/automation/garage_audio/`. Or use *Settings*, *Automations & scenes*, *Blueprints*,
   *Import blueprint* and paste the GitHub address of one file.
3. **Reload** the automations in *Developer tools*, *YAML*, if you copied the files.
4. **Create an automation** from each blueprint that you want, and choose your sensors and scenes.

Do not paste a file into `automations.yaml`: it is a blueprint, and `!input` works only there.

Something missing or wrong? Open an [issue](https://github.com/blankenshipz/garage-audio/issues) or a
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
