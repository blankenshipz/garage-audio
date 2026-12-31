# Speaker wire and damping factor guide

Find out whether your speaker wire is thick enough **before** you buy it or staple it to the rafters. The engine takes the
length, the gauge, the speaker and the amplifier, and answers with PASS, WARN or FAIL, the reason, and the thinnest gauge
that is good enough.

The code is `garage_audio/speaker_wire_damping_engine.py`. It needs Python 3 and nothing else. It is read-only: it opens no
audio device, plays nothing and changes no setting. It calculates from the values you type in and measures nothing.

**Three things to do now:**

1. [Try the presets](#quick-start). One of them is probably close to your garage.
2. [Run `recommend`](#a-run-over-the-garage-rafters) before you buy wire.
3. [Run `compare`](#a-long-driveway-run-to-a-4-ohm-speaker) to see what every other gauge would do.

## Quick start

Run these from the top folder of the repository:

```sh
python3 -m garage_audio.speaker_wire_damping_engine presets
python3 -m garage_audio.speaker_wire_damping_engine analyze --preset rafter-run-50ft-12awg-copper
python3 -m garage_audio.speaker_wire_damping_engine recommend --length-ft 50 --nominal-ohm 8
python3 -m garage_audio.speaker_wire_damping_engine compare --length-ft 50 --nominal-ohm 8
python3 -m garage_audio.speaker_wire_damping_engine thresholds
```

| Command | Question it answers |
|---|---|
| `analyze` | Is this wire good enough? |
| `recommend` | What is the thinnest wire that is good enough? |
| `compare` | How do all gauges do on this run, in copper and in CCA? |
| `presets` | Which ready-made examples are there? |
| `thresholds` | Which limits and wire tables are used? |

Every command takes `--json` for scripts. `analyze`, `recommend` and `compare` also take `--preset NAME`, `--all` for every
preset, or `--input FILE`. Other options replace the values of a preset, so you can start from one and change only the length.

The exit status is `0` for PASS or WARN, `1` for FAIL and `2` for invalid input or output that cannot be written.

## Why the wire matters in a garage

Garage runs are long: up the wall, over the rafters and down again is easily 50 ft for a speaker that is 20 ft away.

- **Loop resistance.** The current goes there and back, so a 50 ft run is 100 ft of wire. Its resistance and that of the
  connectors are in series with the speaker, and turn part of the power into heat.
- **Damping factor.** The amplifier stops the cone through the same resistance. An amplifier with a damping factor of 200 can
  have less than 20 left at the speaker, and the bass gets loose.
- **Impedance tilt.** The impedance of a speaker is not flat. More level is lost where it is low than at the bass resonance,
  where it is high. The response follows the impedance curve, and the volume control cannot correct that.
- **Heat.** A summer attic at 55 C raises the resistance of copper by about 14 % and lowers the current that the wire may
  carry by a third.

On long runs, the tilt is often the first limit you reach, before the loss in level.

## Walkthroughs

The outputs below are complete and a test compares them with the real command.

### The presets

```console
$ python3 -m garage_audio.speaker_wire_damping_engine presets
PASS  short-bench-14awg-copper         8 ohm bookshelf speaker on the workbench, 6 ft of 14 AWG
PASS  rafter-run-50ft-12awg-copper     8 ohm main speaker over the rafters, 50 ft of 12 AWG
WARN  rafter-run-50ft-16awg-cca-warn   sealed 8 ohm speaker with a flat impedance over the rafters, 50 ft of cheap 16 AWG CCA
FAIL  driveway-90ft-4ohm-18awg-fail    4 ohm speaker out on the driveway, 90 ft of 18 AWG
PASS  passive-subwoofer-40ft-10awg     passive 4 ohm subwoofer with 500 W, 40 ft of 10 AWG
PASS  biamp-tweeter-vs-woofer-split    bi-amped speaker, 25 ft: 12 AWG for the 4 ohm woofer, 16 AWG for the 8 ohm tweeter
PASS  hot-attic-55c-derating           8 ohm speaker through a summer attic at 55 C, 30 ft of 14 AWG
FAIL  overcurrent-ampacity-fail        4 ohm subwoofer with 1000 W on 6 ft of 18 AWG: hardly any loss, but far too much current
```

Exit status: `0`

### A run over the garage rafters

You want to hang an 8 ohm main speaker at the far end, 50 ft along the path of the cable. Ask before you buy:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine recommend --length-ft 50 --nominal-ohm 8 --z-min-ohm 6.2 --z-max-ohm 30 --amp-damping-factor 200 --power-w 100
Speaker wire recommendation: PASS
  Run          50 ft one way at 20 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 6.2 to 30 ohm, 100 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, ambient_c, target
  Criteria     loss <= 0.5 dB, damping factor >= 20, ripple <= 0.25 dB, current within the ampacity
  copper       12 AWG; thinner misses ripple
  cca          10 AWG; thinner misses ripple
  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict
   12  copper      0.1688    0.288    2.65       38.3      0.227  PASS
   10  cca         0.1686    0.287    2.65       38.4      0.227  PASS
Recommendations:
  - Use 12 AWG copper or thicker, or 10 AWG CCA or thicker.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

So 12 AWG copper it is. CCA (copper-clad aluminum) has to be one size thicker, 10 AWG, which is worth knowing when a cheap
spool looks like a bargain. This is what 16 AWG CCA does on the same length, even with a speaker that is easy to drive:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset rafter-run-50ft-16awg-cca-warn
Speaker wire: WARN (rafter-run-50ft-16awg-cca-warn)
  Run          50 ft one way at 20 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 7 to 14 ohm, 60 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, ambient_c, target
  Wire         16 AWG cca, 6.375 ohm per 1000 ft (1.000 of 20 C)
  Resistance   loop 0.6475 ohm, with the amplifier 0.6875 ohm
  Loss         0.814 dB at Z min, 0.716 dB nominal, 0.416 dB at Z max
  Power lost   8.47 % at Z min
  Damping      11.6 at the speaker
  Ripple       0.397 dB peak to peak
  Current      2.93 A RMS, 7.50 A allowed
Checks:
  [WARN] loss: 0.81 dB are lost at the minimum impedance of 7 ohm (limit 0.5 dB), and 8.5 % of the power heats the cable.
  [WARN] damping: The damping factor at the speaker is 11.6 (limit 20).
  [WARN] ripple: The level follows the impedance from 7 to 14 ohm by 0.40 dB (limit 0.25 dB).
  [PASS] current: 2.9 A RMS of 7.5 A allowed.
Recommendations:
  - Use 14 AWG copper or thicker, or 12 AWG CCA or thicker.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

It plays, but about 8 % of the power stays in the cable and the damping factor falls from 200 to below 12.

### A hot summer attic

The wire goes through an attic that reaches 55 C (131 F). Give the temperature of the hottest part of the run:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset hot-attic-55c-derating
Speaker wire: PASS (hot-attic-55c-derating)
  Run          30 ft one way at 55 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 6.4 to 28 ohm, 100 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, target
  Wire         14 AWG copper, 2.872 ohm per 1000 ft (1.138 of 20 C)
  Resistance   loop 0.1823 ohm, with the amplifier 0.2223 ohm
  Loss         0.297 dB at Z min, 0.238 dB nominal, 0.069 dB at Z max
  Power lost   2.77 % at Z min
  Damping      36.0 at the speaker
  Ripple       0.228 dB peak to peak
  Current      3.95 A RMS, 10.00 A allowed
Checks:
  [PASS] loss: 0.30 dB are lost at the minimum impedance of 6.4 ohm (limit 0.5 dB), and 2.8 % of the power heats the cable.
  [PASS] damping: The damping factor at the speaker is 36.0 (limit 20).
  [PASS] ripple: The level follows the impedance from 6.4 to 28 ohm by 0.23 dB (limit 0.25 dB).
  [PASS] current: 4.0 A RMS of 10.0 A allowed.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

The 15 A of 14 AWG are derated to 10 A, still far more than needed. The ripple is closer to its limit. With 5 ft more,
the heat decides which gauge you need. First at 20 C, and then at 55 C:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine recommend --preset hot-attic-55c-derating --length-ft 35 --ambient-c 20
Speaker wire recommendation: PASS (hot-attic-55c-derating)
  Run          35 ft one way at 20 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 6.4 to 28 ohm, 100 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, target
  Criteria     loss <= 0.5 dB, damping factor >= 20, ripple <= 0.25 dB, current within the ampacity
  copper       14 AWG; thinner misses ripple
  cca          12 AWG; thinner misses ripple
  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict
   14  copper      0.1867    0.302    2.84       35.3      0.232  PASS
   12  cca         0.1864    0.302    2.83       35.3      0.232  PASS
Recommendations:
  - Use 14 AWG copper or thicker, or 12 AWG CCA or thicker.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

```console
$ python3 -m garage_audio.speaker_wire_damping_engine recommend --preset hot-attic-55c-derating --length-ft 35
Speaker wire recommendation: PASS (hot-attic-55c-derating)
  Run          35 ft one way at 55 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 6.4 to 28 ohm, 100 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, target
  Criteria     loss <= 0.5 dB, damping factor >= 20, ripple <= 0.25 dB, current within the ampacity
  copper       12 AWG; thinner misses ripple
  cca          10 AWG; thinner misses ripple
  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict
   12  copper      0.1364    0.236    2.09       45.3      0.182  PASS
   10  cca         0.1366    0.236    2.09       45.3      0.182  PASS
Recommendations:
  - Use 12 AWG copper or thicker, or 10 AWG CCA or thicker.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

### A long driveway run to a 4 ohm speaker

A party on the driveway, 90 ft away, with a 4 ohm speaker and the 18 AWG wire that was in the drawer:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset driveway-90ft-4ohm-18awg-fail
Speaker wire: FAIL (driveway-90ft-4ohm-18awg-fail)
  Run          90 ft one way at 20 C, connectors 0.01 ohm
  Speaker      4 ohm nominal, 3.2 to 24 ohm, 75 W RMS
  Amplifier    damping factor 100
  Assumed      connector_ohm, ambient_c, target
  Wire         18 AWG copper, 6.385 ohm per 1000 ft (1.000 of 20 C)
  Resistance   loop 1.1593 ohm, with the amplifier 1.1993 ohm
  Loss         2.765 dB at Z min, 2.278 dB nominal, 0.424 dB at Z max
  Power lost   26.59 % at Z min
  Damping      3.3 at the speaker
  Ripple       2.341 dB peak to peak
  Current      4.84 A RMS, 7.00 A allowed
Checks:
  [FAIL] loss: 2.76 dB are lost at the minimum impedance of 3.2 ohm (limit 0.5 dB), and 26.6 % of the power heats the cable.
  [FAIL] damping: The damping factor at the speaker is 3.3 (limit 20).
  [FAIL] ripple: The level follows the impedance from 3.2 to 24 ohm by 2.34 dB (limit 0.25 dB).
  [PASS] current: 4.8 A RMS of 7.0 A allowed.
Recommendations:
  - No gauge from 10 to 22 AWG is good enough. Shorten the run, for example with the amplifier next to the speaker, or use a speaker of higher impedance.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `1`

Would thicker wire help? `compare` shows every gauge at once:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine compare --preset driveway-90ft-4ohm-18awg-fail
Speaker wire comparison, best wire: FAIL (driveway-90ft-4ohm-18awg-fail)
  Run          90 ft one way at 20 C, connectors 0.01 ohm
  Speaker      4 ohm nominal, 3.2 to 24 ohm, 75 W RMS
  Amplifier    damping factor 100
  Assumed      connector_ohm, ambient_c, target
  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict
   10  copper      0.1898    0.602    5.60       17.4      0.520  FAIL (loss, damping, ripple)
   12  copper      0.2958    0.867    8.46       11.9      0.746  FAIL (loss, damping, ripple)
   14  copper      0.4645    1.272   12.68        7.9      1.091  FAIL (loss, damping, ripple)
   16  copper      0.7329    1.879   18.63        5.2      1.604  FAIL (loss, damping, ripple)
   18  copper      1.1593    2.765   26.59        3.3      2.341  FAIL (loss, damping, ripple)
   20  copper      1.8370    4.009   36.47        2.1      3.355  FAIL (loss, damping, ripple)
   22  copper      2.9152    5.682   47.67        1.4      4.673  FAIL (loss, damping, ripple, current)
   10  cca         0.2954    0.866    8.45       11.9      0.745  FAIL (loss, damping, ripple)
   12  cca         0.4637    1.270   12.66        7.9      1.089  FAIL (loss, damping, ripple)
   14  cca         0.7314    1.876   18.60        5.2      1.601  FAIL (loss, damping, ripple)
   16  cca         1.1574    2.761   26.56        3.3      2.338  FAIL (loss, damping, ripple)
   18  cca         1.8343    4.004   36.44        2.1      3.351  FAIL (loss, damping, ripple)
   20  cca         2.9100    5.675   47.63        1.4      4.668  FAIL (loss, damping, ripple, current)
   22  cca         4.6214    7.807   59.09        0.9      6.265  FAIL (loss, damping, ripple, current)
Recommendations:
  - No gauge from 10 to 22 AWG is good enough. Shorten the run, for example with the amplifier next to the speaker, or use a speaker of higher impedance.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `1`

No gauge is enough. That is good to know before you buy 180 ft of anything. Two changes work. An 8 ohm speaker on
an amplifier with a damping factor of 200 instead of 100 passes on 10 AWG copper:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine recommend --length-ft 90 --nominal-ohm 8 --z-min-ohm 7 --z-max-ohm 40 --amp-damping-factor 200 --power-w 75
Speaker wire recommendation: PASS
  Run          90 ft one way at 20 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 7 to 40 ohm, 75 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, ambient_c, target
  Criteria     loss <= 0.5 dB, damping factor >= 20, ripple <= 0.25 dB, current within the ampacity
  copper       10 AWG; thinner misses ripple
  cca          no gauge is good enough; 10 AWG misses ripple
  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict
   10  copper      0.1898    0.281    2.64       34.8      0.231  PASS
   10  cca         0.2954    0.407    4.05       23.9      0.334  WARN (ripple)
Recommendations:
  - Use 10 AWG copper or thicker. No CCA gauge is thick enough.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

Or keep the 4 ohm speaker, use that better amplifier too, and move it so that only 30 ft of speaker wire are left:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine recommend --preset driveway-90ft-4ohm-18awg-fail --length-ft 30 --amp-damping-factor 200
Speaker wire recommendation: PASS (driveway-90ft-4ohm-18awg-fail)
  Run          30 ft one way at 20 C, connectors 0.01 ohm
  Speaker      4 ohm nominal, 3.2 to 24 ohm, 75 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, ambient_c, target
  Criteria     loss <= 0.5 dB, damping factor >= 20, ripple <= 0.25 dB, current within the ampacity
  copper       10 AWG; thinner misses ripple
  cca          no gauge is good enough; 10 AWG misses ripple
  AWG  material  loop ohm  loss dB  heat %         DF  ripple dB  verdict
   10  copper      0.0699    0.241    2.14       44.5      0.208  PASS
   10  cca         0.1051    0.333    3.18       32.0      0.288  WARN (ripple)
Recommendations:
  - Use 10 AWG copper or thicker. No CCA gauge is thick enough.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

For the long signal cable that this needs, see the [cabling advisor](cabling-advisor.md).

### A passive subwoofer

A 4 ohm subwoofer with 500 W has a low impedance, much current and a tall resonance peak:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset passive-subwoofer-40ft-10awg
Speaker wire: PASS (passive-subwoofer-40ft-10awg)
  Run          40 ft one way at 20 C, connectors 0.01 ohm
  Speaker      4 ohm nominal, 3.4 to 20 ohm, 500 W RMS
  Amplifier    damping factor 400
  Assumed      connector_ohm, ambient_c, target
  Wire         10 AWG copper, 0.9989 ohm per 1000 ft (1.000 of 20 C)
  Resistance   loop 0.0899 ohm, with the amplifier 0.0999 ohm
  Loss         0.252 dB at Z min, 0.214 dB nominal, 0.043 dB at Z max
  Power lost   2.58 % at Z min
  Damping      40.0 at the speaker
  Ripple       0.208 dB peak to peak
  Current      12.13 A RMS, 30.00 A allowed
Checks:
  [PASS] loss: 0.25 dB are lost at the minimum impedance of 3.4 ohm (limit 0.5 dB), and 2.6 % of the power heats the cable.
  [PASS] damping: The damping factor at the speaker is 40.0 (limit 20).
  [PASS] ripple: The level follows the impedance from 3.4 to 20 ohm by 0.21 dB (limit 0.25 dB).
  [PASS] current: 12.1 A RMS of 30.0 A allowed.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `0`

### A bi-amped speaker

The woofer and the tweeter have an amplifier channel and a cable each, so each is judged on its own. The woofer needs
12 AWG, and the tweeter is fine with 16 AWG:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset biamp-tweeter-vs-woofer-split
Speaker wire: PASS (biamp-tweeter-vs-woofer-split / woofer)
  Run          25 ft one way at 20 C, connectors 0.01 ohm
  Speaker      4 ohm nominal, 3.6 to 22 ohm, 150 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, ambient_c, target
  Wire         12 AWG copper, 1.588 ohm per 1000 ft (1.000 of 20 C)
  Resistance   loop 0.0894 ohm, with the amplifier 0.1094 ohm
  Loss         0.260 dB at Z min, 0.234 dB nominal, 0.043 dB at Z max
  Power lost   2.42 % at Z min
  Damping      36.6 at the speaker
  Ripple       0.217 dB peak to peak
  Current      6.45 A RMS, 20.00 A allowed
Checks:
  [PASS] loss: 0.26 dB are lost at the minimum impedance of 3.6 ohm (limit 0.5 dB), and 2.4 % of the power heats the cable.
  [PASS] damping: The damping factor at the speaker is 36.6 (limit 20).
  [PASS] ripple: The level follows the impedance from 3.6 to 22 ohm by 0.22 dB (limit 0.25 dB).
  [PASS] current: 6.5 A RMS of 20.0 A allowed.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.

Speaker wire: PASS (biamp-tweeter-vs-woofer-split / tweeter)
  Run          25 ft one way at 20 C, connectors 0.01 ohm
  Speaker      8 ohm nominal, 6 to 14 ohm, 30 W RMS
  Amplifier    damping factor 200
  Assumed      connector_ohm, ambient_c, target
  Wire         16 AWG copper, 4.016 ohm per 1000 ft (1.000 of 20 C)
  Resistance   loop 0.2108 ohm, with the amplifier 0.2508 ohm
  Loss         0.356 dB at Z min, 0.268 dB nominal, 0.154 dB at Z max
  Power lost   3.39 % at Z min
  Damping      31.9 at the speaker
  Ripple       0.201 dB peak to peak
  Current      2.24 A RMS, 10.00 A allowed
Checks:
  [PASS] loss: 0.36 dB are lost at the minimum impedance of 6 ohm (limit 0.5 dB), and 3.4 % of the power heats the cable.
  [PASS] damping: The damping factor at the speaker is 31.9 (limit 20).
  [PASS] ripple: The level follows the impedance from 6 to 14 ohm by 0.20 dB (limit 0.25 dB).
  [PASS] current: 2.2 A RMS of 10.0 A allowed.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.

Summary: PASS
  PASS  biamp-tweeter-vs-woofer-split / woofer
  PASS  biamp-tweeter-vs-woofer-split / tweeter
```

Exit status: `0`

The preset also states the 2000 Hz high-pass and the limiter of the tweeter, which are checked against the
[safety bounds](#safety-bounds). See the [bi-amp recipe](recipes/bi-amp.md) for the whole system.

### Short, but too thin for the current

A short run can have hardly any loss and still be wrong:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset overcurrent-ampacity-fail
Speaker wire: FAIL (overcurrent-ampacity-fail)
  Run          6 ft one way at 20 C, connectors 0.01 ohm
  Speaker      4 ohm nominal, 3.2 to 20 ohm, 1000 W RMS
  Amplifier    damping factor 400
  Assumed      connector_ohm, ambient_c, target
  Wire         18 AWG copper, 6.385 ohm per 1000 ft (1.000 of 20 C)
  Resistance   loop 0.0866 ohm, with the amplifier 0.0966 ohm
  Loss         0.258 dB at Z min, 0.207 dB nominal, 0.042 dB at Z max
  Power lost   2.64 % at Z min
  Damping      41.4 at the speaker
  Ripple       0.217 dB peak to peak
  Current      17.68 A RMS, 7.00 A allowed
Checks:
  [PASS] loss: 0.26 dB are lost at the minimum impedance of 3.2 ohm (limit 0.5 dB), and 2.6 % of the power heats the cable.
  [PASS] damping: The damping factor at the speaker is 41.4 (limit 20).
  [PASS] ripple: The level follows the impedance from 3.2 to 20 ohm by 0.22 dB (limit 0.25 dB).
  [FAIL] current: 17.7 A RMS of 7.0 A allowed.
Recommendations:
  - Do not use this wire at this power: it can overheat.
  - Use 12 AWG copper or thicker, or 10 AWG CCA or thicker.
Why it matters:
  - The resistance of the wire and the impedance of the speaker are a voltage divider. The impedance of a speaker is not flat: at the bass resonance it is high and little is lost, at the dip it is low and much is lost.
  - A long thin run therefore muddies the bass: the resonance gets louder than the rest, and the amplifier loses the grip (damping factor) that stops the cone.
  - The same divider tilts the midrange, because the level follows the impedance curve of the crossover. This ripple cannot be turned away with the volume; only less resistance (thicker, shorter, copper) removes it.
Read-only: nothing was changed. This is a calculation from stated values and not a measurement. The local electrical code decides on wire inside walls and ceilings.
```

Exit status: `1`

### Your own file

Save this as `run.json` and give it to `analyze`, `recommend` or `compare` with `--input run.json`, or pipe it to `--input -`:

```json
{
  "nominal_ohm": 8,
  "z_min_ohm": 6.2,
  "z_max_ohm": 30,
  "amp_damping_factor": 200,
  "power_w": 100,
  "runs": [
    {"label": "left", "length_ft": 50, "awg": 12},
    {"label": "right", "length_ft": 22, "awg": 14}
  ]
}
```

Unknown or repeated keys, text in place of numbers, more than 65536 bytes and deep nesting are refused.

## Presets

| Preset | Scenario | Verdict |
|---|---|---|
| `short-bench-14awg-copper` | 8 ohm bookshelf speaker on the workbench, 6 ft of 14 AWG | PASS |
| `rafter-run-50ft-12awg-copper` | 8 ohm main speaker over the rafters, 50 ft of 12 AWG | PASS |
| `rafter-run-50ft-16awg-cca-warn` | sealed 8 ohm speaker with a flat impedance over the rafters, 50 ft of cheap 16 AWG CCA | WARN |
| `driveway-90ft-4ohm-18awg-fail` | 4 ohm speaker out on the driveway, 90 ft of 18 AWG | FAIL |
| `passive-subwoofer-40ft-10awg` | passive 4 ohm subwoofer with 500 W, 40 ft of 10 AWG | PASS |
| `biamp-tweeter-vs-woofer-split` | bi-amped speaker, 25 ft: 12 AWG for the 4 ohm woofer, 16 AWG for the 8 ohm tweeter | PASS |
| `hot-attic-55c-derating` | 8 ohm speaker through a summer attic at 55 C, 30 ft of 14 AWG | PASS |
| `overcurrent-ampacity-fail` | 4 ohm subwoofer with 1000 W on 6 ft of 18 AWG: hardly any loss, but far too much current | FAIL |

## Wire reference

Resistance of **one** conductor at 20 C. For a run, multiply the one-way length by two.

| AWG | Copper ohm/1000 ft | Copper ohm/m | CCA ohm/1000 ft | CCA ohm/m | Copper A | CCA A |
|---|---|---|---|---|---|---|
| 10 | 0.9989 | 0.003277 | 1.5856 | 0.005202 | 30 | 23 |
| 12 | 1.5880 | 0.005210 | 2.5206 | 0.008270 | 20 | 15 |
| 14 | 2.5250 | 0.008284 | 4.0079 | 0.013149 | 15 | 10 |
| 16 | 4.0160 | 0.013176 | 6.3746 | 0.020914 | 10 | 7.5 |
| 18 | 6.3850 | 0.020948 | 10.1349 | 0.033251 | 7 | 5.5 |
| 20 | 10.1500 | 0.033301 | 16.1111 | 0.052858 | 5 | 3.9 |
| 22 | 16.1400 | 0.052953 | 25.6190 | 0.084052 | 3 | 2.3 |

- `ofhc` and `etp` count as copper. CCA has 63 % of the conductivity of copper, so its resistance is copper / 0.63.
- Resistance changes with temperature by 0.393 % per C for copper and 0.403 % per C for CCA, from the value at 20 C.
- **The ampacity columns are conservative values chosen for this engine.** Only those of 14, 12 and 10 AWG copper (15, 20 and
  30 A) equal the overcurrent limits of NEC 240.4(D). All others are not a code rating. Above 30 C they are multiplied with
  sqrt((75 - T) / 45), for insulation rated for 75 C. The rating of your cable and the local code prevail.

`thresholds` prints the same tables and all limits:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine thresholds
Verdicts:
  Loss at Z min    WARN above 0.5 dB (0.25 dB for reference), FAIL above 1 dB
  Damping factor   WARN below 20, FAIL below 10
  Ripple           WARN above 0.25 dB, FAIL above 0.5 dB
  Current          FAIL above the ampacity, which is derated above 30 C
Wire at 20 C, one conductor:
  AWG      mm     mm2  copper ohm/1000 ft  CCA ohm/1000 ft  copper A  CCA A
   10   2.588   5.261              0.9989           1.5856        30     23
   12   2.053   3.309              1.5880           2.5206        20     15
   14   1.628   2.081              2.5250           4.0079        15     10
   16   1.291   1.309              4.0160           6.3746        10    7.5
   18   1.024   0.823              6.3850          10.1349         7    5.5
   20   0.812   0.518             10.1500          16.1111         5    3.9
   22   0.644   0.326             16.1400          25.6190         3    2.3
Ampacity: Conservative values chosen for this engine. Copper 14, 12 and 10 AWG equal the overcurrent limits of NEC 240.4(D); all others are not a code rating.
Accepted values (outside is an error):
  length_ft          above 0 to 5000 ft
  length_m           above 0 to 1524 m
  nominal_ohm        0.5 to 1000 ohm
  z_min_ohm          0.4 to 1000 ohm
  z_max_ohm          0.5 to 10000 ohm
  amp_damping_factor 0.1 to 100000
  amp_output_ohm     0 to 100 ohm
  connector_ohm      0 to 10 ohm
  ambient_c          -20 to 60 C
  power_w            above 0 to 20000 W
  eq_gain_db         -120 to 0 dB
  limiter_dbfs       -12 to -0.1 dBFS
  sweep_dbfs         -120 to -12 dBFS
  identify_dbfs      -120 to -20 dBFS
  tweeter_hpf_hz     800 to 40000 Hz
  sub_delay_ms       0 to 20 ms
  playback_minutes   above 0 to 240 min
```

Exit status: `0`

## Verdicts

Meeting a limit exactly is within it. The worst check decides.

| Check | PASS | WARN | FAIL |
|---|---|---|---|
| Loss at the minimum impedance | up to 0.5 dB | above 0.5 dB | above 1.0 dB |
| The same with `--target reference` | up to 0.25 dB | above 0.25 dB | above 1.0 dB |
| Damping factor at the speaker | 20 or more | below 20 | below 10 |
| Ripple from the impedance curve | up to 0.25 dB | above 0.25 dB | above 0.5 dB |
| Current, if `--power-w` is given | up to the ampacity | - | above the ampacity |

| Quantity | Formula |
|---|---|
| Loop resistance | 2 x length x resistance at the temperature + connectors |
| Source resistance Rs | loop resistance + nominal impedance / damping factor of the amplifier |
| Loss | 20 log10((Zmin + Rs) / Zmin) |
| Power lost | 100 x loop / (Zmin + loop) |
| Damping factor at the speaker | nominal impedance / Rs |
| Ripple | loss at Zmin - loss at Zmax |
| Current | sqrt(RMS power / Zmin) |

Without a minimum impedance, 0.8 x nominal is assumed, and without a maximum 5 x nominal. The output lists what was assumed.
Take the real values from the data sheet or a measurement if you can: the maximum matters for the ripple. The impedance is
taken as resistive, and the heating of the wire by its own current is not included.

## Safety bounds

You can state these settings of your system next to the wire. They change no number here, but the engine refuses a value
outside of its bounds:

| Setting | Field | Allowed |
|---|---|---|
| EQ gain, cut only | `eq_gain_db` | <= 0 dB |
| Limiter ceiling | `limiter_dbfs` | -12.0 to -0.1 dBFS |
| Measurement sweep | `sweep_dbfs` | <= -12 dBFS |
| Identify tone | `identify_dbfs` | <= -20 dBFS |
| High-pass of a bi-amped tweeter | `tweeter_hpf_hz` | >= 800 Hz |
| Subwoofer delay | `sub_delay_ms` | 0 to 20 ms |
| Playback | `playback_minutes` | > 0 and <= 240 min |

Do not make up for lost level with an EQ boost. The engine refuses it:

```console
$ python3 -m garage_audio.speaker_wire_damping_engine analyze --preset rafter-run-50ft-12awg-copper --eq-gain-db 3
error: eq_gain_db: must be a finite number from -120 to 0 dB
```

Exit status: `2`

Turn the amplifier off and unplug it before you touch any wiring. Inside walls and ceilings, use cable that is rated for it,
such as CL2 or CL3, as your local code requires.

## Who this helps

- **You are about to buy wire.** `recommend` can save you from a spool that is too thin, and from paying for one that is
  thicker than you need.
- **The bass in the garage is looser than it was in the house.** `analyze` with the old and the new length shows how much of
  the damping is left.
- **You found a cheap spool of CCA.** `compare` puts it next to copper on your run.
- **You are planning a bi-amped system.** Judge the woofer and the tweeter cable on their own.
- **You keep your setup in scripts.** `--json` and the exit status let a check fail when a planned run is too thin.

## Use it, test it, improve it

Try it with the longest run in your garage today. Measure along the path of the cable, not through the air:

```sh
python3 -m garage_audio.speaker_wire_damping_engine recommend --length-ft 50 --nominal-ohm 8 --power-w 100
```

Then run the tests, which open no audio device:

```sh
python3 scripts/run-synthetic-tests speaker_wire_damping_engine.py
```

Is a number wrong, or is your garage not covered? [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with
the command and its output. New presets and fixes are welcome as
[pull requests](https://github.com/blankenshipz/garage-audio/pulls).
