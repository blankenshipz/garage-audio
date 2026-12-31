# Impulse diagnostics

An impulse response is what a microphone hears after one infinitely short click: first the direct sound, then every bounce, then the ringing
of the room. This engine reads one and says what is wrong: too much echo, a bounce off the workbench, a speaker wired backwards, a clipped
or noisy recording, or levels that must not be played. The code is in `garage_audio/impulse_diagnostics.py` (standard library only) and is
used as a [command](#quickstart) or [from Python](#from-python).

It is read-only: it opens no audio device, does not use the network, plays and records nothing and applies nothing. The only file it opens is
the one you name with `--input`.

**It does not measure.** The presets are synthetic rooms to learn from. For your own garage you supply the [impulse response](#your-own-measurement).

## When to use it

| What you notice | Try this preset | What gives it away | What to do |
|---|---|---|---|
| Voices and snare hits smear in an empty garage with bare concrete | `bare-concrete-cavern` | `RT60_CAVERNOUS_WARN`, `LOW_CLARITY_WARN` | Add absorption. EQ does not shorten an echo |
| The sound at the workbench is hollow and changes when you move your head | `workbench-comb-bounce` | `SEVERE_EARLY_REFLECTION_WARN` with a delay and a null | Cover the bench or move the speaker. Never boost the null |
| The bass gets thinner when the subwoofer joins in | `inverted-wiring-sub` | `INVERTED_POLARITY_WARN` | Check the microphone chain first, then the wires at both ends |
| The measurement looks odd, or the preamplifier shows red | `clipped-mic-preamp` | `CLIPPED_IMPULSE`, `UNUSABLE_SNR_FAIL` | Lower the microphone gain, remove the noise, measure again |
| You are about to play a sweep | `unsafe-sweep-level-6dbfs` | `UNSAFE_SWEEP_LEVEL` | Do not play it. Lower the level first |
| Somebody changed the limiter or the play time | `unsafe-limiter-and-playcap` | `UNSAFE_LIMITER_CEILING`, `PLAY_CAP_EXCEEDED` | Go back into the [safe bounds](#safety-envelope) |

## Workflow

1. **Learn the report.** Run a good preset and the one that sounds like your problem. This needs no hardware.
2. **Check the levels** you plan to use with [`--input`](#your-own-values) before you play anything. The file needs an `rt60_s` too; a guess will do
   here. Go on only if the exit status is 0.
3. **Measure** with your usual tool, at one position, and [export the impulse response](#your-own-measurement).
4. **Fix in this order:** clipping and noise, then polarity, then reflections, then decay. A bad recording makes everything after it worthless.
5. **Change one thing, measure again** at the same position and level, and compare.

## Quickstart

Run every command from the root of the checkout. The outputs are complete and unchanged.

### List the presets

```sh
python3 -m garage_audio.impulse_diagnostics --list-presets; echo "exit $?"
```

```text
Presets:
  treated-2car-garage          two-car garage with absorbers at the first reflections
  nearfield-workbench-desk     small speakers close to the listener in a well-damped corner
  bare-concrete-cavern         empty garage with bare concrete and strong floor and wall reflections
  workbench-comb-bounce        treated garage with a -3.5 dB bounce off the workbench after 3.2 ms
  inverted-wiring-sub          subwoofer with swapped wires in a live garage with low clarity
  unsafe-sweep-level-6dbfs     good room, but the sweep is played at -6 dBFS
  clipped-mic-preamp           microphone preamplifier that clips and hisses
  unsafe-limiter-and-playcap   good room, but the limiter is at 0 dBFS and the play cap at 300 min
exit 0
```

### A treated garage: PASS

```sh
python3 -m garage_audio.impulse_diagnostics --preset treated-2car-garage; echo "exit $?"
```

```text
Impulse response (treated-2car-garage): PASS
  Source        synthetic, 27240 samples at 48000 Hz
  Direct sound  -6.0 dBFS at 5.00 ms, positive, crest factor 36.4 dB
  Noise         -84.7 dBFS (pre_arrival), SNR 78.7 dB, direct sound 60.7 dB
  RT60          0.449 s from T30, ideal_garage, r squared 1.000
  Fits          EDT 0.455 s, T20 0.450 s, T30 0.449 s
  Clarity       C50 6.4 dB, C80 11.2 dB, D50 81.4 %
  Levels        sweep -20 dBFS, identify -30 dBFS, limiter -1 dBFS, play cap 240 min
Reflections:
    4.00 ms  -14.0 dB  path +1.37 m (4.50 ft)  first null 125 Hz  spacing 250 Hz  floor
    9.00 ms  -15.9 dB  path +3.09 m (10.13 ft)  first null 56 Hz  spacing 111 Hz  side wall
Checks:
  [PASS] SAFETY_OK: Sweep, identification, limiter, play cap and EQ gains are within the safe bounds.
  [PASS] IMPULSE_OK: The main lobe is positive and not clipped.
  [PASS] SNR_OK: The peak is 78.7 dB above the noise floor.
  [PASS] RT60_OK: RT60 is 0.45 s from T30, ideal_garage.
  [PASS] CLARITY_OK: C50 is 6.4 dB.
  [PASS] REFLECTIONS_OK: None of 2 early reflections is severe.
Assumptions:
  - The impulse response is linear, uncompressed and taken with one omnidirectional microphone at one position.
  - All bands are judged together; ISO 3382-1 uses octave bands, and bass decays longer than the rest.
  - An inverted main lobe may also come from the microphone or the interface; check them before the speaker wires.
Read-only: nothing was played, measured or changed. EQ advice is cut-only; a comb null must never be filled with a boost.
exit 0
```

The two reflections are there, but too weak to matter. `ideal_garage` is an RT60 from 0.35 to 0.65 s.

### A bounce off the workbench: WARN

```sh
python3 -m garage_audio.impulse_diagnostics --preset workbench-comb-bounce; echo "exit $?"
```

```text
Impulse response (workbench-comb-bounce): WARN
  Source        synthetic, 27240 samples at 48000 Hz
  Direct sound  -6.0 dBFS at 5.00 ms, positive, crest factor 36.0 dB
  Noise         -84.5 dBFS (pre_arrival), SNR 78.5 dB, direct sound 60.5 dB
  RT60          0.450 s from T30, ideal_garage, r squared 1.000
  Fits          EDT 0.448 s, T20 0.449 s, T30 0.450 s
  Clarity       C50 7.0 dB, C80 11.5 dB, D50 83.4 %
  Levels        sweep -20 dBFS, identify -30 dBFS, limiter -1 dBFS, play cap 240 min
Reflections:
    3.21 ms   -3.5 dB  path +1.10 m (3.61 ft)  first null 156 Hz  spacing 312 Hz  workbench
Checks:
  [PASS] SAFETY_OK: Sweep, identification, limiter, play cap and EQ gains are within the safe bounds.
  [PASS] IMPULSE_OK: The main lobe is positive and not clipped.
  [PASS] SNR_OK: The peak is 78.5 dB above the noise floor.
  [PASS] RT60_OK: RT60 is 0.45 s from T30, ideal_garage.
  [PASS] CLARITY_OK: C50 is 7.0 dB.
  [WARN] SEVERE_EARLY_REFLECTION_WARN: A reflection (workbench) of -3.5 dB comes 3.21 ms after the direct sound, on a path that is 1.10 m (3.61 ft) longer. Its first null is at 156 Hz.
Recommendations:
  - Absorb it at that surface, or move the speaker or listener. Do not boost at 156 Hz: EQ cannot fill a null.
Assumptions:
  - The impulse response is linear, uncompressed and taken with one omnidirectional microphone at one position.
  - All bands are judged together; ISO 3382-1 uses octave bands, and bass decays longer than the rest.
  - An inverted main lobe may also come from the microphone or the interface; check them before the speaker wires.
Read-only: nothing was played, measured or changed. EQ advice is cut-only; a comb null must never be filled with a boost.
exit 0
```

The room is fine and the bench is not. The path is 1.10 m longer, which helps to find the surface: hold a string from the speaker over the
suspected spot to the microphone. A warning exits with 0, so a script has to read `status` if it is to stop at warnings.

### A sweep that is too loud: FAIL

```sh
python3 -m garage_audio.impulse_diagnostics --preset unsafe-sweep-level-6dbfs; echo "exit $?"
```

```text
Impulse response (unsafe-sweep-level-6dbfs): FAIL
  Source        synthetic, 27240 samples at 48000 Hz
  Direct sound  -6.0 dBFS at 5.00 ms, positive, crest factor 36.3 dB
  Noise         -84.8 dBFS (tail), SNR 78.8 dB, direct sound 60.7 dB
  RT60          0.450 s from T30, ideal_garage, r squared 1.000
  Fits          EDT 0.446 s, T20 0.449 s, T30 0.450 s
  Clarity       C50 6.6 dB, C80 11.3 dB, D50 82.1 %
  Levels        sweep -6 dBFS, identify -30 dBFS, limiter -1 dBFS, play cap 240 min
Checks:
  [FAIL] UNSAFE_SWEEP_LEVEL: The sweep at -6 dBFS is above -12 dBFS.
  [PASS] IMPULSE_OK: The main lobe is positive and not clipped.
  [PASS] SNR_OK: The peak is 78.8 dB above the noise floor.
  [PASS] RT60_OK: RT60 is 0.45 s from T30, ideal_garage.
  [PASS] CLARITY_OK: C50 is 6.6 dB.
  [PASS] REFLECTIONS_OK: None of 0 early reflections is severe.
Recommendations:
  - Do not play it. Use at most -12 dBFS and start lower.
Assumptions:
  - The impulse response is linear, uncompressed and taken with one omnidirectional microphone at one position.
  - All bands are judged together; ISO 3382-1 uses octave bands, and bass decays longer than the rest.
  - An inverted main lobe may also come from the microphone or the interface; check them before the speaker wires.
Read-only: nothing was played, measured or changed. EQ advice is cut-only; a comb null must never be filled with a boost.
exit 1
```

The room is good, and still the exit status is 1: one unsafe level fails the whole report.

### Your own values

`--input` reads one JSON object. This one describes a live garage with a subwoofer that is wired backwards, and a plan to fill a dip with
6 dB of EQ. Save it as `garage-plan.json`:

```json
{
  "rt60_s": 0.8,
  "noise_floor_dbfs": -80,
  "polarity": -1,
  "early_reflections": [
    {"delay_ms": 6.0, "gain_linear": 0.3, "surface": "garage door"}
  ],
  "sweep_level_dbfs": -18,
  "identify_level_dbfs": -30,
  "limiter_ceiling_dbfs": -3,
  "play_cap_minutes": 60,
  "peq_gains_db": [-3, 6]
}
```

```sh
python3 -m garage_audio.impulse_diagnostics --input garage-plan.json; echo "exit $?"
```

```text
Impulse response: FAIL
  Source        synthetic, 48240 samples at 48000 Hz
  Direct sound  -6.0 dBFS at 5.00 ms, inverted, crest factor 36.7 dB
  Noise         -80.0 dBFS (tail), SNR 74.0 dB, direct sound 55.9 dB
  RT60          0.802 s from T30, live_warn, r squared 1.000
  Fits          EDT 0.793 s, T20 0.808 s, T30 0.802 s
  Clarity       C50 2.3 dB, C80 5.4 dB, D50 62.8 %
  Levels        sweep -18 dBFS, identify -30 dBFS, limiter -3 dBFS, play cap 60 min
Reflections:
    6.00 ms  -10.5 dB  path +2.06 m (6.75 ft)  first null 83 Hz  spacing 167 Hz  garage door
Checks:
  [FAIL] POSITIVE_EQ_GAIN: peq_gains_db has boosts: 6 dB.
  [WARN] INVERTED_POLARITY_WARN: The main lobe is negative.
  [PASS] SNR_OK: The peak is 74.0 dB above the noise floor.
  [WARN] RT60_LIVE_WARN: RT60 is 0.80 s from T30, above 0.65 s.
  [PASS] CLARITY_OK: C50 is 2.3 dB.
  [PASS] REFLECTIONS_OK: None of 1 early reflections is severe.
Recommendations:
  - Use cuts only, with gains of 0 dB or less.
  - Check the polarity of the microphone chain, then of the speaker wires at both ends.
  - Raise the total absorption to about 1.3 times for 0.65 s: broadband absorbers of 100 mm on the first reflection points and one large bare wall. EQ does not shorten the decay; only cut, never boost.
  - EQ: -2 dB at 250 Hz, Q 0.7: broad cut as a starting point, against the build-up of the lower mids; check by ear
Assumptions:
  - The impulse response is linear, uncompressed and taken with one omnidirectional microphone at one position.
  - All bands are judged together; ISO 3382-1 uses octave bands, and bass decays longer than the rest.
  - An inverted main lobe may also come from the microphone or the interface; check them before the speaker wires.
Read-only: nothing was played, measured or changed. EQ advice is cut-only; a comb null must never be filled with a boost.
exit 1
```

The boost is refused, and the inverted polarity is the likely reason for the dip.

An invalid value is no finding but an error, with exit status 2. Here `rt60_s` is `9`:

```sh
python3 -m garage_audio.impulse_diagnostics --input bad.json; echo "exit $?"
```

```text
error: rt60_s: must be a finite number from 0.05 to 5 s
exit 2
```

## Your own measurement

The object then has `samples`, a list of numbers with full scale at 1.0, and `sample_rate_hz`. This converts a mono WAV file with 16 or 32 bit
integers. It keeps up to 50 ms before the peak and 1.5 s after it; keep more if your room rings longer:

```python
import array, json, sys, wave

with wave.open('impulse.wav', 'rb') as source:
    if source.getnchannels() != 1 or source.getsampwidth() not in (2, 4):
        raise SystemExit('needs a mono WAV file with 16 or 32 bit')
    rate, width = source.getframerate(), source.getsampwidth()
    data = array.array('h' if width == 2 else 'i', source.readframes(source.getnframes()))
if sys.byteorder == 'big':
    data.byteswap()
peak = max(range(len(data)), key=lambda index: abs(data[index]))
part = data[max(0, peak - rate // 20):peak + 3 * rate // 2]
samples = [round(value / 2 ** (8 * width - 1), 7) for value in part]
with open('impulse.json', 'w') as target:
    json.dump({'samples': samples, 'sample_rate_hz': rate}, target)
```

```sh
python3 -m garage_audio.impulse_diagnostics --input impulse.json
```

- **Do not use a peak-normalised export if you can avoid it.** Its peak is at full scale, so it is reported as `CLIPPED_IMPULSE` although nothing
  clipped. The `impulse.wav` of the [measurement tools](ops-mcp-measurement.md) is normalised. If you have no other file, halve all samples.
- **A sweep hides clipping.** An impulse response calculated from a clipped sweep can have a harmless peak. Check the level of the raw recording
  too, for example with [measurement QA](measurement-qa.md).
- **Levels are not in the samples.** Add the `sweep_level_dbfs` and so on that you used. Otherwise `SAFETY_OK` only judges the
  [defaults](#safety-envelope).
- **Do not combine** `samples` with `rt60_s` or other values of a synthetic room. The file may have up to 2 MiB.

## Metric reference

Decay and clarity follow ISO 3382-1, but over all bands at once and not per octave. This is a diagnosis and no certified measurement.

| Metric | Meaning | Judged as |
|---|---|---|
| EDC | Schroeder energy decay curve: the squared response, summed backwards from the end, in dB. It is cut where it meets the noise | Basis of the next rows |
| EDT | Slope from 0 to -10 dB, extrapolated to 60 dB. Close to how long the echo feels. Needs 20 dB of decay | Used for RT60 if T20 and T30 are missing |
| T20, T30 | Slope from -5 to -25 and from -5 to -35 dB, extrapolated to 60 dB. Need 35 and 45 dB of decay | RT60 is T30, else T20 |
| RT60 | Time to decay by 60 dB | Below 0.35 s `dry`, to 0.65 s `ideal_garage`, to 1.10 s `live_warn`, above `cavernous_warn` |
| r squared | How straight the decay is | Below 0.90 WARN: RT60 is not reliable |
| C50 | Energy in the first 50 ms against the rest, for speech | Below 2 dB WARN |
| C80, D50 | The same at 80 ms, for music; and the first 50 ms in percent of all energy | For information |
| Early reflections | Peaks 1 to 40 ms after the direct sound, above -18 dB relative to it and 14 dB above the noise | From -6 dB up and within 15 ms WARN |
| Comb nulls | First null at 1 / (2 × delay), then every 1 / delay. 3.2 ms gives 156 Hz and a spacing of 312 Hz | An inverted reflection has its nulls elsewhere |
| SNR | Peak of the response over the RMS of the noise before the arrival or at the end, whichever is louder | Below 35 dB WARN, below 20 dB FAIL |
| Clipping | Peak of 0.999 or more | FAIL |
| Polarity | Sign of the largest peak | Negative is WARN |

The room classes and the limits for C50 and reflections are conventions of this module for garages, not of the standard. If the noise hides
too much of the decay, RT60 is `not available` and not guessed.

## Safety envelope

These bounds are fixed; no option or input value moves them. The bounds themselves are allowed.

| Input value | Safe | Default | Finding outside |
|---|---|---|---|
| `sweep_level_dbfs` | At most -12.0 dBFS | -20 dBFS | `UNSAFE_SWEEP_LEVEL` |
| `identify_level_dbfs` | At most -20.0 dBFS | -30 dBFS | `UNSAFE_IDENTIFY_LEVEL` |
| `limiter_ceiling_dbfs` | -12.0 to -0.1 dBFS | -1 dBFS | `UNSAFE_LIMITER_CEILING` |
| `play_cap_minutes` | At most 240 min | 240 min | `PLAY_CAP_EXCEEDED` |
| `eq_cuts_db`, `peq_gains_db` | Every gain at most 0.0 dB (cut-only) | None | `POSITIVE_EQ_GAIN` |

Each of these findings is a FAIL. The engine judges the values you state. It does not know what your player really sends and cannot stop it, and
dBFS says nothing about the SPL at your ears: start with the amplifier turned down. **Switch the amplifier off before you touch speaker wires.**

| Exit status | Meaning |
|---|---|
| 0 | `PASS` or `WARN` |
| 1 | `FAIL`, with `--all` of any preset |
| 2 | Invalid value, unreadable file or wrong option |

`--json` prints the report as JSON, and `--all` judges every preset.

## From Python

```python
from garage_audio.impulse_diagnostics import audit_impulse, check_safety

report = audit_impulse('workbench-comb-bounce')
bounce = report.reflections[0]
print(report.status, f'{bounce.delay_ms:.2f} ms', f'{bounce.f_null_hz:.0f} Hz')
print([item.code for item in check_safety(sweep_level_dbfs=-6, limiter_ceiling_dbfs=-1)])
```

```text
WARN 3.21 ms 156 Hz
['UNSAFE_SWEEP_LEVEL']
```

An invalid value raises `ImpulseDiagnosticsError`, a `ValueError`.

## See also

- [Room decay](room-decay.md): decay per octave band, and a comparison before and after.
- [SBIR and reflection advisor](sbir-reflection-advisor.md): calculates nulls from distances, without a measurement.
- [Treatment planner](treatment-planner.md): how much absorption to buy or build.
- [Phase advisor](phase-advisor.md): subwoofer and speakers that cancel each other.
- [Sweep advisor](sweep-advisor.md) and [limiter advisor](limiter-advisor.md): levels before you play.
- [Safety invariants](guides/safety-invariants.md): the rules of the whole project.
