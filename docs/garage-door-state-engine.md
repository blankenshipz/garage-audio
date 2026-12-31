# Garage door state engine

An open garage door changes the room more than any EQ can. This engine calculates what a closed, cracked or open door does to
the reverberation and the bass, and gives a cut-only CamillaDSP profile for each state. The code is in
`garage_audio/garage_door_state_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device, and applies nothing. It calculates only from what you type in. The results
are estimates for planning: measure before you trust a number.

For the level on the driveway, see the [open door advisor](open-door-advisor.md); for speakers outside, the
[outdoor zone advisor](outdoor-zone-advisor.md); for absorbers against boom, the [bass trap advisor](bass-trap-advisor.md);
for other things that rattle, the [vibration advisor](vibration-advisor.md).

## What the door does

**The reverberation drops.** A closed door reflects nearly everything, and an open one returns nothing. In a typical two-car
garage the RT60 falls from about 1.2 s to 0.7 s. The harsh ring of concrete and metal goes with it, and so does the reason
for a treble cut.

**The bass loses its pressure zone.** Below its lowest mode a closed garage acts as one volume of air that the subwoofer
pressurizes, which lifts the bass. An open door vents it. The engine estimates 6 to 9 dB less for an open two-car door.

**The boom goes too.** The closed-door cut at the lowest mode now removes bass that is no longer in excess.

## Why there is never a bass boost

A boost of 6 dB takes four times the power, and at the same frequency twice the cone excursion. Without the closed room the
subwoofer has to do all that work itself, and it can run into its mechanical and thermal limits before it sounds loud. So the
engine goes the other way: it **releases the cuts** that only the closed room needed.

| State | Boom cut at the lowest mode | Glare shelf, 4 kHz | Rattle trim, 70 Hz |
|---|---|---|---|
| `closed` | -5 dB | -3 dB | -2 dB, only for a door at risk |
| `cracked` | -5 dB, less the open share | -3 dB, less the open share | none |
| `open` | none | none | none |

A door that is up by half its height has an open share of one half, so its boom cut is -2.5 dB. The subsonic high-pass and the
limiter stay in every state. The flag `NO_POSITIVE_OPEN_DOOR_BASS_BOOST_VERIFIED` says that the open profile passed the check
for boosts. If the bass is too thin outside, move the subwoofer closer to the listeners or add a second one.

## Cracked doors

A gap under the door turns the garage into a bottle: the slot is the neck, and the air in the room is the spring. Near its
resonance one bass note can drone. The flag `CRACKED_DOOR_HELMHOLTZ_SLOT_ACTIVE` appears if it is between 15 and 120 Hz.

In most two-car garages it is **not**: at 105 m3 with a gap of 0.6 m it lies near 10 Hz, below what a subwoofer plays. Small,
low garages with a high gap reach the band, as in the preset below. A wide gap also leaks strongly, which makes the resonance
broad and weak. Trust your ears: if a note drones, close the door or open it fully.

## Rattling steel doors

A closed door of uninsulated steel at 82 dB or more gets the flag `UNINSULATED_STEEL_RATTLE_RISK`. Fix the door first:

- Tighten the bolts of hinges, tracks and roller brackets, and replace worn rollers.
- Fit weatherstrip, so that the closed door is pressed against a soft seal.
- Stick damping pads on the middle of each panel. They add weight, so have the balance of the springs checked. Do not adjust
  the springs yourself: they are under high tension.

The trim of -2 dB at 70 Hz only takes the edge off. Panels differ: play a slow, quiet sweep to find where yours rattles.

## Examples

List the presets:

<!-- exit 0 -->
```sh
python3 -m garage_audio.garage_door_state_engine --list-presets
```

```text
two_car_closed_uninsulated_steel_rattle  Two-car garage, thin steel door closed, loud enough to rattle it
two_car_fully_open_driveway_bbq          Two-car garage, door fully open, ported subwoofer: cuts released, no boost
two_car_cracked_ventilation_helmholtz    Compact low two-car garage, door 1.2 m up: the slot resonates in the subwoofer band
one_car_closed_insulated_workshop        One-car workshop, insulated door closed: no rattle risk
unsafe_boost_bass_when_open              REFUSED: asks for a bass boost with the door open
unsafe_crack_exceeds_door_height         REFUSED: the gap is higher than the door
```

A closed steel door that is played loudly:

<!-- exit 0 -->
```sh
python3 -m garage_audio.garage_door_state_engine --preset two_car_closed_uninsulated_steel_rattle
```

```text
two_car_closed_uninsulated_steel_rattle: door closed
  Room              105.3 m3, 145.5 m2 of surface
  Open area         0.00 m2 (0.0 %)
  RT60              1.21 s (closed 1.21 s)
  Schroeder         214 Hz (closed 214 Hz)
  Lowest mode       26.4 Hz
  Cabin gain        0.0 dB against the closed door
  Profile closed (selected):
    Peaking      26.38 Hz  Q 3      -5.00 dB
    Peaking         70 Hz  Q 2      -2.00 dB
    Highshelf     4000 Hz  Q 0.7071 -3.00 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  Profile open:
    no cuts: 0.0 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  FLAG: UNINSULATED_STEEL_RATTLE_RISK
  - Tighten the hinge, track and roller-bracket bolts of the door.
  - Replace worn rollers, and fit weatherstrip so that the closed door is pressed against a soft seal.
  - Stick acoustic damping pads (butyl or constrained-layer) on the middle of each steel panel. Added weight changes the balance of the door: have the springs checked.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The same kind of garage with the door open and a ported subwoofer:

<!-- exit 0 -->
```sh
python3 -m garage_audio.garage_door_state_engine --preset two_car_fully_open_driveway_bbq
```

```text
two_car_fully_open_driveway_bbq: door open
  Room              105.3 m3, 145.5 m2 of surface
  Open area         10.29 m2 (7.1 %)
  RT60              0.71 s (closed 1.18 s)
  Schroeder         164 Hz (closed 212 Hz)
  Lowest mode       26.4 Hz
  Cabin gain        -7.8 dB against the closed door
  Profile closed:
    Peaking      26.38 Hz  Q 3      -5.00 dB
    Highshelf     4000 Hz  Q 0.7071 -3.00 dB
    Highpass        24 Hz  subwoofer; limiter -1 dBFS
  Profile open (selected):
    no cuts: 0.0 dB
    Highpass        24 Hz  subwoofer; limiter -1 dBFS
  FLAG: NO_POSITIVE_OPEN_DOOR_BASS_BOOST_VERIFIED
  - Expect about 7.8 dB less bass below 26.4 Hz. Do not boost it back: move the subwoofer closer to the listeners or add another one.
  - Switch back to the closed profile when the door is shut.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The configuration for it. The boom cut and the shelf are gone, and the protection is still there:

<!-- exit 0 -->
```sh
python3 -m garage_audio.garage_door_state_engine --preset two_car_fully_open_driveway_bbq --emit-yaml
```

```text
# Cut-only profile for a garage door that is open
# Outputs: 0 left, 1 right, 2 subwoofer (mono)
# Replace both device names, and set the format and channel counts of your interface.
# Never boost the bass for an open door, and never remove the high-pass or the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 3, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  mains_highpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyHighpass", "freq": 80.0, "order": 4}}
  sub_lowpass: {"type": "BiquadCombo", "parameters": {"type": "LinkwitzRileyLowpass", "freq": 80.0, "order": 4}}
  sub_subsonic: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 24.0, "order": 4}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
mixers:
  stereo_to_2_1: {"channels": {"in": 2, "out": 3}, "mapping": [{"dest": 0, "sources": [{"channel": 0, "gain": 0.0, "inverted": false}]}, {"dest": 1, "sources": [{"channel": 1, "gain": 0.0, "inverted": false}]}, {"dest": 2, "sources": [{"channel": 0, "gain": -6.03, "inverted": false}, {"channel": 1, "gain": -6.03, "inverted": false}]}]}
pipeline:
  - {"type": "Mixer", "name": "stereo_to_2_1"}
  - {"type": "Filter", "channels": [0], "names": ["mains_highpass", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["mains_highpass", "limiter"]}
  - {"type": "Filter", "channels": [2], "names": ["sub_subsonic", "sub_lowpass", "limiter"]}
```

A compact garage with the door 1.2 m up:

<!-- exit 0 -->
```sh
python3 -m garage_audio.garage_door_state_engine --preset two_car_cracked_ventilation_helmholtz
```

```text
two_car_cracked_ventilation_helmholtz: door cracked
  Room              61.8 m3, 102.8 m2 of surface
  Open area         5.88 m2 (5.7 %)
  RT60              0.64 s (closed 0.99 s)
  Schroeder         204 Hz (closed 253 Hz)
  Lowest mode       31.8 Hz
  Cabin gain        -6.3 dB against the closed door
  Slot resonance    15.4 Hz
  Profile closed:
    Peaking      31.76 Hz  Q 3      -5.00 dB
    Highshelf     4000 Hz  Q 0.7071 -3.00 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  Profile cracked (selected):
    Peaking      31.76 Hz  Q 3      -2.00 dB
    Highshelf     4000 Hz  Q 0.7071 -1.20 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  Profile open:
    no cuts: 0.0 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  FLAG: CRACKED_DOOR_HELMHOLTZ_SLOT_ACTIVE
  - The slot resonates near 15.4 Hz. Close the door or open it fully if one bass note drones; a wider gap raises the resonance and a narrower one lowers it.
  - Expect about 6.3 dB less bass below 31.8 Hz. Do not boost it back: move the subwoofer closer to the listeners or add another one.
  - Switch back to the closed profile when the door is shut.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

A boost is refused:

<!-- exit 2 -->
```sh
python3 -m garage_audio.garage_door_state_engine --preset unsafe_boost_bass_when_open
```

```text
error: boost_bass_when_open: refused. A bass boost for an open door overdrives the subwoofer; the engine only releases cuts.
```

Your own garage, given as flags:

<!-- exit 0 -->
```sh
python3 -m garage_audio.garage_door_state_engine --length-m 7 --width-m 6 --height-m 2.6 --door-width-m 2.6 --door-height-m 2.1 --door-count 2 --door-state open --door-construction wood_carriage
```

```text
custom: door open
  Room              109.2 m3, 151.6 m2 of surface
  Open area         10.92 m2 (7.2 %)
  RT60              0.70 s (closed 1.16 s)
  Schroeder         161 Hz (closed 206 Hz)
  Lowest mode       24.5 Hz
  Cabin gain        -7.9 dB against the closed door
  Profile closed:
    Peaking       24.5 Hz  Q 3      -5.00 dB
    Highshelf     4000 Hz  Q 0.7071 -3.00 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  Profile open (selected):
    no cuts: 0.0 dB
    Highpass        18 Hz  subwoofer; limiter -1 dBFS
  FLAG: NO_POSITIVE_OPEN_DOOR_BASS_BOOST_VERIFIED
  - Expect about 7.9 dB less bass below 24.5 Hz. Do not boost it back: move the subwoofer closer to the listeners or add another one.
  - Switch back to the closed profile when the door is shut.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Flags also change a preset, such as `--preset one_car_closed_insulated_workshop --door-state open`. `--json` prints everything
as JSON, and `--help` lists all flags. From Python, `analyze(inputs)` takes a dict with the same names and `_` for `-`.

The configuration has three outputs: left, right and a mono subwoofer, crossed over at 80 Hz. Replace the device names, and
check the format, channel counts and crossover for your system before you use it. The engine never switches profiles by itself.

## Formulas

```text
V = L * W * H                     S = 2 * (L*W + L*H + W*H)
S_open = 0, or doors * door width * (gap height, or door height when open)

A_closed = alpha_avg * S + (alpha_door - alpha_avg) * S_door
A_eff    = A_closed - alpha_door * S_open + 1.0 * S_open
RT60     = 0.161 * V / A_eff      f_schroeder = 2000 * sqrt(RT60 / V)

f_mode_1   = c / (2 * longest dimension)
cabin gain = -min(10, 110 * S_open / S)       dB, below f_mode_1

f_slot = c / (2 * pi) * sqrt(S_slot / (V * L_eff))
L_eff  = 0.04 m + 0.85 * sqrt(S_slot / pi)
```

`alpha_avg` is 0.10 unless you give `--alpha-avg`. `alpha_door` is 0.05 for `uninsulated_steel`, 0.06 for `aluminum_glass`,
0.08 for `insulated_steel` and 0.10 for `wood_carriage`. The cabin gain is a rule of thumb, scaled to match typical two-car
doors. Sabine is rough for a room with one very absorbent side, and `L_eff` treats the slot as a round opening of equal area.

## Safety bounds

Each of these is refused with exit status 2 and a message, and no configuration is printed:

| Input | Accepted |
|---|---|
| `boost_bass_when_open` | only false |
| Gains `modal_cut_db`, `glare_cut_db`, `rattle_cut_db` | -12 to 0 dB |
| `shelf_q` | 0.1 to 0.7071 |
| `limiter_db` | -12.0 to -0.1 dBFS, default -1.0 |
| `sub_hpf_hz`, sealed | 18 to 60 Hz, default 18 |
| `sub_hpf_hz`, ported | max(18, 0.75 * Fb) to 60 Hz, default the lowest |
| `fb_hz` | 10 to 80 Hz, needed for a ported box and refused for a sealed one |
| `crack_height_m` | needed when cracked: above 0 and below the door height |
| Doors | together no wider than the longest wall, and no higher than the room |
| Every number | finite and in its range |

An unknown preset, door state, construction or enclosure type is refused too. Every configuration is also checked with the
[DSP linter](dsp-linter.md), and is printed only without violations and warnings.
