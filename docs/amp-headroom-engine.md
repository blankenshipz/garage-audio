# Amplifier headroom engine

Will this amplifier play your music loud enough without clipping, and what keeps the speakers alive if somebody turns the dial to the end? This
engine answers both **before you turn it**. From data sheet values it calculates the headroom for five kinds of music, finds a power supply that is too weak
or a load that is too low, and works out a cut-only trim and a limiter as a [CamillaDSP configuration](#camilladsp-workflow). The code is in
`garage_audio/amp_headroom_engine.py` (standard library only) and is used as a [command](#quickstart) or [from Python](#from-python).

It opens no audio device, does not use the network, plays nothing and applies nothing. It writes a file only if you name one with `emit-yaml --output`, and never
overwrites one. Every report is marked `"applied": false` and `"live_sound_changed": false`.

**It is a calculation from the values you type in, not a measurement.** Read the [limits of the model](#limits-of-the-model) too.

## Why check it first

| In the garage | What goes wrong | What the engine tells you |
|---|---|---|
| A small amplifier has to carry a party | It clips. The clipped peaks are full of harmonics, and a passive crossover leads them to the **tweeter** | [`TWEETER_CLIPPING_HAZARD`](#an-underpowered-amplifier-that-clips-fail), and by how many dB the target is too high |
| A TPA3255 board runs on the 24 V brick that was lying around | The board is sold as a 200 W amplifier, the brick feeds 53 W per channel | [`PSU_CURRENT_STARVED`](#the-same-board-on-a-24-v-5-a-brick-fail), with the watts that are left |
| A big PA amplifier drives small monitors | One wrong volume setting is several times the rated power | [A trim and a limiter](#an-overpowered-amplifier-on-small-monitors-warn) that hold the rating |
| A 4 ohm speaker dips to 2 ohm | The amplifier overheats or shuts down, also at low volume | [`IMPEDANCE_TOO_LOW`](#a-low-impedance-dip-fail). No DSP setting helps |

**Try it on your own system now.** You need the data sheets of the amplifier and the speakers, the label of the power supply and a few minutes. Start with a
[preset](#presets) that resembles your garage, then [enter your own values](#your-own-system).

Other pages look at the same system from another side:

- [Amplifier matching](amp-matching.md) covers the speaker cable, and [gain staging](gain-staging.md) the levels from the DAC to the amplifier.
- The [limiter advisor](limiter-advisor.md) adds the high-pass filters a driver needs, and the [driver excursion advisor](driver-excursion-advisor.md) the
  way of the cone.
- The [thermal compression advisor](thermal-compression-advisor.md) covers how hot the coil gets over hours, and the
  [power and grounding advisor](power-grounding-advisor.md) the mains circuit.

## Quickstart

Run every command from the root of the checkout. Nothing has to be installed.

```sh
python3 -m garage_audio.amp_headroom_engine presets
python3 -m garage_audio.amp_headroom_engine analyze --preset crown_xls1502_garage_mains
python3 -m garage_audio.amp_headroom_engine size-limiter --preset overpowered_amp_small_monitor_limiter
python3 -m garage_audio.amp_headroom_engine emit-yaml --preset overpowered_amp_small_monitor_limiter
```

| Command | What it prints |
|---|---|
| `presets` | The [presets](#presets) |
| `analyze` | Headroom for all genres, the safe settings and all checks |
| `size-limiter` | The safe settings only. It does not ask whether the target is reached |
| `emit-yaml` | The safe settings as a CamillaDSP configuration, if the analysis does not fail |

The outputs on this page are complete and unchanged; `tests/amp_headroom_engine.py` compares those of the presets with what the commands print.

## Worked examples

The values of the presets are typical ones for this kind of equipment. **Your data sheet comes first.**

### Crown XLS 1502 on garage mains: PASS

A pair of passive 12 inch PA speakers, 4 m away, with rock at an average of 98 dB SPL:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset crown_xls1502_garage_mains; echo "exit $?"
```

```text
Amplifier headroom: PASS (crown_xls1502_garage_mains)
  Speaker            2 x 8 ohm (minimum 6.2), 350 W continuous, 1400 W peak
  Target             98 dB SPL at 4 m, rock_pop_10db
  Level of 1 W       88.0 dB SPL
  Amplifier          300.0 W continuous, 300.0 W peak, limited by amp_rail
  Headroom           +4.7 dB, limited by amp_rail
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db     10.07      63.5     104.7     112.7      +6.7
  rock_pop_10db           10.07     100.7     102.7     112.7      +4.7
  podcast_speech_12db     10.07     159.6     100.7     112.7      +2.7
  jazz_acoustic_14db      10.07     253.0      98.7     112.7      +0.7
  classical_movie_18db    10.07     635.5      94.7     112.7      -3.3
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 30.9 dB gain, asks for 70.0 V RMS
  Amplifier clips    -3.10 dBFS
  Speaker is safe    -2.43 dBFS
  Preamp trim        -3.1 dB (exact -3.10 dB, limited by the amplifier)
  Limiter ceiling    -3.1 dBFS
  With both          at most 299.9 W per speaker, 102.7 dB SPL average
Checks:
  [PASS] AMP_CLIPPING_RISK: Peaks need 100.7 W and the average 10.1 W; the amplifier delivers 300.0 W peak and 300.0 W continuous (limit: amp_rail).
  [PASS] PSU_CURRENT_STARVED: There is no external DC supply to check.
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 6.2 ohm is within the 2 ohm rating of the amplifier.
  [PASS] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 300.0 W; it is rated for 350 W continuous and 1400 W peak.
  [PASS] TWEETER_CLIPPING_HAZARD: The amplifier does not clip hard at the target.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 0
```

- **Level of 1 W** is what you hear when each speaker gets one watt. The average of 98 dB takes only 10.1 W, but rock peaks 10 dB above that need 100.7 W.
- **Headroom** of +4.7 dB is what is left above the target before the peaks clip. The table shows the same target for other music: with a film of 18 dB crest, this
  system is 3.3 dB short.
- **Amplifier clips at -3.10 dBFS** means that a 2 V DAC at full scale asks for 70.0 V, while the amplifier can give 49.0 V. The last 3 dB of the volume control
  would only be distortion. The trim takes them away.

### TPA3255 on a 48 V 10 A brick: PASS

A class D board with 8 ohm bookshelf speakers at a workbench:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset tpa3255_48v_workshop_bookshelf; echo "exit $?"
```

```text
Amplifier headroom: PASS (tpa3255_48v_workshop_bookshelf)
  Speaker            2 x 8 ohm (minimum 6), 120 W continuous, 300 W peak
  Target             86 dB SPL at 2.5 m, rock_pop_10db
  Level of 1 W       82.1 dB SPL
  Amplifier          110.0 W continuous, 110.0 W peak, limited by amp_rail
  Power supply       211.2 W per channel, 30.5 V RMS, 5.9 A RMS
  Headroom           +6.5 dB, limited by amp_rail
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db      2.48      15.7      94.5     102.5      +8.5
  rock_pop_10db            2.48      24.8      92.5     102.5      +6.5
  podcast_speech_12db      2.48      39.3      90.5     102.5      +4.5
  jazz_acoustic_14db       2.48      62.4      88.5     102.5      +2.5
  classical_movie_18db     2.48     156.6      84.5     102.5      -1.5
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 21.5 dB gain, asks for 23.8 V RMS
  Amplifier clips    +1.92 dBFS
  Speaker is safe    +2.30 dBFS
  Preamp trim        0.0 dB (exact 0.00 dB, limited by the amplifier)
  Limiter ceiling    -1.0 dBFS
  With both          at most 56.1 W per speaker, 89.5 dB SPL average
Checks:
  [PASS] AMP_CLIPPING_RISK: Peaks need 24.8 W and the average 2.5 W; the amplifier delivers 110.0 W peak and 110.0 W continuous (limit: amp_rail).
  [PASS] PSU_CURRENT_STARVED: The supply of 48 V and 10 A covers the rating of the amplifier.
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 6 ohm is within the 3 ohm rating of the amplifier.
  [PASS] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 70.6 W; it is rated for 120 W continuous and 300 W peak.
  [PASS] TWEETER_CLIPPING_HAZARD: The amplifier does not clip hard at the target.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 0
```

The brick can feed 48 V x 10 A x 0.88 / 2 = 211.2 W per channel, more than the 110 W of the board into 8 ohm. Its bus allows 30.5 V RMS, and the board needs 29.7 V. The supply does
not limit anything here.

### The same board on a 24 V 5 A brick: FAIL

The board has not changed. The brick has, the speakers are now 4 ohm, and the music is loud electronic bass:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset tpa3255_24v_starved_4ohm_fail; echo "exit $?"
```

```text
Amplifier headroom: FAIL (tpa3255_24v_starved_4ohm_fail)
  Speaker            2 x 4 ohm (minimum 3.2), 150 W continuous, 600 W peak
  Target             92 dB SPL at 3 m, electronic_bass_8db
  Level of 1 W       76.5 dB SPL
  Amplifier          42.2 W continuous, 42.2 W peak, limited by psu_power
  Power supply       52.8 W per channel, 15.3 V RMS, 4.1 A RMS
  Headroom           -7.3 dB, limited by psu_power
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db     35.83     226.1      84.7      92.7      -7.3
  rock_pop_10db           35.83     358.3      82.7      92.7      -9.3
  podcast_speech_12db     35.83     567.9      80.7      92.7     -11.3
  jazz_acoustic_14db      35.83     900.0      78.7      92.7     -13.3
  classical_movie_18db    35.83    2260.7      74.7      92.7     -17.3
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 21.5 dB gain, asks for 23.8 V RMS
  Amplifier clips    -5.24 dBFS
  Speaker is safe    +0.26 dBFS
  Preamp trim        -5.3 dB (exact -5.24 dB, limited by the amplifier)
  Limiter ceiling    -5.3 dBFS
  With both          at most 41.7 W per speaker, 84.7 dB SPL average
Checks:
  [FAIL] AMP_CLIPPING_RISK: Peaks need 226.1 W and the average 35.8 W; the amplifier delivers 42.2 W peak and 42.2 W continuous (limit: psu_power).
         -> Lower the target by 7.3 dB, sit closer, or use more sensitive speakers or a stronger amplifier and power supply.
  [FAIL] PSU_CURRENT_STARVED: The supply of 24 V and 5 A leaves 52.8 of 164.0 W into 3.2 ohm (psu_power) and 52.8 of 205.0 W into 4 ohm (psu_power), too little for the target.
         -> Use a supply with more current, or with more voltage where psu_voltage is the limit, but never above the maximum supply voltage of the amplifier board.
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 3.2 ohm is within the 3 ohm rating of the amplifier.
  [PASS] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 52.8 W; it is rated for 150 W continuous and 600 W peak.
  [FAIL] TWEETER_CLIPPING_HAZARD: The amplifier is 7.3 dB too weak for the target. It would clip hard, and the passive crossover leads the harmonics to the tweeter, which can burn.
         -> Lower the target, or use a stronger amplifier with a limiter below its clipping point.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 1
```

The board is rated for 205 W into 4 ohm, and 52.8 W are left. The brick holds the board back in two ways:

- **Current:** 24 V x 5 A x 0.88 / 2 = 52.8 W per channel.
- **Voltage:** with any number of amperes, 24 V allow only 15.3 V RMS, which are 58.3 W into 4 ohm. A 24 V brick with more current would not help.

A bigger brick alone does not rescue this target. With the 48 V 10 A brick the supply no longer starves the board, but the peaks are still 2.4 dB too high for it. Lower the
target as well. **Never exceed the maximum supply voltage of your board.**

### An overpowered amplifier on small monitors: WARN

500 W per channel on monitors that are rated for 80 W:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset overpowered_amp_small_monitor_limiter; echo "exit $?"
```

```text
Amplifier headroom: WARN (overpowered_amp_small_monitor_limiter)
  Speaker            2 x 8 ohm (minimum 6), 80 W continuous, 200 W peak
  Target             85 dB SPL at 1.5 m, rock_pop_10db
  Level of 1 W       87.5 dB SPL
  Amplifier          500.0 W continuous, 500.0 W peak, limited by amp_rail
  Headroom           +15.5 dB, limited by speaker_peak
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db      0.56       3.6     102.5     110.5     +17.5
  rock_pop_10db            0.56       5.6     100.5     110.5     +15.5
  podcast_speech_12db      0.56       8.9      98.5     110.5     +13.5
  jazz_acoustic_14db       0.56      14.2      96.5     110.5     +11.5
  classical_movie_18db     0.56      35.6      92.5     110.5      +7.5
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 33.1 dB gain, asks for 90.4 V RMS
  Amplifier clips    -3.10 dBFS
  Speaker is safe    -11.06 dBFS
  Preamp trim        -11.1 dB (exact -11.06 dB, limited by the speaker)
  Limiter ceiling    -11.1 dBFS
  With both          at most 79.2 W per speaker, 96.5 dB SPL average
Checks:
  [PASS] AMP_CLIPPING_RISK: Peaks need 5.6 W and the average 0.6 W; the amplifier delivers 500.0 W peak and 500.0 W continuous (limit: amp_rail).
  [PASS] PSU_CURRENT_STARVED: There is no external DC supply to check.
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 6 ohm is within the 2 ohm rating of the amplifier.
  [WARN] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 500.0 W; it is rated for 80 W continuous and 200 W peak.
         -> Use a trim of -11.1 dB and a limiter at -11.1 dBFS.
  [PASS] TWEETER_CLIPPING_HAZARD: The amplifier does not clip hard at the target.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 0
```

The target of 85 dB takes 0.6 W, so the system sounds fine. It is one wrong volume setting away from 500 W. The trim and the limiter hold even a continuous sine
at 79.2 W, and still leave 96.5 dB SPL on average. The warning does not go away with them, because it is about the system **without** these settings.

The same settings as a CamillaDSP configuration:

```sh
python3 -m garage_audio.amp_headroom_engine emit-yaml --preset overpowered_amp_small_monitor_limiter; echo "exit $?"
```

```text
# Amplifier headroom: cut-only trim and limiter. Calculated, not measured, and not applied.
# The devices are neutral pipes: put your own capture and playback devices in their place.
# Keep the limiter as the last filter, and start with the volume down.
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: Stdin
    channels: 2
    format: S32_LE
  playback:
    type: Stdout
    channels: 2
    format: S32_LE
filters:
  headroom_trim:
    type: Gain
    parameters:
      gain: -11.1
      scale: dB
      inverted: false
      mute: false
  headroom_limiter:
    type: Limiter
    parameters:
      clip_limit: -11.1
      soft_clip: false
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [headroom_trim, headroom_limiter]
exit 0
```

### A ported 15 inch subwoofer on a bridged amplifier: WARN

One 8 ohm subwoofer in a corner, at an average of 108 dB SPL:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset ported_15in_sub_bridged_amp; echo "exit $?"
```

```text
Amplifier headroom: WARN (ported_15in_sub_bridged_amp)
  Speaker            1 x 8 ohm (minimum 5.6), 800 W continuous, 3200 W peak
  Target             108 dB SPL at 4 m, electronic_bass_8db
  Level of 1 W       90.0 dB SPL
  Amplifier          1050.0 W continuous, 1050.0 W peak, limited by amp_rail
  Headroom           +4.2 dB, limited by amp_rail
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db     63.70     401.9     112.2     120.2      +4.2
  rock_pop_10db           63.70     637.0     110.2     120.2      +2.2
  podcast_speech_12db     63.70    1009.5     108.2     120.2      +0.2
  jazz_acoustic_14db      63.70    1600.0     106.2     120.2      -1.8
  classical_movie_18db    63.70    4019.0     102.2     120.2      -5.8
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 36.3 dB gain, asks for 130.9 V RMS
  Amplifier clips    -3.10 dBFS
  Speaker is safe    -4.28 dBFS
  Preamp trim        -4.3 dB (exact -4.28 dB, limited by the speaker)
  Limiter ceiling    -4.3 dBFS
  With both          at most 796.1 W per speaker, 111.0 dB SPL average
Checks:
  [PASS] AMP_CLIPPING_RISK: Peaks need 401.9 W and the average 63.7 W; the amplifier delivers 1050.0 W peak and 1050.0 W continuous (limit: amp_rail).
  [PASS] PSU_CURRENT_STARVED: There is no external DC supply to check.
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 5.6 ohm is within the 4 ohm rating of the amplifier.
  [WARN] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 1050.0 W; it is rated for 800 W continuous and 3200 W peak.
         -> Use a trim of -4.3 dB and a limiter at -4.3 dBFS.
  [PASS] TWEETER_CLIPPING_HAZARD: There is no passive crossover that would lead the harmonics of a clipping amplifier to a tweeter.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 0
```

- The corner adds 6 dB, as much as four times the power.
- Bridged, the amplifier needs a load of at least 4 ohm, not 2 ohm. Enter the **bridged** ratings and the bridged minimum load.
- The amplifier gives 1050 W and the subwoofer takes 800 W, so here the speaker sets the limiter and not the amplifier.
- **This does not protect the cone.** Below the tuning of the port the air no longer holds it, and it can hit its limit far below 800 W. A ported subwoofer always needs a subsonic
  high-pass, which this engine does not write. Take it from the [limiter advisor](limiter-advisor.md).

### A low impedance dip: FAIL

A tower that is sold as 4 ohm and falls to 2.1 ohm, on an amplifier for 4 ohm and more:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset low_impedance_dip_fail; echo "exit $?"
```

```text
Amplifier headroom: FAIL (low_impedance_dip_fail)
  Speaker            2 x 4 ohm (minimum 2.1), 200 W continuous, 500 W peak
  Target             82 dB SPL at 3 m, jazz_acoustic_14db
  Level of 1 W       80.5 dB SPL
  Amplifier          49.6 W continuous, 49.6 W peak, limited by amp_current
  Headroom           +1.4 dB, limited by amp_current
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db      1.43       9.0      89.4      97.4      +7.4
  rock_pop_10db            1.43      14.3      87.4      97.4      +5.4
  podcast_speech_12db      1.43      22.6      85.4      97.4      +3.4
  jazz_acoustic_14db       1.43      35.8      83.4      97.4      +1.4
  classical_movie_18db     1.43      90.0      79.4      97.4      -2.6
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 29.0 dB gain, asks for 56.4 V RMS
  Amplifier clips    -12.04 dBFS
  Speaker is safe    -5.99 dBFS
  Preamp trim        -12.1 dB (exact -12.04 dB, limited by the amplifier)
  Limiter ceiling    -12.0 dBFS
  With both          at most 49.0 W per speaker, 83.4 dB SPL average
Checks:
  [PASS] AMP_CLIPPING_RISK: Peaks need 35.8 W and the average 1.4 W; the amplifier delivers 49.6 W peak and 49.6 W continuous (limit: amp_current).
  [PASS] PSU_CURRENT_STARVED: There is no external DC supply to check.
  [FAIL] IMPEDANCE_TOO_LOW: The speaker falls to 2.1 ohm and the amplifier is rated for no less than 4 ohm.
         -> Use an amplifier that is rated for this load, a speaker with a higher minimum impedance, or wire speakers in series. No DSP setting can correct this.
  [PASS] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 180.0 W; it is rated for 200 W continuous and 500 W peak.
  [PASS] TWEETER_CLIPPING_HAZARD: The amplifier does not clip hard at the target.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 1
```

The target is moderate, and the headroom is positive. It fails all the same, because the current is too high for the amplifier. A trim lowers the level but not the load. `emit-yaml`
refuses to write a configuration for it.

### An underpowered amplifier that clips: FAIL

"15 W cannot hurt a 100 W speaker" is a dangerous rule:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --preset underpowered_clipping_tweeter_fail; echo "exit $?"
```

```text
Amplifier headroom: FAIL (underpowered_clipping_tweeter_fail)
  Speaker            2 x 8 ohm (minimum 6), 100 W continuous, 400 W peak
  Target             96 dB SPL at 3 m, rock_pop_10db
  Level of 1 W       80.5 dB SPL
  Amplifier          15.0 W continuous, 15.0 W peak, limited by amp_rail
  Headroom           -13.8 dB, limited by amp_rail
  Genre                   avg W    peak W   max avg  max peak  headroom
  electronic_bass_8db     35.74     225.5      84.2      92.2     -11.8
  rock_pop_10db           35.74     357.4      82.2      92.2     -13.8
  podcast_speech_12db     35.74     566.5      80.2      92.2     -15.8
  jazz_acoustic_14db      35.74     897.9      78.2      92.2     -17.8
  classical_movie_18db    35.74    2255.3      74.2      92.2     -21.8
Safe settings (cut-only, not applied):
  Full scale         2 V DAC, 26.0 dB gain, asks for 39.9 V RMS
  Amplifier clips    -11.23 dBFS
  Speaker is safe    -2.99 dBFS
  Preamp trim        -11.3 dB (exact -11.23 dB, limited by the amplifier)
  Limiter ceiling    -11.3 dBFS
  With both          at most 14.8 W per speaker, 82.2 dB SPL average
Checks:
  [FAIL] AMP_CLIPPING_RISK: Peaks need 357.4 W and the average 35.7 W; the amplifier delivers 15.0 W peak and 15.0 W continuous (limit: amp_rail).
         -> Lower the target by 13.8 dB, sit closer, or use more sensitive speakers or a stronger amplifier.
  [PASS] PSU_CURRENT_STARVED: There is no external DC supply to check.
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 6 ohm is within the 4 ohm rating of the amplifier.
  [PASS] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 15.0 W; it is rated for 100 W continuous and 400 W peak.
  [FAIL] TWEETER_CLIPPING_HAZARD: The amplifier is 13.8 dB too weak for the target. It would clip hard, and the passive crossover leads the harmonics to the tweeter, which can burn.
         -> Lower the target, or use a stronger amplifier with a limiter below its clipping point.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 1
```

The peaks need 357.4 W, and 15 W are there. The speaker is never overpowered as a whole, so `SPEAKER_OVERPOWER_RISK` passes. But an amplifier that is driven 13.8 dB into clipping
turns music into something like a square wave, whose harmonics go through the passive crossover to a tweeter that is built for a few watts.

`emit-yaml` refuses, and says why:

```sh
python3 -m garage_audio.amp_headroom_engine emit-yaml --preset underpowered_clipping_tweeter_fail; echo "exit $?"
```

```text
error: no configuration is written, because the analysis fails: AMP_CLIPPING_RISK, TWEETER_CLIPPING_HAZARD
exit 1
```

`size-limiter` still gives settings that keep this amplifier from clipping, at an honest 82.2 dB SPL instead of 96:

```sh
python3 -m garage_audio.amp_headroom_engine size-limiter --preset underpowered_clipping_tweeter_fail; echo "exit $?"
```

```text
Safe limiter: PASS (underpowered_clipping_tweeter_fail)
  Full scale         2 V DAC, 26.0 dB gain, asks for 39.9 V RMS
  Amplifier clips    -11.23 dBFS
  Speaker is safe    -2.99 dBFS
  Preamp trim        -11.3 dB (exact -11.23 dB, limited by the amplifier)
  Limiter ceiling    -11.3 dBFS
  With both          at most 14.8 W per speaker, 82.2 dB SPL average
Checks:
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 6 ohm is within the 4 ohm rating of the amplifier.
  [PASS] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 15.0 W; it is rated for 100 W continuous and 400 W peak.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 0
```

### Your own system

Write the values into a JSON file and use `--input FILE`, or `--input -` for the standard input. `amplifier`, `speaker` and `listening` are required; see [all fields](#input).

```sh
cat <<'JSON' | python3 -m garage_audio.amp_headroom_engine size-limiter --input -; echo "exit $?"
{
  "name": "workbench",
  "amplifier": {"rated_watts_8ohm": 60, "rated_watts_4ohm": 100, "voltage_gain_db": 26},
  "psu": {"psu_volts": 36, "psu_amps": 6},
  "speaker": {"sensitivity_db": 86, "sensitivity_ref": "2.83v_1m", "z_nom_ohm": 6, "z_min_ohm": 4.2, "rms_watts": 50},
  "listening": {"target_spl_db": 80, "listening_distance_m": 2, "genre": "podcast_speech_12db"},
  "dsp": {"dac_v_rms": 2.0}
}
JSON
```

```text
Safe limiter: WARN (workbench)
  Full scale         2 V DAC, 26.0 dB gain, asks for 39.9 V RMS
  Amplifier clips    -6.01 dBFS
  Speaker is safe    -7.25 dBFS
  Preamp trim        -7.3 dB (exact -7.25 dB, limited by the speaker)
  Limiter ceiling    -7.3 dBFS
  With both          at most 49.4 W per speaker, 86.7 dB SPL average
Checks:
  [PASS] IMPEDANCE_TOO_LOW: The minimum of 4.2 ohm is within the 4 ohm rating of the amplifier.
  [WARN] SPEAKER_OVERPOWER_RISK: Without trim and limiter a speaker can get 80.0 W; it is rated for 50 W continuous and 100 W peak.
         -> Use a trim of -7.3 dB and a limiter at -7.3 dBFS.
Read-only: nothing was played or applied. This is a calculation from stated values and not a measurement. Start with the volume down, and switch the amplifier off before you change any wiring.
exit 0
```

With `--json`, `analyze` and `size-limiter` print the whole [report](#report).

### From Python

```python
from garage_audio.amp_headroom_engine import analyze_headroom, preset_system

report = analyze_headroom(preset_system('tpa3255_24v_starved_4ohm_fail'))
print(report.status, round(report.selected.headroom_db, 1), 'dB')
print([item.code for item in report.findings if item.severity == 'FAIL'])
```

```text
FAIL -7.3 dB
['AMP_CLIPPING_RISK', 'PSU_CURRENT_STARVED', 'TWEETER_CLIPPING_HAZARD']
```

| Function | Result |
|---|---|
| `load_system(data)`, `preset_system(name)`, `read_system(path)` | A `System` from a dict, a preset or a JSON file |
| `analyze_headroom(system)` | The `HeadroomReport`; `to_dict()` is the JSON report |
| `size_limiter(system)`, `limiter_report(system)` | The safe settings, alone or as the JSON report of `size-limiter` |
| `emit_camilladsp_yaml(system)` | The checked YAML, or `UnsafeConfigError` if the analysis fails |
| `camilladsp_config(trim_db, limiter_dbfs, delay_ms)` | The configuration as a dict. Refuses everything outside of the [hard limits](#hard-safety-limits) |
| `list_presets()` | The values of all presets |

An invalid value raises `AmpHeadroomError`, a `ValueError` with `code` and `message`.

## Presets

```sh
python3 -m garage_audio.amp_headroom_engine presets; echo "exit $?"
```

```text
Presets:
  crown_xls1502_garage_mains             Crown XLS 1502 on a pair of passive 12 inch PA mains, rock at 4 m
  tpa3255_48v_workshop_bookshelf         TPA3255 board on a 48 V 10 A brick with 8 ohm bookshelf speakers in a workshop
  tpa3255_24v_starved_4ohm_fail          the same board on a 24 V 5 A brick, too weak for 4 ohm speakers and loud electronic music
  overpowered_amp_small_monitor_limiter  500 W amplifier on small 80 W monitors, which only trim and limiter keep alive
  ported_15in_sub_bridged_amp            ported 15 inch subwoofer in a corner on a bridged amplifier, bass at 4 m
  low_impedance_dip_fail                 nominal 4 ohm tower that falls to 2.1 ohm, on an amplifier for 4 ohm and more
  underpowered_clipping_tweeter_fail     15 W amplifier driven into clipping on passive speakers at party level
  nearfield_studio_safe                  active nearfield monitors at 1 m with speech, and plenty of headroom
exit 0
```

| Preset | Selected music | Headroom | Trim | Limiter | Status |
|---|---|---|---|---|---|
| `crown_xls1502_garage_mains` | `rock_pop_10db` | +4.7 dB | -3.1 dB | -3.1 dBFS | `PASS` |
| `tpa3255_48v_workshop_bookshelf` | `rock_pop_10db` | +6.5 dB | 0.0 dB | -1.0 dBFS | `PASS` |
| `tpa3255_24v_starved_4ohm_fail` | `electronic_bass_8db` | -7.3 dB | -5.3 dB | -5.3 dBFS | `FAIL` |
| `overpowered_amp_small_monitor_limiter` | `rock_pop_10db` | +15.5 dB | -11.1 dB | -11.1 dBFS | `WARN` |
| `ported_15in_sub_bridged_amp` | `electronic_bass_8db` | +4.2 dB | -4.3 dB | -4.3 dBFS | `WARN` |
| `low_impedance_dip_fail` | `jazz_acoustic_14db` | +1.4 dB | -12.1 dB | -12.0 dBFS | `FAIL` |
| `underpowered_clipping_tweeter_fail` | `rock_pop_10db` | -13.8 dB | -11.3 dB | -11.3 dBFS | `FAIL` |
| `nearfield_studio_safe` | `podcast_speech_12db` | +17.5 dB | -4.6 dB | -4.6 dBFS | `PASS` |

`analyze --all` and `size-limiter --all` judge every preset and end with a summary. The exit status is then 1, as some presets fail on purpose. Three of the settings above belong to
presets that fail; `emit-yaml` does not write those.

## Physics and model

### Level at the listener

```text
S_1W   = S_2.83V + 10 * log10(Z_nom / 8)
SPL    = S_1W + 10 * log10(P) + summation + boundary - 20 * log10(distance in m)
P_avg  = 10 ^ ((target - level of 1 W) / 10)
P_peak = P_avg * 10 ^ (crest / 10)
```

**Sensitivity.** 2.83 V are 1 W into 8 ohm but 2 W into 4 ohm. A 4 ohm speaker with "90 dB at 2.83 V" therefore has only 87 dB at 1 W. Use `sensitivity_ref` to state which one your
data sheet means:

| Nominal impedance | 2.83 V are | From 2.83 V / 1 m to 1 W / 1 m |
|---|---|---|
| 8 ohm | 1.0 W | 0.0 dB |
| 6 ohm | 1.3 W | -1.2 dB |
| 4 ohm | 2.0 W | -3.0 dB |
| 2 ohm | 4.0 W | -6.0 dB |

**Distance.** Twice the distance costs 6 dB, as in the free field. A room is louder than that, so the result is on the safe side for the headroom.

**Boundaries.**

| `boundary_gain` | Gain | Use it for |
|---|---|---|
| `free_space` | 0 dB | The default, and for a sensitivity that was measured in half space |
| `half_space_wall` | +3 dB | One surface nearby |
| `quarter_space_corner` | +6 dB | Two surfaces |

**Several speakers.** Each has its own amplifier channel. `incoherent` adds 3 dB for two, the default for stereo music. `coherent` adds 6 dB, for the same bass in phase.

### Crest factor

The crest factor is how far the peaks are above the average. It decides how much amplifier the same loudness takes:

| `genre` | Crest factor | Peak power | Typical for |
|---|---|---|---|
| `electronic_bass_8db` | 8 dB | 6.3 x average | Electronic bass, dense masters |
| `rock_pop_10db` | 10 dB | 10 x average | Rock and pop |
| `podcast_speech_12db` | 12 dB | 15.8 x average | Speech |
| `jazz_acoustic_14db` | 14 dB | 25.1 x average | Jazz, acoustic music |
| `classical_movie_18db` | 18 dB | 63.1 x average | Classical music, films |

From 8 to 18 dB, the same average level needs ten times the peak power. A low crest factor is not harmless: it leaves less rest for the coil, see the
[thermal compression advisor](thermal-compression-advisor.md#crest-factor).

### Amplifier and power supply

```text
V(Z)  = min(V_rail, I_max * Z, V_bus, sqrt(P_psu * Z))
V_rail = sqrt(8 * P_8ohm), or v_rms_max            I_max = sqrt(P_4ohm / 4)
P_psu = V_dc * I_dc * efficiency / channels        V_bus = 0.90 * V_dc / sqrt(2)
```

- What the amplifier delivers is calculated at the **minimum** impedance, where it needs the most current. The watts in the report are at the nominal impedance, like the ratings of
  speakers.
- Without a rating at 4 ohm, no more current is credited than at 8 ohm.
- `V_bus` is for a bridge-tied output (`btl`), as in a TPA3255 with two channels. A `half_bridge` output gets half of it.
- Nothing is credited for energy in capacitors. Short peaks can go higher in reality.
- `peak_watts_8ohm` and `peak_watts_4ohm` are short-term **sine** powers. If a data sheet gives instantaneous power, enter half of it.

`limited by` names what gives in first: `amp_rail`, `amp_current`, `psu_voltage`, `psu_power`, `amp_continuous`, `speaker_thermal` or `speaker_peak`.

### Trim and limiter

0 dBFS is a sine at the full output of the DAC, so the amplifier would have to deliver `V_fs = dac_v_rms * gain`.

```text
amplifier clips = 20 * log10(V_amp / V_fs)
speaker is safe = 20 * log10(sqrt(P_speaker * Z_nom) / V_fs)
```

The lower one counts. The trim lowers full scale to it, and the limiter stands there too and catches what comes back. Both are rounded **down** to 0.1 dB. Below -12 dBFS the
limiter stays at -12 dBFS and the trim does the rest. If even -24 dB of trim is not enough, turn down the gain of the amplifier.

**State the gain of the amplifier** as `voltage_gain_db`, or as `v_rms_sens`, the input voltage for the continuous rating at 8 ohm. Without either, 32 dB are assumed and marked
`(assumed)`. Settings are only as good as this value, and only valid while the gain control of the amplifier is not above the position they were calculated for.

## Hard safety limits

| Rule | Allowed | Outside of it |
|---|---|---|
| **Cuts only** | `preamp_trim_db` and every `eq_gains_db` at 0.0 dB or less | `FAIL`, also at +0.001 dB |
| **Lowest trim** | -24 dB | Invalid, exit status 2 |
| **Limiter ceiling** | -12.0 to -0.1 dBFS | Above: `FAIL`. Below: `WARN`, set to -12.0 dBFS while the trim holds the level |
| **Delay** | 0 to 20.0 ms | `FAIL` |
| **Play cap** | Above 0, at most 240 min | Above: `FAIL`. 0 or less is invalid, exit status 2 |
| **Numbers** | Finite JSON numbers | `NaN`, `Infinity`, `true`, `false`, `null` and text are invalid, exit status 2 |
| **JSON** | UTF-8, up to 256 KiB and 32 levels, no unknown field, no key twice | Exit status 2 |

The limits themselves are valid: -12.0 and -0.1 dBFS, 0 and 20 ms, 240 min. A configuration is never written after a `FAIL`, and `camilladsp_config()` checks all values once more.

**The play cap is only checked as a number.** The engine does not stop any music. These are rules of the whole project: see [safety invariants](guides/safety-invariants.md).

### Exit status

| Code | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset. `emit-yaml` then writes nothing and gives the reason on stderr |
| 2 | Invalid input, wrong option, or a file or output that cannot be read or written, with one `error:` line on stderr |

If the reader of the output leaves early, as `head` does, the exit status stays the same and nothing appears on stderr. So this works in scripts with `pipefail`:

```sh
set -o pipefail
python3 -m garage_audio.amp_headroom_engine analyze --input my-system.json | head -n 1 || echo "do not turn it up"
```

`WARN` is also 0. To stop there too, read `status` from `--json`.

## Diagnostic codes

The first five are always in the report of `analyze`, as `PASS` when they are clear. The others appear only when they apply.

| Code | Severity | Meaning | What to do |
|---|---|---|---|
| `AMP_CLIPPING_RISK` | `FAIL` | The music needs more power than amplifier and supply deliver | Lower the target by the dB in the report, sit closer, or use more sensitive speakers or a stronger amplifier |
| `PSU_CURRENT_STARVED` | `WARN`, `FAIL` if the target is missed | The DC supply gives the amplifier less than its rating | More amperes at `psu_power`, more volts at `psu_voltage`, within the maximum of the board |
| `IMPEDANCE_TOO_LOW` | `FAIL` | The minimum of the speaker is below what the amplifier is rated for | Another amplifier or speaker, or speakers in series. Bridged, look at the bridged rating |
| `SPEAKER_OVERPOWER_RISK` | `WARN`, `FAIL` if no setting is safe | Without trim and limiter a speaker can get more than its continuous rating | Load the trim and the limiter from the report before you play |
| `TWEETER_CLIPPING_HAZARD` | `FAIL` | The amplifier is 3 dB or more too weak, and the crossover is passive | Lower the target or use a stronger amplifier, with the limiter below its clipping point |
| `LIMITER_CANNOT_PROTECT` | `FAIL` | Not even -24 dB of trim are enough | Turn down the gain of the amplifier, or put an attenuator before it |
| `TARGET_EXCEEDS_SPEAKER` | `FAIL` | The target needs more power than the speaker is rated for | Lower the target, or use more or stronger speakers |
| `TARGET_LIMITED_BY_SETTINGS` | `WARN` | The safe settings end below the target | Accept the lower level, or use more sensitive speakers. Do not raise the limiter |
| `POSITIVE_GAIN` | `FAIL` | The wanted trim or an EQ gain is a boost | Use 0 dB or less, and cut the other bands instead |
| `LIMITER_TOO_HIGH` | `FAIL` | The wanted limiter is above -0.1 dBFS | Use -12.0 to -0.1 dBFS |
| `LIMITER_TOO_LOW` | `WARN` | The wanted limiter is below -12.0 dBFS | Lower the level with the trim |
| `DELAY_OUT_OF_RANGE` | `FAIL` | The wanted delay is negative or above 20 ms | Use 0 to 20 ms, and delay the other speaker instead of a negative delay |
| `PLAY_CAP_EXCEEDED` | `FAIL` | More than 240 minutes are planned | Play at most 240 minutes at a time |

## CamillaDSP workflow

**1. Analyze.** Go on only if it does not fail:

```sh
python3 -m garage_audio.amp_headroom_engine analyze --input my-system.json
```

**2. Write the configuration** to a new file. An existing one is never overwritten:

```sh
python3 -m garage_audio.amp_headroom_engine emit-yaml --input my-system.json --output headroom.yml
```

**3. Look at it.** `gain` has to be 0 or less, `clip_limit` from -12.0 to -0.1, and `headroom_limiter` the last name in the pipeline.

**4. Lint it.** `emit-yaml` has already checked its configuration with `garage_audio.dsp_linter` and writes nothing that does not pass. To see that report, hand the same
configuration to the linter. It reads JSON and not YAML:

```sh
python3 -c '
import json
from garage_audio.amp_headroom_engine import camilladsp_config, preset_system, size_limiter
found = size_limiter(preset_system("overpowered_amp_small_monitor_limiter"))
print(json.dumps(camilladsp_config(found.preamp_trim_db, found.limiter_dbfs)))
' | python3 -m garage_audio.cli lint-dsp check -; echo "exit $?"
```

```text
CamillaDSP configuration at 48000 Hz
  Output 0: peak -11.10 dB at 1 Hz, limiter -11.1 dBFS
  Output 1: peak -11.10 dB at 1 Hz, limiter -11.1 dBFS
Verdict: PASS
  pass     structure: The configuration can be evaluated.
  pass     filters: Every filter is finite and stable.
  pass     delays: No delay is negative.
  pass     cut_only: No output is above 0 dB at any frequency.
  pass     limiter: Every routed output has a limiter at 0 dBFS or below.
  skipped  tweeter_highpass: No output was said to feed a tweeter alone.
  skipped  subsonic_highpass: No output was said to feed a ported subwoofer.
Read-only: nothing was changed and no sound was played.
exit 0
```

**5. Merge it into your own configuration.** The devices are neutral pipes (`Stdin`, `Stdout`) at 48 kHz with two channels, so nothing plays by accident. Put your own devices in their
place and keep your crossover, high-pass filters and EQ cuts, all **before** the limiter.

**6. Lint the merged configuration**, converted to JSON. Name the tweeter and subwoofer outputs, otherwise their high-pass filters are `skipped` as above. See the
[DSP linter](dsp-linter.md).

**7. Start with the volume down**, and turn up slowly while you listen for distortion.

## Input

| Section | Field | Range | Default |
|---|---|---|---|
| `amplifier` | `rated_watts_8ohm` | 0.1 to 20000 W per channel | **Required** |
| | `rated_watts_4ohm`, `peak_watts_8ohm`, `peak_watts_4ohm` | 0.1 to 20000 W. A peak needs a rating at the same load that is not higher | |
| | `v_rms_max` | 0.5 to 500 V | From the rating |
| | `z_amp_min_ohm` | 1 to 16 ohm | 4 |
| | `voltage_gain_db` or `v_rms_sens` | 0 to 60 dB, or 0.01 to 50 V. Not both | 32 dB, assumed |
| | `topology` | `class_d`, `class_ab`, `bridged`. For information only | |
| `psu`, only for an external DC supply | `psu_volts`, `psu_amps` | 5 to 200 V, 0.1 to 200 A | **Required** |
| | `psu_efficiency` | 0.3 to 1.0 | 0.88 |
| | `channels_driven` | 1 to 16 | 2 |
| | `output_stage` | `btl`, `half_bridge` | `btl` |
| `speaker` | `sensitivity_db` | 60 to 120 dB | **Required** |
| | `z_nom_ohm`, `rms_watts` | 1 to 64 ohm, 0.1 to 20000 W | **Required** |
| | `z_min_ohm` | 1 to 64 ohm, not above `z_nom_ohm` | 0.8 x nominal |
| | `peak_watts` | Not below `rms_watts` | 2 x `rms_watts` |
| | `sensitivity_ref` | `1w_1m`, `2.83v_1m` | `1w_1m` |
| | `crossover_type` | `passive`, `active`, `subwoofer` | `passive` |
| | `speaker_count` | 1 to 32 | 2 |
| | `summation` | `incoherent`, `coherent` | `incoherent` |
| | `boundary_gain` | [see above](#level-at-the-listener) | `free_space` |
| `listening` | `target_spl_db` | 40 to 140 dB SPL, average | **Required** |
| | `listening_distance_m` | 0.1 to 100 m | 1 |
| | `genre` | [see above](#crest-factor) | `rock_pop_10db` |
| `dsp` | `dac_v_rms` | 0.05 to 30 V at 0 dBFS | 2.0 |
| | `preamp_trim_db`, `limiter_dbfs`, `eq_gains_db`, `delay_ms`, `play_minutes` | [Hard safety limits](#hard-safety-limits), and at most 64 EQ gains | 0, -1.0, none, 0, 240 |

`name` is optional text of up to 80 characters for the title of the report. It is not written into the YAML. EQ cuts are checked but not credited as headroom.

## Report

| Field | Content |
|---|---|
| `status`, `ok` | The worst finding; `ok` is false only for `FAIL` |
| `inputs` | The values used, with all defaults. `--input` takes them again |
| `one_watt_spl_db` | The level at the listener with 1 W per speaker |
| `power` | What a channel delivers, what limits it, and `uncontrolled_w`, the most a speaker can get without trim and limiter |
| `selected`, `genres` | Headroom, needed power and highest clean level, for the selected music and for all |
| `limiter` | Both ceilings, trim, limiter, and the power and level that are left with them |
| `findings` | `code`, `severity`, `message` and `remediation` of each check |

`size-limiter --json` has only `limiter` and the findings that concern it.

## Limits of the model

- **Data sheets are optimistic.** Power is often given for 10 % distortion or for one channel alone. Use the figure at 1 % or less with all channels driven.
- **Resistive load.** The phase of a real speaker loads the amplifier more than its impedance alone, and cables are not included.
- **One crest factor stands for all music.** A single track can be 5 dB away from it.
- **The limiter is calculated for a sine.** A square wave with the same peaks has twice the power. Do not feed the system with music that is already clipped.
- **The speaker is one unit.** Its rating is for normal music. A test tone at the limiter can still burn a tweeter, which takes only a small part of the rated power.
- **No excursion, no long-term heat.** See the [driver excursion advisor](driver-excursion-advisor.md) and the
  [thermal compression advisor](thermal-compression-advisor.md).
- **Within its rating is not safe for the ears.** 98 dB SPL are too loud for a whole afternoon. See the [hearing safety advisor](hearing-safety-advisor.md).
- **Switch the amplifier off before you change any wiring**, and see [hardware wiring and safety](guides/hardware-wiring-and-safety.md).
