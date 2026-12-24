# Sample rate advisor

Music comes at 44.1 kHz, films at 48 kHz, a turntable is digitized at 96 kHz, and the DAC runs at one rate at a time. Between them sit a
resampler, two clocks that are never quite equal, a USB cable that carries only so much, and a format with a limited number of bits. The
sample rate advisor checks these for a chain with CamillaDSP. It finds needless conversions, names a resampler, the chunk size and the
rate adjust setting, compares the channels with the limits of USB Audio Class 1 and 2, and says when dither is needed. The code is in
`garage_audio/sample_rate_advisor.py` (standard library only) and is used [from Python](#quickstart) or as a [command](#command-line).

It is read-only: it opens no audio device, does not use the network, records and plays nothing, writes nothing and applies nothing. Only
the command reads the one JSON file, or the standard input, that you give it. Every result is marked `"applied": false` and
`"live_sound_changed": false`.

**It is no measurement.** It calculates only from the values you type in, and it does not know which rates and formats your DAC supports.
Read the [limitations](#limitations) first. The settings are for a CamillaDSP that you run yourself: the Garage Audio device worker builds
its own configuration and does not read them. For the delay of the whole chain, see the [latency and codec advisor](latency-codec-advisor.md).
To write an advisor of your own, see [Contribute an advisor](guides/contributing-advisors.md).

## Safety

- **Turn the amplifier down before you change a sample rate, a format or a buffer.** A wrong format can play as loud noise, and an
  underrun can click.
- **A new sample rate can move a crossover.** FIR coefficients and raw biquad coefficients are made for one rate. At twice the rate they
  work at twice the frequency, which can send too much bass to a tweeter. Make them again for the new rate, and check the configuration
  with the [DSP linter](dsp-linter.md) before any sound.
- **Do not make up for digital attenuation at full amplifier gain.** To raise the digital volume, turn the amplifier down first. See
  [Gain staging](gain-staging.md).
- **Change one setting at a time**, keep the old configuration, start quietly and listen for dropouts.

## Functions

| Function | What it does |
|---|---|
| `analyze_sample_rates(spec)` | Classifies every rate conversion from the source to the DAC and finds the needless ones |
| `recommend_resampler(spec)` | Names the CamillaDSP resampler for one conversion |
| `plan_clock_domains(spec)` | Tells one clock from two, and gives rate adjust, chunk size and target level |
| `budget_usb_bandwidth(spec)` | Compares the PCM throughput with what USB Audio Class 1 or 2 can carry |
| `evaluate_bit_depth(spec)` | Works out noise floors, the loss by digital volume, and the need for dither |
| `audit_sample_rate_chain(spec)` | Runs all five on one flat spec. Never raises |
| `error_payload(error)` | Turns a refusal into `{"code", "message", "applied", "live_sound_changed"}` |
| `main(argv)` | The [command line](#command-line) |

Each `spec` is one dict, and each of the first six functions returns one. Most people only need the audit.

## Quickstart

Run the Python examples from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output.

```python
import json
from garage_audio import sample_rate_advisor as advisor

report = advisor.audit_sample_rate_chain({
    'source_rate_hz': 44100, 'dac_rate_hz': 48000, 'capture_type': 'streamer',
    'source_format': 'S16_LE', 'playback_format': 'S24_3_LE'})
print(report['verdict'])
for check in report['checks']:
    print(check['name'], check['status'])
print(report['warnings'])
print(json.dumps(report['recommended_camilladsp'], indent=2))
```

```text
warn
structure pass
sample_rates warn
clock_domains pass
resampler pass
usb_bandwidth pass
bit_depth pass
['sample_rates.conversion_ratio: The ratio is no whole number for 44100 to 48000 Hz.']
{
  "samplerate": 48000,
  "capture_samplerate": 44100,
  "chunksize": 1024,
  "resampler": {
    "type": "AsyncSinc",
    "profile": "Balanced"
  },
  "enable_rate_adjust": false,
  "target_level": 1024,
  "adjust_period": 10,
  "format": "S24_3_LE",
  "dither": null
}
```

The warning is no reason to worry: one good conversion does no audible harm. It says that a DAC at 44100 Hz would not need any.

`recommended_camilladsp` belongs to the `devices` section of the CamillaDSP configuration, except for two values. `format` belongs to its
`playback`. `dither` is `None` or the parameters of a `Dither` filter, which goes at the very end of the pipeline of each channel.

The functions can be used on their own too:

```python
from garage_audio import sample_rate_advisor as advisor

rates = advisor.analyze_sample_rates({'source_rate_hz': 44100, 'stage_rates_hz': [48000], 'dac_rate_hz': 44100})
print(rates['status'], rates['conversions'], 'conversions,', rates['conversions_needed'], 'needed')
for step in rates['steps']:
    print('  ', step['from'], step['to'], step['kind'], step['ratio'])

resampler = advisor.recommend_resampler({'capture_rate_hz': 96000, 'dac_rate_hz': 48000, 'rate_adjust': True})
print(resampler['conversion'], resampler['resampler'])

clocks = advisor.plan_clock_domains({'capture_type': 'spdif', 'dac_rate_hz': 48000})
print(clocks['clock_domains'], 'clocks, rate adjust', clocks['enable_rate_adjust'], 'chunk', clocks['chunksize'],
      'target', clocks['target_level'])

usb = advisor.budget_usb_bandwidth({'dac_rate_hz': 48000, 'playback_format': 'S24_3_LE', 'playback_channels': 8})
print(usb['total_mbps'], 'Mbit/s:', {name: load['status'] for name, load in usb['classes'].items()}, usb['judged_mode'])

depth = advisor.evaluate_bit_depth({'source_format': 'S24_3_LE', 'playback_format': 'S16_LE', 'digital_volume_db': -30})
print(depth['status'], depth['effective_snr_db'], 'dB, dither', depth['recommended_dither'])
```

```text
warn 2 conversions, 0 needed
   source stage_1 non_integer 160/147
   stage_1 processing non_integer 147/160
   processing dac exact 1/1
integer_divisor {'type': 'AsyncSinc', 'profile': 'Balanced'}
2 clocks, rate adjust True chunk 1024 target 2048
9.216 Mbit/s: {'uac1': 'fail', 'uac2': 'pass'} uac2
warn 68.08 dB, dither {'type': 'Flat', 'bits': 16, 'amplitude': 2.0}
```

## Command line

```sh
python3 -m garage_audio.sample_rate_advisor [file.json|-]
```

The command audits one JSON object with the [audit input](#audit-input) and prints the whole report as JSON. Without an argument, or with
`-`, it reads the standard input. Run it from the root of the checkout.

```sh
cat > chain.json <<'JSON'
{"source_rate_hz": 44100, "dac_rate_hz": 48000, "capture_type": "streamer",
 "source_format": "S16_LE", "playback_format": "S24_3_LE"}
JSON
python3 -m garage_audio.sample_rate_advisor chain.json > report.json; echo "exit $?"
echo '{"dac_rate_hz": 48000}' | python3 -m garage_audio.sample_rate_advisor - > report.json; echo "exit $?"
echo 'no json' | python3 -m garage_audio.sample_rate_advisor; echo "exit $?"
```

```text
exit 0
exit 1
{
  "code": "invalid_json",
  "message": "the input is not valid JSON",
  "applied": false,
  "live_sound_changed": false
}
exit 2
```

| Exit status | Meaning |
|---|---|
| 0 | `pass` or `warn` |
| 1 | `fail`, also for invalid values, an unknown field or a missing one |
| 2 | The input cannot be read, is no JSON, has a field twice or is larger than 1 MiB, or the arguments are wrong |

**A `warn` also exits with 0.** To stop on warnings too, look at `status` in the report.

## Sample rates and resampling

The chain is source, `stage_rates_hz` in order, CamillaDSP and DAC. Each step has a `kind`:

| `kind` | Example | Judged |
|---|---|---|
| `exact` | 48000 to 48000 | No conversion |
| `integer_multiple` | 44100 to 88200 | Passes |
| `integer_divisor` | 96000 to 48000 | Passes |
| `non_integer` | 44100 to 48000, a ratio of 160/147 | Warns |

- **One conversion is enough, and equal rates need none.** More than that warns.
- **CamillaDSP opens the DAC at its own `samplerate`.** So the recommended `samplerate` is always the DAC rate. If `processing_rate_hz`
  differs from it, something behind CamillaDSP converts again, and that warns.
- **A stage with a lower rate than both ends warns.** It cuts off high frequencies, and a higher rate behind it does not bring them back.

### Chunk size

`chunksize` is the power of two nearest, by ratio, to `base_chunksize * dac_rate_hz / 48000`. With the default base of 1024:

| DAC rate | `chunksize` | One chunk | `target_level` with rate adjust | Its duration |
|---|---|---|---|---|
| 44100 Hz | 1024 | 23.22 ms | 2048 | 46.44 ms |
| 48000 Hz | 1024 | 21.33 ms | 2048 | 42.67 ms |
| 88200 Hz | 2048 | 23.22 ms | 4096 | 46.44 ms |
| 96000 Hz | 2048 | 21.33 ms | 4096 | 42.67 ms |
| 176400 Hz | 4096 | 23.22 ms | 8192 | 46.44 ms |
| 192000 Hz | 4096 | 21.33 ms | 8192 | 42.67 ms |

Without rate adjust, `target_level` is one chunk. **One chunk is not the whole latency.** CamillaDSP alone takes about two, and the buffers
of the device come on top: work that out with the [latency and codec advisor](latency-codec-advisor.md#chain-latency). For a shorter delay,
give a smaller `base_chunksize`, such as 256, and check for dropouts. A long FIR filter also gets more expensive with small chunks.

### Resampler for typical conversions

| Capture to DAC | `kind` | `fast` | `balanced` (default) | `accurate` |
|---|---|---|---|---|
| 48000 to 48000 Hz, rate adjust off | `exact` | None | None | None |
| 48000 to 48000 Hz, rate adjust on | `exact` | `AsyncPoly` `Cubic` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 44100 to 48000 Hz | `non_integer` | `AsyncSinc` `Balanced` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 48000 to 44100 Hz | `non_integer` | `AsyncSinc` `Balanced` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 44100 to 96000 Hz | `non_integer` | `AsyncSinc` `Balanced` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 44100 to 88200 Hz | `integer_multiple` | `AsyncPoly` `Cubic` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 48000 to 96000 Hz | `integer_multiple` | `AsyncPoly` `Cubic` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 96000 to 48000 Hz | `integer_divisor` | `AsyncSinc` `Fast` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 96000 to 44100 Hz | `non_integer` | `AsyncSinc` `Balanced` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |
| 192000 to 96000 Hz | `integer_divisor` | `AsyncSinc` `Fast` | `AsyncSinc` `Balanced` | `AsyncSinc` `Accurate` |

- **`AsyncSinc`** filters out aliases. `Balanced` has its artefacts near -170 dB, far below the noise of any DAC, so `Accurate` only costs
  more processor time. For a ratio that is no whole number, `fast` is raised to `Balanced`.
- **`AsyncPoly`** with `Cubic` is the lightest. It has no anti-aliasing filter and is less exact in the treble. It is only recommended for
  `fast`, and never for a lower rate.
- **`Synchronous`** is quick and about as good as `Accurate`, but it cannot follow a clock. It is mentioned as an alternative if rate
  adjust is off.
- **Equal rates** need no resampler if rate adjust is off, or if CamillaDSP can tune the clock of the capture device. That works for the
  ALSA loopback and the USB gadget.

## Clock domains

Two devices with a crystal each never run at exactly the same rate. At a difference of 50 ppm, an example, 48000 Hz are off by 2.4 samples
per second, and a buffer of 1024 frames has run empty or full after about 7 minutes. Then it clicks. `enable_rate_adjust` prevents that:
CamillaDSP watches the buffer and corrects the rate a little.

| `capture_type` | Clocks | `enable_rate_adjust` |
|---|---|---|
| `loopback`, `streamer`, `pipe`, `file` | One: they are read at the pace of the DAC | `False` |
| `spdif`, `toslink`, `aes`, `adc`, `hdmi`, `usb_capture`, `usb_gadget` | Two | `True` |
| Any, with `same_device` | One: the input is on the interface that also plays | `False` |

- **`clock_relation` overrides the table.** Give `shared` for devices with a common word clock. Give `independent` for a pipe from a live
  recorder.
- **An ALSA loopback takes its pace from a system timer** unless it is tied to the DAC. If its buffer level drifts, give `independent`. Rate
  adjust then tunes the loopback.
- **Rate adjust needs an asynchronous resampler**, also at equal rates, unless the clock of the capture device can be tuned.

`target_level` is two chunks with rate adjust and one without. `adjust_period` is 5 s with it. Without it, it is the CamillaDSP default of
10 s, which has no effect then.

## USB bandwidth

```text
throughput = channels * dac_rate_hz * container bytes * 8        in bit/s, playback plus capture
packet     = channels * container bytes * samples per frame      per direction, the samples rounded up
```

`S16_LE` takes 2 bytes per sample, `S24_3_LE` takes 3, and `S24_4_LE`, `S32_LE` and `F32_LE` take 4.

| | `uac1` | `uac2` |
|---|---|---|
| Bus | Full Speed, 12 Mbit/s | High Speed, 480 Mbit/s |
| Counted as usable for audio | 8.5 Mbit/s | 300 Mbit/s |
| Frame | 1 ms | 0.125 ms |
| Largest packet per direction | 1023 bytes | 3072 bytes |

Above the usable rate or the largest packet it fails. Above 80 % of either it warns. The usable rates are cautious numbers of this advisor,
not from the USB specification.

### Channel limits

Each cell has two numbers: **the most channels that pass / the most that do not fail**. Those in between warn. `S24_4_LE` and `F32_LE` have
the limits of `S32_LE`. The advisor takes at most 64 channels per direction, so 64 can mean more.

Playback only:

| DAC rate | `uac1` 16 bit | `uac1` 24 bit (`S24_3_LE`) | `uac1` 32 bit | `uac2` 16 bit | `uac2` 24 bit (`S24_3_LE`) | `uac2` 32 bit |
|---|---|---|---|---|---|---|
| 44100 Hz | 9 / 11 | 6 / 7 | 4 / 5 | 64 / 64 | 64 / 64 | 64 / 64 |
| 48000 Hz | 8 / 10 | 5 / 7 | 4 / 5 | 64 / 64 | 64 / 64 | 64 / 64 |
| 88200 Hz | 4 / 5 | 3 / 3 | 2 / 2 | 64 / 64 | 64 / 64 | 51 / 64 |
| 96000 Hz | 4 / 5 | 2 / 3 | 2 / 2 | 64 / 64 | 64 / 64 | 51 / 64 |
| 176400 Hz | 2 / 2 | 1 / 1 | 1 / 1 | 53 / 64 | 35 / 44 | 26 / 33 |
| 192000 Hz | 2 / 2 | 1 / 1 | 1 / 1 | 51 / 64 | 34 / 42 | 25 / 32 |

Playback and capture at once, with this many channels in **each** direction and the same format:

| DAC rate | `uac1` 16 bit | `uac1` 24 bit (`S24_3_LE`) | `uac1` 32 bit | `uac2` 16 bit | `uac2` 24 bit (`S24_3_LE`) | `uac2` 32 bit |
|---|---|---|---|---|---|---|
| 44100 Hz | 4 / 6 | 3 / 4 | 2 / 3 | 64 / 64 | 64 / 64 | 64 / 64 |
| 48000 Hz | 4 / 5 | 2 / 3 | 2 / 2 | 64 / 64 | 64 / 64 | 64 / 64 |
| 88200 Hz | 2 / 3 | 1 / 2 | 1 / 1 | 64 / 64 | 56 / 64 | 42 / 53 |
| 96000 Hz | 2 / 2 | 1 / 1 | 1 / 1 | 64 / 64 | 52 / 64 | 39 / 48 |
| 176400 Hz | 1 / 1 | 0 / 1 | 0 / 0 | 42 / 53 | 28 / 35 | 21 / 26 |
| 192000 Hz | 1 / 1 | 0 / 0 | 0 / 0 | 39 / 48 | 26 / 32 | 19 / 24 |

So a `uac1` DAC plays stereo at 96 kHz with 24 bits, but it cannot record in stereo at the same time. **These are limits of the bus, not
promises of a device.** Many interfaces offer fewer channels at higher rates: look at the data sheet.

`auto` judges `uac1` if that passes, and otherwise `uac2`. **It does not know what your interface is.** If it is a Class 1 device, or hangs
on a Full Speed port, give `uac1`. For a DAC without USB, give `none`.

## Bit depth and dither

```text
SNR in dB        = 6.02 * bits + 1.76
dsp_headroom_db  = SNR of the internal format - SNR of the playback format
effective SNR    = the smallest of: source, internal format, playback format + digital_volume_db
```

| Format | Significant bits | SNR |
|---|---|---|
| `S16_LE` | 16 | 98.08 dB |
| `S24_3_LE` | 24 | 146.24 dB |
| `S24_4_LE` | 24 | 146.24 dB |
| `S32_LE` | 32 | 194.40 dB |
| `F32_LE` | 24 | 146.24 dB |
| `F64_LE` | 53 | 320.82 dB |

Floats count with the bits of their significand. These are numbers of the format. **No real DAC reaches more than about 21 bits**, so 32 bits
do not sound better than 24.

**Digital volume costs bits.** It lowers the music but not the noise floor of the playback format. This is what is left, for a source that
does not limit:

| `digital_volume_db` | Into 16 bits | Into 24 bits | Into 32 bits |
|---|---|---|---|
| 0 | 98.08 dB | 146.24 dB | 194.40 dB |
| -10 | 88.08 dB | 136.24 dB | 184.40 dB |
| -20 | 78.08 dB | 126.24 dB | 174.40 dB |
| -30 | 68.08 dB | 116.24 dB | 164.40 dB |
| -40 | 58.08 dB | 106.24 dB | 154.40 dB |
| -60 | 38.08 dB | 86.24 dB | 134.40 dB |

Below 90 dB it warns, so 16 bits have room for 8.08 dB of attenuation and 24 bits for 56.24 dB. Play in 24 bits or more, even for music with
16 bits: attenuation then stays below the noise of the recording for a long way. With a 16-bit source, 24 bits lose nothing down to -48.16 dB.

**Dither** is a little noise that is added before bits are cut. Without it, the error of the cut follows the music and distorts quiet
passages. With it, the error is a steady, very quiet hiss. A 16-bit playback format needs dither in these cases:

- The source has more than 16 bits.
- The DSP changed the samples. Every filter, gain or resampler gives results between two 16-bit steps, also for a 16-bit source.
- The digital volume is below 0 dB.

16-bit music that is passed on untouched needs none, and neither does playback in 24 bits or more. `recommended_dither` is
`{'type': 'Flat', 'bits': 16, 'amplitude': 2.0}`. It has to be the last filter of each channel: anything after it undoes it. The
noise of the dither, some 5 dB, is not taken off the numbers above.

## Input

`None` counts as not given, and an unknown field is refused. All limits are inclusive.

### Rate input

| Field | Values |
|---|---|
| `source_rate_hz` | A whole number from 8000 to 768000, required |
| `dac_rate_hz` | A whole number from 8000 to 768000, required |
| `processing_rate_hz` | The `samplerate` of CamillaDSP. A whole number from 8000 to 768000, default `dac_rate_hz` |
| `stage_rates_hz` | At most 8 rates between the source and CamillaDSP, in order, each a whole number from 8000 to 768000. Default none |

### Resampler input

| Field | Values |
|---|---|
| `capture_rate_hz` | What arrives at CamillaDSP. A whole number from 8000 to 768000, required |
| `dac_rate_hz` | A whole number from 8000 to 768000, required |
| `quality` | `fast`, `balanced` or `accurate`, default `balanced` |
| `rate_adjust` | `True` or `False`, default `False` |
| `clock_tunable` | Whether CamillaDSP can tune the clock of the capture device. `True` or `False`, default `False` |

### Clock input

| Field | Values |
|---|---|
| `capture_type` | One from the [table above](#clock-domains), required |
| `dac_rate_hz` | A whole number from 8000 to 768000, required |
| `same_device` | `True` or `False`, default `False`. `True` contradicts `clock_relation` `independent` and is refused with it |
| `clock_relation` | `auto`, `shared` or `independent`, default `auto` |
| `base_chunksize` | The chunk size at 48000 Hz. A whole number from 64 to 8192, default 1024 |
| `current_enable_rate_adjust` | The setting in use, to have it judged. `True` or `False`, default not judged |

### USB input

| Field | Values |
|---|---|
| `dac_rate_hz` | A whole number from 8000 to 768000, required. It counts for the capture too |
| `playback_format` | `S16_LE`, `S24_3_LE`, `S24_4_LE`, `S32_LE` or `F32_LE`, required |
| `usb_mode` | `auto`, `uac1`, `uac2` or `none`, default `auto` |
| `playback_channels` | A whole number from 1 to 64, default 2 |
| `capture_channels` | A whole number from 0 to 64, default 0. Only those on the same USB bus |
| `capture_format` | Like `playback_format`, which is the default |

Give the number of channels that the device is opened with, not the number of speakers. Many interfaces only open with all of them.

### Bit depth input

| Field | Values |
|---|---|
| `source_format` | `S16_LE`, `S24_3_LE`, `S24_4_LE`, `S32_LE`, `F32_LE` or `F64_LE`, required |
| `playback_format` | The same without `F64_LE`, required |
| `internal_format` | `F64_LE` or `F32_LE`, default `F64_LE`, which is the normal build of CamillaDSP |
| `processed` | Whether the DSP changes the samples. `True` or `False`, default `True` |
| `dither` | Whether the DSP already adds dither. `True` or `False`, default `False` |
| `digital_volume_db` | A number from -150 to 0, default 0 |

### Audit input

The audit takes one flat object with the fields of the tables above, each once. Required are `source_rate_hz`, `dac_rate_hz`,
`capture_type`, `source_format` and `playback_format`. `capture_rate_hz`, `rate_adjust` and `clock_tunable` are worked out and are
refused if given. `processed` counts as `True` if anything resamples.

## Status rules

| Section | Check | Fails | Warns |
|---|---|---|---|
| `sample_rates` | `multi_stage` | | More conversions than needed |
| `sample_rates` | `conversion_ratio` | | A step with a ratio that is no whole number |
| `sample_rates` | `audio_bandwidth` | | A stage with a lower rate than both ends |
| `sample_rates` | `processing_rate` | | CamillaDSP and the DAC have different rates |
| `resampler` | `resampler` | | |
| `clock_domains` | `clock_domains` | Two clocks with rate adjust off | One clock with rate adjust on, unless the capture clock can be tuned |
| `clock_domains` | `chunksize` | | |
| `usb_bandwidth` | `usb_bandwidth` | Above the usable rate or the largest packet | Above 80 % of either |
| `bit_depth` | `dsp_headroom` | | The internal format is coarser than the playback format |
| `bit_depth` | `dither` | | A cut to 16 bits without dither |
| `bit_depth` | `effective_snr` | | Below 90 dB |

**Exactly at a limit** the milder status holds: 80 % of the bandwidth and 90 dB pass, and 100 % of the bandwidth warns.

**The audit fails if a section fails or is refused.** It never raises, and the sections that can be read are still judged. If the rates or
the clocks are refused, the resampler is `skipped`. If the spec itself cannot be read, all sections are.

## Result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `sample_rates`, `resampler`, `clock_domains`, `usb_bandwidth`, `bit_depth` or `sample_rate_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status`, `verdict` | `ok` is `false` only for `fail`. `verdict` is the same as `status`: `pass`, `warn` or `fail` |
| `checks` | Each with `name`, `status` and `message` |
| `issues` | Everything that warns or fails, each with `check`, `severity`, `message` and `recommendation` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do. A `pass` can have some too. In the audit, the advice for failures comes first |
| `safety_note` | What the result is not, and how to change settings safely |
| `inputs` | The values used, with the defaults. In an audit they are in each section |

Each function adds its own:

| Function | Fields |
|---|---|
| `analyze_sample_rates` | `steps`, `conversions`, `conversions_needed`, `end_to_end`, `capture_rate_hz`, `recommended_samplerate_hz` |
| `recommend_resampler` | `conversion`, `resampler`, `reason` |
| `plan_clock_domains` | `clock_domains`, `clock_tunable`, `enable_rate_adjust`, `chunksize`, `chunk_ms`, `target_level`, `target_level_ms`, `adjust_period` |
| `budget_usb_bandwidth` | `judged_mode`, `playback_mbps`, `capture_mbps`, `total_mbps`, `classes` |
| `evaluate_bit_depth` | `playback_bits`, `theoretical_snr_db`, `noise_floor_dbfs`, `internal_snr_db`, `source_snr_db`, `dsp_headroom_db`, `effective_snr_db`, `limited_by`, `dither_needed`, `recommended_dither` |
| `audit_sample_rate_chain` | `recommended_camilladsp`, `bandwidth`, `dynamic_range`, `sections` |

In the audit, `sections` holds the reports of the five functions, or `None` for one that is refused or was not reached. `bandwidth` and
`dynamic_range` sum up `usb_bandwidth` and `bit_depth`, and are `None` if that section is refused. A refused section elsewhere does not
remove them: the USB bandwidth does not depend on the source rate, for example. `recommended_camilladsp` is `None` if anything is
refused or the USB bandwidth fails.

## Garage setups

All values are examples. The specs are Python dicts; as JSON, write `true` for `True`.

### Spotify Connect into a 2.1 USB DAC

Spotify Connect plays at 44.1 kHz. CamillaDSP and the DAC run at 48 kHz, with left, right and a subwoofer on three channels.

```python
import json
from garage_audio import sample_rate_advisor as advisor

spec = {'source_rate_hz': 44100, 'processing_rate_hz': 48000, 'dac_rate_hz': 48000, 'capture_type': 'streamer',
        'source_format': 'S16_LE', 'playback_format': 'S32_LE', 'playback_channels': 3}
loopback = {**spec, 'capture_type': 'loopback', 'clock_relation': 'independent'}
for chain in (spec, loopback):
    report = advisor.audit_sample_rate_chain(chain)
    print(report['verdict'], report['warnings'])
    print(json.dumps(report['recommended_camilladsp']))
    print(report['bandwidth'])
```

```text
warn ['sample_rates.conversion_ratio: The ratio is no whole number for 44100 to 48000 Hz.']
{"samplerate": 48000, "capture_samplerate": 44100, "chunksize": 1024, "resampler": {"type": "AsyncSinc", "profile": "Balanced"}, "enable_rate_adjust": false, "target_level": 1024, "adjust_period": 10, "format": "S32_LE", "dither": null}
{'usb_mode': 'uac1', 'total_mbps': 4.608, 'usable_mbps': 8.5, 'utilization_pct': 54.211765}
warn ['sample_rates.conversion_ratio: The ratio is no whole number for 44100 to 48000 Hz.']
{"samplerate": 48000, "capture_samplerate": 44100, "chunksize": 1024, "resampler": {"type": "AsyncSinc", "profile": "Balanced"}, "enable_rate_adjust": true, "target_level": 2048, "adjust_period": 5, "format": "S32_LE", "dither": null}
{'usb_mode': 'uac1', 'total_mbps': 4.608, 'usable_mbps': 8.5, 'utilization_pct': 54.211765}
```

- **The verdict is `warn`, and the setup is fine.** 44100 to 48000 Hz is one needed conversion, and `AsyncSinc` with `Balanced` does it well.
- **If the DAC supports 44.1 kHz** and nothing else needs 48 kHz, run CamillaDSP and the DAC at 44100 Hz. Nothing is resampled then.
- **The second chain goes through an ALSA loopback with a timer of its own.** It needs rate adjust and a target of two chunks.
- Many DACs open with four or more channels instead of three. Give that number then.

How Spotify Connect gets into the garage is described in [Spotify](spotify.md).

### A turntable at 96 kHz through its own ADC

The ADC and the USB DAC are two devices, so there are two clocks.

```python
import json
from garage_audio import sample_rate_advisor as advisor

spec = {'source_rate_hz': 96000, 'dac_rate_hz': 96000, 'capture_type': 'adc', 'source_format': 'S24_3_LE',
        'playback_format': 'S32_LE', 'capture_channels': 2}
for changes in ({}, {'current_enable_rate_adjust': False}, {'same_device': True}, {'usb_mode': 'uac1'}):
    report = advisor.audit_sample_rate_chain({**spec, **changes})
    print(changes, report['verdict'], report['violations'])
    print('  ', json.dumps(report['recommended_camilladsp']))
print(advisor.audit_sample_rate_chain(spec)['recommendations'])
```

```text
{} pass []
   {"samplerate": 96000, "capture_samplerate": 96000, "chunksize": 2048, "resampler": {"type": "AsyncSinc", "profile": "Balanced"}, "enable_rate_adjust": true, "target_level": 4096, "adjust_period": 5, "format": "S32_LE", "dither": null}
{'current_enable_rate_adjust': False} fail ['clock_domains.clock_domains: adc and the DAC have two independent clocks and rate adjust is off: the buffer runs empty or full sooner or later, which drops out.']
   {"samplerate": 96000, "capture_samplerate": 96000, "chunksize": 2048, "resampler": {"type": "AsyncSinc", "profile": "Balanced"}, "enable_rate_adjust": true, "target_level": 4096, "adjust_period": 5, "format": "S32_LE", "dither": null}
{'same_device': True} pass []
   {"samplerate": 96000, "capture_samplerate": 96000, "chunksize": 2048, "resampler": null, "enable_rate_adjust": false, "target_level": 2048, "adjust_period": 10, "format": "S32_LE", "dither": null}
{'usb_mode': 'uac1'} fail ['usb_bandwidth.usb_bandwidth: 12.288 Mbit/s take 144.564706 % of the 8.5 Mbit/s that uac1 can use, and packets of 768 of 1023 bytes: that does not fit.']
   null
['Set enable_rate_adjust to true together with an asynchronous resampler, which has to follow the clock.']
```

- **The first run passes, with rate adjust on.** The rates are equal, and the resampler is still needed: it follows the second clock.
- **With rate adjust off it fails**, and the settings show what to change.
- **If one interface records and plays**, there is one clock. Nothing is resampled then, which is the simplest solution.
- **Over `uac1` it does not fit**, so there are no settings. Use 48 kHz or a Class 2 interface.
- `capture_channels` counts the ADC on the same USB bus. `capture_format` was not given, so `S32_LE` is counted, the larger case.

For the phono preamp, the rumble filter and the input level, see [Turntable, tape deck or mixer](guides/analog-and-vinyl-setup.md) and the
[analog input advisor](analog-input-advisor.md).

### An 8-channel USB interface for bi-amping

Eight inputs and eight outputs of one interface at 96 kHz, for active two-way speakers and subwoofers.

```python
import json
from garage_audio import sample_rate_advisor as advisor

spec = {'source_rate_hz': 96000, 'dac_rate_hz': 96000, 'capture_type': 'adc', 'same_device': True,
        'source_format': 'S32_LE', 'playback_format': 'S32_LE', 'playback_channels': 8, 'capture_channels': 8}
for mode in ('uac1', 'uac2'):
    report = advisor.audit_sample_rate_chain({**spec, 'usb_mode': mode})
    print(mode, report['verdict'], report['bandwidth'])
    print('  ', json.dumps(report['recommended_camilladsp']))
    for text in report['violations'] + report['recommendations']:
        print('  *', text)
```

```text
uac1 fail {'usb_mode': 'uac1', 'total_mbps': 49.152, 'usable_mbps': 8.5, 'utilization_pct': 578.258824}
   null
  * usb_bandwidth.usb_bandwidth: 49.152 Mbit/s take 578.258824 % of the 8.5 Mbit/s that uac1 can use, and packets of 3072 of 1023 bytes: that does not fit.
  * Use fewer channels, a lower sample rate or a smaller format such as S24_3_LE, or an interface with USB Audio Class 2 on a High Speed port.
uac2 pass {'usb_mode': 'uac2', 'total_mbps': 49.152, 'usable_mbps': 300.0, 'utilization_pct': 16.384}
   {"samplerate": 96000, "capture_samplerate": 96000, "chunksize": 2048, "resampler": null, "enable_rate_adjust": false, "target_level": 2048, "adjust_period": 10, "format": "S32_LE", "dither": null}
```

- **Class 1 is far too small.** Even at 48 kHz with 16 bits, it does not carry eight channels each way.
- **Class 2 has plenty of room**, on a High Speed port and with a High Speed hub, if any.
- **All outputs of the bi-amp have to be on one interface.** Two interfaces have two clocks, and their drivers drift apart in time. Rate adjust
  does not cure that: it follows one playback device.
- **Protect the tweeters first.** A wrong channel order after a change of the device can send bass to them. See
  [Active bi-amp crossover and tweeter protection](guides/active-biamp-guide.md).

## Errors

A chain that is understood but bad is a result with `ok` false. Input that cannot be understood raises `SampleRateAdvisorError`, a
`ValueError` with a `message` and a `code`. The audit reports the message as a failed check instead.

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, an unknown choice, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above |
| `missing_field` | A required field is missing |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |
| `unreadable`, `invalid_json` | Only from the command: the file cannot be read, or is no JSON |

`True` and `"48000"` are not numbers, and `1` is not `True`. Rates, channels and the chunk size have to be whole numbers, so `48000.0` is
refused.

```python
from garage_audio import sample_rate_advisor as advisor

for spec in ({'source_rate_hz': True, 'dac_rate_hz': 48000}, {'source_rate_hz': 44100},
             {'source_rate_hz': 44100, 'dac_rate_hz': 48000, 'rate': 1}):
    try:
        advisor.analyze_sample_rates(spec)
    except advisor.SampleRateAdvisorError as error:
        print(advisor.error_payload(error))
```

```text
{'code': 'invalid_argument', 'message': 'spec.source_rate_hz: must be a whole number from 8000 to 768000', 'applied': False, 'live_sound_changed': False}
{'code': 'missing_field', 'message': 'spec.dac_rate_hz: is required', 'applied': False, 'live_sound_changed': False}
{'code': 'unknown_field', 'message': 'spec.rate: unknown field; allowed: source_rate_hz, stage_rates_hz, processing_rate_hz, dac_rate_hz', 'applied': False, 'live_sound_changed': False}
```

## Limitations

- **The DAC is not asked.** Which rates, formats and channel counts it supports, and whether it is Class 1 or 2, is what you state.
- **The clocks are not measured.** Whether two devices share a clock is derived from `capture_type` and what you state.
- **The USB bus is not looked at.** Other devices and hubs on it need their share. A device whose own clock runs fast can also need a packet
  with one sample more than counted here, so stay away from the limits.
- **Playback and capture are counted at the DAC rate.** A capture device at another rate needs more or less.
- **USB Audio Class 2 over Full Speed, and Class 3, are not modelled.** `uac1` stands for Full Speed and `uac2` for High Speed.
- **The SNR is that of the format.** The analog noise of the DAC and the amplifier is mostly higher and is not counted.
- **The processor load is not checked.** Whether a resampler, long FIR filters and a small chunk size run without dropouts shows only in use.
- **Extreme values are only calculated.** A tiny `base_chunksize` at a low rate gives a chunk that is too small to be useful.
- The names of the resamplers and formats follow CamillaDSP 4.1. Check a changed configuration with `camilladsp --check <file>`.

## Related pages

- [Latency and codec advisor](latency-codec-advisor.md): the delay of the whole chain, lip-sync and codecs
- [Network audio advisor](network-audio-advisor.md) and [zone sync planner](zone-sync.md): streams over the network and several rooms
- [Noise floor advisor](noise-floor-advisor.md) and [Gain staging](gain-staging.md): the noise and the levels behind the DAC
- [DSP linter](dsp-linter.md) and [starter CamillaDSP profiles](guides/starter-dsp-profiles.md): the configuration itself
- [Hardware compatibility](hardware-compatibility.md): interfaces and what to look for when buying
- [Safety invariants](guides/safety-invariants.md): the rules that every part of this project keeps
