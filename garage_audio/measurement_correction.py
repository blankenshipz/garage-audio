"""Exact accepted-revision graph rendering before any physical acquisition.

The full listening graph processes stereo excitation; a final isolation mixer
retains only the approved branch. Never merely label unprocessed PCM corrected.
"""
import array
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
import time
from . import audio_config, audio_device, audio_public, dsp_model, measurement_artifacts as artifacts, measurement_route
from .measurement_signal import read_wav

FRESH = ('correction-input.f32','correction-output.f32','correction.stdout','correction.stderr')
EXISTING = ('correction-config.json',)


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def playback(admission):
    """PCM parameters of the admitted device; the version 1 device for older manifests."""
    return admission.get('output',{}).get('capabilities') or audio_device.capabilities()


def encode(value, sample_format):
    """One little-endian sample in an ALSA format; integers truncate towards zero."""
    if sample_format == 'FLOAT_LE': return struct.pack('<f',value)
    bits,size = {'S16_LE':(16,2),'S24_3LE':(24,3),'S24_LE':(24,4),'S32_LE':(32,4)}[sample_format]
    return int(value*(2**(bits-1)-1)).to_bytes(size,'little',signed=True)


def snapshot():
    first = audio_public.request('audio.config.get'); status = audio_public.request('audio.status')
    last = audio_public.request('audio.config.get')
    keys = ('binding','revision','configuration','compiler_revision')
    if any(first[key] != last[key] for key in keys): raise ValueError('configuration changed during measurement admission')
    if first['binding']['kind'] != 'hardware' or status['device_mode'] != 'hardware':
        raise PermissionError('physical acquisition requires hardware binding; no FILE-to-device fallback')
    return {**{key:first[key] for key in keys}, 'generation':status['generation']}


def destination(spec, channel):
    """The one physical output (1-based) that ``channel`` drives, for either configuration form.

    This job isolates a single socket, so a channel with several speakers is refused.
    """
    spec = audio_config.validate_spec(spec,audio_config.MAX_CHANNELS)
    roles = dsp_model.speakers(spec,channel)
    if not roles: raise ValueError('measurement channel is not routed')
    if len(roles) > 1:
        raise ValueError(f"measurement channel {channel} drives {len(roles)} speakers ({', '.join(roles)}); "
                         'this job isolates one output, use the worker-run sweep (measurement_start)')
    return audio_config.output_roles(spec)[roles[0]]


def compile_graph(binding, channel, output, channels=audio_config.CHANNELS):
    spec = audio_config.validate_spec(binding['configuration'],channels)
    if binding['compiler_revision'] != audio_config.COMPILER: raise ValueError('correction compiler superseded')
    index = destination(spec,channel)-1
    graph = audio_config.compile_graph(spec,output,channels=channels)
    graph['mixers']['measurement_isolation'] = {'channels':{'in':channels,'out':channels},
        'mapping':[{'dest':index,'sources':[{'channel':index,'gain':0}]}]}
    graph['pipeline'].append({'type':'Mixer','name':'measurement_isolation'})
    return graph


def prepare(directory, binding, channel, commissioned_output, channels=audio_config.CHANNELS):
    if destination(binding['configuration'],channel) != commissioned_output: raise PermissionError('accepted routing differs from commissioned microphone test branch')
    measurement_route.pinned_binary()
    graph = compile_graph(binding,channel,str(directory/'correction-output.f32'),channels)
    raw = json.dumps(graph,sort_keys=True).encode(); artifacts.write(directory,'correction-config.json',raw)
    return {'binding':binding,'config_sha256':hashlib.sha256(raw).hexdigest(),
            'graph_sha256':digest(compile_graph(binding,channel,'GENERATED_JOB_OUTPUT',channels)),
            'binary_sha256':measurement_route.BINARY_SHA256,'channel':channel,
            'reference':'unfiltered excitation with fixed -12dB safety reserve; graph remains in measured transfer'}


def render(directory, manifest, guard):
    bound = manifest['correction_render']; spec = manifest['signal']; binding = bound['binding']
    device = playback(manifest['hardware_admission']); channels = device['channels']
    raw = artifacts.read(directory,'correction-config.json',65536)
    if hashlib.sha256(raw).hexdigest() != bound['config_sha256'] or json.loads(raw) != compile_graph(binding,manifest['channel'],str(directory/'correction-output.f32'),channels):
        raise ValueError('bound correction graph changed')
    measurement_route.pinned_binary(); artifacts.admit(directory,FRESH,EXISTING)
    reference = read_wav(directory/'excitation.wav',spec['sample_rate'],spec['sample_frames'])
    scale = 10**((manifest['hardware_admission']['policy']['peak_dbfs']-12-spec['peak_dbfs'])/20)
    reference = [value*scale for value in reference]
    channel = manifest['channel']; stereo = array.array('f')
    for value in reference:
        stereo.extend((value if channel in ('left','sub') else 0, value if channel in ('right','sub') else 0))
    if sys.byteorder != 'little': stereo.byteswap()
    artifacts.write(directory,'correction-input.f32',stereo.tobytes())
    # Precreate a private output; only the pinned owned renderer may overwrite it.
    with artifacts.exclusive(directory,'correction-output.f32'): pass
    with artifacts.read_handle(directory,'correction-input.f32') as source, artifacts.exclusive(directory,'correction.stdout') as stdout, artifacts.exclusive(directory,'correction.stderr') as stderr:
        env = dict(os.environ, GARAGE_AUDIO_PARENT_PID=str(os.getpid()),LD_LIBRARY_PATH=str(measurement_route.LIBRARY.parent))
        child = subprocess.Popen([sys.executable,'-m','garage_audio.audio_child','dsp',str(directory/'correction-config.json')],
            stdin=source,stdout=stdout,stderr=stderr,env=env)
        try:
            end = time.monotonic()+5
            while child.poll() is None:
                guard()
                if time.monotonic() >= end: raise TimeoutError('owned correction render deadline')
                time.sleep(.01)
            if child.returncode: raise ValueError('owned correction render failed')
        finally:
            if child.poll() is None: child.kill()
            child.wait(timeout=2)
    data = array.array('f'); data.frombytes(artifacts.read(directory,'correction-output.f32',(spec['sample_frames']+1024)*channels*4))
    if sys.byteorder != 'little': data.byteswap()
    if not spec['sample_frames']*channels <= len(data) <= (spec['sample_frames']+1024)*channels or len(data)%channels:
        raise ValueError('correction render frame mismatch')
    isolated = destination(binding['configuration'],channel)-1; output = bytearray(); peak = 0
    for index,value in enumerate(data[:spec['sample_frames']*channels]):
        if not math.isfinite(value) or (index%channels != isolated and value != 0): raise ValueError('correction output isolation failed')
        peak = max(peak,abs(value)); output.extend(encode(value,device['format']))
    if peak > 10**(manifest['hardware_admission']['policy']['peak_dbfs']/20): raise ValueError('render exceeds commissioned peak; never renormalize away correction')
    evidence = {'binding':binding,'graph_sha256':bound['graph_sha256'],'config_sha256':bound['config_sha256'],
        'binary_sha256':measurement_route.BINARY_SHA256,'native_exit_status':0,'input_sha256':hashlib.sha256(stereo.tobytes()).hexdigest(),
        'emitted_sha256':hashlib.sha256(output).hexdigest(),'frames':spec['sample_frames'],'unused_outputs_zero':True,
        'emitted_peak_dbfs':20*math.log10(max(peak,1e-15))}
    return reference,bytes(output),evidence
