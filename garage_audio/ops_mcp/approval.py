"""Human approval and the worker path, shared by the DSP, room and measurement tools (stdlib only).

A human approves by running ``scripts/approve-audio-change`` as root on the audio host. It writes a
short-lived record into a root-owned directory that an agent can read but not write. An argument
such as ``user_confirmed=true`` is not an approval: the agent can set it itself.

* Worker mode (``worker.url`` set): the device worker checks the records itself. This server only
  carries requests and turns the worker's refusals into instructions for the human.
* Legacy mode: this server is the last gate before the CamillaDSP websocket, so it requires a
  valid record itself (``measure`` for audible measurement, ``dsp`` for DSP writes).
"""
import time

from .. import audio_tuning
from .errors import OpsError

SCRIPT = 'sudo scripts/approve-audio-change'
WHERE = ('A human runs this on the audio host, from the root-owned release copy of garage-audio (not from a '
         'checkout an agent can edit). The agent cannot run it and must not try; ask the user and wait.')
POLICY_FILE = str(audio_tuning.HOST_TUNING_POLICY)


def command(action, *arguments):
    return ' '.join([SCRIPT, action, *arguments])


def required(action, what, *arguments, **details):
    """The refusal every unapproved audible or DSP-changing action gets."""
    line = command(action, *arguments)
    return OpsError('approval_required', f'{what} needs a human approval record. Ask the user to run: {line}',
                    action=action, command=line, where=WHERE, **details)


def worker(ctx):
    client = getattr(ctx.clients, 'worker', None)
    if not ctx.config.worker_mode or client is None:
        raise OpsError('worker_not_configured', 'this tool needs worker mode (worker.url in the ops server '
                       'configuration)')
    return client


def call(ctx, operation, arguments=None):
    return worker(ctx).call(operation, arguments or {})


def legacy_only(ctx, tool, instead):
    """Refuse a websocket DSP tool in worker mode: the device worker is the only writer there."""
    if ctx.config.worker_mode:
        raise OpsError('not_available_worker_mode', f'{tool} writes to the CamillaDSP websocket, which is not used '
                       f'in worker mode (worker.url is set): the device worker is the only DSP writer. {instead}',
                       tool=tool, use=instead)


def records(ctx, action=None):
    """Currently valid approval records as this server sees them (host side; use counts are the worker's)."""
    approvals = audio_tuning.Approvals(ctx.config.approvals_dir, ledger=None,
                                       owner_uid=getattr(ctx, 'approvals_owner_uid', 0), clock=time.time)
    return approvals.records(action)


def require_dsp(ctx, what):
    """Legacy mode: a valid ``dsp`` session record, else ``approval_required``."""
    found = records(ctx, 'dsp')
    if not found:
        raise required('dsp', what)
    return found[0]


def require_measure(ctx):
    """Legacy mode: the most permissive valid ``measure`` record, else ``approval_required``."""
    found = records(ctx, 'measure')
    if not found:
        raise required('measure', 'an audible measurement')
    return max(found, key=lambda record: record['max_level_dbfs'])


def grants(ctx):
    """Display summary of the valid records (never the nonces)."""
    now = time.time()
    out = []
    for record in records(ctx):
        item = {'action': record['action'], 'expires_in_seconds': max(0, int(record['expires'] - now))}
        if record['action'] == 'apply':
            item['proposal_id'] = record['proposal_id']
        if record['action'] == 'measure':
            item['max_level_dbfs'] = record['max_level_dbfs']
        out.append(item)
    return out
