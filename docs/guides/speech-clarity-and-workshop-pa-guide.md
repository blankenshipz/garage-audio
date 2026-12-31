# Speech clarity and workshop PA guide

How to follow a podcast at the workbench, a call across the shop or talk radio over music in a garage that is hard, loud, or both. A small
script judges your room, speaker, distance and noise before you buy or hang anything, and shows which change helps most.

> **The one rule: never use a speaker to drown out a tool.** Make the noise quieter, come closer or pause the machine. From 85 dBA of
> speech at the listener, room included, more level is no longer the answer.

> **Status:** every figure on this page is **calculated from stated values**. Nothing was built, played or measured for it, and the STI is a
> proxy, not a certified measurement. Never use any of this for alarm or evacuation systems.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Understand the numbers | [What decides whether you understand](#what-decides-whether-you-understand) |
| Listen to podcasts at the bench | [Podcasts at the workbench](#podcasts-at-the-workbench) |
| Make announcements over machines | [Announcements over a compressor](#announcements-over-a-compressor) |
| Rescue a garage that turns speech to mush | [The bare concrete garage](#the-bare-concrete-garage) |
| Put talk over music | [Talk radio over music](#talk-radio-over-music) |
| Set the EQ and the limiter | [Voice EQ, cuts only](#voice-eq-cuts-only) |
| Protect ears | [Safety](#safety) |
| Know what the numbers leave out | [What this does not tell you](#what-this-does-not-tell-you) |

Files: [`plan_workshop_pa.py`](../../examples/speech-clarity/plan_workshop_pa.py), standard library only, and [its
tests](../../examples/speech-clarity/test_workshop_pa.py). The script plays nothing, uses no network, writes no file and applies nothing. It
leaves every judgement to the [speech clarity advisor](../speech-clarity-advisor.md), which has all formulas, limits and fields.

## The short version

1. **Find out which problem you have.** Mush with the machines off is the room. Clear speech that vanishes when a machine starts is the noise.
2. **Bring the speaker to the listener.** A small one at 1 m beats a big one at 10 m, and it can play more quietly.
3. **Bring the RT60 down to about 0.6 s.** Above roughly 0.95 s, no level and no silence gets the judged STI to `good`.
4. **Get speech 10 to 15 dB above the noise**, first by lowering the noise.
5. **Stay below 85 dBA in total at the listener.** The room counts too. If the target needs more, quieten or pause the machine.
6. **EQ last, with cuts only.** It tidies a voice. It does not shorten the reverberation.

## Quick start

Run every command from the root of the checkout. `... (trimmed)` marks lines left out of an excerpt; all other lines are as printed.

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --list-presets
```

```text
podcast-workbench        Podcasts at the workbench of a quiet, treated garage, from near speakers (default)
noisy-shop-pa            Shop announcements from a PA horn while an air compressor or a saw runs
reverberant-garage-fail  What to avoid: a bare concrete and drywall garage with a listener at the far end
voice-ducking-music      Talk radio or a podcast over background music, which counts as the noise
```

Without a preset you get `podcast-workbench`. This is the whole output:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py
```

```text
Workshop PA Plan: podcast-workbench
Podcasts at the workbench of a quiet, treated garage, from near speakers
Example values: replace them with your own.

Judged:
  Room                    64.8 m^3, RT60 0.4 s
  Speaker                 coaxial_monitor, Q 5.5, 1 m from the listener
  Noise                   quiet_garage, 35 dBA at the listener
  Target                  speech 15 dB above the noise, mode podcast

Key numbers:
  STI (proxy)             0.777, excellent
  STI with direct sound   0.887, excellent (not judged)
  D50                     95.4 %
  Critical distance       1.70 m
  Direct to reverberant   +4.6 dB
  Speech at the listener  65.0 dBA, SNR +30.0 dB
  Total at the listener   66.3 dBA (direct + reverberant)
  Level for the target    50.0 dBA at the listener, 50.0 dBA at 1 m

Checks:
  [PASS] intelligibility: The estimated STI is 0.777, rated excellent.
  [PASS] signal_to_noise: The speech is 30.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 50.0 dBA at the listener.
  [PASS] early_energy: 95.4 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.

Voice EQ, which only cuts:
  speech_highpass: Highpass 80 Hz, Q 0.7071
  - Use this for speech only and take it out again for music.
  - With a subwoofer, put the high-pass before the crossover, so that it also covers the subwoofer.
  - Keep any higher high-pass that protects a speaker.

What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          PASS    0.777  excellent        0.887     95.4     +4.6    +30.0
  horn speaker        PASS    0.777  excellent        0.938     97.6     +8.0    +30.0
  distance 0.5 m      PASS    0.778  excellent        0.973     98.6    +10.6    +36.0

Notes:
  - The values of the preset are examples. Replace them with your own, and measure the RT60 and the noise.
  - The STI is a proxy from one RT60 and one SNR, and no certified IEC 60268-16 measurement.
  - A diffuse sound field is assumed. A small, very dry or half-open garage does not have one.
  - Q is for a listener on the axis of the speaker. Off the axis there is less direct sound.
  - The noise is one steady level. Music, ducking, bangs and a noise that comes and goes are not modelled.
  - Not for alarm or evacuation systems. Those need certified equipment and a qualified designer.
  - The speech level and the SNR at the listener are calculated from direct sound only. The total adds the reverberant field of the room, and it is the one that is judged for loudness.

Safety: Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
Result: PASS
```

Read it from the bottom: the result, then the check that caused it, then the what-if table, which changes **one value at a time**.

The four presets are made-up situations. These are their real results:

| Preset | Status | Exit | STI, judged | With direct | D50 | Critical distance | DRR | Speech | Total | SNR |
|---|---|---|---|---|---|---|---|---|---|---|
| `podcast-workbench` | `PASS` | 0 | 0.777, excellent | 0.887 | 95.4 % | 1.70 m | +4.6 dB | 65.0 dBA | 66.3 dBA | +30.0 dB |
| `noisy-shop-pa` | `WARN` | 0 | 0.502, fair | 0.607 | 83.7 % | 4.08 m | +2.7 dB | 88.5 dBA | 90.3 dBA | +6.5 dB |
| `reverberant-garage-fail` | `FAIL` | 1 | 0.289, bad | 0.289 | 18.3 % | 0.74 m | -22.6 dB | 55.0 dBA | 77.7 dBA | +7.0 dB |
| `voice-ducking-music` | `WARN` | 0 | 0.599, fair | 0.614 | 76.0 % | 1.13 m | -5.0 dB | 69.0 dBA | 75.2 dBA | +9.0 dB |

"With direct" is the [STI with direct sound](#sti-how-much-of-the-voice-survives), which is reported but not judged.
"Speech" is the direct sound, and "Total" adds the reverberation; [the total is judged for loudness](#total-level-what-your-ears-get).
**A `WARN` also exits with 0**, so a script that has to stop on warnings must read `status` from the [JSON](#json-for-scripts).

### Your own garage

Start from the nearest preset and replace its values. You need four:

| Value | How to get it | Option |
|---|---|---|
| Size | Tape measure | `--length`, `--width`, `--height`, or `--volume` |
| RT60 | [Measure the room decay](../room-decay.md), or [estimate it from the dimensions](../room-decay.md#estimate-from-the-room-dimensions) | `--rt60` |
| Distance | From the speaker to the **ears**, at the worst place you care about | `--distance` |
| Noise | A sound level meter at the ears, dBA, with the usual machines running | `--ambient` |

Then state the speech: `--speech-level-1m` for the level 1 m in front of the speaker, or `--speech-spl` if you measured it at the listener,
room included. **A guessed RT60 or noise level gives a guessed answer.**

## What decides whether you understand

Three things blur a voice in a garage: too little direct sound, too much reverberation, and too much noise. Each has its own number.

### Critical distance and DRR: speaker against room

You hear every speaker twice, once straight and once as the reverberation it leaves in the room. The straight part gets weaker as you walk
away. The reverberation is roughly the same everywhere. Where the two are equally loud is the **critical distance**:

```text
d_c = 0.057 * sqrt(Q * V / RT60)        in metres, V in m^3, RT60 in s
DRR = 20 * log10(d_c / d)               direct-to-reverberant ratio in dB, at the distance d
```

Inside it the DRR is positive and the speaker wins. Outside it is negative and the room wins. Each doubling of the distance costs 6 dB.

Q says how much a speaker concentrates its sound on its axis. The advisor's typical values are 2 for a bookshelf speaker, 3.5 for a ceiling
speaker, 5.5 for a coaxial monitor and 12 for a PA horn. The square root makes Q and absorption hard work: it takes **four times the Q, or a
quarter of the RT60, to double the critical distance**. Halving the distance does the same for the DRR, and often costs only a shelf bracket.

### STI: how much of the voice survives

Speech gets louder and quieter a few times per second, and that movement carries the syllables. Reverberation fills the gaps from behind, and
noise fills them from below. The **speech transmission index**, STI, says how much of the movement is left, from 0 to 1. The advisor
calculates a proxy after Houtgast and Steeneken:

```text
x    = 2 * pi * F * RT60 / 13.8
m(F) = 1 / sqrt(1 + x^2)  *  1 / (1 + 10^(-SNR / 10))
aSNR = 10 * log10(m / (1 - m)), limited to -15 to +15 dB
STI  = (mean aSNR + 15) / 30, for 14 modulation frequencies F from 0.63 to 12.5 Hz
```

The first factor of `m(F)` is the room, the second the noise.

| STI | Rating | Status of the check |
|---|---|---|
| Below 0.30 | `bad` | `FAIL` |
| 0.30 to below 0.45 | `poor` | `WARN` |
| 0.45 to below 0.60 | `fair` | `WARN` |
| 0.60 to below 0.75 | `good` | `PASS` |
| 0.75 and above | `excellent` | `PASS` |

**Every report has two STI values, and only one is judged:**

- **`STI (proxy)`** treats all sound as reverberant. It decides the status. It is cautious close to a speaker, and **Q does not appear in it**.
- **`STI with direct sound`** also counts the DRR, so a near or directional speaker raises it. It is only reported.

If the two are far apart, you are close enough to beat the room, and the judged value is probably too strict for that seat.

### The room sets a ceiling

Noise and reverberation multiply, so fixing one cannot make up for the other. This prints the judged STI for several rooms and SNRs:

```python
from garage_audio import speech_clarity_advisor as advisor

snrs = (0, 5, 10, 15, 20, 100)
print('RT60 ', *(f'{snr:>4} dB' for snr in snrs))
for rt60 in (0.4, 0.6, 0.9, 1.2, 2.0, 3.5):
    print(f'{rt60:.1f} s', *(f'{advisor.compute_sti(rt60, snr):7.3f}' for snr in snrs))
```

```text
RT60     0 dB    5 dB   10 dB   15 dB   20 dB  100 dB
0.4 s   0.439   0.570   0.671   0.741   0.769   0.778
0.6 s   0.408   0.528   0.613   0.666   0.691   0.700
0.9 s   0.370   0.478   0.548   0.586   0.603   0.613
1.2 s   0.338   0.438   0.498   0.528   0.540   0.547
2.0 s   0.274   0.360   0.407   0.427   0.434   0.437
3.5 s   0.197   0.270   0.307   0.321   0.326   0.328
```

The last column has practically no noise. **At 1.2 s, even silence only gets you to `fair`.** The rows also show why 15 dB is the usual target:
going from 15 to 20 dB adds little, while going from 5 to 10 dB adds a lot.

### D50: early sound helps

The ear adds what arrives in the first 50 ms to the voice. What comes later blurs it. **D50** is the early share of the energy:

```text
direct = 10^(DRR / 10)
late   = exp(-13.8 * 0.05 / RT60)
D50    = 100 * (direct + 1 - late) / (direct + 1)        in percent
```

Below 50 % warns. A high D50 alone proves nothing: it does not know the noise. In [the dust collector example](#when-a-machine-starts) it is
95.4 %, and the STI is still rated `bad`.

### SNR and level: how loud is loud enough

```text
speech at the listener = level at 1 m - 20 * log10(distance)        direct sound only
SNR                    = speech at the listener - noise
required speech        = noise + target SNR
```

The default target is 15 dB, and 10 to 15 dB is recommended. The `noisy-shop-pa` preset uses 10 dB. Here is what 15 dB means for the
advisor's typical noises:

| `--noise` | Level | Speech for +10 dB | Speech for +15 dB |
|---|---|---|---|
| `quiet_garage` | 35 dBA | 45 dBA | 50 dBA |
| `hvac_fan` | 48 dBA | 58 dBA | 63 dBA |
| `rain_metal_roof` | 62 dBA | 72 dBA | 77 dBA |
| `dust_collector` | 72 dBA | 82 dBA | **87 dBA** |
| `shop_vac` | 78 dBA | **88 dBA** | **93 dBA** |
| `air_compressor` | 82 dBA | **92 dBA** | **97 dBA** |

Bold is above 85 dBA, where the advisor warns and never suggests more level. So the **noise budget** is 70 dBA for a target of 15 dB, and
75 dBA for 10 dB. In a live room it is smaller, because the reverberation adds to the level. Many machines are louder than these values;
measure yours.

### Total level: what your ears get

Calculated from the level at 1 m, the SNR counts only the direct sound, which is cautious for understanding. Your ears get the reverberation
as well:

```text
total speech = direct speech + 10 * log10(1 + 10^(-DRR / 10))
```

At the critical distance the room adds 3 dB. Far outside, it adds about as many dB as the DRR is negative. A level that you state at the
listener, with `--speech-spl` or `--snr`, already contains the room, so nothing is added to it.

| Total speech at the listener | Status of `playback_level` |
|---|---|
| Below 85 dBA | `PASS`, unless the target needs more than 85 dBA, which warns |
| 85 to below 95 dBA | `WARN`: tiring and, over hours, harmful |
| 95 dBA and above | `FAIL`: a hazard to hearing |

The report suggests raising the speech only if the total then stays below 85 dBA, and the level at 1 m too, if that is what you stated.

Why the total matters: a horn plays 106 dBA at 1 m down a narrow, quiet bay, to somebody 12 m away.

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --length 12 --width 4 --height 2.5 --rt60 0.5 --distance 12 --speaker horn_pa --speech-level-1m 106 --mode pa; echo "exit status: $?"
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.736, good
  STI with direct sound   0.737, good (not judged)
  D50                     76.4 %
  Critical distance       3.06 m
  Direct to reverberant   -11.9 dB
  Speech at the listener  84.4 dBA, SNR +49.4 dB
  Total at the listener   96.6 dBA (direct + reverberant)
  Level for the target    50.0 dBA at the listener, 71.6 dBA at 1 m

Checks:
  [PASS] intelligibility: The estimated STI is 0.736, rated good.
  [PASS] signal_to_noise: The speech is 49.4 dB above the noise; the target is 15 dB.
  [FAIL] playback_level: The total speech level at the listener is 96.6 dBA (direct + reverberant; the direct sound alone is 84.4 dBA). From 95 dBA it is a hazard to hearing.
  [PASS] early_energy: 76.4 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
Recommendations:
  - Turn down the speech to less than 85 dBA in total at the listener. To still follow it, reduce the noise, move the speaker and the listener closer together, or add absorption. Wear hearing protection for as long as it is this loud. 50.0 dBA of direct sound reaches the target.
... (trimmed)
Result: FAIL
exit status: 1
```

The direct sound alone, 84.4 dBA, would just pass. With the room it is 96.6 dBA, and the plan fails although every word is clear.

## Podcasts at the workbench

The easy case, if the speaker is near. In `podcast-workbench` a coaxial monitor stands 1 m away in a treated one-car garage. The target needs
only 50 dBA, and 65 dBA is already plenty.

Now take the treatment away. A room with an RT60 of 1.4 s, everything else unchanged:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --rt60 1.4
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.512, fair
  STI with direct sound   0.623, good (not judged)
  D50                     66.6 %
  Critical distance       0.91 m
  Direct to reverberant   -0.8 dB
  Speech at the listener  65.0 dBA, SNR +30.0 dB
  Total at the listener   68.4 dBA (direct + reverberant)
  Level for the target    50.0 dBA at the listener, 50.0 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.512, rated fair.
  [PASS] signal_to_noise: The speech is 30.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 50.0 dBA at the listener.
  [PASS] early_energy: 66.6 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          WARN    0.512  fair             0.623     66.6     -0.8    +30.0
  horn speaker        WARN    0.512  fair             0.701     78.2     +2.6    +30.0
  distance 0.5 m      WARN    0.513  fair             0.774     85.8     +5.2    +36.0
  RT60 0.6 s          PASS    0.699  good             0.814     89.2     +2.9    +30.0
... (trimmed)
```

Two lessons are in this table:

- **Coming closer does not move the judged STI**, because that counts all sound as reverberant and there was no noise to escape. The STI with
  direct sound does rise, from 0.623 to 0.774 at half the distance. A nearby speaker really does help your ears.
- **Absorption moves both.** It is also the only change here that turns the `WARN` into a `PASS`.

In practice:

- Put the speaker **0.5 to 1 m from your head, at ear height**, aimed at you. A shelf above the bench beats a spot across the room. More under
  [nearfield workbench](headphone-and-workbench-monitoring.md#nearfield-workbench).
- **Keep it off the bench top** or decouple it, so that it neither rattles the tools nor gathers sawdust.
- One speaker is enough for talk. If you use two, stay equally far from both.
- Do you walk around the shop? Judge the **farthest** place where you want to follow, not the stool.

### When a machine starts

The same bench with a dust collector running:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --noise dust_collector
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.225, bad
  STI with direct sound   0.253, bad (not judged)
  D50                     95.4 %
  Critical distance       1.70 m
  Direct to reverberant   +4.6 dB
  Speech at the listener  65.0 dBA, SNR -7.0 dB
  Total at the listener   66.3 dBA (direct + reverberant)
  Level for the target    87.0 dBA at the listener, 87.0 dBA at 1 m

Checks:
  [FAIL] intelligibility: The estimated STI is 0.225, rated bad.
  [FAIL] signal_to_noise: The speech is 7.0 dB below the noise; the target is 15 dB.
  [WARN] playback_level: The target needs 87.0 dBA at the listener, above the 85 dBA at which listening gets tiring and, over hours, harmful.
  [PASS] early_energy: 95.4 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
Recommendations:
  - The room is dry enough, so it is the noise that masks the speech. Reduce the noise at its source, or move the speaker closer to the listener.
  - Do not turn up to 87.0 dBA. Reduce the noise at its source to at most 70.0 dBA at the listener: switch the machine off while you listen, move it to another room or into a ventilated enclosure, or put it on a remote switch.
  - Move the speaker closer to the listener, so that it can play at a lower level for everyone else.
  - Use a more directional speaker that points at the listener and away from walls and microphones.
  - If the noise has to stay, wear hearing protection, with a headset for speech.

What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          FAIL    0.225  bad              0.253     95.4     +4.6     -7.0
  horn speaker        FAIL    0.225  bad              0.259     97.6     +8.0     -7.0
  distance 0.5 m      FAIL    0.411  poor             0.461     98.6    +10.6     -1.0
  noise 35 dBA        PASS    0.777  excellent        0.887     95.4     +4.6    +30.0
... (trimmed)
```

The room is fine. The voice is 7 dB below the noise, and the target would take 87 dBA. **Do not turn up.** Pause the podcast while the
machine runs, move the collector out of the room, or wear hearing protection with a headset made for speech. Which types isolate, and how much:
[shop noise and isolation](headphone-and-workbench-monitoring.md#shop-noise-and-isolation).

## Announcements over a compressor

"Phone for you" or "lunch", with the compressor on. In `noisy-shop-pa` a PA horn hangs 3 m from the listener and plays 98 dBA at 1 m:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa
```

```text
... (trimmed)
Judged:
  Room                    384 m^3, RT60 0.9 s
  Speaker                 horn_pa, Q 12, 3 m from the listener
  Noise                   air_compressor, 82 dBA at the listener
  Target                  speech 10 dB above the noise, mode pa

Key numbers:
  STI (proxy)             0.502, fair
  STI with direct sound   0.607, good (not judged)
  D50                     83.7 %
  Critical distance       4.08 m
  Direct to reverberant   +2.7 dB
  Speech at the listener  88.5 dBA, SNR +6.5 dB
  Total at the listener   90.3 dBA (direct + reverberant)
  Level for the target    92.0 dBA at the listener, 101.5 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.502, rated fair.
  [WARN] signal_to_noise: The speech is 6.5 dB above the noise; the target is 10 dB.
  [WARN] playback_level: The total speech level at the listener is 90.3 dBA (direct + reverberant; the direct sound alone is 88.5 dBA). From 85 dBA it is tiring and, over hours, harmful. The target needs 92.0 dBA at the listener, above the 85 dBA at which listening gets tiring and, over hours, harmful.
  [PASS] early_energy: 83.7 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.

Voice EQ, which only cuts:
  speech_highpass: Highpass 120 Hz, Q 0.7071
  speech_mud_cut: Peaking 300 Hz, Q 1, -1.9 dB
  - Use this for speech only and take it out again for music.
  - With a subwoofer, put the high-pass before the crossover, so that it also covers the subwoofer.
  - Keep any higher high-pass that protects a speaker.

Recommendations:
  - Add about 35 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 0.90 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
  - Do not turn up to 92.0 dBA. Reduce the noise at its source to at most 75.0 dBA at the listener: switch the machine off while you listen, move it to another room or into a ventilated enclosure, or put it on a remote switch.
  - Move the speaker closer to the listener, so that it can play at a lower level for everyone else.
  - Use a more directional speaker that points at the listener and away from walls and microphones.
  - If the noise has to stay, wear hearing protection, with a headset for speech.
  - Turn down the speech to less than 85 dBA in total at the listener. To still follow it, reduce the noise, move the speaker and the listener closer together, or add absorption. Wear hearing protection for as long as it is this loud.

What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          WARN    0.502  fair             0.607     83.7     +2.7     +6.5
  distance 1.5 m      FAIL    0.570  fair             0.806     94.5     +8.7    +12.5
  RT60 0.6 s          WARN    0.556  fair             0.647     91.6     +4.4     +6.5
  noise 35 dBA        WARN    0.613  good             0.761     83.7     +2.7    +53.5
... (trimmed)
Result: WARN
```

No row of the table passes, and two of them need a word:

- **The quiet row still says `WARN`.** The horn would then play 90.3 dBA in total into a quiet shop. When the noise goes, the level has to
  go too.
- **Closer says `FAIL`,** although 1.5 m brings the SNR above the target. The total would be 95.0 dBA at the ears, a hazard to hearing. If
  you come closer, turn the horn down.

### What does not work: turning up

The report says that the target needs 101.5 dBA at 1 m. Suppose you do that:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --speech-level-1m 101.5
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.548, fair
  STI with direct sound   0.668, good (not judged)
  D50                     83.7 %
  Critical distance       4.08 m
  Direct to reverberant   +2.7 dB
  Speech at the listener  92.0 dBA, SNR +10.0 dB
  Total at the listener   93.8 dBA (direct + reverberant)
  Level for the target    92.0 dBA at the listener, 101.5 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.548, rated fair.
  [PASS] signal_to_noise: The speech is 10.0 dB above the noise; the target is 10 dB.
  [WARN] playback_level: The total speech level at the listener is 93.8 dBA (direct + reverberant; the direct sound alone is 92.0 dBA). From 85 dBA it is tiring and, over hours, harmful. The target needs 92.0 dBA at the listener, above the 85 dBA at which listening gets tiring and, over hours, harmful.
  [PASS] early_energy: 83.7 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
```

The SNR reaches its target and the STI is still `fair`, now with 93.8 dBA of speech in total on top of 82 dBA of compressor, and far more
for whoever stands under the horn. That is 1.2 dB short of a `FAIL`.

### What works: less noise, then less level

**Step 1: pause the machine and turn the horn down.** A remote switch is enough for that. With only a fan
running, 75 dBA at 1 m will do:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --noise hvac_fan --speech-level-1m 75
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.596, fair
  STI with direct sound   0.740, good (not judged)
  D50                     83.7 %
  Critical distance       4.08 m
  Direct to reverberant   +2.7 dB
  Speech at the listener  65.5 dBA, SNR +17.5 dB
  Total at the listener   67.3 dBA (direct + reverberant)
  Level for the target    58.0 dBA at the listener, 67.5 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.596, rated fair.
  [PASS] signal_to_noise: The speech is 17.5 dB above the noise; the target is 10 dB.
  [PASS] playback_level: The target needs 58.0 dBA at the listener.
  [PASS] early_energy: 83.7 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          WARN    0.596  fair             0.740     83.7     +2.7    +17.5
  distance 1.5 m      PASS    0.608  good             0.892     94.5     +8.7    +23.5
  RT60 0.6 s          PASS    0.682  good             0.823     91.6     +4.4    +17.5
  noise 35 dBA        PASS    0.612  good             0.760     83.7     +2.7    +30.5
... (trimmed)
```

Level and noise are solved. The STI misses `good` by a hair, and what is left is the room.

**Step 2: treat the room to 0.6 s.**

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --noise hvac_fan --speech-level-1m 75 --rt60 0.6
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.682, good
  STI with direct sound   0.823, excellent (not judged)
  D50                     91.6 %
  Critical distance       5.00 m
  Direct to reverberant   +4.4 dB
  Speech at the listener  65.5 dBA, SNR +17.5 dB
  Total at the listener   66.8 dBA (direct + reverberant)
  Level for the target    58.0 dBA at the listener, 67.5 dBA at 1 m

Checks:
  [PASS] intelligibility: The estimated STI is 0.682, rated good.
  [PASS] signal_to_noise: The speech is 17.5 dB above the noise; the target is 10 dB.
  [PASS] playback_level: The target needs 58.0 dBA at the listener.
  [PASS] early_energy: 91.6 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
Result: PASS
```

`PASS`, with a horn that plays 23 dB quieter than before.

**If the compressor cannot pause,** move it to another room or into a ventilated enclosure. Say the meter then shows 60 dBA at the listener:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --ambient 60 --speech-level-1m 82 --rt60 0.6
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.643, good
  STI with direct sound   0.766, excellent (not judged)
  D50                     91.6 %
  Critical distance       5.00 m
  Direct to reverberant   +4.4 dB
  Speech at the listener  72.5 dBA, SNR +12.5 dB
  Total at the listener   73.8 dBA (direct + reverberant)
  Level for the target    70.0 dBA at the listener, 79.5 dBA at 1 m

Checks:
  [PASS] intelligibility: The estimated STI is 0.643, rated good.
  [PASS] signal_to_noise: The speech is 12.5 dB above the noise; the target is 10 dB.
  [PASS] playback_level: The target needs 70.0 dBA at the listener.
  [PASS] early_energy: 91.6 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
Result: PASS
```

An enclosure needs an air path, because a motor that cannot cool overheats. Follow the maker's instructions.

### What the horn does and does not do

Swap the horn for a bookshelf speaker with the same level at 1 m:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --speaker bookshelf_wide
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.502, fair
  STI with direct sound   0.524, fair (not judged)
  D50                     64.5 %
  Critical distance       1.67 m
  Direct to reverberant   -5.1 dB
  Speech at the listener  88.5 dBA, SNR +6.5 dB
  Total at the listener   94.7 dBA (direct + reverberant)
  Level for the target    92.0 dBA at the listener, 101.5 dBA at 1 m
... (trimmed)
```

| | Horn, Q 12 | Bookshelf, Q 2 |
|---|---|---|
| STI, judged | 0.502 | 0.502 |
| STI with direct sound | 0.607 | 0.524 |
| D50 | 83.7 % | 64.5 % |
| DRR | +2.7 dB | -5.1 dB |
| Total at the listener | 90.3 dBA | 94.7 dBA |

**The judged STI is identical, because it ignores directivity.** That is a property of the cautious model, not proof that horns are useless.
The other four numbers show the gain. The horn also puts less sound into the room, so the total is 4.4 dB lower. So use a horn for real
rooms, but do not expect it to turn a `WARN` green. It helps only people **on its axis**: aim it at them, and away from hard walls and open
microphones.

### Good shop practice

- **Say who, then what, then repeat it.** "Alex. Phone. Alex, phone." The first word is easily lost while people start to listen.
- **Add a light.** A flashing lamp reaches a person with ear muffs; a speaker may not.
- **Prefer several quiet speakers to one loud one**, each near a work place. The advisor judges one speaker and one listener, so run it per
  place, and see the [coverage advisor](../coverage-advisor.md) for spacing.
- **Never rely on it for warnings.** Emergency stops, fire alarms and evacuation need their own certified system.

## The bare concrete garage

Concrete and drywall send nearly everything back. In `reverberant-garage-fail` a bookshelf speaker plays to somebody 10 m away in a room that
rings for 3.5 s:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset reverberant-garage-fail; echo "exit status: $?"
```

```text
... (trimmed)
Judged:
  Room                    294 m^3, RT60 3.5 s
  Speaker                 bookshelf_wide, Q 2, 10 m from the listener
  Noise                   hvac_fan, 48 dBA at the listener
  Target                  speech 15 dB above the noise, mode podcast

Key numbers:
  STI (proxy)             0.289, bad
  STI with direct sound   0.289, bad (not judged)
  D50                     18.3 %
  Critical distance       0.74 m
  Direct to reverberant   -22.6 dB
  Speech at the listener  55.0 dBA, SNR +7.0 dB
  Total at the listener   77.7 dBA (direct + reverberant)
  Level for the target    63.0 dBA at the listener, 83.0 dBA at 1 m

Checks:
  [FAIL] intelligibility: The estimated STI is 0.289, rated bad.
  [WARN] signal_to_noise: The speech is 7.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 63.0 dBA at the listener.
  [WARN] early_energy: 18.3 % of the energy arrives within 50 ms (D50); at least 50 % is recommended.
  [PASS] geometry: The distance fits the room.
... (trimmed)
Recommendations:
  - Add about 66 m^2 of full absorption (area times absorption coefficient) to bring the RT60 from 3.50 s down to 0.6 s: thick mineral wool panels on walls and ceiling, heavy curtains over the bay door, rugs and filled open shelves.
  - Reduce the noise by 8.0 dB at its source, or move the speaker and the listener closer together, or add absorption, which lowers the reverberant level. More level is no way out: the total speech level at the listener would be 85.7 dBA.
  - The listener is at 10.00 m, outside the critical distance of 0.74 m. Move the speaker or the listener closer, or add a second speaker near the listener.
  - Use a more directional speaker, such as a horn, and point it at the listener. Q 12 instead of 2 raises the direct-to-reverberant ratio by 7.8 dB.

What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          FAIL    0.289  bad              0.289     18.3    -22.6     +7.0
  horn speaker        FAIL    0.289  bad              0.294     20.5    -14.8     +7.0
  distance 5 m        WARN    0.317  poor             0.320     19.6    -16.6    +13.0
  RT60 0.6 s          WARN    0.566  fair             0.567     69.3    -15.0     +7.0
  noise 35 dBA        WARN    0.326  poor             0.326     18.3    -22.6    +20.0
... (trimmed)
Result: FAIL
exit status: 1
```

The listener is more than 13 times the critical distance away. **More level is pointless against the reverberation**, because it rises with the
voice. It would only help against the fan, and there is no room for it: the direct sound is 55 dBA, but the total is 77.7 dBA already. The
8 dB that are missing would make it 85.7 dBA, so the report asks for less noise instead. Now fix it step by step.

**Step 1: a horn alone.** Still a `FAIL`:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset reverberant-garage-fail --speaker horn_pa; echo "exit status: $?"
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.289, bad
  STI with direct sound   0.294, bad (not judged)
  D50                     20.5 %
  Critical distance       1.81 m
  Direct to reverberant   -14.8 dB
  Speech at the listener  55.0 dBA, SNR +7.0 dB
  Total at the listener   70.0 dBA (direct + reverberant)
  Level for the target    63.0 dBA at the listener, 83.0 dBA at 1 m
... (trimmed)
Result: FAIL
exit status: 1
```

The DRR gains 7.8 dB and is still at -14.8 dB. At this distance even the STI with direct sound hardly moves.

**Step 2: come closer instead.** From 10 m to 2 m, in the same bare room:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset reverberant-garage-fail --distance 2
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.326, poor
  STI with direct sound   0.371, poor (not judged)
  D50                     27.8 %
  Critical distance       0.74 m
  Direct to reverberant   -8.7 dB
  Speech at the listener  69.0 dBA, SNR +21.0 dB
  Total at the listener   78.2 dBA (direct + reverberant)
  Level for the target    63.0 dBA at the listener, 69.0 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.326, rated poor.
  [PASS] signal_to_noise: The speech is 21.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 63.0 dBA at the listener.
  [WARN] early_energy: 27.8 % of the energy arrives within 50 ms (D50); at least 50 % is recommended.
  [PASS] geometry: The distance fits the room.
... (trimmed)
Result: WARN
```

The noise is solved, with an SNR of 21 dB, and it is no longer a `FAIL`. But 0.326 is about all that a room with 3.5 s allows; compare
[the table above](#the-room-sets-a-ceiling).

**Step 3: absorption instead.** RT60 at 0.6 s, listener back at 10 m:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset reverberant-garage-fail --rt60 0.6
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.566, fair
  STI with direct sound   0.567, fair (not judged)
  D50                     69.3 %
  Critical distance       1.78 m
  Direct to reverberant   -15.0 dB
  Speech at the listener  55.0 dBA, SNR +7.0 dB
  Total at the listener   70.1 dBA (direct + reverberant)
  Level for the target    63.0 dBA at the listener, 83.0 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.566, rated fair.
  [WARN] signal_to_noise: The speech is 7.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 63.0 dBA at the listener.
  [PASS] early_energy: 69.3 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
Result: WARN
```

The largest single step: from 0.289 to 0.566. What is missing now is SNR.

**Step 4: both.** Treated, with the speaker 3 m away:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset reverberant-garage-fail --rt60 0.6 --distance 3; echo "exit status: $?"
```

```text
... (trimmed)
Key numbers:
  STI (proxy)             0.682, good
  STI with direct sound   0.702, good (not judged)
  D50                     76.6 %
  Critical distance       1.78 m
  Direct to reverberant   -4.5 dB
  Speech at the listener  65.5 dBA, SNR +17.5 dB
  Total at the listener   71.3 dBA (direct + reverberant)
  Level for the target    63.0 dBA at the listener, 72.5 dBA at 1 m

Checks:
  [PASS] intelligibility: The estimated STI is 0.682, rated good.
  [PASS] signal_to_noise: The speech is 17.5 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 63.0 dBA at the listener.
  [PASS] early_energy: 76.6 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          PASS    0.682  good             0.702     76.6     -4.5    +17.5
  horn speaker        PASS    0.682  good             0.802     89.9     +3.3    +17.5
  distance 1.5 m      PASS    0.696  good             0.787     86.9     +1.5    +23.5
  noise 35 dBA        PASS    0.699  good             0.720     76.6     -4.5    +30.5
... (trimmed)
Result: PASS
exit status: 0
```

| Step | Status | STI, judged | With direct | D50 | DRR | SNR | Total |
|---|---|---|---|---|---|---|---|
| As it was | `FAIL` | 0.289 | 0.289 | 18.3 % | -22.6 dB | +7.0 dB | 77.7 dBA |
| Horn | `FAIL` | 0.289 | 0.294 | 20.5 % | -14.8 dB | +7.0 dB | 70.0 dBA |
| 2 m | `WARN` | 0.326 | 0.371 | 27.8 % | -8.7 dB | +21.0 dB | 78.2 dBA |
| 0.6 s | `WARN` | 0.566 | 0.567 | 69.3 % | -15.0 dB | +7.0 dB | 70.1 dBA |
| 0.6 s and 3 m | **`PASS`** | 0.682 | 0.702 | 76.6 % | -4.5 dB | +17.5 dB | 71.3 dBA |

The speaker is the same, at the same level. In the last step a horn is worth it for the ears: the what-if row lifts the STI with direct sound
to 0.802.

### How much absorption

The advisor asks for about 66 m² here. That is **full absorption**, area times absorption coefficient, after Sabine:

```text
A = 0.161 * V * (1 / 0.6 - 1 / RT60)
```

Panels that absorb 80 % would need about 83 m², almost the whole ceiling of this 12 x 7 m room. Nobody does that in one weekend, so:

- **Treat around the listening place first**, and bring the speaker close while you work on the rest.
- Use thick panels. Thin foam only takes the treble and leaves the boom. Building them: [DIY acoustic panels](diy-acoustic-panels.md).
- Count what you have: filled open shelves, stored timber, a rug or a parked car all help.
- Where panels go, and which materials are safe near welding and heaters: [room treatment guide](room-treatment-and-diffuser-guide.md) and its
  [fire section](room-treatment-and-diffuser-guide.md#safety-and-fire).
- **Measure again** after each batch, and stop when speech is clear.

Bare parallel walls also produce a flutter echo, that metallic "zing" after a hand clap. **The advisor does not see it.** See
[slap and flutter echoes](../room-decay.md#slap-and-flutter-echoes).

## Talk radio over music

Music under a voice is a noise that you chose. In `voice-ducking-music` the music is 60 dBA at the listener, and talk comes from a bookshelf
speaker 2 m away:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset voice-ducking-music
```

```text
... (trimmed)
Judged:
  Room                    117.6 m^3, RT60 0.6 s
  Speaker                 bookshelf_wide, Q 2, 2 m from the listener
  Noise                   stated, 60 dBA at the listener
  Target                  speech 15 dB above the noise, mode podcast

Key numbers:
  STI (proxy)             0.599, fair
  STI with direct sound   0.614, good (not judged)
  D50                     76.0 %
  Critical distance       1.13 m
  Direct to reverberant   -5.0 dB
  Speech at the listener  69.0 dBA, SNR +9.0 dB
  Total at the listener   75.2 dBA (direct + reverberant)
  Level for the target    75.0 dBA at the listener, 81.0 dBA at 1 m

Checks:
  [WARN] intelligibility: The estimated STI is 0.599, rated fair.
  [WARN] signal_to_noise: The speech is 9.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 75.0 dBA at the listener.
  [PASS] early_energy: 76.0 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
Recommendations:
  - The room is dry enough, so raise the level of the speech over the noise.
  - Raise the speech by 6.0 dB to 75.0 dBA at the listener, which is 81.0 dBA at 1 m, or reduce the noise by as much.
  - The listener is at 2.00 m, outside the critical distance of 1.13 m. Move the speaker or the listener closer, or add a second speaker near the listener.
  - Use a more directional speaker, such as a horn, and point it at the listener. Q 12 instead of 2 raises the direct-to-reverberant ratio by 7.8 dB.

What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          WARN    0.599  fair             0.614     76.0     -5.0     +9.0
  horn speaker        WARN    0.599  fair             0.684     89.1     +2.8     +9.0
  distance 1 m        PASS    0.666  good             0.745     86.1     +1.1    +15.0
  noise 35 dBA        PASS    0.699  good             0.717     76.0     -5.0    +34.0
... (trimmed)
Result: WARN
```

**Ducking** turns the music down while somebody speaks and brings it back afterwards. **Neither the script nor the advisor models it:** there is
no threshold, attack, release or depth, and no music at all, only a steady level. You can judge one frozen moment by giving the level of the
**ducked** music as `--ambient`. With the music 10 dB lower:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset voice-ducking-music --ambient 50; echo "exit status: $?"
```

```text
... (trimmed)
Judged:
  Room                    117.6 m^3, RT60 0.6 s
  Speaker                 bookshelf_wide, Q 2, 2 m from the listener
  Noise                   stated, 50 dBA at the listener
  Target                  speech 15 dB above the noise, mode podcast

Key numbers:
  STI (proxy)             0.688, good
  STI with direct sound   0.705, good (not judged)
  D50                     76.0 %
  Critical distance       1.13 m
  Direct to reverberant   -5.0 dB
  Speech at the listener  69.0 dBA, SNR +19.0 dB
  Total at the listener   75.2 dBA (direct + reverberant)
  Level for the target    65.0 dBA at the listener, 71.0 dBA at 1 m

Checks:
  [PASS] intelligibility: The estimated STI is 0.688, rated good.
  [PASS] signal_to_noise: The speech is 19.0 dB above the noise; the target is 15 dB.
  [PASS] playback_level: The target needs 65.0 dBA at the listener.
  [PASS] early_energy: 76.0 % of the energy arrives within 50 ms (D50).
  [PASS] geometry: The distance fits the room.
... (trimmed)
What if, one change at a time:
  Change              Status    STI  Rating     with direct    D50 %   DRR dB   SNR dB
  as planned          PASS    0.688  good             0.705     76.0     -5.0    +19.0
  horn speaker        PASS    0.688  good             0.800     89.1     +2.8    +19.0
  distance 1 m        PASS    0.697  good             0.780     86.1     +1.1    +25.0
  noise 35 dBA        PASS    0.699  good             0.717     76.0     -5.0    +34.0
... (trimmed)
Result: PASS
exit status: 0
```

`PASS`, and the voice did not get any louder. The other ways out:

| Change | Status | STI, judged | SNR | Comment |
|---|---|---|---|---|
| Music at 50 dBA | `PASS` | 0.688 | +19.0 dB | Best for everyone in the room |
| Speaker at 1 m | `PASS` | 0.666 | +15.0 dB | Best for one person at the bench |
| Horn | `WARN` | 0.599 | +9.0 dB | Changes the DRR, not the SNR or the judged STI |

If you set up ducking in a mixer or player of your own, these are common rules of thumb, **not results of the advisor**:

- **Duck by 10 to 15 dB**, quickly at the start and slowly at the end, over about a second. A fast release pumps between words.
- **Turn the music down, never the voice up.** Ducking is a cut, so it cannot overload anything.
- **Music hides speech more than a fan of the same level**, above all if it has vocals. Instrumental music leaves more room.
- For a long programme, simply switch the music off.

## Voice EQ, cuts only

Every report ends with a small voice EQ. **No filter in it ever boosts:**

| Filter | When | Setting |
|---|---|---|
| High-pass | Always | 80 Hz for `podcast`, 100 Hz for `sports`, 120 Hz for `pa`. 20 Hz higher above an RT60 of 0.8 s, but never above 120 Hz |
| Mud cut | RT60 above 0.6 s | 250 Hz for `podcast`, 300 Hz for the others, Q 1. 1 dB plus 3 dB per second above 0.6 s, at most 4 dB |
| Harshness shelf | Only with `--harsh-highs` | -3 dB at 10 kHz |

All three at once:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --rt60 0.9 --mode sports --harsh-highs
```

```text
... (trimmed)
Voice EQ, which only cuts:
  speech_highpass: Highpass 120 Hz, Q 0.7071
  speech_mud_cut: Peaking 300 Hz, Q 1, -1.9 dB
  speech_harshness_cut: Highshelf 10000 Hz, Q 0.7071, -3 dB
  - Use this for speech only and take it out again for music.
  - With a subwoofer, put the high-pass before the crossover, so that it also covers the subwoofer.
  - Keep any higher high-pass that protects a speaker.
... (trimmed)
```

- **The high-pass** removes rumble, handling noise and the boom of the room, where a voice has little to say.
- **The mud cut** thins the range where a live garage makes voices chesty.
- **The shelf** is for sharp "s" sounds and hiss. The script cannot hear those, so you have to ask for it.
- **The EQ does not change the STI in the report.** The advisor suggests it but does not calculate its effect, and no EQ shortens a
  reverberation.
- **Dull voice? Cut less.** Do not boost the presence range. It costs headroom and invites feedback.
- **Use it for speech only.** Music turns thin. Keep a second configuration, as in
  [a voice mode for CamillaDSP](../speech-clarity-advisor.md#a-voice-mode-for-camilladsp), and turn down before you switch.

### Limiter and level

Speech has sharp peaks, and a dropped microphone has sharper ones. Keep a limiter as the **last step on every output**, with a ceiling at or
below 0 dBFS. Garage Audio's own is always on, at -12 to -0.1 dBFS and -1 by default.

1. Work out the ceiling for your driver with the [limiter advisor](../limiter-advisor.md).
2. Set the levels from source to amplifier with the [gain staging guide](gain-staging-and-limiter-guide.md).
3. Start with the amplifier at minimum, play speech, and raise it slowly with a sound level meter **at the listener**.
4. Stop at the `Level for the target` from the report, and in any case below 85 dBA, and mark the knob. The meter shows the total, room
   included.

**A limiter protects the speaker, not your ears.** It knows dBFS and has no idea how many dBA arrive at the bench. Only the meter tells you
that.

## The advisor on its own

The script adds presets and the what-if table. For a single question, ask the advisor directly. This is the default bench again, and it gives
the same numbers:

```sh
python3 -m garage_audio.speech_clarity_advisor --length 6 --width 4 --height 2.7 --rt60 0.4 --distance 1 --speaker coaxial_monitor --noise quiet_garage --speech-level-1m 65; echo "exit status: $?"
```

```text
Speech clarity: PASS
  STI (proxy)        0.777  excellent
  with direct sound  0.887  excellent
  D50                95.4 %
  Critical distance  1.70 m
  DRR                +4.6 dB
  SNR                +30.0 dB
  Direct speech      65.0 dBA at the listener
  Total speech       66.3 dBA at the listener (direct + reverberant)
  Required speech    50.0 dBA at the listener
Checks:
  [pass] intelligibility: The estimated STI is 0.777, rated excellent.
  [pass] signal_to_noise: The speech is 30.0 dB above the noise; the target is 15 dB.
  [pass] playback_level: The target needs 50.0 dBA at the listener.
  [pass] early_energy: 95.4 % of the energy arrives within 50 ms (D50).
  [pass] geometry: The distance fits the room.
EQ (cut-only):
  speech_highpass: Highpass 80 Hz, Q 0.7071
Read-only: nothing was changed. This is an estimate from stated values and no certified STI measurement. Do not use it for alarm or evacuation systems. Wear hearing protection near loud tools, and do not try to drown them out with speakers.
exit status: 0
```

Its options have the same names as those of the script, and the exit status means the same. The differences: it has no `--preset`, so
`--rt60`, `--distance` and the size are required. The defaults are a `bookshelf_wide` speaker, a `quiet_garage` and 75 dBA at 1 m. Its
`--list-presets` prints speakers, noises and modes. It also takes `--json`. From Python, `audit_speech_clarity` accepts an SNR per octave band
too, for a noise that is mostly low or mostly high. See the [advisor page](../speech-clarity-advisor.md#command-line).

### JSON for scripts

`--json` prints the plan of the script, with the full report of the advisor inside. The beginning, for the ducked music:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset voice-ducking-music --ambient 50 --json
```

```text
{
  "schema_version": 1,
  "kind": "workshop_pa_plan",
  "preset": "voice-ducking-music",
  "description": "Talk radio or a podcast over background music, which counts as the noise",
  "applied": false,
  "status": "PASS",
  "exit_code": 0,
  "overrides": {
    "ambient_dba": 50.0
  },
  "advisor_report": {
    "schema_version": 1,
    "kind": "speech_clarity_audit",
    "applied": false,
    "live_sound_changed": false,
    "ok": true,
    "status": "pass",
    "verdict": "pass",
    "sti": 0.687715,
    "iec_rating": "good",
    "sti_with_direct_sound": 0.705431,
    "iec_rating_with_direct_sound": "good",
    "d50_pct": 75.983291,
    "critical_distance_m": 1.128542,
    "drr_db": -4.970242,
    "snr_db": 18.9794,
    "speech_spl_dba": 68.9794,
    "total_speech_spl_dba": 75.150121,
    "reverberant_speech_spl_dba": 73.949642,
    "total_speech_source": "direct_plus_reverberant",
    "required_spl_dba": 65.0,
    "required_level_1m_dba": 71.0206,
    "inputs": {
      "volume_m3": 117.6,
      "rt60_s": 0.6,
      "speaker": "bookshelf_wide",
      "q": 2.0,
      "distance_m": 2.0,
... (trimmed)
```

| Field | Meaning |
|---|---|
| `status`, `exit_code` | `PASS`, `WARN` or `FAIL`, and 0 or 1 |
| `overrides` | What you changed, by the Python name of the value |
| `advisor_report` | The [report of the advisor](../speech-clarity-advisor.md#report), with `checks`, `eq` and `recommendations` |
| `what_if` | The rows of the table, with `change`, `values` and the results |
| `notes` | What to keep in mind |
| `applied` | Always `false` |

To stop on warnings as well:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --preset noisy-shop-pa --json | python3 -c 'import json, sys; sys.exit(json.load(sys.stdin)["status"] != "PASS")'; echo "exit status: $?"
```

```text
exit status: 1
```

### Overrides and refusals

An option replaces the value of the preset, and also the values that say the same in another way: `--volume` replaces the three sides, `--q` the
speaker, `--ambient` the noise, and `--speech-level-1m`, `--speech-spl` and `--snr` replace each other. Two that contradict each other are
refused, and so is a value that cannot be used:

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --distance 0; echo "exit status: $?"
```

```text
error: --distance: must be a finite number from 0.1 to 200 m
exit status: 2
```

```sh
python3 examples/speech-clarity/plan_workshop_pa.py --noise hvac_fan --ambient 50; echo "exit status: $?"
```

```text
error: --ambient: cannot be given together with --noise
exit status: 2
```

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`: the plan is valid, but speech will not be understood, or it is a hazard to hearing |
| 2 | An invalid option or value, with one `error:` line on stderr |

## Safety

- **Hearing protection comes first near loud tools**, also while you listen to something. If you have to raise your voice at arm's length,
  assume that you need it.
- **85 dBA in total is where the warning starts, and 95 dBA is a `FAIL`.** But 85 dBA is not a safe level for any length of time. It is
  NIOSH's limit for 8 hours, and every 3 dB more halves the time. See [hearing dose](headphone-and-workbench-monitoring.md#hearing-dose).
- **Noise and speech add up at the ear, and the advisor does not add them.** It judges only the speech, with its
  reverberation. For the dose of a whole day, use the [noise floor advisor](../noise-floor-advisor.md), which tells you to pause the music
  from 80 dBA of tool noise on.
- **You must be able to hear your tools.** A blade that binds or a bearing that fails announces itself. Do not mask it, and do not get
  distracted at a saw: pause the podcast for the cut.
- **Nobody stands in front of a PA horn.** Its level at 1 m is far above that at the listener. Turn it down before anybody works near it.
- **An open microphone near a speaker can feed back**, loudly and at once. Start at minimum, keep the microphone behind the speaker and use a
  push-to-talk switch.
- **Hang speakers on rated hardware with a safety cable**, clear of the garage door and its opener. See
  [speaker mounting](speaker-mounting-and-vibration-safety.md).
- **Not for alarm or evacuation systems.** Those need certified equipment, a qualified designer and a real measurement.

## What this does not tell you

The advisor gives a quick estimate with clear limits:

- **The STI is a proxy**, from one RT60 and one SNR. It is no certified measurement after IEC 60268-16.
- **No echoes or flutter, no level-dependent masking, no hearing threshold, no distortion.** A clipping horn or a slap echo can ruin a plan that
  says `PASS`. People with hearing loss, or who listen in a second language, need more than the numbers say.
- **A diffuse sound field is assumed.** A small, very dry or half-open garage does not have one. With the bay door open, take the critical
  distance as a rough guide.
- **Q is for a listener on the axis**, and it is one number for all frequencies. Beside the axis there is less direct sound.
- **The judged STI ignores the directivity** of the speaker. Look at the DRR, the D50 and the STI with direct sound for that.
- **One steady noise level.** Bangs, tones, a noise that comes and goes, music and ducking are not modelled.
- **One speaker and one listener.** Several speakers add reverberation and arrive at different times.
- **The total level is calculated**, from the same diffuse field and without the noise. The real one can be higher, so check it with a
  meter.
- **Stated values are taken as given.** Nobody checks whether your RT60 is right, or whether the speaker can play the level you typed without
  distortion.
- **It is read-only.** It plays, measures, writes and applies nothing.

**So trust your ears at the end.** Have somebody read unfamiliar names and numbers at the planned level, and write them down at the listening
place. If you miss some, look at the noise, the distance and the room, in that order of effort.

## Run the tests

```sh
python3 -m unittest examples/speech-clarity/test_workshop_pa.py
```

There are 92 tests. They need no audio device and no network.

## Where next

- [Speech clarity advisor](../speech-clarity-advisor.md): every formula, field, limit and error
- [Room decay](../room-decay.md): measure the RT60 that everything here depends on
- [Room treatment and diffusers](room-treatment-and-diffuser-guide.md) and [DIY acoustic panels](diy-acoustic-panels.md): bring it down
- [Noise floor advisor](../noise-floor-advisor.md): shop noise and exposure over a day
- [Headphone and workbench monitoring](headphone-and-workbench-monitoring.md): when the shop is too loud for speakers
- [Gain staging and the safety limiter](gain-staging-and-limiter-guide.md) and the [limiter advisor](../limiter-advisor.md): how loud the
  system may get
- [Speaker placement and imaging](speaker-placement-and-imaging-guide.md): for the hours when it is music again
- [Garage build blueprints](garage-build-blueprints.md): whole systems to copy, such as the
  [woodshop](garage-build-blueprints.md#high-spl-woodshop-active-bi-amp)
