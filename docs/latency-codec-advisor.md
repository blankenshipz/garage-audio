# Latency and codec advisor

Sound takes time on its way from the player to your ears. For music that hardly matters. For a film the lips no longer fit the words, and
for a singer who hears their own voice late it is unusable. The latency and codec advisor adds up the delay of the chain, works out the
DSP delay that lines the sound up with a TV, and rates the codec of the transport. It also audits a whole plan. The code is in
`garage_audio/latency_codec_advisor.py` (standard library only) and is used [from Python](#examples). There is no command.

It is read-only: it opens no file or device, does not use the network, records and plays nothing, writes nothing and applies nothing.
Every result is marked `"applied": false` and `"live_sound_changed": false`. It calculates only from the values you type in.

**It is no measurement.** The transport delays are typical nominal values, and real devices differ from them, Bluetooth ones by 100 ms and
more. Read the [limitations](#limitations) first. For the delay between rooms, see the [zone sync planner](zone-sync.md). For the
bandwidth, the Wi-Fi link and the smallest safe buffer, see the [network audio advisor](network-audio-advisor.md). To write an advisor of
your own, see [Contribute an advisor](guides/contributing-advisors.md).

## Safety

- **Turn the volume down before you change a buffer, a sample rate or a filter.** An underrun or a wrong rate can click or play loudly.
- **Change one setting at a time**, then listen for dropouts and check the lip-sync again.
- **A live microphone near speakers can feed back** and get very loud at once. Start with the level all the way down, and prefer headphones.
- **Turn headphones down before you put them on.** See [the safety rules for headphones](headphone-monitor-advisor.md#safety).

## Functions

| Function | What it does |
|---|---|
| `budget_chain_latency(spec)` | Adds up the delay from the transport to the ear, stage by stage, and judges it for a use case |
| `evaluate_codec_quality(spec)` | Rates a codec: bitrate, resampling, and how well it holds in a busy radio band |
| `plan_av_lip_sync_delay(spec)` | Compares the audio chain with the picture delay of a TV and gives the DSP delay to set |
| `audit_latency_codec_plan(spec)` | Runs these three on one whole plan. Never raises |
| `error_payload(error)` | Turns a refusal into `{"code", "message", "applied", "live_sound_changed"}` |

Each `spec` is one dict, and each of the first four functions returns one. For a TV you need the first and the third: the total of the
first goes into the third.

## Formulas

### Chain latency

All stages are in ms:

```text
transport        = nominal value from the table below
alsa_buffer      = 1000 * alsa_period_frames * alsa_periods / sample_rate_hz
camilladsp       = 1000 * 2 * dsp_chunksize / sample_rate_hz
fir              = 1000 * (fir_taps - 1) / (2 * sample_rate_hz)        0 for 0 or 1 taps
dac_group_delay  = as given
acoustic_flight  = 1000 * listener_distance_m / 343
extra_buffer     = as given

total_ms         = the sum of all seven
```

- **ALSA buffer:** it is counted as full.
- **CamillaDSP:** two chunks, because one is filled while the other is played. The
  [zone sync planner](zone-sync.md#how-the-latency-is-added-up) counts one chunk and no ALSA buffer, so its totals differ from these.
- **FIR filter:** this is the group delay of a linear-phase filter, half its length. A minimum-phase filter delays less. Leave
  `fir_taps` out for one, and put its delay into `extra_buffer_ms` if you know it.
- **DAC:** the delay of its digital filter, from the data sheet.
- **Air:** sound travels 343 m in a second, so every metre costs about 2.92 ms.
- **Extra buffer:** everything that has no field of its own, such as a capture buffer.

| `transport` | Nominal delay | What it stands for |
|---|---|---|
| `wired_pcm` | 0 ms | A wired PCM input |
| `spotify_connect` | 200 ms | Spotify Connect |
| `airplay2` | 250 ms | AirPlay 2 in realtime mode |
| `airplay2_buffered` | 2000 ms | AirPlay 2 in buffered mode |
| `snapcast` | 1000 ms | Snapcast with its default buffer |
| `bt_aptx_ll` | 40 ms | Bluetooth with aptX Low Latency |
| `bt_aac` | 200 ms | Bluetooth with AAC |
| `bt_sbc` | 220 ms | Bluetooth with SBC |
| `bt_ldac` | 200 ms | Bluetooth with LDAC |

**`wired_pcm` is 0 ms because it adds no transport buffer of its own.** The ALSA, DSP and DAC delays are stages of their own, so a wired
chain is still not at 0.

**If you know the real delay of your transport, use that.** Give `wired_pcm` as the transport and the known delay as `extra_buffer_ms`. A
Snapcast server that is set to 400 ms is `wired_pcm` with `extra_buffer_ms` 400.

### Use cases

| `use_case` | Passes up to | Warns up to | Fails |
|---|---|---|---|
| `live_monitor` | 10 ms | 20 ms | Above 20 ms |
| `tv_video` | 45 ms | 125 ms | Above 125 ms |
| `music` | 500 ms | 2500 ms | Above 2500 ms |

**Music** has no picture to fit to. A long delay only makes play, pause and skip feel slow.

**Video** uses two numbers from ITU-R BT.1359, which says from when viewers notice that sound and picture are apart: **45 ms if the sound is
early, and 125 ms if it is late.** Latency in the audio chain makes the sound late, unless the picture is delayed too. So 45 ms is a strict
target here, stricter than the recommendation asks for late sound. The budget does not know the delay of the picture. Every TV has one,
and the [lip-sync planner](#lip-sync) takes it into account. **For a TV, trust the lip-sync plan more than this verdict.**

**Live monitoring** is hearing yourself while you sing or play. **A computer chain is usually too slow for it**: with the default buffers it
fails. Prefer the direct monitoring of the audio interface, or a mixer. Both pass the input to the headphones in hardware, past the
computer. If you do go through the chain, use a wired input, small periods and chunks, no long FIR filter, and headphones.

**The input buffer of a capture is not counted.** The stages begin after the input. For a microphone or a guitar, give the delay of the
capture side as `extra_buffer_ms`.

### Lip-sync

```text
offset_ms            = audio_chain_ms - tv_video_delay_ms
recommended delay    = -offset_ms if the audio is early, otherwise 0
residual_offset_ms   = offset_ms + recommended delay
```

A positive offset is late audio, and a negative one is early audio.

| Situation | Status | `recommended_dsp_delay_ms` |
|---|---|---|
| The audio is earlier than the picture, by any amount | `pass` | The whole difference, so that nothing is left |
| Both are aligned, or the audio is late within `tolerance_ms` | `pass` | 0 |
| The audio is late beyond the tolerance, up to 125 ms | `warn` | 0 |
| The audio is late beyond the tolerance and above 125 ms | `fail` | 0 |

**A delay can hold audio back, but it cannot advance it.** That is why early audio is the good case and late audio gets no delay. For late
audio, do one of these:

- Reduce the buffering: a wired input or aptX Low Latency instead of other Bluetooth, or a smaller AirPlay or Snapcast buffer.
- Use fewer FIR taps, or an output with less latency.
- Delay the picture with the A/V sync setting of the TV or the player, if it can do that. Many of these settings delay the *audio*, which
  makes it worse. Set such a one to 0.

**A `pass` for early audio counts on the delay being set.** Without it the sound stays early. Only if it is early within the tolerance, the
result says that a delay of 0 is acceptable too.

**A wide tolerance can hide late audio.** `tolerance_ms` may be up to 500, and audio that is late within it passes, even above 125 ms. Above
125 ms the result then advises a smaller one. Keep the default of 15 ms unless you have a reason.

`bt1359_status` compares the offset **before** any correction with ITU-R BT.1359. It is only reported and never judged:

| `bt1359_status` | Offset |
|---|---|
| `undetectable` | From 45 ms early to 125 ms late |
| `acceptable` | Beyond that, from 90 ms early to 185 ms late |
| `unacceptable` | Everything else |

### Codecs

The bitrates are nominal or typical:

| `codec` | Bitrate | Lossless | Source rate | `quality_tier` |
|---|---|---|---|---|
| `pcm_48k_24` | 2304 kbps | Yes | 48000 Hz | `lossless` |
| `flac_44k_16` | 900 kbps | Yes | 44100 Hz | `lossless` |
| `alac_airplay` | 900 kbps | Yes | 44100 Hz | `lossless` |
| `spotify_320_ogg` | 320 kbps | No | 44100 Hz | `high` |
| `aac_256` | 256 kbps | No | 44100 Hz | `high` |
| `bt_ldac_990` | 990 kbps | No | 96000 Hz | `high` |
| `bt_ldac_330` | 330 kbps | No | 48000 Hz | `standard` |
| `bt_aptx_hd` | 576 kbps | No | 48000 Hz | `high` |
| `bt_aptx_ll` | 352 kbps | No | 48000 Hz | `standard` |
| `bt_aac` | 256 kbps | No | 44100 Hz | `standard` |
| `bt_sbc` | 328 kbps | No | 44100 Hz | `basic` |

**A lossy codec alone does not warn.** It is reported, with an upgrade in `upgrade_recommendation`.

**Resampling:** if the pipeline runs at another rate than the source, the sound has to be resampled, and that warns. A good resampler does
no audible harm. Setting the pipeline to the rate of the source avoids it, if the DAC and all filters support that rate. FIR filters are
made for one rate.

**Radio band:** Bluetooth shares the 2.4 GHz band with Wi-Fi and much else. Only the `bt_` codecs are judged for it:

| `rf_environment` | `bt_ldac_990` | Other Bluetooth codecs |
|---|---|---|
| `clean` | Passes, risk `low` | Pass, risk `low` |
| `moderate` | Warns, risk `medium` | Pass, risk `low` |
| `congested` | Fails, risk `high` | Warn, risk `medium` |

LDAC at 990 kbps needs a clean band. In a busy one it drops to a lower rate or drops out. All other codecs pass with the risk `none`, and
the result only advises about Wi-Fi. To judge a Wi-Fi link, see the [network audio advisor](network-audio-advisor.md#wi-fi-link).

## Latency input

| Field | Values |
|---|---|
| `transport` | One from the [table above](#chain-latency), required |
| `sample_rate_hz` | A whole number from 8000 to 384000, default 48000 |
| `alsa_period_frames` | A whole number from 1 to 65536, default 256 |
| `alsa_periods` | A whole number from 1 to 64, default 3 |
| `dsp_chunksize` | A whole number from 1 to 65536, default 512 |
| `fir_taps` | A whole number from 0 to 1048576, default 0. For a linear-phase filter |
| `dac_group_delay_ms` | 0 to 100 ms, default 1 |
| `listener_distance_m` | 0 to 1000 m, default 3. Use 0 for headphones |
| `extra_buffer_ms` | 0 to 60000 ms, default 0 |
| `use_case` | `music`, `tv_video` or `live_monitor`, default `music` |

The defaults are not read from your system. Look up the period, the number of periods and the chunk size that you really use.

## Latency result

| Field | Meaning |
|---|---|
| `stages` | The seven stages of the [formula](#chain-latency) in ms |
| `total_ms` | Their sum, which is judged |
| `use_case` | The use case it was judged for |
| `thresholds` | `pass_ms` and `warn_ms` of that use case |

If the total does not pass, `recommendations` names every stage that takes at least 10 % of it, the largest one first.

## Codec input

| Field | Values |
|---|---|
| `codec` | One from the [table above](#codecs), required |
| `pipeline_sample_rate_hz` | A whole number from 8000 to 384000, default 48000 |
| `rf_environment` | `clean`, `moderate` or `congested`, default `moderate` |

## Codec result

| Field | Meaning |
|---|---|
| `codec`, `bitrate_kbps`, `lossless`, `quality_tier` | The row of the table |
| `source_sample_rate_hz` | The rate of the source |
| `resampling_required` | `true` if the pipeline runs at another rate |
| `rf_risk` | `none`, `low`, `medium` or `high` |
| `upgrade_recommendation` | What would sound better, or that nothing better is needed |

## Lip-sync input

| Field | Values |
|---|---|
| `tv_video_delay_ms` | How late the picture is, 0 to 5000 ms, required |
| `audio_chain_ms` | How late the sound is, 0 to 10000 ms, required. Such as `total_ms` of the latency result |
| `tolerance_ms` | 0.001 to 500 ms, default 15 |

The delay of a TV depends on its picture mode. About 25 ms in a game mode and 85 ms in a cinema mode are examples, not values for your TV.
Measure it, or look for the input lag of your model in the mode that you use.

## Lip-sync result

| Field | Meaning |
|---|---|
| `offset_ms` | Audio minus picture. Positive is late audio |
| `direction` | `audio_early`, `audio_late`, or `aligned` only at exactly 0 |
| `within_tolerance` | `true` if the offset, early or late, is at most the tolerance |
| `recommended_dsp_delay_ms` | The delay to set on all speaker channels |
| `residual_offset_ms` | What is left with that delay |
| `bt1359_status` | See [Lip-sync](#lip-sync). Not judged |

## Status rules

| Function | Check | Fails | Warns |
|---|---|---|---|
| Latency | `total_latency` | Above the second limit of the use case | Above the first limit and up to the second |
| Codec | `rf_stability` | `bt_ldac_990` in a `congested` band | `bt_ldac_990` in a `moderate` band, other Bluetooth in a `congested` one |
| Codec | `resampling` | | The source and the pipeline have different rates |
| Lip-sync | `lip_sync` | Late beyond the tolerance and above 125 ms | Late beyond the tolerance, up to 125 ms |

**Exactly at a limit:** the milder status holds. For `tv_video`, 45 ms passes and 125 ms warns. Audio that is late by exactly the tolerance
passes.

Calculated values are judged as reported, rounded to 6 decimals. Latencies in the messages of the budget are rounded up to 2 decimals.

## Fields of every result

| Field | Meaning |
|---|---|
| `schema_version` | 1 |
| `kind` | `chain_latency`, `codec_quality`, `av_lip_sync` or `latency_codec_audit` |
| `applied`, `live_sound_changed` | Always `false` |
| `ok`, `status` | `ok` is `false` only if the status is `fail`. The others are `pass` and `warn` |
| `verdict` | The same as `status` |
| `checks` | Each with `name`, `status` and `message`. In an audit a check can also be `skipped` |
| `issues` | Everything that warns or fails, each with `check`, `severity`, `message` and `recommendation` |
| `warnings`, `violations` | The messages that warn or fail |
| `recommendations` | What to do. A `pass` can have some too |
| `safety_note` | What the result is not, and how to change settings safely |
| `inputs` | The values used, with the defaults. In an audit they are in each section |

## Examples

Run the Python examples from the root of the checkout with `PYTHONPATH=. python3 -B`. The block after each example is its output. All
values are made up, also the picture delays.

### A shop TV in game mode and in cinema mode

A wired TV input plays through CamillaDSP to speakers 3 m away. First the audio chain, with the default buffers, with smaller ones, and
with a long linear-phase FIR filter:

```python
from garage_audio import latency_codec_advisor as advisor

chains = {
    'default': {},
    'small buffers': {'alsa_period_frames': 128, 'alsa_periods': 2, 'dsp_chunksize': 256},
    'long FIR': {'fir_taps': 8193},
}
pictures = {'game mode': 25, 'cinema mode': 85}
for chain, settings in chains.items():
    budget = advisor.budget_chain_latency({'transport': 'wired_pcm', 'use_case': 'tv_video', **settings})
    print(chain, budget['total_ms'], 'ms', budget['status'])
    for mode, delay in pictures.items():
        plan = advisor.plan_av_lip_sync_delay({'tv_video_delay_ms': delay, 'audio_chain_ms': budget['total_ms']})
        print('  ', mode, plan['status'], plan['direction'], plan['offset_ms'], 'delay', plan['recommended_dsp_delay_ms'],
              'left', plan['residual_offset_ms'], plan['bt1359_status'])
```

```text
default 47.079689 ms warn
   game mode warn audio_late 22.079689 delay 0.0 left 22.079689 undetectable
   cinema mode pass audio_early -37.920311 delay 37.920311 left 0.0 undetectable
small buffers 25.746356 ms pass
   game mode pass audio_late 0.746356 delay 0.0 left 0.746356 undetectable
   cinema mode pass audio_early -59.253644 delay 59.253644 left 0.0 acceptable
long FIR 132.413022 ms fail
   game mode warn audio_late 107.413022 delay 0.0 left 107.413022 undetectable
   cinema mode warn audio_late 47.413022 delay 0.0 left 47.413022 undetectable
```

- **Cinema mode is the easy case.** The picture is slow, so the wired sound comes first and a DSP delay lines it up exactly.
- **Game mode is the hard case.** The picture is quick. With the default buffers the sound is already late, and no delay helps. With the
  small buffers it is late by less than 1 ms and passes.
- **The long FIR filter costs 85.33 ms.** The budget fails, but the lip-sync plan only warns, because the picture is late too.
- **Set the delay for one picture mode.** After a change from cinema to game mode the old delay is wrong. Take it out for music as well.

This is what the plan says about game mode with the default buffers:

```python
import json
from garage_audio import latency_codec_advisor as advisor

plan = advisor.plan_av_lip_sync_delay({'tv_video_delay_ms': 25, 'audio_chain_ms': 47.079689})
print(json.dumps({key: plan[key] for key in ('kind', 'applied', 'live_sound_changed', 'status', 'recommended_dsp_delay_ms',
                                             'warnings', 'recommendations')}, indent=2))
```

```json
{
  "kind": "av_lip_sync",
  "applied": false,
  "live_sound_changed": false,
  "status": "warn",
  "recommended_dsp_delay_ms": 0.0,
  "warnings": [
    "The audio is 22.079689 ms late, more than the tolerance of 15 ms."
  ],
  "recommendations": [
    "A DSP delay cannot advance audio. Reduce the buffering: replace Bluetooth with a wired input or aptX Low Latency, or lower the AirPlay or Snapcast buffer. Use fewer FIR taps, or an output with less latency.",
    "Or use the A/V sync setting of the TV or player, if it can delay the picture by 22.079689 ms. A setting that delays the audio makes it worse: set that one to 0."
  ]
}
```

### A microphone or a guitar, live

```python
from garage_audio import latency_codec_advisor as advisor

small = {'alsa_period_frames': 64, 'alsa_periods': 2, 'dsp_chunksize': 64, 'dac_group_delay_ms': 0.5}
setups = {
    'default, speakers at 3 m': {},
    'small, speakers at 3 m': small,
    'small, headphones': {**small, 'listener_distance_m': 0},
    'small, headphones, capture': {**small, 'listener_distance_m': 0, 'extra_buffer_ms': 5},
}
for name, settings in setups.items():
    report = advisor.budget_chain_latency({'transport': 'wired_pcm', 'use_case': 'live_monitor', **settings})
    print(name, report['total_ms'], 'ms', report['status'])
print(report['stages'])
print(report['recommendations'][-1])
```

```text
default, speakers at 3 m 47.079689 ms fail
small, speakers at 3 m 14.579689 ms warn
small, headphones 5.833333 ms pass
small, headphones, capture 10.833333 ms warn
{'transport': 0.0, 'alsa_buffer': 2.666667, 'camilladsp': 2.666667, 'fir': 0.0, 'dac_group_delay': 0.5, 'acoustic_flight': 0.0, 'extra_buffer': 5.0}
If the chain cannot be made quick enough, monitor in hardware instead, with the direct monitoring of the interface or a mixer.
```

The third setup passes only because it leaves out the way in. With 5 ms for the capture side, an assumed value, the same setup warns. Such
small buffers also underrun easily on a busy computer. **For live monitoring, use the direct monitoring of the interface or a mixer.** Then
the chain only has to record, and its delay does not matter while you play.

### Bluetooth headphones and speakers

```python
from garage_audio import latency_codec_advisor as advisor

# Bluetooth headphones: no ALSA or CamillaDSP to speak of, and no way through the air.
direct = {'alsa_period_frames': 1, 'alsa_periods': 1, 'dsp_chunksize': 1, 'dac_group_delay_ms': 0, 'listener_distance_m': 0}
for transport in ('bt_aptx_ll', 'bt_aac', 'bt_sbc', 'bt_ldac'):
    total = {use: advisor.budget_chain_latency({'transport': transport, 'use_case': use, **direct})
             for use in ('music', 'tv_video')}
    plan = advisor.plan_av_lip_sync_delay({'tv_video_delay_ms': 85, 'audio_chain_ms': total['music']['total_ms']})
    print(transport, total['music']['total_ms'], 'music', total['music']['status'], 'tv_video', total['tv_video']['status'],
          'cinema mode', plan['offset_ms'], plan['status'], plan['recommended_dsp_delay_ms'])

for codec in ('bt_ldac_990', 'bt_ldac_330', 'bt_aptx_hd', 'bt_aac', 'bt_sbc'):
    rate = 96000 if codec == 'bt_ldac_990' else 48000
    states = [advisor.evaluate_codec_quality({'codec': codec, 'pipeline_sample_rate_hz': rate, 'rf_environment': band})
              for band in ('clean', 'moderate', 'congested')]
    print(codec, rate, 'resampling', states[0]['resampling_required'], [state['status'] for state in states],
          [state['rf_risk'] for state in states])
```

```text
bt_aptx_ll 40.0625 music pass tv_video pass cinema mode -44.9375 pass 44.9375
bt_aac 200.0625 music pass tv_video fail cinema mode 115.0625 warn 0.0
bt_sbc 220.0625 music pass tv_video fail cinema mode 135.0625 fail 0.0
bt_ldac 200.0625 music pass tv_video fail cinema mode 115.0625 warn 0.0
bt_ldac_990 96000 resampling False ['pass', 'warn', 'fail'] ['low', 'medium', 'high']
bt_ldac_330 48000 resampling False ['pass', 'pass', 'warn'] ['low', 'low', 'medium']
bt_aptx_hd 48000 resampling False ['pass', 'pass', 'warn'] ['low', 'low', 'medium']
bt_aac 48000 resampling True ['warn', 'warn', 'warn'] ['low', 'low', 'medium']
bt_sbc 48000 resampling True ['warn', 'warn', 'warn'] ['low', 'low', 'medium']
```

The three states of a codec are those in a clean, a moderate and a congested band. `bt_aac` and `bt_sbc` warn even in a clean one, because
44100 Hz has to be resampled for a pipeline at 48000 Hz.

For music, Bluetooth is quick enough. For a film with this picture delay, only aptX Low Latency fits, and both ends have to support it. The
other three come more than 100 ms after a picture that is itself 85 ms late. `bt_aac` and `bt_ldac` still warn, and `bt_sbc` fails. Many
phones and players delay their own picture to fit Bluetooth headphones. The advisor does not know about that, so look before you change
anything.

### AirPlay 2

The stack has [no AirPlay receiver](guides/architecture-and-safety.md) of its own. This is for a separate one that feeds the chain.

```python
from garage_audio import latency_codec_advisor as advisor

for transport in ('airplay2', 'airplay2_buffered'):
    for use in ('music', 'tv_video'):
        report = advisor.budget_chain_latency({'transport': transport, 'use_case': use})
        print(transport, use, report['total_ms'], 'ms', report['status'])
    plan = advisor.plan_av_lip_sync_delay({'tv_video_delay_ms': 85, 'audio_chain_ms': report['total_ms']})
    print('   cinema mode', plan['offset_ms'], plan['status'], plan['bt1359_status'])

for rate in (48000, 44100):
    report = advisor.evaluate_codec_quality({'codec': 'alac_airplay', 'pipeline_sample_rate_hz': rate})
    print(rate, report['status'], report['quality_tier'], report['bitrate_kbps'], 'kbps')
```

```text
airplay2 music 297.079689 ms pass
airplay2 tv_video 297.079689 ms fail
   cinema mode 212.079689 fail unacceptable
airplay2_buffered music 2047.079689 ms warn
airplay2_buffered tv_video 2047.079689 ms fail
   cinema mode 1962.079689 fail unacceptable
48000 warn lossless 900 kbps
44100 pass lossless 900 kbps
```

Both modes are fine for music; the buffered one warns, because its controls react about 2 seconds late. Neither fits a TV whose picture
comes by another way. If the video app itself sends the sound by AirPlay, it may delay its picture to match, which is not known here.

### Spotify Connect

```python
from garage_audio import latency_codec_advisor as advisor

for use in ('music', 'tv_video'):
    report = advisor.budget_chain_latency({'transport': 'spotify_connect', 'use_case': use})
    print(use, report['total_ms'], 'ms', report['status'])
for rate in (48000, 44100):
    report = advisor.evaluate_codec_quality({'codec': 'spotify_320_ogg', 'pipeline_sample_rate_hz': rate})
    print(rate, report['status'], report['quality_tier'], report['lossless'], report['rf_risk'])
    for text in report['warnings']:
        print('*', text)
print(report['upgrade_recommendation'])
```

```text
music 247.079689 ms pass
tv_video 247.079689 ms fail
48000 warn high False none
* The source runs at 44100 Hz and the pipeline at 48000 Hz, so it has to be resampled.
44100 pass high False none
Use a lossless source such as FLAC if you can hear a difference; 320 kbps is already good.
```

Spotify Connect passes for music. A quarter of a second between a tap on the phone and the sound is normal. The warning about resampling is
no reason to change a working pipeline: a good resampler is fine, and other sources may need 48000 Hz. How Spotify Connect gets into the
garage is described in [Spotify](spotify.md).

### Snapcast in several rooms

```python
from garage_audio import latency_codec_advisor as advisor

setups = {
    'default buffer': {'transport': 'snapcast'},
    'buffer of 400 ms': {'transport': 'wired_pcm', 'extra_buffer_ms': 400},
}
for name, settings in setups.items():
    report = advisor.budget_chain_latency(settings)
    print(name, report['total_ms'], 'ms', report['status'])
    for text in report['recommendations']:
        print('Do:', text)
report = advisor.evaluate_codec_quality({'codec': 'flac_44k_16', 'pipeline_sample_rate_hz': 44100})
print(report['status'], report['quality_tier'], report['recommendations'][0])
```

```text
default buffer 1047.079689 ms warn
Do: The snapcast transport takes 1000.00 ms. Lower the Snapcast buffer in steps while the network plays without dropouts, or use a wired input.
buffer of 400 ms 447.079689 ms pass
pass lossless If this stream comes over Wi-Fi, a busy band can still interrupt it: use Ethernet, or 5 GHz with a strong signal.
```

The buffer of Snapcast is what keeps the rooms together, so a long one is no fault. The warning only means that the controls feel slow. The
second setup shows how to state a buffer of your own. **Do not lower the buffer below what the network needs:** work that out with the
[jitter buffer check](network-audio-advisor.md#jitter-buffer) first.

This advisor looks at one chain at a time. Rooms with different chains are apart by the difference of their totals. To plan the delay of
each room, use the [zone sync planner](zone-sync.md). For a zone outside, see also the [outdoor zone advisor](outdoor-zone-advisor.md).

## Audit

`audit_latency_codec_plan(spec)` judges a whole plan. At least one of the three sections is required:

| Field | Values |
|---|---|
| `latency` | The [latency input](#latency-input) |
| `codec` | The [codec input](#codec-input) |
| `lip_sync` | The [lip-sync input](#lip-sync-input) |

| Check | Fails if |
|---|---|
| `structure` | The plan is not an object, has no section or has an unknown field |
| `latency` | The total is above the second limit of the use case, or the section is refused |
| `codec` | LDAC at 990 kbps is used in a congested band, or the section is refused |
| `lip_sync` | The audio is late beyond the tolerance and above 125 ms, or the section is refused |

What warns in a section warns in the audit too. A section that is not given is `skipped`.

`sections` holds the whole reports under the three names, or `null` for a section that is not given or refused. The messages name their
section and check, for example `latency.total_latency`. The advice for failures comes first in `recommendations`.

**The audit never raises, and it fails closed.** Whatever it cannot read is a `fail` with a message, never a silent `pass`. The sections
that can be read are still judged. If the plan itself is not an object, all three sections are `skipped`.

```python
from garage_audio import latency_codec_advisor as advisor


def show(audit):
    print(audit['ok'], audit['status'], [check['status'] for check in audit['checks']])
    for text in audit['violations'] + audit['warnings']:
        print('*', text)


# A film over Bluetooth.
plan = {
    'latency': {'transport': 'bt_sbc', 'use_case': 'tv_video'},
    'codec': {'codec': 'bt_sbc', 'rf_environment': 'congested'},
    'lip_sync': {'tv_video_delay_ms': 85, 'audio_chain_ms': 267.079689},
}
audit = advisor.audit_latency_codec_plan(plan)
show(audit)
print('First:', audit['recommendations'][0])

# The same film over a cable, with smaller buffers.
plan = {
    'latency': {'transport': 'wired_pcm', 'use_case': 'tv_video', 'alsa_period_frames': 128, 'alsa_periods': 2,
                'dsp_chunksize': 256},
    'codec': {'codec': 'pcm_48k_24'},
    'lip_sync': {'tv_video_delay_ms': 85, 'audio_chain_ms': 25.746356},
}
audit = advisor.audit_latency_codec_plan(plan)
show(audit)
print('Delay:', audit['sections']['lip_sync']['recommended_dsp_delay_ms'], 'ms')

plan['lip_sync']['audio_chain_ms'] = float('nan')
del plan['codec']
show(advisor.audit_latency_codec_plan(plan))
show(advisor.audit_latency_codec_plan('no plan'))
```

```text
False fail ['pass', 'fail', 'warn', 'fail']
* latency.total_latency: The chain takes 267.08 ms, more than the maximum of 125 ms for tv_video.
* lip_sync.lip_sync: The audio is 182.079689 ms late, more than the tolerance of 15 ms and than the 125 ms at which ITU-R BT.1359 calls it detectable.
* codec.rf_stability: bt_sbc may drop out in a congested radio band.
* codec.resampling: The source runs at 44100 Hz and the pipeline at 48000 Hz, so it has to be resampled.
First: The bt_sbc transport takes 220.00 ms. Switch off Bluetooth and use a wired input, or aptX Low Latency if both ends support it.
True pass ['pass', 'pass', 'pass', 'pass']
Delay: 59.253644 ms
False fail ['pass', 'pass', 'skipped', 'fail']
* lip_sync: the section is refused: spec.audio_chain_ms: is a NaN or an infinity
False fail ['fail', 'skipped', 'skipped', 'skipped']
* The plan is refused: the plan: must be an object
```

The four states are those of `structure`, `latency`, `codec` and `lip_sync`, in this order. In the third run the audio delay is not a
number, so the lip-sync section is refused and the audit fails. The latency is still judged.

## Errors

A plan that is understood but bad is a result with `ok` false. Input that cannot be understood raises `LatencyCodecAdvisorError`, a
`ValueError` with a `message` and a `code`. The audit reports the message as a failed check instead.

| `code` | When |
|---|---|
| `invalid_argument` | Not an object, a wrong type, NaN, an infinity, or a value outside the tables above |
| `unknown_field` | A field that is not in the tables above |
| `missing_field` | A required field is missing |
| `too_large` | More than 1000 values, 12 levels, 10000 characters in a text, 64 bits in an integer, or 1 MiB |

`true` and `"48000"` are not numbers. The sample rates, the ALSA fields, `dsp_chunksize` and `fir_taps` have to be whole numbers, so
`48000.0` is refused. `None` counts as not given.

```python
from garage_audio import latency_codec_advisor as advisor

for spec in ({'transport': 'airplay'}, {'use_case': 'music'}, {'transport': 'snapcast', 'buffer_ms': 400},
             {'transport': 'wired_pcm', 'sample_rate_hz': 48000.0}):
    try:
        advisor.budget_chain_latency(spec)
    except advisor.LatencyCodecAdvisorError as error:
        print(advisor.error_payload(error))
```

```text
{'code': 'invalid_argument', 'message': 'spec.transport: must be one of wired_pcm, spotify_connect, airplay2, airplay2_buffered, snapcast, bt_aptx_ll, bt_aac, bt_sbc, bt_ldac', 'applied': False, 'live_sound_changed': False}
{'code': 'missing_field', 'message': 'spec.transport: is required', 'applied': False, 'live_sound_changed': False}
{'code': 'unknown_field', 'message': 'spec.buffer_ms: unknown field; allowed: transport, sample_rate_hz, alsa_period_frames, alsa_periods, dsp_chunksize, fir_taps, dac_group_delay_ms, listener_distance_m, extra_buffer_ms, use_case', 'applied': False, 'live_sound_changed': False}
{'code': 'invalid_argument', 'message': 'spec.sample_rate_hz: must be a whole number from 8000 to 384000', 'applied': False, 'live_sound_changed': False}
```

## Limitations

- **The transport delays are nominal.** The buffers that a device really uses are not known, nor is the codec that a Bluetooth link settled
  on. Other sources state other typical values: the [presets of the zone sync planner](zone-sync.md#transport-presets) are different ones.
- **The picture delay is taken as stated.** It changes with the picture mode, the resolution and the frame rate of a TV.
- **Measure the result.** Film the screen and record the sound of a clip with a flash and a click, or at least check by eye and ear at the
  seat where you watch.
- The ALSA buffer is counted as full. If it runs less full, the real delay is shorter.
- The input side of a capture, plugins, a second computer and the delay inside active speakers are left out. Give them as `extra_buffer_ms`.
- Clock drift is not judged. Without a common clock or rate matching, the delay changes slowly, or the sound drops out.
- A small buffer is not checked against the load of the computer. Whether it underruns shows only in use.
- The quality tier of a codec is a rough class, not a listening test. How good an encoder is, is not known.
- The radio band is what you state. Nothing here scans it.
- **The audit does not check that the sections fit together.** It does not compare `audio_chain_ms` with the total of `latency`, nor
  `codec` with `transport`. If you change the chain, copy the new total over yourself.
