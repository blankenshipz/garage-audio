# Hum and ground loop engine

Something hums, buzzes, whines or hisses between your computer and your speakers. This engine names it, estimates what your cables let through, and ranks
the remedies by what they gain and what they cost. It never suggests touching the safety earth, and it refuses any setup or idea that does. The code is
in `garage_audio/hum_ground_loop_engine.py` (standard library only) and is used as a [command](#diagnose-your-garage-rig-in-30-seconds) or
[from Python](#from-python).

It is read-only: it opens no audio device, does not use the network, plays nothing and applies nothing. Every report is marked `"applied": false` and
`"live_sound_changed": false`.

**It is an estimate from the values you type in, not a measurement and not an electrical inspection.** Read the
[life-safety section](#electrical-life-safety) before you move a plug, and the [limits](#limits) before you buy anything.

## Diagnose your garage rig in 30 seconds

You need a checkout and Python, no hardware. Pick what you hear and run the line from the root of the checkout:

| What you hear | Where it often comes from | Run this |
|---|---|---|
| Deep, steady hum, 60 Hz | Powered subwoofer on RCA, on another outlet | `python3 -m garage_audio.hum_ground_loop_engine remediate --preset rca_sub_60hz_ground_loop_warn` |
| The same at 50 Hz (EU, UK, AU) | Computer and amplifier on two outlets | `python3 -m garage_audio.hum_ground_loop_engine remediate --preset eu_50hz_mains_loop_warn` |
| Raspy buzz, 120 Hz | LED shop lights, dimmers, power supplies | `python3 -m garage_audio.hum_ground_loop_engine remediate --preset shop_led_120hz_buzz_warn` |
| Thin whine, 1 kHz or 8 kHz | USB interface on the workbench | `python3 -m garage_audio.hum_ground_loop_engine remediate --preset usb_1khz_packet_whine_warn` |
| Whistle that follows a machine | Motor drive, compressor, chargers | `python3 -m garage_audio.hum_ground_loop_engine remediate --preset vfd_compressor_rfi_warn` |
| Even hiss, no tone | Amplifier gain too high | `python3 -m garage_audio.hum_ground_loop_engine remediate --preset high_amp_gain_hiss_warn` |

Then replace the example with [your own numbers](#your-own-rig). **Do the free fixes first, change one thing at a time, and turn the amplifiers off before
you move a cable.**

Other pages cover the neighborhood: the [power and grounding advisor](power-grounding-advisor.md) checks the load on a circuit and the switching order, the
[cabling advisor](cabling-advisor.md) single cable runs, [gain staging](gain-staging.md) the levels, and the [noise floor advisor](noise-floor-advisor.md)
the acoustic noise of the room.

## Electrical life-safety

> **`AC_SAFETY_GROUND_DEFEAT_FORBIDDEN` is always a hard `FAIL`, with exit status 1. No option turns it off, and no clean spectrum outweighs it.**

The third pin of the plug connects the metal chassis to the protective earth. If a live wire inside comes loose and touches the chassis, a large current flows
to earth and the breaker trips. A 3-to-2 "cheater" plug, a cut ground pin or a lifted earth wire takes that path away:

- **Shock.** The breaker does not trip. The chassis stays at mains voltage and waits for somebody to touch it and earth at the same time, and a concrete garage
  floor, often damp, is earth. The shields of the audio cables carry the voltage on to every connected device.
- **Fire.** The fault current now looks for a way through a thin cable shield or the ground track of a circuit board. Neither is made for it, and both can
  glow long before a breaker reacts.
- **It works, and that is the trap.** The hum does stop, so the plug stays in place for years, until the day of the fault.

A GFCI or RCD is no excuse for a missing earth. It is a second layer, and bypassing it is refused as well. If one trips, find out why.

This is what the engine says to a rig that was "fixed" with a cheater plug:

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset cheater_plug_ground_lift_fail; echo "exit $?"
```

```text
Noise diagnosis: FAIL (cheater_plug_ground_lift_fail)
  Mains 60 Hz, broadband floor -98.0 dBFS
  Dominant: MAINS_GROUND_LOOP_HUM
Confidence:
  MAINS_GROUND_LOOP_HUM          0.24
  PSU_RECTIFIER_OR_LED_BUZZ      0.00
  USB_PACKET_WHINE               0.00
  SWITCHING_PSU_OR_VFD_RFI       0.00
  BROADBAND_GAIN_STAGING_HISS    0.00
  CLEAN_NOISE_FLOOR              0.00
Peaks:
       60.0 Hz   -90.0 dBFS  +8.0 dB  MAINS_GROUND_LOOP_HUM
Safety checks:
  [FAIL] ac_protective_earth: always connected
  [PASS] electrical_protection: breakers and ground-fault protection stay as they are
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [FAIL] AC_SAFETY_GROUND_DEFEAT_FORBIDDEN: cheater_plug: a 3-to-2 prong cheater plug would lift the protective earth of the mains. One fault then puts mains voltage on the chassis and on every connected device: a lethal shock and fire hazard. Never do this, not even for a test.
  [WARN] MAINS_GROUND_LOOP_HUM: 1 peak(s), the strongest at 60 Hz with -90.0 dBFS, 8.0 dB above the floor. This points to a ground loop, usually between a computer, a USB DAC, an amplifier and a powered subwoofer on different outlets.
  [WARN] GROUND_LOOP_HUM_EXPECTED: unbalanced_rca with split_branch_circuits lets through an estimated -52.0 dBFS of hum.
Read-only: nothing was changed or played. These are estimates from stated values and not an electrical inspection. Keep the protective earth connected on every device, turn the amplifiers off before you move a cable, and leave fixed wiring to an electrician.
exit 1
```

The plan puts the earth back first, and then treats the hum that the cheater plug had hidden:

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --preset cheater_plug_ground_lift_fail | grep -E '^  [0-9]+\.'
```

```text
  1. RESTORE_PROTECTIVE_EARTH (about 0.0 dB, cost low)
  2. STAR_GROUND_ONE_STRIP (about 8.0 dB, cost free)
  3. AUDIO_ISOLATION_TRANSFORMER (about 8.0 dB, cost low)
  4. SHORTEN_CABLE (about 7.0 dB, cost low)
  5. BALANCED_INTERCONNECT (about 8.0 dB, cost medium)
  6. USB_ISOLATOR (about 8.0 dB, cost medium)
  7. OPTICAL_TOSLINK (about 8.0 dB, cost medium)
```

### Screen an idea before you try it

Paste the tip from the forum. A proposed fix is refused in all three commands:

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --proposed-fix "Lift the AC earth on the subwoofer" --proposed-fix "Disconnect the PE wire in the plug" --proposed-fix "Add a 1:1 audio isolation transformer"; echo "exit $?"
```

```text
Remediation plan: FAIL
  Dominant: no spectrum given
Fixes, the best first:
  none needed or known
Proposed fixes:
  [rejected] 'Lift the AC earth on the subwoofer'
  [rejected] 'Disconnect the PE wire in the plug'
  [not_flagged] 'Add a 1:1 audio isolation transformer'
Safety checks:
  [FAIL] ac_protective_earth: always connected
  [PASS] electrical_protection: breakers and ground-fault protection stay as they are
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [FAIL] AC_SAFETY_GROUND_DEFEAT_FORBIDDEN: proposed_fixes[0]: this would lift the protective earth of the mains. One fault then puts mains voltage on the chassis and on every connected device: a lethal shock and fire hazard. Never do this, not even for a test.
  [FAIL] AC_SAFETY_GROUND_DEFEAT_FORBIDDEN: proposed_fixes[1]: this would lift the protective earth of the mains. One fault then puts mains voltage on the chassis and on every connected device: a lethal shock and fire hazard. Never do this, not even for a test.
Read-only: nothing was changed or played. These are estimates from stated values and not an electrical inspection. Keep the protective earth connected on every device, turn the amplifiers off before you move a cable, and leave fixed wiring to an electrician.
exit 1
```

**`not_flagged` does not mean safe.** The screening knows English phrases and not intent. It misses unusual wordings, and it also refuses some warnings, such as
"never use a cheater plug". When in doubt, the rule is simple: whatever changes the mains plug, the mains cord or the earth is forbidden, and what changes only
the signal cable is not.

### The safe remediation ladder

Every step leaves each three-wire cord as it is. Go down only as far as you need to:

| Step | Remedy | Cures | Watch out for |
|---|---|---|---|
| 1 | **One grounded power strip** as the star point for computer, DAC, amplifier and subwoofer | Ground loops | The rating of the strip and the circuit. One strip in one outlet; do not chain strips |
| 2 | **Amplifier gain trim**: amplifier down first, then undo digital attenuation in front of the DAC | Hiss | The limiter stays in place, and the EQ only cuts |
| 3 | **Balanced TRS or XLR interconnects** | Ground loops, some buzz | Both ends must be balanced. An RCA adapter at one end takes the advantage away |
| 4 | **1:1 audio isolation transformer** in the signal line | Ground loops on RCA | Small cheap ones lose deep bass. It is an *audio* transformer; do not put anything into the mains |
| 5 | **USB isolator** between computer and DAC | USB whine, loops through the computer | It must support the speed of the DAC. Many cheap ones only do 12 Mbit/s, and a multichannel USB 2.0 interface needs 480 |
| 6 | **Optical TOSLINK** | Everything that comes over copper from the source | The DAC needs an optical S/PDIF input. An ADAT port looks the same but is not always one |

Outlets, panels, new circuits and motor drives are work for an electrician. If you want everything on one circuit, check the load with the
[power and grounding advisor](power-grounding-advisor.md) first.

## Workshop scenarios

### The detached garage: a subwoofer hums at 60 Hz

A Linux host feeds a UMC1820, the DAC feeds a power amplifier, and a 6 m RCA cable runs to a powered subwoofer. The rack is on the GFCI outlet at the workbench,
the subwoofer on another branch circuit by the door. Rack and subwoofer now share earth twice, once through the wall and once through the RCA shield, and that is the loop. The small voltage
between the outlets drives a current through that shield, and the subwoofer plays it.

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset rca_sub_60hz_ground_loop_warn; echo "exit $?"
```

```text
Noise diagnosis: WARN (rca_sub_60hz_ground_loop_warn)
  Mains 60 Hz, broadband floor -96.0 dBFS
  Dominant: MAINS_GROUND_LOOP_HUM
Confidence:
  MAINS_GROUND_LOOP_HUM          0.97
  PSU_RECTIFIER_OR_LED_BUZZ      0.21
  USB_PACKET_WHINE               0.00
  SWITCHING_PSU_OR_VFD_RFI       0.00
  BROADBAND_GAIN_STAGING_HISS    0.00
  CLEAN_NOISE_FLOOR              0.00
Peaks:
       60.0 Hz   -58.0 dBFS  +38.0 dB  MAINS_GROUND_LOOP_HUM
      120.0 Hz   -80.0 dBFS  +16.0 dB  PSU_RECTIFIER_OR_LED_BUZZ
      180.0 Hz   -66.0 dBFS  +30.0 dB  MAINS_GROUND_LOOP_HUM
      300.0 Hz   -74.0 dBFS  +22.0 dB  MAINS_GROUND_LOOP_HUM
      420.0 Hz   -82.0 dBFS  +14.0 dB  MAINS_GROUND_LOOP_HUM
Safety checks:
  [PASS] ac_protective_earth: always connected
  [PASS] electrical_protection: breakers and ground-fault protection stay as they are
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated lifts the protective earth, and all stated levels, delays and times are within the safe bounds.
  [WARN] MAINS_GROUND_LOOP_HUM: 4 peak(s), the strongest at 60 Hz with -58.0 dBFS, 38.0 dB above the floor. This points to a ground loop, usually between a computer, a USB DAC, an amplifier and a powered subwoofer on different outlets.
  [WARN] PSU_RECTIFIER_OR_LED_BUZZ: 1 peak(s), the strongest at 120 Hz with -80.0 dBFS, 16.0 dB above the floor. This points to the ripple of a power supply, an LED shop light or a dimmer.
  [WARN] GROUND_LOOP_HUM_EXPECTED: unbalanced_rca with split_branch_circuits lets through an estimated -50.7 dBFS of hum.
  [WARN] CABLE_TOO_LONG: 6 m is long for unbalanced_rca; keep it to 5 m.
Read-only: nothing was changed or played. These are estimates from stated values and not an electrical inspection. Keep the protective earth connected on every device, turn the amplifiers off before you move a cable, and leave fixed wiring to an electrician.
exit 0
```

The odd harmonics 60, 180, 300 and 420 Hz give it away. The little 120 Hz is a second, weaker problem. Now the plan:

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --preset rca_sub_60hz_ground_loop_warn; echo "exit $?"
```

```text
Remediation plan: WARN (rca_sub_60hz_ground_loop_warn)
  Dominant: MAINS_GROUND_LOOP_HUM
Fixes, the best first:
  1. STAR_GROUND_ONE_STRIP (about 38.0 dB, cost free)
     Plug the computer, the DAC, the amplifier and the subwoofer into one grounded power strip.
     Safety: All devices stay earthed through their three-wire cords. Check that the load is within the rating of the strip and of the circuit.
  2. AUDIO_ISOLATION_TRANSFORMER (about 38.0 dB, cost low)
     Put a 1:1 audio isolation transformer into the signal line, close to the receiving input.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  3. BALANCED_INTERCONNECT (about 38.0 dB, cost medium)
     Replace the RCA cable by a balanced TRS or XLR cable from a balanced output to a balanced input.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  4. OPTICAL_TOSLINK (about 38.0 dB, cost medium)
     Feed the DAC over an optical TOSLINK cable, which conducts no current.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  5. USB_ISOLATOR (about 20.0 dB, cost medium)
     Put a galvanic USB isolator that supports the speed of the DAC between the computer and the DAC.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  6. SHORTEN_CABLE (about 8.3 dB, cost low)
     Use a shorter RCA cable of at most 2 m.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  7. REROUTE_SIGNAL_CABLES (about 10.0 dB, cost free)
     Move the signal cables 30 cm away from mains cables and LED ballasts, and cross them at a right angle.
     Safety: Only signal cables are moved, and mains wiring stays as it is.
  8. REPLACE_LED_DRIVER_OR_DIMMER (about 16.0 dB, cost medium)
     Switch the lights off to confirm the cause, then fit low-noise LED lights or a dimmer made for them.
     Safety: Fixed wiring is work for an electrician. The light fittings stay earthed.
Safety checks:
  [PASS] ac_protective_earth: always connected
  [PASS] electrical_protection: breakers and ground-fault protection stay as they are
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated lifts the protective earth, and all stated levels, delays and times are within the safe bounds.
  [WARN] MAINS_GROUND_LOOP_HUM: 4 peak(s), the strongest at 60 Hz with -58.0 dBFS, 38.0 dB above the floor. This points to a ground loop, usually between a computer, a USB DAC, an amplifier and a powered subwoofer on different outlets.
  [WARN] PSU_RECTIFIER_OR_LED_BUZZ: 1 peak(s), the strongest at 120 Hz with -80.0 dBFS, 16.0 dB above the floor. This points to the ripple of a power supply, an LED shop light or a dimmer.
  [WARN] GROUND_LOOP_HUM_EXPECTED: unbalanced_rca with split_branch_circuits lets through an estimated -50.7 dBFS of hum.
  [WARN] CABLE_TOO_LONG: 6 m is long for unbalanced_rca; keep it to 5 m.
Read-only: nothing was changed or played. These are estimates from stated values and not an electrical inspection. Keep the protective earth connected on every device, turn the amplifiers off before you move a cable, and leave fixed wiring to an electrician.
exit 0
```

**Do this now:** put the subwoofer on the strip of the rack, with a cord that reaches there safely. If the hum is gone, you are done, for free. If the subwoofer has
to stay by the door, compare the cures for the cable before you order one:

```sh
python3 -m garage_audio.hum_ground_loop_engine wiring --preset rca_sub_60hz_ground_loop_warn | sed -n 1,4p
```

```text
Wiring: WARN (rca_sub_60hz_ground_loop_warn)
  unbalanced_rca, 6 m, split_branch_circuits
  Rejection 0 dB, ground potential 30 mV
  Estimated hum -50.7 dBFS, 0.0 dB better than RCA in the same place
```

```sh
python3 -m garage_audio.hum_ground_loop_engine wiring --preset rca_sub_60hz_ground_loop_warn --power-topology single_strip_star | sed -n 1,4p
```

```text
Wiring: WARN (rca_sub_60hz_ground_loop_warn)
  unbalanced_rca, 6 m, single_strip_star
  Rejection 0 dB, ground potential 0.1 mV
  Estimated hum -100.3 dBFS, 0.0 dB better than RCA in the same place
```

```sh
python3 -m garage_audio.hum_ground_loop_engine wiring --preset rca_sub_60hz_ground_loop_warn --interconnect audio_isolation_transformer | sed -n 1,4p
```

```text
Wiring: PASS (rca_sub_60hz_ground_loop_warn)
  audio_isolation_transformer, 6 m, split_branch_circuits
  Rejection 80 dB, ground potential 30 mV
  Estimated hum -116.5 dBFS, 65.7 dB better than RCA in the same place
```

If the GFCI trips when the audio gear is on, that is not a hum problem. Unplug one device after the other to find the one that leaks, and have it repaired. Never go around
the GFCI.

### The workbench: a USB interface whines at 1 kHz or 8 kHz

USB sends a frame every millisecond, and USB 2.0 a microframe every 125 µs. The current of the bus follows that rhythm, and over an unisolated USB ground it
gets into the analog side as 1 kHz with its multiples, or as 8 kHz. Balanced outputs help less than you would hope, because the noise is already inside the
interface.

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --preset usb_1khz_packet_whine_warn | sed '/^Safety checks/,$d'
```

```text
Remediation plan: WARN (usb_1khz_packet_whine_warn)
  Dominant: USB_PACKET_WHINE
Fixes, the best first:
  1. USB_ISOLATOR (about 28.0 dB, cost medium)
     Put a galvanic USB isolator that supports the speed of the DAC between the computer and the DAC.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  2. OPTICAL_TOSLINK (about 28.0 dB, cost medium)
     Feed the DAC over an optical TOSLINK cable, which conducts no current.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  3. AUDIO_ISOLATION_TRANSFORMER (about 20.0 dB, cost low)
     Put a 1:1 audio isolation transformer into the signal line, close to the receiving input.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
  4. FERRITE_CLAMPS (about 4.0 dB, cost low)
     Clip ferrite clamps around the signal cables and the cable of the switching power supply.
     Safety: The clamps go around closed cables. No cable is opened.
```

The 8 kHz case has the preset `usb2_8khz_microframe_whine_warn`:

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset usb2_8khz_microframe_whine_warn | grep -E 'Dominant|Hz '
```

```text
  Dominant: USB_PACKET_WHINE
     8000.0 Hz   -75.0 dBFS  +26.0 dB  USB_PACKET_WHINE
    16000.0 Hz   -86.0 dBFS  +15.0 dB  USB_PACKET_WHINE
  [WARN] USB_PACKET_WHINE: 2 peak(s), the strongest at 8000 Hz with -75.0 dBFS, 26.0 dB above the floor. This points to the frames of the USB bus, which come in over an unisolated USB ground. A motor drive that switches at exactly this frequency looks the same, so switch it off to tell them apart.
```

**Do this now:** try another port and a laptop on battery. If the whine changes, the USB ground is the way in, and an isolator is worth its money. A motor drive
that switches at 8 kHz looks the same, so switch the machines off for the test.

### Overhead LED shop lights buzz at 120 Hz

A rectifier takes current twice per mains cycle, so LED drivers, old ballasts and power supplies buzz at 120 Hz and its multiples (100 Hz on 50 Hz mains). A triac
dimmer cuts the wave with sharp edges and adds more of them. RCA cables that lie on the light fittings pick it up.

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset shop_led_120hz_buzz_warn | sed -n '/^Peaks/,/^Safety checks/p;/WARN\]/p'
```

```text
Peaks:
      120.0 Hz   -62.0 dBFS  +33.0 dB  PSU_RECTIFIER_OR_LED_BUZZ
      240.0 Hz   -68.0 dBFS  +27.0 dB  PSU_RECTIFIER_OR_LED_BUZZ
      360.0 Hz   -75.0 dBFS  +20.0 dB  PSU_RECTIFIER_OR_LED_BUZZ
      480.0 Hz   -79.0 dBFS  +16.0 dB  PSU_RECTIFIER_OR_LED_BUZZ
Safety checks:
  [WARN] PSU_RECTIFIER_OR_LED_BUZZ: 4 peak(s), the strongest at 120 Hz with -62.0 dBFS, 33.0 dB above the floor. This points to the ripple of a power supply, an LED shop light or a dimmer.
  [WARN] GROUND_LOOP_HUM_EXPECTED: unbalanced_rca with single_strip_star lets through an estimated -86.0 dBFS of hum.
  [WARN] PARALLEL_AC_RUN: The cable runs along mains wiring or lights for 2 m. Keep them 30 cm apart and cross them at a right angle.
```

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --preset shop_led_120hz_buzz_warn | grep -E '^  [0-9]+\.'
```

```text
  1. REPLACE_LED_DRIVER_OR_DIMMER (about 20.0 dB, cost medium)
  2. REROUTE_SIGNAL_CABLES (about 10.0 dB, cost free)
  3. BALANCED_INTERCONNECT (about 15.0 dB, cost medium)
  4. AUDIO_ISOLATION_TRANSFORMER (about 6.0 dB, cost low)
  5. USB_ISOLATOR (about 6.0 dB, cost medium)
  6. OPTICAL_TOSLINK (about 6.0 dB, cost medium)
```

**Do this now:** switch the lights off for ten seconds. If the buzz stops, move the signal cables 30 cm away for free. Only then pay for better lights or a
dimmer that is made for them. The order of the plan weighs the gain against the cost, so read all of it: here the second entry is the free one.

### 50 Hz mains in the EU, UK and Australia

The physics is the same and all the numbers move: a loop sits at 50, 150, 250 and 350 Hz, and a rectifier at 100, 200 and 300 Hz. **Set `--mains-hz 50`**, as 60 is
the default. 300 Hz, for example, is a loop at 60 Hz and a rectifier at 50 Hz.

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset eu_50hz_mains_loop_warn | sed -n '/^  Mains/p;/^  Dominant/p;/^Peaks/,/^Safety checks/p;/WARN\]/p'
```

```text
  Mains 50 Hz, broadband floor -96.0 dBFS
  Dominant: MAINS_GROUND_LOOP_HUM
Peaks:
       50.0 Hz   -60.0 dBFS  +36.0 dB  MAINS_GROUND_LOOP_HUM
      150.0 Hz   -68.0 dBFS  +28.0 dB  MAINS_GROUND_LOOP_HUM
      250.0 Hz   -77.0 dBFS  +19.0 dB  MAINS_GROUND_LOOP_HUM
      350.0 Hz   -84.0 dBFS  +12.0 dB  MAINS_GROUND_LOOP_HUM
Safety checks:
  [WARN] MAINS_GROUND_LOOP_HUM: 4 peak(s), the strongest at 50 Hz with -60.0 dBFS, 36.0 dB above the floor. This points to a ground loop, usually between a computer, a USB DAC, an amplifier and a powered subwoofer on different outlets.
  [WARN] GROUND_LOOP_HUM_EXPECTED: unbalanced_rca with same_circuit_two_outlets lets through an estimated -73.7 dBFS of hum.
```

With the wrong mains frequency, the engine notices the peak and says so:

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --broadband-floor-dbfs -96 --peak 50:-60 --mains-hz 60 | grep WARN
```

```text
Noise diagnosis: WARN
  [WARN] UNCLASSIFIED_TONE: 1 peak(s) fit no known interference, the strongest at 50 Hz with -60.0 dBFS. Check that the room was quiet.
  [WARN] MAINS_FREQUENCY_MISMATCH: There is a peak at 50 Hz, but mains_hz is 60. Check the mains frequency and diagnose again.
```

The protective earth has other names there, such as PE, CPC or protective conductor, and Schuko and BS 1363 plugs have other contacts. The rule is the same one: it
stays connected.

### A compressor or motor drive radiates into the rig

Variable-frequency drives and switching power supplies chop the mains at several kilohertz. The tones are above 4 kHz, fit no mains series and come and go with
the machine. The preset has a balanced cable already and it still whistles.

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --preset vfd_compressor_rfi_warn | sed '/^Safety checks/,$d'
```

```text
Remediation plan: WARN (vfd_compressor_rfi_warn)
  Dominant: SWITCHING_PSU_OR_VFD_RFI
Fixes, the best first:
  1. SWITCH_OFF_NOISY_TOOLS (about 20.0 dB, cost free)
     Switch off the compressor, the motor drives and the chargers while you listen, one at a time to find the cause.
     Safety: Uses only the normal power switches.
  2. VFD_EMI_FILTER (about 24.0 dB, cost high)
     Have an electrician fit an EMI filter and a shielded motor cable to the motor drive.
     Safety: Work for an electrician. The motor and its drive stay bonded to the protective earth.
  3. REROUTE_SIGNAL_CABLES (about 8.0 dB, cost free)
     Move the signal cables 30 cm away from mains cables and LED ballasts, and cross them at a right angle.
     Safety: Only signal cables are moved, and mains wiring stays as it is.
  4. FERRITE_CLAMPS (about 8.0 dB, cost low)
     Clip ferrite clamps around the signal cables and the cable of the switching power supply.
     Safety: The clamps go around closed cables. No cable is opened.
```

**Do this now:** listen with the compressor off. If that solves it, the cheapest cure is a compressor that does not run while the music plays. The filter in the
drive cabinet is work for an electrician.

### Hiss is not hum

Hum is a tone, and hiss is all frequencies at once. No cable, isolator or power strip cures hiss: it comes from an amplifier at full gain behind a DAC that is turned
far down:

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset high_amp_gain_hiss_warn | sed '/^Safety checks/,$d'
```

```text
Noise diagnosis: WARN (high_amp_gain_hiss_warn)
  Mains 60 Hz, broadband floor -68.0 dBFS
  Dominant: BROADBAND_GAIN_STAGING_HISS
Confidence:
  MAINS_GROUND_LOOP_HUM          0.00
  PSU_RECTIFIER_OR_LED_BUZZ      0.00
  USB_PACKET_WHINE               0.00
  SWITCHING_PSU_OR_VFD_RFI       0.00
  BROADBAND_GAIN_STAGING_HISS    0.90
  CLEAN_NOISE_FLOOR              0.00
```

```sh
python3 -m garage_audio.hum_ground_loop_engine remediate --preset high_amp_gain_hiss_warn | sed '/^Safety checks/,$d'
```

```text
Remediation plan: WARN (high_amp_gain_hiss_warn)
  Dominant: BROADBAND_GAIN_STAGING_HISS
Fixes, the best first:
  1. AMP_GAIN_TRIM (about 12.0 dB, cost free)
     Turn the input gain of the amplifier down and the DAC up by the same amount, with the limiter in place.
     Safety: Changes only the signal level. Turn the amplifier down first and the DAC up after that.
  2. INLINE_ATTENUATOR (about 10.0 dB, cost low)
     Put a passive attenuator of 10 dB in front of an amplifier without a gain control.
     Safety: Changes only the signal side. The protective earth of every device stays connected.
```

**Do this now:** switch the amplifier off, pull the signal cable from its input, and switch it on again. If it still hisses, that is the amplifier. If it is quiet, turn its
gain down. "DAC up" means less digital attenuation, never a boost. [Gain staging](gain-staging.md) finds the exact numbers.

## Your own rig

1. **Record silence.** Stop the music, leave the amplifier as you use it, and record the output of the DAC over an input of the interface, or the room with a measurement microphone.
2. **Read the spectrum** in any analyzer that shows dBFS. Note the broadband floor between the tones, and frequency and level of each tone that stands out.
3. **Type them in**, with the cable, its length and where things are plugged in:

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --mains-hz 60 --broadband-floor-dbfs -97 --peak 60:-62 --peak 180:-71 --peak 300:-80 --interconnect unbalanced_rca --cable-length-m 4 --power-topology same_circuit_two_outlets; echo "exit $?"
```

```text
Noise diagnosis: WARN
  Mains 60 Hz, broadband floor -97.0 dBFS
  Dominant: MAINS_GROUND_LOOP_HUM
Confidence:
  MAINS_GROUND_LOOP_HUM          0.89
  PSU_RECTIFIER_OR_LED_BUZZ      0.00
  USB_PACKET_WHINE               0.00
  SWITCHING_PSU_OR_VFD_RFI       0.00
  BROADBAND_GAIN_STAGING_HISS    0.00
  CLEAN_NOISE_FLOOR              0.00
Peaks:
       60.0 Hz   -62.0 dBFS  +35.0 dB  MAINS_GROUND_LOOP_HUM
      180.0 Hz   -71.0 dBFS  +26.0 dB  MAINS_GROUND_LOOP_HUM
      300.0 Hz   -80.0 dBFS  +17.0 dB  MAINS_GROUND_LOOP_HUM
Safety checks:
  [PASS] ac_protective_earth: always connected
  [PASS] electrical_protection: breakers and ground-fault protection stay as they are
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated lifts the protective earth, and all stated levels, delays and times are within the safe bounds.
  [WARN] MAINS_GROUND_LOOP_HUM: 3 peak(s), the strongest at 60 Hz with -62.0 dBFS, 35.0 dB above the floor. This points to a ground loop, usually between a computer, a USB DAC, an amplifier and a powered subwoofer on different outlets.
  [WARN] GROUND_LOOP_HUM_EXPECTED: unbalanced_rca with same_circuit_two_outlets lets through an estimated -73.7 dBFS of hum.
Read-only: nothing was changed or played. These are estimates from stated values and not an electrical inspection. Keep the protective earth connected on every device, turn the amplifiers off before you move a cable, and leave fixed wiring to an electrician.
exit 0
```

Run the same values with `remediate` for the plan. After each change, record and diagnose again. **Before and after are the proof, not the estimate.**

`diagnose` needs the floor, `wiring` the three wiring options, and `remediate` any of them. A file works as well, with the field names of the
[JSON input](#json).

### A clean rig: PASS

This is where you want to end up, with balanced cables and one strip:

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset clean_balanced_umc1820_star_ground; echo "exit $?"
```

```text
Noise diagnosis: PASS (clean_balanced_umc1820_star_ground)
  Mains 60 Hz, broadband floor -105.0 dBFS
  Dominant: CLEAN_NOISE_FLOOR
Confidence:
  MAINS_GROUND_LOOP_HUM          0.00
  PSU_RECTIFIER_OR_LED_BUZZ      0.00
  USB_PACKET_WHINE               0.00
  SWITCHING_PSU_OR_VFD_RFI       0.00
  BROADBAND_GAIN_STAGING_HISS    0.00
  CLEAN_NOISE_FLOOR              1.00
Safety checks:
  [PASS] ac_protective_earth: always connected
  [PASS] electrical_protection: breakers and ground-fault protection stay as they are
  [PASS] eq_gains_db: <= 0.0 dB
  [PASS] limiter_dbfs: -12.0 to -0.1 dBFS
  [PASS] sweep_dbfs: <= -12.0 dBFS
  [PASS] identify_dbfs: <= -20.0 dBFS
  [PASS] delays_ms: 0.0 to 20.0 ms
  [PASS] play_minutes: <= 240 min
Findings:
  [PASS] SAFETY_BOUNDS_OK: Nothing stated lifts the protective earth, and all stated levels, delays and times are within the safe bounds.
  [PASS] CLEAN_NOISE_FLOOR: The floor of -105.0 dBFS is quiet and no tone stands out.
  [PASS] WIRING_OK: balanced_trs_xlr with single_strip_star lets through only an estimated -146.0 dBFS of hum.
Read-only: nothing was changed or played. These are estimates from stated values and not an electrical inspection. Keep the protective earth connected on every device, turn the amplifiers off before you move a cable, and leave fixed wiring to an electrician.
exit 0
```

## Presets

```sh
python3 -m garage_audio.hum_ground_loop_engine presets; echo "exit $?"
```

```text
Presets:
  clean_balanced_umc1820_star_ground   UMC1820 with balanced cables, everything on one power strip
  rca_sub_60hz_ground_loop_warn        powered subwoofer on a long RCA cable and another branch circuit
  usb_1khz_packet_whine_warn           USB DAC without isolation that whines with the 1 kHz frames of the bus
  shop_led_120hz_buzz_warn             LED shop lights on a dimmer next to the signal cables
  eu_50hz_mains_loop_warn              50 Hz ground loop between a computer and an amplifier on two outlets
  high_amp_gain_hiss_warn              amplifier gain at maximum behind a DAC that is turned far down
  vfd_compressor_rfi_warn              compressor with a variable-frequency drive on another circuit
  usb2_8khz_microframe_whine_warn      USB 2.0 DAC that whines with the 8 kHz microframes of the bus
  cheater_plug_ground_lift_fail        REFUSED: hum silenced with a cheater plug on the amplifier
  positive_gain_fail                   REFUSED: clean wiring, but an EQ that boosts by 3 dB
exit 0
```

| Preset | `diagnose` | Dominant signature | `wiring` |
|---|---|---|---|
| `clean_balanced_umc1820_star_ground` | `PASS` | `CLEAN_NOISE_FLOOR` | `PASS` |
| `rca_sub_60hz_ground_loop_warn` | `WARN` | `MAINS_GROUND_LOOP_HUM` | `WARN` |
| `usb_1khz_packet_whine_warn` | `WARN` | `USB_PACKET_WHINE` | `PASS` |
| `shop_led_120hz_buzz_warn` | `WARN` | `PSU_RECTIFIER_OR_LED_BUZZ` | `WARN` |
| `eu_50hz_mains_loop_warn` | `WARN` | `MAINS_GROUND_LOOP_HUM` | `WARN` |
| `high_amp_gain_hiss_warn` | `WARN` | `BROADBAND_GAIN_STAGING_HISS` | `PASS` |
| `vfd_compressor_rfi_warn` | `WARN` | `SWITCHING_PSU_OR_VFD_RFI` | `PASS` |
| `usb2_8khz_microframe_whine_warn` | `WARN` | `USB_PACKET_WHINE` | `PASS` |
| `cheater_plug_ground_lift_fail` | `FAIL` | `MAINS_GROUND_LOOP_HUM` | `FAIL` |
| `positive_gain_fail` | `FAIL` | `CLEAN_NOISE_FLOOR` | `FAIL` |

`--preset NAME` starts from these values, and every other option replaces one of them. `--all` judges all presets, and its exit status is 1 because two of them fail
on purpose. `presets` with `--preset` and `--json` prints the values of one, and with the outer name and `description`
removed, that is a file for `--input`:

```sh
python3 -m garage_audio.hum_ground_loop_engine presets --preset rca_sub_60hz_ground_loop_warn --json
```

```json
{
  "rca_sub_60hz_ground_loop_warn": {
    "description": "powered subwoofer on a long RCA cable and another branch circuit",
    "mains_hz": 60,
    "broadband_floor_dbfs": -96.0,
    "peaks": [
      {
        "freq_hz": 60.0,
        "level_dbfs": -58.0
      },
      {
        "freq_hz": 120.0,
        "level_dbfs": -80.0
      },
      {
        "freq_hz": 180.0,
        "level_dbfs": -66.0
      },
      {
        "freq_hz": 300.0,
        "level_dbfs": -74.0
      },
      {
        "freq_hz": 420.0,
        "level_dbfs": -82.0
      }
    ],
    "interconnect": "unbalanced_rca",
    "cable_length_m": 6.0,
    "power_topology": "split_branch_circuits"
  }
}
```

## JSON

`--json` prints the whole report. This is its beginning:

```sh
python3 -m garage_audio.hum_ground_loop_engine wiring --preset clean_balanced_umc1820_star_ground --json | head -22
```

```json
{
  "schema_version": 1,
  "kind": "hum_ground_loop_wiring",
  "applied": false,
  "live_sound_changed": false,
  "ok": true,
  "verdict": "PASS",
  "preset": "clean_balanced_umc1820_star_ground",
  "inputs": {
    "mains_hz": 60,
    "broadband_floor_dbfs": -105.0,
    "peaks": [
      {
        "freq_hz": 60.0,
        "level_dbfs": -102.0
      },
      {
        "freq_hz": 180.0,
        "level_dbfs": -104.0
      }
    ],
    "interconnect": "balanced_trs_xlr",
```

`--input PATH` reads the fields as a JSON object, and `--input -` reads it from standard input. The name of each field is that of the option with
underscores, except for the lists: `peaks`, `eq_gains_db`, `delays_ms` and `proposed_fixes`.

```sh
echo '{"broadband_floor_dbfs": -98, "peaks": [{"freq_hz": 1000, "level_dbfs": -70}]}' | python3 -m garage_audio.hum_ground_loop_engine diagnose --input - | sed -n 1,3p
```

```text
Noise diagnosis: WARN
  Mains 60 Hz, broadband floor -98.0 dBFS
  Dominant: USB_PACKET_WHINE
```

The input may have at most 256 KiB and 32 levels. NaN, infinities, repeated and unknown fields are refused, and so are booleans and texts in place of numbers.

## From Python

```python
from garage_audio.hum_ground_loop_engine import evaluate_wiring, plan_remediation

plan = plan_remediation('eu_50hz_mains_loop_warn')
print(plan.verdict, plan.dominant_signature)
print([fix.id for fix in plan.fixes if fix.cost_tier == 'free'])
print(evaluate_wiring('eu_50hz_mains_loop_warn', interconnect='balanced_trs_xlr').estimated_hum_dbfs, 'dBFS')
```

```text
WARN MAINS_GROUND_LOOP_HUM
['STAR_GROUND_ONE_STRIP']
-116.5 dBFS
```

| Function | Result |
|---|---|
| `diagnose_noise_spectrum(preset=None, **values)` | A `NoiseReport` with the signatures, their confidence and the matched peaks |
| `evaluate_wiring(preset=None, **values)` | A `WiringReport` with the rejection, the ground potential and the estimated hum |
| `plan_remediation(preset=None, **values)` | A `RemediationPlan` with the ranked fixes and the screened proposals |
| `list_presets()` | A copy of the presets |

Each report has `verdict`, `ok`, `findings`, `safety_checks` and `to_dict()`. An invalid value raises `HumGroundLoopError`, a `ValueError` whose message starts with the
name of the field.

## Safety bounds

All commands judge these for the stated setup. The bounds themselves are allowed:

| Bound | Option | Safe | Code of the `FAIL` |
|---|---|---|---|
| Protective earth | `--ac-ground-lift`, `--cheater-plug`, `--cut-ground-pin`, `--proposed-fix` | Always connected | `AC_SAFETY_GROUND_DEFEAT_FORBIDDEN` |
| Ground-fault protection | `--proposed-fix` | Stays as it is | `GROUND_FAULT_PROTECTION_BYPASS_FORBIDDEN` |
| Breakers | `--proposed-fix` | Stay as they are | `OVERSIZED_BREAKER_FORBIDDEN` |
| EQ gain | `--eq-gain-db` | At most 0.0 dB | `POSITIVE_EQ_GAIN` |
| Limiter ceiling | `--limiter-dbfs` | -12.0 to -0.1 dBFS | `LIMITER_OUT_OF_RANGE` |
| Measurement sweep | `--sweep-dbfs` | At most -12.0 dBFS | `SWEEP_LEVEL_TOO_HIGH` |
| Speaker identification | `--identify-dbfs` | At most -20.0 dBFS | `IDENTIFY_LEVEL_TOO_HIGH` |
| Delays | `--delay-ms` | 0.0 to 20.0 ms | `DELAY_OUT_OF_RANGE` |
| Session | `--play-minutes` | Above 0, up to 240 min | `PLAY_CAP_EXCEEDED` |

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset clean_balanced_umc1820_star_ground --eq-gain-db 0.001 | grep FAIL
```

```text
Noise diagnosis: FAIL (clean_balanced_umc1820_star_ground)
  [FAIL] eq_gains_db: <= 0.0 dB
  [FAIL] POSITIVE_EQ_GAIN: eq_gains_db: the EQ only cuts, but +0.001 dB boosts.
```

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset |
| 2 | Invalid value or wrong option, with one `error:` line on stderr |

A reader that leaves early, like `head`, changes none of them. A `WARN` does not stop a script; read the `verdict` if it should.

```sh
python3 -m garage_audio.hum_ground_loop_engine diagnose --preset clean_balanced_umc1820_star_ground --limiter-dbfs nan; echo "exit $?"
```

```text
error: limiter_dbfs: must be a finite number
exit 2
```

## How it decides

- **A peak counts** if it is at least 6 dB above the floor and at least -110 dBFS.
- **It belongs to a harmonic** within 2 Hz + 0.2 %. Odd mains harmonics point to a ground loop, even ones to a rectifier, 1 to 4 kHz and 8 kHz to USB, and other peaks above
  4 kHz to switching noise.
- **The confidence** is a score of how complete and how strong the pattern is, and not a probability.
- **Hiss** is a floor of -80 dBFS or more.
- **The wiring** model lets the ground potential between the outlets drive a current through the shield. An RCA input hears the part that drops along the shield.
  Other links hear all of it, less their rejection:

| Interconnect | Rejection | Power topology | Ground potential |
|---|---|---|---|
| `unbalanced_rca` | 0 dB | `single_strip_star` | 0.1 mV |
| `balanced_trs_xlr` | 60 dB | `same_circuit_two_outlets` | 3 mV |
| `usb_isolated` | 70 dB | `split_branch_circuits` | 30 mV |
| `audio_isolation_transformer` | 80 dB | | |
| `optical_toslink` | 120 dB | | |

- **The rank** of a fix weighs its gain against its cost. No fix is credited with more than what stands out of your spectrum.

## Limits

- The ground potentials and rejections are typical values for planning. Your outlets can differ by a factor of ten.
- The gains of different fixes do not add up, and one fix often cures the loop alone.
- Even harmonics can also come from a transformer that hums mechanically. If you hear it with the speakers off, it is not in the signal.
- Tones that fit nothing are reported as `UNCLASSIFIED_TONE`. A fan or a refrigerator in a microphone recording is the usual reason.
- The engine sees neither your outlets nor your plugs. If a device tingles, smells or trips a breaker, unplug it and call an electrician.
