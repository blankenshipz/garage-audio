"""Silence/status-only client for the worker's public Unix socket; never event authority."""
import json
import os
import math
import re
import socket
import struct
import time
from . import audio_config, audio_measure

SCHEMAS = {op:([],[]) for op in ('audio.status','audio.stop','audio.pause')}
OPERATION_SCHEMAS = {op:{'type':'object','properties':{},'required':[],
                         'additionalProperties':False} for op in SCHEMAS}
SCHEMAS.update(audio_config.SCHEMAS)
OPERATION_SCHEMAS.update(audio_config.OPERATION_SCHEMAS)
SCHEMAS.update(audio_measure.SCHEMAS)
OPERATION_SCHEMAS.update(audio_measure.OPERATION_SCHEMAS)
# Changes without a root-held approval record; the worker still enforces every hard limit.
SCHEMAS.update(audio_config.DIRECT_SCHEMAS)
OPERATION_SCHEMAS.update(audio_config.DIRECT_OPERATION_SCHEMAS)
SCHEMAS.update(audio_measure.DIRECT_SCHEMAS)
OPERATION_SCHEMAS.update(audio_measure.DIRECT_OPERATION_SCHEMAS)
CONFIG_OPERATIONS = {*audio_config.SCHEMAS, *audio_config.DIRECT_SCHEMAS}
MEASURE_OPERATIONS = {*audio_measure.SCHEMAS, *audio_measure.DIRECT_SCHEMAS}
# Operations that carry an ``arguments`` object and return the worker's result as is.
ARGUMENT_SCHEMAS = CONFIG_OPERATIONS | MEASURE_OPERATIONS
MEASURE_STATES = ('idle', 'running', 'complete', 'aborted', 'failed')
MAX_REPLY = 16384
TIMEOUT = 2.0
PUBLIC_SOCKET = '/run/garage-audio/public/control.sock'
STATUS_FIELDS = frozenset(('state','reason','generation','device_mode','device_open',
    'owned_children','segment','receiver_volume','headroom_db','outputs','unused_outputs_zero',
    'watchdog_seconds','deadline_remaining','authority_persisted','physical_verified',
    'device_verified','observer_available','receiver_available','standby','qualification_terminal','readiness',
    'guardian_alive','signal','policy_outputs'))
SIGNAL_FIELDS = {'age_seconds','clipped_samples','peak_dbfs','rms_dbfs'}


# Worker refusals a caller can act on, as stable codes. The worker's own text never leaves
# this module; any other refusal stays an unexplained 'audio_operation_rejected'.
# tests/ops_mcp_worker.py checks every text against the worker sources.
REJECTION_REASONS = {
    'human approval required': 'approval_required',
    'hardware apply disabled by root policy': 'hardware_apply_disabled',
    'measurement disabled by root policy': 'measurement_disabled',
    'tuning policy invalid': 'tuning_policy_invalid',
    'pause playback first': 'playback_active',
    'playback is paused; stop it first': 'playback_paused',
    'playback is starting': 'playback_starting',
    'measurement already running': 'measurement_running',
    'network generation unavailable': 'network_unavailable',
    'no sub is routed; channel 2 is unavailable': 'no_sub_routed',
    'speaker role is not routed': 'role_not_routed',
    'configuration trial pending; confirm or revert it first': 'trial_pending',
    'no trial pending for this proposal': 'no_trial_pending',
    'configuration trial expired; reverted': 'trial_expired',
    'nothing to revert for this proposal': 'nothing_to_revert',
    'stale proposal': 'stale_proposal',
    'unknown proposal': 'unknown_proposal',
    'validate exact proposal before apply': 'not_validated',
    'Camilla validation failed; retained private diagnostics': 'validation_failed',
    'proposed outputs differ from the root-owned device policy': 'outputs_differ_from_policy',
    'proposed layout differs from the root-owned device policy': 'layout_differs_from_policy',
    'tweeter high-pass is below the protection policy floor': 'tweeter_below_protection_floor',
    'bi-amp requires an explicit tweeter high-pass': 'tweeter_highpass_required',
    'validation cancelled by Stop': 'interrupted',
    'configuration commit cancelled by Stop': 'interrupted',
    'measurement launch revoked': 'interrupted',
    'device launch revoked': 'interrupted',
    'child launch revoked': 'interrupted',
    'measurement_child_exited': 'measurement_start_failed',
    'measurement needs file or hardware mode': 'measurement_unavailable',
    'configured audio device not present': 'device_unavailable',
    'configured USB device has a different ALSA card id than the policy; no remap or fallback': 'device_changed',
    'configured USB device is attached to a different USB port; no remap or fallback': 'device_changed',
    'USB identity/capabilities changed; no remap or fallback': 'device_changed',
}
REJECTION_PATTERNS = (
    (re.compile(r'wait [0-9.]+ s between measurement runs'), 'measurement_interval'),
    (re.compile(r'level -?[0-9.e+-]+ dBFS is above the allowed -?[0-9.e+-]+ dBFS'), 'level_above_cap'),
    # audio_device.hardware_graph: the active configuration is not the policy's, as before the first bi-amp setup.
    (re.compile(r'output map differs from reviewed OUT[0-9]+(?:/[0-9]+)* policy; sub wiring authority required'),
     'layout_unconfigured'),
)


def rejection_reason(text):
    """The stable code for a worker refusal text, or None."""
    if not isinstance(text,str): return None
    if text in REJECTION_REASONS: return REJECTION_REASONS[text]
    return next((code for pattern,code in REJECTION_PATTERNS if pattern.fullmatch(text)),None)


class AudioFailure(Exception):
    def __init__(self,code,message,reason=None):
        self.code,self.message,self.reason,self.requirements = code,message,reason,[
            'Inspect the private Docker audio worker and public socket readiness; no silence or device success is inferred']


def deployment_mode():
    mode = os.environ.get('GARAGE_DEPLOYMENT_MODE','docker')
    if mode not in ('docker','legacy-native'):
        raise AudioFailure('deployment_mode_invalid','Unknown server deployment mode')
    return mode


def _object(pairs):
    result = {}
    for key,value in pairs:
        if key in result: raise ValueError('Duplicate reply field')
        result[key] = value
    return result


def _finite(text):
    """A reply number. 1e999 is valid JSON but overflows to infinity; refuse it like NaN."""
    value = float(text)
    if not math.isfinite(value): raise ValueError('Nonfinite reply')
    return value


def _signal(value):
    """Whether this is an exact level snapshot of the worker (None: no fresh one)."""
    if value is None: return True
    def number(item,low,high): return type(item) in (int,float) and math.isfinite(item) and low <= item <= high
    return (isinstance(value,dict) and set(value) == SIGNAL_FIELDS and number(value['age_seconds'],0,86400)
            and type(value['clipped_samples']) is int and value['clipped_samples'] >= 0
            and all(isinstance(value[field],list) and len(value[field]) <= 4
                    and all(number(level,-200,0) for level in value[field]) for field in ('peak_dbfs','rms_dbfs')))


def _output_map(value,channels):
    """Whether this is a list of 2 to 4 different outputs of a device with that many channels."""
    return (isinstance(value,list) and 2 <= len(value) <= 4
            and all(type(v) is int and 1 <= v <= channels for v in value) and len(set(value)) == len(value))


def _status(result):
    if (result.get('state') not in ('off','paused','playing','measuring')
            or result.get('device_mode') not in ('file','hardware','standby')
            or type(result.get('device_open')) is not bool
            or type(result.get('physical_verified')) is not bool):
        raise ValueError('Invalid worker status')
    for field in ('device_verified','observer_available','receiver_available','unused_outputs_zero','authority_persisted','standby','qualification_terminal','guardian_alive'):
        if field in result and type(result[field]) is not bool: raise ValueError('Invalid status flag')
    if not _signal(result.get('signal')): raise ValueError('Invalid worker status')
    if result['device_mode'] == 'standby' and (
            result['state'] != 'off' or result['device_open'] or result['physical_verified']
            or result.get('owned_children') != [] or result.get('standby') is not True
            or result.get('qualification_terminal') is not True
            or result.get('scalar_readers_ready') is not False):
        raise ValueError('Invalid standby status')
    if 'readiness' in result and result['readiness'] not in (
            'standby','network_unavailable','observation_unavailable','receiver_unavailable',
            'awaiting_source','waiting_for_play','playing','paused','measuring'):
        raise ValueError('Invalid readiness')
    if 'reason' in result and (not isinstance(result['reason'],str) or not re.fullmatch(r'[a-z0-9_.-]{1,80}',result['reason'])):
        raise ValueError('Invalid reason code')
    if 'generation' in result and (not isinstance(result['generation'],str) or not re.fullmatch(r'[a-f0-9]{32}',result['generation'])):
        raise ValueError('Invalid generation')
    if 'owned_children' in result and (not isinstance(result['owned_children'],list)
            or len(result['owned_children'])>4 or any(type(pid) is not int or not 1<=pid<2**31 for pid in result['owned_children'])):
        raise ValueError('Invalid child readback')
    # The worker reports its root-owned policy's channel count and outputs. Without them (FILE
    # and standby, or an older worker) only the general shape can be checked here, and
    # policy_outputs stays absent: it is never derived from the active outputs.
    channels = result.get('policy_channels')
    if channels is None: channels = 12 if result['device_mode'] == 'file' else audio_config.MAX_CHANNELS
    if type(channels) is not int or not 2 <= channels <= audio_config.MAX_CHANNELS: raise ValueError('Invalid channel count')
    for field in ('outputs','policy_outputs'):
        if field in result and not _output_map(result[field],channels): raise ValueError('Invalid output map')
    if 'outputs' in result:
        outputs,policy = result['outputs'],result.get('policy_outputs')
        # A stereo configuration on a larger policy is reportable (Play refuses it), and so is the
        # woofer-pair placeholder of an unconfigured bi-amp policy; any other route is not.
        if policy is not None and not (
                outputs in (policy,policy[:2]) or (len(policy) == 4 and outputs == policy[2:])):
            raise ValueError('Unexpected hardware output map')
    if 'headroom_db' in result and (type(result['headroom_db']) not in (int,float) or
            not math.isfinite(result['headroom_db']) or not -60 <= result['headroom_db'] <= -6):
        # Hardware may run any accepted headroom in the same -60..-6 range the worker enforces.
        raise ValueError('Unexpected headroom')
    for field in ('segment','watchdog_seconds','deadline_remaining'):
        if field in result and (type(result[field]) not in (int,float) or not math.isfinite(result[field]) or not 0<=result[field]<=86400):
            raise ValueError('Invalid numeric status')
    if 'receiver_volume' in result and result['receiver_volume'] is not None and (
            type(result['receiver_volume']) is not int or not 0<=result['receiver_volume']<=100):
        raise ValueError('Invalid receiver volume')
    return {key:value for key,value in result.items() if key in STATUS_FIELDS}


def _measure(operation, result):
    """Shape check of a worker measurement reply (the worker is the authority, not this)."""
    if operation in ('audio.measure.start', audio_measure.DIRECT_START, audio_measure.IDENTIFY):
        if (set(result) != {'run_id','seconds','config_revision','correction','program_sha256'}
                or not isinstance(result['run_id'],str) or not re.fullmatch(r'[a-f0-9]{32}',result['run_id'])
                or type(result['seconds']) not in (int,float) or not math.isfinite(result['seconds']) or not 0<result['seconds']<=60
                or type(result['config_revision']) is not int or result['config_revision']<0
                or result['correction'] not in ('active','bypassed','none')
                or not isinstance(result['program_sha256'],str) or not re.fullmatch(r'[a-f0-9]{64}',result['program_sha256'])):
            raise ValueError('Invalid measurement start reply')
        return result
    if (set(result) != {'state','run_id','reason','clipped'} or result['state'] not in MEASURE_STATES
            or type(result['clipped']) is not bool
            or (result['run_id'] is None) != (result['state'] == 'idle')
            or (result['run_id'] is not None and (not isinstance(result['run_id'],str) or not re.fullmatch(r'[a-f0-9]{32}',result['run_id'])))
            or (result['reason'] is not None and (not isinstance(result['reason'],str) or not re.fullmatch(r'[a-z0-9_.-]{1,80}',result['reason'])))):
        raise ValueError('Invalid measurement status reply')
    return result


def request(operation, arguments=None):
    if operation not in SCHEMAS:
        raise ValueError('Public audio operation unavailable')
    path = os.environ.get('GARAGE_AUDIO_CONTROL_SOCKET',PUBLIC_SOCKET)
    if not isinstance(path,str) or not path.startswith('/') or len(path.encode()) > 103:
        raise AudioFailure('audio_configuration_invalid','Public audio socket configuration invalid')
    timeout = 15.0 if operation in ARGUMENT_SCHEMAS else TIMEOUT
    deadline = time.monotonic() + timeout
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(timeout)
            client.connect(path)
            # Reciprocal Linux identity check; the worker admits only dashboard UID1000.
            if hasattr(socket,'SO_PEERCRED'):
                _,uid,_ = struct.unpack('3i',client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid != 1002:
                    raise AudioFailure('audio_peer_rejected','Public audio worker identity rejected')
            remaining = deadline-time.monotonic()
            if remaining <= 0: raise TimeoutError
            client.settimeout(remaining)
            frame = {'operation':operation}
            if operation in ARGUMENT_SCHEMAS: frame['arguments'] = arguments or {}
            client.sendall(json.dumps(frame,separators=(',',':'),allow_nan=False).encode()+b'\n')
            data = bytearray()
            while b'\n' not in data:
                remaining = deadline-time.monotonic()
                if remaining <= 0: raise TimeoutError
                client.settimeout(remaining)
                part = client.recv(min(4096,MAX_REPLY+1-len(data)))
                if not part: raise ValueError('Incomplete frame')
                data.extend(part)
                if len(data)>MAX_REPLY: raise ValueError('Oversized frame')
            if data.count(b'\n') != 1 or data[-1:] != b'\n':
                raise ValueError('Exact single frame required')
            reply = json.loads(data,object_pairs_hook=_object,parse_float=_finite,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite reply')))
            if not isinstance(reply,dict) or type(reply.get('ok')) is not bool:
                raise ValueError('Invalid envelope')
            if reply['ok'] is False:
                if set(reply) != {'ok','error'}: raise ValueError('Invalid error envelope')
                raise AudioFailure('audio_operation_rejected','Public audio operation rejected by worker',
                                   rejection_reason(reply['error']))
            if set(reply) != {'ok','result'} or not isinstance(reply['result'],dict):
                raise ValueError('Invalid success envelope')
            result = reply['result']
            if operation in MEASURE_OPERATIONS: return _measure(operation,result)
            return result if operation in CONFIG_OPERATIONS else _status(result)
    except AudioFailure:
        raise
    except (OSError,ValueError,TypeError,OverflowError,UnicodeError,RecursionError):
        raise AudioFailure('audio_unavailable','Docker audio worker unavailable or reply invalid') from None
