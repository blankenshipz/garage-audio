# Recipe: stereo with a subwoofer (2.1)

Two main speakers and one powered subwoofer. The sub plays the low bass and the mains are relieved of it.
[All recipes](README.md)

> **Not tested on real hardware by the maintainers.** The configuration below is compiled and checked by a
> test. The sub's level and phase are for you to verify.

## Parts

| Part | What you need |
|---|---|
| DAC | One USB DAC with at least three separate outputs. See [hardware compatibility](../hardware-compatibility.md) |
| Amplifier | A stereo amplifier for the mains, with a volume control that you can reach |
| Speakers | Two main speakers |
| Subwoofer | One **powered** sub with a line or LFE input |
| Cables | Three line cables that match the connectors of the DAC, amplifier and sub |

## Before you wire anything

* Switch off and unplug the amplifier and the sub.
* Set the sub's own controls: **gain at minimum, low-pass fully open or bypassed, phase 0, auto-standby off**.
  The software does the crossover. A second low-pass in the sub would thin out the bass.
* Use the sub's line or LFE input, never its speaker-level input, for a DAC output.
* Write down the outputs. The policy lists **left, right, sub**, in that order.

## Wiring

```mermaid
flowchart LR
  D1["DAC output 1"] --> A1["Amplifier, left input"] --> L["Left main"]
  D2["DAC output 2"] --> A2["Amplifier, right input"] --> R["Right main"]
  D3["DAC output 3"] --> S["Powered sub, line or LFE input"]
```

In the [device policy](../hardware-profiles.md#set-up-your-dac) this is `--outputs 1,2,3`.

## Example configuration

```json audio-config
{
  "schema": 2,
  "layout": "2.1",
  "outputs": {"main_left": 1, "main_right": 2, "sub_1": 3},
  "headroom_db": -6,
  "crossover_hz": 80
}
```

The mains play above 80 Hz and the sub below it, with LR4 slopes (24 dB per octave). The sub gets left plus
right, each lowered by 6.02 dB, so bass in both channels does not come out louder than intended. A 20 Hz
high-pass protects the sub from very low notes by default.

There are two usual ways to apply it. Both take effect directly and need no approval step:

* **Dashboard:** fill in the form on [Tune](../dashboard.md#speaker-layout-and-crossover) and press **Apply now**.
* **Agent:** ask for `audio_layout_apply`, with `crossover_hz` if you do not want 80. The agent takes the layout and the outputs from your device policy.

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
3. Switch the main amplifier on, with its volume at minimum. Listen for hum.
4. Switch the sub on with its gain at minimum. A loud hum usually means a cable or grounding problem: switch
   the sub off and fix that first.
5. [Identify each output](#identify-each-output) at a low volume.
6. Press Play, raise the mains slowly, then the sub.

When you switch off, the sub and the amplifier go first.

## Identify each output

Ask your agent to run `speaker_identify` for `main_left`, `main_right` and `sub_1`, one at a time. Stop the
music first. The mains play three short 440 Hz tones and the sub three at 60 Hz. After each call, name the
speaker you heard; the software cannot hear it.

The sub is hard to hear with its gain at minimum. Raise its gain a little, not the tone, and put a hand near
the cone if you are unsure. If the wrong speaker plays, switch everything off and correct the line cables.

Without an agent, play a left/right test track at a low volume. Then switch the sub off and on: only the deep
bass should change.

`speaker_identify` is refused if the owner's tuning policy says `measurement: false`, as the shipped example file
does. Without a policy file it is allowed. See [the tuning policy](../operations/install.md#10b-tuning-policy).

## Starting crossover and gains

| Setting | Start with | Why |
|---|---|---|
| Crossover | 80 Hz | Suits many mains. Small speakers may need 100 to 120 Hz. The range is 40 to 160 Hz |
| Headroom | -6 dB | The highest value allowed |
| Sub gain, on the sub | Minimum, then up until the bass just joins the mains | The software trim only lowers the level |
| Sub trim | 0 dB | Use `audio_sub_trim_set` for fine steps down to -12 dB |
| Delays and polarity | 0, not inverted | Change them only after measuring at your seat |

## Checks

* `dsp_status` shows layout `2.1`, your three outputs and the crossover.
* With the sub off, the mains sound lighter than in stereo. That is right: they no longer play the low bass.
* Bass notes going up in pitch should not jump in level near the crossover.
* If bass near 80 Hz is thin, try the other phase setting on the sub. Keep the louder one at your seat.
* Optional: [measure and correct](../guides/measure-improve-verify.md), once the level and phase are right.

## Common mistakes

| Mistake | What you notice | Fix |
|---|---|---|
| The sub's own low-pass is still active | A hole in the bass near the crossover | Open or bypass it |
| Sub gain too high | Boomy, one-note bass | Lower the gain on the sub |
| Auto-standby left on | The sub drops out in quiet passages | Switch auto-standby off |
| Sub phase does not suit its position | Thin bass near the crossover | Compare both phase settings |
| Only two outputs in the policy | The 2.1 configuration is refused | [Change the policy](../hardware-profiles.md#changing-the-speaker-layout) |

## Going back

* `dsp_revert` undoes the last sound change. A saved snapshot goes back further. See
  [snapshots](../agent-tools.md#speaker-alignment-and-snapshots).
* To return to [stereo](stereo-2.0.md), follow
  [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout) with two outputs. The mains
  then play the full range again, so start at a low volume.
* Switching the sub off does not bring the low bass back to the mains. The crossover stays until the layout
  changes.
