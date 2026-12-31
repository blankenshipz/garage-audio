# Feedback margin advisor

Turn up a microphone near a loudspeaker and at some point it howls. This advisor calculates how far away that point is for one layout: whether
the PA can be loud enough for the farthest listener, how much margin is left, and which change helps most. The code is in
`garage_audio/feedback_margin_advisor.py` (standard library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no file or device, does not use the network, plays nothing, writes nothing and applies nothing. Every report is
marked `"applied": false` and `"live_sound_changed": false`.

**It is an estimate from the values you type in, not a sound check.** A `PASS` is no promise that nothing rings. Read the
[model limits](#model-limits) too.

**A howl can damage hearing and tweeters within seconds.** Raise the microphone gain slowly from zero, keep a hand on the mute, and keep ears
away from the loudspeakers.

## When to use it

| Where | Typical trouble | What to look at |
|---|---|---|
| Garage PA | One speaker, one microphone, hard walls | The [room](#the-room): beyond the critical distance, moving the speaker does not help |
| Workshop announcements | A microphone far from the mouth, a PA turned up over the tools | Ds, the distance from mouth to microphone |
| Band rehearsal | Many open microphones and monitors close to them | [NOM](#open-microphones) and the [null](#polar-patterns) |
| Karaoke | Singers walk in front of the speakers | D1 and the angle, for the worst place they can reach |
| Talkback | A microphone on the desk that is open all the time | A push-to-talk switch, then Ds |

Other pages look at the same setup from another side:

- The [speech clarity advisor](speech-clarity-advisor.md) says whether the voice can be understood once it is loud enough.
- [Gain staging](gain-staging.md) and the [limiter advisor](limiter-advisor.md) cover the levels in the chain.
- The [hearing safety advisor](hearing-safety-advisor.md) covers how loud and how long.

## Quickstart

Run every command from the root of the checkout. Measure four distances: **D0** from the talker to the farthest listener, **D1** from the
loudspeaker to the microphone, **D2** from the loudspeaker to the farthest listener and **Ds** from the talker's mouth to the microphone. This
is the preset for announcements into a handheld microphone:

```sh
python3 -m garage_audio.feedback_margin_advisor --preset close-cardioid-workshop-pa-pass; echo "exit $?"
```

```text
Gain before feedback: PASS
  Distances          D0 8 m, D1 4 m, D2 5 m, Ds 0.05 m, EAD 1.2 m
  Microphone         cardioid, loudspeaker at 170 degrees, 5.4 dB rejection, 1 open
  Free field         PAG 48.1 dB, NAG 16.5 dB, headroom 31.6 dB, actual FSM 37.6 dB
  Critical distance  1.79 m
  With the room      PAG 30.0 dB, NAG 4.9 dB, headroom 25.1 dB, actual FSM 31.1 dB
  Hpf                ButterworthHighpass 100 Hz, order 4
  Limiter            -6 dBFS
Checks:
  [PASS] FEEDBACK_MARGIN_OK: The feedback stability margin is 31.1 dB, for 6 dB wanted (PAG 30.0 dB, NAG 4.9 dB).
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 8 m needs 4.9 dB of gain to hear the talker as from 1.2 m.
  [PASS] ROOM_LOWERS_MARGIN: The microphone is 4 m from the loudspeaker, beyond the critical distance of 1.79 m, and 17 % of that sound arrives directly. A larger distance between them brings at most 0.2 dB more. The room takes 6.5 dB from the free-field margin of 37.6 dB.
Equalizer:
  - Notches cannot replace geometry. Move the microphone and the loudspeaker first.
  - Too many notches destroy the tone and the clarity of the voice: use at most 3 to 5, only at frequencies that really ring, and never boost.
  - A limiter does not stop feedback. It only keeps a howl from getting louder, to protect ears and tweeters.
  - No filter is counted in the margin.
Assumptions:
  - All open microphones have the same gain, pattern and distances; the talker speaks into the front of one.
  - The loop has a flat frequency response. A peak in a loudspeaker, microphone or room takes that much margin away.
  - The loudspeaker sends as much sound toward the microphone as toward the listener. One that points away from the microphone is better than this.
  - One critical distance, the one of the loudspeaker, is used for all paths, also those of the talker.
  - The reverberant field is diffuse; a small or half-open garage has single strong reflections instead.
Read-only: nothing was changed. This is an estimate from stated values and does not replace a careful sound check. Raise the microphone gain slowly from zero, keep a hand on the mute, and keep ears away from the loudspeakers: a howl can damage hearing and tweeters within seconds.
exit 0
```

From here on, the sections `Equalizer` and `Assumptions` and the safety note at the end of the output are left out. They are the same each time,
apart from one more warning for [more than 3 notches](#cut-only-filters).

Margins and headroom are printed rounded **down**, so that 5.97 dB does not look like the 6 dB it misses. The JSON report has six decimals.

## Presets

| Preset | Setup | Status |
|---|---|---|
| `close-cardioid-workshop-pa-pass` | Workshop announcements into a handheld cardioid at 5 cm, with the speaker behind it | `PASS` |
| `podium-mic-live-garage-warn` | Two podium microphones at 50 cm in a live concrete garage, far beyond the critical distance | `WARN` |
| `omni-mic-behind-speaker-fail` | An omni microphone at 40 cm, one metre behind the PA speaker, without a null to use | `FAIL` |
| `band-four-open-mics-warn` | Band rehearsal with four open cardioid microphones and the speakers at the side | `WARN` |
| `karaoke-close-to-speaker-fail` | Two karaoke singers who stand in front of the speaker and point the microphones at it | `FAIL` |
| `treated-rehearsal-supercardioid-pass` | A treated rehearsal room with the monitor in the null of a supercardioid vocal microphone | `PASS` |

```sh
python3 -m garage_audio.feedback_margin_advisor --list-presets; echo "exit $?"
```

```text
Presets:
  close-cardioid-workshop-pa-pass       workshop announcements into a handheld cardioid at 5 cm, with the speaker behind it
  podium-mic-live-garage-warn           two podium microphones at 50 cm in a live concrete garage, far beyond the critical distance
  omni-mic-behind-speaker-fail          an omni microphone at 40 cm, one metre behind the PA speaker, without a null to use
  band-four-open-mics-warn              band rehearsal with four open cardioid microphones and the speakers at the side
  karaoke-close-to-speaker-fail         two karaoke singers who stand in front of the speaker and point the microphones at it
  treated-rehearsal-supercardioid-pass  a treated rehearsal room with the monitor in the null of a supercardioid vocal microphone
exit 0
```

With `--json`, `--list-presets` prints the values too. Every other option replaces a value of the preset. `--dc-m` replaces its whole room, a
volume replaces the dimensions and the other way round.

### Beyond the critical distance

```sh
python3 -m garage_audio.feedback_margin_advisor --preset podium-mic-live-garage-warn; echo "exit $?"
```

```text
Gain before feedback: WARN
  Distances          D0 7 m, D1 4 m, D2 4 m, Ds 0.5 m, EAD 1.2 m
  Microphone         cardioid, loudspeaker at 120 degrees, 4.9 dB rejection, 2 open
  Free field         PAG 25.9 dB, NAG 15.3 dB, headroom 10.5 dB, actual FSM 16.5 dB
  Critical distance  0.70 m
  With the room      PAG -0.6 dB, NAG 1.2 dB, headroom -1.9 dB, actual FSM 4.1 dB
  Hpf                ButterworthHighpass 100 Hz, order 4
  Limiter            -6 dBFS
Checks:
  [WARN] RINGING_RISK: The feedback stability margin is 4.1 dB, for 6 dB wanted (PAG -0.6 dB, NAG 1.2 dB). Voices can ring, and any added gain or an opened microphone can start a howl.
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 7 m needs 1.2 dB of gain to hear the talker as from 1.2 m.
  [PASS] ROOM_LOWERS_MARGIN: The microphone is 4 m from the loudspeaker, beyond the critical distance of 0.70 m, and 3 % of that sound arrives directly. A larger distance between them brings at most 0.0 dB more. The room takes 12.4 dB from the free-field margin of 16.5 dB.
Recommendations:
  - Find 1.9 dB more margin by geometry before you use notches. The largest single gain here is 5.5 dB, from move mic closer.
  - Move the microphone closer to the talker: 25.0 instead of 50.0 cm brings +5.5 dB. 39.4 cm or less reaches the wanted margin alone.
  - Mute or gate the unused microphones: 1 instead of 2 open brings +3.0 dB. At most 1 open reaches the wanted margin alone.
  - Absorb the reverberation: an RT60 of 1.00 instead of 2.00 s raises the critical distance from 0.70 to 0.99 m and brings +1.8 dB. An RT60 of 0.99 s reaches the wanted margin alone.
exit 0
```

In the open the same layout would have 16.5 dB. The room takes most of it: at 4 m only 3 % of the loudspeaker's sound at the
microphone comes straight from it, so neither the angle nor more distance helps. A closer microphone does.

### No null to use

```sh
python3 -m garage_audio.feedback_margin_advisor --preset omni-mic-behind-speaker-fail; echo "exit $?"
```

```text
Gain before feedback: FAIL
  Distances          D0 7 m, D1 1 m, D2 6 m, Ds 0.4 m, EAD 1.2 m
  Microphone         omni, loudspeaker at 0 degrees, 0.0 dB rejection, 1 open
  Free field         PAG 3.3 dB, NAG 15.3 dB, headroom -12.1 dB, actual FSM -6.1 dB
  Hpf                ButterworthHighpass 100 Hz, order 4
  Limiter            -6 dBFS
Checks:
  [FAIL] FEEDBACK_IMMINENT: The feedback stability margin is -6.1 dB, for 6 dB wanted (PAG 3.3 dB, NAG 15.3 dB), less than the 3 dB it takes. The PA will howl at the level that is needed.
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 7 m needs 15.3 dB of gain to hear the talker as from 1.2 m.
Not judged:
  - room: no critical distance or RT60 is given, so this is the free field. A live garage can have much less margin.
Recommendations:
  - Keep the microphone muted, or the PA 12.1 dB below the needed level, until the geometry is better. The largest single gain here is 12.0 dB, from use directional mic.
  - An omni has no null. A cardioid with the loudspeaker straight behind it, at 180 degrees, brings +12.0 dB. That alone does not reach the wanted margin.
  - Move the microphone closer to the talker: 20.0 instead of 40.0 cm brings +6.0 dB. 10.0 cm or less reaches the wanted margin alone.
  - Move the loudspeaker away from the microphone, without moving it away from the listener: 2.0 instead of 1.0 m brings +6.0 dB. 4.0 m or more reaches the wanted margin alone.
exit 1
```

A cardioid alone just misses the 6 dB. Together with half the distance to the mouth it passes:

```sh
python3 -m garage_audio.feedback_margin_advisor --preset omni-mic-behind-speaker-fail --polar-pattern cardioid --speaker-angle-deg 180 --ds-m 0.2; echo "exit $?"
```

```text
Gain before feedback: PASS
  Distances          D0 7 m, D1 1 m, D2 6 m, Ds 0.2 m, EAD 1.2 m
  Microphone         cardioid, loudspeaker at 180 degrees, 12.0 dB rejection, 1 open
  Free field         PAG 21.3 dB, NAG 15.3 dB, headroom 6.0 dB, actual FSM 12.0 dB
  Hpf                ButterworthHighpass 100 Hz, order 4
  Limiter            -6 dBFS
Checks:
  [PASS] FEEDBACK_MARGIN_OK: The feedback stability margin is 12.0 dB, for 6 dB wanted (PAG 21.3 dB, NAG 15.3 dB).
  [PASS] REINFORCEMENT_NEEDED: The farthest listener at 7 m needs 15.3 dB of gain to hear the talker as from 1.2 m.
Not judged:
  - room: no critical distance or RT60 is given, so this is the free field. A live garage can have much less margin.
exit 0
```

### JSON

`--json` prints the whole [report](#report). This shows its key figures and filters, with one notch at a frequency that rang in a sound check:

```sh
python3 -m garage_audio.feedback_margin_advisor --preset band-four-open-mics-warn --notch 2500:14:-4 --json | python3 -c 'import json, sys; report = json.load(sys.stdin); print(json.dumps({**{key: report[key] for key in ("status", "judged_on", "pag_db", "nag_db", "headroom_db", "actual_fsm_db", "effective_polar_rejection_db")}, "first_option": report["options"][0], "camilladsp_filters": report["eq"]["camilladsp_filters"]}, indent=2))'
```

```json
{
  "status": "WARN",
  "judged_on": "reverberant",
  "pag_db": 2.916899,
  "nag_db": 4.310283,
  "headroom_db": -1.393384,
  "actual_fsm_db": 4.606616,
  "effective_polar_rejection_db": 5.4296,
  "first_option": {
    "action": "mute_unused_mics",
    "parameter": "nom",
    "current": 4,
    "proposed": 1,
    "gain_db": 6.0206,
    "resulting_fsm_db": 10.627216,
    "max_gain_db": 6.0206,
    "value_for_target": 2,
    "message": "Mute or gate the unused microphones: 1 instead of 4 open brings +6.0 dB. At most 2 open reaches the wanted margin alone."
  },
  "camilladsp_filters": {
    "feedback_hpf": {
      "type": "BiquadCombo",
      "parameters": {
        "type": "ButterworthHighpass",
        "freq": 100.0,
        "order": 4
      }
    },
    "feedback_notch_1": {
      "type": "Biquad",
      "parameters": {
        "type": "Peaking",
        "freq": 2500.0,
        "q": 14.0,
        "gain": -4.0
      }
    },
    "feedback_limiter": {
      "type": "Limiter",
      "parameters": {
        "clip_limit": -6.0,
        "soft_clip": false
      }
    }
  }
}
```

`camilladsp_filters` is a proposal and is never applied.

### A refused value

```sh
python3 -m garage_audio.feedback_margin_advisor --d0-m 8 --d1-m 4 --d2-m 5 --ds-m 0.5 --notch 2500:14:3; echo "exit $?"
```

```text
error: notches[0]: gain_db must be a finite number from -12 to 0
exit 2
```

### From Python

```python
from garage_audio.feedback_margin_advisor import audit_feedback_margin

report = audit_feedback_margin(d0_m=8, d1_m=4, d2_m=5, ds_m=0.3, polar_pattern='cardioid', speaker_angle_deg=180,
                               room_volume_m3=120, rt60_s=1.2, speaker_q=5)
print(report.status, round(report.judged.actual_fsm_db, 1), round(report.room.critical_distance_m, 2))
```

```text
PASS 14.3 1.27
```

An invalid value raises `FeedbackMarginAdvisorError`, a `ValueError` with `code` and `message`. `report.to_dict()` is the JSON report.

## Options

The four distances are required, from the options or a preset. The Python names are the same with underscores, for example `d0_m`; `--notch` is
the list `notches` there.

| Option | Range | Meaning |
|---|---|---|
| `--preset` | [see above](#presets) | Start from these values |
| `--d0-m`, `--d1-m`, `--d2-m` | 0.05 to 200 m | Talker to listener, loudspeaker to microphone, loudspeaker to listener |
| `--ds-m` | 0.005 to 50 m | Talker to microphone |
| `--ead-m` | 0.1 to 50 m, default 1.2 | Equivalent acoustic distance: the listener should hear the talker as from here |
| `--nom` | 1 to 128, default 1 | Number of open microphones |
| `--fsm-db` | 0 to 20 dB, default 6 | Wanted feedback stability margin |
| `--polar-pattern` | [see below](#polar-patterns) | Default `omni`, which rejects nothing |
| `--speaker-angle-deg` | 0 to 180 degrees, default 0 | Loudspeaker off the front of the microphone. 180 is straight behind it |
| `--rt60-s` | 0.05 to 20 s | Reverberation time. Only together with a volume or the dimensions |
| `--room-volume-m3` | 1 to 100000 m³ | Volume, **instead of** the dimensions |
| `--room-l-m`, `--room-w-m`, `--room-h-m` | 0.5 to 200 m | Dimensions, all three |
| `--speaker-q` | 0.1 to 100, default 2 | Directivity factor of the loudspeaker |
| `--speaker` | `bookshelf_wide`, `in_ceiling`, `coaxial_monitor`, `horn_pa` | Q of 2, 3.5, 5.5 or 12, **instead of** `--speaker-q` |
| `--dc-m` | 0.001 to 1000 m | Critical distance, **instead of** all values of the room |
| `--hpf-hz`, `--hpf-order`, `--hpf-type` | 80 to 120 Hz, 2 or 4, `butterworth` or `linkwitz_riley` | [Vocal high-pass](#cut-only-filters), default 100 Hz, 4, `butterworth` |
| `--notch` | `FREQ[:Q[:GAIN]]`, up to 5 times | A ringing frequency to cut, default Q 14 and -6 dB |
| `--limiter-dbfs` | -12.0 to -0.1 dBFS, default -6 | Limiter ceiling of the proposal |
| `--json` | | Print JSON |
| `--list-presets` | | Print the presets and exit |

`--dc-m` together with a stated volume, dimension, RT60 or Q is refused as a conflict, and so is a volume together with dimensions. An
incomplete room is refused too. A missing Q counts as 2, and `not_judged` says so. Without any room the free field is judged, which is
listed there too.

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

## Formulas

### PAG, NAG and FSM

After Boner and Davis, for the free field:

```text
PAG        = 20 log10(D0 * D1 / (Ds * D2)) - 10 log10(NOM) - FSM + polar rejection
NAG        = 20 log10(D0 / EAD)
headroom   = PAG - NAG
actual FSM = PAG at an FSM of 0 dB - NAG = headroom + wanted FSM
```

- **PAG**, the potential acoustic gain, is what the system can give with the wanted margin still in hand.
- **NAG**, the needed acoustic gain, makes the farthest listener hear the talker as loud as from the EAD.
- **FSM**, the feedback stability margin, is the distance to the howl at the level that is needed.

By hand, with 8, 4, 5 and 0.5 m and one omni: PAG = 16.1 dB, NAG = 16.5 dB, actual FSM = 5.6 dB.

D0 is in both PAG and NAG and cancels out: a listener farther from the *talker* changes nothing, but one farther from the *loudspeaker* does,
through D2. At a D0 of the EAD or less, NAG is 0 dB or less. The report then says that no reinforcement is needed, whatever the margin is.

| Actual FSM | Status | What it is like |
|---|---|---|
| Below 3 dB | `FAIL` | Rings, and howls at 0 dB. A lower wanted FSM does not change this verdict |
| 3 dB up to the wanted FSM | `WARN` | Voices can ring; one more open microphone can start a howl |
| The wanted FSM (6 dB) or more | `PASS` | Stable, as far as the model goes |

With a wanted FSM of 3 dB or less nothing warns, and below 3 dB a report can `FAIL` although the headroom is positive.

### Polar patterns

```text
response = |A + (1 - A) * cos(angle)|
```

| Pattern | A | Null | Ideal at 90° | Ideal at 180° | Diffuse sound |
|---|---|---|---|---|---|
| `omni` | 1 | none | 0 dB | 0 dB | 0 dB |
| `cardioid` | 0.5 | 180° | -6.0 dB | null | -4.8 dB |
| `supercardioid` | 0.366 | 125° | -8.7 dB | -11.4 dB | -5.7 dB |
| `hypercardioid` | 0.25 | 109° | -12.0 dB | -6.0 dB | -6.0 dB |
| `figure8` | 0 | 90° | null | 0 dB | -4.8 dB |

- **Straight behind is the best place only for a cardioid.** A supercardioid and a hypercardioid have a lobe there, and a figure-8 hears the back
  as well as the front. Put the speaker at their null angle.
- **At most 12 dB of rejection count**, however deep the ideal null is. Real nulls are narrow, move with the frequency and fill up when a hand
  covers the grille, and a howl starts at the worst frequency.

### The room

Direct sound falls with the distance, reverberation hardly does. At the critical distance both are equally loud (Hopkins and Stryker):

```text
Dc    = 0.057 * sqrt(Q * V / RT60)              V in m³, RT60 in s
d_eff = 1 / sqrt(1 / d^2 + 1 / Dc^2)
```

Every distance, and the EAD, is replaced by `d_eff`, which never exceeds Dc. With a Dc of 1 m:

| Distance | 0.1 m | 0.5 m | 1 m | 2 m | 4 m | 8 m |
|---|---|---|---|---|---|---|
| `d_eff` | 0.10 m | 0.45 m | 0.71 m | 0.89 m | 0.97 m | 0.99 m |

So beyond Dc it brings almost nothing to move the loudspeaker away. NAG shrinks too, because the reverberation helps to carry the talker to the
listener. PAG usually shrinks more. If D2 is longer than D1, the room can also **raise** the margin; the report says so, and this level costs
clarity.

**The angle works only on direct sound.** Reverberation reaches the microphone from all sides, and there the pattern has only its random energy
efficiency REE:

```text
REE         = A^2 + (1 - A)^2 / 3
p           = Dc^2 / (Dc^2 + D1^2)               the direct part at the microphone
rejection   = -10 log10(p * 10^(-r / 10) + (1 - p) * REE)          r: rejection at this angle, at most 12 dB
talker loss = 10 log10((1 / Ds^2 + 1 / Dc^2) / (1 / Ds^2 + REE / Dc^2))
```

What is left of the 12 dB in the null:

| D1 / Dc | 0.25 | 0.5 | 1 | 2 | 4 |
|---|---|---|---|---|---|
| `cardioid` | 11.0 dB | 9.3 dB | 7.0 dB | 5.5 dB | 5.0 dB |
| `supercardioid` | 11.2 dB | 9.8 dB | 7.8 dB | 6.4 dB | 5.9 dB |
| `hypercardioid` | 11.3 dB | 10.0 dB | 8.1 dB | 6.7 dB | 6.2 dB |
| `figure8` | 11.0 dB | 9.3 dB | 7.0 dB | 5.5 dB | 5.0 dB |

The talker loss is the same effect for the wanted voice: the reverberation *of the talker* is rejected as well, and `PAG` in the report is that
much lower. It is 0.01 dB for a cardioid at 5 cm with a Dc of 1 m, but 0.6 dB at 50 cm and 1.8 dB at 1 m.

### Open microphones

Every open microphone adds its own way around the loop. `NOM` costs `10 log10(NOM)`:

| Open | 1 | 2 | 3 | 4 | 8 |
|---|---|---|---|---|---|
| Loss | 0.0 dB | 3.0 dB | 4.8 dB | 6.0 dB | 9.0 dB |

## What to change

Work from the top. The gains are for one change with everything else kept, so **they do not simply add up**. The live garage is the podium preset
with a Dc of 0.70 m; for the angle its speaker starts in front of the microphone, at 0°.

| Change | Free field | Live garage |
|---|---|---|
| Halve Ds, 50 to 25 cm | +6.0 dB | +5.5 dB |
| Ds from 50 to 5 cm | +20.0 dB | +19.3 dB |
| One open microphone instead of two | +3.0 dB | +3.0 dB |
| Cardioid null instead of front, 0° to 180° | +12.0 dB | +0.4 dB |
| Twice D1, 4 to 8 m | +6.0 dB | +0.0 dB |
| Halve D2, 4 to 2 m | +6.0 dB | +0.4 dB |
| Half the RT60, 2 to 1 s | none | +1.8 dB |

1. **Get the microphone to the mouth.** It brings the most, works in a live room too and is free. For a target, the advisor gives the Ds that
   alone brings the wanted margin.
2. **Mute what nobody uses**, with switches, a gate or an automixer. Talkback belongs on a push-to-talk switch.
3. **Put the loudspeaker into the null**, in front of the microphone line and pointing at the listeners. Do not cup the grille.
4. **Move the loudspeaker away from the microphone, but not from the listener.** The report says how much the critical distance leaves of it.
   Secure stands against falling and keep them clear of the garage door.
5. **Absorb the reverberation** if the microphone is beyond Dc. Half the RT60 raises Dc by a factor of 1.41. See
   [how to build panels](guides/diy-acoustic-panels.md), and keep absorbers away from sparks and heaters.
6. **Lower the level**, or put a second, quieter loudspeaker near the far listeners.

An option is left out if it brings less than 0.05 dB or if its proposal is not practical: Ds below 2.5 cm, D1 above 30 m or an RT60 below 0.2 s.

## Cut-only filters

**No filter counts toward the margin.** The proposal for the microphone channel, and only for that one, is:

| Filter | Range | Why |
|---|---|---|
| High-pass | 80 to 120 Hz, 2nd or 4th order, Butterworth or Linkwitz-Riley | Takes away rumble, handling noise and boom that a voice does not need |
| Notches | At most 5, Q 10 to 16, -12 to 0 dB, 100 Hz to 12 kHz | A narrow cut at a frequency that really rings |
| Limiter | -12.0 to -0.1 dBFS | Keeps a howl from getting louder. It does not stop it |

- **The advisor never makes up a notch.** It has no way to know what rings. Find the frequencies in a sound check: at a low level with hearing
  protection on, raise the gain slowly until one tone begins to ring, turn down again, and read it from an analyzer.
- **Notches are not a cure.** Each one takes something out of the voice, and the ringing frequency moves when the microphone or a person moves.
  Up to 3 is normal. With 4 or 5 the report warns that the geometry is the real problem, and a 6th is refused.
- **Two notches less than 5 % apart are refused**, because together they make one that is deeper than the limit of 12 dB.
- **Never boost.** A boost at any frequency takes that much margin away there.

Four notches bring the additional warning:

```sh
python3 -m garage_audio.feedback_margin_advisor --preset band-four-open-mics-warn --notch 630 --notch 1250 --notch 2500 --notch 4000:12:-3 --json | python3 -c 'import json, sys; print(*json.load(sys.stdin)["eq"]["warnings"], sep="\n")'
```

```text
4 notches are many: with more than 3, the geometry is the real problem.
Notches cannot replace geometry. Move the microphone and the loudspeaker first.
Too many notches destroy the tone and the clarity of the voice: use at most 3 to 5, only at frequencies that really ring, and never boost.
A limiter does not stop feedback. It only keeps a howl from getting louder, to protect ears and tweeters.
No filter is counted in the margin.
```

Every proposal passes `assert_cut_only()`. It refuses any gain above 0 dB, a value that is not finite, another type of filter, an unknown
parameter, a Q or frequency out of range, a second high-pass and a missing or unsafe limiter. This is the cut-only rule of the whole project: see
[safety invariants](guides/safety-invariants.md) and
[what to do instead of a boost](guides/rew-and-autoeq-interop.md#what-to-do-instead-of-a-boost).

## Report

| Field | Content |
|---|---|
| `status`, `ok` | The verdict on the actual FSM; `ok` is false only for `FAIL` |
| `inputs`, `preset` | The values used. Given again, `inputs` lead to the same judgement |
| `judged_on` | `reverberant` if a room is given, else `free_field` |
| `pag_db`, `nag_db`, `headroom_db`, `actual_fsm_db`, ... | The judged figures |
| `free_field`, `reverberant` | Both budgets with effective distances, `nom_loss_db` and `talker_diffuse_loss_db`; `reverberant` is `null` without a room |
| `microphone`, `room` | Ideal and counted rejection, null and REE; Dc, direct part and `reverberant_limited` |
| `options` | Each change with `gain_db`, `max_gain_db` and `value_for_target`, the largest gain first |
| `eq` | `camilladsp_filters` and `warnings` |
| `findings` | `code`, `category`, `severity`, `message` and `recommendation` of each check |
| `recommendations`, `warnings`, `violations` | The same as lists of texts |
| `not_judged` | What was not given or cannot be right, such as distances that do not fit together. **It never counts as passed** |
| `assumptions`, `safety_note` | What the model takes for granted |

## Model limits

**One number for all frequencies.** The loop is taken as flat. A real one has peaks of loudspeaker, microphone and room, and it howls at the
highest. Each peak takes its height away from the margin, which is why 6 dB are wanted and not 0.

**The reverberant field is diffuse.** Hopkins and Stryker assume sound that is equally loud everywhere and comes from all sides. A small garage
with bare parallel walls, or one with an open door, is not like that: a single reflection from a steel door can aim the loudspeaker right at the
front of the microphone. The critical distance is then only a rough guide.

**No room modes.** Below roughly 200 Hz, single resonances decide in a garage. A microphone or loudspeaker at a pressure maximum of a mode can ring
there with much less margin. See [room acoustics](room-acoustics.md).

**No loudspeaker directivity or lobing.** The loudspeaker is taken to send as much sound to the microphone as to the listener. One that points
away from the microphone does better, mostly in the treble. Off its axis a two-way box also has lobes and dips around its crossover, which are not
modeled. `--speaker-q` only changes the critical distance, and the same one is used for the talker.

**No proximity effect.** A directional microphone at a few centimetres boosts the bass by many dB. That can boom and ring in the bass although the
margin passes. The high-pass helps; the model does not see it. An omni does not have this effect.

**Polar patterns are ideal.** Real ones differ between samples and with the frequency: most become wide in the bass and narrow in the treble. A
hand around the grille turns a cardioid nearly into an omni. The 12 dB limit covers part of this, not all.

**No phase and no comb filters.** Energies are added, not waves. Whether the loop really howls depends on the phase at each frequency, and a
reflection from a lectern or a second open microphone makes a comb with peaks of up to 6 dB. The
[SBIR and reflection advisor](sbir-reflection-advisor.md) shows how such combs come about.

**All open microphones are alike.** They have the same gain, pattern and distances. Audit the worst one, usually the one next to a loudspeaker, and
count all of them in `--nom`. The same goes for loudspeakers: only one is judged, and a second one that reaches the microphone takes more margin.

**Point sources and still people.** Distances of a few centimetres to a mouth, or a D1 as small as the loudspeaker itself, are outside of what the
distance law describes. Singers move: judge the worst place, not the usual one.

**A sound check decides.** Use the advisor to choose where to start, then raise the gain slowly in the real room, with people in it and the garage
door as it will be. [Measure, improve, verify](guides/measure-improve-verify.md) shows the way through Garage Audio.
