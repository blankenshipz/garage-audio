# Workshop PA and feedback margin guide

You turn the PA up so that the far end of the garage can hear, and it howls. So you turn it down, and nobody understands a word. This guide shows how to
work out beforehand whether a microphone and a loudspeaker can be loud enough in your garage, how much margin is left, and what to move if there is
not enough. A small script does the sums.

**Gain before feedback** is the gain a PA can reach before it feeds itself. The microphone hears the talker, but it also hears the loudspeaker. If the
sound that comes back around this loop is as loud as it was the first time, it grows on every round, and that is the howl.

> **The one rule: move the microphone before you touch the equalizer.** Half the distance to the mouth brings up to 6 dB. A notch brings nothing that
> this guide would count on.

> **A howl can damage hearing and tweeters within seconds.** Raise the microphone gain slowly from zero, keep a hand on the mute, and keep ears away
> from the loudspeakers.

> **Status:** the presets of the script are **illustrative values** and not measurements. All results are **estimates, calculated** from stated
> values. Nothing on this page was measured or played. A sound check in the real room has the last word.

| You want to | Go to |
|---|---|
| Find the case that looks like yours | [Real evenings in the garage](#real-evenings-in-the-garage) |
| Get a first answer | [Quick start](#quick-start) |
| Understand PAG, NAG and the four distances | [The physics: PAG against NAG](#the-physics-pag-against-nag) |
| Know what every open microphone costs | [Open microphones: NOM](#open-microphones-nom) |
| Aim the back of a microphone | [Polar patterns and nulls](#polar-patterns-and-nulls) |
| Know why moving the speaker did not help | [The room and the critical distance](#the-room-and-the-critical-distance) |
| Repair a layout that howls | [A layout that howls, and two repairs](#a-layout-that-howls-and-two-repairs) |
| Decide about notches | [Why geometry beats notches](#why-geometry-beats-notches) |
| Know what the filters may do | [The cut-only chain and the limiter](#the-cut-only-chain-and-the-limiter) |
| See all presets and enter your own values | [The ten presets](#the-ten-presets), [Your own garage](#your-own-garage) |
| Know what a `PASS` does not tell you | [Advisor & Verifier Limits](#advisor--verifier-limits) |

| File | What it is |
|---|---|
| [`verify_pa_feedback.py`](../../examples/feedback-margin/verify_pa_feedback.py) | The verifier. Standard library only, read-only, no network. It plays nothing and applies nothing |
| [`test_pa_feedback.py`](../../examples/feedback-margin/test_pa_feedback.py) | Its tests |

The gains, margins, filters and verdicts come from [`garage_audio/feedback_margin_advisor.py`](../../garage_audio/feedback_margin_advisor.py). All
formulas, fields and limits are in the [feedback margin advisor reference](../feedback-margin-advisor.md).

## The short version

1. **Get the microphone to the mouth.** It is free, it works in a live room, and it usually brings the most.
2. **Close every microphone that nobody uses.** Each doubling of the open ones costs 3 dB.
3. **Put the loudspeaker into the null of the microphone.** Straight behind is right for a cardioid, and wrong for a supercardioid.
4. **Keep the loudspeaker in front of the microphone line**, close to the listeners and pointing at them.
5. **In a hard garage, distance and angle soon stop helping.** Beyond the critical distance most of the sound comes from the walls.
6. **Notches come last**, at most a few, and only where it really rings. They are never counted here.
7. **A limiter does not stop feedback.** It only keeps the howl from getting louder.

## Real evenings in the garage

| You have | Typical trouble | Look at | Presets |
|---|---|---|---|
| Garage PA for a talk | A lectern microphone half a metre away, bare concrete | Ds first, then the room | `concrete-garage-podium` |
| Workshop announcements | One microphone far from the mouth, a PA turned up over the tools | Ds | `workbench-close-announcement`, `over-notched-workshop-pa` |
| Talkback | An open microphone near the mains | The null, and a push-to-talk switch | `talkback-cardioid-behind-mains` |
| Band rehearsal | Four open microphones, speakers at the side, a wedge on the floor | NOM and the null | `band-rehearsal-four-mics`, `supercardioid-null-at-wedge` |
| Karaoke | Singers walk in front of the speaker and point the microphone at it | D1 and the angle, for the worst spot they can reach | `karaoke-in-front-of-speaker` |
| Shop meeting | Six table microphones, all open all the time | NOM, then Ds | `six-open-meeting-mics` |
| Outdoor patio | A long way to the last listener, no walls to help | D2 and Ds | `outdoor-patio-hypercardioid` |
| "Any microphone will do" | An omni in front of the speaker | Another microphone | `omni-in-front-of-speaker` |

- **Announcements over running tools** have a second problem: the voice has to beat the noise as well. The
  [speech clarity and workshop PA guide](speech-clarity-and-workshop-pa-guide.md#announcements-over-a-compressor) covers that. More level is often the
  wrong answer there.
- **Do not use this PA as an emergency alarm.** It can howl, be muted or be drowned out by a machine.
- **Karaoke moves.** Judge the worst place a singer can reach, not the usual one.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. A line with only `...` marks lines left out; all other lines are as printed.

```sh
python3 examples/feedback-margin/verify_pa_feedback.py; echo "exit status: $?"
```

```text
PA feedback margin

Preset: workbench-close-announcement
  Announcements from the workbench into a cardioid at 5 cm, with the loudspeaker behind the
  microphone.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Distances           D0 6 m, D1 3 m, D2 4 m, Ds 0.05 m, EAD 1.2 m
  Microphone          cardioid, null at 180 degrees, loudspeaker at 150 degrees
  Polar rejection     5.0 dB counted, 23.5 dB ideal (at most 12 dB count)
  Open microphones    NOM 1, 0.0 dB loss
  Critical distance   0.85 m, from 110 m^3, an RT60 of 1 s and a Q of 2; the microphone is beyond it
  Judged on           reverberant
  PAG                 23.4 dB potential acoustic gain, with the wanted FSM taken off
  NAG                 1.7 dB needed acoustic gain
  Headroom            21.7 dB (PAG less NAG)
  Actual FSM          27.7 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    0.0 dB (derived: wanted less actual FSM)
  In the free field   actual FSM 37.1 dB (only for comparison)

Checks:
  [PASS] FEEDBACK_MARGIN_OK: The feedback stability margin is 27.7 dB, for 6 dB wanted (PAG 23.4 dB,
    NAG 1.7 dB).
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 6 m needs 1.7 dB of gain to hear the talker
    as from 1.2 m.
  [PASS] ROOM_LOWERS_MARGIN: The microphone is 3 m from the loudspeaker, beyond the critical
    distance of 0.85 m, and 7 % of that sound arrives directly. A larger distance between them
    brings at most 0.1 dB more. The room takes 9.4 dB from the free-field margin of 37.1 dB.

Equalizer proposal (cut-only, not applied, 0 notches):
  feedback_hpf        ButterworthHighpass, 100 Hz, order 4
  feedback_limiter    Limiter, -6 dBFS

Equalizer warnings:
  - Notches cannot replace geometry. Move the microphone and the loudspeaker first.
  - Too many notches destroy the tone and the clarity of the voice: use at most 3 to 5, only at
    frequencies that really ring, and never boost.
  - A limiter does not stop feedback. It only keeps a howl from getting louder, to protect ears and
    tweeters.
  - No filter is counted in the margin.

Recommendations:
  - none

Not judged:
  - none

Assumptions:
  - All open microphones have the same gain, pattern and distances; the talker speaks into the front
    of one.
  - The loop has a flat frequency response. A peak in a loudspeaker, microphone or room takes that
    much margin away.
  - The loudspeaker sends as much sound toward the microphone as toward the listener. One that
    points away from the microphone is better than this.
  - One critical distance, the one of the loudspeaker, is used for all paths, also those of the
    talker.
  - The reverberant field is diffuse; a small or half-open garage has single strong reflections
    instead.

Safety note:
  - Read-only: nothing was changed. This is an estimate from stated values and does not replace a
    careful sound check. Raise the microphone gain slowly from zero, keep a hand on the mute, and
    keep ears away from the loudspeakers: a howl can damage hearing and tweeters within seconds.

STATUS: PASS
exit status: 0
```

Without options you get `workbench-close-announcement`: a cardioid 5 cm from the mouth, with the loudspeaker behind it. The lines that matter:

- **`Actual FSM`** decides. It says how many dB are left to the howl when the PA is as loud as it has to be. Here it is 27.7 dB where 6 dB are wanted.
- **`Polar rejection`** shows two figures. The microphone could reject 23.5 dB on paper, but in this room only 5.0 dB count.
- **`Critical distance`** says whether the microphone hears mostly the loudspeaker or mostly the room.
- **`Headroom`** is PAG less NAG, with the wanted margin already taken off.
- **`In the free field`** is the same layout without a room. It is only a comparison and never the verdict here.
- **`Not judged`** lists what you did not state. It never counts as passed.

The sections `Equalizer warnings`, `Assumptions` and `Safety note` are nearly the same each time, so most examples below leave them out. Read them once here.

### Status and exit status

| Actual FSM | Status | What it is like |
|---|---|---|
| The wanted FSM (6 dB) or more | `PASS` | Stable, as far as the model goes |
| 3 dB up to the wanted FSM | `WARN` | Voices can ring. One more open microphone can start a howl |
| Below 3 dB | `FAIL` | Rings, and howls at 0 dB |

| Exit status | Meaning |
|---|---|
| 0 | `PASS` **or `WARN`**. Read every warning |
| 1 | `FAIL`. This is a result, not a crash |
| 2 | Invalid input, with one line `error: ...` on standard error and nothing on standard output. Nothing was judged |

- **Notches never change the status.** Neither do the high-pass and the limiter.
- **A lower wanted FSM does not repair a layout.** `--fsm-db 3` turns a `WARN` into a `PASS`, and the room howls just as before. Below 3 dB it is a
  `FAIL` whatever you ask for.
- A script that has to stop on warnings must read `status` from the [JSON output](#json-for-scripts).

## The physics: PAG against NAG

### The distances

```text
          Ds                       D1
 talker <----> microphone <------------------> loudspeaker
    |                                               |
    |                                               | D2
    |                                               |
    +------------------- D0 ----------------> farthest listener
```

The drawing shows only what is measured between what, not a good layout. Take a tape measure:

| Name | Option | From | To |
|---|---|---|---|
| **D0** | `--d0-m` | Talker | Farthest listener |
| **D1** | `--d1-m` | Loudspeaker | Microphone |
| **D2** | `--d2-m` | Loudspeaker | Farthest listener |
| **Ds** | `--ds-m` | Talker's mouth | Microphone |

There is a fifth one that you choose and do not measure: **EAD** (`--ead-m`), the equivalent acoustic distance. The farthest listener should hear the talker
as if from there. The default is 1.2 m, a normal talking distance.

With several loudspeakers, take the one that is nearest to a microphone for D1.

### The gain you can have and the gain you need

After Boner and Davis, for the free field:

```text
PAG        = 20 log10(D0 * D1 / (Ds * D2)) - 10 log10(NOM) - FSM + polar rejection
NAG        = 20 log10(D0 / EAD)
headroom   = PAG - NAG
actual FSM = PAG at an FSM of 0 dB - NAG = headroom + wanted FSM
```

- **PAG, the potential acoustic gain**, is what the PA can give with the wanted margin still in hand.
- **NAG, the needed acoustic gain**, is what the farthest listener needs.
- **FSM, the feedback stability margin**, is the distance to the howl. 6 dB are wanted by default, because no real loop is flat.
- **NOM** is the [number of open microphones](#open-microphones-nom).

If PAG is at least NAG, the layout works. A longer D1 and a shorter Ds or D2 raise PAG. **D0 is in both PAG and NAG and cancels out**: a listener farther
from the *talker* does not change the margin. One farther from the *loudspeaker* does, through D2.

By hand, with D0 8 m, D1 4 m, D2 5 m, Ds 0.5 m and one omni:

```text
PAG = 20 log10(8 * 4 / (0.5 * 5)) - 0 - 6 + 0 = 22.1 - 6 = 16.1 dB
NAG = 20 log10(8 / 1.2)                                  = 16.5 dB
headroom                                                 = -0.4 dB
```

The verifier says the same:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --d0-m 8 --d1-m 4 --d2-m 5 --ds-m 0.5; echo "exit status: $?"
```

```text
PA feedback margin

Preset: none, only the values given by options

Figures:
  Distances           D0 8 m, D1 4 m, D2 5 m, Ds 0.5 m, EAD 1.2 m
  Microphone          omni, no null, loudspeaker at 0 degrees
  Polar rejection     0.0 dB counted, 0.0 dB ideal (at most 12 dB count)
  Open microphones    NOM 1, 0.0 dB loss
  Critical distance   not given, so this is the free field
  Judged on           free field
  PAG                 16.1 dB potential acoustic gain, with the wanted FSM taken off
  NAG                 16.5 dB needed acoustic gain
  Headroom            -0.4 dB (PAG less NAG)
  Actual FSM          5.6 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    0.4 dB (derived: wanted less actual FSM)

  ...

Not judged:
  - room: no critical distance or RT60 is given, so this is the free field. A live garage can have
    much less margin.

  ...

STATUS: WARN
exit status: 0
```

It misses the wanted margin by 0.4 dB. Without a room it judged the free field, and it says so under `Not judged`. In a garage, state the room.

### Open microphones: NOM

Every open microphone hears the loudspeaker and adds its own way around the loop. That costs `10 log10(NOM)`:

| Open | 1 | 2 | 3 | 4 | 6 | 8 |
|---|---|---|---|---|---|---|
| Loss | 0.0 dB | 3.0 dB | 4.8 dB | 6.0 dB | 7.8 dB | 9.0 dB |

**Each doubling costs 3 dB**, even if nobody speaks into the others. The band rehearsal with 1, 2, 4 and 8 open microphones:

```sh
for nom in 1 2 4 8; do echo "NOM $nom"; python3 examples/feedback-margin/verify_pa_feedback.py --preset band-rehearsal-four-mics --nom $nom | grep -E 'Actual FSM|STATUS'; done
```

```text
NOM 1
  Actual FSM          11.3 dB feedback stability margin (fails below 3)
STATUS: PASS
NOM 2
  Actual FSM          8.3 dB feedback stability margin (fails below 3)
STATUS: PASS
NOM 4
  Actual FSM          5.2 dB feedback stability margin (fails below 3)
STATUS: WARN
NOM 8
  Actual FSM          2.2 dB feedback stability margin (fails below 3)
STATUS: FAIL
```

The same band passes, warns or fails, and nobody has moved anything. Count what is **open**, not what is plugged in.

### Polar patterns and nulls

A directional microphone hears less from some directions. The angle is measured from its front, so 180° is straight behind it:

```text
response = |A + (1 - A) * cos(angle)|
```

| Pattern | A | Null: put the loudspeaker here | Ideal rejection at 90° | Ideal rejection at 180° |
|---|---|---|---|---|
| `omni` | 1 | There is none | 0 dB | 0 dB |
| `cardioid` | 0.5 | 180°, straight behind | 6.0 dB | null |
| `supercardioid` | 0.366 | 125°, behind and to the side | 8.7 dB | 11.4 dB |
| `hypercardioid` | 0.25 | 109°, nearly at the side | 12.0 dB | 6.0 dB |
| `figure8` | 0 | 90°, at the side | null | 0 dB |

- **At most 12 dB count**, however deep the null is on paper. Real nulls are narrow, change with the frequency, and a howl starts at the worst one.
- **You do not have to hit the null exactly.** At 12 dB a cardioid is at its limit from about 120° on. Stay well inside, because hands move.
- **A wedge straight in front of the singer sits behind the microphone.** That suits a cardioid. For a supercardioid, move the wedge to the side,
  to 125°.
- **Do not cup the grille.** A hand around it turns a cardioid nearly into an omni.

### The room and the critical distance

Direct sound gets weaker with the distance. Reverberation hardly does. At the **critical distance** both are equally loud, after Hopkins and Stryker:

```text
Dc    = 0.057 * sqrt(Q * V / RT60)              V in m³, RT60 in s
d_eff = 1 / sqrt(1 / d^2 + 1 / Dc^2)
```

Q is the directivity factor of the loudspeaker: `bookshelf_wide` is 2, `in_ceiling` 3.5, `coaxial_monitor` 5.5 and `horn_pa` 12. A bigger room, less
reverberation or a more directional loudspeaker moves Dc outward. For the concrete garage of the podium preset, with a volume of 145.6 m³ and an RT60 of
2.2 s, Dc = 0.057 × √(2 × 145.6 / 2.2) = 0.66 m.

If a room is given, the advisor replaces every distance and the EAD in PAG and NAG by `d_eff`, which never gets larger than Dc.

**What it means to be beyond Dc**, that is, with D1 longer than Dc:

- **Moving the loudspeaker away stops helping.** The microphone hears mostly the walls, and those are everywhere.
- **Aiming stops helping.** The null works only on direct sound. Reverberation comes from all sides, and of that a cardioid rejects just 4.8 dB.
- **Moving the microphone to the mouth still works**, as long as Ds is well below Dc.
- **Closing microphones still works**, at the full 3 dB per halving.
- **Absorption works.** Half the RT60 raises Dc by a factor of 1.41.

What is left of the 12 dB in the null of a cardioid:

| D1 / Dc | 0.25 | 0.5 | 1 | 2 | 4 |
|---|---|---|---|---|---|
| Rejection | 11.0 dB | 9.3 dB | 7.0 dB | 5.5 dB | 5.0 dB |

For a directional microphone in a room, the reverberation *of the talker* is rejected too, and the advisor takes that small loss off PAG. That formula and the
one for the rejection are [in the reference](../feedback-margin-advisor.md#the-room).

**A room can also raise the margin.** If D2 is longer than D1, reverberation helps to carry the sound to the farthest listener. The checks then say
`ROOM_RAISES_MARGIN`. It is real level, but it costs clarity, so do not plan on it.

## The concrete garage: WARN

Two lectern microphones, half a metre from the talker, with the loudspeaker 3.5 m away:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset concrete-garage-podium; echo "exit status: $?"
```

```text
PA feedback margin

Preset: concrete-garage-podium
  Two podium microphones at 50 cm in a live concrete garage, far beyond the critical distance.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Distances           D0 8 m, D1 3.5 m, D2 5 m, Ds 0.5 m, EAD 1.2 m
  Microphone          cardioid, null at 180 degrees, loudspeaker at 135 degrees
  Polar rejection     4.9 dB counted, 16.7 dB ideal (at most 12 dB count)
  Open microphones    NOM 2, 3.0 dB loss
  Critical distance   0.66 m, from 145.6 m^3, an RT60 of 2.2 s and a Q of 2; the microphone is
                      beyond it
  Judged on           reverberant
  PAG                 -1.1 dB potential acoustic gain, with the wanted FSM taken off
  NAG                 1.1 dB needed acoustic gain
  Headroom            -2.3 dB (PAG less NAG)
  Actual FSM          3.7 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    2.3 dB (derived: wanted less actual FSM)
  In the free field   actual FSM 13.4 dB (only for comparison)

Checks:
  [WARN] RINGING_RISK: The feedback stability margin is 3.7 dB, for 6 dB wanted (PAG -1.1 dB, NAG
    1.1 dB). Voices can ring, and any added gain or an opened microphone can start a howl.
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 8 m needs 1.1 dB of gain to hear the talker
    as from 1.2 m.
  [PASS] ROOM_LOWERS_MARGIN: The microphone is 3.5 m from the loudspeaker, beyond the critical
    distance of 0.66 m, and 3 % of that sound arrives directly. A larger distance between them
    brings at most 0.0 dB more. The room takes 9.7 dB from the free-field margin of 13.4 dB.

  ...

Recommendations:
  - Find 2.3 dB more margin by geometry before you use notches. The largest single gain here is 5.5
    dB, from move mic closer.
  - Move the microphone closer to the talker: 25.0 instead of 50.0 cm brings +5.5 dB. 37.3 cm or
    less reaches the wanted margin alone.
  - Mute or gate the unused microphones: 1 instead of 2 open brings +3.0 dB. At most 1 open reaches
    the wanted margin alone.
  - Absorb the reverberation: an RT60 of 1.10 instead of 2.20 s raises the critical distance from
    0.66 to 0.93 m and brings +1.8 dB. An RT60 of 0.92 s reaches the wanted margin alone.

  ...

STATUS: WARN
exit status: 0
```

3.7 dB are left. In the open it would be 13.4 dB; the room takes the rest. Only 3 % of the loudspeaker's sound at the microphone comes straight from it.
Here is what one change at a time does:

```sh
for change in "--speaker-angle-deg 180" "--d1-m 7" "--nom 1" "--rt60-s 1.1" "--ds-m 0.25"; do echo "$change"; python3 examples/feedback-margin/verify_pa_feedback.py --preset concrete-garage-podium $change | grep -E 'Actual FSM|STATUS'; done
```

```text
--speaker-angle-deg 180
  Actual FSM          3.7 dB feedback stability margin (fails below 3)
STATUS: WARN
--d1-m 7
  Actual FSM          3.8 dB feedback stability margin (fails below 3)
STATUS: WARN
--nom 1
  Actual FSM          6.8 dB feedback stability margin (fails below 3)
STATUS: PASS
--rt60-s 1.1
  Actual FSM          5.5 dB feedback stability margin (fails below 3)
STATUS: WARN
--ds-m 0.25
  Actual FSM          9.2 dB feedback stability margin (fails below 3)
STATUS: PASS
```

- **The perfect angle and twice the distance to the loudspeaker do next to nothing.** Both are the usual first try.
- **One closed microphone is enough** for a `PASS`.
- **Half the RT60 helps**, but not enough on its own, and it is a building project. See [how to build panels](diy-acoustic-panels.md).
- **The microphone at 25 cm beats all of them**, and costs a longer gooseneck.

## A layout that howls, and two repairs

Two karaoke singers half a metre in front of a horn loudspeaker, with their microphones pointed at it:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset karaoke-in-front-of-speaker; echo "exit status: $?"
```

```text
PA feedback margin

Preset: karaoke-in-front-of-speaker
  Two karaoke singers in front of the loudspeaker who point their microphones at it.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Figures:
  Distances           D0 4.5 m, D1 0.5 m, D2 4 m, Ds 0.2 m, EAD 1.2 m
  Microphone          cardioid, null at 180 degrees, loudspeaker at 20 degrees
  Polar rejection     0.4 dB counted, 0.3 dB ideal (at most 12 dB count)
  Open microphones    NOM 2, 3.0 dB loss
  Critical distance   2.30 m, from 95 m^3, an RT60 of 0.7 s and a Q of 12; the microphone is within
                      it
  Judged on           reverberant
  PAG                 -0.6 dB potential acoustic gain, with the wanted FSM taken off
  NAG                 5.7 dB needed acoustic gain
  Headroom            -6.4 dB (PAG less NAG)
  Actual FSM          -0.4 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    6.4 dB (derived: wanted less actual FSM)
  In the free field   actual FSM -5.3 dB (only for comparison)

Checks:
  [FAIL] FEEDBACK_IMMINENT: The feedback stability margin is -0.4 dB, for 6 dB wanted (PAG -0.6 dB,
    NAG 5.7 dB), less than the 3 dB it takes. The PA will howl at the level that is needed.
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 4.5 m needs 5.7 dB of gain to hear the
    talker as from 1.2 m.
  [PASS] ROOM_RAISES_MARGIN: The microphone is 0.5 m from the loudspeaker, within the critical
    distance of 2.30 m, and 95 % of that sound arrives directly. The room adds 4.9 dB to the
    free-field margin of -5.3 dB, as reverberation carries to the farthest listener. That costs
    clarity.

  ...

Recommendations:
  - Keep the microphone muted, or the PA 6.4 dB below the needed level, until the geometry is
    better. The largest single gain here is 10.8 dB, from aim mic null.
  - Put the loudspeaker into the null of the cardioid, 180 degrees off its front instead of 20, and
    in front of the microphone line, not behind the talker: this brings +10.8 dB. That alone reaches
    the wanted margin.
  - Move the microphone closer to the talker: 10.0 instead of 20.0 cm brings +6.0 dB. 9.6 cm or less
    reaches the wanted margin alone.
  - Move the loudspeaker away from the microphone, without moving it away from the listener: 1.0
    instead of 0.5 m brings +5.8 dB. The critical distance of 2.30 m caps this: no distance brings
    more than +17.8 dB. 1.1 m or more reaches the wanted margin alone.
  - Mute or gate the unused microphones: 1 instead of 2 open brings +3.0 dB. That alone does not
    reach the wanted margin.

  ...

STATUS: FAIL
exit status: 1
```

Two things to know when you read this:

- **The recommendations are sorted by gain**, and each one is calculated alone, with everything else kept. The gains do not simply add up.
- **0.4 dB counted and 0.3 dB ideal is no mistake.** The ideal figure is for sound from 20°. A small part comes from the walls, and of that the
  cardioid rejects 4.8 dB.

The microphones point at the mouths. So a loudspeaker in front of the microphones is one that stands **behind the singers**.

**Repair one: get behind the loudspeaker.** An option replaces one value of the preset. The singers now stand behind the loudspeaker line and sing toward the
listeners, so the loudspeaker is 150° off the front of the microphones. That is not a perfect null, because singers never hold one:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset karaoke-in-front-of-speaker --speaker-angle-deg 150; echo "exit status: $?"
```

```text
PA feedback margin

Preset: karaoke-in-front-of-speaker
  Two karaoke singers in front of the loudspeaker who point their microphones at it.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
Overrides:
  --speaker-angle-deg 150

Figures:
  Distances           D0 4.5 m, D1 0.5 m, D2 4 m, Ds 0.2 m, EAD 1.2 m
  Microphone          cardioid, null at 180 degrees, loudspeaker at 150 degrees
  Polar rejection     11.2 dB counted, 23.5 dB ideal (at most 12 dB count)
  Open microphones    NOM 2, 3.0 dB loss
  Critical distance   2.30 m, from 95 m^3, an RT60 of 0.7 s and a Q of 12; the microphone is within
                      it
  Judged on           reverberant
  PAG                 10.2 dB potential acoustic gain, with the wanted FSM taken off
  NAG                 5.7 dB needed acoustic gain
  Headroom            4.5 dB (PAG less NAG)
  Actual FSM          10.5 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    0.0 dB (derived: wanted less actual FSM)
  In the free field   actual FSM 6.4 dB (only for comparison)

Checks:
  [PASS] FEEDBACK_MARGIN_OK: The feedback stability margin is 10.5 dB, for 6 dB wanted (PAG 10.2 dB,
    NAG 5.7 dB).
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 4.5 m needs 5.7 dB of gain to hear the
    talker as from 1.2 m.
  [PASS] ROOM_RAISES_MARGIN: The microphone is 0.5 m from the loudspeaker, within the critical
    distance of 2.30 m, and 95 % of that sound arrives directly. The room adds 4.0 dB to the
    free-field margin of 6.4 dB, as reverberation carries to the farthest listener. That costs
    clarity.

  ...

STATUS: PASS
exit status: 0
```

The `FAIL` is now a `PASS` with 10.5 dB. Nobody touched an equalizer. The angle works here because the singers are **within** the critical distance of
2.30 m, unlike the podium.

**Repair two: closer to the mouth.** The singers stay where they are, and hold the microphones at 9 instead of 20 cm:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset karaoke-in-front-of-speaker --ds-m 0.09 | grep -E 'Actual FSM|Margin shortfall|STATUS'
```

```text
  Actual FSM          6.6 dB feedback stability margin (fails below 3)
  Margin shortfall    0.0 dB (derived: wanted less actual FSM)
STATUS: PASS
```

That passes too, but only just, and one laugh at arm's length is enough to undo it. **Do both**, and mark a line on the floor that nobody crosses with an open
microphone.

## Why geometry beats notches

A graphic equalizer and a howling PA invite you to a game: find the tone, cut it, turn up, find the next one. It feels like progress. This is why it ends badly:

- **A notch works on one peak, not on the loop.** It can take back what a single peak took away. Once the peaks are gone, everything is about to ring
  at once, and cutting everything is the same as turning down.
- **The peaks move.** A step to the side, a hand on the grille, an open garage door or a cold evening shifts them, and the notch cuts where nothing rings.
- **Every notch takes a piece of the voice.** At 2500 Hz and a Q of 14 it is roughly 180 Hz wide. Five of them, and the voice gets thin and
  harder to understand. Then somebody turns it up.
- **Geometry works at every frequency at once** and goes on working when people move a little.

| Change | What it brings | What it costs |
|---|---|---|
| Half of Ds | Up to 6 dB, also in a live room | Nothing |
| Half as many open microphones | 3 dB, always | A switch, or some discipline |
| Loudspeaker from the front into the null | Up to 12 dB within Dc, little beyond it | Turning a stand |
| Twice D1 | Up to 6 dB within Dc, nearly nothing beyond it | Space |
| A notch | **Not counted** | A piece of the voice |

### Five notches and still a WARN

This is where that game ends:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset over-notched-workshop-pa; echo "exit status: $?"
```

```text
PA feedback margin

Preset: over-notched-workshop-pa
  A workshop PA with a small margin and five notches, where the microphone distance is the real
  problem.
  The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

  ...
  Actual FSM          5.1 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    0.9 dB (derived: wanted less actual FSM)
  ...

Equalizer proposal (cut-only, not applied, 5 notches):
  feedback_hpf        ButterworthHighpass, 100 Hz, order 4
  feedback_notch_1    Peaking, 315 Hz, Q 10, -4 dB
  feedback_notch_2    Peaking, 800 Hz, Q 12, -6 dB
  feedback_notch_3    Peaking, 1600 Hz, Q 14, -6 dB
  feedback_notch_4    Peaking, 2500 Hz, Q 14, -9 dB
  feedback_notch_5    Peaking, 4000 Hz, Q 16, -6 dB
  feedback_limiter    Limiter, -6 dBFS

Equalizer warnings:
  - 5 notches are many: with more than 3, the geometry is the real problem.
  - Notches cannot replace geometry. Move the microphone and the loudspeaker first.
  - Too many notches destroy the tone and the clarity of the voice: use at most 3 to 5, only at
    frequencies that really ring, and never boost.
  - A limiter does not stop feedback. It only keeps a howl from getting louder, to protect ears and
    tweeters.
  - No filter is counted in the margin.

Recommendations:
  - Find 0.9 dB more margin by geometry before you use notches. The largest single gain here is 5.9
    dB, from move mic closer.
  - Move the microphone closer to the talker: 25.0 instead of 50.0 cm brings +5.9 dB. 44.9 cm or
    less reaches the wanted margin alone.
  - Mute or gate the unused microphones: 1 instead of 3 open brings +4.8 dB. At most 2 open reaches
    the wanted margin alone.
  ...

STATUS: WARN
exit status: 0
```

The status is `WARN` because of the 5.1 dB, **not** because of the notches. The notches bring the first line under `Equalizer warnings`. The microphone is
50 cm away from the mouth, and three are open. Halve the distance and leave one open:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset over-notched-workshop-pa --ds-m 0.25 --nom 1 | grep -E 'Actual FSM|Equalizer proposal|notches are many|STATUS'
```

```text
  Actual FSM          15.7 dB feedback stability margin (fails below 3)
Equalizer proposal (cut-only, not applied, 5 notches):
  - 5 notches are many: with more than 3, the geometry is the real problem.
STATUS: PASS
```

That is more than 10 dB better, and the status is `PASS`. The five notches are still in the proposal and still get their warning, since an option
replaces only its own value. Now take them out one by one, and keep only those that a new sound check really asks for.

### The order that works

1. **Microphone to the mouth.** 5 to 10 cm for a handheld one, a gooseneck or a headset for a lectern.
2. **Close what nobody uses**: switches, a gate, an automixer. Talkback belongs on push-to-talk.
3. **Loudspeaker into the null**, in front of the microphone line, pointing at the listeners.
4. **Loudspeaker closer to the listeners**, and farther from the microphone if you are within Dc. Secure stands against falling, and keep them clear
   of the garage door.
5. **Absorb**, if the microphone is beyond Dc. Keep absorbers away from sparks and heaters.
6. **Less level**, or a second, quieter loudspeaker near the far listeners. Judge that one for its own D1 too.
7. **Only then a notch**, at a frequency that you have heard ringing.

### Finding a frequency that rings

The verifier never makes up a notch, because it cannot know what rings. In a sound check:

1. Put hearing protection on, and get everybody else away from the loudspeakers.
2. Start with the gain at zero, with one hand on the mute.
3. Raise it slowly until one tone **begins** to ring. Turn down again at once.
4. Read the frequency from an analyzer, on a phone for example.
5. Set one narrow cut, no deeper than needed. Try again.
6. After three, stop. Go back to the geometry.

## The cut-only chain and the limiter

The verifier proposes filters for the microphone channel, and only for that one:

| Filter | Allowed | Default | Why |
|---|---|---|---|
| `feedback_hpf`, vocal high-pass | 80 to 120 Hz, order 2 or 4, Butterworth or Linkwitz-Riley | 100 Hz, order 4, Butterworth | Takes away rumble, handling noise and boom |
| `feedback_notch_1` to `_5` | 100 to 12000 Hz, Q 10 to 16, -12 to 0 dB, at most 5 | None. A given one has Q 14 and -6 dB | A narrow cut where it really rings |
| `feedback_limiter` | -12 to -0.1 dBFS | -6 dBFS | Keeps a howl from getting louder |

What always holds:

- **Only cuts.** A gain above 0 dB is refused, not clamped. A boost takes that much margin away at its frequency.
- **At most 5 notches, and more than 3 are "many".** With 4 or 5 the report warns that the geometry is the real problem. A 6th is refused.
- **Two notches less than 5 % apart are refused**, because together they make one that can be deeper than 12 dB.
- **No filter is counted in the margin.** Not the high-pass, not a notch, not the limiter.
- **Everything is a proposal and never applied.** Every report says `"applied": false` and `"live_sound_changed": false`.
- **There is always exactly one limiter.** The advisor refuses a proposal without it.

**A limiter does not stop feedback.** The loop still howls, at the ceiling of the limiter instead of at full power. That can save a tweeter for the moment. It
does not save your ears: a limiter knows dBFS and not how loud it is where you stand. The
[hearing safety guide](hearing-safety-and-noise-dose-guide.md#level-and-time) has the times and levels.

**These notches are not for the live equalizer of Garage Audio.** Its worker takes parametric cuts of Q 0.5 to 10 from 20 to 1000 Hz, on the speaker outputs
and thus on the music too. It refuses anything narrower or higher. Use the proposal in a mixer, or in a CamillaDSP that you run yourself:

1. Put the filters on the **microphone channel only**, in the order in which they are printed.
2. Keep the high-pass and the limiter that protect each **speaker**. The proposal replaces neither. The last step on every output stays a limiter.
3. Check the whole configuration with the [CamillaDSP safety linter](camilladsp-safety-linting-guide.md#lint-your-own-configuration).
4. Turn the amplifiers down before you load it.

The ceiling for your driver comes from the [gain staging and limiter guide](gain-staging-and-limiter-guide.md#5-set-the-limiter). Which limits are live and
which are only advice is in the [safety invariants](safety-invariants.md#the-table).

## The ten presets

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --list-presets; echo "exit status: $?"
```

```text
The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.
  workbench-close-announcement [PASS] (default): Announcements from the workbench into a cardioid at
      5 cm, with the loudspeaker behind the microphone.
  talkback-cardioid-behind-mains [PASS]: A cardioid talkback microphone at 10 cm, set up behind the
      PA mains and turned so that they are close to its null.
  supercardioid-null-at-wedge [PASS]: A supercardioid vocal microphone at 5 cm with the wedge
      monitor in its null. The critical distance is stated instead of the room.
  outdoor-patio-hypercardioid [PASS]: A hypercardioid microphone on the patio, in the free field
      without a room.
  concrete-garage-podium [WARN]: Two podium microphones at 50 cm in a live concrete garage, far
      beyond the critical distance.
  band-rehearsal-four-mics [WARN]: Band rehearsal with four open cardioid microphones, which cost 6
      dB, and the loudspeakers at the side.
  over-notched-workshop-pa [WARN]: A workshop PA with a small margin and five notches, where the
      microphone distance is the real problem.
  omni-in-front-of-speaker [FAIL]: An omni microphone at 50 cm from the talker and 80 cm in front of
      the loudspeaker. It howls, and there is no null to use.
  karaoke-in-front-of-speaker [FAIL]: Two karaoke singers in front of the loudspeaker who point
      their microphones at it.
  six-open-meeting-mics [FAIL]: A shop meeting with six open table microphones at 60 cm and
      loudspeakers in the ceiling.
exit status: 0
```

| Preset | Status | Exit status | Actual FSM | What it shows |
|---|---|---|---|---|
| `workbench-close-announcement` | `PASS` | 0 | 27.7 dB | The default. 5 cm to the mouth beats a live room |
| `talkback-cardioid-behind-mains` | `PASS` | 0 | 26.0 dB | A cardioid with the mains close to its null |
| `supercardioid-null-at-wedge` | `PASS` | 0 | 32.4 dB | The wedge at 125°, and a stated critical distance |
| `outdoor-patio-hypercardioid` | `PASS` | 0 | 24.9 dB | No room: the free field, with the full 12 dB of rejection |
| `concrete-garage-podium` | `WARN` | 0 | 3.7 dB | Far beyond the critical distance |
| `band-rehearsal-four-mics` | `WARN` | 0 | 5.2 dB | Four open microphones cost 6 dB |
| `over-notched-workshop-pa` | `WARN` | 0 | 5.1 dB | Five notches do not replace the geometry |
| `omni-in-front-of-speaker` | `FAIL` | 1 | -0.1 dB | No null to use, and 80 cm in front of the loudspeaker |
| `karaoke-in-front-of-speaker` | `FAIL` | 1 | -0.4 dB | Microphones pointed at the loudspeaker |
| `six-open-meeting-mics` | `FAIL` | 1 | -0.1 dB | Six open microphones cost 7.8 dB, at 60 cm |

These names are those of the verifier. The advisor has six presets of its own, with other names and values.

### All presets at once

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --all; echo "exit status: $?"
```

```text
PA feedback margin of all presets

The preset values are ILLUSTRATIVE and not measurements. Replace them with your own.

Status  Preset                              Actual FSM  Wanted FSM  NOM  Notches  Judged on
PASS    workbench-close-announcement           27.7 dB        6 dB    1        0  reverberant
PASS    talkback-cardioid-behind-mains         26.0 dB        6 dB    1        0  reverberant
PASS    supercardioid-null-at-wedge            32.4 dB        6 dB    1        0  reverberant
PASS    outdoor-patio-hypercardioid            24.9 dB        6 dB    1        0  free field
WARN    concrete-garage-podium                  3.7 dB        6 dB    2        0  reverberant
WARN    band-rehearsal-four-mics                5.2 dB        6 dB    4        0  reverberant
WARN    over-notched-workshop-pa                5.1 dB        6 dB    3        5  reverberant
FAIL    omni-in-front-of-speaker               -0.1 dB        6 dB    1        0  reverberant
FAIL    karaoke-in-front-of-speaker            -0.4 dB        6 dB    2        0  reverberant
FAIL    six-open-meeting-mics                  -0.1 dB        6 dB    6        0  reverberant

Read-only: nothing was changed. This is an estimate from stated values and does not replace a
careful sound check. Raise the microphone gain slowly from zero, keep a hand on the mute, and keep
ears away from the loudspeakers: a howl can damage hearing and tweeters within seconds.

WORST STATUS: FAIL
exit status: 1
```

**The worst status decides, so `--all` always exits with 1**: three presets are meant to fail. It is a demonstration, not a check of your garage.

## Your own garage

Measure the four distances and count the open microphones. Then either start from the nearest preset and replace values, or state everything yourself:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --d0-m 7 --d1-m 3 --d2-m 4 --ds-m 0.1 --nom 2 --polar-pattern cardioid --speaker-angle-deg 160 --room-l-m 7 --room-w-m 6 --room-h-m 2.7 --rt60-s 1.4 --speaker coaxial_monitor; echo "exit status: $?"
```

```text
PA feedback margin

Preset: none, only the values given by options

Figures:
  Distances           D0 7 m, D1 3 m, D2 4 m, Ds 0.1 m, EAD 1.2 m
  Microphone          cardioid, null at 180 degrees, loudspeaker at 160 degrees
  Polar rejection     5.3 dB counted, 30.4 dB ideal (at most 12 dB count)
  Open microphones    NOM 2, 3.0 dB loss
  Critical distance   1.20 m, from 113.4 m^3, an RT60 of 1.4 s and a Q of 5.5; the microphone is
                      beyond it
  Judged on           reverberant
  PAG                 17.5 dB potential acoustic gain, with the wanted FSM taken off
  NAG                 2.9 dB needed acoustic gain
  Headroom            14.6 dB (PAG less NAG)
  Actual FSM          20.6 dB feedback stability margin (fails below 3)
  Wanted FSM          6 dB
  Margin shortfall    0.0 dB (derived: wanted less actual FSM)
  In the free field   actual FSM 28.0 dB (only for comparison)

Checks:
  [PASS] FEEDBACK_MARGIN_OK: The feedback stability margin is 20.6 dB, for 6 dB wanted (PAG 17.5 dB,
    NAG 2.9 dB).
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 7 m needs 2.9 dB of gain to hear the talker
    as from 1.2 m.
  [PASS] ROOM_LOWERS_MARGIN: The microphone is 3 m from the loudspeaker, beyond the critical
    distance of 1.20 m, and 14 % of that sound arrives directly. A larger distance between them
    brings at most 0.1 dB more. The room takes 7.5 dB from the free-field margin of 28.0 dB.

  ...

STATUS: PASS
exit status: 0
```

- **Without `--preset`, only your values are judged**, and the four distances are required. Nothing is taken from the default preset.
- **Leave nothing out that you know.** Without a pattern the microphone counts as an omni, and without a room the free field is judged.
- **You do not know the RT60?** Try a good and a bad value. A bare concrete garage can be at 2 s or more. The
  [room decay page](../room-decay.md) shows how to work it out from a measurement instead of guessing.
- **Judge the worst case**: the worst place of the microphone, all that can be open, and the garage door as it will be.

### Options

| Option | Range | Meaning |
|---|---|---|
| `--preset NAME` | [See above](#the-ten-presets) | Start from these values. Every other option replaces its own value |
| `--all` | | Judge every preset. Takes no values |
| `--list-presets` | | List the presets with their status and exit with 0. Takes no values |
| `--json`, `--format text\|json` | Default `text` | `--json` is the same as `--format json` |
| `--d0-m`, `--d1-m`, `--d2-m` | 0.05 to 200 m | [The distances](#the-distances) |
| `--ds-m` | 0.005 to 50 m | Talker to microphone |
| `--ead-m` | 0.1 to 50 m, default 1.2 | Equivalent acoustic distance |
| `--nom` | 1 to 128, default 1 | Open microphones |
| `--fsm-db` | 0 to 20 dB, default 6 | Wanted feedback stability margin |
| `--polar-pattern` | `omni`, `cardioid`, `supercardioid`, `hypercardioid`, `figure8` | Default `omni`, which rejects nothing |
| `--speaker-angle-deg` | 0 to 180, default 0 | Loudspeaker off the front of the microphone |
| `--rt60-s` | 0.05 to 20 s | Reverberation time, together with the volume or the dimensions |
| `--room-volume-m3` | 1 to 100000 m³ | Volume, **instead of** the dimensions |
| `--room-l-m`, `--room-w-m`, `--room-h-m` | 0.5 to 200 m | Length, width and height, all three |
| `--speaker-q` | 0.1 to 100, default 2 | Directivity factor |
| `--speaker` | `bookshelf_wide`, `in_ceiling`, `coaxial_monitor`, `horn_pa` | **Instead of** `--speaker-q` |
| `--dc-m` | 0.001 to 1000 m | Critical distance, **instead of** all values of the room |
| `--hpf-hz`, `--hpf-order`, `--hpf-type` | 80 to 120 Hz; 2 or 4; `butterworth`, `linkwitz_riley` | Vocal high-pass |
| `--notch FREQ[:Q[:GAIN]]` | [See above](#the-cut-only-chain-and-the-limiter), up to 5 times | A ringing frequency to cut. Replaces all notches of the preset |
| `--limiter-dbfs` | -12 to -0.1 dBFS, default -6 | Limiter ceiling of the proposal |

With a preset, some options replace more than one value: `--dc-m` the whole room, a volume the dimensions and the other way round, and `--speaker` the
Q. The report prints a `Note` that says what was dropped. Options that contradict each other are refused.

### Invalid input: exit status 2

A notch that boosts:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset band-rehearsal-four-mics --notch 2500:14:3; echo "exit status: $?"
```

```text
error: --notch number 1: gain_db must be a finite number from -12 to 0
exit status: 2
```

One value without a preset is not enough:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --ds-m 0.1; echo "exit status: $?"
```

```text
error: --d0-m: is required
exit status: 2
```

There is one line on standard error and nothing on standard output, also with `--json`. So a script never reads half a report.

### JSON for scripts

`--json` prints the inputs, the figures, the derived values and the whole report of the advisor. The start of it:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset band-rehearsal-four-mics --notch 2500:14:-4 --json
```

```text
{
  "schema_version": 1,
  "kind": "pa_feedback_verification",
  "read_only": true,
  "applied": false,
  "live_sound_changed": false,
  "preset": "band-rehearsal-four-mics",
  "description": "Band rehearsal with four open cardioid microphones, which cost 6 dB, and the loudspeakers at the side.",
  "status": "WARN",
  "ok": true,
  "exit_status": 0,
  "judged_on": "reverberant",
  "pag_at_zero_fsm_db": 9.395575,
  "pag_db": 3.395575,
  "nag_db": 4.099331,
  "headroom_db": -0.703756,
  "actual_fsm_db": 5.296244,
  ...
```

This picks a few fields:

```sh
python3 examples/feedback-margin/verify_pa_feedback.py --preset band-rehearsal-four-mics --notch 2500:14:-4 --json | python3 -c '
import json, sys
result = json.load(sys.stdin)
picked = {name: result[name] for name in ("status", "exit_status", "applied", "live_sound_changed")}
picked["derived"] = {name: result["derived"][name] for name in ("margin_shortfall_db", "notch_count")}
picked["best_option"] = {name: result["advisor"]["options"][0][name] for name in ("action", "gain_db", "value_for_target")}
picked["filters"] = list(result["advisor"]["eq"]["camilladsp_filters"])
print(json.dumps(picked, indent=2))'
```

```text
{
  "status": "WARN",
  "exit_status": 0,
  "applied": false,
  "live_sound_changed": false,
  "derived": {
    "margin_shortfall_db": 0.703756,
    "notch_count": 1
  },
  "best_option": {
    "action": "mute_unused_mics",
    "gain_db": 6.0206,
    "value_for_target": 3
  },
  "filters": [
    "feedback_hpf",
    "feedback_notch_1",
    "feedback_limiter"
  ]
}
```

`value_for_target` says that at most 3 open microphones reach the wanted margin. In a pipe, `$?` is the exit status of the last command and not that of the
verifier, so read `exit_status` instead. The text cuts margins to one decimal toward the cautious side; the JSON has six decimals.

## Advisor & Verifier Limits

A `PASS` means that the numbers you typed leave enough margin in a simple model. It is no promise that nothing rings.

**What the advisor takes for granted:**

- **These are estimates, not measurements.** Nobody listened to your garage. The advisor believes you, also if you mix up D1 and D2.
- **The loop is flat.** A real one has peaks of loudspeaker, microphone and room, and it howls at the highest. Each peak takes its height away from the
  margin. That is what the 6 dB are for, and they may not be enough.
- **The reverberant field is diffuse.** Hopkins and Stryker assume sound that is equally loud everywhere and comes from all sides. A small garage with bare
  parallel walls is not like that. One reflection from a steel door can aim the loudspeaker right at the microphone. Dc is only a rough guide there.
- **All open microphones are alike**: same gain, pattern and distances. Judge the worst one, and count all of them.
- **One loudspeaker.** A second one that reaches the microphone takes more margin.
- **The loudspeaker sends as much sound toward the microphone as toward the listener.** One that points away from the microphone does better. `--speaker-q`
  changes only the critical distance.
- **One critical distance for everything**, that of the loudspeaker, also for the voice of the talker.
- **Ideal polar patterns, with a limit of 12 dB.** Real ones differ with the frequency, and most get wide in the bass. A hand on the grille is not modeled.
- **No room modes, no proximity effect, no phase, no comb filters.** A directional microphone at a few centimetres boosts the bass, and that can boom although
  the margin passes.
- **Nobody moves.** Real people do.

**What it leaves out on purpose:**

- **No filter is counted.** If a good notch really helps, your margin is a little better than the report. It never says so.
- **It does not judge whether anybody understands the voice.** That is the [speech clarity guide](speech-clarity-and-workshop-pa-guide.md).
- **It does not judge how loud it gets**, for ears, amplifier or drivers.

**What the verifier adds.** These values are derived by the script and do **not** come from the advisor:

- `margin_shortfall_db`: the wanted less the actual FSM, never below 0. A `FAIL` can show a shortfall of 0 if you asked for less than 3 dB;
- `notch_count`: the number of notches in the proposal;
- the worst status of all presets, for `--all`;
- the exit status.

The preset values are made up to show one thing each. The verifier is no second opinion either: it uses the advisor, so a mistake in the advisor's
model is in both. The complete list is under [model limits](../feedback-margin-advisor.md#model-limits).

## A checklist for tonight

1. Measure D0, D1, D2 and Ds. Look up the pattern of the microphone.
2. Run the verifier with **your** values and the room.
3. `FAIL`? Keep the microphone muted until the geometry is better.
4. Microphone to the mouth, unused ones closed, loudspeaker into the null. Run it again.
5. Amplifiers down, gain at zero, a hand on the mute.
6. Raise it slowly, with people in the room and the door as it will be.
7. Walk to the worst place with the microphone. Still quiet? Mark that knob position.
8. No more than a few notches, and only for tones that you heard.

## Run the tests

```sh
python3 -m unittest discover -s examples/feedback-margin -p 'test_*.py'
```

They test the script: presets, options, limits, refusals, and that every figure is that of the advisor. They prove nothing about your garage. The links and
anchors of this page are checked with all others:

```sh
python3 -m unittest tests/docs_links.py
```

## Where next

- [Feedback margin advisor](../feedback-margin-advisor.md): the reference, with every formula, and the same functions from Python
- [Speech clarity and workshop PA](speech-clarity-and-workshop-pa-guide.md): whether the voice can be understood once it is loud enough
- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the levels from the source to the amplifier
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md): the check of a whole configuration before you load it
- [Safety invariants](safety-invariants.md): every hard limit, and whether it is live or only advice
- [Hearing safety and noise dose](hearing-safety-and-noise-dose-guide.md): how loud and how long, tools included
- [DIY acoustic panels](diy-acoustic-panels.md): less reverberation, and so a longer critical distance
- [SBIR and workbench reflections](sbir-and-workbench-reflection-guide.md): what a hard surface next to a microphone or loudspeaker does
- [Outdoor patio and 70 V](outdoor-patio-and-70v-guide.md): loudspeakers and neighbors outside
- [Speaker mounting safety](speaker-mounting-and-vibration-safety.md): before a loudspeaker goes up on a wall or a ceiling
