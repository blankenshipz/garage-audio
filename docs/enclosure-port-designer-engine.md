# Enclosure and port designer engine

Plan a sealed or ported garage subwoofer before you cut MDF: how the box will sound, how long the port must be, whether it will puff or ring, how
large the box must be on the outside of the driver and port, and which protection the amplifier chain needs. The code is in
`garage_audio/enclosure_port_designer_engine.py` (standard library only).

It is read-only: it plays nothing, opens no device and applies nothing. **It calculates from the numbers you type in and does not measure.**
Check the finished box with an impedance or near-field measurement.

Related pages: the [enclosure advisor](enclosure-advisor.md) simulates cone and port at a given power, the
[port velocity advisor](port-velocity-advisor.md) judges one existing port in more detail (with other end-correction conventions, so its lengths
differ a little), and the [DSP linter](dsp-linter.md) checks the final configuration.

## Quickstart

Run the commands from the root of the checkout. The outputs are copied from real runs.

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --list-presets
garage_15in_ported_28hz_flared_optimal     15 inch, 150 L tuned to 28 Hz, two flared 10 cm ports
compact_12in_sealed_qtc_071                12 inch, 51.2 L sealed, Qtc 0.71
undersized_12in_sealed_boomy_cut_trimmed   12 inch, 20 L sealed, too small: the peak is cut
small_port_15in_chuffing_warn              15 inch, 150 L tuned to 28 Hz, one flared 8 cm port: chuffs
unsafe_unprotected_ported_sub              REFUSED: a ported box without subsonic protection
unsafe_positive_linkwitz_boost             REFUSED: a Linkwitz transform that boosts
unsafe_subsonic_below_floor                REFUSED: a 15 Hz high-pass for a 28 Hz tuning
```

Start from the preset closest to your driver and replace its values, or give all inputs yourself. `--help` lists every input with its range.

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --fs-hz 25 --qts 0.45 --vas-liters 75 --sd-cm2 490 --xmax-mm 13 --enclosure-type sealed --net-volume-liters 40
custom: sealed, 40 L net
  ENCLOSURE_ALIGNMENT_OPTIMAL
  CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED
  Qtc 0.763, fc 42.4 Hz, F3 39.5 Hz, alpha 1.88
  Peak           0.09 dB at 112.8 Hz
  Gross volume   43.0 L = 40 net + 3 driver + 0.0 port
  Subsonic HPF   18 Hz (at least 18 Hz)
  Limiter        -1 dBFS
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

## Sealed boxes

A sealed box is a spring behind the cone. A smaller box is a stiffer spring, which raises the resonance and Qtc:

- `alpha = Vas / Vb`, `Qtc = Qts * sqrt(1 + alpha)`, `fc = fs * sqrt(1 + alpha)`
- Qtc 0.707 is maximally flat, and F3 is then equal to fc.
- Above that the response peaks. At Qtc 1.0 the peak is 1.25 dB; above 1.5 dB (Qtc of about 1.06) the box booms.

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset compact_12in_sealed_qtc_071
compact_12in_sealed_qtc_071: sealed, 51.2 L net
  ENCLOSURE_ALIGNMENT_OPTIMAL
  CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED
  Qtc 0.706, fc 39.2 Hz, F3 39.3 Hz, alpha 1.46
  Peak           none
  Gross volume   54.2 L = 51.2 net + 3 driver + 0.0 port
  Subsonic HPF   18 Hz (at least 18 Hz)
  Limiter        -1 dBFS
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The same size of driver in a box that is far too small:

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset undersized_12in_sealed_boomy_cut_trimmed
undersized_12in_sealed_boomy_cut_trimmed: sealed, 20 L net
  HIGH_QTC_BOOM_CUT_TRIM_APPLIED
  CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED
  Qtc 1.199, fc 54.5 Hz, F3 40.1 Hz, alpha 3.75
  Peak           2.40 dB at 67.5 Hz
  Gross volume   23.0 L = 20 net + 3 driver + 0.0 port
  Subsonic HPF   18 Hz (at least 18 Hz)
  Boom cut       -2.4 dB at 67.48 Hz, Q 0.85
  Limiter        -1 dBFS
  NOTE: The box is too small: Qtc 1.20 peaks by 2.4 dB. The cut of -2.4 dB tames it; a larger box removes it.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The boom is cut where it peaks. The engine never offers the opposite, a Linkwitz transform that boosts the deep bass: 10 dB of boost takes ten
times the power and about three times the excursion. A larger box is the better cure.

## Ported boxes

### Helmholtz tuning

The air in the port is a mass that bounces on the air in the box. The tuning `Fb` sets the length:

- `L_eff = c^2 * Sp / (4 * pi^2 * Fb^2 * Vb)`, with the area `Sp` of all ports together
- `L_phys = L_eff - 2 * k * r_eq`, because some air outside each end moves too: `k` is 0.85 for flared and 0.732 for unflared ends

Every port gets the length `L_phys`. A larger port or a lower tuning needs a longer port, and a larger box a shorter one. If the length comes out at zero
or below, no such port exists and the design is refused. The end correction is a convention: cut round ports a little long, measure the tuning and trim.

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset garage_15in_ported_28hz_flared_optimal
garage_15in_ported_28hz_flared_optimal: ported, 150 L net
  ENCLOSURE_ALIGNMENT_OPTIMAL
  PORTED_SUBSONIC_HPF_VERIFIED
  CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED
  Tuning         28 Hz with 2 x round, flared, 157.1 cm2 in total
  Port length    31.4 cm each (effective 39.9 cm)
  Port air       12.7 m/s at Xmax (limit 25 m/s)
  Pipe resonance 431 Hz (at least 200 Hz)
  Gross volume   159.4 L = 150 net + 4.5 driver + 4.9 port
  Subsonic HPF   21 Hz (at least 21 Hz)
  Limiter        -1 dBFS
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

### Chuffing: 17 or 25 m/s

Fast air tears off at the port edge and puffs. The engine warns above **17 m/s for an unflared** and **25 m/s for a flared** port, at full Xmax at the
tuning: `v = 2 * pi * Fb * Sd * Xmax / Sp`. This assumes that the port moves as much air as the cone could at Xmax. It is a design estimate, not a
prediction of the level you will hear.

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset small_port_15in_chuffing_warn
small_port_15in_chuffing_warn: ported, 150 L net
  PORT_CHUFFING_WARN
  PORTED_SUBSONIC_HPF_VERIFIED
  CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED
  Tuning         28 Hz with 1 x round, flared, 50.3 cm2 in total
  Port length    6.0 cm each (effective 12.8 cm)
  Port air       39.7 m/s at Xmax (limit 25 m/s)
  Pipe resonance 1346 Hz (at least 200 Hz)
  Gross volume   154.8 L = 150 net + 4.5 driver + 0.3 port
  Subsonic HPF   21 Hz (at least 21 Hz)
  Limiter        -1 dBFS
  NOTE: The port air reaches 39.7 m/s, above 25 m/s. Use at least 80 cm2 in total, which is 10.1 cm diameter for each of 1, and make the port about 11.7 cm long.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

The note gives the smallest quiet port and its new length. Flares help twice: they allow more speed, and so a smaller and shorter port.

### Organ-pipe resonance

A port is also an open pipe that rings at `c / (2 * L_eff)`. Keep this at 2.5 times the crossover or more, so that the subwoofer does not excite it. Large ports
in small, low-tuned boxes get long and fail here:

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset garage_15in_ported_28hz_flared_optimal --port-diameter-cm 16
custom: ported, 150 L net
  PORT_PIPE_RESONANCE_IN_PASSBAND_WARN
  PORTED_SUBSONIC_HPF_VERIFIED
  CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED
  Tuning         28 Hz with 2 x round, flared, 402.1 cm2 in total
  Port length    88.4 cm each (effective 102.0 cm)
  Port air       5.0 m/s at Xmax (limit 25 m/s)
  Pipe resonance 168 Hz (at least 200 Hz)
  Gross volume   190.1 L = 150 net + 4.5 driver + 35.6 port
  Subsonic HPF   21 Hz (at least 21 Hz)
  Limiter        -1 dBFS
  NOTE: The port resonates like an organ pipe at 168 Hz, below 200 Hz. Shorten it with a larger box, or lower the crossover.
  dsp_linter: pass, 0 violations, 0 warnings
Read-only: no sound was played and no setting was applied.
```

Chuffing asks for a large port and pipe resonance for a short one. When both cannot be met, use a larger box, a lower crossover or less excursion.

### Why the subsonic high-pass is mandatory

Near the tuning the port does the work and the cone hardly moves. Below it, air just slips in and out of the port, nothing holds the cone back, and a low
note that you barely hear can push it past Xmax. Every ported design therefore gets a fourth-order high-pass at `max(18 Hz, 0.75 * Fb)` or higher. For 28 Hz
that is 21 Hz. A lower one is refused:

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset unsafe_subsonic_below_floor
error: subsonic_hpf_hz: 15 Hz is below the 21 Hz that this ported box needs at least
```

Sealed boxes hold the cone back themselves, and get an 18 Hz rumble guard.

## Net and gross volume

All formulas use the **net** volume, the air that is left. The driver and the port take up room, so build the inside of the box to the **gross** volume:
`gross = net + driver + port`, with `Sp * L_phys` for the port. Add what the engine does not know: bracing, and the wall of the tube or the slot shelf.
The gross volume is still an inside volume, so add the thickness of the MDF on all sides for the outside dimensions.

## Flags

| Flag | Meaning |
|---|---|
| `ENCLOSURE_ALIGNMENT_OPTIMAL` | None of the three warnings below |
| `PORT_CHUFFING_WARN` | Port air above 25 m/s (flared) or 17 m/s (unflared) |
| `PORT_PIPE_RESONANCE_IN_PASSBAND_WARN` | Pipe resonance below 2.5 times the crossover |
| `HIGH_QTC_BOOM_CUT_TRIM_APPLIED` | A sealed peak above 1.5 dB, which is cut |
| `PORTED_SUBSONIC_HPF_VERIFIED` | The ported box has its high-pass at or above the floor |
| `CUT_ONLY_NO_LINKWITZ_BOOST_VERIFIED` | Nothing in the configuration boosts; on every design |

"Optimal" means free of these warnings. It does not say that the driver suits the box or that the tuning gives a flat response.

## CamillaDSP configuration

`--emit-yaml` prints only the configuration: the high-pass, the cut if there is one, and the limiter last.

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset undersized_12in_sealed_boomy_cut_trimmed --emit-yaml
# Cut-only subwoofer protection: undersized_12in_sealed_boomy_cut_trimmed
# Both outputs carry the same subwoofer chain.
# The crossover low-pass is not included. Replace both device names.
# Never boost, and never remove the high-pass or the limiter.
---
devices:
  samplerate: 48000
  chunksize: 1024
  volume_limit: 0.0
  capture: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:CAPTURE_PLACEHOLDER"}
  playback: {"type": "Alsa", "format": "S32_LE", "channels": 2, "device": "hw:PLAYBACK_PLACEHOLDER"}
filters:
  subsonic_hpf: {"type": "BiquadCombo", "parameters": {"type": "ButterworthHighpass", "freq": 18.0, "order": 4}}
  boom_cut: {"type": "Biquad", "parameters": {"type": "Peaking", "freq": 67.48, "q": 0.85, "gain": -2.4}}
  limiter: {"type": "Limiter", "parameters": {"clip_limit": -1.0, "soft_clip": false}}
pipeline:
  - {"type": "Filter", "channels": [0], "names": ["subsonic_hpf", "boom_cut", "limiter"]}
  - {"type": "Filter", "channels": [1], "names": ["subsonic_hpf", "boom_cut", "limiter"]}
```

Replace both device names and add the crossover low-pass, which is not included. The text is checked with the DSP linter before it is printed, and
nothing is printed unless it passes without violations or warnings.

## Safety bounds

These are refused with exit status 2, and with `"refused": true` under `--json`. No option relaxes them.

- `--allow-unprotected-ported-box` (preset `unsafe_unprotected_ported_sub`) and `--allow-positive-box-eq-boost` (preset `unsafe_positive_linkwitz_boost`)
- A high-pass below `max(18 Hz, 0.75 * Fb)` for a ported box, or below 18 Hz for a sealed one
- A limiter outside -12.0 to -0.1 dBFS
- A port with no possible length, a ported box without a tuning, and port inputs that do not belong to the box
- Any input that is out of range, not finite or not a number, and more than 4 ports

```console
$ python3 -m garage_audio.enclosure_port_designer_engine --preset unsafe_unprotected_ported_sub --json
{
  "schema_version": 1,
  "ok": false,
  "refused": true,
  "name": "unsafe_unprotected_ported_sub",
  "error": {
    "code": "unsafe_request",
    "message": "allow_unprotected_ported_box: refused, a ported cone is unloaded below its tuning"
  },
  "safety_note": "Read-only: no sound was played and no setting was applied."
}
error: allow_unprotected_ported_box: refused, a ported cone is unloaded below its tuning
```
