"""Qualified acquisition -> magnitude proposal -> next-Play transaction.

No caller consent, hardware privilege escalation, or inferred acoustic verification.
"""
import copy
import hashlib
import json
import time
import uuid
from . import audio_public, calibration, dsp_model, measurement, measurement_artifacts as artifacts
from .measurement_jobs import JobFailure, canonical, digest
from . import measurement_verification
from . import runtime_readback

SCHEMAS = {'calibration.capture.import': (['job_id'], []),
           **{f'calibration.correction.{op}': (['id'], []) for op in ('prepare','get','apply','apply_direct','rollback','verify')}}
OPERATION_SCHEMAS = {op: {'type':'object','additionalProperties':False,'required':fields[0],
    'properties': {key:{'type':'string','pattern':'^[a-f0-9]{32}$'} for key in fields[0]}}
    for op,fields in SCHEMAS.items()}
SCHEMAS['calibration.correction.verify'] = (['id'],['after_id'])
OPERATION_SCHEMAS['calibration.correction.verify']['properties']['after_id'] = {'type':'string','pattern':'^[a-f0-9]{32}$'}


def fail(code, message): raise JobFailure(code,message)


def import_capture(app, identifier):
    job = app.jobs._read(identifier); manifest = job['manifest']; evidence = job.get('evidence',{})
    if (job['state'] != 'completed' or job['adapter'] != 'hardware' or not job.get('owned_child_exit_verified')
            or job.get('child_exit_status') != 0 or not job.get('descendant_reaping',{}).get('owned_group_children_reaped')
            or evidence.get('source') != 'measured' or evidence.get('supported_magnitude') is not True
            or evidence.get('calibration_applied') is not True or not evidence.get('checks')
            or not all(value is True for value in evidence['checks'].values())):
        fail('qualified_capture_required','Completed measured hardware acquisition with passing magnitude QC/reaping required; synthetic fixtures cannot be promoted')
    directory = app.jobs.directory(identifier)
    if (evidence.get('approved_manifest_sha256') != digest(manifest) or digest(manifest) != job['manifest_sha256']
            or hashlib.sha256(artifacts.read(directory,'manifest.json',262144)).hexdigest() != job['manifest_file_sha256']):
        fail('capture_changed','Approved capture manifest changed')
    retained = json.loads(artifacts.read(directory,'evidence.json',262144))
    # Monitor adds receipt hashes; scientific evidence must still match originals.
    if any(evidence.get(key) != value for key,value in retained.items()): fail('capture_changed','Retained capture evidence differs')
    if hashlib.sha256(artifacts.read(directory,'microphone.raw',2*1024*1024)).hexdigest() != evidence['capture_sha256']:
        fail('capture_changed','Retained microphone bytes changed')
    rendered = evidence.get('correction_render',{})
    if (manifest.get('version') != 4 or rendered.get('binding') != manifest['correction_render']['binding']
            or rendered.get('graph_sha256') != manifest['correction_render']['graph_sha256']
            or rendered.get('native_exit_status') != 0 or rendered.get('unused_outputs_zero') is not True
            or hashlib.sha256(artifacts.read(directory,'output.raw',4*1024*1024)).hexdigest() != rendered.get('emitted_sha256')):
        fail('capture_changed','Exact correction render/emitted waveform evidence required')
    session = app.read('sessions',job['session_id']); plan = session['plan']
    for record in session['files']:
        if record.get('capture_provenance',{}).get('job_id') == identifier: return record
    mic = manifest['hardware_admission']['policy']['microphone']
    if (session['state'] == 'cancelled' or manifest['channel'] not in plan['channels'] or manifest['position'] not in plan['positions']
            or manifest['signal']['sample_rate'] != plan['sample_rate'] or mic['orientation'] != plan['orientation']):
        fail('capture_plan_changed','Capture no longer matches active plan')
    if len(session['files']) >= 32: fail('storage_limit','Session response limit reached; originals retained')
    text = '\n'.join(f"{point['frequency_hz']:.12g} {point['db']:.12g}" for point in evidence['points'])+'\n'
    record = calibration.parse(text,'rew-response')
    record.update(id=uuid.uuid4().hex,filename='capture-'+identifier+'.txt',original_text=text,imported_at=time.time(),
        metadata={'source':'measured','position':manifest['position'],'channel':manifest['channel'],
            'sample_rate':plan['sample_rate'],'orientation':mic['orientation'],'microphone_serial':mic['serial'],
            'calibration_sha256':evidence['calibration_sha256'],'calibration_applied':True,
            'timing_reference':'acquired excitation; estimated latency; independent USB clocks',
            'timing_quality':'unverified'},
        capture_provenance={'job_id':identifier,'manifest_sha256':job['manifest_sha256'],
            'capture_sha256':evidence['capture_sha256'],'raw_artifact':'microphone.raw',
            'latency_samples_estimate':evidence['latency_samples_estimate'],'clock_drift_verified':False,
            'hardware_sha256':evidence['approved_hardware_sha256'],'correction_render':rendered})
    session['files'].append(record); session['state'] = 'imported'
    session.pop('analysis',None); session.pop('proposal',None)
    app.save('sessions',session)
    return record


def inputs(session):
    return digest({key:session.get(key) for key in ('plan','files','analysis','proposal')})


def corrected(runtime, proposal):
    """The accepted configuration with the proposal's cuts on whatever speakers each channel drives.

    Only ``correction`` changes. A channel without a speaker, or a cut the worker cannot
    express, is refused rather than dropped.
    """
    candidate = copy.deepcopy(runtime['configuration']); protection = runtime.get('protection')
    for channel in ('left','right','sub'):
        filters = proposal['channels'].get(channel,{}).get('peq',[])
        try: roles = dsp_model.speakers(candidate,channel)
        except (KeyError,TypeError,AttributeError):
            fail('layout_not_supported','The accepted configuration has an unknown speaker layout')
        if not roles:
            if filters: fail('channel_not_routed',f'The accepted configuration drives no {channel} speaker; measure and fit only the channels it routes')
            continue
        result = dsp_model.peq_to_worker_spec(channel,filters,candidate,protection)
        if not result['ok']:
            problems = result['incompatibilities']
            if any(problem['field'] == 'base_spec' for problem in problems):
                fail('layout_not_supported',problems[0]['reason'])
            fail('correction_not_supported','; '.join(problem['reason'] for problem in problems[:3]))
        candidate = result['spec']
    return candidate


def _reconcile(transaction, runtime):
    """The transaction as the worker's state shows it; the argument is not modified.

    The worker can undo or replace an accepted correction by itself (dsp_revert, an expired
    trial, another apply). A later revision is never still this transaction's own apply.
    """
    if not transaction or transaction['state'] not in ('apply_requested','accepted_for_next_play','rollback_requested','rolled_back'): return transaction
    revision = runtime.get('revision')
    if type(revision) is not int: return transaction  # no configuration readback: nothing is known
    state = transaction['state']; base = transaction['base_revision']
    ours = runtime['configuration'] == transaction['configuration']
    previous = runtime['configuration'] == transaction['previous_configuration']
    # A worker revert after the rollback brings the correction back.
    if state == 'rolled_back': return {**transaction,'state':'superseded'} if ours else transaction
    # Never committed. A commit that is still on its way fails or lands at base+1, where rollback finds it.
    if state == 'apply_requested' and revision == base and previous: return {**transaction,'state':'prepared'}
    accepted = transaction.get('accepted_revision',base+1)
    if revision == accepted and ours: return transaction
    if revision > accepted and previous:
        if state == 'accepted_for_next_play':
            return {**transaction,'state':'rolled_back','rollback_revision':revision,'rolled_back_by':'worker_revert'}
        if state == 'rollback_requested': return {**transaction,'state':'rolled_back','rollback_revision':revision}
    return {**transaction,'state':'superseded'}  # another configuration, or the worker's state was reset


def _save_reconciled(app, session, runtime):
    transaction = session.get('correction_transaction'); current = _reconcile(transaction,runtime)
    if current != transaction:
        session['correction_transaction'] = current; app.save('sessions',session)
    return current


def execute(operation, args, app):
    if operation == 'calibration.capture.import': return import_capture(app,args['job_id'])
    session = app.read('sessions',args['id']); transaction = session.get('correction_transaction')
    if operation == 'calibration.correction.get':
        runtime = runtime_readback.configuration()
        transaction = _reconcile(transaction,runtime)  # shown only; a read never writes the journal
        return {'transaction':transaction,'inputs_current':bool(transaction and transaction['inputs_sha256']==inputs(session)),
                'runtime':runtime,
                'paired_magnitude_verification_available':True,
                'acoustic_improvement_verified':bool(transaction and transaction.get('verification',{}).get('acoustic_improvement_verified')),
                'remaining_requirement':'Matching qualified before/after acquisitions bound to exact baseline/correction revisions'}
    if session.get('state') == 'cancelled' and operation != 'calibration.correction.rollback':
        fail('workflow_cancelled','Cancelled workflow cannot change correction; owned rollback remains available')
    # Direct: prepare and apply in one step, without a root-held approval record. The device
    # worker still enforces cut-only limits, the device policy outputs and the limiter.
    direct = operation == 'calibration.correction.apply_direct'
    if direct or operation == 'calibration.correction.prepare':
        view = app.session_view(session); proposal = view.get('proposal')
        if not proposal or proposal.get('analysis_revision') != measurement.ANALYSIS_REVISION:
            fail('analysis_required','Current analyzed correction proposal required')
        runtime = audio_public.request('audio.config.get'); transaction = _save_reconciled(app,session,runtime)
        if transaction and transaction['state'] in ('apply_requested','accepted_for_next_play','rollback_requested'):
            fail('transaction_active','Reconcile or rollback the current correction before replacing its journal')
        if any((runtime['configuration'].get('correction') or {}).values()):
            fail('uncorrected_baseline_required','Existing correction must be explicitly rolled back before fitting an unbound new baseline')
        candidate = corrected(runtime,proposal)
        if not any(candidate.get('correction',{}).values()): fail('no_useful_cut','No useful conservative cut; leave configuration unchanged')
        if runtime['binding']['kind'] != 'file' and not direct:
            fail('hardware_authority_required','Hardware correction requires independently commissioned binding and exact-proposal authority; no FILE fallback')
        exact = audio_public.request('audio.config.propose',{'configuration':candidate})
        transaction = {'state':'prepared','inputs_sha256':inputs(session),'source':proposal['source'],
            'proposal_id':exact['proposal_id'],'base_revision':runtime['revision'],'configuration':candidate,
            'previous_configuration':runtime['configuration'],'acoustic_improvement_verified':False}
        if direct: transaction['direct'] = True
        session['correction_transaction'] = transaction; app.save('sessions',session)
        if not direct: return transaction
    if not transaction or (operation != 'calibration.correction.rollback' and transaction['inputs_sha256'] != inputs(session)):
        fail('correction_stale','Correction inputs changed; old transaction is not current')
    runtime = audio_public.request('audio.config.get')
    if operation == 'calibration.correction.verify':
        if not args.get('after_id'): fail('paired_capture_required','Select a separate matching post-correction acquisition session')
        after = app.read('sessions',args['after_id'])
        runtime = {**runtime,'generation':audio_public.request('audio.status')['generation']}
        if after['id'] == session['id']: fail('paired_capture_required','Independent before/after sessions required')
        for captured in (session,after):
            for record in captured['files']:
                if record['format']=='rew-response' and record['metadata'].get('source')=='measured':
                    job_id = record.get('capture_provenance',{}).get('job_id')
                    if not job_id or import_capture(app,job_id)['id'] != record['id']:
                        fail('qualified_capture_required','Measured verification requires retained qualified raw acquisition, not self-reported imports')
        try: report = measurement_verification.compare(session,after,transaction,runtime)
        except ValueError as error: fail('paired_capture_required',str(error))
        transaction['verification'] = report; app.save('sessions',session)
        return report
    if direct or operation == 'calibration.correction.apply':
        transaction = _save_reconciled(app,session,runtime)
        if transaction['state'] != 'prepared' or runtime['revision'] != transaction['base_revision']:
            fail('correction_stale','Apply requires current prepared proposal/base revision; reconcile uncertain prior attempts')
        exact = {'proposal_id':transaction['proposal_id']}
        audio_public.request('audio.config.validate',exact)
        transaction['state'] = 'apply_requested'; app.save('sessions',session)  # Write-ahead; never blindly replay after a crash.
        result = audio_public.request('audio.config.apply_direct' if direct else 'audio.config.apply',exact)
        transaction.update(state='accepted_for_next_play',accepted_revision=result['revision'])
    elif operation == 'calibration.correction.rollback':
        transaction = _save_reconciled(app,session,runtime)
        if transaction['state'] == 'rolled_back':  # nothing left to undo
            return {'transaction':transaction,'runtime':runtime,'acoustic_improvement_verified':False}
        if (transaction['state'] == 'prepared' and runtime['revision'] == transaction['base_revision']
                and runtime['configuration'] == transaction['previous_configuration']):
            fail('correction_not_applied','This correction was never applied; there is nothing to roll back')
        # Also recover an interrupted post-commit journal write, but never stomp a
        # different revision/configuration accepted by another operator.
        expected_revision = transaction.get('accepted_revision',transaction['base_revision']+1)
        if runtime['revision'] != expected_revision or runtime['configuration'] != transaction['configuration']:
            fail('correction_stale','Runtime differs from this correction; reconcile before rollback')
        exact = audio_public.request('audio.config.propose',{'configuration':transaction['previous_configuration']})
        arguments = {'proposal_id':exact['proposal_id']}; audio_public.request('audio.config.validate',arguments)
        transaction['state'] = 'rollback_requested'; app.save('sessions',session)
        result = audio_public.request('audio.config.apply_direct' if transaction.get('direct')
                                      else 'audio.config.rollback',arguments)
        transaction.update(state='rolled_back',rollback_revision=result['revision'])
    else: raise ValueError('unknown correction lifecycle operation')
    app.save('sessions',session)
    return {'transaction':transaction,'runtime':result,'acoustic_improvement_verified':False}
