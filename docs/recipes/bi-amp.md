# Recipe: bi-amp

Two two-way speakers in which every driver has its own amplifier channel. The software replaces the passive
crossover. [All recipes](README.md)

> **Not tested on real hardware by the maintainers.** Four-output playback has been
> tested with fakes only. **A mistake here can destroy a tweeter in a moment.** If you are not sure how your
> speakers are wired inside, use the [stereo recipe](stereo-2.0.md).

## Parts

| Part | What you need |
|---|---|
| DAC | One USB DAC with at least four separate outputs. See [hardware compatibility](../hardware-compatibility.md) |
| Amplifiers | Four channels: two for the tweeters, two for the woofers. Preferably the same model, quiet at switch-on |
| Speakers | Two two-way speakers with separate terminals for tweeter and woofer |
| Tweeter data | The **lowest crossover frequency the maker allows**, with its slope, and the impedance |
| Capacitors | Two non-polarised capacitors, one in series with each tweeter |
| Cables | Four line cables and four speaker cables, **labelled at both ends** |

## Before you wire anything

### Protect the tweeters first

A tweeter has a tiny voice coil. Bass, a loud thump or direct current can burn it out at once, also at a volume
that is harmless for a woofer. Use every layer below.

1. **The mandatory high-pass.** A bi-amp configuration must name `crossover.tweeter_highpass_hz`. There is no
   default, and Play is refused until such a configuration is applied. The software keeps the high-pass on
   both tweeter outputs, and the limiter on all four, in every graph.
2. **The root-owned floor.** The built-in floor is 800 Hz, which is **too low for many tweeters**. Set
   `protection.tweeter_highpass_hz` in the tuning policy to the lowest frequency the maker allows, before you
   apply anything: [set the tweeter floor](../hardware-profiles.md#set-the-tweeter-floor). Lower values are then
   refused, whoever asks. No agent or tool can change that file.
   The shipped example file also has `hardware_apply` and `measurement` set to `false`: set both to `true` if an
   agent may apply the layout and play the identification tones.
3. **A series capacitor.** The software protects only what it plays itself. It cannot stop a fault in an
   amplifier or a wrongly plugged cable. A capacitor between the amplifier and the tweeter blocks direct current
   and weakens bass. It is a **second line of defence and does not replace the high-pass**: it lowers the level by
   only 6 dB per octave. Aim about two octaves below the crossover. With *f* in Hz and *R* in ohms,
   `C = 1 / (2 x pi x f x R)`: 600 Hz and 8 ohms give about 33 microfarads, and 4 ohms need twice as much. Use a
   type that is rated for the amplifier's voltage. If in doubt, ask the maker of the tweeter.
4. **Amplifier turn-on noise.** Many amplifiers and DACs thump when power comes or goes. That noise does not pass
   through the software, so neither the high-pass nor the limiter can stop it. Switch the amplifiers **on last
   and off first**. Test an unknown amplifier with a cheap speaker, not with your tweeters.

### Then the rest

* Switch off and unplug all amplifiers.
* **Remove the metal links** between the tweeter and woofer terminals. If they stay, two amplifier outputs are
  connected together, which can destroy both, and the tweeter gets the woofer signal.
* Find out what is behind the terminals. In many speakers the passive crossover stays in the circuit even without
  the links. It then adds to the software crossover, and the values below do not fit.
* Do not join the minus terminals of different amplifier channels unless the amplifier's manual allows it.
* Write down the outputs. The policy lists **tweeter left, tweeter right, woofer left, woofer right**, in that
  order, and the layout `bi-amp`.

## Wiring

```mermaid
flowchart LR
  D1["DAC output 1"] --> A1["Amplifier channel 1"] --> C1["Series capacitor"] --> HL["Left TWEETER"]
  D2["DAC output 2"] --> A2["Amplifier channel 2"] --> C2["Series capacitor"] --> HR["Right TWEETER"]
  D3["DAC output 3"] --> A3["Amplifier channel 3"] --> LL["Left woofer"]
  D4["DAC output 4"] --> A4["Amplifier channel 4"] --> LR["Right woofer"]
```

In the [device policy](../hardware-profiles.md#3-write-the-policy) this is `--outputs 1,2,3,4 --layout bi-amp`.
Check every cable against this order before you write the policy.

**Leave the tweeters disconnected for now.** Connect them in
[Identify each output](#identify-each-output).

## Example configuration

**2500 Hz is only an example.** Use a frequency that the maker of your tweeter allows.

```json audio-config
{
  "schema": 2,
  "layout": "bi-amp",
  "outputs": {"high_left": 1, "high_right": 2, "low_left": 3, "low_right": 4},
  "headroom_db": -9,
  "crossover": {"tweeter_highpass_hz": 2500, "woofer_lowpass_hz": 2500, "type": "LR4"},
  "alignment": {
    "high_left": {"trim_db": -3, "delay_ms": 0},
    "high_right": {"trim_db": -3, "delay_ms": 0}
  }
}
```

The tweeters play above 2500 Hz and the woofers below it, with LR4 slopes (24 dB per octave). The tweeters start
3 dB lower, because they are often more sensitive than the woofers.

There are two usual ways to apply it. Both take effect directly and need no approval step:

* **Dashboard:** fill in the form on [Tune](../dashboard.md#speaker-layout-and-crossover) and press **Apply now**.
* **Agent:** ask for `audio_layout_apply` with your `tweeter_highpass_hz`. The agent takes the layout and the outputs from your device policy.

Each change stops playback; press Play again. If the owner's tuning policy says `hardware_apply: false`,
changes are refused. That is the owner's decision, not a fault.

Neither way sets the trims in `alignment`. Afterwards, ask the agent to set them with
`audio_speaker_align_set`. The [bi-amp walkthrough](../guides/agent-workflows.md#set-up-bi-amped-speakers) has
every step.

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
3. Apply the configuration and read it back with `dsp_status`. Continue only if it shows layout `bi-amp`, your
   four outputs and the right tweeter high-pass.
4. With the **tweeters still disconnected**, switch the amplifiers on at minimum volume. Listen for hum and
   thumps on the woofers.
5. [Identify each output](#identify-each-output). **Do not press Play before all four are right.**
6. Press Play at a very low volume, and raise it slowly.

When you switch off, the amplifiers go first, always.

## Identify each output

Use `speaker_identify` for this, not music. Every tone on a bi-amp system, woofers too, is at 800 Hz or above and
never below your tweeter floor. A tweeter on the wrong output therefore gets no bass from this test.

1. Ask your agent to run `speaker_identify` for `low_left`, then for `low_right`. Name the driver you heard each
   time; the software cannot hear it.
2. Connect a cheap full-range speaker in place of the left tweeter, amplifier off. Run `high_left`. Do the same
   on the right with `high_right`. Each tone must come from the test speaker on that side.
3. Switch the amplifiers off. Connect the real tweeters, with their capacitors, to the cables you just tested.
4. Switch the amplifiers on at minimum volume and run all four again.

If the wrong driver plays, **do not press Play**. Switch the amplifiers off, correct the cables and start again.
If a woofer is hard to hear, raise the amplifier slightly, then turn it down again before the next driver. Do not
look for a way to play a lower tone.

`speaker_identify` is refused if the owner's tuning policy says `measurement: false`, as the shipped example file
does. Without a policy file it is allowed. See [the tuning policy](../operations/install.md#10b-tuning-policy).

## Starting crossover and gains

| Setting | Start with | Why |
|---|---|---|
| Tweeter high-pass | At or above the maker's minimum. If unsure, go higher | Protects the tweeter. The range is 800 to 8000 Hz, and never below your floor |
| Woofer low-pass | The same frequency | A gap or an overlap changes the sound at the crossover |
| Type | `LR4` | Steep, and level at the crossover. A `BW2` pair wired in phase has a null there |
| Headroom | -9 dB | A quiet start. The highest value allowed is -6 dB |
| Tweeter trims | -3 dB, both sides equal | Trims only lower the level. Lower the louder driver |
| Delays | 0 | Change them only after measuring |
| Amplifier gains | The same on all four channels | A different gain changes the balance between tweeter and woofer |

`audio_biamp_crossover_set` changes the crossover later. If the maker's minimum assumes a steeper slope than you
use, choose a higher frequency.

## Checks

* `dsp_status` shows layout `bi-amp`, your four outputs, and a tweeter high-pass at or above your floor.
* At a low volume, the tweeters play only high notes and the woofers sound dull on their own.
* Voices sound natural and come from the middle. If they sound hollow, check plus and minus on every driver.
* Nothing thumps in the tweeters when you switch the amplifiers on.
* Optional: [measure and correct](../guides/measure-improve-verify.md). The cuts for one side go to its tweeter
  and its woofer.

## Common mistakes

| Mistake | What can happen | Fix |
|---|---|---|
| Tweeter and woofer cables swapped | **Bass destroys the tweeter** | Identify every driver before Play |
| Policy written with layout `2.2` | **The tweeter outputs carry main-speaker sound, with midrange and upper bass** | Stop the service, amplifiers off, write the policy with layout `bi-amp` |
| Metal links left on the terminals | Damaged amplifiers and tweeters | Remove them before the amplifiers are connected |
| Floor left at 800 Hz | A mistyped low crossover is accepted | [Set the floor](../hardware-profiles.md#set-the-tweeter-floor) for your tweeters |
| Amplifiers switched on first | A thump goes straight to the tweeters | Amplifiers on last, off first |
| One amplifier's volume moved on its own | Tweeters too loud or too quiet | Mark the knobs, and move them together |
| Plus and minus swapped on one driver | A hole in the sound at the crossover | Correct the cable, amplifiers off |

## Going back

* `dsp_revert` undoes the last sound change. A saved snapshot goes back further, but is refused if it would
  change the tweeter high-pass. See [snapshots](../agent-tools.md#speaker-alignment-and-snapshots).
* **Before you return to [stereo](stereo-2.0.md) or any other layout, disconnect the tweeters.** Other layouts have
  no tweeter high-pass, so the outputs that fed the tweeters can then carry bass.
* Then follow [changing the speaker layout](../hardware-profiles.md#changing-the-speaker-layout): stop the service,
  amplifiers off, rewire, write the new policy, start again.
* Refit the metal links and the passive crossover only after the separate amplifier channels are disconnected.
