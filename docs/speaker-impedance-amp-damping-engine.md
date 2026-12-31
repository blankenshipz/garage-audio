# Speaker impedance, amplifier load and long cable runs

An "8 ohm" speaker is 8 ohm only at a few frequencies. Its real impedance swings with frequency, and both the cable and
the amplifier react to that. This tool shows what a cable run costs you, which gauge is enough, and whether the amplifier
can drive the load.

It only calculates. It opens no audio device or network connection and changes nothing. It needs Python and this
repository, no other packages.

## Quick start

Look up the impedance values of your speaker, measure the cable path one way, and run:

```bash
python3 -m garage_audio.speaker_impedance_amp_damping_engine analyze \
  --nominal-ohm 8 --z-min-ohm 6.4 --z-peak-ohm 28 --awg 14 --length-ft 25 --amp-min-rated-ohm 4
```

Or start from an example:

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine presets
two_car_14awg_8ohm_bookshelf       pass     8 ohm bookshelf speaker in a two-car garage, 25 ft of 14 AWG copper
long_rafter_18awg_cca_warning      warn     8 ohm speaker over the rafters, 80 ft of cheap 18 AWG CCA
reactive_4ohm_tower_epdr           warn     4 ohm ported tower with a steep phase, EPDR below the 2 ohm amplifier rating
patio_parallel_pair_safe_2ohm_amp  pass     two 8 ohm patio speakers in parallel on an amplifier rated for 2 ohm
parallel_pair_on_8ohm_amp          refused  unsafe: two 8 ohm speakers in parallel on an amplifier rated for 8 ohm only
unsafe_limiter                     refused  unsafe: a limiter ceiling of 0 dBFS
```

`--preset NAME` loads one of them, and any other option replaces its value. `--json` prints JSON with a
`schema_version`. `--help` after a command lists all options.

| Command | What it does |
| --- | --- |
| `analyze` | judges speaker, amplifier and cable |
| `recommend` | compares every gauge in copper and CCA for your run |
| `presets` | lists the examples |
| `dsp-config` | prints a CamillaDSP configuration with a limiter, cuts only |

Exit status: 0 for `PASS` and `WARN`, 2 for a refused or invalid request.

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine analyze --preset two_car_14awg_8ohm_bookshelf
Verdict: PASS
Load: 1 x 8 ohm = 8 ohm nominal, minimum 6.40 ohm at 220 Hz
EPDR: minimum 6.29 ohm at 104 Hz (7.74 ohm at -11.8 degrees)
Amplifier: rated for 4 ohm, 21.9 V RMS, peak current 4.8 A of 12 A
Cable: 7.6 m of 14 AWG copper, 0.126 ohm round trip, 4.7 uH
Damping factor: 200 rated, 48.1 at the speaker
Loss: 0.14 dB (3.1 % of the power) at nominal, 0.17 dB (3.8 %) at the minimum
Response ripple: 0.17 dB, lowest at 222 Hz, highest at 62 Hz
Recommendation: Use 16 AWG copper or thicker.
```

## Choosing the wire gauge

Current flows out and back, so a 25 ft run has 50 ft of wire in it. Give the one-way length; the tool doubles it. A
smaller AWG number is thicker wire. Every 3 numbers double or halve the resistance.

`recommend` finds the thinnest gauge that keeps both of these:

* a loss of at most 0.5 dB at the impedance minimum, which is the worst case,
* a response ripple of at most 0.25 dB from 20 Hz to 20 kHz.

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine recommend --preset two_car_14awg_8ohm_bookshelf
One-way length 7.6 m. Targets: loss at most 0.5 dB, ripple at most 0.25 dB.
AWG  material  loop ohm  loss dB  ripple dB     DF  ok
 10  copper       0.050     0.07       0.09   88.9  yes
 12  copper       0.079     0.11       0.12   67.0  yes
 14  copper       0.126     0.17       0.17   48.1  yes
 16  copper       0.201     0.27       0.25   33.2  yes
 18  copper       0.319     0.42       0.36   22.3  no
 20  copper       0.507     0.66       0.54   14.6  no
 22  copper       0.807     1.03       0.82    9.4  no
 10  cca          0.079     0.11       0.12   67.1  yes
 12  cca          0.126     0.17       0.17   48.2  yes
 14  cca          0.200     0.27       0.25   33.3  yes
 16  cca          0.319     0.42       0.36   22.3  no
 18  cca          0.507     0.66       0.54   14.6  no
 20  cca          0.806     1.03       0.82    9.5  no
 22  cca          1.281     1.58       1.23    6.1  no
Recommendation: Use 16 AWG copper or thicker.
```

The ripple is usually the stricter of the two. If no gauge is good enough, the tool says so: shorten the run, move the
amplifier closer to the speaker, or use an amplifier with a higher damping factor if its output impedance is the cause.

This is about sound. It is not an electrical code or fire safety check. Use cable that is rated for where you run it.

## Why CCA wire and long rafter runs dull the bass

CCA is copper-clad aluminum. It has 1.59 times the resistance of copper of the same gauge, so it behaves like copper two
gauges thinner: 14 AWG CCA is about as good as 16 AWG copper. Cheap "14 gauge" cable is often CCA; read the label.

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine analyze --preset long_rafter_18awg_cca_warning
Verdict: WARN
Load: 1 x 8 ohm = 8 ohm nominal, minimum 6.20 ohm at 200 Hz
EPDR: minimum 6.17 ohm at 111 Hz (6.61 ohm at -4.0 degrees)
Amplifier: rated for 4 ohm, 28.3 V RMS, peak current 6.5 A
Cable: 24.4 m of 18 AWG cca, 1.622 ohm round trip, 18.0 uH
Damping factor: 200 rated, 4.8 at the speaker
Loss: 1.60 dB (30.9 % of the power) at nominal, 2.02 dB (37.2 %) at the minimum
Response ripple: 1.62 dB, lowest at 201 Hz, highest at 55 Hz
Recommendation: No cca gauge from 10 to 22 AWG meets the targets: use 10 AWG copper or thicker.
Warning: The cable loses 2.02 dB at the impedance minimum, above 0.5 dB.
Warning: The frequency response bends by 1.62 dB, above 0.25 dB.
Warning: The effective damping factor is 4.8, below 20: looser bass.
Warning: CCA has 1.59 times the resistance of copper of the same gauge, and breaks more easily.
```

Two things happen on this run:

* **The level bends with the impedance.** The cable and the speaker form a voltage divider. Where the impedance is low,
  more is lost in the cable. Here everything near 200 Hz drops by about 1.6 dB against the resonance at 55 Hz. The bass
  gets a hump at one note instead of an even level.
* **The damping factor collapses.** The amplifier brakes the cone through the cable. With 1.6 ohm in the way, 200 at the
  amplifier is 4.8 at the speaker, and the cone rings on longer at its resonance. That is the dull, loose bass.

Above a damping factor of about 20 at the speaker, more makes little difference: the resistance of the voice coil itself
then dominates.

## Why an "8 ohm" speaker can trip a 4 ohm amplifier

Where the impedance has a phase angle, voltage and current are out of step. The output transistors then carry high current
while a high voltage is across them, and turn more power into heat than a resistor of the same impedance would cause.
EPDR, the equivalent peak dissipation resistance, puts this into one number:

```text
EPDR = |Z| * |cos(phase)| / (1 + |sin(phase)|)
```

| Phase angle | EPDR of an 8 ohm impedance |
| --- | --- |
| 0 degrees | 8.0 ohm |
| 30 degrees | 4.6 ohm |
| 45 degrees | 3.3 ohm |
| 60 degrees | 2.1 ohm |

This speaker never falls below 4.6 ohm, but to the output stage it looks like 2.7 ohm:

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine analyze --z-min-ohm 4.6 --z-min-freq-hz 130 --z-peak-ohm 20 --max-phase-deg 60
Verdict: WARN
Load: 1 x 8 ohm = 8 ohm nominal, minimum 4.60 ohm at 130 Hz
EPDR: minimum 2.72 ohm at 79 Hz (8.99 ohm at -56.3 degrees)
Amplifier: rated for 4 ohm, 20.0 V RMS, peak current 6.1 A
Cable: 7.6 m of 14 AWG copper, 0.126 ohm round trip, 4.7 uH
Damping factor: 100 rated, 38.8 at the speaker
Loss: 0.14 dB (3.1 % of the power) at nominal, 0.24 dB (5.3 %) at the minimum
Response ripple: 0.31 dB, lowest at 130 Hz, highest at 70 Hz
Recommendation: Use 12 AWG copper or thicker.
Warning: EPDR falls to 2.72 ohm at 79 Hz, below the 4 ohm rating: the amplifier may overheat or trip when played loud.
Warning: The frequency response bends by 0.31 dB, above 0.25 dB.
```

EPDR is about heat, not current. The peak current is the peak voltage divided by the real impedance minimum. An EPDR below
the amplifier rating is a warning, not a refusal: it matters at high levels, above all with hot summer air in the garage.
Give the amplifier room to breathe and keep the level down, or use one that is rated for a lower load.

The formula is an estimate. Compared with the peak dissipation of an ideal class B output stage, it is optimistic at
moderate angles (3.3 ohm instead of 2.8 ohm for 8 ohm at 45 degrees) and strict above about 60 degrees. Class D amplifiers
heat up differently; for them the impedance minimum and the current limit matter more.

## Speakers in parallel

Two identical speakers in parallel halve the impedance, and the current doubles. The tool assumes that they share one
cable run. A pair of 8 ohm speakers is fine on an amplifier that is rated for 2 ohm:

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine analyze --preset patio_parallel_pair_safe_2ohm_amp
Verdict: PASS
Load: 2 x 8 ohm = 4 ohm nominal, minimum 3.20 ohm at 300 Hz
EPDR: minimum 3.20 ohm at 226 Hz (3.21 ohm at -0.2 degrees)
Amplifier: rated for 2 ohm, 20.0 V RMS, peak current 8.8 A of 20 A
Cable: 6.1 m of 12 AWG copper, 0.064 ohm round trip, 3.5 uH
Damping factor: 300 rated, 44.4 at the speaker
Loss: 0.14 dB (3.1 % of the power) at nominal, 0.17 dB (3.9 %) at the minimum
Response ripple: 0.18 dB, lowest at 305 Hz, highest at 80 Hz
Recommendation: Use 14 AWG copper or thicker.
```

On an amplifier that is rated for 8 ohm only, the request is refused:

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine analyze --preset parallel_pair_on_8ohm_amp
error: Refused: the load falls to 3.20 ohm, below the 8 ohm that the amplifier is rated for
```

The impedance *minimum* is compared with the rating, not the nominal value. That is strict on purpose: most 4 ohm speakers
fall to about 3.2 ohm, so they are refused on an amplifier with a 4 ohm rating. If the maker of the amplifier states that
its rating means nominal 4 ohm speakers, enter the lowest impedance it allows.

## DSP configuration

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine dsp-config --preset reactive_4ohm_tower_epdr
# python3 -m garage_audio.speaker_impedance_amp_damping_engine: stereo, cut-only. Placeholder device names: replace them.
# Load and cable verdict: WARN. A configuration cannot fix an unsafe load.
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 2
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  subsonic:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 22.4
      order: 4
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: true
pipeline:
  - type: "Filter"
    channels:
      - 0
    names:
      - "subsonic"
      - "output_limiter"
  - type: "Filter"
    channels:
      - 1
    names:
      - "subsonic"
      - "output_limiter"
```

Replace the placeholder device names before you use it. If the ripple is above 0.25 dB, the configuration also gets a
small cut at the impedance peak that takes back the hump. It cannot bring back the lost damping or power. Add your own cuts
with `--eq FREQ:GAIN:Q` and `--shelf low:FREQ:GAIN:Q` or `--shelf high:FREQ:GAIN:Q`.

Every configuration is checked by the [DSP linter](dsp-linter.md) and is printed only if there is no violation and no
warning.

## Safety bounds

These are refused with exit status 2, never adjusted silently, and by every command:

| Bound | Value |
| --- | --- |
| Impedance minimum of the whole load | at least 2.0 ohm, and at least the rating of the amplifier |
| Limiter ceiling | -12.0 to -0.1 dBFS |
| Equalizer gain | 0 dB or less |
| Shelf Q | 0.7071 or less |
| Subsonic high-pass, with `--port-tuning-hz` | at least 18 Hz and at least 0.7 times the port tuning |

```console
$ python3 -m garage_audio.speaker_impedance_amp_damping_engine dsp-config --preset unsafe_limiter
error: limiter_dbfs: must be a finite number from -12 to -0.1 dBFS
```

## How far to trust it

* The impedance curve is a smooth model through the values you enter, not a measurement: one resonance peak, one minimum
  and a rise toward 20 kHz. A ported speaker really has two peaks, and a crossover adds more. Its phase is largest where
  the curve is steepest.
* Values you leave out are assumed: 0.8 times nominal for the minimum, 4 times nominal for the peak, 40 degrees of phase,
  50 W, a damping factor of 100 and a 4 ohm amplifier rating. Enter your own for a real decision.
* The wire is at 20 C, and connectors are not counted. Hot rafters add about 0.4 % for each degree C.
* The rated damping factor is usually measured at 1 kHz or below. Many amplifiers are worse in the treble.

For connectors, temperature and ampacity, see [speaker wire and damping](speaker-wire-damping-engine.md).
