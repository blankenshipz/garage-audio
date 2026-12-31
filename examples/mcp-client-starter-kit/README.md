# MCP client starter kit

An offline check for MCP client configurations and agent workflows, with the standard library
only. It reads the tool registries in this checkout, starts no server, opens no connection and
reads no environment variable. The [integration guide](../../docs/MCP_CLIENT_INTEGRATION_GUIDE.md)
has the client templates and recipes.

**It is advisory and not the server-side enforcement.** A pass means the payload breaks none of
the rules below. It does not mean the change is safe for your speakers.

## Use

Run from the repository root:

```sh
kit=examples/mcp-client-starter-kit/verify_mcp_contracts.py
python3 $kit                                  # the built-in sample client configs
python3 $kit --list-presets
python3 $kit --preset preflight               # exit 0
python3 $kit --preset cut-only-eq             # exit 0
python3 $kit --preset unsafe-boost            # exit 2
python3 $kit --preset unknown-tool            # exit 2
python3 $kit --workflow my-workflow.json --json
python3 $kit --client-config my-template.json
```

Exit status is 0 for valid and safe input, and 2 for anything else, including a file that cannot
be read or parsed.

`--client-config` is for shareable templates: it rejects real hosts and tokens. Do not point it
at your private client file expecting a pass.

## Workflow format

```json
{
  "name": "one cut",
  "speaker": {"drivers": ["woofer", "tweeter"], "enclosure": "sealed", "tweeter_highpass_hz": 2500},
  "steps": [
    {"server": "garage-audio", "tool": "dsp_eq_set",
     "arguments": {"channel": "left",
                   "filters": [{"type": "Peaking", "freq": 110, "q": 2.0, "gain": -3.0}]}}
  ]
}
```

* `server` is `garage-audio`, `garage-audio-ops` or `garage-audio-read-only`.
* `speaker` is required when a step changes or plays sound. Its fields are `drivers`
  (`subwoofer`, `woofer`, `midrange`, `tweeter`, `fullrange`), `enclosure` (`sealed`, `ported`,
  `horn`, `open_baffle`), `tweeter_highpass_hz`, `ported_tuning_hz`, `subsonic_hpf_hz` and
  `limiter_dbfs`. The kit cannot check that they match your hardware.

## What is rejected

* A server or tool that does not exist, and arguments that do not match the tool's schema.
* Positive EQ, trim, channel gain or boost; signal peaks above -12 dBFS.
* A limiter outside -12.0 to -0.1 dBFS; play time over 240 minutes; delay below 0 or above 20 ms.
* A tweeter without a high-pass of at least 800 Hz; a ported enclosure without a high-pass of at
  least max(18 Hz, 0.75 × tuning).
* Non-finite numbers, booleans or strings where a number belongs, duplicate keys, files over
  256 KiB and deeply nested JSON.

It fails closed, so some legitimate calls are rejected too:

* A tool that changes something and has no rule in `REVIEWED` in the script (for example volume,
  playback, scenes, backups, `agent_ask`).
* Free-form objects such as a CamillaDSP `config`, where gain can hide (`makeup_gain`, mixer
  gain).
* Legacy Garage Audio names whose schema cannot be loaded offline, except the status tools.

What it does not check:

* EQ ranges that depend on the filter type or channel (for example a shelf's frequency and Q, or
  the 300 Hz ceiling on a sub). The schemas give only the outer range; the server checks the rest.
* Whether a tool's declared access level is right. Tools the code marks `read`, `silence` or
  `stop` need no rule here.

See the guide for which limits the servers themselves enforce.

## Tests

```sh
python3 -m unittest tests/mcp_client_starter_kit.py
```
