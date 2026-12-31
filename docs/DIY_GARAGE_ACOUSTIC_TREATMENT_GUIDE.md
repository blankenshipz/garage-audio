# DIY garage acoustic treatment guide: what $60, $220 and $480 buy

A bare two-car garage is a hard box: concrete below, drywall around, and a steel door that joins in on the bass. Garage
Audio can shape what the speakers play. It cannot stop the room from repeating it. This guide compares three DIY packages
and gives you a script that estimates their effect on **your** garage before you spend anything.

**All costs are approximate US street prices for materials only, and all acoustic figures are planning estimates.** Nothing
here was measured in a real garage. Measure yours before and after.

| You want to | Go to |
|---|---|
| Know what panels fix and what EQ fixes | [Treatment or EQ?](#treatment-or-eq) |
| Pick a package | [Three packages](#three-packages) |
| Get numbers for your garage | [Plan your garage](#plan-your-garage) |
| Keep bass away from the neighbors | [Treatment is not soundproofing](#treatment-is-not-soundproofing) |
| Build safely | [Safety and workshop practice](#safety-and-workshop-practice) |

## Treatment or EQ?

| Problem | Treatment | Garage Audio's cut-only DSP |
|---|---|---|
| Flutter echo, the "zing" after a hand clap | Absorb at least one of the two facing surfaces | Cannot fix it: EQ changes the level of a sound, not how often it bounces |
| Long, blurry decay | Shortens it | Cannot shorten broadband decay |
| Door buzzes on bass notes | Tighten and damp the loose part | A cut only plays the trigger note more quietly |
| Bass peak at your seat | Thick traps help a little; moving the speaker or seat helps more | **Good at this:** a narrow cut |
| Bass null at your seat | Move the speaker or seat | Never boosts it: that costs headroom and leaves the null |
| Bright, harsh overall balance | Helps | Helps: a gentle shelf cut |
| Bass at the neighbor's house | Panels do almost nothing | Helps: less bass and a lower level |

They work best together. Panels make the sound decay faster, so what reaches you is mostly the speaker. Then a few cuts can
fix the balance that is left. Do it in this order:

1. Fix the rattles and find good [speaker and seat positions](placement-advisor.md).
2. Measure the [room decay](room-decay.md).
3. Install one package, then measure again at the same position and level.
4. Run a new [guided tuning session](guided-room-tuning.md). Filters made for the old room no longer fit.

## Three packages

| Package | About | What you build | Best for |
|---|---|---|---|
| `starter-rattle-and-slap` | $60 | Door rattle parts, heavy blankets on one side wall, a rubber mat | A first weekend, or renters |
| `workshop-broadband-panels` | $220 | Door rattle parts and four 24 x 48 x 3.5 in mineral-wool panels | A bench or listening spot with stereo speakers |
| `full-garage-traps-and-cloud` | $480 | Four panels, two corner traps and a ceiling cloud | A garage that is also a listening room |

```console
$ python3 examples/acoustic-treatment-kit/treatment_planner.py --list
Approximate US street prices, materials only

starter-rattle-and-slap (about $60)
    $20  Door weatherstripping, hinge bushings or washers, foam tape
    $25  Two heavy flame-retardant moving blankets or shop curtains, 72 x 80 in, with hanging hardware
    $15  Anti-fatigue rubber floor mat, 3 x 5 ft
  NRC 0.40  2 x Heavy blankets, one side wall
  NRC 0.05  1 x Rubber floor mat

workshop-broadband-panels (about $220)
    $75  Mineral wool batts, 3 in, one pack of about 60 sq ft
    $45  Framing lumber and screws for four frames
    $50  Breathable fabric with a fire test report
    $30  French cleats and structural screws
    $20  Door weatherstripping, hinge bushings or washers, foam tape
  NRC 0.80  4 x Broadband panels, side walls

full-garage-traps-and-cloud (about $480)
   $225  Mineral wool batts, 3 in, three packs of about 60 sq ft
    $95  Framing lumber and screws for ten frames
    $90  Breathable fabric with a fire test report
    $70  Cleats, rated ceiling hardware and secondary retention
  NRC 0.80  4 x Broadband panels, side walls
  NRC 0.90  2 x Corner bass traps, front corners
  NRC 0.85  2 x Ceiling cloud
```

NRC is one number for absorption: the mean at 250, 500, 1000 and 2000 Hz, rounded to 0.05. It says nothing about deep bass.
The coefficients are in [`packages.json`](../examples/acoustic-treatment-kit/packages.json).

### 1. Starter: rattle and slap

1. Play music with bass at a moderate level and find what buzzes, by hand, **away from springs, cables and moving parts**.
2. Put bushings or washers at loose hinges, renew the weatherstripping, and put foam tape where panels touch. Change only
   parts that are not under tension, with the door closed and the opener unplugged.
3. Hang the blankets on one side wall, with folds and a small gap behind them. One soft wall is enough to interrupt the
   flutter between the two side walls.
4. Put the mat where you stand. It is for your feet and dropped tools: its acoustic effect is close to nothing.

Blankets absorb treble and midrange but no bass. Too many of them make a garage sound dull *and* boomy.

> **Fire:** ordinary moving blankets can burn quickly. Use only ones sold as flame-retardant with a test report, such as
> NFPA 701, which can cost more than the estimate. If you cannot get that, skip them and start with package 2. Our
> [detailed build plans](DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md#safety-first) are stricter and use no blankets at all.

### 2. Workshop: broadband panels

1. Build four timber frames, 24 x 48 in and 3.5 in deep. Fill them with 3 in mineral wool, such as Rockwool Safe'n'Sound.
   Batts for studs are narrower than the frame, so piece them to width.
2. Cover the front with breathable fabric. Leave the back open.
3. Find the first-reflection points: sit down while a helper slides a mirror along the side wall. Where you see a speaker,
   a panel belongs. Two go on each side wall.
4. Hang them on French cleats screwed into studs. Spacers behind the frame make them work lower.

Do not hang panels on the garage door. The extra weight upsets its balance.

### 3. Full garage: traps and cloud

1. Build the four panels above. This package has no rattle parts, so fix the door first, for about $20.
2. Stand a double-thickness trap across each front corner, at the wall opposite the door. Each is 24 in wide, 8 ft tall,
   made of two frames, and must be fixed to the studs. In a lower garage, make it shorter.
3. Hang the cloud, two 24 x 48 in panels, over the bench or seat with a 4 in gap. Fix it to joists with rated hardware and
   add a second, independent retention. Never use drywall anchors. If your roof has trusses, ask an engineer first.

The traps help from about 100 Hz up. No package here controls 40 Hz: use speaker placement and a cut for that.

Want cut lists, thicker panels and more detail? See the
[acoustic treatment plans](DIY_GARAGE_ACOUSTIC_TREATMENT_PLANS.md). They use denser board and other sizes, so their costs
and results differ from these.

## Plan your garage

Measure in meters (feet x 0.3048) and run the planner. It needs only Python 3 and a checkout, and plays nothing. The width
is the wall with the garage door.

```console
$ python3 examples/acoustic-treatment-kit/treatment_planner.py --length-m 6.5 --width-m 6.5 --height-m 2.7
Garage 6.5 x 6.5 x 2.7 m, 114.1 m3. Planning estimates, not measurements.

starter-rattle-and-slap (about $60)
  Octave band (Hz)      125    250    500   1000   2000   4000
  Sabine before (s)    0.66   1.41   1.94   2.05   1.60   1.31
  Sabine after (s)     0.69   1.40   1.63   1.48   1.18   1.03
  Eyring before (s)    0.59   1.35   1.88   1.99   1.54   1.25
  Eyring after (s)     0.63   1.34   1.57   1.42   1.12   0.97
  Heuristic ROI: 440 ms shorter mid-band RT60, about $0.14 per ms
  Heuristic flutter-echo risk (treble loss per round trip):
    side walls         high (0.6 dB) -> moderate (1.7 dB)
    front wall / door  high (0.6 dB) -> high (0.6 dB)
    floor / ceiling    high (0.4 dB) -> high (0.4 dB)
  Not modeled: Rattle damping: it stops a buzz, it does not absorb sound.

workshop-broadband-panels (about $220)
  Octave band (Hz)      125    250    500   1000   2000   4000
  Sabine before (s)    0.66   1.41   1.94   2.05   1.60   1.31
  Sabine after (s)     0.66   1.28   1.57   1.60   1.30   1.11
  Eyring before (s)    0.59   1.35   1.88   1.99   1.54   1.25
  Eyring after (s)     0.59   1.22   1.51   1.54   1.24   1.05
  Heuristic ROI: 409 ms shorter mid-band RT60, about $0.54 per ms
  Heuristic flutter-echo risk (treble loss per round trip):
    side walls         high (0.6 dB) -> moderate (1.3 dB)
    front wall / door  high (0.6 dB) -> high (0.6 dB)
    floor / ceiling    high (0.4 dB) -> high (0.4 dB)
  Not modeled: Rattle damping: it stops a buzz, it does not absorb sound.

full-garage-traps-and-cloud (about $480)
  Octave band (Hz)      125    250    500   1000   2000   4000
  Sabine before (s)    0.66   1.41   1.94   2.05   1.60   1.31
  Sabine after (s)     0.63   1.06   1.20   1.21   1.03   0.92
  Eyring before (s)    0.59   1.35   1.88   1.99   1.54   1.25
  Eyring after (s)     0.57   1.00   1.14   1.15   0.97   0.86
  Heuristic ROI: 793 ms shorter mid-band RT60, about $0.61 per ms
  Heuristic flutter-echo risk (treble loss per round trip):
    side walls         high (0.6 dB) -> moderate (1.7 dB)
    front wall / door  high (0.6 dB) -> high (0.9 dB)
    floor / ceiling    high (0.4 dB) -> high (0.6 dB)
  Not modeled: Door rattle: this package has no rattle parts. Fix the door first, about $20.
```

How to read it:

- **RT60** is the time a sound takes to fall by 60 dB. Eyring is the better guide once a room absorbs a lot. Both formulas
  assume evenly spread sound, so take the 125 Hz column as a rough hint only.
- **Covered surfaces do not count twice.** A panel adds its absorption and removes that of the wall behind it. That is why
  blankets seem to make 125 Hz slightly *worse*: the model drops the drywall they hide. Read it as "no help in the bass".
- **The ROI is a heuristic**: cost divided by the drop in mid-band RT60 (500 Hz and 1 kHz, Eyring). Blankets win it because
  they cover the most wall per dollar. It does not show that panels also work at 250 Hz and catch the reflections that
  matter for stereo.
- **The flutter-echo risk is a heuristic** too: a mean over whole surfaces. Under 1 dB of treble loss per round trip is
  high, under 3 dB moderate. It stays high between floor and ceiling even with the cloud, because most of both is still
  bare. Right under the cloud, the echo is weaker than the mean says.

Smaller garage, one package:

```console
$ python3 examples/acoustic-treatment-kit/treatment_planner.py --length-m 6 --width-m 3.5 --height-m 2.4 --package workshop-broadband-panels
Garage 6 x 3.5 x 2.4 m, 50.4 m3. Planning estimates, not measurements.

workshop-broadband-panels (about $220)
  Octave band (Hz)      125    250    500   1000   2000   4000
  Sabine before (s)    0.50   1.08   1.52   1.63   1.26   1.03
  Sabine after (s)     0.50   0.92   1.08   1.08   0.90   0.78
  Eyring before (s)    0.45   1.04   1.47   1.58   1.21   0.99
  Eyring after (s)     0.45   0.87   1.03   1.03   0.85   0.73
  Heuristic ROI: 496 ms shorter mid-band RT60, about $0.44 per ms
  Heuristic flutter-echo risk (treble loss per round trip):
    side walls         high (0.6 dB) -> moderate (1.5 dB)
    front wall / door  high (0.6 dB) -> high (0.6 dB)
    floor / ceiling    high (0.4 dB) -> high (0.4 dB)
  Not modeled: Rattle damping: it stops a buzz, it does not absorb sound.
```

### The matching DSP file

Each package has a cut-only CamillaDSP configuration for full-range stereo speakers. The more treatment, the less EQ:

```console
$ python3 examples/acoustic-treatment-kit/treatment_planner.py --package full-garage-traps-and-cloud --emit-dsp
# Cut-only starting point for full-garage-traps-and-cloud: full-range stereo speakers.
# Not a correction for your room: measure after the treatment, then tune.
# Replace both device names. The 4-hour play cap is in Garage Audio, not in this file.
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture:
    type: Alsa
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: S32_LE
  playback:
    type: Alsa
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: S32_LE
filters:
  headroom:
    type: Gain
    parameters:
      gain: -3.0
  speaker_highpass:
    type: BiquadCombo
    parameters:
      type: ButterworthHighpass
      freq: 45
      order: 4
  bass_shelf:
    type: Biquad
    parameters:
      type: Lowshelf
      freq: 80
      q: 0.7
      gain: -2.0
  output_limiter:
    type: Limiter
    parameters:
      clip_limit: -6.0
      soft_clip: true
pipeline:
  - type: Filter
    channels: [0, 1]
    names: [headroom, speaker_highpass, bass_shelf, output_limiter]
```

It is a **starting point, not a correction**: the script does not know your speakers or your room. Output is plain YAML, so
you can redirect it to a file outside the repository. Replace both device names, then measure. On the Docker stack you do
not need this file: Garage Audio builds its own configuration from your settings.

The [DSP linter](dsp-linter.md) checks all three:

```console
$ python3 examples/acoustic-treatment-kit/treatment_planner.py --verify
PASS  starter-rattle-and-slap: 0 violations, 0 warnings
PASS  workshop-broadband-panels: 0 violations, 0 warnings
PASS  full-garage-traps-and-cloud: 0 violations, 0 warnings
Verified: 3 package(s). No sound was played.
```

## Treatment is not soundproofing

| | Acoustic treatment | Soundproofing |
|---|---|---|
| Goal | Less echo **inside** | Less sound **outside** |
| How | Porous absorption | Mass, decoupling and airtight seals |
| Typical work | Panels, traps, cloud | Second drywall layer, isolated framing, sealed gaps, a heavier door |
| Cost | $60 to $480 here | Often thousands, and the garage door stays the weak spot |

Mineral wool on the wall does not stop a kick drum from reaching the neighbors. New weatherstripping closes gaps, which helps
with voices and treble, but hardly with bass. Do not add mass to the door yourself: its springs are matched to its weight.

What does help, and costs nothing:

- **Turn the bass down first.** The built-in `late_night` [scene](listening-scenes.md) cuts it with a low shelf of -4 dB and
  limits the volume.
- **Set a level cap for the evening** with [quiet hours](scene-scheduler.md), and work out a fitting level with the
  [property-line budget](guides/neighbor-noise-and-open-door.md).
- **Do not mistake the limiter for an SPL cap.** It limits the digital signal. How loud that is depends on your amplifier
  and speakers, so check outside with a meter, in dBC as well as dBA.

## Safety and workshop practice

- **Fire.** Use mineral wool with a fire rating and fabric with a test report, and keep both reports. Never use packing or
  bare polyurethane foam. Stay clear of heaters, flues, hot lamps, and welding and grinding sparks. Local rules come first.
- **Door springs can kill.** Never touch springs, cables, drums or bottom brackets. Call a door technician.
- **Carbon monoxide.** A better sealed door means less fresh air. Never run an engine inside, never cover a vent, and keep a
  CO alarm.
- **Fibers.** Wear an N95 or FFP2 mask, glasses, gloves and long sleeves when you cut mineral wool.
- **Wet floors.** Keep wool at least 2 in (50 mm) above the concrete, on plastic feet or on the wall. Do not wrap it in
  plastic, which traps moisture. Replace wool that got soaked.
- **Sawdust.** In a woodshop, use tightly woven but breathable fabric over a thin nonwoven layer. Vacuum it with a soft brush;
  compressed air drives dust in. Dust burns, so clean regularly.
- **Moving parts.** Keep everything at least 6 in (150 mm) from door tracks, springs, the opener and its release cord.

Treatment does not change what your speakers survive. These bounds stay as they are:

| Protection | Limit |
|---|---|
| EQ gain | At most 0.0 dB: cuts only |
| Shelf Q | At most 0.7071, so that a shelf has no bump |
| Limiter | Last on every output, -12.0 to -0.1 dBFS |
| Play time | Playback stops after 4 hours |

They are enforced by the device worker of the Docker stack. If you run the YAML on a CamillaDSP of your own, the file has the
cuts and the limiter, but **nothing stops the music after 4 hours**. See
[where the protection applies](SPEAKER_SAFETY_ARCHITECTURE.md#where-the-protection-applies).

## Share your garage

The estimates get better with real rooms, and you do not have to write code to help:

1. Run `treatment_planner.py` with your dimensions.
2. Measure before and after, and note the microphone position.
3. [Open an issue](https://github.com/blankenshipz/garage-audio/issues) with the room size, the package, what you paid and both
   measurements. Builds that did not help are just as useful.
4. Have better coefficients, local prices or a new package?
   [Send a pull request](https://github.com/blankenshipz/garage-audio/pulls).

Leave out addresses, serial numbers and other private details, also in photos.
