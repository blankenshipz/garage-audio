# Diagnostics and recovery playbook

From symptom to fix for five failures that garages produce, each with a [runnable example bundle](../examples/troubleshooting-bundles/README.md).

The bundles are **synthetic and anonymized**. The commands, paths and limits were checked against the source of this
repository. The recovery steps were **not** exercised on audio hardware for this page. For every other symptom and fault
code, see [troubleshooting](guides/troubleshooting.md).

## Safety first

**Electrical. These rules have no exception:**

- **Never defeat the AC safety ground.** No cheater plug, no 3-to-2 adapter, no cut or taped ground pin, not even for a
  test. Without it, one fault puts mains voltage on the chassis and, through the audio cables, on everything connected.
- Never bypass a GFCI or RCD, and never fit a larger breaker or fuse.
- Leave outlets, dimmers, panels and all fixed wiring to a licensed electrician.
- Switch off at the breaker and stop using anything that shocks, smells or gets hot.
- Switch amplifiers off before you move a cable.

**Sound.** Starting `garage-audio-network.service` can make sound, because Spotify may resume by itself. Turn the amplifier
down first ([startup sound risk](audio-recovery.md#startup-sound-risk-important-activation-prerequisite)).

**Recovery.** Use the owner unit only. Never `docker start`, `docker restart` or `docker rm -f` a container of the stack,
never add a restart policy, and never loop restarts on a `terminal` state.

## First five minutes

All of these only read, except that `support-bundle` writes one new private file:

```sh
garage-audio doctor
systemctl status garage-audio-network.service --no-pager
journalctl -u garage-audio-network.service -n 200 --no-pager
sudo python3 -B -m garage_audio.audio_recovery status --root /var/lib/garage-audio-network
garage-audio support-bundle --logs
```

The fourth must run where the `garage_audio` package can be imported, such as the root of a checkout. With an MCP client,
`diagnostics_analyze` finds the cause of "no sound" in one call ([smart diagnostics](smart-diagnostics.md)).

| Symptom | Go to |
|---|---|
| Spotify shows playing, the room is silent | [1](#1-playing-but-silent) |
| The DAC moved, or the owner stopped with exit 1 | [2](#2-usb-dac-moved-and-exit-1) |
| Hum or buzz, even with the music stopped | [3](#3-hum-and-dimmer-buzz) |
| Harsh sound, boomy bass, rattling door | [4](#4-clipping-boom-and-door-rattle) |
| An agent got `safety_limit` | [5](#5-an-mcp-request-was-refused) |

## Example triage

```sh
python3 examples/troubleshooting-bundles/triage_bundles.py
```

It works out the cause from the evidence in each bundle and exits with 0. This is its whole output:

```text
[HIGH] 01-silent-spotify-playback (synthetic example)
  Symptom:    Spotify shows playing, the room is silent
  Root cause: capture_connect_failed
  Evidence:
    - Player: playing. Worker: off, reason capture_connect_failed.
    - The capture never connected, so CamillaDSP got no samples and the DAC was not opened.
    - PipeWire socket: gid 0, mode 0755; the worker needs gid 1003, 0660.
    - Not the cause: the limiter (-1 dBFS) and the wiring; no audio got that far.
  Next steps:
    1. Turn the amplifier down, then press Pause and Play once in Spotify.
    2. If it repeats, find the transport: docker ps --all --filter label=garage.audio.generation --filter label=com.docker.compose.service=audio-transport --format '{{.ID}} {{.Status}}'
    3. Read its messages: docker logs <that-id> 2>&1 | grep container-transport
    4. If the image predates the socket fix in scripts/container-transport, rebuild the audio image and pin its new id in /etc/garage-audio/audio-boot.json.
    5. Then: sudo systemctl restart garage-audio-network.service
    6. Do not chmod the socket by hand, and do not restart the container with docker.

[HIGH] 02-usb-dac-reindexed-exit1 (synthetic example)
  Symptom:    USB DAC came back under another card index, owner stopped with exit 1
  Root cause: dac_node_ownership
  Evidence:
    - Card index 1 -> 2: harmless by itself, because the DAC is found by USB identity.
    - Device nodes must be 1002:1003 0600, but pcmC2D0p is 0:29 0660, controlC2 is 0:29 0660.
    - PermissionError is terminal: exit 1, Restart=no, 0 restarts. It stopped safely instead of flapping.
  Next steps:
    1. Turn the amplifier down first: starting the owner can make sound.
    2. Confirm: sudo python3 -B -m garage_audio.audio_recovery status --root /var/lib/garage-audio-network
    3. List the attached cards: python3 scripts/bootstrap-container-audio.py --inspect
    4. Check the nodes and the account: ls -ln /dev/snd/ ; getent passwd 1002
    5. Compare with the policy (changes nothing): sudo python3 scripts/bootstrap-container-audio.py --policy /etc/garage-audio/docker-device.json
    6. Repair the udev rule and account with --apply, as in docs/operations/install.md, step 5c. Do not chown by hand: that is lost at the next replug.
    7. Then start the owner once: sudo systemctl start garage-audio-network.service

[MEDIUM] 03-garage-ground-loop-hum (synthetic example)
  Symptom:    60/120 Hz hum with dimmer buzz
  Root cause: ground_loop_with_dimmer_noise
  Evidence:
    - Tones at 60 and 120 Hz with the music stopped: 60 Hz mains and its second harmonic.
    - It stops with the signal cables unplugged; unbalanced cables join gear on 2 AC circuits.
    - The buzz follows the dimmer, so dimmer noise adds to it.
  Next steps:
    1. NEVER defeat the AC safety ground: no cheater plug, no 3-to-2 adapter, no cut ground pin, not even for a test.
    2. Turn the amplifiers off and unplug the signal cables; reconnect one at a time to find the path.
    3. Use balanced TRS or XLR cables from a balanced output to a balanced input.
    4. If a run must stay unbalanced, put an audio isolation transformer in the signal line.
    5. Star grounding: feed all audio gear from one grounded strip on one circuit, after checking its load.
    6. Keep signal cables 30 cm from power cables, and put the dimmer on another circuit (electrician).
    7. Rank the causes: save ground_loop_request as hum.json, then: garage-audio power ground-loop hum.json

[HIGH] 04-clipping-and-garage-rattle (synthetic example)
  Symptom:    Harsh distortion, boomy bass and a rattling garage door
  Root cause: amplifier_input_overdrive + bass_resonance + door_rattle
  Evidence:
    - Peaks reach the amplifier 4.9 dB above its 1.4 V sensitivity, with 0 digital clips: the analog stage clips.
    - The bass is 5 dB too loud at 62 Hz.
    - The garage_door_track starts to rattle at 62 Hz, at the same peak.
  Next steps:
    1. Turn the volume down now: clipping can destroy tweeters.
    2. Add at least 4.9 dB of attenuation between DAC and amplifier (pad or input gain).
    3. Check the numbers: garage-audio gain-staging analyze --dac-dbu 16 --digital-trim-db -6 --amp-sensitivity 1.4 --analog-pad-db -5
    4. Cut only: dsp_update_peq {"channel": "left", "freq": 62, "q": 4, "gain": -5}, then the same for "right" (or once for "sub").
    5. Measure again. Never boost the dips around it.
    6. Door: nylon rollers, tight track bolts, new weatherstrip, and move the subwoofer away. Leave springs and lift cables to a professional.

[INFO] 05-mcp-safety-bound-rejection (synthetic example)
  Symptom:    MCP client asked for a boost and an unsafe tweeter high-pass
  Root cause: safety_limit_enforced
  Evidence:
    - dsp_update_peq gain=6 -> safety_limit: gain=6 is outside the allowed range -15.0..0.0
    - dsp_set_crossover tweeter_highpass_hz=500 -> safety_limit: tweeter_highpass_hz: must be >= 800
    - Nothing was applied: the configuration is unchanged. The limits worked.
  Next steps:
    1. Do not retry the same value, and do not look for a way around the limit.
    2. Read error.details: minimum and maximum give the allowed range.
    3. gain: use -12 to 0 dB (cut-only). Accepted here: dsp_update_peq {"channel": "left", "freq": 62, "q": 4, "gain": -4}
    4. tweeter_highpass_hz: use 800 Hz or higher. Accepted here: dsp_set_crossover {"tweeter_highpass_hz": 3000}
    5. Take the tweeter corner from its data sheet: 800 Hz is the floor of the software, not a safe value for every tweeter.

5 of 5 bundles valid, free of known sensitive patterns, and classified.
```

## 1. Playing, but silent

Spotify's "playing" says nothing about the DAC. Read `state`, `reason` and `signal` in `audio.status`, and go down the chain:

| Evidence | Meaning | Fix |
|---|---|---|
| Worker `off`, readiness `waiting_for_play`, no reason | It saw no new Play | Press Pause, then Play |
| Reason `capture_connect_failed` | The capture could not reach PipeWire, so CamillaDSP got nothing | [PipeWire socket](guides/troubleshooting.md#the-pipewire-socket-permission-race) |
| Another reason | The worker stopped the output | [Fault codes](guides/troubleshooting.md#playback-fault-codes) |
| `playing`, every peak at or below -80 dBFS | The signal is silent | Check the source and the volume |
| `playing` with a signal | The fault is behind the DSP | Check which DAC outputs the amplifier is on, then its power, input and gain |

Two suspects that are often innocent:

- **The limiter** clamps peaks (-1 dBFS by default). It does not mute, and it cannot be switched off.
- **The DAC outputs** come from the device policy. The built-in UMC1820 policy uses outputs 3 and 4, plus 5 for a sub, and
  never 1 and 2. An amplifier on 1 and 2 stays silent while everything reports success.

## 2. USB DAC moved, and exit 1

**A new card index alone is harmless.** The code finds the DAC by its USB identity in
`/etc/garage-audio/docker-device.json` and works out the device nodes at every start. What happens depends on the rest:

| Situation | Result |
|---|---|
| Same DAC, new index, correct nodes | Starts normally |
| DAC absent or off when a generation starts | **Not exit 1.** The owner waits as `waiting_for_device` and retries, at most every 300 s |
| DAC unplugged while a generation runs | `terminal`, exit 1 |
| DAC present, but nodes not 1002:1003 mode 0600 | `terminal`, exit 1 (the example) |
| Different serial, ALSA card id or bound USB port | `terminal`, exit 1. It never falls back to another card |

Exit 1 is final on purpose. The unit has `Restart=no`, and only exit 75, a temporary startup failure, is restarted by the
recovery drop-in. Do not "fix" this with `Restart=always`: it would retry a condition that needs a person. Repair the cause,
then start the owner once. See [device node ownership](guides/troubleshooting.md#device-node-ownership-after-reboot-or-replug)
and [device identity](guides/troubleshooting.md#device-identity-failures).

## 3. Hum and dimmer buzz

A 60 Hz tone, or 120 Hz as its second harmonic, that stays when the music stops is electrical. No EQ or software setting
cures it. (With 50 Hz mains, look for 50 and 100 Hz.)

1. Amplifiers off. Unplug the signal cables at the amplifier, then switch it on again at low volume. If the hum is gone, it
   came through the cables; if not, the amplifier or its supply needs service.
2. Amplifiers off again before each cable you reconnect. The one that brings the hum back shows the path.
3. Cure that path: **balanced TRS or XLR** at both ends, an **audio isolation transformer** in the signal line, or **star
   grounding**, with all audio gear on one grounded strip and one circuit after you check its load.
4. If the buzz follows the lights, move signal cables at least 30 cm from power cables, and have an electrician move or
   replace the dimmer.

`garage-audio power ground-loop hum.json` ranks the causes, and rejects a proposed fix that lifts the safety ground. More in
[power and grounding](power-grounding-advisor.md#diagnosing-hum).

## 4. Clipping, boom and door rattle

These are three faults, and the order matters:

1. **Gain staging.** In the example a +16 dBu DAC, 6 dB of digital headroom and an amplifier with 1.4 V sensitivity give
   4.9 dB too much. No digital sample clips, so `audio.status` looks clean while the amplifier input distorts. Add a pad or
   lower the input gain. If the reason is `output_clipped`, lower the volume or `headroom_db` instead.
2. **Cut-only PEQ.** Measure, then cut the peak at 62 Hz. The worker accepts peaking cuts of 0 to -12 dB, Q 0.5 to 10, from
   20 to 1000 Hz (up to 300 Hz on a sub). Do not fill dips: a boost costs headroom and is refused anyway.
3. **The door.** Fit nylon rollers, tighten the track and renew the weatherstrip. **Leave springs and lift cables to a
   professional; their tension can kill.** On a concrete slab the rattle travels through the air, so isolation mounts help
   little ([vibration advisor](vibration-advisor.md)).

## 5. An MCP request was refused

`safety_limit` means that protection worked and nothing was applied. It is not an outage, so do not retry the same value.

| Field | Use |
|---|---|
| `error.code` | `safety_limit`: a value is outside a speaker-protection limit |
| `error.message` | Which value, in words |
| `error.details` | `minimum` and, where there is one, `maximum`; sometimes `parameter`, `reason` and `requirements` |

| Asked for | Refused because | Compliant request |
|---|---|---|
| `dsp_update_peq` with `gain` 6 | EQ is cut-only | `gain` from -12 to 0, such as -4 |
| `dsp_set_crossover` with `tweeter_highpass_hz` 500 | The floor is 800 Hz | The corner from the tweeter's data sheet, such as 3000 |

- The refusal quotes -15 to 0 dB, the default limit of the ops server. The device worker allows only -12 to 0 dB.
- The owner's protection policy can raise the 800 Hz floor. The code never lowers it.
- An accepted change stops playback, and takes effect at the next Play. `room_revert_correction` undoes it.

See [speaker-protection limits](ops-mcp.md#speaker-protection-limits).

## Safe rollback checklist

The [rollback contract](docker-rollback.md) is not yet verified on a release. Treat this as a checklist, not as a tested
script.

- [ ] Write down the failing state, and run `garage-audio support-bundle --logs`.
- [ ] Turn the amplifier down or disconnect the speakers.
- [ ] Back up: `sudo "$(command -v garage-audio)" backup --state <state-dir> --output /root`
      ([what it leaves out](operations/backup-restore.md#what-is-not-in-a-backup)).
- [ ] Copy both policies with their owner and mode. Never delete or regenerate them to "start clean":

  ```sh
  sudo install -d -o root -g root -m 0700 /root/garage-audio-rollback
  sudo cp -a /etc/garage-audio/audio-boot.json /etc/garage-audio/docker-device.json /root/garage-audio-rollback/
  ```

- [ ] Stop the owner, and nothing else: `sudo systemctl stop garage-audio-network.service`
- [ ] Check that no container of the stack still runs: `docker ps --filter label=garage.audio.generation`
- [ ] Put back the previous release, unit files and `audio-boot.json` **together**. That file pins the image ids and the
      SHA-256 of the Compose files, so a mixed set is refused. Keep `docker-device.json` unless the DAC or its wiring changed.
- [ ] From a checkout, check the installed files:

  ```sh
  sudo scripts/check-host-config --installed --boot-config /etc/garage-audio/audio-boot.json \
    --device-policy /etc/garage-audio/docker-device.json
  ```

- [ ] `sudo systemctl daemon-reload`, then `sudo systemctl start garage-audio-network.service`, once.
- [ ] Confirm the state `ready`, press Play at low volume, and listen. `ready` is not proof of sound.

**Never run `docker system prune`,** with or without `-a` or `--volumes`. While the stack is stopped, it can delete the
locally built images that `audio-boot.json` pins, along with the stopped containers and networks you need as evidence. The
pinned images may exist nowhere else.

## Where this helps

- **Home workshop:** tell a wiring fault from a software fault before you buy a new DAC.
- **Garage gym or party space:** find the clipping stage before it costs a tweeter.
- **AI agent builders:** teach an agent to read a refusal and send a safe request, with no hardware.
- **Helping someone else:** ask for evidence in a fixed form that has no addresses or serials in it.
- **Teaching and CI:** change one value in a bundle and see whether the diagnosis follows.

## Try it, then make it better

Clone the repository and run the triage script: no hardware, account or installation is needed. Then:

- **Hit a failure that is not here?** [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the symptom,
  what fixed it, and a reviewed `garage-audio support-bundle`.
- **Fixed one?** [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls) with a synthetic bundle and its
  rule in `triage_bundles.py`.
- **Running it on another DAC, amplifier or room?** Tell us in an
  [issue](https://github.com/blankenshipz/garage-audio/issues), also if everything worked. Reports from real hardware are
  what this project needs most.

Star the repository if it saved you an evening, so that the next person with a humming garage finds it.
