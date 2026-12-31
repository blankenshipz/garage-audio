# PA announcement ducking engine

Can everybody understand the doorbell announcement over the music, does the sum of both stay below the limiter, and will the intercom
microphone at the workbench howl? This engine calculates how far the music has to go **down** for an announcement, judges the feedback
margin of a live microphone, and prints a cut-only CamillaDSP configuration. The code is in
`garage_audio/pa_announcement_ducking_engine.py` (standard library only).

It is read-only: it plays nothing, opens no audio device, uses no network and applies nothing.

Related pages: the [feedback margin advisor](feedback-margin-advisor.md) adds polar patterns and the room to the PAG/NAG calculation, the
[feedback howl guard](acoustic-feedback-howl-guard.md) covers sweeps and ringing, the
[speech intelligibility engine](speech-intelligibility-sti-engine.md) reverberation, and the [DSP linter](dsp-linter.md) checks the result.

## Quick start

Run every command from the root of the checkout. All outputs on this page are complete, and
`tests/pa_announcement_ducking_engine.py` compares them with what the engine prints.

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --list-presets; echo "exit $?"
```

```text
tts_door_alert_over_workshop_music      PASS           TTS door alert over workshop music
backyard_cookout_announcement_duck      PASS           Announcement over loud music at a cookout
workbench_cardioid_intercom_safe        PASS           Cardioid intercom microphone at the workbench
omnidirectional_mic_feedback_howl_risk  FEEDBACK_RISK  Three open omni microphones near the loudspeaker
unsafe_positive_duck_gain               REFUSED        Refused: music turned up during speech
unsafe_low_feedback_margin              REFUSED        Refused: 1 dB of feedback stability margin
exit 0
```

A text-to-speech alert over workshop music:

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --preset tts_door_alert_over_workshop_music; echo "exit $?"
```

```text
PASS: TTS door alert over workshop music
Ducking: PASS
  music gain -10.00 dB (for the SNR -10.00 dB, for the peaks -2.18 dB)
  speech over music 12.00 dB, target 12 dB
  peak sum -3.61 dBFS, limiter -1 dBFS, headroom 2.61 dB
  speech 78 dBA, ambient 60 dBA, margin 18.0 dB (PASS)
  envelope 0 ms 0.00 dB -> 50 ms -10.00 dB -> 5550 ms -10.00 dB -> 6350 ms 0.00 dB
DSP: cut-only, lint pass, mix trim -2.39 dB
Calculation only: nothing was played or applied. Replace the device placeholders, start with the volume down and raise it slowly with the microphone open.
exit 0
```

`--json` prints the whole report, and `--yaml` the configuration. The **exit code** is 0 for PASS and WARN, 1 for FAIL and FEEDBACK_RISK,
and 2 for invalid or unsafe input. `--list-presets` always ends with 0.

## Ducking

The speech is never turned up. If it is too quiet, the music goes down:

```text
duck_snr  = min(0, speech LUFS - target SNR - music LUFS)
duck_peak = min(0, 20 log10(10^(limiter/20) - 10^(speech peak/20)) - music peak)
duck      = min(duck_snr, duck_peak, duck_db)
```

- **Target SNR** is 12 dB unless you give another one. A garage with hard walls blurs speech, so less is hard to follow.
- **The peaks are added as amplitudes**, as if both came at the same moment. Real peaks rarely do, so this is the safe side.
- **`duck_db`** is optional and can only make the duck deeper.
- If the speech alone peaks above the limiter, no duck can help. The verdict is FAIL with the problem `speech_exceeds_limiter`, and there
  is no configuration. If the music would need a cut of more than 60 dB, the problem is `duck_too_deep`.
- A speech peak above -6 dBFS is a WARN, and one above -1 dBFS is refused.

Measure the LUFS and peaks of both signals in the same way, at the inputs of the DSP, with the speech on both loudspeakers.

**Envelope.** The music ramps down during `attack_ms` (50), then the speech starts. After the speech the duck stays for `hold_ms` (1500), so
that the music does not pump between two sentences, and ramps back during `release_ms` (800). The speech is assumed to last
`announcement_ms` (4000). The ramps are linear in dB. Start the speech only when the attack is over: until then the sum of the peaks is not
covered.

**Ambient noise.** `speech_reference_spl_dba` (70) is the level of the announcement at the listener, measured with the printed
configuration running. At least 15 dB above `ambient_dba` (55) is a PASS, at least 10 dB a WARN, and less a FAIL.

## Live microphone

A microphone in the same room as its loudspeaker can howl. The section `live_mic` compares the gain that the layout permits with the gain
that you need, after Boner and Davis:

```text
PAG      = 20 log10((D0 x D1) / (D2 x Ds)) - 10 log10(NOM) - FSM + directivity credit
NAG      = 20 log10(D0 / EAD)
headroom = PAG - NAG
```

| Field | Meaning |
|---|---|
| `d0_m` | D0, talker to farthest listener |
| `d1_m` | D1, loudspeaker to microphone |
| `d2_m` | D2, loudspeaker to farthest listener |
| `ds_m` | Ds, talker to microphone |
| `nom` | Open microphones, 1 by default. Twice as many cost 3 dB |
| `ead_m` | Equivalent acoustic distance, 2 m by default: the listener hears the talker as from there |
| `fsm_db` | Feedback stability margin, 6 dB by default. 3 to 6 dB is a WARN, less than 3 dB is refused |
| `directivity_credit_db` | 0 for an omni, about 4.8 for a cardioid and 5.8 for a supercardioid that points away from the loudspeaker |

A headroom of 3 dB or more is a PASS, 0 to 3 dB a WARN, and less than 0 dB a FEEDBACK_RISK. D1 is above the fraction bar: a microphone
farther from the loudspeaker permits more gain.

A cardioid microphone close to the talker:

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --preset workbench_cardioid_intercom_safe; echo "exit $?"
```

```text
PASS: Cardioid intercom microphone at the workbench
Ducking: PASS
  music gain -12.00 dB (for the SNR -12.00 dB, for the peaks -0.14 dB)
  speech over music 12.00 dB, target 12 dB
  peak sum -5.61 dBFS, limiter -1 dBFS, headroom 4.61 dB
  speech 74 dBA, ambient 56 dBA, margin 18.0 dB (PASS)
  envelope 0 ms 0.00 dB -> 50 ms -12.00 dB -> 5550 ms -12.00 dB -> 6350 ms 0.00 dB
Live microphone: PASS
  PAG 20.94 dB, NAG 12.04 dB, headroom +8.9 dB, FSM 6 dB
DSP: cut-only, lint pass, mix trim -1.95 dB
Calculation only: nothing was played or applied. Replace the device placeholders, start with the volume down and raise it slowly with the microphone open.
exit 0
```

Three open omni microphones, 1.5 m from the loudspeaker:

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --preset omnidirectional_mic_feedback_howl_risk; echo "exit $?"
```

```text
FEEDBACK_RISK: Three open omni microphones near the loudspeaker
Ducking: PASS
  music gain -10.00 dB (for the SNR -10.00 dB, for the peaks -2.18 dB)
  speech over music 12.00 dB, target 12 dB
  peak sum -3.61 dBFS, limiter -1 dBFS, headroom 2.61 dB
  speech 78 dBA, ambient 60 dBA, margin 18.0 dB (PASS)
  envelope 0 ms 0.00 dB -> 50 ms -10.00 dB -> 5550 ms -10.00 dB -> 6350 ms 0.00 dB
Live microphone: FEEDBACK_RISK
  PAG -2.81 dB, NAG 16.48 dB, headroom -19.3 dB, FSM 6 dB
DSP: cut-only, lint pass, mix trim -2.39 dB
Advice: Move the talker closer to the microphone (reduce Ds): 0.07 m or less passes.
Advice: Use a directional (cardioid) microphone with its back to the loudspeaker.
Advice: Reduce the open microphones: one instead of 3 gives 4.8 dB.
Advice: Move the microphone farther from the loudspeaker (increase D1).
Calculation only: nothing was played or applied. Replace the device placeholders, start with the volume down and raise it slowly with the microphone open.
exit 1
```

The most effective change is nearly always the first one: half of Ds gives 6 dB. Mute the microphones that nobody uses.

## Your own set-up

Save this as `setup.json`. Only `ducking` with its first four numbers is required. Leave out `live_mic` if the speech is a recording or
text-to-speech.

```json
{
  "label": "Shop intercom",
  "ducking": {
    "music_lufs": -16, "music_peak_dbfs": -2, "speech_lufs": -18, "speech_peak_dbfs": -6,
    "target_snr_db": 12, "limiter_dbfs": -1, "speech_reference_spl_dba": 72, "ambient_dba": 58
  },
  "live_mic": {
    "d0_m": 6, "d1_m": 3, "d2_m": 4, "ds_m": 0.6, "nom": 2, "ead_m": 1.5, "fsm_db": 6, "directivity_credit_db": 4.8
  },
  "filters": {"speech_hpf_hz": 120, "notches": [{"freq_hz": 3150, "q": 12, "gain_db": -6}]}
}
```

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --input setup.json; echo "exit $?"
```

```text
WARN: Shop intercom
Ducking: WARN
  music gain -14.00 dB (for the SNR -14.00 dB, for the peaks -6.18 dB)
  speech over music 12.00 dB, target 12 dB
  peak sum -3.61 dBFS, limiter -1 dBFS, headroom 2.61 dB
  speech 72 dBA, ambient 58 dBA, margin 14.0 dB (WARN)
  envelope 0 ms 0.00 dB -> 50 ms -14.00 dB -> 5550 ms -14.00 dB -> 6350 ms 0.00 dB
Live microphone: WARN
  PAG 13.29 dB, NAG 12.04 dB, headroom +1.2 dB, FSM 6 dB
DSP: cut-only, lint pass, mix trim -1.58 dB
Advice: The speech is 14.0 dB above the ambient noise; 15 dB are good. Lower the noise or bring a loudspeaker closer to the listener.
Advice: Move the talker closer to the microphone (reduce Ds): 0.49 m or less passes.
Advice: Reduce the open microphones: one instead of 2 gives 3.0 dB.
Advice: Move the microphone farther from the loudspeaker (increase D1).
Calculation only: nothing was played or applied. Replace the device placeholders, start with the volume down and raise it slowly with the microphone open.
exit 0
```

`--input -` reads from stdin.

## DSP configuration

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --input setup.json --yaml
```

```yaml
# Cut-only announcement mix, by garage_audio.pa_announcement_ducking_engine.
# This is the ducked state, for the time of the announcement. Inputs: 0 and 1 music, 2 speech.
# Replace the device placeholders. Start with the volume down.
# Verdict: WARN
---
devices:
  samplerate: 48000
  chunksize: 1024
  capture:
    type: "Alsa"
    channels: 3
    device: "hw:CAPTURE_PLACEHOLDER"
    format: "S32_LE"
  playback:
    type: "Alsa"
    channels: 2
    device: "hw:PLAYBACK_PLACEHOLDER"
    format: "S32_LE"
filters:
  music_duck:
    type: "Gain"
    parameters:
      gain: -14.0
      scale: "dB"
  speech_highpass:
    type: "BiquadCombo"
    parameters:
      type: "ButterworthHighpass"
      freq: 120.0
      order: 2
  speech_notch_1:
    type: "Biquad"
    parameters:
      type: "Peaking"
      freq: 3150.0
      q: 12.0
      gain: -6.0
  output_limiter:
    type: "Limiter"
    parameters:
      clip_limit: -1.0
      soft_clip: false
mixers:
  announcement_mix:
    channels:
      in: 3
      out: 2
    labels: ["left", "right"]
    mapping:
      - dest: 0
        sources:
          - channel: 0
            gain: -1.5802
          - channel: 2
            gain: -1.5802
      - dest: 1
        sources:
          - channel: 1
            gain: -1.5802
          - channel: 2
            gain: -1.5802
pipeline:
  - type: "Filter"
    channels: [0, 1]
    names: ["music_duck"]
  - type: "Filter"
    channels: [2]
    names: ["speech_highpass", "speech_notch_1"]
  - type: "Mixer"
    name: "announcement_mix"
  - type: "Filter"
    channels: [0, 1]
    names: ["output_limiter"]
```

- Inputs 0 and 1 are the music, input 2 is the speech. The high-pass and the notches act on the speech only.
- **This is the ducked state.** The configuration does not follow the envelope by itself: your controller has to ramp the gain
  `music_duck` between 0 dB and the value above. While it is at 0 dB, keep the speech input silent.
- **Mix trim.** Music and speech are summed, so both get the same small cut, which keeps the chain at 0 dB or below for any input. The ratio
  of speech to music does not change. The peak sum in the report is the one before this trim, so there is a little more headroom.
- The limiter is a safety net and should never work. The planned peaks stay below it.
- With FEEDBACK_RISK the configuration is printed with a warning on top. Keep the microphone muted until the layout passes.
- Notches lower single ringing frequencies. They do not replace headroom, and the verdict does not count them.

## Safety bounds

Anything outside is refused with exit code 2, not corrected:

| Value | Permitted |
|---|---|
| Duck and notch gain | 0 dB or less, never a boost |
| Notch Q | 10 or more |
| Shelf filters | Not supported, so no shelf can have a Q above 0.7071 and overshoot |
| Speech high-pass | 100 to 400 Hz |
| Limiter | -12.0 to -0.1 dBFS |
| Speech peak | -1 dBFS or less |
| D0, D1, D2, Ds, EAD | 0.01 to 1000 m |
| NOM | Whole number from 1 to 32 |
| FSM | 3 dB or more |
| Envelope times | 0 ms or more |
| Everything | Finite numbers, no bools or texts, no unknown fields |

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --preset unsafe_positive_duck_gain; echo "exit $?"
```

```text
error: ducking.duck_db: must be a number from -60 to 0 dB
exit 2
```

```sh
python3 -m garage_audio.pa_announcement_ducking_engine --preset unsafe_low_feedback_margin; echo "exit $?"
```

```text
error: live_mic.fsm_db: must be a number from 3 to 20 dB
exit 2
```

## From Python

```python
from garage_audio.pa_announcement_ducking_engine import analyze, dsp_config, get_preset

profile = get_preset('workbench_cardioid_intercom_safe')
report = analyze(profile)
print(report['verdict'], report['ducking']['duck_db'], report['feedback']['feedback_headroom_db'])
print(dsp_config(profile)['yaml'])
```

Invalid and unsafe values raise `AnnouncementEngineError`, with a stable `code` and a `message` that starts with the name of the field.

## Limits of the model

The calculation knows levels and distances, not your room. Reverberation, room modes, the response of the loudspeaker and a hand around the
microphone can cost several dB. Start with the volume down, raise it slowly with the microphone open, and stop at the first ringing.
