# Recipe: stereo with two subwoofers (2.2)

Two main speakers and two powered subwoofers, each on its own output. Two subs in different places can make
the bass more even between seats. [All recipes](README.md)

> **Not tested on real hardware by the maintainers.** Four-output playback has been
> tested with fakes only. The configuration below is compiled and checked by a test.

## Parts

| Part | What you need |
|---|---|
| DAC | One USB DAC with at least four separate outputs. See [hardware compatibility](../hardware-compatibility.md) |
| Amplifier | A stereo amplifier for the mains, with a volume control that you can reach |
| Speakers | Two main speakers |
| Subwoofers | Two **powered** subs with line or LFE inputs, preferably the same model |
| Cables | Four line cables that match the connectors of the DAC, amplifier and subs |

## Before you wire anything

* Switch off and unplug the amplifier and both subs.
* Set the controls of **both** subs: **gain at minimum, low-pass fully open or bypassed, phase 0, auto-standby
  off**. The software does the crossover.
* Use line or LFE inputs, never speaker-level inputs, for the DAC outputs.
* Write down the outputs. The policy lists **left, right, sub 1, sub 2**, in that order, and the layout `2.2`.
  Bi-amp uses four outputs too, in another order. Do not mix them up.

## Wiring

```mermaid
flowchart LR
  D1["DAC output 1"] --> A1["Amplifier, left input"] --> L["Left main"]
  D2["DAC output 2"] --> A2["Amplifier, right input"] --> R["Right main"]
  D3["DAC output 3"] --> S1["Powered sub 1, line or LFE input"]
  D4["DAC output 4"] --> S2["Powered sub 2, line or LFE input"]
```

In the [device policy](../hardware-profiles.md#3-write-the-policy) this is `--outputs 1,2,3,4 --layout 2.2`.

## Example configuration

```json audio-config
{
  "schema": 2,
  "layout": "2.2",
  "outputs": {"main_left": 1, "main_right": 2, "sub_1": 3, "sub_2": 4},
  "headroom_db": -6,
  "crossover_hz": 80,
  "sub_feed": "mono"
}
```

The mains play above 80 Hz and the subs below it, with LR4 slopes (24 dB per octave). With `mono`, both subs
get the same signal: left plus right, each lowered by 6.02 dB. With `stereo`, sub 1 gets the left channel and
sub 2 the right. Start with `mono`; it works wherever the subs stand. A 20 Hz high-pass protects both subs from
very low notes by default.

There are two usual ways to apply it. Both take effect directly and need no approval step:

* **Dashboard:** fill in the form on [Tune](../dashboard.md#speaker-layout-and-crossover) and press **Apply now**.
* **Agent:** ask for `audio_layout_apply`, with `crossover_hz` and `sub_feed` if you want other values. The agent takes the layout and the outputs from your device policy.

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
4. Switch on one sub, gain at minimum, and listen. Then the other one. If a sub hums loudly, switch it off and
   fix the cable or grounding first.
5. [Identify each output](#identify-each-output) at a low volume.
6. Press Play, raise the mains slowly, then both subs.

When you switch off, the subs and the amplifier go first.

## Identify each output

Ask your agent to run `speaker_identify` for `main_left`, `main_right`, `sub_1` and `sub_2`, one at a time.
Stop the music first. The mains play three short 440 Hz tones and the subs three at 60 Hz. After each call,
name the speaker you heard; the software cannot hear it.

It is hard to tell by ear which sub plays. Stand next to one, or put a hand near its cone. If you cannot hear
it, raise the sub's gain a little, not the tone. If the wrong speaker plays, switch everything off and correct
the line cables.

Without an agent, play music with deep bass at a low volume and switch on one sub at a time. With the `mono`
feed this does not show which sub is which, so follow the cables too.

`speaker_identify` is refused if the owner's tuning policy says `measurement: false`, as the shipped example file
does. Without a policy file it is allowed. See [the tuning policy](../operations/install.md#10b-tuning-policy).

## Starting crossover and gains

| Setting | Start with | Why |
|---|---|---|
| Crossover | 80 Hz | Suits many mains. The range is 40 to 160 Hz. Above about 80 Hz you may hear where the subs are |
| Sub feed | `mono` | Bass is mostly mono, and both subs share the work |
| Headroom | -6 dB | The highest value allowed |
| Sub gains, on the subs | Both at minimum, then up in equal steps | Two subs together are louder than one |
| Sub trims | 0 dB | `audio_sub_trim_set` moves both; `audio_speaker_align_set` can lower one |
| Delays and polarity | 0, not inverted | Change them only after measuring at your seats |

Set the level of each sub alone first, with the other one switched off. Then play both and lower them together.

## Checks

* `dsp_status` shows layout `2.2`, your four outputs, the crossover and the sub feed.
* Each sub plays when the other one is off.
* Both subs together are louder than one alone at your seat. If they are quieter, compare both phase settings on
  **one** sub.
* Optional: [measure and correct](../guides/measure-improve-verify.md). The cuts for `sub` go to both subs.

## Common mistakes

| Mistake | What you notice | Fix |
|---|---|---|
| Policy written with layout `bi-amp` | Play is refused until a bi-amp configuration is applied | Stop, and write the policy with layout `2.2` |
| A sub's own low-pass is still active | A hole in the bass near the crossover | Open or bypass it on both subs |
| The two subs have different settings | Uneven bass; one sub works harder | Set the same gain, low-pass and phase, then adjust one at a time |
| The subs cancel each other | Less bass with both on | Change the phase of one sub, or move it |
| `stereo` feed with both subs on one side | Bass from one channel is in the wrong place | Use `mono` |

## Going back

* `dsp_revert` undoes the last sound change. A saved snapshot goes back further. See
  [snapshots](../agent-tools.md#speaker-alignment-and-snapshots).
* To return to [2.1](sub-2.1.md) or [stereo](stereo-2.0.md), follow
  [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout) with fewer outputs.
* **Never switch from 2.2 to bi-amp, or back, with the speakers connected as they were.** The same outputs then
  carry other signals, and bass can reach a tweeter. Rewire with the amplifiers off, as described there.
