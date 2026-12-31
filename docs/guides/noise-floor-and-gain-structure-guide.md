# Noise floor, hiss and gain structure guide

The music stops, the garage goes quiet, and the speakers go on: *shhhh*. Or the opposite: the system is dead silent, but the street through the
open bay swallows every quiet passage. Both are noise floor problems, and they need opposite repairs. This guide shows how to tell them apart on
paper, which knob helps, and which one only seems to.

> **The one rule: less noise, never more level.** Do not turn the music up to cover hiss, hum or a compressor. It hides the noise for a
> moment, and your ears and your tweeters pay for it.

> **Status:** the presets are **illustrative, made-up examples**, and everything else is **calculated** from them. **Nothing on this page was
> measured.** The script plays nothing, writes nothing and changes no setting.

| You want to | Go to |
|---|---|
| Get a first answer | [Quick start](#quick-start) |
| Know why speakers hiss with nothing playing | [Why speakers hiss at idle](#why-speakers-hiss-at-idle) |
| Work out your own hiss | [From the DAC to your ear](#from-the-dac-to-your-ear) |
| Choose between a pad and a digital trim | [The digital volume trap](#the-digital-volume-trap) |
| Decide about XLR or RCA | [Balanced or unbalanced](#balanced-or-unbalanced) |
| Compare hiss with the noise of the garage | [Hiss plus background](#hiss-plus-background) |
| Find a setup like yours | [Real garages](#real-garages) |
| Set the DSP to match | [Pair it with the DSP](#pair-it-with-the-dsp) |
| Look up an option or a preset | [Use the script](#use-the-script) |
| Know what the numbers leave out | [What this does not check](#what-this-does-not-check) |

| File | What it is |
|---|---|
| [`audit_noise_floor.py`](../../examples/noise-floor/audit_noise_floor.py) | The auditor. Standard library only, no network, opens no audio device, writes nothing |
| [`test_noise_floor.py`](../../examples/noise-floor/test_noise_floor.py) | Its tests |

The script joins two advisors: the [gain staging planner](../gain-staging.md) for hiss and clipping, and the
[noise floor advisor](../noise-floor-advisor.md) for the background. Their pages have all formulas and limits.

**Looking for a quiet room to run a sweep in?** That is another question, with other limits. See the
[measurement microphone and noise-floor guide](measurement-mic-and-sweep-qa.md#noise-floor).

## The short version

1. **Find out which noise you have.** Hiss is there with nothing playing, and it comes from the speaker. Background noise stays when the
   amplifier is off.
2. **Match the levels first.** The DAC at full scale should just reach what the amplifier needs.
3. **Too much level? Use an analog pad.** It lowers the hiss by the same number of dB. A digital trim leaves the hiss where it is.
4. **Take the digital trim out when you fit the pad.** Otherwise you cut twice.
5. **Hiss gets louder as you get closer.** Calculate with the nearest seat, not with the sofa.
6. **Against the street and the tools, no cable helps.** Close the door, switch things off, or pause the music.

## Quick start

You need Python 3.13 or newer and a checkout. Run every command from its root. The outputs are console output as printed. Where a command ends
in `grep` or `sed`, the output is trimmed to the lines that matter. `${PIPESTATUS[0]}` needs bash; it is the exit status of the script and not of
`grep`.

```sh
python3 examples/noise-floor/audit_noise_floor.py; echo "exit status: $?"
```

```text
System noise floor audit

Preset: quiet-studio-monitors-pass
  Balanced DAC with a 10 dB pad into active studio monitors, in a quiet closed garage
  ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: PASS

Gain structure:
  DAC at 0 dBFS        4 Vrms (+14.26 dBu), balanced_pro_4dbu, dynamic range 116 dB
  After trim and pad   1.265 Vrms (+4.26 dBu), digital trim 0 dB, analog pad -10 dB
  After the limiter    1.127 Vrms (+3.26 dBu), ceiling -1 dBFS
  Amplifier input      1.4 Vrms (+5.14 dBu) for full power, gain 26 dB
  Overdrive            -0.88 dB, no clipping
  Speaker              88 dB at 1 W and 1 m, 8 ohm, 1.2 m away

Hiss of the DAC:
  At 1 m               -9.0 dB SPL
  At the listener      -10.6 dB SPL: inaudible

Background noise:
  Level                40.5 dBA / 52.6 dBC (noise preset idle_garage, an estimate)
  Noise criterion      NC-34
  Masked bands         none
  Listening level      75 dBA for 120 minutes, with the noise 75.0 dBA
  Room to the ceiling  44.5 dB from the noise to 85 dBA
  Noise dose           2.5 % of the day of NIOSH
  Trim of the music    0 dB
  Hearing protection   not needed at this level

Derived from both:
  Hiss + background    40.5 dB
  System SNR           34.5 dB at the listening level
  Listening - hiss     85.6 dB
  Hiss - background    -51.1 dB, masked by the background
  Chain SNR            115.0 dB from the DAC noise to the loudest clean sine
  Loudest clean sine   104.4 dB SPL at the listener, +29.4 dB against the listening level

Checks:
  [PASS] overdrive: The DAC stays 0.88 dB below clipping of the amplifier input.
  [PASS] limiter_ceiling: The limiter ceiling of -1 dBFS leaves room for peaks between the samples.
  [PASS] hiss: The DAC noise is -10.6 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] tool_noise: The noise is below 80 dBA.
  [PASS] niosh_dose: The session uses 2.5 % of the daily noise dose of NIOSH.
  [PASS] combined_level: Noise and music together are 75.0 dBA.
  [PASS] noise_criterion: The background is NC-34; the 1000 Hz band governs.
  [PASS] rumble: C minus A is 12.1 dB: no strong rumble.
  [PASS] dynamic_range: 44.5 dB are left between the noise and the ceiling of 85 dBA.
  [PASS] masking: The music stands clear of the noise.
  [PASS] noise_floor_audit: The audit passes.
  [PASS] hiss_against_background: The hiss is 51.1 dB below the background.
  [PASS] system_snr: The SNR over hiss and background together is 34.5 dB, at least the 20 dB that
    this audit asks for.
  [PASS] level_in_reach: The chain gives at most 104.4 dB SPL cleanly at the listener: 29.4 dB more
    than the 75 dBA to listen at.

Recommendations:
  - Measure the noise with a sound level meter: the preset is a typical estimate.

Safety note:
  - Read-only: nothing was measured, played, written or applied. Trims, pads and limiter ceilings
    are cuts only. Never turn up the music against noise or hiss. Lower the volume before you change
    a pad, a trim or a gain.
exit status: 0
```

How to read it:

- **Gain structure** follows a full-scale sine from the DAC to the amplifier. `Overdrive` compares it with the input of the amplifier: above 0 dB it
  clips.
- **Hiss of the DAC** is the level with nothing playing. A negative number is fine: 0 dB SPL is roughly the quietest sound a young ear can hear.
- **Background noise** is the garage without the system.
- **Derived from both** is the arithmetic of this script and not of the advisors. The JSON marks it with `"derived": true`.
- **Checks** decide. The worst one is the overall status.

Here the garage is 51 dB louder than the hiss. No better DAC would be heard.

## Why speakers hiss at idle

An amplifier does not know that the music has stopped. It amplifies whatever is at its input, all the time, and there is always something:

| Source | What it sounds like | In the script |
|---|---|---|
| **The DAC and its output stage** | Steady hiss, the same at any digital volume | **Yes** |
| **The amplifier itself**, above all its input stage | Steady hiss, also with the input cable unplugged | No |
| **Cables and ground loops** | Hum at 50 or 60 Hz, or a buzz | No |
| **Computers, USB and switching power supplies** | Whine or chirps that change when the computer works | No |

**Active speakers are the usual suspects**, for reasons that have little to do with quality:

- **The amplifier is always on**, often at a fixed high gain, and its volume knob may not lower the noise that comes after it.
- **You sit close.** Half a meter from a monitor is 14 dB louder than 2.5 m.
- **The tweeter has an amplifier of its own**, with no passive crossover in between to take off some level, and hiss is mostly treble.
- **Nothing else makes noise.** At a quiet desk you hear what a living room would hide.

A faint hiss with your ear at the tweeter is normal. Hiss at the seat is worth a look. The
[listening test with the cable unplugged](gain-staging-and-limiter-guide.md#4-check-the-hiss-with-nothing-playing) tells whether it comes from the
DAC or from the amplifier. **Turn the amplifier down and off before you unplug anything.**

## From the DAC to your ear

Five numbers decide how loud the hiss of a DAC is at your seat:

```text
noise of the DAC, volts    = full-scale output * 10^(-dynamic range / 20)
after the pad              = noise * 10^(pad / 20)                          pad in dB, 0 or negative
at the speaker             = that * 10^(amplifier gain / 20)
hiss at 1 m, dB SPL        = sensitivity + 20 * log10(volts at the speaker) - 10 * log10(impedance)
hiss at the seat, dB SPL   = hiss at 1 m - 20 * log10(distance in m)
```

For the preset `high-gain-rca-hiss-warn`, a noisy RCA output into a sensitive amplifier:

| Step | Value | Result |
|---|---|---|
| DAC, 2 Vrms with 92 dB of dynamic range | 2 V / 39811 | 50.2 µV of noise |
| Analog pad | none | 50.2 µV |
| Amplifier gain | +32 dB, 39.8 times | 2.00 mV at the speaker |
| Speaker, 92 dB at 1 W and 1 m, 8 ohm | 92 - 54.0 - 9.0 | 29.0 dB SPL at 1 m |
| Distance, 2.5 m | - 8.0 dB | **21.0 dB SPL at the seat** |

Two thousandths of a volt are enough to hear. What each change does to the hiss:

| Change | Hiss |
|---|---|
| 10 dB more dynamic range, at the same output voltage | 10 dB less |
| Analog pad of 10 dB | 10 dB less |
| 10 dB less amplifier gain | 10 dB less |
| Speaker with 10 dB more sensitivity | 10 dB **more** |
| Half the distance | 6 dB **more** |
| Digital trim of 10 dB | **No change** |
| Limiter ceiling 10 dB lower | **No change** |

**The model is one DAC channel and one speaker, without the noise of the amplifier.** The real system adds that
noise on top, so expect it to hiss more than calculated. Two equal speakers at the same distance add 3 dB.

The advisor puts the level at the seat into words: below 10 dB SPL `inaudible`, below 20 `low`, below 30 `moderate`, and `audible` from there. From
`moderate` on, the script warns. The limits are rules of thumb for a quiet room.

## The digital volume trap

It is tempting to tame a hot system in software. The trouble is the order of things:

```text
music -> digital trim -> limiter -> DAC -> analog pad -> amplifier -> speaker
                                     ^
                                     the noise is added here
```

- **A digital trim comes before the noise.** It lowers the music and leaves the hiss of the DAC as it is. The music moves closer to the hiss.
- **An analog pad comes after the noise.** It lowers music and hiss together. The distance between them stays, and the hiss at the seat goes down.

This is the RCA system with 12 dB taken off, first by a trim and then by a pad:

```sh
for cut in "--digital-trim-db -12 --analog-pad-db 0" "--digital-trim-db 0 --analog-pad-db -12"; do echo "$cut"; python3 examples/noise-floor/audit_noise_floor.py --preset high-gain-rca-hiss-warn $cut | grep -E '^OVERALL|At the listener|Overdrive  |Listening - hiss|Chain SNR|Loudest'; done
```

```text
--digital-trim-db -12 --analog-pad-db 0
OVERALL STATUS: WARN
  Overdrive            -3.77 dB, no clipping
  At the listener      21.0 dB SPL: moderate
  Listening - hiss     54.0 dB
  Chain SNR            80.0 dB from the DAC noise to the loudest clean sine
  Loudest clean sine   101.0 dB SPL at the listener, +26.0 dB against the listening level
--digital-trim-db 0 --analog-pad-db -12
OVERALL STATUS: PASS
  Overdrive            -3.77 dB, no clipping
  At the listener      9.0 dB SPL: inaudible
  Listening - hiss     66.0 dB
  Chain SNR            91.0 dB from the DAC noise to the loudest clean sine
  Loudest clean sine   100.0 dB SPL at the listener, +25.0 dB against the listening level
```

Both stop the amplifier from clipping. Both leave about 100 dB SPL of clean level. But the hiss is 21.0 dB with the trim and **9.0 dB with the
pad**, and the pad keeps 11 dB more between the DAC noise and the loudest clean sine. (Not 12, because the limiter ceiling takes the first 1 dB
anyway.)

- **A few dB of trim do no harm** if the hiss is inaudible to begin with. Headroom for the EQ is worth it.
- **40 dB of trim are a mistake.** With `digital-volume-open-bay-warn`, 72 dB are left between the DAC noise and the loudest clean sine, and the chain
  no longer reaches the listening level.
- **The volume knob of a DAC can be either kind.** Its manual says whether it is analog or digital.
- **The input knob of an amplifier works like a pad**, as long as the input stage before it does not clip.

## Balanced or unbalanced

| | Balanced: XLR, or TRS at both ends | Unbalanced: RCA, or TS |
|---|---|---|
| Hum and buzz picked up by the cable | Mostly cancelled at the input | Added to the music |
| Ground loops | Much less trouble | The usual cause of hum |
| Typical full scale of a DAC | 4 Vrms and more | 2 Vrms |
| Into a sensitive input | Too hot more often: plan a pad | About 3 dB too hot at 1.4 Vrms |
| Hiss of the DAC itself | **Not cured by the cable** | The same |

- **A balanced cable is against what gets in on the way.** It is the right choice for long runs and near motors.
- **The script has no option for the kind of cable.** It only sees volts and dynamic range. The class `balanced_pro_4dbu` puts out 4 Vrms
  with 116 dB, and `consumer_2vrms` 2 Vrms with 112 dB. Into the same amplifier the balanced one hisses 2 dB *more*, until you use its extra
  level for a pad: with 10 dB of pad it is 8 dB *quieter*.
- **From balanced to RCA** needs a cable that the maker of the DAC allows, and it can cost 6 dB. See
  [line cables in a noisy workshop](hardware-wiring-and-safety.md#line-cables-in-a-noisy-workshop).

> **Hum is not hiss, and no gain setting repairs it.** Follow the steps for [hum](sound-troubleshooting.md#hum). **Never lift or bypass the safety
> ground of a mains plug.** It can kill.

## Hiss plus background

At your ear, hiss and background arrive together. Levels add as energy, not as numbers:

```text
system noise = 10 * log10(10^(hiss / 10) + 10^(background / 10))
system SNR   = listening level - system noise
```

| Hiss compared with the background | The sum is above the louder one by |
|---|---|
| Equal | 3.0 dB |
| 3 dB apart | 1.8 dB |
| 6 dB apart | 1.0 dB |
| 10 dB apart | 0.4 dB |
| 20 dB apart | 0.04 dB |

**So the louder one decides, and repairing the other one hardly changes the sum.** `Hiss - background` in the report tells which it is:

- **Clearly negative:** the garage is the problem. Close the bay, switch off the fan, move closer.
- **Around 0 or positive:** the chain is the problem. Pad, less gain, or a DAC with less noise.

The **system SNR** is what is left for the music above all noise, at the level you listen at. Below 20 dB the script warns: quiet passages then
drown. That is a rule of thumb. For comparison, 10 dB is where the noise floor advisor speaks of masking.

**Masked hiss still counts.** The hiss check does not care about the background, because the mini-split switches off one day. Hiss is also
high-pitched, and rumble hides it badly even if the numbers say `masked`.

## Real garages

### Nearfield at the workbench

Small powered speakers at arm's length. **Distance is everything here.** The same noisy RCA system, at three distances:

```sh
for d in 0.5 1 2.5; do echo "distance $d m"; python3 examples/noise-floor/audit_noise_floor.py --preset high-gain-rca-hiss-warn --distance $d | grep -E 'At the listener'; done
```

```text
distance 0.5 m
  At the listener      35.0 dB SPL: audible
distance 1 m
  At the listener      29.0 dB SPL: moderate
distance 2.5 m
  At the listener      21.0 dB SPL: moderate
```

What is a faint breath on the sofa is plainly audible at the bench. The preset `nearfield-workbench-desk-pass` shows a chain that suits the
place: a 1 Vrms dongle that nearly matches the 1.1 Vrms input, and 1.1 dB SPL of hiss at 0.7 m. More on the place itself:
[nearfield workbench](headphone-and-workbench-monitoring.md#nearfield-workbench).

### Studio monitors in a closed garage

This is the [default preset](#quick-start). A studio output is too hot for most inputs, so the 10 dB belong on the analog side: the input trim or
the -10 dB switch on the back of the monitor, or an inline pad. Then the interface can run close to full scale.
**Do not count the trim twice**, once as a pad and once in the sensitivity.

### Horns

A horn turns the same millivolts into far more sound. 107 dB instead of 88 dB of sensitivity are 19 dB more music, and 19 dB more hiss:

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset horn-low-dynamic-range-warn; echo "exit status: $?"
```

```text
System noise floor audit

Preset: horn-low-dynamic-range-warn
  Horn speakers of 107 dB on a source with little dynamic range, on a very quiet night: audible hiss
  ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: WARN

Gain structure:
  DAC at 0 dBFS        2 Vrms (+8.24 dBu), consumer_2vrms, dynamic range 88 dB
  After trim and pad   2 Vrms (+8.24 dBu), digital trim 0 dB, analog pad 0 dB
  After the limiter    1.783 Vrms (+7.24 dBu), ceiling -1 dBFS
  Amplifier input      2 Vrms (+8.24 dBu) for full power, gain 26 dB
  Overdrive            +0.00 dB, no clipping
  Speaker              107 dB at 1 W and 1 m, 8 ohm, 3 m away

Hiss of the DAC:
  At 1 m               42.0 dB SPL
  At the listener      32.4 dB SPL: audible

Background noise:
  Level                28.0 dBA (given level)
  Noise criterion      not known without octave bands
  Listening level      70 dBA for 60 minutes, with the noise 70.0 dBA
  Room to the ceiling  57.0 dB from the noise to 85 dBA
  Noise dose           0.4 % of the day of NIOSH
  Trim of the music    0 dB
  Hearing protection   not needed at this level

Derived from both:
  Hiss + background    33.8 dB
  System SNR           36.2 dB at the listening level
  Listening - hiss     37.6 dB
  Hiss - background    +4.4 dB, not masked by the background
  Chain SNR            87.0 dB from the DAC noise to the loudest clean sine
  Loudest clean sine   119.4 dB SPL at the listener, +49.4 dB against the listening level

Checks:
  [PASS] overdrive: The DAC stays 0.00 dB below clipping of the amplifier input.
  [PASS] limiter_ceiling: The limiter ceiling of -1 dBFS leaves room for peaks between the samples.
  [WARN] hiss: The DAC noise is 32.4 dB SPL at the listener: audible.
  [PASS] gain_staging_audit: The audit passes.
  [PASS] tool_noise: The noise is below 80 dBA.
  [PASS] niosh_dose: The session uses 0.4 % of the daily noise dose of NIOSH.
  [PASS] combined_level: Noise and music together are 70.0 dBA.
  [PASS] dynamic_range: 57.0 dB are left between the noise and the ceiling of 85 dBA.
  [PASS] masking: The music stands clear of the noise.
  [PASS] noise_floor_audit: The audit passes.
  [WARN] hiss_against_background: The hiss is 4.4 dB above the background.
  [PASS] system_snr: The SNR over hiss and background together is 36.2 dB, at least the 20 dB that
    this audit asks for.
  [PASS] level_in_reach: The chain gives at most 119.4 dB SPL cleanly at the listener: 49.4 dB more
    than the 70 dBA to listen at.
  [not judged] noise_criterion: An NC rating needs the octave bands.
  [not judged] rumble: The C minus A index needs ambient_dbc or the octave bands.

Recommendations:
  - Against hiss, use an analog pad or less amplifier gain. A digital trim does not lower it.
  - Do not count on the background to mask the hiss: it comes back as soon as the garage is quiet.

Safety note:
  - Read-only: nothing was measured, played, written or applied. Trims, pads and limiter ceilings
    are cuts only. Never turn up the music against noise or hiss. Lower the volume before you change
    a pad, a trim or a gain.
exit status: 0
```

The gain structure is perfect, and it still hisses. The hiss is 4.4 dB **above** the background, so the chain decides. The system SNR still
passes with 36.2 dB: the music is well above the noise, but in the pauses you hear it. Three ways out:

```sh
for fix in "--dac-dynamic-range-db 112" "--analog-pad-db -12" "--amp-gain-db 14"; do echo "$fix"; python3 examples/noise-floor/audit_noise_floor.py --preset horn-low-dynamic-range-warn $fix | grep -E '^OVERALL|At the listener|WARN\]|Loudest'; done
```

```text
--dac-dynamic-range-db 112
OVERALL STATUS: PASS
  At the listener      8.4 dB SPL: inaudible
  Loudest clean sine   119.4 dB SPL at the listener, +49.4 dB against the listening level
--analog-pad-db -12
OVERALL STATUS: WARN
  At the listener      20.4 dB SPL: moderate
  Loudest clean sine   107.4 dB SPL at the listener, +37.4 dB against the listening level
  [WARN] overdrive: The DAC stays 12.00 dB below full power, more than 6 dB.
  [WARN] hiss: The DAC noise is 20.4 dB SPL at the listener: moderate.
--amp-gain-db 14
OVERALL STATUS: WARN
  At the listener      20.4 dB SPL: moderate
  Loudest clean sine   107.4 dB SPL at the listener, +37.4 dB against the listening level
  [WARN] hiss: The DAC noise is 20.4 dB SPL at the listener: moderate.
```

- **A quieter DAC** repairs it without a side effect.
- **A 12 dB pad** lowers the hiss just as it says. The new warning is about full power, which a horn at 70 dBA never needs: 107.4 dB SPL are
  left. Here you can accept that `WARN` about the level. The hiss of 20.4 dB is right at the limit.
- **12 dB less amplifier gain** does the same to the hiss. The script takes the sensitivity as a separate number. On a real
  amplifier with a gain switch, the input for full power rises too, so change `--amp-sensitivity-vrms` as well.

On an active horn system, the pad belongs in the line of the horn. **Every tweeter and horn still needs its high-pass**: a pad is no
protection.

### PA with the bay open

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset open-bay-pa-warn | grep -E '^OVERALL|At the listener|  Level|Masked|Hiss|SNR  |WARN\]|masks the music|asks for'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: WARN
Hiss of the DAC:
  At the listener      -9.0 dB SPL: inaudible
  Level                61.9 dBA / 73.5 dBC (noise preset open_bay_street, an estimate)
  Masked bands         63 Hz
  Hiss + background    61.9 dB
  System SNR           18.1 dB at the listening level
  Hiss - background    -70.9 dB, masked by the background
  Chain SNR            115.0 dB from the DAC noise to the loudest clean sine
  [WARN] masking: The noise is less than 10 dB below the listening level or above it at 63 Hz and
    masks the music there.
  [WARN] system_snr: The SNR over hiss and background together is 18.1 dB, less than the 20 dB that
    this audit asks for.
exit status: 0
```

The hiss is 70.9 dB below the street. **Nothing you buy for the signal chain changes this.** Closing the door does. With the quiet garage of
`idle_garage` instead:

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset open-bay-pa-warn --noise-preset idle_garage | grep -E '^OVERALL|At the listener|  Level|Masked|Hiss|SNR  |WARN\]'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: PASS
Hiss of the DAC:
  At the listener      -9.0 dB SPL: inaudible
  Level                40.5 dBA / 52.6 dBC (noise preset idle_garage, an estimate)
  Masked bands         none
  Hiss + background    40.5 dB
  System SNR           39.5 dB at the listening level
  Hiss - background    -49.5 dB, masked by the background
  Chain SNR            115.0 dB from the DAC noise to the loudest clean sine
exit status: 0
```

If the door has to stay open, put the speakers closer to the people, or accept that the bass is masked. A bass boost would only go out to the
[neighbors](neighbor-noise-and-open-door.md).

### Compressor running

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset compressor-running-pa-fail; echo "exit status: $?"
```

```text
System noise floor audit

Preset: compressor-running-pa-fail
  The PA with a piston compressor running: pause the music, do not play over it
  ILLUSTRATIVE, MADE-UP EXAMPLE VALUES, not measurements. Replace them with your own.

OVERALL STATUS: FAIL

Gain structure:
  DAC at 0 dBFS        4 Vrms (+14.26 dBu), balanced_pro_4dbu, dynamic range 116 dB
  After trim and pad   1.265 Vrms (+4.26 dBu), digital trim 0 dB, analog pad -10 dB
  After the limiter    1.127 Vrms (+3.26 dBu), ceiling -1 dBFS
  Amplifier input      1.4 Vrms (+5.14 dBu) for full power, gain 29 dB
  Overdrive            -0.88 dB, no clipping
  Speaker              97 dB at 1 W and 1 m, 8 ohm, 4 m away

Hiss of the DAC:
  At 1 m               3.0 dB SPL
  At the listener      -9.0 dB SPL: inaudible

Background noise:
  Level                84.6 dBA / 90.8 dBC (noise preset air_compressor, an estimate)
  Noise criterion      above NC-70
  Masked bands         63, 125, 250, 500, 1000, 2000, 4000 Hz
  Listening level      80 dBA for 60 minutes, with the noise 85.9 dBA
  Room to the ceiling  0.4 dB from the noise to 85 dBA
  Noise dose           15.3 % of the day of NIOSH
  Trim of the music    pause the music
  Hearing protection   wear it

Derived from both:
  Hiss + background    84.6 dB
  System SNR           -4.6 dB at the listening level
  Listening - hiss     89.0 dB
  Hiss - background    -93.6 dB, masked by the background
  Chain SNR            115.0 dB from the DAC noise to the loudest clean sine
  Loudest clean sine   106.0 dB SPL at the listener, +26.0 dB against the listening level

Checks:
  [PASS] overdrive: The DAC stays 0.88 dB below clipping of the amplifier input.
  [PASS] limiter_ceiling: The limiter ceiling of -1 dBFS leaves room for peaks between the samples.
  [PASS] hiss: The DAC noise is -9.0 dB SPL at the listener: inaudible.
  [PASS] gain_staging_audit: The audit passes.
  [FAIL] tool_noise: The noise alone is 84.6 dBA: loud tools are running.
  [PASS] niosh_dose: The session uses 15.3 % of the daily noise dose of NIOSH.
  [WARN] combined_level: Noise and music together are 85.9 dBA, at or above the limit of 85 dBA that
    NIOSH recommends for 8 hours.
  [PASS] noise_criterion: The background is above NC-70; the 250 Hz band governs.
  [PASS] rumble: C minus A is 6.2 dB: no strong rumble.
  [WARN] dynamic_range: Only 0.4 dB are left between the noise and the ceiling of 85 dBA.
  [WARN] masking: The noise is less than 10 dB below the listening level or above it at 63, 125,
    250, 500, 1000, 2000, 4000 Hz and masks the music there. The listening level is not above the
    noise as a whole.
  [PASS] noise_floor_audit: The audit passes.
  [PASS] hiss_against_background: The hiss is 93.6 dB below the background.
  [WARN] system_snr: The SNR over hiss and background together is -4.6 dB, less than the 20 dB that
    this audit asks for.
  [PASS] level_in_reach: The chain gives at most 106.0 dB SPL cleanly at the listener: 26.0 dB more
    than the 80 dBA to listen at.

Recommendations:
  - Pause the music while loud tools run, and wear hearing protection. Never turn the speakers up
    against tool noise.
  - Wear hearing protection for as long as it is this loud.
  - Reduce the noise: switch off fans and tools that are not needed, or close the bay door.
    Otherwise accept the masking; do not play louder.
  - Measure the noise with a sound level meter: the preset is a typical estimate.
  - Improve the SNR by less noise, not by more level.

Safety note:
  - Read-only: nothing was measured, played, written or applied. Trims, pads and limiter ceilings
    are cuts only. Never turn up the music against noise or hiss. Lower the volume before you change
    a pad, a trim or a gain.
exit status: 1
```

It is the same PA with the same clean gain structure, and a `FAIL`: the compressor alone is louder than the music. To get 20 dB above it, the PA
would have to play at 105 dBA, where NIOSH allows less than 5 minutes a day. **Pause the music and wear hearing protection.** The
[hearing safety and noise dose guide](hearing-safety-and-noise-dose-guide.md) does the sums for a whole day, and the
[speech guide](speech-clarity-and-workshop-pa-guide.md#announcements-over-a-compressor) covers announcements.

## Fix the gain structure

The order matters. **Amplifier at minimum and off while you plug.**

1. **Write down** the DAC output at 0 dBFS and its dynamic range, the input sensitivity and gain of the amplifier, and the sensitivity and
   impedance of the speaker.
2. **Run the script with your values**, with the distance of the nearest listener.
3. **`Overdrive` above 0?** Fit a pad of that size.
4. **Take digital trims back** that were only there to tame the level.
5. **Hiss still `moderate`?** A bigger pad or less amplifier gain, as long as `Loudest clean sine` stays above what you need.
6. **Start again at a low volume** and listen.

Step 4 is the one people forget. The RCA preset has a digital trim of -8.5 dB. Only adding a pad cures the hiss and creates a new warning:

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset high-gain-rca-hiss-warn --analog-pad-db -12 | sed -n '/^Replaced/,/^Background/p' | sed '$d'
```

```text
Replaced:
  --analog-pad-db: -12 instead of 0

OVERALL STATUS: WARN

Gain structure:
  DAC at 0 dBFS        2 Vrms (+8.24 dBu), consumer_2vrms, dynamic range 92 dB
  After trim and pad   0.1888 Vrms (-12.26 dBu), digital trim -8.5 dB, analog pad -12 dB
  After the limiter    0.1888 Vrms (-12.26 dBu), ceiling -1 dBFS
  Amplifier input      0.775 Vrms (+0.00 dBu) for full power, gain 32 dB
  Overdrive            -12.27 dB, no clipping, under-driven
  Speaker              92 dB at 1 W and 1 m, 8 ohm, 2.5 m away

Hiss of the DAC:
  At 1 m               17.0 dB SPL
  At the listener      9.0 dB SPL: inaudible
```

The hiss is down from 21.0 to 9.0 dB SPL, but trim and pad together take off 20.5 dB. Take the trim out:

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset high-gain-rca-hiss-warn --analog-pad-db -12 --digital-trim-db 0 | sed -n '/^Replaced/,/^Background/p' | sed '$d'
```

```text
Replaced:
  --digital-trim-db: 0 instead of -8.5
  --analog-pad-db: -12 instead of 0

OVERALL STATUS: PASS

Gain structure:
  DAC at 0 dBFS        2 Vrms (+8.24 dBu), consumer_2vrms, dynamic range 92 dB
  After trim and pad   0.5024 Vrms (-3.76 dBu), digital trim 0 dB, analog pad -12 dB
  After the limiter    0.4477 Vrms (-4.76 dBu), ceiling -1 dBFS
  Amplifier input      0.775 Vrms (+0.00 dBu) for full power, gain 32 dB
  Overdrive            -3.77 dB, no clipping
  Speaker              92 dB at 1 W and 1 m, 8 ohm, 2.5 m away

Hiss of the DAC:
  At 1 m               17.0 dB SPL
  At the listener      9.0 dB SPL: inaudible
```

That is a `PASS`, and the same chain as the preset `analog-pad-fix-pass`.

### Do not drown the hum

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset ground-loop-hot-input-fail | grep -E '^OVERALL|DAC at|Amplifier input|Overdrive|At the listener|FAIL\]|count as|analog pad to'; echo "exit status: ${PIPESTATUS[0]}"
```

```text
OVERALL STATUS: FAIL
  DAC at 0 dBFS        4.887 Vrms (+16.00 dBu), studio_interface_16dbu, dynamic range 118 dB
  Amplifier input      1 Vrms (+2.22 dBu) for full power, gain 26 dB
  Overdrive            +13.78 dB, clips from -13.78 dBFS up
  At the listener      -7.2 dB SPL: inaudible
  [FAIL] overdrive: The DAC overdrives the amplifier input by 13.78 dB, more than the 6 dB that
    count as mild.
  - Set the analog pad to -13.79 dB. This also lowers the hiss.
exit status: 1
```

Somebody has hum and feeds the amplifier as hot as possible, to lift the music above it. Now everything from -13.78 dBFS up clips.
The low hiss looks good, and **the hum is not in the numbers at all**. Repair the [ground loop](sound-troubleshooting.md#hum), and use a pad.
`--analog-pad-db -14` makes this preset pass.

## Pair it with the DSP

Garage Audio only cuts, and that fits a good gain structure. But every digital cut sits **before** the DAC and so acts like a digital trim:

| In the DSP | What it does to the hiss of the DAC | In the script |
|---|---|---|
| **EQ cuts** | Nothing. The music gets quieter at these frequencies, the hiss does not | Not known |
| **Headroom**, at least 6 dB in the stack | Nothing | Add it to `--digital-trim-db` if you like |
| **Limiter ceiling** | Nothing. It only holds down peaks | `--limiter-ceiling-db` |
| **Pad after the DAC** | Lowers it | `--analog-pad-db` |

- **Do not make up for cuts with digital gain.** The worker refuses any gain above 0 dB, and so does this script. If you need more level, take out
  analog attenuation, step by step and with the volume down.
- **The headroom can bring an `under-driven` warning.** The default preset with `--digital-trim-db -6` is 6.88 dB below full power and warns. If
  `Loudest clean sine` is far above your listening level, that is fine.
- **The limits of the limiter are narrower than those of the script.** The worker accepts ceilings from **-12 to -0.1 dBFS**. The script takes
  anything from -200 to 0 dBFS and only warns above -0.1, so a `PASS` here does not mean that the worker accepts the value.
- **A pad helps the limiter too.** The same ceiling then means less voltage at the driver. Work out the right ceiling with
  [gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md#what-kills-a-driver). This script knows no power rating.
- **After a change, lint the configuration** if you run a CamillaDSP of your own: [safety linting](camilladsp-safety-linting-guide.md) finds
  boosts, a missing limiter and a tweeter without its high-pass.

What is enforced live, and where, is in the [safety invariants](safety-invariants.md#limiter-headroom-and-cuts).

## Use the script

### Presets

**They are examples and not your system.** The figures are rounded and come from the reports of the script:

| Preset | Status | Hiss | Background | System SNR | Shows |
|---|---|---|---|---|---|
| `quiet-studio-monitors-pass` | `PASS` | -10.6 dB SPL | 40.5 dBA | 34.5 dB | The default. All in order |
| `nearfield-workbench-desk-pass` | `PASS` | 1.1 dB SPL | 38.0 dBA | 34.0 dB | A matched dongle at arm's length |
| `analog-pad-fix-pass` | `PASS` | 9.0 dB SPL | 40.5 dBA | 34.5 dB | The RCA chain below, repaired |
| `high-gain-rca-hiss-warn` | `WARN` | 21.0 dB SPL | 40.5 dBA | 34.5 dB | A digital trim that leaves the hiss |
| `horn-low-dynamic-range-warn` | `WARN` | 32.4 dB SPL | 28.0 dBA | 36.2 dB | Hiss louder than a quiet night |
| `hot-rca-bookshelf-warn` | `WARN` | -9.0 dB SPL | 48.1 dBA | 26.9 dB | 3.10 dB too hot |
| `digital-volume-open-bay-warn` | `WARN` | -9.0 dB SPL | 61.9 dBA | 13.1 dB | 40 dB of trim, too little level |
| `open-bay-pa-warn` | `WARN` | -9.0 dB SPL | 61.9 dBA | 18.1 dB | The street masks the bass |
| `ground-loop-hot-input-fail` | `FAIL` | -7.2 dB SPL | 40.5 dBA | 34.5 dB | 13.78 dB too hot |
| `compressor-running-pa-fail` | `FAIL` | -9.0 dB SPL | 84.6 dBA | -4.6 dB | Loud tool: pause the music |

```sh
python3 examples/noise-floor/audit_noise_floor.py --list-presets
```

```text
Presets (illustrative, made-up example values, not measurements):
  quiet-studio-monitors-pass     PASS  Balanced DAC with a 10 dB pad into active studio monitors, in a quiet closed garage (default)
  nearfield-workbench-desk-pass  PASS  USB dongle into small powered speakers at arm's length on the workbench, with a known dBA and dBC
  analog-pad-fix-pass            PASS  The high-gain RCA chain below with a 12 dB analog pad and no digital trim: no overdrive and less hiss
  high-gain-rca-hiss-warn        WARN  Noisy unbalanced RCA output into a sensitive high-gain amplifier, tamed by a digital trim: the hiss stays
  horn-low-dynamic-range-warn    WARN  Horn speakers of 107 dB on a source with little dynamic range, on a very quiet night: audible hiss
  hot-rca-bookshelf-warn         WARN  2 Vrms RCA output straight into a 1.4 Vrms input: about 3 dB too hot, without any hiss
  digital-volume-open-bay-warn   WARN  Volume set by a 40 dB digital trim, with the bay door open to the street: little SNR and not enough level
  open-bay-pa-warn               WARN  PA speakers with a clean gain structure, but street traffic through the open bay masks the bass
  ground-loop-hot-input-fail     FAIL  What not to do: +16 dBu into a 1 Vrms input to drown the hum of a ground loop. The input clips long before full scale. Fix the loop instead; the hum itself is not in the model
  compressor-running-pa-fail     FAIL  The PA with a piston compressor running: pause the music, do not play over it
```

### How it judges

| Check | `WARN` | `FAIL` |
|---|---|---|
| `overdrive` | Up to 6 dB too hot, or more than 6 dB below full power | **More than 6 dB too hot** |
| `limiter_ceiling` | Above -0.1 dBFS | |
| `hiss` | 20 dB SPL or more at the listener | |
| `hiss_against_background` | More than 3 dB above the background | |
| `system_snr` | Below 20 dB | |
| `level_in_reach` | The chain cannot reach the listening level cleanly | |
| `tool_noise` | | **Background of 80 dBA or more** |
| `niosh_dose` | | **Above 100 %** |
| `combined_level`, `rumble`, `dynamic_range`, `masking` | As in the [noise floor advisor](../noise-floor-advisor.md#thresholds) | |
| `gain_staging_audit`, `noise_floor_audit` | Only the overdrive is refused, which is judged by its size above | Anything else |

`noise_criterion` is for information. Without octave bands it is `not judged`, and that never counts as passed.

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL` |
| 2 | An option cannot be used. One line on standard error that starts with `error: ` |

**`WARN` also exits with 0.** A program that has to stop on warnings must read `status` in the JSON.

### All options

Start from the nearest preset. An option replaces that one value, and the report lists it under `Replaced`. `--help` prints this list too.

| Option | Limits | Meaning |
|---|---|---|
| `--preset NAME` | See above | The system to start from. Default: `quiet-studio-monitors-pass` |
| `--list-presets` | | List the presets and stop. Takes no value options |
| `--json`, `--format text\|json` | | JSON instead of text; `--json` is short for `--format json` |
| `-h`, `--help` | | The help, with the formulas |
| **Gain structure and hiss** | | |
| `--dac-preset NAME` | `usb_dongle_1vrms`, `consumer_2vrms`, `balanced_pro_4dbu`, `studio_interface_16dbu` | [Class of the DAC](../gain-staging.md#dac-presets) |
| `--dac-max-vrms N` | Up to 100 | Output at 0 dBFS in Vrms. Wins over the class |
| `--dac-max-dbu N` | -60 to 40 | The same in dBu. Both together only if they agree |
| `--dac-dynamic-range-db N` | Above 0, to 150 | Decides about the hiss |
| `--digital-trim-db N` | -200 to 0 | Cut before the limiter |
| `--limiter-ceiling-db N` | -200 to 0 | In dBFS |
| `--analog-pad-db N` | -200 to 0 | Cut between the DAC and the amplifier |
| `--amp-sensitivity-vrms N` | Up to 100 | Input for the rated output of the amplifier |
| `--amp-gain-db N` | 0 to 100 | Voltage gain |
| `--speaker-sensitivity N` | Above 0, to 130 | dB SPL at 1 W and 1 m |
| `--speaker-impedance N` | Above 0, to 10000 | Nominal, in ohm |
| `--distance N` | Above 0, to 1000 | From the speaker to the listener, in m |
| **Background and listening** | | |
| `--noise-preset NAME` | `idle_garage`, `mini_split_hvac`, `box_fan`, `open_bay_street`, `dust_collector`, `air_compressor`, `table_saw` | [Typical background](../noise-floor-advisor.md#presets), an estimate |
| `--ambient-dba N` | 0 to 140 | Background from a sound level meter |
| `--octave-bands N,N,N,N,N,N,N,N` | 0 to 140 each | Unweighted, 63 Hz to 8 kHz |
| `--ambient-dbc N` | 0 to 140 | Background in dBC, for the rumble. Not with a noise preset |
| `--listening-dba N` | 30 to 110 | Level of the music at the listener |
| `--session-minutes N` | Above 0, to 240 | For the noise dose |
| `--safe-ceiling-dba N` | 30 to 85 | Can be lowered, never raised |

- **The background has one source.** `--noise-preset`, `--ambient-dba` or `--octave-bands` replaces the one of the preset together with its dBC
  level. Two of them together are refused.
- **A stated dynamic range stays when you only change the DAC class.** The RCA and horn presets state one. Give `--dac-dynamic-range-db` along with
  `--dac-preset` there.

### Your own system

Take the background at your seat with a sound level meter, slow, with the system off. This is an example with made-up values:

```sh
python3 examples/noise-floor/audit_noise_floor.py --dac-max-vrms 2.1 --dac-dynamic-range-db 105 --analog-pad-db -6 --amp-sensitivity-vrms 1.2 --amp-gain-db 29 --speaker-sensitivity 90 --distance 1.5 --ambient-dba 44 --ambient-dbc 58 --listening-dba 72 | sed -n '/^Replaced/,/^Checks/p' | sed '$d'
```

```text
Replaced:
  --dac-max-vrms: 2.1 instead of none
  --dac-dynamic-range-db: 105 instead of none
  --analog-pad-db: -6 instead of -10
  --amp-sensitivity-vrms: 1.2 instead of 1.4
  --amp-gain-db: 29 instead of 26
  --speaker-sensitivity: 90 instead of 88
  --distance: 1.5 instead of 1.2
  --noise-preset: none instead of idle_garage
  --ambient-dba: 44 instead of none
  --ambient-dbc: 58 instead of none
  --listening-dba: 72 instead of 75

OVERALL STATUS: PASS

Gain structure:
  DAC at 0 dBFS        2.1 Vrms (+8.66 dBu), given level, dynamic range 105 dB
  After trim and pad   1.052 Vrms (+2.66 dBu), digital trim 0 dB, analog pad -6 dB
  After the limiter    0.938 Vrms (+1.66 dBu), ceiling -1 dBFS
  Amplifier input      1.2 Vrms (+3.80 dBu) for full power, gain 29 dB
  Overdrive            -1.14 dB, no clipping
  Speaker              90 dB at 1 W and 1 m, 8 ohm, 1.5 m away

Hiss of the DAC:
  At 1 m               5.4 dB SPL
  At the listener      1.9 dB SPL: inaudible

Background noise:
  Level                44.0 dBA / 58.0 dBC (given level)
  Noise criterion      not known without octave bands
  Listening level      72 dBA for 120 minutes, with the noise 72.0 dBA
  Room to the ceiling  41.0 dB from the noise to 85 dBA
  Noise dose           1.2 % of the day of NIOSH
  Trim of the music    0 dB
  Hearing protection   not needed at this level

Derived from both:
  Hiss + background    44.0 dB
  System SNR           28.0 dB at the listening level
  Listening - hiss     70.1 dB
  Hiss - background    -42.1 dB, masked by the background
  Chain SNR            104.0 dB from the DAC noise to the loudest clean sine
  Loudest clean sine   105.9 dB SPL at the listener, +33.9 dB against the listening level
```

**The `Preset` line of the report still names the preset you started from**, with its description. The `Replaced` list is what counts. What you do not
replace, such as the impedance and the 120 minutes here, comes from the preset.

### JSON for programs

`--json` prints the whole report. This excerpt is only its `derived` part, for the horn preset:

```sh
python3 examples/noise-floor/audit_noise_floor.py --preset horn-low-dynamic-range-warn --json | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["derived"], indent=2))'
```

```text
{
  "derived": true,
  "system_noise_db": 33.77994,
  "system_snr_db": 36.22006,
  "listening_minus_hiss_db": 37.552725,
  "hiss_minus_background_db": 4.447275,
  "hiss_masked_by_background": false,
  "chain_snr_db": 87.0,
  "max_clean_level_db": 119.447275,
  "headroom_above_listening_db": 49.447275,
  "formulas": {
    "system_noise_db": "10 * log10(10 ** (idle_spl_listening_db / 10) + 10 ** (ambient_dba / 10))",
    "system_snr_db": "target_listening_dba - system_noise_db",
    "listening_minus_hiss_db": "target_listening_dba - idle_spl_listening_db",
    "hiss_minus_background_db": "idle_spl_listening_db - ambient_dba",
    "hiss_masked_by_background": "idle_spl_listening_db < ambient_dba",
    "chain_snr_db": "20 * log10(min(post_limiter_vrms, amp_input_sensitivity_vrms) / post_pad_noise_vrms)",
    "max_clean_level_db": "idle_spl_listening_db + chain_snr_db",
    "headroom_above_listening_db": "max_clean_level_db - target_listening_dba"
  }
}
```

| Field | Use |
|---|---|
| `status`, `exit_code` | The verdict |
| `inputs`, `replaced` | What was judged, and what you changed |
| `gain_staging`, `noise_floor` | The complete results of the two advisors |
| `derived` | The figures of this script, with their formulas |
| `findings`, `not_judged`, `recommendations` | The checks, what could not be checked, and what to do |
| `audits` | What the audit functions of the advisors say about the two results |
| `read_only`, `applied`, `live_sound_changed`, `measured` | Always `true`, `false`, `false`, `false` |

### If an option cannot be used

A pad above 0 dB would be a boost, so it is refused and not judged:

```sh
python3 examples/noise-floor/audit_noise_floor.py --analog-pad-db 3; echo "exit status: $?"
```

```text
error: --analog-pad-db: must be a number from -200 to 0 dB
exit status: 2
```

Two sources for the same background contradict each other:

```sh
python3 examples/noise-floor/audit_noise_floor.py --noise-preset box_fan --ambient-dba 40; echo "exit status: $?"
```

```text
error: --noise-preset and --ambient-dba: give only one source of the background noise
exit status: 2
```

The error goes to standard error and is never JSON, also with `--json`. Standard output stays empty.

## What this does not check

The script is a calculator with clear rules. It knows what you type in and nothing else:

- **Nothing is measured.** A wrong data sheet gives a wrong hiss with one neat decimal. Your ear at the seat, with nothing playing, has the last
  word.
- **The amplifier's own noise is not in it.** With many active speakers it is the larger part. A `PASS` does not promise a silent speaker, and a pad
  does nothing against it.
- **No hum and no buzz.** Ground loops, cables and USB noise are not in the model, and there is no option for a balanced cable.
- **One DAC channel and one speaker.** Two speakers are louder, and in an active system every driver has a chain of its own.
- **No power limit.** `Loudest clean sine` is where the chain clips and not what a speaker survives. The 119.4 dB SPL of the horn preset are no
  invitation.
- **Hiss is an unweighted level, the background is in dBA**, and the script compares and adds them as they are. Data sheets often state an
  A-weighted dynamic range, which looks a few dB better. Read differences of a few dB as "about the same".
- **No spectrum of the hiss.** You can hear hiss below a rumble of the same level. `masked` is a comparison of two numbers.
- **The distance law is for the open air.** In a garage the walls send sound back, so far from the speaker the level falls less than calculated,
  for the hiss as well.
- **The presets are estimates**, for the systems and for the background. A real tool can easily be 10 dB louder.
- **Three limits are rules of thumb of this script:** 20 dB of system SNR, hiss 3 dB above the background, and 6 dB for severe overdrive. No
  standard says so.
- **The dose counts only this session**, without the hiss and without the rest of your day. **It is no medical advice** and no workplace
  assessment. If your ears ring or sound feels dull, it was too loud.
- **It is read-only.** It turns no knob and cannot see whether you fitted the pad.

## Run the tests

```sh
python3 -m unittest discover -s examples/noise-floor -p 'test_*.py'
```

They need no audio device and no network.

## See also

- [Gain staging, headroom and the safety limiter](gain-staging-and-limiter-guide.md): the same chain with driver ratings and limiter ceilings
- [Gain staging planner](../gain-staging.md) and [noise floor advisor](../noise-floor-advisor.md): all formulas, fields and limits
- [Measurement microphone, sweep QA and noise floor](measurement-mic-and-sweep-qa.md): how quiet it has to be for a measurement
- [Hearing safety and noise dose](hearing-safety-and-noise-dose-guide.md): why the answer to noise is never more level
- [CamillaDSP safety linting](camilladsp-safety-linting-guide.md) and [safety invariants](safety-invariants.md): only cuts, and a limiter that stays on
- [Hardware wiring and pre-power-on safety](hardware-wiring-and-safety.md): cables, ground loops and the order of power
- [Turntable, tape deck or mixer](analog-and-vinyl-setup.md): sources that bring noise of their own
- [Sound troubleshooting](sound-troubleshooting.md): start from what you hear
