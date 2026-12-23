# Recipe: stereo (2.0)

Two full-range speakers, one DAC output each. This is the simplest layout and the best place to start.
[All recipes](README.md)

> **Tested so far:** stereo playback works on the reference installation. Your DAC, amplifier and speakers
> are a different combination.

## Parts

| Part | What you need |
|---|---|
| DAC | One USB DAC with at least two outputs. See [hardware compatibility](../hardware-compatibility.md) |
| Amplifier | A stereo amplifier with a volume control that you can reach, or two powered speakers |
| Speakers | Two passive speakers that suit the amplifier, or the powered pair |
| Cables | Two line cables from the DAC to the amplifier, and speaker cable |

## Before you wire anything

* Switch the amplifier off and unplug it before you touch speaker terminals.
* Check that the speakers' impedance is one the amplifier allows.
* Use the amplifier's line inputs, not a phono input.
* Write down which DAC output goes to which side. The policy lists **left first, then right**.

## Wiring

```mermaid
flowchart LR
  D1["DAC output 1"] --> A1["Amplifier, left input"] --> L["Left speaker"]
  D2["DAC output 2"] --> A2["Amplifier, right input"] --> R["Right speaker"]
```

Connect plus to plus and minus to minus on both speakers.

In the [device policy](../hardware-profiles.md#set-up-your-dac) this is `--outputs 1,2`.

## Example configuration

```json audio-config
{
  "schema": 2,
  "layout": "2.0",
  "outputs": {"main_left": 1, "main_right": 2},
  "headroom_db": -6
}
```

Both speakers get the full range, so there is no crossover. A stereo policy already starts with an equivalent
configuration. You may see it in the older form, with `left` and `right` instead of `outputs`; both are valid.
All recipes use the form with `outputs`, because 2.2 and bi-amp exist only in that form.

There are two usual ways to apply it. Both take effect directly and need no approval step:

* **Dashboard:** fill in the form on [Tune](../dashboard.md#speaker-layout-and-crossover) and press **Apply now**.
* **Agent:** ask for `audio_layout_apply`. The agent takes the layout and the outputs from your device policy.

Each change stops playback; press Play again. If the owner's tuning policy says `hardware_apply: false`,
changes are refused. That is the owner's decision, not a fault.

These limits stay on in every configuration. They are there to protect your speakers, so work within them:

* The protection limiter is the last stage on every output. It clips peaks; it does not make a high volume safe.
* EQ and shelves only cut, and trims only lower the level. No setting adds gain. Headroom is at least 6 dB.
* Values outside the speaker-safety bounds are refused, not rounded. That includes the tweeter high-pass
  of a bi-amp system, which is mandatory and never below the root-owned floor.
* Measurement signals are at most -12 dBFS and identification tones at most -20 dBFS. The owner's policy can
  only lower these.
* Playback stops after 4 hours. Press Play to start again.
* The base service unit has `Restart=no`. After a safety stop, find the cause before you start it again.

## Safe first power-on

1. Turn every amplifier off, or its volume to minimum. **Starting the service can make sound**: a Spotify
   session from earlier can [resume by itself](../operations/install.md#9-first-start).
2. Switch on the DAC and the host, and start the service.
3. Switch the amplifier on last, with its volume at minimum. Listen for hum or loud noise. If there is any,
   switch it off and check the cables.
4. [Identify each output](#identify-each-output) at a low volume.
5. Press Play in Spotify and raise the amplifier slowly.

When you switch off, the amplifier goes first.

## Identify each output

Ask your agent to run `speaker_identify` for `main_left`, then for `main_right`. Each call plays three short
440 Hz tones on one speaker. Stop the music first. After each call, name the speaker you heard; the software
cannot hear it.

Without an agent, play a left/right test track at a low volume.

If the sides are swapped, switch the amplifier off and swap the two line cables.

`speaker_identify` is refused if the owner's tuning policy says `measurement: false`, as the shipped example file
does. Without a policy file it is allowed. See [the tuning policy](../operations/install.md#10b-tuning-policy).

## Starting crossover and gains

| Setting | Start with | Why |
|---|---|---|
| Crossover | None | Both speakers are full range |
| Headroom | -6 dB | The highest value allowed |
| Speaker trims and delays | 0 | Change them only after measuring |
| Amplifier | Minimum, then slowly up | This is your main volume control |

If one speaker is closer to you, an agent can delay it or lower it with `audio_speaker_align_set`.

## Checks

* `dsp_status` shows layout `2.0` and your two outputs.
* A voice recorded in mono sounds as if it comes from the middle. If it seems to come from nowhere and the bass
  is thin, one speaker probably has plus and minus swapped.
* Pause and Stop silence both speakers.
* Optional: [measure the room](../guides/measure-improve-verify.md) and apply cuts.

## Common mistakes

| Mistake | What you notice | Fix |
|---|---|---|
| Left and right swapped | Identification plays on the wrong side | Swap the line cables, amplifier off |
| Plus and minus swapped on one speaker | Thin bass, vague middle | Correct that speaker's cable, amplifier off |
| Outputs differ from the policy | The change is refused | Use the policy's outputs, or [change the policy](../hardware-profiles.md#changing-the-speaker-layout) |
| Volume raised until it distorts | Harsh sound | Turn the amplifier down. The limiter does not prevent this |

## Going back

* `dsp_revert` undoes the last sound change. A saved snapshot goes back further. See
  [snapshots](../agent-tools.md#speaker-alignment-and-snapshots).
* **Reference / Flat** on the [Sound card](../dashboard.md#sound-listening-presets-and-ab-compare) removes all
  correction EQ.
* To move to another layout, follow
  [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout). Stop the service and
  switch the amplifier off before you move a cable.
