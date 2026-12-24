# Sound troubleshooting: start from what you hear

For the person in front of the speakers. Find your symptom, do the steps in order, and stop at the first one
that does not give the expected result. For containers, the network and error codes, use the operator's page:
[troubleshooting](troubleshooting.md).

> These steps come from the code and its synthetic tests. The maintainers have not tried them on real hardware.
> Only stereo playback on the reference installation has been used.

## Read this first

Every step starts with one of two labels:

* **Read-only**: plays nothing and changes no setting.
* **Makes sound**: plays something, or can. **Turn the amplifier down first**, and tell the people in the room.

A **next step** can change something. Switch the amplifier off before you move a cable.

> **Bi-amp:** if a tweeter plays bass, or you are not sure which driver is on which output, switch the amplifiers
> off now. Do not press Play. Follow [the bi-amp recipe](../recipes/bi-amp.md#identify-each-output).

Names such as `dsp_status` are [agent tools](../agent-tools.md): ask your agent to run them. The dashboard shows
most of the same information on its [Listen page](../dashboard.md#page-layout).

The speaker protection is never the thing to fix. The limiter stays last, EQ and shelves only cut, a bi-amp
tweeter keeps its high-pass, and playback stops after 4 hours. If a limit refuses something, use a lower value.

## Find your symptom

```mermaid
flowchart TD
  Q["What is wrong?"]
  Q --> A["Not installed"]
  Q --> B["Not visible in Spotify"]
  Q --> C["Visible but silent"]
  Q --> D["Plays but sounds wrong"]
  Q --> E["Measurement failed"]
  A --> A1["DAC not detected"]
  C --> C1["All speakers silent"]
  C --> C2["Only the subwoofer silent"]
  D --> D1["Swapped channels"]
  D --> D2["Thin bass near the crossover"]
  D --> D3["Hum"]
  D --> D4["Clipping"]
  E --> E1["Measurement refused"]
  E --> E2["Poor sweeps"]
```

| Symptom | Go to |
|---|---|
| Not installed, or you do not know | [Not installed](#not-installed), [DAC not detected](#dac-not-detected) |
| The speakers are missing from the Spotify app | [Not visible in Spotify](#not-visible-in-spotify) |
| You can choose the speakers, but hear nothing | [All speakers silent](#all-speakers-silent), [Only the subwoofer silent](#only-the-subwoofer-silent) |
| Music plays, but something is off | [Swapped channels](#swapped-channels), [Thin bass near the crossover](#thin-bass-near-the-crossover), [Hum](#hum), [Clipping](#clipping) |
| A measurement does not start, or its result is useless | [Measurement refused](#measurement-refused), [Poor sweeps](#poor-sweeps) |

## Not installed

1. **Read-only.** On the audio host, run `garage-audio status`.
   * **Expected:** `mode: ready`, or `configured` if it could not read everything without root.
   * **Likely cause if not:** the setup is not finished. "Command not found" only means that the
     [command](cli.md#getting-the-command) is not installed.
   * **Next step:** look up the mode in [setup modes](cli.md#setup-modes). For `dac_missing`, go to
     [DAC not detected](#dac-not-detected).
2. **Read-only.** Run `garage-audio doctor`. On a new host, use `garage-audio doctor --phase preinstall`.
   * **Expected:** no line with `[FAIL]`. `[SKIP]` means "not checked", not "fine".
   * **Likely cause if not:** the failed line names it.
   * **Next step:** follow its `fix:` text. For a new host, start with the [quickstart](quickstart.md) and
     [planning your own system](building-your-own-system.md).
3. **Makes sound.** Only when both checks are good: do the [first start](../operations/install.md#9-first-start).
   An earlier Spotify session can resume by itself, so keep the amplifier off or at minimum.
   * **Expected:** the dashboard answers, for example at `http://192.0.2.10:8098`.
   * **Likely cause if not:** a value in the boot configuration, or the network.
   * **Next step:** do not start it again and again. Find the cause in [troubleshooting](troubleshooting.md).

### DAC not detected

1. **Read-only.** Check that the DAC has power, is switched on and is connected directly to the audio host. Then
   run `cat /proc/asound/cards`.
   * **Expected:** your DAC is in the list.
   * **Likely cause if not:** power, a USB cable that only charges, a hub, or a DAC that needs a vendor driver.
   * **Next step:** turn the amplifier down, then try another data cable and another port. If your setup
     is tied to a USB port, go back to [that port](../hardware-profiles.md#serial-number-or-usb-port) afterwards.
2. **Read-only.** From the repository root, run `python3 scripts/bootstrap-container-audio.py --inspect`.
   * **Expected:** an entry with your DAC, its channels, formats and rates.
   * **Likely cause if not:** `[]` means that Linux sees no USB sound card. An entry with fewer channels than you
     need means that the DAC is in another mode.
   * **Next step:** compare the values with [hardware compatibility](../hardware-compatibility.md) and
     [set up your DAC](../hardware-profiles.md#set-up-your-dac). Remove the serial number before you post the
     output anywhere.
3. **Read-only.** If the DAC worked before, ask for `recovery_status`.
   * **Expected:** `ready`.
   * **Likely cause if not:** `waiting_for_device` means that the configured DAC is off or unplugged.
   * **Next step:** turn the amplifier down, then switch the DAC on. The system resumes by itself within
     5 minutes, and an earlier Spotify session can then play. For any other state, see
     [troubleshooting](troubleshooting.md).

## Not visible in Spotify

1. **Read-only.** Look at the phone. It must be on the same home Wi-Fi as the audio host.
   * **Expected:** the speakers are in Spotify's device list, as "Garage Speakers" unless you renamed them.
   * **Likely cause if not:** a guest network, mobile data, a VPN, or on an iPhone the Local Network permission of
     the Spotify app.
   * **Next step:** correct that, then close and reopen Spotify.
2. **Read-only.** Open the dashboard and read the state on Listen.
   * **Expected:** the page opens, and the state is neither "Audio network not ready" nor "Discovery-only standby".
   * **Likely cause if not:** the audio service is not running or still starting.
   * **Next step:** go on with step 3.
3. **Read-only.** On the audio host, run `sudo "$(command -v garage-audio)" status`.
   * **Expected:** the last recorded state of the audio service is `ready`.
   * **Likely cause if not:** `backoff`, `waiting_for_dhcp` and `waiting_for_device` mean that it retries by
     itself. `terminal` and `exhausted` mean that it stopped for a reason.
   * **Next step:** wait while it retries, and check the router or the DAC. After `terminal` or `exhausted`, find
     the cause in [troubleshooting](troubleshooting.md) before anyone starts it again. The base service unit has
     `Restart=no` on purpose. Starting the service can make sound.
4. **Read-only.** On another Linux computer in the same network, run `avahi-browse -rt _spotify-connect._tcp`.
   * **Expected:** the speakers are listed.
   * **Likely cause if not:** if the state is `ready`, the router or access point probably blocks discovery between
     devices ("client isolation").
   * **Next step:** switch that off for your home network, or use the same access point for both.

## Visible but silent

If only the subwoofer is silent, go to [Only the subwoofer silent](#only-the-subwoofer-silent).

### All speakers silent

1. **Read-only.** Check the amplifier: power, selected input, mute, speaker switch and cables.
   * **Expected:** it is on, with the right input and the volume a little above minimum.
   * **Likely cause if not:** this is the most common reason for silence.
   * **Next step:** correct it with the volume at minimum, then raise it slowly.
2. **Read-only.** Read the state and **What to do** on the dashboard's Listen page, or ask for `playback_status`.
   * **Expected:** "Playing", or "Ready · waiting for Play".
   * **Likely cause if not:** the page names it. `playback_cap_reached` is the 4-hour limit, and `pause_expired` a
     long pause: nothing is broken. `speaker_layout_unconfigured` means that a bi-amp system has no configuration.
     `owned_child_exited` after every Play is a known fault of older versions. The fix is an update: see "Sound stops
     as soon as playback starts" in [troubleshooting](troubleshooting.md).
   * **Next step:** follow **What to do**. For a new bi-amp system, use [its recipe](../recipes/bi-amp.md). Other
     codes are explained in [troubleshooting](troubleshooting.md).
3. **Makes sound.** With the amplifier low, press Pause and then Play in Spotify. Watch the output peak level on
   Listen.
   * **Expected:** you hear music, and the peak level moves.
   * **Likely cause if not:** if the level moves, the software sends a signal, and the fault is after it: DAC
     output, cable, amplifier or speaker. If it is very low, the Spotify volume is down. If there is no level, there
     is no reading, which does not prove silence.
   * **Next step:** if the level moves, compare the sockets with the outputs on Listen. If it does not, repeat
     step 2 and read the reason.
4. **Makes sound.** Stop the music. Ask for `speaker_identify` for one speaker, for example `main_left`, then for
   the next.
   * **Expected:** three short tones from that speaker.
   * **Likely cause if not:** a cable in the wrong socket, or outputs in the device policy that do not match your
     wiring. The tool is refused if the owner's policy says `measurement: false`.
   * **Next step:** amplifier off, then correct the cable. To use other outputs, follow
     [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout).

### Only the subwoofer silent

1. **Read-only.** Look at the sub: power light, standby, gain and input.
   * **Expected:** it is awake, its gain is above minimum, and the cable is in the line or LFE input.
   * **Likely cause if not:** auto-standby, or a gain that is still at minimum from the setup.
   * **Next step:** switch auto-standby off and raise the gain a little.
2. **Read-only.** Ask for `dsp_status`.
   * **Expected:** layout `2.1` or `2.2`, with the outputs your subs are connected to, and a sub trim near 0 dB.
   * **Likely cause if not:** with layout `2.0` no output feeds a sub. A trim of -12 dB makes it quiet.
   * **Next step:** for a missing sub, follow [the 2.1 recipe](../recipes/sub-2.1.md) or
     [the 2.2 recipe](../recipes/dual-sub-2.2.md). For the trim, use `audio_sub_trim_set`, at most 0 dB.
3. **Makes sound.** Stop the music. Ask for `speaker_identify` for `sub_1`, and for `sub_2` if you have two.
   * **Expected:** three low tones at 60 Hz. Put a hand near the cone if you are unsure.
   * **Likely cause if not:** the cable or the DAC output. If you hear the tones but no bass in music, the track has
     little bass, or the sub is set too low.
   * **Next step:** sub off, then check the cable at both ends. Raise the gain on the sub, not the level of the tone.

## Plays but sounds wrong

If it started after a change, `dsp_revert` undoes the last sound change. It stops playback; press Play again.

### Swapped channels

1. **Read-only.** Ask for `dsp_status` and compare the outputs with the sockets on the DAC.
   * **Expected:** each speaker is on the output that is listed for it.
   * **Likely cause if not:** two swapped cables, or sockets counted from 0. The outputs are numbered from 1.
   * **Next step:** amplifier off, then correct the cables.
2. **Makes sound.** Stop the music. Ask for `speaker_identify` for `main_left`, then for `main_right`. On a bi-amp
   system, use the four roles in [its recipe](../recipes/bi-amp.md#identify-each-output).
   * **Expected:** the named speaker plays, seen from your seat.
   * **Likely cause if not:** the line cables or the speaker cables are swapped.
   * **Next step:** amplifier off, swap the two line cables, and repeat. If the tones are right but music is
     mirrored, the recording or another device is the cause.

### Thin bass near the crossover

Bass notes around the crossover, usually 80 Hz, are weak, while lower and higher notes are fine.

1. **Read-only.** Look at the controls on the sub.
   * **Expected:** its own low-pass is bypassed or fully open.
   * **Likely cause if not:** two low-pass filters in a row leave a hole at the crossover.
   * **Next step:** open or bypass it. The software already does the crossover.
2. **Read-only.** Ask for `dsp_status`.
   * **Expected:** the crossover you intended, and no deep EQ cut near it.
   * **Likely cause if not:** a gap between a split mains high-pass and sub low-pass, or a correction or preset that
     cuts bass. **Late Night** does that on purpose.
   * **Next step:** set one shared corner with `audio_crossover_set`, or choose **Reference / Flat**. Save a
     [snapshot](../agent-tools.md#speaker-alignment-and-snapshots) first to keep your correction.
3. **Makes sound.** Play a track with steady bass at a low volume. Compare both phase settings on the sub from your
   seat.
   * **Expected:** one setting is clearly fuller. Keep that one.
   * **Likely cause if not:** if neither is, one main speaker may have plus and minus swapped, or your seat is in a
     spot where the room cancels that note.
   * **Next step:** check plus and minus with the amplifier off. Then move the sub or the seat. EQ cannot fill the
     hole: it only cuts. A [measurement](measure-improve-verify.md) shows where it is.

On a bi-amp system without a sub, a hole at the crossover is in the midrange. Check plus and minus on every driver
([common mistakes](../recipes/bi-amp.md#common-mistakes)).

### Hum

> **Never remove the protective earth of a mains plug to cure hum.** It can kill.

1. **Read-only.** With no music playing and the amplifier on, listen at each speaker.
   * **Expected:** silence, or a faint hiss close to the speaker.
   * **Likely cause if not:** hum without music is electrical, not a DSP setting. Often two devices are earthed
     through different sockets, or a line cable is damaged or runs along a mains cable.
   * **Next step:** amplifier off, unplug its line inputs, then switch it on at minimum volume. On a bi-amp system,
     disconnect the tweeters first. If the hum is gone, it comes in through the cables or the DAC: use one power
     strip for all devices, shorter or balanced cables, or a line isolation transformer. If it stays, the amplifier
     or the sub causes it.
2. **Makes sound.** Only if step 1 was silent: play a quiet track at a low volume, and listen at each speaker.
   * **Expected:** no hum or buzz under the music.
   * **Likely cause if not:** the recording, or noise from the power supply or USB connection of the DAC. Try
     another track first.
   * **Next step:** try another USB port or a powered hub, then another input on the amplifier. Turn
     the amplifier down before you unplug the DAC.

### Clipping

Harsh, crackling or squashed sound, mostly in loud passages.

1. **Read-only.** On Listen, read the reason for the last stop and the headroom.
   * **Expected:** no `output_clipped`, and a headroom of -6 dB or lower.
   * **Likely cause if not:** `output_clipped` means that the digital output clipped, and playback stopped for that
     reason.
   * **Next step:** lower the Spotify volume, or set a lower headroom such as -9 dB on
     [Tune](../dashboard.md#speaker-layout-and-crossover). Do not look for a higher limit.
2. **Makes sound.** Play the same passage with the amplifier clearly lower.
   * **Expected:** the sound is clean.
   * **Likely cause if not:** if it is clean now, the amplifier or the speakers were overloaded: the limiter cannot
     prevent that. If it is still harsh, the input of the amplifier is overloaded, a driver is damaged, or the
     recording is made that way.
   * **Next step:** stay at the lower volume. If it is still harsh, lower the Spotify volume, try another track, and
     listen to each speaker alone. Stop using a driver that scrapes.

## Measurement failed

You need a [measurement setup](../ops-mcp-measurement.md#normal-journey). The `measure_*` tools belong to the
[ops MCP server](../ops-mcp-measurement.md#tools). Measurement signals never go above -12 dBFS, and the owner can
only lower that.

### Measurement refused

1. **Read-only.** Read the error code of the refused call.
   * **Expected:** a code that says why.
   * **Likely cause:** `stack_busy`: music is playing or paused. `measurement_disabled`: the owner's
     policy switches measurements off, or cannot be read. `calibration_required`: the file for this microphone
     orientation is missing. `safety_limit`: the level is too high. `measurement_preempted_by_play`: someone pressed
     Play, which always wins.
   * **Next step:** for `stack_busy`, press **Stop**; Pause is not enough. For `safety_limit`, use a lower level.
     Only the owner can change the policy. Other codes are in [troubleshooting](troubleshooting.md).
2. **Read-only.** Ask for `measure_status`.
   * **Expected:** the microphone is ready, its calibration is listed, and no measurement is running.
   * **Likely cause if not:** the microphone is unplugged, or only the calibration file for the other orientation is
     installed.
   * **Next step:** plug it in, then follow [the microphone steps](../ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic).

### Poor sweeps

The result says `redo` or `warn`, or two sweeps at the same place differ by more than about 1 dB.

1. **Read-only.** Read the quality reasons of the sweep with `measure_get`.
   * **Expected:** the verdict `ok`.
   * **Likely cause if not:** `low_snr`: too much noise or too little level. `clipping`: the microphone input is
     overloaded. `no_signal` or `no_clear_impulse`: the microphone is disconnected, or the speaker did not
     play. `high_distortion`: a speaker, amplifier or microphone is overloaded.
   * **Next step:** for `clipping` and `high_distortion`, lower the level or the microphone gain. For the others, go
     on with step 2.
2. **Read-only.** Put the microphone on a stand and ask for quiet. Then ask for `measure_noise_check`. It records
   for about 3 seconds and plays nothing.
   * **Expected:** the verdict `ok`.
   * **Likely cause if not:** fans, traffic, a compressor, [hum](#hum), or a hand-held microphone.
   * **Next step:** remove the noise. Do not turn the level up to drown it.
3. **Makes sound.** Ask for `measure_level_check`, then for `measure_sweep` twice at the same place.
   * **Expected:** the verdict `ok`, and two curves within about 1 dB.
   * **Likely cause if not:** the microphone moved, something in the room rattles, or the level check is older than
     30 minutes.
   * **Next step:** fix the cause and repeat. Do not make a correction from poor sweeps. When they agree, go on with
     [measure, improve, verify](measure-improve-verify.md).

## Still stuck

`garage-audio support-bundle` collects redacted diagnostics in one file and sends it nowhere. Read the file before
you attach it to an issue, and remove serial numbers and addresses that are still in it. Say which symptom you have,
which step failed, and what you saw instead.
