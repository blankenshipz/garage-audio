# Troubleshooting bundles

Five diagnostic bundles for failures that really happen in a garage, and a script that finds the cause from the
evidence and prints the next steps. **Every bundle is a synthetic, anonymized example.** None was captured from a real
system.

| Bundle | What you notice | Severity |
|---|---|---|
| [01-silent-spotify-playback](01-silent-spotify-playback.json) | Spotify shows playing, the room is silent | High |
| [02-usb-dac-reindexed-exit1](02-usb-dac-reindexed-exit1.json) | The USB DAC moved to another card number after a reboot, and the owner unit stopped with exit 1 | High |
| [03-garage-ground-loop-hum](03-garage-ground-loop-hum.json) | 60/120 Hz hum, and a buzz that follows the dimmer | Medium |
| [04-clipping-and-garage-rattle](04-clipping-and-garage-rattle.json) | Harsh sound, boomy bass, and a garage door that rattles at 62 Hz | High |
| [05-mcp-safety-bound-rejection](05-mcp-safety-bound-rejection.json) | An AI agent asked for +6 dB and a 500 Hz tweeter high-pass, and was refused | Info |

## Run it

From the root of the checkout. It needs only Python 3, no installation, network, audio hardware or root:

```sh
python3 examples/troubleshooting-bundles/triage_bundles.py
python3 examples/troubleshooting-bundles/triage_bundles.py my-bundle.json
```

Exit status: 0 if every bundle is valid, clean and classified; 1 if any is not; 2 on a usage error.

The script only reads. The commands it prints are for you to review and run. The
[playbook](../../docs/DIAGNOSTICS_AND_RECOVERY_PLAYBOOK.md) explains each one and shows the whole output.

## Format

This is a teaching format. **It is not the file that `garage-audio support-bundle` writes**, and the script does not read
that one. To make your own, copy the closest example and change the values below `evidence`. No field stores the cause or
the severity: change the evidence, and the result changes. For example, set `nodes` in bundle 02 to the values of
`required_node`, and `ExecMainStatus` to 0: the new card index alone is then nothing to repair.

The errors and replies in bundle 05 come from calling this repository's MCP tools offline against the fake worker of the
test suite. Only the proposal ids are masked.

## Before you share a bundle

The script refuses IP addresses (except documentation ranges), tailnet and local host names, MAC addresses, tokens, keys,
`user@host`, home directories, and fields such as `serial` or `user` without a `<PLACEHOLDER>`. It names the place and never
prints the value. It knows patterns, not you: a bare name in free text is not found, so read the file yourself first.

For a real problem, review the output of `garage-audio support-bundle` and attach it to a
[GitHub issue](https://github.com/blankenshipz/garage-audio/issues). A new failure mode is a welcome
[pull request](https://github.com/blankenshipz/garage-audio/pulls).
