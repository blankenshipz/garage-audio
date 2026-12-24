# Audio and DSP glossary

The words that you meet in the advisors, the guides and the dashboard of Garage Audio, in plain language. Each entry says what the term
means, why it matters in a garage, and which number or rule Garage Audio uses.

**Status:** the rules are tested in software with synthetic data. Most have not been confirmed on real speakers
([status](../../README.md#status)).

## How to read an entry

- **In Garage Audio** gives the rule, if there is one. **Live** means that the device worker enforces it on the Docker stack. **Advisor**
  means that a read-only planner checks the numbers that you enter, and stops nothing. The full list is in the
  [safety invariants](safety-invariants.md#the-table).
- **More** links to the page with formulas and examples.
- Words about the software, such as *carrier* or *device worker*, are in the [architecture glossary](../design/architecture.md#glossary).

## Index

[ABX test and p-value](#abx-test-and-p-value) ·
[Baffle step](#baffle-step) ·
[Balanced line](#balanced-line) ·
[Bass trap](#bass-trap) ·
[Bi-amp](#bi-amp) ·
[Comb filtering](#comb-filtering) ·
[Crest factor](#crest-factor) ·
[Crossover](#crossover) ·
[Cut-only PEQ](#cut-only-peq) ·
[Damping factor](#damping-factor) ·
[dB SPL, dBA and dBC](#db-spl-dba-and-dbc) ·
[dBFS, dBu and dBV](#dbfs-dbu-and-dbv) ·
[Delay and latency](#delay-and-latency) ·
[Early reflections](#early-reflections) ·
[Farina log sweep](#farina-log-sweep) ·
[GFCI](#gfci) ·
[Ground loop and isolation](#ground-loop-and-isolation) ·
[Haas effect](#haas-effect) ·
[Headroom](#headroom) ·
[Impedance](#impedance) ·
[ISO 226 equal loudness](#iso-226-equal-loudness) ·
[Isolation mount](#isolation-mount) ·
[Limiter](#limiter) ·
[Linkwitz-Riley 24 dB per octave](#linkwitz-riley-24-db-per-octave) ·
[Maekawa diffraction](#maekawa-diffraction) ·
[Microphone calibration](#microphone-calibration) ·
[NIOSH 3 dB exchange rate](#niosh-3-db-exchange-rate) ·
[OFC and CCA](#ofc-and-cca) ·
[Polarity and phase](#polarity-and-phase) ·
[Port tuning](#port-tuning) ·
[Pull-out safety factor](#pull-out-safety-factor) ·
[Q factor](#q-factor) ·
[QRD and skyline diffusers](#qrd-and-skyline-diffusers) ·
[Reflection-free gate](#reflection-free-gate) ·
[Room modes](#room-modes) ·
[RT60 and decay](#rt60-and-decay) ·
[SBIR](#sbir) ·
[Schroeder frequency](#schroeder-frequency) ·
[Signal-to-noise ratio](#signal-to-noise-ratio) ·
[Subsonic high-pass](#subsonic-high-pass) ·
[Target curve](#target-curve) ·
[THD](#thd) ·
[Tip-over safety factor](#tip-over-safety-factor) ·
[Trim](#trim) ·
[Xmax](#xmax)

## Levels and units

### dBFS, dBu and dBV

Three scales for the level of a signal. **dBFS** is digital: 0 dBFS is the highest value there is, so real levels are negative. **dBu**
and **dBV** are analog voltages: 0 dBu is 0.775 V and 0 dBV is 1 V, so 0 dBV is about +2.2 dBu.

- **Why it matters:** a DAC turns dBFS into volts. If that voltage is more than the amplifier input takes, it distorts, however clean the
  digital side is.
- **In Garage Audio:** limits on the signal are in dBFS, such as -12 dBFS for a measurement (live). The gain staging planner converts to
  volts and dBu. It does not use dBV.
- **More:** [gain staging](../gain-staging.md#from-the-dac-to-the-amplifier), [match the levels](hardware-wiring-and-safety.md#match-the-levels)

### dB SPL, dBA and dBC

**dB SPL** is how strong the sound is in the air. **dBA** leaves out much of the bass, roughly like the ear at low levels, and **dBC** keeps
most of it.

- **Why it matters:** dBFS does not say how loud it is; the amplifier and the speakers decide that. A large gap between dBC and dBA means
  rumble or heavy bass, which is also what the neighbors hear.
- **In Garage Audio:** no live limit is a loudness limit. The noise floor advisor warns when dBC is more than 20 dB above dBA.
- **More:** [noise floor formulas](../noise-floor-advisor.md#formulas), [open door advisor](../open-door-advisor.md#driveway-etiquette)

### Headroom

The room between the level you play at and the level at which something clips or gives up.

- **Why it matters:** peaks are much higher than the average. Without headroom they are cut off, which sounds harsh and heats tweeters.
- **In Garage Audio:** at least 6 dB is taken off before all filters, from -60 to -6 dB (live). The loudness planner adds up the headroom of
  amplifier and speakers for a target level (advisor).
- **More:** [audio configuration](../audio-configuration.md#runtime-correction-contract),
  [headroom budget](../loudness-planner.md#how-the-headroom-budget-works)

### Crest factor

The distance in dB from the average level to the peaks: about 8 to 10 dB for loud modern masters, 12 to 14 dB for most music, and up to
20 dB for dynamic recordings.

- **Why it matters:** music that averages 10 W with a crest factor of 12 dB needs about 160 W for its peaks.
- **In Garage Audio:** amplifier matching assumes 12 dB. The limiter advisor assumes from 6 dB for a subwoofer to 12 dB for a tweeter.
- **More:** [limiter advisor](../limiter-advisor.md#crest-factor), [amplifier matching](../amp-matching.md#level)

### Trim

A fixed level change for one speaker, to match it to the others.

- **Why it matters:** a sensitive tweeter or a sub in a corner is too loud. Turn it down; do not turn the rest up.
- **In Garage Audio:** -24 to 0 dB, never a boost (live).
- **More:** [trims only cut](../crossover-advisor.md#trims-only-cut),
  [speaker alignment](../agent-tools.md#speaker-alignment-and-snapshots)

## Room acoustics

### Room modes

Standing waves between hard surfaces. At certain low frequencies the bass is loud in one place and almost gone in another.

- **Why it matters:** a garage is a box with hard walls, so its modes are strong. In a length of 6 m, the first one is at 28.6 Hz.
- **In Garage Audio:** `garage-audio room-modes` calculates them. A peak near a mode is a candidate for a cut. A dip is not: move the seat,
  the sub or the speaker.
- **More:** [room modes](../room-acoustics.md#room-modes), [more than one sub](../multisub-optimizer.md#why-more-than-one-sub)

### Schroeder frequency

The frequency above which the modes lie so close together that single ones no longer matter. It is about
`2000 * sqrt(RT60 / volume)`, in seconds and cubic metres.

- **Why it matters:** below it, the room decides the sound, and placement and careful cuts help. Above it, the speaker and the reflections do.
- **In Garage Audio:** without a stated RT60, 0.5 s is assumed. Modes explain a peak or dip only up to this frequency.
- **More:** [Schroeder frequency](../room-acoustics.md#schroeder-frequency)

### SBIR

Speaker boundary interference response: the sound that a nearby wall, floor or ceiling reflects cancels part of the direct sound. The first null is at
`343 / (4 * distance)` Hz, with the distance from the driver to the surface in metres.

- **Why it matters:** a speaker 0.6 m from the wall has a hole at 143 Hz. EQ cannot fill it, because the reflection gets louder too.
- **In Garage Audio:** a null is never boosted. Move the speaker, and keep the distances to different surfaces clearly different, by a
  factor of 1.25 or more.
- **More:** [boundary interference](../room-acoustics.md#boundary-interference-sbir),
  [placement advisor](../placement-advisor.md#boundary-nulls-sbir)

### RT60 and decay

RT60 is the time in seconds that sound takes to fall by 60 dB after it stops. Measurements rarely reach 60 dB, so it is worked out from a
shorter part of the decay, as T20 or T30.

- **Why it matters:** a bare garage rings, and speech and music blur. EQ changes how loud a sound is, not how long it lasts.
- **In Garage Audio:** the starting point for a garage is 0.30 to 0.70 s, and for a workshop 0.40 to 0.90 s (advisor).
- **More:** [decay](../room-decay.md#decay), [targets per room type](../room-decay.md#targets-per-room-type)

### Early reflections

The first copies of the sound, which arrive from the walls, floor, ceiling or workbench shortly after the direct sound.

- **Why it matters:** they colour the sound and move the stereo image. In a narrow garage, the side walls are close and hard.
- **In Garage Audio:** a reflection is worth treating if it arrives within 20 ms and is at most 15 dB quieter than the direct sound (advisor).
- **More:** [early reflections](../imaging-advisor.md#early-reflections)

### Comb filtering

A row of dips and peaks in the response that appears when a sound meets a slightly later copy of itself, from a reflection or a second speaker.

- **Why it matters:** voices sound hollow, and the sound changes as you move along the bench.
- **In Garage Audio:** the first dip is at `343 / (2 * extra path)` Hz, with the path in metres. It is never boosted: treat the surface, or move something.
- **More:** [formulas](../imaging-advisor.md#formulas), [sound through a doorway](../zone-sync.md#sound-through-a-doorway)

### Haas effect

Also called the precedence effect. If a copy of a sound follows within about 30 ms, the ear hears one sound, and places it where the first came
from. Much later copies are heard as an echo.

- **Why it matters:** the nearer speaker wins, even if both are equally loud. Two rooms with an open door between them can sound like an echo.
- **In Garage Audio:** the zone sync planner flags an echo above 30 ms and the imaging advisor above 35 ms. Both are rules of thumb.
- **More:** [Haas zones](../imaging-advisor.md#haas-zones), [sound through a doorway](../zone-sync.md#sound-through-a-doorway)

### Bass trap

An absorber for low frequencies, built as a very thick porous panel or as a box that is tuned to one frequency.

- **Why it matters:** thin foam does nothing for the bass. A tuned trap, or a thick panel with an air gap, can shorten the ringing.
- **In Garage Audio:** the treatment planner sizes membrane and Helmholtz traps from 20 to 300 Hz. It fails a plan that is stated to block an
  exit, a vent or electrical equipment, and unrated material near heat (advisor).
- **More:** [bass traps](../treatment-planner.md#bass-traps), [treatment safety](../treatment-planner.md#safety)

### QRD and skyline diffusers

Panels that scatter sound instead of absorbing it. A **QRD** (quadratic residue diffuser) has a row of wells whose depths follow a prime number,
and scatters in one plane. A **skyline** has blocks of different heights, and scatters up and down as well.

- **Why it matters:** they break up the echo from a bare rear wall without making the room dull. They are deep, heavy, and need distance.
- **In Garage Audio:** sit at least three wavelengths of the design frequency away, about 1.3 m at 800 Hz. Without bolts into the joists,
  a ceiling panel above 5 kg fails by default (advisor).
- **More:** [diffuser formulas](../diffuser-advisor.md#formulas), [safety rules](../diffuser-advisor.md#safety-rules)

### Maekawa diffraction

A way to estimate how much a fence or wall quiets the sound that bends over its top edge. The longer the detour, compared with the wavelength,
the more it helps.

- **Why it matters:** with the bay door open, a fence helps with the treble and hardly with the bass.
- **In Garage Audio:** the open door advisor uses this curve, with at most 20 dB of loss. In its example, a 1.8 m fence takes 9.3 dB off
  1000 Hz, but only 5.4 dB off 63 Hz.
- **More:** [at the neighbor](../open-door-advisor.md#at-the-neighbor)

## DSP and filters

### Cut-only PEQ

A parametric equalizer (PEQ) changes the level around a frequency, with a chosen gain and width. Cut-only means that it can turn down, but
never up.

- **Why it matters:** cutting a peak costs nothing. Filling a dip costs amplifier power and cone travel, and a null stays a null.
- **In Garage Audio:** -12 to 0 dB, Q 0.5 to 10, at most 6 filters per speaker. A boost is refused, not clamped (live).
- **More:** [target curves and cut-only plans](../target-curves.md#safety-limits),
  [correction limits](../audio-configuration.md#runtime-correction-contract)

### Q factor

How narrow a filter or resonance is. A high Q is narrow or rings; a low Q is wide.

- **Why it matters:** many narrow filters follow one microphone position, not the room. The Q of a shelf or high-pass also decides whether it
  overshoots, which is a hidden boost.
- **In Garage Audio:** 0.5 to 10 for a peaking filter, and 0.4 to 0.7071 for a shelf, so that it cannot overshoot (live).
- **More:** [notes on the limits](safety-invariants.md#limiter-headroom-and-cuts), [how a plan is made](../target-curves.md#how-a-plan-is-made)

### Target curve

The response that you aim for, relative to the midrange. Most people like a little more bass and a little less treble than flat.

- **Why it matters:** correcting a room to perfectly flat often sounds thin and sharp.
- **In Garage Audio:** there are five built-in curves, such as `harman-garage`. A positive value is not a boost: it only means that less is
  cut there.
- **More:** [built-in curves](../target-curves.md#built-in-curves)

### Crossover

Filters that split the sound, so that each driver gets only the range it can play.

- **Why it matters:** bass destroys a tweeter, and a small speaker plays cleaner if a sub takes the lowest octaves.
- **In Garage Audio:** between mains and sub, 80 Hz by default. For a bi-amp tweeter, a high-pass from 800 to 8000 Hz is required (live).
  Many tweeters need far more than 800 Hz: the data sheet decides.
- **More:** [crossover advisor](../crossover-advisor.md#tweeter-protection), [passive crossovers](../passive-crossover-advisor.md)

### Linkwitz-Riley 24 dB per octave

A crossover type, short LR4. Both sides are 6 dB down at the crossover frequency and in phase, so together they add up flat. Each octave
beyond it is another 24 dB quieter.

- **Why it matters:** it protects drivers well and needs no polarity flip. The shallower LR2 cancels at the crossover unless one side is inverted.
- **In Garage Audio:** the only type between mains and sub, and the default for bi-amp, where `BW2` and `BW4` are also possible.
- **More:** [slopes and polarity](../crossover-advisor.md#slopes-and-polarity),
  [speaker layouts](../audio-configuration.md#role-based-topologies)

### Subsonic high-pass

A high-pass filter (HPF) that removes the very lowest bass before it reaches a sub.

- **Why it matters:** below the tuning of a ported box, nothing holds the cone back. It moves too far while you hear almost nothing.
- **In Garage Audio:** **the worker does not check this against the port.** It gives subs a high-pass at 20 Hz by default. Only the advisors
  compare the corner with the port tuning: the lowest share they accept is 0.65 to 0.75, depending on the module.
- **More:** [subsonic filter](../enclosure-advisor.md#subsonic-filter), [tweeters and ported subs](safety-invariants.md#tweeters-and-ported-subs)

### Limiter

The last step before the DAC. It stops the signal from going above a fixed level.

- **Why it matters:** it catches a wrong setting or a sudden peak. It distorts when it works, and it does not stop sustained power, so it is
  no volume control.
- **In Garage Audio:** always on and always last, at -12 to -0.1 dBFS, default -1 dBFS (live). It is a clamp, not a look-ahead limiter.
- **More:** [limiter advisor](../limiter-advisor.md#how-it-works), [the invariant](safety-invariants.md#limiter-headroom-and-cuts)

### Delay and latency

A **delay** is waiting time that you add on purpose, so that speakers at different distances arrive together. **Latency** is the time that the
system takes anyway, in buffers, filters and the DAC.

- **Why it matters:** sound needs about 2.9 ms per metre. A sub behind the car and mains at the bench do not arrive together by themselves.
- **In Garage Audio:** 0 to 20 ms per speaker, never negative (live). To make one speaker earlier, delay the others.
- **More:** [subwoofer delay](../crossover-advisor.md#subwoofer-delay), [how latency adds up](../zone-sync.md#how-the-latency-is-added-up)

### Polarity and phase

**Polarity** is which way the cone moves first: normal or inverted. **Phase** is where a tone is in its cycle, and it changes with
frequency, filters and delay.

- **Why it matters:** two drivers that push and pull at the same time cancel. Swapped speaker wires or a wrong sub setting make the bass vanish.
- **In Garage Audio:** only a sub can be inverted on the live system. The phase advisor calculates how two channels add up.
- **More:** [phase summation](../phase-advisor.md#summation), [slopes and polarity](../crossover-advisor.md#slopes-and-polarity)

## Speakers and amplifiers

### Bi-amp

Woofer and tweeter each get their own amplifier channel, and the DSP does the crossover.

- **Why it matters:** it gives full control, but the passive parts that kept bass away from the tweeter are gone. One wrong cable can
  destroy it.
- **In Garage Audio:** without a tweeter high-pass of at least 800 Hz, a bi-amp system does not play (live). A series capacitor is
  strongly recommended as a second layer.
- **More:** [protect the tweeters](hardware-wiring-and-safety.md#bi-amp-protect-the-tweeters), [bi-amp recipe](../recipes/bi-amp.md)

### Port tuning

The frequency at which the air in the port of a bass-reflex box resonates. There, the port makes most of the sound and the cone hardly moves.

- **Why it matters:** it gives deeper bass from the same box. Below the tuning, the cone is unprotected.
- **In Garage Audio:** the length that you really build decides the tuning, not the number you wanted. The air in the port may move at
  17 m/s without a warning, and fails above 25 m/s (advisor).
- **More:** [ported cabinets](../enclosure-advisor.md#ported-cabinets)

### Xmax

How far a cone can move one way before it leaves its clean range, in millimetres.

- **Why it matters:** each octave lower needs four times the movement for the same level. That is why bass boosts and ported boxes without a
  filter damage woofers.
- **In Garage Audio:** the enclosure advisor fails a design that goes beyond `xmax_mm` at any frequency it searches (advisor). The worker does
  not know it.
- **More:** [excursion and power](../enclosure-advisor.md#excursion-and-power)

### Baffle step

Low frequencies spread all around a speaker cabinet, high ones only to the front. So a speaker in free space gets quieter towards the bass, by up to
6 dB.

- **Why it matters:** the same speaker sounds thin on a stand and full against a wall.
- **In Garage Audio:** there is no rule and no calculation for it. The enclosure advisor names it as something that it leaves out. In your own
  measurement it is included.
- **More:** [limitations of the enclosure advisor](../enclosure-advisor.md#limitations), [target curves](../target-curves.md)

### Impedance

How much a speaker resists the current of the amplifier, in ohms. It changes with the frequency, and "8 ohm" is only a nominal value.

- **Why it matters:** speakers in parallel share a lower impedance: two of 8 ohm make 4 ohm. Too low a load overheats the amplifier.
- **In Garage Audio:** a load below the minimum of the amplifier always fails. Without a stated minimum, 0.8 times the nominal value is
  assumed (advisor).
- **More:** [amplifier load](../amp-matching.md#load), [speaker cable and load](hardware-wiring-and-safety.md#speaker-cable-and-load)

### Damping factor

The impedance of the speaker divided by the output impedance of the amplifier, with the cable included. It says how firmly the amplifier holds the cone.

- **Why it matters:** the number in the brochure means little. A long thin cable to the far end of the garage reduces it to a fraction.
- **In Garage Audio:** amplifier matching warns below 10 at the speaker, cable included (advisor).
- **More:** [cable in amplifier matching](../amp-matching.md#cable), [speaker formulas](../cabling-advisor.md#speaker-formulas)

## Measurement

### Farina log sweep

A tone that slides from low to high, spending the same time in every octave. Angelo Farina's method turns the recording into an impulse
response, and moves the distortion apart from it.

- **Why it matters:** it works in a room that is not silent, and one sweep shows response, decay and distortion.
- **In Garage Audio:** at most -12 dBFS, and at most 45 s per program (live). Without a policy file the ceiling is -18 dBFS. Tones that
  identify a speaker stay at or below -20 dBFS.
- **More:** [measurement engine](../ops-mcp-measurement.md#engine), [sweep advisor](../sweep-advisor.md#safety-rules)

### Reflection-free gate

The short time between the direct sound and the first reflection. If you keep only this part of a measurement, you see the speaker without
the room.

- **Why it matters:** a low ceiling and a near floor make the gate short, and a short gate says nothing about the bass.
- **In Garage Audio:** the lowest valid frequency is 1 divided by the gate time. With speaker and microphone 1.2 m high and 1 m apart, the floor
  sets a gate of 4.66 ms, so data below 214 Hz is invalid (advisor).
- **More:** [reflection gate](../sweep-advisor.md#reflection-gate)

### Microphone calibration

A file that lists how far one microphone is off at each frequency, so that software can correct it. It belongs to one serial number and one
orientation.

- **Why it matters:** the 0° file is for pointing at the speaker, the 90° file for pointing at the ceiling. They differ in the treble.
- **In Garage Audio:** `garage-audio mic-check calibration` checks the file, and fails if it states another orientation than you expect.
- **More:** [calibration file](../measurement-qa.md#calibration-file), [UMIK-style workflow](../ops-mcp-measurement.md#umik-style-workflow-usb-calibrated-mic)

### Signal-to-noise ratio

SNR is how far a signal is above the background noise, in dB.

- **Why it matters:** a compressor, a fan or the street hides the quiet parts of a sweep. A correction would then follow the noise.
- **In Garage Audio:** `mic-check sweep` warns below 25 dB and fails below 15 dB. Get more with a longer sweep or a quieter garage, never by
  going above the level ceiling. Twice the length gives 3 dB.
- **More:** [sweep quality](../measurement-qa.md#sweep-quality), [sweep formulas](../sweep-advisor.md#sweep)

### THD

Total harmonic distortion: how much of the sound consists of overtones that were not in the signal, in percent.

- **Why it matters:** a sudden rise points to an overloaded amplifier or driver, or to something that rattles.
- **In Garage Audio:** `mic-check sweep` warns above 2 % and fails above 5 % (advisor). The built-in engine counts only the second and
  third harmonics.
- **More:** [harmonic distortion](../ops-mcp-measurement.md#harmonic-distortion-distortion), [sweep quality](../measurement-qa.md#sweep-quality)

## Listening and hearing

### ISO 226 equal loudness

A standard with curves of equally loud tones. At low levels, the ear loses bass first, and a little treble.

- **Why it matters:** music that is balanced at 80 dB sounds thin at 55 dB, when you listen quietly at night.
- **In Garage Audio:** the loudness planner uses the 2003 edition. It lowers the rest instead of boosting the bass, so its gains are at most
  0 dB (advisor).
- **More:** [why cut instead of boost](../loudness-planner.md#why-cut-instead-of-boost)

### ABX test and p-value

You hear A, B and X, and say whether X is A or B. The binomial **p-value** is the probability of getting at least that many right by guessing.

- **Why it matters:** we easily hear a difference that we expect. A blind test shows whether a new cable or filter is really audible to you.
- **In Garage Audio:** the default limit is 0.05. With 16 trials, that takes 12 right answers (p = 0.038). Match the levels first, by turning
  the louder one down.
- **More:** [number of trials](../listening-test-advisor.md#number-of-trials), [level matching](../listening-test-advisor.md#level-matching)

### NIOSH 3 dB exchange rate

The US institute NIOSH recommends at most 85 dBA for 8 hours a day. Every 3 dB more halves the time: 88 dBA for 4 hours, 91 dBA for 2,
100 dBA for 15 minutes.

- **Why it matters:** tools and music add up to one daily dose. Turning the music up against a saw only adds to it.
- **In Garage Audio:** a dose above 100 % fails. From 80 dBA of noise, the noise floor advisor says to pause the music (advisor). It stops
  nothing, and no live limit protects your hearing.
- **More:** [allowed time and dose](../noise-floor-advisor.md#formulas), [hearing safety](../listening-test-advisor.md#hearing-safety)

## Cabling and power

### OFC and CCA

**OFC** is oxygen-free copper. **CCA** is copper-clad aluminum: aluminum wire with a thin copper skin, cheaper and with more resistance.

- **Why it matters:** what counts is that the cable is copper; "oxygen-free" makes no audible difference. CCA needs a thicker gauge for the
  same loss.
- **In Garage Audio:** CCA always gives a warning in the cabling advisor, which counts it as 1.58 times the resistance of copper, or about
  2 AWG thinner. A cable loss above 0.5 dB, or a cable resistance above 5 % of the speaker impedance,
  warns. A loss above 1 dB needs action.
- **More:** [speaker thresholds](../cabling-advisor.md#speaker-thresholds), [which cable to buy](hardware-buying-guide.md)

### Balanced line

A signal cable that carries the signal on two wires, over XLR or TRS. The input keeps only the difference, so noise that reaches both wires
cancels.

- **Why it matters:** compressors, chargers and lamp ballasts put noise into long cables. Unbalanced RCA is for short runs.
- **In Garage Audio:** the hum risk goes up above 5 m unbalanced and above 30 m balanced (advisor). A line is balanced only if both ends are.
- **More:** [line cables in a workshop](hardware-wiring-and-safety.md#line-cables-in-a-noisy-workshop),
  [interconnect run](../cabling-advisor.md#interconnect-run)

### Ground loop and isolation

A ground loop exists if two devices are connected both by the shield of a signal cable and by the safety earth of their plugs. The current around the loop is
heard as hum. Isolation breaks the loop in the **signal** path, with a transformer, a USB isolator or an optical link.

- **Why it matters:** gear on different outlets around a garage hums easily.
- **In Garage Audio:** **never lift the safety earth, not even for a test.** The power and grounding advisor fails a proposed fix that it recognizes as
  doing that. A text that is not flagged is not thereby safe.
- **More:** [diagnosing hum](../power-grounding-advisor.md#diagnosing-hum),
  [ground loops and the safety ground](hardware-wiring-and-safety.md#ground-loops-and-the-safety-ground)

### GFCI

A ground-fault circuit interrupter, called RCD in Europe. It cuts the power when current leaks to earth, for example through a person. An
ordinary breaker does not.

- **Why it matters:** a garage has concrete floors, moisture and metal tools. Motors and heaters can leak a little and trip it.
- **In Garage Audio:** never bypass or remove one; a fix that is recognized as that fails (advisor). If it trips, find out why. A GFCI does
  not cure hum.
- **More:** [safety rules](../power-grounding-advisor.md#safety-rules), [proposed fixes](../power-grounding-advisor.md#proposed-fixes)

## Mounting

### Pull-out safety factor

A speaker on a wall bracket is a cantilever: its weight at the end of the arm pulls the top screws out of the wall. The safety factor (SF)
is the load that breaks a fastener, divided by the load it really has.

- **Why it matters:** a longer arm pulls harder, also with the same speaker. A falling speaker can kill.
- **In Garage Audio:** pull-out and shear count together. Below 5 fails, and from 5 to below 10 warns if people can be below. Hollow drywall
  fails for any speaker above 3 kg (advisor). **It is no structural approval.**
- **More:** [wall formulas](../mounting-advisor.md#wall), [status rules](../mounting-advisor.md#status-rules)

### Tip-over safety factor

The moment that keeps a stand upright, divided by the moment of a bump that pushes it over.

- **Why it matters:** in a garage, people carry things, cars move and cables lie on the floor. A tripod tips more easily than a plate of the same radius.
- **In Garage Audio:** below 1.5 fails, and from 1.5 to below 2.5 warns, for a sideways push of 45 N by default (advisor).
- **More:** [stand formulas](../mounting-advisor.md#stand)

### Isolation mount

A soft foot under a speaker or sub that keeps vibration out of the floor. It only works well above its own natural frequency.

- **Why it matters:** a mount that is too stiff makes the shaking of floor and door worse. A tall box on soft feet can tip.
- **In Garage Audio:** isolation starts at 1.41 times the natural frequency. A mount that amplifies in the range you play fails (advisor).
- **More:** [vibration formulas](../vibration-advisor.md#formulas), [safety rules](../vibration-advisor.md#safety-rules)

## Related

- [Architecture in four diagrams](architecture-diagrams.md): where these parts sit in the system
- [Safety invariants](safety-invariants.md): every limit, with the code that enforces it
- [DSP workflow, end to end](dsp-workflow-end-to-end.md): many of these terms in one worked example
- [Sound troubleshooting](sound-troubleshooting.md): start from what you hear
