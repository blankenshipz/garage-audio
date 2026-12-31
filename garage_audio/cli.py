"""The `garage-audio` command. Standard library only.

Every subcommand is read-only except `init`, which writes candidates into one directory,
`backup` and `support-bundle`, which write one new file and read the rest (`backup verify`
writes nothing), `restore`, which writes only inside a directory it creates, `tune`, which
keeps its session and profiles in the state directory (`tune status` writes nothing),
`bundle`: `bundle export` writes one new file, `bundle import` and `bundle rollback` change stored
records in the state directory after a backup (`bundle validate` and `bundle diff` write nothing),
`routing`, whose `add`, `remove`, `enable` and `disable` change the rule file in the state directory, and
`target`, whose `save` and `delete` change the file with custom target curves in the state directory.
Exit status: 0 on success, 1 when `doctor` finds a failed check, `init` refuses to replace a
file, `backup verify` or `restore` finds a mismatch, `support-bundle` finds something it could
not redact, `status-page` cannot listen on its address, `tune` refuses a step, `bundle` refuses
a bundle, a file or a state directory, `routing` refuses a rule, a value or a file, `target`
cannot use a file or the state directory, `room-modes`, `decay`, `multisub`, `sync`, `gain-staging`,
`mic-check`, `limiter`, `treatment`, `lint-dsp`, `coverage`, `imaging`, `phase`, `profile-diff`, `power`,
`noise-floor`, `enclosure`, `bom`, `dsp-linter`, `listening-test`, `maintenance`, `rack-thermal`, `environment`
or `cabling` cannot read an input file,
`multisub audit`, `sync audit`, `gain-staging audit`, `limiter audit`, `treatment audit` or `treatment plan` finds an
unsafe plan, `lint-dsp` or `dsp-linter` finds an unsafe configuration or one it cannot calculate, `coverage` finds an
unsafe or unsuitable layout,
`imaging audit` or `phase audit` cannot confirm a plan, `phase` cannot use a value, `profile-diff` finds a lost
protection or a result it cannot confirm, `power` finds an unsafe circuit, fix or plan, `noise-floor` finds unsafe
noise or exposure or a result it cannot confirm, `enclosure` finds an unsafe cabinet or plan or no safe candidate,
`bom` finds gear that does not fit together, a budget that fails or a result it cannot confirm, `listening-test` finds
levels too far apart, an unsafe session or a result it cannot confirm, `maintenance` finds a drift that needs action, a
safety task that is due or a result it cannot confirm, `rack-thermal` finds a rack that gets too hot or a result it
cannot confirm, `environment` finds a climate in which the equipment must stay off or a result it cannot confirm,
`cabling` finds a cable that must not be used as it is or a result it cannot confirm,
`loudness plan` gives one that fails its safety audit or
`mic-check` fails a calibration, a sweep or a session,
2 on a usage error or an invalid value, 130 when interrupted.
"""
import argparse
import importlib.metadata  # noqa: F401 - callers patch it through this module
import json
import os
import sys

from ._version import __version__ as VERSION, version  # noqa: F401 - VERSION is public here


def run_version(args, host):
    print(version())
    return 0


def run_doctor(args, host):
    from . import doctor
    report = doctor.run_checks(host, config=args.config, phase=args.phase)
    print(json.dumps(report, indent=2) if args.json else doctor.format_report(report))
    return 0 if report['ok'] else 1


def run_status(args, host):
    from . import doctor
    report = doctor.collect_status(host)
    print(json.dumps(report, indent=2) if args.json else doctor.format_status(report))
    return 0


def run_status_page(args, host):
    from . import host_status
    root = host_status.DEFAULT_ROOT if args.root is None else args.root
    try:
        bind = host_status.validate_bind(host_status.DEFAULT_BIND if args.bind is None else args.bind)
        port = host_status.validate_port(host_status.DEFAULT_PORT if args.port is None else args.port)
        url = None if args.dashboard_url is None else host_status.validate_url(args.dashboard_url)
    except ValueError as error:
        args.usage_error(str(error))  # exits with status 2
    if args.once:
        print(host_status.render(host_status.collect(root), url), end='')
        return 0
    print(f'garage-audio status-page: starting on http://{bind}:{port}/ (Ctrl-C stops it)', file=sys.stderr)
    try:
        host_status.serve(bind, port, root, url)
    except OSError as error:
        # Not 2: the address may only be missing until the network is up, so a retry can help.
        print(f'garage-audio status-page: cannot listen on {bind}:{port}: {error.strerror}', file=sys.stderr)
        return 1
    return 0


def run_init(args, host):
    from . import host_setup
    interactive = not args.answers and not args.json and sys.stdin is not None and sys.stdin.isatty()
    try:
        answers = host_setup.read_answers(args.answers) if args.answers else {}
        answers.update({key: getattr(args, key) for key in host_setup.VALIDATORS if getattr(args, key) is not None})
        report = host_setup.prepare(args.output, answers, source=args.source, dashboard_only=args.dashboard_only,
                                    force=args.force, dry_run=args.dry_run,
                                    prompt=host_setup.ask if interactive else None)
    except (host_setup.SetupError, OSError) as error:
        print(f'garage-audio init: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else host_setup.format_report(report),
          file=sys.stdout if report['ok'] or args.json else sys.stderr)
    return 0 if report['ok'] else 1


def run_mcp_config(args, host):
    from . import mcp_client_config
    try:
        config = mcp_client_config.client_config(args.client, args.transport, args.name, ssh_host=args.ssh_host,
                                                 container=args.container, script=args.script, url=args.url)
    except ValueError as error:
        print(f'garage-audio mcp-config: {error}', file=sys.stderr)
        return 2
    print(json.dumps(config, indent=2))
    print(mcp_client_config.hint(args.client, args.transport), file=sys.stderr)
    return 0


def run_backup(args, host):
    from . import backup
    try:
        plan = backup.plan(args.state or os.environ.get('GARAGE_DASHBOARD_DATA_DIR'), args.config_dir,
                           args.worker_evidence)
        report = backup.create(plan, args.output or '.')
    except (backup.BackupError, OSError) as error:
        print(f'garage-audio backup: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else backup.format_created(report))
    return 0


def run_backup_verify(args, host):
    from . import backup
    if any(value is not None for value in (args.state, args.config_dir, args.worker_evidence, args.output)):
        print('garage-audio backup verify: takes only ARCHIVE and --json', file=sys.stderr)
        return 2
    try:
        report = backup.verify(args.archive)
    except (backup.BackupError, OSError) as error:
        print(f'garage-audio backup verify: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else backup.format_verified(report),
          file=sys.stdout if report['ok'] or args.json else sys.stderr)
    return 0 if report['ok'] else 1


def run_restore(args, host):
    from . import backup
    try:
        report = backup.restore(args.archive, args.output)
    except (backup.BackupError, OSError) as error:
        for text in (error, *getattr(error, '__notes__', ())):
            print(f'garage-audio restore: {text}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else backup.format_restored(report),
          file=sys.stdout if report['ok'] or args.json else sys.stderr)
    return 0 if report['ok'] else 1


def run_support_bundle(args, host):
    from . import doctor, support_bundle
    host = host or doctor.Host()
    try:
        report = support_bundle.write(host, support_bundle.collect(host, logs=args.logs), args.output)
    except support_bundle.Unsafe as error:
        print(f'garage-audio support-bundle: nothing was written, because the redacted text still matches: {error}',
              file=sys.stderr)
        return 1
    except (support_bundle.BundleError, OSError) as error:
        print(f'garage-audio support-bundle: {error}', file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else support_bundle.format_written(report))
    return 0


def _tune_json(text, what):
    """The JSON value of an option: the text itself if it starts like an object, otherwise a file."""
    try:
        if text.lstrip().startswith('{'):
            return json.loads(text)
        with open(text, encoding='utf-8') as stream:
            return json.load(stream)
    except (OSError, ValueError, RecursionError) as error:
        reason = error.strerror if isinstance(error, OSError) else 'not valid JSON'
        raise ValueError(f'{what}: {reason}') from None


def run_tune(args, host):
    from . import guided_tuning as tuning
    state = os.path.abspath(args.state_dir or os.environ.get('GARAGE_DASHBOARD_DATA_DIR') or 'state')
    try:
        if args.tune_command == 'start':
            target = None if args.target_curve is None else _tune_json(args.target_curve, '--target-curve')
            report = tuning.start_session(state, target, args.profile_name, args.measurement_level)
        elif args.tune_command == 'next':
            report = tuning.advance_step(state, None if args.input is None else _tune_json(args.input, '--input'))
        elif args.tune_command == 'ab':
            report = tuning.set_ab_slot(state, args.slot)
        elif args.tune_command == 'commit':
            report = tuning.commit_session(state, args.profile_name)
        else:
            report = {'status': tuning.get_status, 'rollback': tuning.rollback_session,
                      'cancel': tuning.cancel_session}[args.tune_command](state)
    except (tuning.GuidedTuningError, ValueError) as error:
        payload = error.payload() if isinstance(error, tuning.GuidedTuningError) else {
            'code': 'invalid_arguments', 'message': str(error), 'requirements': []}
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio tune {args.tune_command}: {payload['message']} [{payload['code']}]", file=sys.stderr)
            for text in payload['requirements']:
                print(f'  {text}', file=sys.stderr)
        return 2 if payload['code'] == 'invalid_arguments' else 1
    print(json.dumps(report, indent=2) if args.json else tuning.format_status(report))
    return 0


def run_bundle(args, host):
    from . import profile_bundles as bundles
    state = os.path.abspath(args.state_dir or os.environ.get('GARAGE_DASHBOARD_DATA_DIR') or 'state')
    action = args.bundle_command
    if action == 'export':
        report = bundles.export_bundle(state, args.name)
        if report['ok']:
            bundle = report.pop('bundle')
            written = bundles.write_bundle(bundle, args.output)
            report = {**report, **written, 'digest': bundle['digest']} if written['ok'] else written
    elif action == 'validate':
        report = bundles.validate_bundle(args.path)
    elif action == 'diff':
        report = bundles.diff_bundle(state, args.path)
    elif action == 'import':
        report = bundles.import_bundle(state, args.path, args.mode)
    else:
        report = bundles.rollback_import(state, args.backup_id)
    error = report.get('error')
    if args.json:
        print(json.dumps(report, indent=2))
    elif error:
        print(f"garage-audio bundle {action}: {error['message']} [{error['code']}]", file=sys.stderr)
        for item in error.get('details', {}).get('errors', ()):
            print(f"  {item['path'] or 'bundle'}: {item['message']} [{item['code']}]", file=sys.stderr)
        for text in error['requirements']:
            print(f'  {text}', file=sys.stderr)
    else:
        print(bundles.format_report(action, report), file=sys.stdout if report['ok'] else sys.stderr)
    codes = [error['code']] if error else [item['code'] for item in report.get('errors', ())]
    return 0 if report['ok'] else 2 if codes == ['invalid_arguments'] else 1


# Options of `routing add` that describe a rule: argument name and field of source_routing.
ROUTING_FIELDS = {'id': 'id', 'name': 'name', 'source': 'source', 'priority': 'priority', 'enabled': 'enabled',
                  'window_start': 'start_hhmm', 'window_end': 'end_hhmm', 'days': 'days', 'scene': 'scene_id',
                  'max_volume': 'max_volume_pct', 'default_volume': 'default_volume_pct',
                  'max_play_minutes': 'max_play_minutes', 'cut_only_trim_db': 'cut_only_trim_db', 'notes': 'notes'}


def _routing_options(args):
    return {field: getattr(args, name) for name, field in ROUTING_FIELDS.items()}


def run_routing(args, host):
    from . import source_routing as routing
    action = args.routing_action
    if action == 'add' and args.file is not None and any(v is not None for v in _routing_options(args).values()):
        args.usage_error('--file holds the whole rule; it takes no other rule option')
    state = os.path.abspath(getattr(args, 'state_dir', None) or os.environ.get('GARAGE_DASHBOARD_DATA_DIR') or 'state')
    try:
        report = routing.run_action(action, state, args)
    except (ValueError, LookupError, OSError) as error:
        payload = routing.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio routing {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2) if args.json else routing.format_report(action, report))
    return 0


def run_target(args, host):
    from . import target_curves as targets
    action = args.target_command
    state = os.path.abspath(args.state_dir or os.environ.get('GARAGE_DASHBOARD_DATA_DIR') or 'state')
    try:
        report = targets.run_action(action, state, args)
    except (targets.TargetCurveError, OSError) as error:
        payload = targets.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio target {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in targets.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else targets.format_report(action, report))
    return 0


def run_room_modes(args, host):
    from . import room_acoustics as acoustics
    action = args.room_modes_command
    try:
        report = acoustics.run_action(action, args)
    except acoustics.RoomAcousticsError as error:
        payload = acoustics.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio room-modes {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in acoustics.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else acoustics.format_report(action, report))
    return 0


def run_decay(args, host):
    from . import room_decay as decay
    action = args.decay_command
    try:
        report = decay.run_action(action, args)
    except decay.RoomDecayError as error:
        payload = decay.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio decay {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in decay.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else decay.format_report(action, report))
    return 0


def run_multisub(args, host):
    from . import multisub_optimizer as multisub
    action = args.multisub_command
    try:
        report = multisub.run_action(action, args)
    except multisub.MultisubError as error:
        payload = multisub.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio multisub {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in multisub.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else multisub.format_report(action, report))
    return 0 if report['ok'] else 1


def run_loudness(args, host):
    from . import loudness_planner as loudness
    action = args.loudness_command
    try:
        report = loudness.run_action(action, args)
    except loudness.LoudnessError as error:
        payload = loudness.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio loudness {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else loudness.format_report(action, report))
    return 0 if report['ok'] else 1


def run_sync(args, host):
    from . import zone_sync
    action = args.sync_command
    try:
        report = zone_sync.run_action(action, args)
    except zone_sync.ZoneSyncError as error:
        payload = zone_sync.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio sync {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in zone_sync.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else zone_sync.format_report(action, report))
    return 0 if report['ok'] else 1


def run_gain_staging(args, host):
    from . import gain_staging
    action = args.gain_staging_command
    try:
        report = gain_staging.run_action(action, args)
    except gain_staging.GainStagingError as error:
        payload = gain_staging.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio gain-staging {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in gain_staging.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else gain_staging.format_report(action, report))
    return 0 if report['ok'] else 1


def run_mic_check(args, host):
    from . import measurement_qa
    action = args.mic_check_command
    try:
        report = measurement_qa.run_action(action, args)
    except measurement_qa.MeasurementQAError as error:
        payload = measurement_qa.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio mic-check {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in measurement_qa.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else measurement_qa.format_report(action, report))
    return 0 if report['ok'] else 1


def run_limiter(args, host):
    from . import limiter_advisor
    action = args.limiter_command
    try:
        report = limiter_advisor.run_action(action, args)
    except limiter_advisor.LimiterAdvisorError as error:
        payload = limiter_advisor.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio limiter {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in limiter_advisor.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else limiter_advisor.format_report(action, report))
    return 0 if report['ok'] else 1


def run_treatment(args, host):
    from . import treatment_planner
    action = args.treatment_command
    try:
        report = treatment_planner.run_action(action, args)
    except treatment_planner.TreatmentPlannerError as error:
        payload = treatment_planner.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio treatment {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in treatment_planner.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else treatment_planner.format_report(action, report))
    return 0 if report['ok'] else 1


def run_lint_dsp(args, host):
    from . import dsp_linter
    action = args.lint_dsp_command
    try:
        report = dsp_linter.run_action(action, args)
    except dsp_linter.DspLinterError as error:
        payload = dsp_linter.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio lint-dsp {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in dsp_linter.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else dsp_linter.format_report(action, report))
    return 0 if report['ok'] else 1


def run_coverage(args, host):
    from . import coverage_advisor
    action = args.coverage_command
    try:
        report = coverage_advisor.run_action(action, args)
    except coverage_advisor.CoverageAdvisorError as error:
        payload = coverage_advisor.error_payload(error)
        if args.json:
            print(json.dumps({'ok': False, 'error': payload}, indent=2))
        else:
            print(f"garage-audio coverage {action}: {payload['message']} [{payload['code']}]", file=sys.stderr)
        return 1 if payload['code'] in coverage_advisor.RUNTIME_CODES else 2
    print(json.dumps(report, indent=2) if args.json else coverage_advisor.format_report(action, report))
    return 0 if report['ok'] else 1


class AdvisorInputError(ValueError):
    """A refusal of the input file of an advisor with a stable ``code``."""

    def __init__(self, message, code):
        super().__init__(message)
        self.message = message
        self.code = code


MAX_ADVISOR_INPUT_BYTES = 1024 * 1024
ADVISOR_RUNTIME_CODES = frozenset({'file_unreadable', 'invalid_file'})
PHASE_SAFETY_NOTE = ('Advice only: nothing was applied, played or recorded. Never fill a cancellation with an EQ '
                     'boost, and measure again before keeping a change.')


def _read_advisor_input(args):
    """The JSON value in the one input file, a regular file of limited size, or on the standard input for ``-``."""
    from .target_curves import TargetCurveError, read_json_file
    if (args.input_file is None) == (args.input is None):
        raise AdvisorInputError('INPUT: give one file, either as INPUT or with --input; - is the standard input',
                                'missing_parameter')
    path = args.input if args.input_file is None else args.input_file
    if path != '-':
        try:
            return read_json_file(path, 'INPUT', MAX_ADVISOR_INPUT_BYTES)
        except TargetCurveError as error:
            raise AdvisorInputError(str(error), error.code) from None
    try:
        data = sys.stdin.buffer.read(MAX_ADVISOR_INPUT_BYTES + 1)
    except OSError as error:
        raise AdvisorInputError(f'INPUT: {error.strerror or "cannot be read"}', 'file_unreadable') from None
    if len(data) > MAX_ADVISOR_INPUT_BYTES:
        raise AdvisorInputError(f'INPUT: larger than {MAX_ADVISOR_INPUT_BYTES} bytes', 'invalid_file')
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise AdvisorInputError('INPUT: not valid JSON', 'invalid_file') from None


def _printable(text):
    """The text on one line. A name from the input file must not control the terminal or stop the output."""
    return ''.join(char if char.isprintable() else char.encode('unicode_escape').decode() for char in text)


def _run_advisor(group, action, call, format_report, args, refusals=(), passed='ok',
                 runtime_codes=ADVISOR_RUNTIME_CODES):
    """Read the input, print what ``call`` makes of it and return the exit status.

    ``passed`` names the field of the report that decides between 0 and 1. A refusal gives 1 for a code in
    ``runtime_codes`` and 2 for any other.
    """
    try:
        report = call(_read_advisor_input(args))
    except (AdvisorInputError, *refusals) as error:
        if args.json:
            print(json.dumps({'ok': False, 'error': {'code': error.code, 'message': error.message}}, indent=2))
        else:
            print(f'garage-audio {group} {action}: {_printable(error.message)} [{error.code}]', file=sys.stderr)
        return 1 if error.code in runtime_codes else 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print('\n'.join(_printable(line) for line in format_report(action, report)))
    return 0 if report.get(passed, True) else 1  # the analyses of imaging_advisor have no ok: they cannot fail


def _advice_lines(report):
    """The violations, warnings, recommendations and notes, where the report has them."""
    yield from (f'Violation: {text}' for text in report.get('violations', ()))
    yield from (f'Warning: {text}' for text in report.get('warnings', ()))
    if report.get('recommendations'):
        yield 'Recommended:'
        yield from (f'  - {text}' for text in report['recommendations'])
    yield from (f'Note: {text}' for text in report.get('notes', ()))


def _format_imaging(action, report):
    from .imaging_advisor import SAFETY_RULE
    if action == 'reflections':
        yield 'First reflections, by delay after and level against the direct sound; * is worth treating'
        for item in report['reflections']:
            level = 'absorbed' if item['fully_absorbed'] else f"{item['relative_level_db']:+.1f} dB"
            null = '' if item['f_null_1_hz'] is None else f", first null {item['f_null_1_hz']:.0f} Hz"
            yield (f"{'*' if item['prioritized'] else ' '} {item['speaker']} speaker, "
                   f"{item['surface'].replace('_', ' ')}: {item['delay_ms']:.2f} ms, {level}{null}, "
                   f"{item['haas_zone']}")
        for item in report['prioritized']:
            yield f"{item['rank']}. {item['speaker']} speaker, {item['surface'].replace('_', ' ')}:"
            yield from (f'  - {text}' for text in item['recommendations'])
    elif action == 'symmetry':
        paths, centre = report['direct_paths_m'], report['phantom_center']
        yield (f"Direct paths: left {paths['left']:.2f} m, right {paths['right']:.2f} m; "
               f"stereo angle {report['stereo_angle_deg']:.0f} degrees")
        yield f"Left minus right: arrival {report['itd_ms']:+.2f} ms, level {report['ild_db']:+.1f} dB"
        yield f"Side wall reflections: {report['delta_t_sidewall_diff_ms']:+.2f} ms apart"
        yield f"Phantom centre: {centre['shift_direction']}, shift {centre['severity']}"
    else:
        yield from (f"  {'pass' if check['ok'] else 'fail':<8} {name}" for name, check in report['checks'].items())
    yield from _advice_lines(report)
    yield 'Verdict: ' + (('PASS' if report['ok'] else 'FAIL') if action == 'audit' else report['verdict'])
    yield SAFETY_RULE


def run_imaging(args, host):
    from . import imaging_advisor
    action = args.imaging_command
    call = {'reflections': imaging_advisor.analyze_early_reflections,
            'symmetry': imaging_advisor.evaluate_stereo_symmetry, 'audit': imaging_advisor.audit_imaging_plan}[action]
    return _run_advisor('imaging', action, call, _format_imaging, args, (imaging_advisor.ImagingAdvisorError,))


def _format_summation(report):
    names, best = report['channels'], report['recommended']
    yield (f"Sum of {names['a']} and {names['b']} at {report['reference_hz']:g} Hz: "
           f"{report['sum_at_crossover_db']:+.1f} dB, {report['null_depth_db']:.1f} dB below an in-phase sum, "
           f"{report['phase_difference_deg']:+.0f} degrees apart")
    if best['change_needed']:
        yield (f"With the recommended change: {best['sum_at_crossover_db']:+.1f} dB, "
               f"{best['null_depth_db']:.1f} dB below an in-phase sum")


def _format_group_delay(report):
    result = report['group_delay']
    if result:
        for name in ('peak', 'worst'):
            row = result[name]
            yield (f"{'Highest group delay' if name == 'peak' else 'Closest to or most above the threshold'}: "
                   f"{row['group_delay_ms']:.2f} ms at {row['freq_hz']:g} Hz (threshold {row['threshold_ms']:.2f} ms)")
        yield from (f"Audible from {item['from_hz']:g} to {item['to_hz']:g} Hz" for item in result['audible_ranges'])
    yield from (f"Dip of {dip['depth_db']:.1f} dB at {dip['freq_hz']:g} Hz: {dip['classification']}, {dip['reason']}"
                for dip in report['measured_dips'] or ())


def _format_phase(action, report):
    if 'errors' in report:
        yield from (f'Error: {text}' for text in report['errors'])
    elif action != 'audit':
        yield from {'summation': _format_summation, 'group-delay': _format_group_delay}[action](report)
    yield from _advice_lines(report)
    yield 'Verdict: ' + (report['verdict'] if 'verdict' in report else 'PASS' if report['ok'] else 'FAIL')
    yield PHASE_SAFETY_NOTE


def run_phase(args, host):
    from . import phase_advisor
    action = args.phase_command
    call = {'summation': phase_advisor.evaluate_polarity_and_summation,
            'group-delay': phase_advisor.analyze_group_delay, 'audit': phase_advisor.audit_phase_plan}[action]
    return _run_advisor('phase', action, call, _format_phase, args)


def _profile_value(value):
    if value is None:
        return 'not stated'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, float):
        return f'{value:g}'
    if isinstance(value, dict):
        return ', '.join(f'{name} {item:g}' for name, item in value.items()) or 'none'
    if isinstance(value, list):
        bands = [f"{band['gain_db']:+g} dB at {band['freq_hz']:g} Hz (Q {band['q']:g})" for band in value]
        return ', '.join(bands) or 'none'
    return value


def _format_profile_diff(action, report):
    def change(field, before, after):
        return f'{field}: {_profile_value(before)} -> {_profile_value(after)}'

    if action == 'diff':
        yield f"Changed fields: {len(report['changed_fields'])}"
        yield from ('  ' + change(field, report['inputs']['before'][field], report['inputs']['after'][field])
                    for field in report['changed_fields'])
    elif action == 'plan':
        for step in report['steps']:
            yield f"{step['step']}. {step['action']}{'' if step['required'] else ' (not needed here)'}. {step['why']}"
            yield from (f"   {item['order']}) {change(item['field'], item['before'], item['after'])}. "
                        f"{item['instruction']}" for item in step['changes'])
        if report['blocked']:
            yield 'Blocked: there are no steps until every violation is fixed'
    yield from (f"  {check['status']:<8} {check['name']}" for check in report['checks'])
    yield from _advice_lines(report)
    if action == 'audit':
        yield f"Migration verdict from the inputs: {report['recomputed_migration_verdict'] or 'not known'}"
        yield f"Status: {report['status'].upper()}"
    else:
        name = 'verdict' if action == 'plan' else 'status'
        yield f"{name.capitalize()}: {report[name].upper()} ({report['migration_verdict']})"
    yield report['safety_note']


def run_profile_diff(args, host):
    from . import profile_diff_advisor
    action = args.profile_diff_command
    call = {'diff': profile_diff_advisor.diff_audio_profiles, 'plan': profile_diff_advisor.plan_safe_migration,
            'audit': profile_diff_advisor.audit_profile_diff}[action]
    return _run_advisor('profile-diff', action, call, _format_profile_diff, args,
                        (profile_diff_advisor.ProfileDiffAdvisorError,))


def _advisor_arguments(value, allowed, required, refusal):
    """The arguments in an input object. null stands for a value that is not given; an unknown name is refused."""
    if not isinstance(value, dict):
        raise refusal('INPUT: must be a JSON object')
    if any(name not in allowed for name in value):
        raise refusal(f"INPUT: has an unknown field; allowed: {', '.join(allowed)}", 'unknown_field')
    given = {name: item for name, item in value.items() if item is not None}
    for name in required:
        if name not in given:
            raise refusal(f'INPUT: {name} is missing', 'missing_field')
    return given


def _plan_to_audit(value):
    """The plan in an object with only ``plan``, or else the value itself. The audit judges whatever it is."""
    return value['plan'] if isinstance(value, dict) and set(value) == {'plan'} else value


def _check_lines(report):
    yield from (f"  {check['status']:<8} {check['name']}" for check in report['checks'])


def _budget_figures(totals, starting, drop):
    yield (f"Running load: {totals['continuous_watts']:.0f} W, {totals['running_amps']:.1f} A, "
           f"{totals['breaker_load_pct']:.0f} % of the breaker; "
           f"{totals['continuous_headroom_amps']:+.1f} A to the 80 % limit")
    yield (f"Worst start: {starting['worst_load']}, {starting['worst_start_amps']:.1f} A, "
           f"{starting['breaker_multiple']:.1f} times the breaker rating")
    yield (f"Voltage drop: {drop['running_pct']:.1f} % running, {drop['start_pct']:.1f} % at the worst start "
           f"({drop['length_m']:g} m of AWG {drop['wire_awg']})")


def _format_power(action, report):
    if action == 'budget':
        circuit = report['circuit']
        yield f"Circuit: {circuit['breaker_amps']:g} A at {circuit['voltage_v']:g} V"
        yield from _budget_figures(report['totals'], report['starting'], report['voltage_drop'])
        yield 'Switch on in this order, and off in the reverse order:'
        yield from (f"  {step['step']}. {step['load']}{'' if step['quantity'] == 1 else ' x ' + str(step['quantity'])}"
                    for step in report['power_on_sequence'])
    elif action == 'ground-loop':
        yield f"Symptom: {report['assessment']['symptom']}"
        yield 'Likely causes:' if report['causes'] else 'Likely causes: none found'
        yield from (f"  {cause['rank']}. {cause['cause']} ({cause['likelihood']}): {cause['explanation']}"
                    for cause in report['causes'][:3])
        yield from (f"Proposed fix {fix['index'] + 1}: {fix['status'].replace('_', ' ')}"
                    for fix in report['screened_fixes'])
    else:
        yield from _check_lines(report)
        result = report['recalculated']
        if result and result['kind'] == 'circuit_budget':
            yield from _budget_figures(result['totals'], result['starting'], result['voltage_drop'])
        elif result:
            yield f"Most likely cause: {result['assessment']['most_likely'] or 'none found'}"
        yield f"Verdict from the inputs: {result['verdict'].upper() if result else 'not known'}"
    yield from _advice_lines(report)
    yield f"Verdict: {report['verdict'].upper()}"
    yield report['safety_note']


def run_power(args, host):
    from . import power_grounding_advisor as advisor

    def call(value):
        if args.power_command == 'audit':
            return advisor.audit_power_plan(_plan_to_audit(value))
        function, fields = {'budget': (advisor.evaluate_circuit_budget, advisor.BUDGET_FIELDS),
                            'ground-loop': (advisor.diagnose_ground_loop, advisor.GROUND_LOOP_FIELDS)}[
                                args.power_command]
        return function(**_advisor_arguments(value, fields, fields[:1], advisor.PowerGroundingError))

    return _run_advisor('power', args.power_command, call, _format_power, args, (advisor.PowerGroundingError,), 'safe')


def _format_noise_floor(action, report):
    if action == 'floor':
        yield (f"Background noise: {report['ambient_dba']:.1f} dBA"
               + (' (typical estimate)' if report['ambient_is_estimate'] else ''))
        if report['nc']['label']:
            yield f"Noise criterion: {report['nc']['label']}"
        yield (f"With music at {report['target_listening_dba']:g} dBA: {report['combined_leq_dba']:.1f} dBA, "
               f"{report['dose_pct']:.1f} % of the daily noise dose in {report['session_minutes']:g} minutes")
        yield f"Playback time left after that: {report['remaining_playback_minutes']:.0f} minutes"
    elif action == 'exposure':
        yield from (f"  {item['label']}: {item['minutes']:g} minutes at {item['level_dba']:.1f} dBA"
                    + (f", {item['protected_level_dba']:.1f} dBA behind the protection"
                       if item['protection_derated_db'] else '') + f", dose {item['protected_dose_pct']:.1f} %"
                    for item in report['segments'])
        yield (f"Daily noise dose: {report['dose_pct']:.1f} % without protection, {report['protected_dose_pct']:.1f} % "
               'with the stated protection')
        yield f"Time left at {report['target_spl_dba']:g} dBA: {report['remaining_safe_minutes']:.0f} minutes"
    else:
        yield from _check_lines(report)
        yield f"Status from the inputs: {(report['recomputed_status'] or 'not known').upper()}"
    if action != 'audit':
        if report['pause_music_recommended']:
            yield 'Pause the music'
        elif report['recommended_trim_db']:
            yield f"Recommended trim: {report['recommended_trim_db']:g} dB"
    yield from _advice_lines(report)
    yield f"Status: {report['status'].upper()}"
    yield report['safety_note']


def run_noise_floor(args, host):
    from . import noise_floor_advisor
    action = args.noise_floor_command
    call = {'floor': noise_floor_advisor.evaluate_noise_floor, 'exposure': noise_floor_advisor.compute_session_exposure,
            'audit': noise_floor_advisor.audit_noise_plan}[action]
    return _run_advisor('noise-floor', action, call, _format_noise_floor, args,
                        (noise_floor_advisor.NoiseFloorAdvisorError,))


def _enclosure_figures(design):
    tuning = '' if design['fb_hz'] is None else f", tuned to {design['fb_hz']:g} Hz"
    yield f"Cabinet: {design['alignment']}, {design['vb_liters']:.1f} liters{tuning}, f3 {design['f3_hz']:.1f} Hz"
    if design['port_velocity_mps'] is not None:
        yield f"Air in the port: {design['port_velocity_mps']:.1f} m/s"
    if design['subsonic_hpf_hz'] is not None:
        yield f"Subsonic high-pass filter: {design['subsonic_hpf_hz']:g} Hz"
    yield f"Highest safe power: {design['max_safe_power_watts']:g} W, for {design['max_spl_db']:.1f} dB at 1 m"


def _format_enclosure(action, report):
    if action == 'design':
        yield f"Driver: {report['driver'].get('name') or report['inputs']['preset'] or 'custom'}"
        yield from _enclosure_figures(report)
        port, cabinet = report['port'], report['cabinet']
        if port:
            opening = (f"{port['port_diameter_mm']:g} mm wide" if port['shape'] == 'circular' else
                       f"{port['port_width_mm']:g} x {port['port_height_mm']:g} mm")
            yield f"Port: {port['port_count']} x {port['shape']}, {opening}, {port['length_mm']:.0f} mm long"
        yield (f"Inside: {cabinet['width_mm']:.0f} x {cabinet['height_mm']:.0f} x {cabinet['depth_mm']:.0f} mm "
               '(width x height x depth)')
        yield (f"Cone excursion: {report['excursion']['peak_mm']:.1f} of {report['excursion']['xmax_mm']:g} mm at "
               f"{report['power']['input_power_watts']:g} W")
    elif action == 'compare':
        yield f"Ranking for {report['goal']}:"
        for row in sorted(report['candidates'], key=lambda row: row['rank']):
            yield (f"  {row['rank']}. {row['name']}: {row['verdict'].upper()}, {row['alignment']}, "
                   f"{row['vb_liters']:.1f} liters, f3 {row['f3_hz']:.1f} Hz, {row['max_spl_db']:.1f} dB at "
                   f"{row['max_safe_power_watts']:g} W")
            yield from (f'     Violation: {text}' for text in row['violations'])
            yield from (f'     Warning: {text}' for text in row['warnings'])
    else:
        yield from _check_lines(report)
        if report['recalculated']:
            yield from _enclosure_figures(report['recalculated'])
    yield from _advice_lines(report)
    yield (f"Best safe candidate: {report['best'] or 'none'}" if action == 'compare'
           else f"Verdict: {report['verdict'].upper()}")
    yield report['safety_note']


def run_enclosure(args, host):
    from . import enclosure_advisor as advisor

    def call(value):
        if args.enclosure_command == 'audit':
            return advisor.audit_enclosure_plan(_plan_to_audit(value))
        function, fields, required = {
            'design': (advisor.design_enclosure, advisor.PLAN_FIELDS, ()),
            'compare': (advisor.compare_enclosures, ('candidates', 'goal'), ('candidates',))}[args.enclosure_command]
        return function(**_advisor_arguments(value, fields, required, advisor.EnclosureAdvisorError))

    return _run_advisor('enclosure', args.enclosure_command, call, _format_enclosure, args,
                        (advisor.EnclosureAdvisorError,), 'safe')


def _format_bom_chain(report):
    yield (f"Topology: {report['topology']}, needs {report['required_channels']} channels; the DAC has "
           f"{report['dac_channels']}, the amplifiers have {report['amp_channels']}")
    for row in report['speakers']:
        if row['amp_name'] is None:
            yield f"  {row['name']} ({row['role']}): no amplifier channel"
        else:
            yield (f"  {row['name']} ({row['role']}): {row['nominal_ohm']:g} ohm on {row['amp_name']}, "
                   f"{row['amp_watts']:.0f} W, cable loss {-row['cable_loss_db']:.2f} dB")
    for row in report['tweeter_protection']['tweeters']:
        yield (f"  Protection capacitor for {row['name']}: about {row['recommended_cap_uf']:.1f} uF, first-order "
               f"corner at {report['tweeter_protection']['f_protect_hz']:g} Hz")
    spl = report['spl']
    yield (f"Highest level: {spl['system_max_spl_db']:.1f} dB at {spl['distance_m']:g} m, limited by the role "
           f"{spl['limiting_role']}")
    yield f"Compatible: {'yes' if report['compatible'] else 'no'}"


def _format_bom_budget(report):
    delta = report['budget_delta_usd']
    yield f"Budget: {report['budget_usd']:.2f} USD for {report['topology']}"
    yield (f"Total cost: {report['total_cost_usd']:.2f} USD, {abs(delta):.2f} USD "
           f"{'over' if delta > 0 else 'under'} the budget")
    yield from (f"  {name.replace('_', ' ')}: {part['cost_usd']:.2f} USD, {part['percent_of_total']:.0f} %"
                for name, part in report['categories'].items() if part['items'])
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _format_bom(action, report):
    if action == 'audit':
        yield from _check_lines(report)
        yield f"Status from the inputs: {(report['recomputed_status'] or 'not known').upper()}"
    else:
        yield from {'chain': _format_bom_chain, 'budget': _format_bom_budget}[action](report)
    yield from _advice_lines(report)
    yield f"Status: {report['status'].upper()}"
    yield report['safety_note']


def run_bom(args, host):
    from . import bom_advisor
    action = args.bom_command
    call = {'chain': bom_advisor.validate_signal_chain, 'budget': bom_advisor.evaluate_bom_budget,
            'audit': lambda value: bom_advisor.audit_bom_plan(_plan_to_audit(value))}[action]
    return _run_advisor('bom', action, call, _format_bom, args, (bom_advisor.BomAdvisorError,))


DSP_LINTER_OPTIONS = ('sample_rate_hz', 'speaker_mode', 'tweeter_channels', 'tweeter_hpf_floor_hz',
                      'ported_sub_channels', 'port_tuning_hz', 'max_gain_db')


def run_dsp_linter(args, host):
    from . import dsp_linter
    action = args.dsp_linter_command

    def call(value):
        function, required, optional = {
            'check': (dsp_linter.lint_dsp_config, ('config',), DSP_LINTER_OPTIONS),
            'response': (dsp_linter.analyze_chain_response, ('config',), ('sample_rate_hz', 'frequencies_hz')),
            'diff': (dsp_linter.diff_dsp_configs, ('before_config', 'after_config'), DSP_LINTER_OPTIONS)}[action]
        # What is inside a configuration, even one that is not an object, is for the linter to judge.
        return function(**_advisor_arguments(value, required + optional, required, dsp_linter.DspLinterError))

    return _run_advisor('dsp-linter', action, call,
                        lambda name, report: dsp_linter.format_report(name, report).split('\n'), args,
                        (dsp_linter.DspLinterError,), runtime_codes=dsp_linter.RUNTIME_CODES)


def _format_level_match(report):
    unit = 'LUFS' if report['metric'] == 'lufs' else 'dB SPL'
    yield f"Target level: {report['target_level_db']:g} {unit}, that of the quietest configuration"
    yield from (f"  {row['id']} ({row['label']}): {row['measured_level_db']:g} {unit}, trim {row['trim_db']:g} dB"
                for row in report['configs'])


def _format_listening_plan(report):
    """The plan without the schedule and the seed: the listener may see this text, and both reveal the answers."""
    numbers, session, worksheet = report['statistics'], report['session'], report['worksheet']
    yield f"Test: {report['test_type']}, {numbers['trials']} trials"
    if numbers['k_critical'] is None:
        yield f"No score is significant at alpha {numbers['alpha']:g}"
    else:
        what = 'preferences for the same one' if report['test_type'] == 'ab_preference' else 'right answers'
        yield (f"Significant from {numbers['k_critical']} {what} (p = {numbers['p_at_k_critical']:.4g}, alpha "
               f"{numbers['alpha']:g})")
    yield (f"Power: {numbers['power']:.2f} at an accuracy of {numbers['expected_accuracy']:g}; the target is "
           f"{numbers['target_power']:g}")
    if numbers['recommended_trials'] is not None:
        yield f"Fewest trials for the target: {numbers['recommended_trials']}"
    yield (f"Session: {session['total_minutes']:.0f} minutes at {session['listening_spl_dba']:g} dBA, "
           f"{100 * session['niosh_dose']:.1f} % of the daily noise dose")
    if report['level_match']:
        yield from _format_level_match(report['level_match'])
    yield f"Worksheet: {len(worksheet)} times \"{worksheet[0]['prompt']}\" ({' / '.join(worksheet[0]['choices'])})"
    yield 'The answer key is only in the output of --json; keep it from the listener'


def _format_listening_evaluation(report):
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"
    yield (f"Test: {report['test_type']}, {report['counted_trials']} counted trials"
           + (f", {report['ties']} ties" if report['ties'] else ''))
    yield f"p-value: {report['p_value']:.4g} (alpha {report['alpha']:g})"
    if report['proportion'] is not None:
        interval = report['wilson_ci_95']
        yield (f"{'Preferred A' if report['test_type'] == 'ab_preference' else 'Right answers'}: "
               f"{100 * report['proportion']:.1f} %, 95 % interval {100 * interval['low']:.1f} to "
               f"{100 * interval['high']:.1f} %; chance is {100 * report['chance_probability']:.1f} %")


def _format_listening_test(action, report):
    from .listening_test_advisor import SAFETY_RULE
    yield from {'level-match': _format_level_match, 'plan': _format_listening_plan,
                'evaluate': _format_listening_evaluation, 'audit': _check_lines}[action](report)
    yield from _advice_lines(report)
    if report.get('recommendation'):  # an evaluation has one text instead of a list
        yield f"Recommended: {report['recommendation']}"
    yield f"Status: {report['status'].upper()}"
    yield report.get('safety_note') or SAFETY_RULE


def run_listening_test(args, host):
    from . import listening_test_advisor as advisor
    action = args.listening_test_command

    def call(value):
        if action == 'audit':
            return advisor.audit_listening_test(_plan_to_audit(value))
        function, fields, required = {
            'level-match': (advisor.compute_level_match, ('configs', 'tolerance_db', 'max_cut_db'), ('configs',)),
            'plan': (advisor.plan_listening_test,
                     ('test_type', 'trials', 'alpha', 'target_power', 'expected_accuracy', 'seed',
                      'listening_spl_dba', 'clip_seconds', 'rest_seconds', 'configs'), ()),
            'evaluate': (advisor.evaluate_listening_results,
                         ('test_type', 'trials', 'correct', 'prefer_a', 'prefer_b', 'alpha'), ('trials',))}[action]
        return function(**_advisor_arguments(value, fields, required, advisor.ListeningTestAdvisorError))

    return _run_advisor('listening-test', action, call, _format_listening_test, args,
                        (advisor.ListeningTestAdvisorError,))


DRIFT_METRICS = {'spl_db': ('Reference level', 'dB'), 'thd_pct': ('Distortion', '%'),
                 'noise_floor_dbfs': ('Noise floor', 'dBFS'), 'channel_balance_db': ('Channel balance', 'dB'),
                 'crossover_phase_shift_deg': ('Crossover phase', 'degrees'),
                 'usb_xruns_per_hour': ('USB xruns', 'per hour')}


def _format_drift(report):
    for name, row in report['metrics'].items():
        label, unit = DRIFT_METRICS[name]
        if row['compared']:
            yield (f"  {label}: {row['baseline']:g} to {row['current']:g} {unit}, {row['delta']:+g}: "
                   f"{row['severity'].replace('_', ' ')}")
        else:
            yield f'  {label}: not compared'
    if report['likely_causes']:
        yield 'Likely causes:'
        yield from (f'  - {text}' for text in report['likely_causes'])
    if report['inspection_checklist']:
        yield 'Inspect in this order:'
        yield from (f"  {step['priority']}. {'(power off) ' if step['power_off'] else ''}{step['action']}"
                    for step in report['inspection_checklist'])
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _format_schedule(report):
    yield f"Environment: {report['inputs']['environment_class'].replace('_', ' ')}"
    for state in ('due_now', 'due_soon', 'up_to_date'):
        for row in report[state]:
            done = 'no record' if row['days_since'] is None else f"{row['days_since']:g} days ago"
            yield (f"  {row['priority']}. {row['task'].replace('_', ' ')}{' (safety)' if row['safety'] else ''}: "
                   f"{state.replace('_', ' ')}, {done}, every {row['interval_days']:g} days")
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _recomputed_verdict(report):
    return f"Verdict from the inputs: {(report['recomputed_verdict'] or 'not known').replace('_', ' ')}"


def _format_maintenance(action, report):
    if action == 'audit':
        yield from _check_lines(report)
        yield _recomputed_verdict(report)
    else:
        yield from {'drift': _format_drift, 'schedule': _format_schedule}[action](report)
    yield from _advice_lines(report)
    yield f"Status: {report['status'].upper()}"
    yield report['safety_note']


def run_maintenance(args, host):
    from . import maintenance_advisor
    action = args.maintenance_command
    call = {'drift': maintenance_advisor.assess_acoustic_drift,
            'schedule': maintenance_advisor.plan_maintenance_schedule,
            'audit': lambda value: maintenance_advisor.audit_maintenance_plan(_plan_to_audit(value))}[action]
    return _run_advisor('maintenance', action, call, _format_maintenance, args,
                        (maintenance_advisor.MaintenanceAdvisorError,))


def _format_heat_load(report):
    yield f"Heat: {report['total_heat_w']:.1f} W in a room of {report['ambient_c']:.1f} C"
    yield from (f"  {row['name'] or row['kind']}{'' if row['count'] == 1 else ' x ' + str(row['count'])}: "
                f"{row['heat_w']:.1f} W" + (' (measured)' if row['method'] == 'measured' else '')
                for row in report['devices'])
    if report['passive_capacity_w'] is not None:
        yield f"The closed cabinet loses up to {report['passive_capacity_w']:.1f} W"
    if report['heat_density_w_per_l'] is not None:
        yield f"Heat density: {report['heat_density_w_per_l']:.2f} W per liter"
    yield f"Cooling needed: {report['cooling_needed']}"
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _format_ventilation(report):
    inputs = report['inputs']
    yield f"Heat: {report['total_heat_w']:.1f} W in a room of {report['ambient_c']:.1f} C"
    yield (f"Ventilation: {inputs['intake_exhaust_layout'].replace('_', ' ')}, filter "
           f"{inputs['dust_filter_class'].replace('_', ' ')}")
    if report['required_cfm'] is not None:
        yield (f"Airflow needed: {report['required_cfm']:.1f} CFM ({report['required_m3_per_hr']:.1f} m3/h), "
               f"{report['required_free_air_cfm']:.1f} CFM in free air before the filter")
    yield ('Airflow planned: ' + ('not known' if report['effective_cfm'] is None else
                                  f"{report['effective_cfm']:.1f} CFM behind the filter"))
    yield ('Temperature inside: ' + ('not known' if report['internal_c'] is None else f"{report['internal_c']:.1f} C")
           + f", target {report['target_max_internal_c']:g} C")
    if report['fan_noise_dba'] is not None:
        yield f"Fan noise: {report['fan_noise_dba']:.1f} dBA at 1 m"
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _format_rack_thermal(action, report):
    if action == 'audit':
        yield from _check_lines(report)
        yield _recomputed_verdict(report)
    else:
        yield from {'heat-load': _format_heat_load, 'ventilation': _format_ventilation}[action](report)
    yield from _advice_lines(report)
    yield f"Status: {report['status'].upper()}"
    yield report['safety_note']


def run_rack_thermal(args, host):
    from . import rack_thermal_advisor
    action = args.rack_thermal_command
    call = {'heat-load': rack_thermal_advisor.evaluate_rack_heat_load,
            'ventilation': rack_thermal_advisor.plan_cabinet_ventilation,
            'audit': lambda value: rack_thermal_advisor.audit_rack_thermal_plan(_plan_to_audit(value))}[action]
    return _run_advisor('rack-thermal', action, call, _format_rack_thermal, args,
                        (rack_thermal_advisor.RackThermalAdvisorError,))


def _tuning_lines(report):
    """The room modes and the port tuning, where the input gave them."""
    yield from (f"  Room mode: {row['reference_hz']:g} Hz moves to {row['shifted_hz']:.1f} Hz"
                for row in report['room_modes'] or ())
    if report['port_tuning']:
        yield (f"  Port tuning: {report['port_tuning']['reference_hz']:g} Hz moves to "
               f"{report['port_tuning']['shifted_hz']:.1f} Hz")


def _format_air(report):
    yield (f"Speed of sound: {report['current']['speed_of_sound_mps']:.1f} m/s, "
           f"{report['speed_of_sound_shift_pct']:+.2f} % from the baseline of "
           f"{report['baseline']['speed_of_sound_mps']:.1f} m/s")
    yield from _tuning_lines(report)
    yield f"Absorption over {report['inputs']['distance_m']:g} m, and the change from the baseline:"
    yield from (f"  {row['frequency_hz']} Hz: {row['current_total_db']:.2f} dB, {row['delta_total_db']:+.2f} dB"
                for row in report['absorption'])


def _climate_figures(climate):
    yield f"Power on allowed: {'yes' if climate['power_on_allowed'] else 'no'}"
    yield f"Dew point: {climate['dew_point_c']:.1f} C, margin {climate['dew_point_margin_c']:.1f} C"
    yield f"Recommended trim: {climate['recommended_trim_db']:g} dB"
    if climate['warm_up_minutes']:
        yield f"Warm-up: {climate['warm_up_minutes']:g} minutes"


def _format_climate(report):
    inputs, air = report['inputs'], report['air_acoustics']
    yield f"Climate: {inputs['ambient_temp_c']:g} C at {inputs['relative_humidity_pct']:g} % relative humidity"
    yield from _climate_figures(report)
    yield (f"Speed of sound: {air['current']['speed_of_sound_mps']:.1f} m/s, {air['speed_of_sound_shift_pct']:+.2f} % "
           'from the baseline')
    yield f"Inspect and clean every {report['inspection_interval_days']} days"


def _format_seasons(report):
    first, second = report['compared']
    for name in report['compared']:
        yield f'{name.capitalize()}:'
        yield from (f'  {line}' for line in _climate_figures(report['seasons'][name]))
    yield f"Speed of sound: {report['speed_of_sound_shift_pct']:+.2f} % from {first} to {second}"
    yield from _tuning_lines(report)
    yield from (f'Seasonal profile: {text}' for text in report['seasonal_profile']['reasons'])


def _format_environment(action, report):
    if action == 'audit':
        yield from _check_lines(report)
        yield f"Status from the inputs: {(report['recomputed_status'] or 'not known').upper()}"
        if report['audited_kind'] == 'environment':  # the audit confirms no other kind for a power-on
            yield f"Power on allowed: {'yes' if report['power_on_allowed'] else 'no'}"
    else:
        yield from {'air': _format_air, 'evaluate': _format_climate, 'seasons': _format_seasons}[action](report)
    yield from _advice_lines(report)
    yield f"Status: {report['status'].upper()}"
    yield report['safety_note']


def run_environment(args, host):
    from . import environment_advisor
    action = args.environment_command
    call = {'air': environment_advisor.compute_air_acoustics, 'evaluate': environment_advisor.evaluate_environment,
            'seasons': environment_advisor.compare_seasons,
            'audit': lambda value: environment_advisor.audit_environment_plan(_plan_to_audit(value))}[action]
    return _run_advisor('environment', action, call, _format_environment, args,
                        (environment_advisor.EnvironmentAdvisorError,))


def _format_speaker_run(report):
    inputs = report['inputs']
    yield (f"Run: {report['length_m']:.2f} m ({report['length_ft']:.1f} ft) one way of {inputs['awg']} AWG "
           f"{'copper-clad aluminum' if inputs['conductor'] == 'cca' else inputs['conductor']}, "
           f"{inputs['routing'].replace('_', ' ')}, jacket rating {inputs['jacket_rating']}")
    yield f"Cable resistance: {report['round_trip_resistance_ohm']:.3f} ohm there and back"
    yield f"Loss: {report['loss_db_nominal']:.2f} dB at the nominal {inputs['nominal_impedance_ohm']:g} ohm"
    if report['loss_db_min'] is not None:
        yield f"Loss: {report['loss_db_min']:.2f} dB at the minimum {inputs['min_impedance_ohm']:g} ohm"
    yield (f"Damping factor: {report['damping_factor_speaker']:.1f} at the speaker, "
           f"{report['damping_factor_amp']:g} at the amplifier")
    yield (f"Power lost in the cable: {report['cable_loss_pct']:.1f} %"
           + ('' if report['cable_loss_w'] is None else f", {report['cable_loss_w']:.2f} W"))
    yield (f"Recommended gauge: {report['recommended_copper_awg']} AWG copper or thicker"
           + ('' if report['recommended_awg_meets_limits'] else ', but even that is too thin for this run'))
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _format_interconnect(report):
    inputs = report['inputs']
    yield (f"Run: {report['length_m']:.2f} m ({report['length_ft']:.1f} ft) of {inputs['topology'].replace('_', ' ')}, "
           f"AC wiring alongside: {inputs['parallel_ac_exposure'].replace('_', ' ')}")
    yield (f"Cable capacitance: {report['total_capacitance_pf']:.0f} pF with "
           f"{report['effective_resistance_ohm']:.0f} ohm, corner at {report['corner_hz']:.0f} Hz")
    yield f"Treble loss: {report['attenuation_20khz_db']:.2f} dB at 20 kHz"
    yield f"Hum risk: {report['hum_risk']}"
    yield f"Verdict: {report['verdict'].replace('_', ' ')}"


def _format_cabling(action, report):
    if action == 'audit':
        yield from _check_lines(report)
        yield _recomputed_verdict(report)
    else:
        yield from {'speaker-run': _format_speaker_run, 'interconnect': _format_interconnect}[action](report)
    yield from _advice_lines(report)
    yield f"Status: {report['status'].upper()}"
    yield report['safety_note']


def run_cabling(args, host):
    from . import cabling_advisor
    action = args.cabling_command
    call = {'speaker-run': cabling_advisor.evaluate_speaker_run,
            'interconnect': cabling_advisor.evaluate_interconnect_run,
            'audit': lambda value: cabling_advisor.audit_cabling_plan(_plan_to_audit(value))}[action]
    return _run_advisor('cabling', action, call, _format_cabling, args, (cabling_advisor.CablingAdvisorError,))


class RefuseToken(argparse.Action):
    """Stops at once: argparse would otherwise repeat the token in its "unrecognized arguments" message."""

    def __call__(self, parser, namespace, values, option_string=None):
        parser.error('there is no option for the bearer token, because arguments end up in shell history and '
                     'process lists')


def add_status_page(commands):
    command = commands.add_parser(
        'status-page', help='serve a read-only page with the last recorded state', allow_abbrev=False,
        description='Serve a small web page that says which state the audio service last recorded and what to do '
                    'about it. It works while the dashboard is down. Read-only: no request can change anything. '
                    'It has no login, so anyone who can reach the address can read the page. It does not prove '
                    'that the audio service is running.',
        epilog='Exit status: 0 after --once, 1 if it cannot listen on the address, 2 on a usage error or an invalid '
               'value, 130 when interrupted.')
    # The defaults live in host_status, which is imported only when the command runs.
    command.add_argument('--bind', metavar='IP', help='address to listen on: a literal loopback or private (RFC 1918) '
                         'IPv4 address (default: 127.0.0.1, this host only)')
    command.add_argument('--port', metavar='PORT', help='port to listen on, 1024 to 65535 (default: 8099)')
    command.add_argument('--root', metavar='DIR', help='state directory of the audio service, normally readable by '
                         'root only (default: /var/lib/garage-audio-network)')
    command.add_argument('--dashboard-url', metavar='URL',
                         help='http or https address of the dashboard, linked while the recorded state is ready')
    command.add_argument('--once', action='store_true', help='print the page once and exit; listen on nothing')
    command.set_defaults(run=run_status_page, usage_error=command.error)


def add_mcp_config(commands, name):
    command = commands.add_parser(
        name, help='print an MCP client entry for this system', allow_abbrev=False,
        description='Print the JSON entry that connects an MCP client to Garage Audio. Writes no file. Values it '
                    'cannot know are <placeholders>. There is no option for the HTTP bearer token, '
                    'because arguments end up in shell history and process lists.',
        epilog='The JSON goes to standard output, the file to merge it into is named on standard error. '
               'Exit status: 0 on success, 2 on a usage error.')
    command.add_argument('--client', choices=('claude-desktop', 'claude-code', 'cursor'), default='claude-code',
                         help='which client reads the entry (default: %(default)s)')
    command.add_argument('--transport', choices=('stdio', 'http'), default='stdio',
                         help='stdio runs scripts/dashboard-mcp over SSH; http uses a bearer token '
                              '(default: %(default)s)')
    command.add_argument('--name', default='garage-audio', help='server name in the client (default: %(default)s)')
    command.add_argument('--ssh-host', metavar='USER@HOST', help='stdio: SSH target of the audio host')
    command.add_argument('--container', metavar='NAME',
                         help='stdio: dashboard container (default: garage-audio-dashboard)')
    command.add_argument('--script', metavar='PATH', help='stdio: scripts/dashboard-mcp on the client machine '
                         '(default: the one in this checkout)')
    command.add_argument('--url', metavar='URL', help='http: endpoint, such as https://HOST:PORT/mcp')
    command.add_argument('--token', nargs='?', action=RefuseToken, help=argparse.SUPPRESS)
    command.set_defaults(run=run_mcp_config)


def add_backup(commands):
    command = commands.add_parser(
        'backup', help='save rooms, measurements, profiles and policies to one file', allow_abbrev=False,
        description='Write one new private archive (mode 0600) with the dashboard records and the host policies. '
                    'Changes nothing else and stops no service. Files that may hold a credential, links and special '
                    'files are left out and listed. `garage-audio backup verify ARCHIVE` checks an archive.',
        epilog='Exit status: 0 on success, 2 on a usage error or when something cannot be backed up.')
    command.add_argument('--state', metavar='DIR',
                         help='dashboard state directory (default: GARAGE_DASHBOARD_DATA_DIR)')
    command.add_argument('--config-dir', metavar='DIR',
                         help='host policies (default: /etc/garage-audio, when readable)')
    command.add_argument('--worker-evidence', metavar='DIR',
                         help='also save the accepted DSP configuration and its audit log from this directory')
    command.add_argument('--output', metavar='DIR', help='existing directory for the archive (default: .)')
    command.add_argument('--json', action='store_true', help='print JSON')
    command.set_defaults(run=run_backup)
    verify = command.add_subparsers(dest='backup_command', metavar='verify').add_parser(
        'verify', help='check an archive against its own manifest', allow_abbrev=False,
        description='Check names, sizes and SHA-256 of everything in a backup. Writes nothing.',
        epilog='Exit status: 0 if the archive is intact, 1 if it is not, 2 on a usage error or a missing file.')
    verify.add_argument('archive', metavar='ARCHIVE', help='file written by `garage-audio backup`')
    # SUPPRESS: a plain default would overwrite a --json given before `verify`.
    verify.add_argument('--json', action='store_true', default=argparse.SUPPRESS, help='print JSON')
    verify.set_defaults(run=run_backup_verify)


def add_restore(commands):
    command = commands.add_parser(
        'restore', help='unpack a backup into a new directory for review', allow_abbrev=False,
        description='Check a backup and unpack it into a new private directory. Never writes into a live system: it '
                    'prints the steps that put the files into place, and runs none of them.',
        epilog='Exit status: 0 on success, 1 if the archive is not intact, 2 on a usage error or a directory it '
               'cannot use. After a failure the new directory is removed.')
    command.add_argument('archive', metavar='ARCHIVE', help='file written by `garage-audio backup`')
    command.add_argument('--output', metavar='DIR', required=True, help='directory to create; it must not exist')
    command.add_argument('--json', action='store_true', help='print JSON')
    command.set_defaults(run=run_restore)


def add_support_bundle(commands):
    command = commands.add_parser(
        'support-bundle', help='write redacted diagnostics to attach to an issue', allow_abbrev=False,
        description='Write the results of `doctor` and `status` to one new private file (mode 0600), with addresses, '
                    'serials, credentials, e-mail addresses, host and user names masked. Contacts '
                    'neither Docker nor the network. Review the file before attaching it to an issue.',
        epilog='Exit status: 0 on success, 1 if something could not be redacted (nothing is written), 2 on a usage '
               'error or a file it cannot create.')
    command.add_argument('--output', metavar='FILE',
                         help='file to create (default: ./garage-audio-support-<UTC>.json)')
    command.add_argument('--logs', action='store_true',
                         help='also include the last 300 journal lines of the audio service')
    command.add_argument('--json', action='store_true', help='print JSON about the written file')
    command.set_defaults(run=run_support_bundle)


def add_tune(commands):
    command = commands.add_parser(
        'tune', help='guided room tuning: measure, propose cuts, compare, save', allow_abbrev=False,
        description='Walk through a room-tuning session that can be interrupted at any step. Works offline on '
                    'supplied measurements: plays nothing, contacts nothing and does not change the live sound '
                    'configuration. Corrections are cut-only.',
        epilog='Exit status: 0 on success, 1 if a step is refused, 2 on a usage error or an invalid value.')
    actions = command.add_subparsers(dest='tune_command', required=True, metavar='ACTION')
    for name, text in (('start', 'start a session and record the baseline'),
                       ('status', 'show the session and the next step; writes nothing'),
                       ('next', 'run the current step and move on'),
                       ('ab', 'select the baseline or the candidate during the audition'),
                       ('commit', 'save the candidate as a profile and end the session'),
                       ('rollback', 'restore the baseline and end the session'),
                       ('cancel', 'end the session, restoring the baseline if the candidate is active')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        action.add_argument('--state-dir', metavar='DIR', help='private directory (mode 700) with the session '
                            '(default: GARAGE_DASHBOARD_DATA_DIR, otherwise ./state)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        if name == 'start':
            action.add_argument('--target-curve', metavar='JSON', help='object with low_hz, high_hz and tilt_db, or '
                                'a file with one (default: flat)')
            action.add_argument('--measurement-level', metavar='DBFS', type=float,
                                help='stimulus level, at most -12 (default: -30)')
        if name in ('start', 'commit'):
            action.add_argument('--profile-name', metavar='NAME', help='name of the profile to save')
        if name == 'next':
            action.add_argument('--input', metavar='FILE', help='JSON object with the input of this step: measurement, '
                                'analysis or candidate')
        if name == 'ab':
            action.add_argument('slot', choices=('baseline', 'candidate'))
        action.set_defaults(run=run_tune)


def add_bundle(commands):
    command = commands.add_parser(
        'bundle', help='move scenes, snapshots and room profiles between systems', allow_abbrev=False,
        description='Export stored listening scenes, DSP snapshots, room profiles and guided-tuning profiles to one '
                    'file without host-specific values, and import such a file. Changes stored records only: plays '
                    'nothing, sets no volume and does not change the sound configuration in use.',
        epilog='Exit status: 0 on success, 1 if the bundle or the change is refused, 2 on a usage error or a file it '
               'cannot open.')
    actions = command.add_subparsers(dest='bundle_command', required=True, metavar='ACTION')
    for name, text in (('export', 'write the stored records to a new file'),
                       ('validate', 'check a bundle; needs no state directory and writes nothing'),
                       ('diff', 'show what an import would change; writes nothing'),
                       ('import', 'store the records of a bundle, after a backup'),
                       ('rollback', 'restore the files as they were before an import')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        action.add_argument('--state-dir', metavar='DIR', help='private directory (mode 700) with the records '
                            '(default: GARAGE_DASHBOARD_DATA_DIR, otherwise ./state)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        if name == 'export':
            action.add_argument('--output', metavar='PATH', required=True, help='file to create; it must not exist')
            action.add_argument('--name', metavar='NAME', help='name of the bundle (default: garage-audio-profile)')
        elif name == 'rollback':
            action.add_argument('backup_id', metavar='BACKUP_ID', help='backup id that the import printed')
        else:
            action.add_argument('path', metavar='PATH', help='file written by `garage-audio bundle export`')
        if name == 'import':
            action.add_argument('--mode', choices=('merge', 'replace'), default='merge',
                                help='merge adds and updates; replace also deletes what the bundle does not have '
                                     '(default: %(default)s)')
        action.set_defaults(run=run_bundle)


def add_routing(commands):
    command = commands.add_parser(
        'routing', help='rules that choose a scene and limits by source and time', allow_abbrev=False,
        description='Keep rules that say which scene, volume limit, play time and cut suit a source at a time of the '
                    'week, and show what they lead to. Changes the stored rules only: plays nothing, sets no volume '
                    'and does not change the sound configuration in use.',
        epilog='Exit status: 0 on success, 1 if a rule, a value or a file is refused or not found, 2 on a usage error.')
    actions = command.add_subparsers(dest='routing_command', required=True, metavar='ACTION')
    for name, text in (('list', 'show the rules in the order in which they are tried; writes nothing'),
                       ('templates', 'show the built-in templates; writes nothing'),
                       ('add', 'save a rule, replacing one with the same id'),
                       ('remove', 'delete a rule'),
                       ('enable', 'use a rule again'),
                       ('disable', 'keep a rule but do not use it'),
                       ('evaluate', 'show which rule applies to a source; writes nothing'),
                       ('conflicts', 'find rules that tie or can never win; writes nothing'),
                       ('simulate', 'show the result for several sources and times; writes nothing')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False,
                                    aliases=['upsert'] if name == 'add' else [])
        if name != 'templates':
            action.add_argument('--state-dir', metavar='DIR', help='directory with the rules '
                                '(default: GARAGE_DASHBOARD_DATA_DIR, otherwise ./state)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        if name == 'add':
            origin = action.add_mutually_exclusive_group()
            origin.add_argument('--file', metavar='PATH', help='JSON file with one whole rule')
            origin.add_argument('--template', metavar='ID', help='start from a built-in template; other options '
                                'change it')
            action.add_argument('--id', metavar='ID', help='lower-case letters, digits, "_" and "-"')
            action.add_argument('--name', metavar='NAME', help='name to show')
            action.add_argument('--source', metavar='SOURCE', help='spotify, airplay, music_assistant, line_in, '
                                'optical, bluetooth or any')
            action.add_argument('--priority', metavar='N', type=int, help='1 to 1000; the lowest wins (default: 100)')
            action.add_argument('--disabled', dest='enabled', action='store_const', const=False,
                                help='save the rule without using it')
            action.add_argument('--window-start', metavar='HH:MM', help='first minute of a daily window')
            action.add_argument('--window-end', metavar='HH:MM', help='end of the window, not included; before the '
                                'start means the next day')
            action.add_argument('--days', metavar='DAYS', help='days on which the window starts, such as fri,sat '
                                '(default: every day)')
            action.add_argument('--scene', metavar='ID', help='listening scene')
            action.add_argument('--max-volume', metavar='PCT', type=int, help='volume limit, 1 to 100')
            action.add_argument('--default-volume', metavar='PCT', type=int, help='volume to start with, at most the '
                                'limit')
            action.add_argument('--max-play-minutes', metavar='MIN', type=int, help='play time, 1 to 240')
            action.add_argument('--cut-only-trim-db', metavar='DB', type=float, help='level cut, -24 to 0')
            action.add_argument('--notes', metavar='TEXT', help='short note')
            action.set_defaults(rule_options=_routing_options)
        elif name in ('remove', 'enable', 'disable'):
            action.add_argument('rule_id', metavar='ID', help='id of the rule')
        elif name == 'evaluate':
            action.add_argument('--source', metavar='SOURCE', required=True, help='source that plays')
            action.add_argument('--time', metavar='HH:MM', help='local time (default: now)')
        elif name == 'simulate':
            action.add_argument('--sources', metavar='LIST', help='comma-separated sources (default: all)')
            action.add_argument('--times', metavar='LIST', help='comma-separated times '
                                '(default: 08:00,13:00,19:00,23:00)')
        if name in ('evaluate', 'simulate'):
            action.add_argument('--day', metavar='DAY', help='mon, tue, wed, thu, fri, sat or sun (default: today)')
            action.add_argument('--no-merge-safety-caps', action='store_true',
                                help='use only the limits of the winning rule, not the strictest of all that match')
        # routing_action: with the alias, routing_command is `upsert`.
        action.set_defaults(run=run_routing, routing_action=name, usage_error=action.error)


def add_target(commands):
    command = commands.add_parser(
        'target', help='target curves, and a cut-only EQ plan from a measurement', allow_abbrev=False,
        description='Show the built-in target curves, keep your own, and work out peaking cuts that bring the peaks '
                    'of a measurement down to a curve. Changes the stored curves only: plays nothing and does not '
                    'change the sound configuration in use.',
        epilog='Exit status: 0 on success, 1 if a file or the state directory cannot be used, 2 on a usage error or a '
               'refused value, including an unknown curve.')
    actions = command.add_subparsers(dest='target_command', required=True, metavar='ACTION')
    for name, text in (('list', 'show the built-in and custom curves; writes nothing'),
                       ('show', 'show one curve with its points; writes nothing'),
                       ('save', 'save a custom curve, replacing one with the same id'),
                       ('delete', 'delete a custom curve'),
                       ('synthesize', 'work out a cut-only EQ plan; writes and applies nothing')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        action.add_argument('--state-dir', metavar='DIR', help='directory with the custom curves '
                            '(default: GARAGE_DASHBOARD_DATA_DIR, otherwise ./state)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        if name in ('show', 'delete'):
            action.add_argument('curve_id', metavar='ID', help='id of the curve')
        elif name == 'save':
            action.add_argument('--file', metavar='PATH', required=True,
                                help='JSON file with id, name, description and points')
        elif name == 'synthesize':
            action.add_argument('--measurement', metavar='PATH', required=True,
                                help='JSON file with freqs_hz and db, or with bands; at most 4 MiB')
            action.add_argument('--target', metavar='ID', required=True, help='id of the curve to aim for')
            for option, kind, metavar, default, text in (
                    ('--max-bands', int, 'N', 8, '0 to 16'),
                    ('--max-cut-db', float, 'DB', -12.0, 'deepest cut of a band, from -12 to below 0'),
                    ('--min-freq', float, 'HZ', 30.0, 'lowest frequency to correct'),
                    ('--max-freq', float, 'HZ', 16000.0, 'highest frequency to correct'),
                    ('--min-peak', float, 'DB', 1.5, 'leave peaks below this height alone'),
                    ('--sample-rate', int, 'HZ', 48000, 'rate at which the filters will run')):
                action.add_argument(option, type=kind, metavar=metavar, default=default,
                                    help=text + ' (default: %(default)s)')
            action.add_argument('--tweeter-floor', metavar='HZ', type=float,
                                help='for a tweeter: no band below this frequency, at least 800')
            action.add_argument('--reference-level', metavar='DB', type=float,
                                help='measured level that counts as 0 dB of the curve (default: found from 200 Hz to '
                                     '2 kHz)')
        action.set_defaults(run=run_target)


def add_room_modes(commands):
    command = commands.add_parser(
        'room-modes', help='room modes, boundary nulls and placement', allow_abbrev=False,
        description='Predict room modes and speaker-boundary nulls (SBIR), suggest placement, and say what the peaks '
                    'and dips of a measurement probably are. Read-only: writes nothing, plays nothing, applies '
                    'nothing. Nulls are never boosted; peaks are corrected with cuts only.',
        epilog='Exit status: 0 on success, 1 if the measurement file cannot be read or is not JSON, 2 on a usage error '
               'or a refused value.')
    actions = command.add_subparsers(dest='room_modes_command', required=True, metavar='ACTION')
    for name, text in (('analyze', 'modes, proportions and placement suggestions for a room'),
                       ('sbir', 'the first null and reinforcement of each boundary'),
                       ('classify', 'say what the peaks and dips of a measurement probably are')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        action.add_argument('--units', choices=('m', 'ft'), default='m',
                            help='unit of every length and distance given (default: %(default)s)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal; always in metres')
        lengths = [('--front-wall', name == 'sbir', 'driver to the wall behind the speakers'),
                   ('--side-wall', False, 'driver to the nearest side wall')]
        if name != 'analyze':
            lengths += [('--floor', False, 'driver to the floor'), ('--ceiling', False, 'driver to the ceiling')]
        if name != 'sbir':
            lengths = [('--length', name == 'analyze', 'room length, from the wall behind the speakers'),
                       ('--width', name == 'analyze', 'room width'),
                       ('--height', name == 'analyze', 'room height'), *lengths]
            action.add_argument('--max-freq', metavar='HZ', type=float, help='highest mode, 20 to 1000 (default: 300)')
            action.add_argument('--rt60', metavar='SECONDS', type=float,
                                help='reverberation time, 0.05 to 10 (default: 0.5 is assumed)')
        if name == 'analyze':
            lengths.append(('--listener', False, 'listener to the wall behind the speakers'))
            action.add_argument('--subs', metavar='N', type=int, default=1,
                                help='number of subwoofers, 1 to 4 (default: %(default)s)')
        for option, required, text in lengths:
            action.add_argument(option, metavar='LENGTH', type=float, required=required, help=text)
        action.add_argument('--speed-of-sound', metavar='MPS', type=float,
                            help='always in metres per second, 300 to 400 (default: 343)')
        if name == 'classify':
            action.add_argument('--measurement', metavar='PATH', required=True,
                                help='JSON file with freqs_hz and db, or with bands; at most 4 MiB')
            action.add_argument('--peak-threshold', metavar='DB', type=float, default=3.0,
                                help='smallest peak above the local average (default: %(default)s)')
            action.add_argument('--dip-threshold', metavar='DB', type=float, default=-4.0,
                                help='smallest dip, a negative number (default: %(default)s)')
        action.set_defaults(run=run_room_modes)


def add_decay(commands):
    command = commands.add_parser(
        'decay', help='reverberation time, clarity and acoustic treatment', allow_abbrev=False,
        description='Work out how long a room rings (EDT, T20, T30, RT60) and how clear it is (C50, C80, D50), compare '
                    'two measurements, and suggest acoustic treatment. Read-only: writes nothing, plays nothing, '
                    'applies nothing. Decay is treated in the room; EQ is never raised.',
        epilog='Exit status: 0 on success, 1 if an input file cannot be read or is not JSON, 2 on a usage error or a '
               'refused value.')
    actions = command.add_subparsers(dest='decay_command', required=True, metavar='ACTION')
    content = 'JSON file with samples and sample_rate_hz, with bands (RT60 seconds per octave band), or printed by ' \
              '`decay analyze --json`; at most 32 MiB'
    for name, text in (('analyze', 'decay and clarity from a file, or an estimate from the room dimensions'),
                       ('compare', 'what changed between two measurements'),
                       ('treatment', 'what is wrong with the decay and what to change in the room')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'compare':
            action.add_argument('--before', metavar='PATH', required=True, help=content)
            action.add_argument('--after', metavar='PATH', required=True, help='the same kinds of file as --before')
        else:
            action.add_argument('--input', metavar='PATH', help=content)
            for option in ('length', 'width', 'height'):
                action.add_argument(f'--{option}', metavar='LENGTH', type=float, help=f'room {option}')
            action.add_argument('--units', choices=('m', 'ft'), default='m',
                                help='unit of the room dimensions (default: %(default)s)')
            action.add_argument('--surface', choices=('concrete', 'drywall', 'furnished', 'treated'),
                                help='what the room is made of; needs the dimensions (default: typical for the room '
                                     'type)')
        action.add_argument('--room-type', choices=('garage', 'living_room', 'studio_control', 'home_theater',
                                                    'workshop'),
                            help='which target to compare with (default: that of the input file, otherwise garage)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal; always in metres')
        action.set_defaults(run=run_decay)


def add_multisub(commands):
    command = commands.add_parser(
        'multisub', help='align 2 to 4 subwoofers for even bass at every seat', allow_abbrev=False,
        description='Work out delay, polarity and cut-only trim for 2 to 4 subwoofers so that the bass from 20 to 120 '
                    'Hz is alike at 1 to 6 seats, simulate a plan, or audit one. Read-only: writes nothing, plays '
                    'nothing, applies nothing. Nothing is ever boosted, and a ported sub always gets a subsonic '
                    'high-pass.',
        epilog='Exit status: 0 on success, 1 if `audit` finds a safety violation or an input file cannot be read or is '
               'not JSON, 2 on a usage error or a refused value.')
    actions = command.add_subparsers(dest='multisub_command', required=True, metavar='ACTION')
    tuning = 'port tuning of the subs: one value for all, or one per sub such as 35,none; a ported sub needs this'
    for name, text in (('optimize', 'find the alignment and show it as a plan'),
                       ('simulate', 'how even the bass is at the seats, with a plan or without one'),
                       ('audit', 'check a plan against the safety limits')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'audit':
            action.add_argument('--file', metavar='PATH', required=True,
                                help='JSON file with the plan, also as printed by `multisub optimize --json`')
        else:
            action.add_argument('--file', metavar='PATH',
                                help='JSON file with freqs_hz and complex responses per sub and seat, or with '
                                     'dimensions_m, subs_m and seats_m of a room; at most 32 MiB')
            action.add_argument('--preset', choices=('garage_dual_corners', 'living_room_opposing',
                                                     'theater_quad_midpoints'),
                                help='calculate a room with this placement instead of using a file')
            action.add_argument('--room', metavar='LxWxH',
                                help='room size in metres, such as 6x5.4x2.6; the placement is scaled to it (default '
                                     'placement: garage_dual_corners)')
        if name == 'simulate':
            action.add_argument('--plan', metavar='PATH',
                                help='JSON file with the plan or a list of sub settings (default: nothing aligned). '
                                     'A plan for a calculated room needs no other input')
        else:
            action.add_argument('--ported-tuning-hz', metavar='HZ', help=tuning)
        if name == 'optimize':
            action.add_argument('--max-peq', metavar='COUNT', type=int, default=0,
                                help='allow up to this many EQ cuts for all subs, 0 to 6 (default: %(default)s)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_multisub)


def add_loudness(commands):
    command = commands.add_parser(
        'loudness', help='cut-only loudness compensation and a safe SPL budget', allow_abbrev=False,
        description='Work out loudness compensation for quiet listening (ISO 226:2003), whether the amplifier and the '
                    'speakers reach a level with headroom to spare, or both as one audited plan. Read-only: writes '
                    'nothing, plays nothing, applies nothing. Nothing is ever boosted.',
        epilog='Exit status: 0 on success, 1 if the plan of `plan` fails its safety audit, 2 on a usage error or a '
               'refused value.')
    actions = command.add_subparsers(dest='loudness_command', required=True, metavar='ACTION')
    contour = (('--listening-spl', 'DB', 'average level at the seat, 45 to 85 dB SPL', '65'),
               ('--reference-spl', 'DB', 'level whose tonal balance is kept, 70 to 85 dB SPL', '80'),
               ('--strength', 'SHARE', 'share of the compensation, 0 to 1', '0.75'),
               ('--max-cut-db', 'DB', 'deepest cut, -24 to 0 dB', '-12'))
    budget = (('--sensitivity', 'DB', 'sensitivity of one speaker, 70 to 115 dB at 1 W and 1 m', '88'),
              ('--amp-watts', 'WATTS', 'rated amplifier power per speaker', '100'),
              ('--distance-m', 'METRES', 'distance from the speakers to the seat', '3'),
              ('--speaker-count', None, 'speakers that play together', '2'),
              ('--boundary-db', None, 'gain from walls close to the speakers, in dB', '0'),
              ('--crest-db', 'DB', 'peaks above the average level, 6 to 20 dB', '12'),
              ('--target-spl', 'DB', 'average level wanted at the seat, 40 to 120 dB SPL', '78'),
              ('--thermal-watts', 'WATTS', 'power one speaker takes continuously', 'not checked'),
              ('--pre-attenuation-db', 'DB', 'digital attenuation before the amplifier, -60 to 0 dB', '0'))
    whole = {'--speaker-count': (1, 2), '--boundary-db': (0, 3, 6)}
    for name, text, options in (
            ('contour', 'the loudness cuts for a listening level, as a curve and as filters', contour),
            ('budget', 'how loud the system gets at the seat, and with how much headroom', budget),
            ('plan', 'loudness cuts, headroom budget and safety audit in one plan', contour + budget)):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'plan':
            action.add_argument('--preset', choices=('late_night', 'garage_background', 'focused_listening',
                                                     'workshop_moderate'),
                                help='start from these settings; other options win over them')
        for option, metavar, meaning, default in options:
            if name == 'plan' and option == '--target-spl':
                default = 'that of the preset, otherwise the listening level'
            kind = {'type': int, 'choices': whole[option]} if option in whole else {'type': float, 'metavar': metavar}
            action.add_argument(option, help=f'{meaning} (default: {default})', **kind)
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_loudness)


def add_sync(commands):
    command = commands.add_parser(
        'sync', help='line up the playback of 2 to 16 zones', allow_abbrev=False,
        description='Work out the delay that lines every zone up with the slowest one, from the settings of the zones '
                    'or from measured arrival times, or audit such a plan. Read-only: writes nothing, plays nothing, '
                    'applies nothing. Zones are only delayed, never boosted.',
        epilog='Every --...-json option takes a file or the JSON itself. Exit status: 0 on success, 1 if a plan fails '
               'the safety audit or an input file cannot be read or is not JSON, 2 on a usage error or a refused '
               'value.')
    actions = command.add_subparsers(dest='sync_command', required=True, metavar='ACTION')
    for name, text in (('plan', 'work out the delays from the latency of every zone'),
                       ('calibrate', 'work out the delays from measured arrival times'),
                       ('audit', 'check a plan against the safety limits')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'plan':
            source = action.add_mutually_exclusive_group(required=True)
            source.add_argument('--zones-json', metavar='PATH_OR_JSON',
                                help='list of zones, or an object with zones and optionally adjacent_pairs, mode and '
                                     'sample_rate_hz')
            source.add_argument('--preset-demo', action='store_true', help='use three example zones')
            action.add_argument('--mode', choices=('music', 'video_lipsync', 'open_doorway'),
                                help='what the group is used for (default: that of the input, otherwise music)')
        elif name == 'calibrate':
            action.add_argument('--measurements-json', metavar='PATH_OR_JSON', required=True,
                                help='object with reference_zone, measurements ({zone: [offsets]}, positive if later '
                                     'than the reference) and optionally unit and sample_rate_hz')
            action.add_argument('--unit', choices=('ms', 'samples'),
                                help='unit of the offsets (default: that of the input, otherwise ms)')
        else:
            action.add_argument('--plan-json', metavar='PATH_OR_JSON', required=True,
                                help='the plan, also as printed by `sync plan --json` or `sync calibrate --json`')
        if name != 'audit':
            action.add_argument('--sample-rate', metavar='HZ', type=int,
                                help='sample rate, 8000 to 384000 Hz (default: that of the input, otherwise 48000)'
                                     + ('; a zone may state its own' if name == 'plan' else ''))
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_sync)


def add_gain_staging(commands):
    command = commands.add_parser(
        'gain-staging', help='match a DAC to an amplifier and lay out its channels', allow_abbrev=False,
        description='Work out whether a DAC overdrives the amplifier and how loud its hiss is at the seat, give every '
                    'speaker driver its own DAC channel, or audit such a plan. Read-only: writes nothing, plays '
                    'nothing, applies nothing. Nothing is ever boosted, and a tweeter always needs a high-pass.',
        epilog='Every --...-json option takes a file or the JSON itself. Exit status: 0 on success, 1 if `audit` finds '
               'a safety violation or an input file cannot be read or is not JSON, 2 on a usage error or a refused '
               'value.')
    actions = command.add_subparsers(dest='gain_staging_command', required=True, metavar='ACTION')
    levels = (('--dac-vrms', 'VRMS', 'DAC output at 0 dBFS in volts; wins over the preset', 'that of the preset'),
              ('--dac-dbu', 'DBU', 'the same in dBu; give only one of them', 'that of the preset'),
              ('--dac-dynamic-range-db', 'DB', 'dynamic range of the DAC, at most 150 dB',
               'that of the preset, otherwise 112'),
              ('--digital-trim-db', 'DB', 'digital trim before the limiter, at most 0 dB', '0'),
              ('--limiter-ceiling-db', 'DB', 'limiter ceiling, at most 0 dBFS', '-1'),
              ('--analog-pad-db', 'DB', 'analog pad between DAC and amplifier, at most 0 dB', '0'),
              ('--amp-sensitivity', 'VRMS', 'amplifier input for full power, in volts', '1.4'),
              ('--amp-gain-db', 'DB', 'voltage gain of the amplifier', '26'),
              ('--speaker-sensitivity', 'DB', 'sensitivity of the speaker at 1 W and 1 m', '88'),
              ('--speaker-impedance', 'OHM', 'impedance of the speaker', '8'),
              ('--distance-m', 'M', 'distance from the speaker to the seat', '2.5'))
    for name, text in (('analyze', 'clipping, headroom and hiss from the DAC to the seat'),
                       ('matrix', 'which DAC channel plays what, as a mixer preview'),
                       ('audit', 'check a plan against the safety limits')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'analyze':
            action.add_argument('--dac-preset', choices=('usb_dongle_1vrms', 'consumer_2vrms', 'balanced_pro_4dbu',
                                                         'studio_interface_16dbu'),
                                help='class of the DAC (default: consumer_2vrms, unless a level is given)')
            for option, metavar, meaning, default in levels:
                action.add_argument(option, metavar=metavar, type=float, help=f'{meaning} (default: {default})')
        elif name == 'matrix':
            action.add_argument('--topology', choices=('stereo', '2.1', '2.2', 'biamp_2way', 'biamp_2way_sub',
                                                       'multi_zone'), help='what is connected (default: stereo)')
            action.add_argument('--dac-channels', metavar='N', type=int,
                                help='output channels of the DAC, 2 to 18 (default: 2)')
            action.add_argument('--map-json', metavar='JSON_OR_PATH',
                                help='object with the channel of every role (default: the first channels in order)')
            action.add_argument('--trims-json', metavar='JSON_OR_PATH',
                                help='object with trims in dB per role, at most 0 (default: 0)')
            action.add_argument('--index-base', type=int, choices=(0, 1),
                                help='whether --map-json counts channels from 0 or 1 (default: 0)')
            action.add_argument('--multi-zone-count', metavar='N', type=int,
                                help='stereo zones of multi_zone, 2 to 9 (default: 2)')
        else:
            action.add_argument('--plan-json', metavar='JSON_OR_PATH', required=True,
                                help='the plan, also as printed by the other actions with --json, or an object with '
                                     'both as analysis and matrix')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_gain_staging)


def add_mic_check(commands):
    command = commands.add_parser(
        'mic-check', help='check a microphone calibration and sweeps before tuning', allow_abbrev=False,
        description='Check a microphone calibration file, the quality of one sweep, or whether repeated sweeps agree '
                    'well enough for PEQ. Read-only: writes nothing, plays nothing, records nothing, applies nothing. '
                    'A sweep played above -12 dBFS always fails.',
        epilog='Every --...-json option takes a file or the JSON itself. Exit status: 0 on success, also with '
               'warnings, 1 if a check fails or an input file cannot be read or is not JSON, 2 on a usage error or a '
               'refused value.')
    actions = command.add_subparsers(dest='mic_check_command', required=True, metavar='ACTION')
    values = (('--playback-level-dbfs', 'DBFS', 'playback level of the sweep, at most -12'),
              ('--peak-input-dbfs', 'DBFS', 'highest level at the microphone input'),
              ('--noise-floor-dbfs', 'DBFS', 'level at the microphone input without the sweep'),
              ('--loopback-drift-ms', 'MS', 'drift against the loopback reference'),
              ('--timing-jitter-ms', 'MS', 'timing jitter'),
              ('--thd-pct', 'PERCENT', 'total harmonic distortion'))
    for name, text in (('calibration', 'check a microphone calibration file'),
                       ('sweep', 'check the levels, noise and timing of one sweep'),
                       ('session', 'check 2 to 16 sweeps and how well they agree')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'calibration':
            action.add_argument('--file', metavar='PATH', required=True,
                                help='calibration text file of REW, a UMIK-1 or another microphone')
        elif name == 'sweep':
            action.add_argument('--sweep-json', metavar='JSON_OR_PATH',
                                help='object with the values of the sweep, instead of the options below')
            for option, metavar, meaning in values:
                action.add_argument(option, metavar=metavar, type=float, help=meaning)
            action.add_argument('--bands-json', metavar='JSON_OR_PATH',
                                help='object with sub_bass, bass, mid and treble, each with signal_db and noise_db, '
                                     'snr_db or level_db')
        else:
            action.add_argument('--session-json', metavar='JSON_OR_PATH', required=True,
                                help='list of sweeps, or an object with sweeps')
            action.add_argument('--calibration-file', metavar='PATH', help='calibration file used for the sweeps')
        if name != 'sweep':
            action.add_argument('--expected-orientation', choices=('0deg', '90deg'),
                                help='orientation the calibration has to be for')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_mic_check)


def add_limiter(commands):
    command = commands.add_parser(
        'limiter', help='work out a protection limiter for a speaker driver', allow_abbrev=False,
        description='Work out the limiter ceiling and the high-pass filters that protect a speaker driver from heat '
                    'and excursion, simulate what a level does to it, or audit such a plan. Read-only: writes nothing, '
                    'plays nothing, applies nothing. Nothing is ever boosted, a ported box always needs a subsonic '
                    'high-pass and a tweeter one of at least 800 Hz.',
        epilog='--plan-json takes a file or the JSON itself. Exit status: 0 on success, 1 if `audit` finds a safety '
               'violation or an input file cannot be read or is not JSON, 2 on a usage error or a refused value.')
    actions = command.add_subparsers(dest='limiter_command', required=True, metavar='ACTION')
    values = (('--rms-power', 'W', 'continuous (AES or RMS) power rating of the driver', 'that of the preset'),
              ('--impedance', 'OHM', 'nominal impedance of the driver, 2 to 32', 'that of the preset'),
              ('--sensitivity', 'DB', 'sensitivity of the driver at 1 W and 1 m', 'that of the preset'),
              ('--port-tuning-hz', 'HZ', 'tuning of a ported enclosure, which needs it', 'that of the preset'),
              ('--amp-power', 'W', 'amplifier power into the impedance of the driver', 'not known'),
              ('--amp-gain-db', 'DB', 'voltage gain of the amplifier', 'at least 32 is assumed, with a warning'),
              ('--amp-vrms', 'VRMS', 'largest output of the amplifier in volts', 'follows from --amp-power'),
              ('--dac-vrms', 'VRMS', 'DAC output at 0 dBFS in volts; wins over the preset', 'that of the DAC preset'),
              ('--crest-factor-db', 'DB', 'peaks above RMS that the driver takes', '6 to 12, by driver type'),
              ('--safety-margin-db', 'DB', 'distance of the ceiling from the limit, at least 0', '2'),
              ('--tweeter-hpf-hz', 'HZ', 'high-pass of a tweeter, which needs one of at least 800',
               'that of the preset'),
              ('--subsonic-hpf-hz', 'HZ', 'subsonic high-pass, at least 15 and 0.75 times the port tuning',
               'the lowest safe one for a ported enclosure'))
    for name, text in (('design', 'limiter ceiling and high-pass filters for a driver, as a preview'),
                       ('simulate', 'heat, peaks and excursion risk of a driver at one level'),
                       ('audit', 'check a plan against the safety limits')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name != 'design':
            action.add_argument('--plan-json', metavar='JSON_OR_PATH', required=name == 'audit',
                                help='the plan, also as printed by `design --json`'
                                     + ('' if name == 'audit' else ', instead of the driver options'))
        if name == 'simulate':
            action.add_argument('--digital-drive-dbfs', metavar='DBFS', type=float,
                                help='level of a sine before the limiter, at most 0')
            action.add_argument('--target-spl-db', metavar='DB', type=float,
                                help='instead of that, the level wanted at --distance-m; needs the sensitivity')
            action.add_argument('--distance-m', metavar='M', type=float, help='distance from the driver')
            action.add_argument('--frequency-hz', metavar='HZ', type=float, action='append',
                                help='frequency to check; can be repeated (default: 11 from 20 to 8000)')
        if name != 'audit':
            action.add_argument('--driver-preset', choices=(
                'garage_pa_10', 'compression_tweeter_1in', 'ported_sub_15', 'sealed_sub_12', 'bookshelf_6in',
                'studio_monitor_8in'), help='class of the driver; the other options win over it')
            action.add_argument('--driver-type', choices=('subwoofer', 'woofer', 'midrange', 'tweeter', 'fullrange'),
                                help='what the driver is (default: that of the preset)')
            action.add_argument('--enclosure', choices=('sealed', 'ported', 'horn', 'open_baffle'),
                                help='what the driver is in (default: that of the preset, otherwise sealed)')
            action.add_argument('--dac-preset', choices=('usb_dongle_1vrms', 'consumer_2vrms', 'balanced_pro_4dbu',
                                                         'studio_interface_16dbu'),
                                help='class of the DAC (default: consumer_2vrms, unless a level is given)')
            for option, metavar, meaning, default in values:
                action.add_argument(option, metavar=metavar, type=float, help=f'{meaning} (default: {default})')
        if name == 'design':
            action.add_argument('--list-presets', action='store_true', help='only list the driver presets')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_limiter)


def add_treatment(commands):
    command = commands.add_parser(
        'treatment', help='work out acoustic panels, bass traps and room treatment', allow_abbrev=False,
        description='Estimate what a porous panel absorbs, size a bass trap for one frequency, compare the RT60 of a '
                    'room before and after a treatment, or audit such a plan. Read-only: writes nothing, plays '
                    'nothing, applies nothing. These are estimates; fire rating and clearance count only as stated.',
        epilog='The JSON options take a file or the JSON itself. Exit status: 0 on success, 1 if `plan` or `audit` has '
               'the verdict fail or an input file cannot be read or is not JSON, 2 on a usage error or a refused '
               'value.')
    actions = command.add_subparsers(dest='treatment_command', required=True, metavar='ACTION')

    def add(name, text):
        return actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)

    porous = add('porous', 'absorption of a porous panel in front of a hard wall')
    porous.add_argument('--preset', choices=(
        'mineral_wool_45kg', 'mineral_wool_60kg', 'rigid_fiberglass_48kg', 'rigid_fiberglass_96kg',
        'recycled_cotton_40kg', 'melamine_foam_10kg'), help='material of the panel')
    trap = add('trap', 'size of a membrane or Helmholtz bass trap for one frequency')
    trap.add_argument('--target-hz', metavar='HZ', type=float, required=True, help='frequency to absorb, 20 to 300')
    trap.add_argument('--trap-type', choices=('membrane', 'helmholtz'), help='kind of trap (default: membrane)')
    plan = add('plan', 'RT60 of a room before and after a treatment')
    plan.add_argument('--room', metavar=('LENGTH', 'WIDTH', 'HEIGHT'), nargs=3, type=float,
                      help='size of the room in metres; required unless --plan-json has it')
    plan.add_argument('--surface', choices=('garage_concrete', 'drywall_workshop', 'treated_studio'),
                      help='surfaces of the room without the treatment (default: garage_concrete)')
    for action, options in (
            (porous, (('--flow-resistivity', 'PA_S_M2', 'instead of a preset, the flow resistivity, 1000 to 200000'),
                      ('--thickness-mm', 'MM', 'thickness of the panel, 5 to 600; required'),
                      ('--air-gap-mm', 'MM', 'air gap between the panel and the wall (default: 0)'))),
            (trap, (('--depth-mm', 'MM', 'depth of the cavity, 10 to 1000'),
                    ('--panel-mass-kg-m2', 'KG_M2', 'membrane: mass of the panel, 0.5 to 50'),
                    ('--perforation-pct', 'PCT', 'helmholtz: open area of the panel, 0.05 to 30'),
                    ('--hole-diameter-mm', 'MM', 'helmholtz: diameter of a hole, 1 to 50'),
                    ('--panel-thickness-mm', 'MM', 'helmholtz: thickness of the panel, 1 to 50'))),
            (plan, (('--baseline-rt60', 'S', 'measured RT60 at 500 and 1000 Hz (default: follows from --surface)'),
                    ('--target-rt60', 'S', 'RT60 wanted at 500 and 1000 Hz'),
                    ('--target-mode-hz', 'HZ', 'room mode to absorb, 20 to 300')))):
        for option, metavar, text in options:
            action.add_argument(option, metavar=metavar, type=float, help=text)
    porous.add_argument('--frequency-hz', metavar='HZ', type=float, action='append',
                        help='frequency to work out; can be repeated (default: 21 from 50 to 5000)')
    porous.add_argument('--list-presets', action='store_true', help='only list the material presets')
    plan.add_argument('--panels-json', metavar='JSON_OR_PATH', help='list of panels')
    plan.add_argument('--traps-json', metavar='JSON_OR_PATH', help='list of bass traps')
    plan.add_argument('--plan-json', metavar='JSON_OR_PATH',
                      help='object with all the values of a plan; the other options win over it')
    audit = add('audit', 'check a plan for safety and for its sound')
    audit.add_argument('--plan-json', metavar='JSON_OR_PATH', required=True,
                       help='the plan, also as printed by `plan --json`')
    for action in (porous, trap, plan, audit):
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_treatment)


def add_lint_dsp(commands):
    command = commands.add_parser(
        'lint-dsp', help='check a CamillaDSP configuration for speaker safety', allow_abbrev=False,
        description='Check a CamillaDSP configuration for boosts, unstable filters and missing speaker protection, '
                    'show the response of its outputs, or compare two configurations. Read-only: writes nothing, '
                    'plays nothing, applies nothing.',
        epilog='The configurations are JSON files. Exit status: 0 for the verdict pass or warn, 1 for the verdict '
               'fail, or if a file cannot be read, is not JSON or cannot be calculated, 2 on a usage error or a '
               'refused value.')
    actions = command.add_subparsers(dest='lint_dsp_command', required=True, metavar='ACTION')
    for name, text in (('check', 'judge one configuration'),
                       ('response', 'magnitude and phase of every output'),
                       ('diff', 'compare two configurations and their safety')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        if name == 'diff':
            action.add_argument('before', metavar='BEFORE', help='the present configuration, or - for standard input')
            action.add_argument('after', metavar='AFTER', help='the new configuration, or - for standard input')
        else:
            action.add_argument('config_file', metavar='CONFIG', nargs='?',
                                help='the configuration, or - for standard input')
            action.add_argument('--config', metavar='PATH', help='the same as CONFIG')
        action.add_argument('--sample-rate', metavar='HZ', type=float,
                            help='used if the configuration has no devices.samplerate (default: 48000)')
        if name == 'response':
            action.add_argument('--frequencies-hz', metavar='HZ', type=float, action='append',
                                help='frequency to show; can be repeated (default: third octaves)')
        else:
            action.add_argument('--speaker-mode', choices=('stereo', '2.1', '2.2', 'biamp'),
                                help='biamp requires the tweeter high-pass')
            action.add_argument('--tweeter-channel', metavar='CHANNEL', action='append',
                                help='output with a tweeter, by number from 0 or by label; can be repeated')
            action.add_argument('--tweeter-hpf-floor', metavar='HZ', type=float,
                                help='lowest allowed high-pass of a tweeter, at least 800 (default: 800)')
            action.add_argument('--ported-sub-channel', metavar='CHANNEL', action='append',
                                help='output with a ported subwoofer; can be repeated, needs --port-tuning-hz')
            action.add_argument('--port-tuning-hz', metavar='HZ', type=float, help='tuning of the port, 5 to 200')
            action.add_argument('--max-gain-db', metavar='DB', type=float,
                                help='highest allowed gain of an output, -60 to 12 (default: 0)')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_lint_dsp)


def add_coverage(commands):
    command = commands.add_parser(
        'coverage', help='check where aimed speakers can be heard clearly', allow_abbrev=False,
        description='Estimate what aimed speakers give in the work zones of a garage or over its floor, and what to '
                    'turn, tilt, move or delay, or audit such a plan. Read-only: writes nothing, plays nothing, '
                    'applies nothing, and never suggests a boost.',
        epilog='The input is a JSON object with room, speakers and zones. Exit status: 0 for the verdict pass or warn, '
               '1 for the verdict fail, or if a file cannot be read or is not JSON, 2 on a usage error or a refused '
               'value. `audit` reports a plan with a refused value as the verdict fail.')
    actions = command.add_subparsers(dest='coverage_command', required=True, metavar='ACTION')
    for name, text in (('evaluate', 'judge the speakers for every work zone and suggest adjustments'),
                       ('map', 'level, treble and direct sound on a grid over the floor'),
                       ('audit', 'check a plan with its adjustments, filters and claimed results')):
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        action.add_argument('input_file', metavar='INPUT', nargs='?', help='the JSON file, or - for standard input')
        action.add_argument('--input', metavar='PATH', help='the same as INPUT')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run_coverage)


def _add_advisor_actions(command, dest, run, names):
    """The actions of an advisor that reads one JSON file."""
    actions = command.add_subparsers(dest=dest, required=True, metavar='ACTION')
    for name, text in names:
        action = actions.add_parser(name, help=text, description=text[0].upper() + text[1:] + '.', allow_abbrev=False)
        action.add_argument('input_file', metavar='INPUT', nargs='?', help='the JSON file, or - for standard input')
        action.add_argument('--input', metavar='PATH', help='the same as INPUT')
        action.add_argument('--json', action='store_true', help='print JSON, also for a refusal')
        action.set_defaults(run=run)


def add_imaging(commands):
    command = commands.add_parser(
        'imaging', help='check early reflections and stereo symmetry at the seat', allow_abbrev=False,
        description='Find the early reflections of two speakers in a rectangular room and what to treat, compare both '
                    'channels at the seat, or audit such a report. Read-only: writes nothing, plays nothing, applies '
                    'nothing, and never suggests a boost.',
        epilog='The input is a JSON object with room, speakers and listener; for `audit` it is a report. Exit status: '
               '0 for a computed report, whatever its verdict, 1 if the audit fails or a file cannot be read or is not '
               'JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'imaging_command', run_imaging, (
        ('reflections', 'delay, level and comb filtering of the first reflections, and where to treat them'),
        ('symmetry', 'compare arrival, level and side walls of the left and right speaker at the seat'),
        ('audit', 'compute a report again from its inputs and check it')))


def add_phase(commands):
    command = commands.add_parser(
        'phase', help='check polarity, crossover summation and group delay', allow_abbrev=False,
        description='Estimate how two channels add up around a crossover, compare the group delay of a filter chain '
                    'with what is audible, or audit such a plan. Read-only: writes nothing, plays nothing, applies '
                    'nothing, and never suggests a boost.',
        epilog='The input is a JSON object. Exit status: 0 for a computed report, whatever its verdict, 1 if the '
               'report has ok false, which includes a refused value, or if a file cannot be read or is not JSON, 2 on '
               'a usage error.')
    _add_advisor_actions(command, 'phase_command', run_phase, (
        ('summation', 'how two channels add up, and the best delay and polarity'),
        ('group-delay', 'group delay of a filter chain, and the nature of measured dips'),
        ('audit', 'compute a report or plan again from its inputs and check it')))


def add_profile_diff(commands):
    command = commands.add_parser(
        'profile-diff', help='compare two audio profiles and plan a safe change', allow_abbrev=False,
        description='Show what differs between two audio profiles and whether a protection is lost, make an ordered '
                    'checklist for the change, or audit such a result. Read-only: writes nothing, plays nothing and '
                    'applies nothing.',
        epilog='The input is a JSON object with before and after; for `audit` it has inputs and result. Exit status: 0 '
               'for the status pass or warn, 1 for the status fail, a blocked plan, or if a file cannot be read or is '
               'not JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'profile_diff_command', run_profile_diff, (
        ('diff', 'what changes from before to after, and which protections get weaker'),
        ('plan', 'an ordered checklist for the change with a way back, or why it is blocked'),
        ('audit', 'compute a diff or plan again from its inputs and check it')))


def add_power(commands):
    command = commands.add_parser(
        'power', help='check the load of a branch circuit, and find the cause of hum', allow_abbrev=False,
        description='Add up what shares one branch circuit and give the switching order, rank the causes of hum with '
                    'safe remedies, or audit such a result. Read-only: writes nothing, switches nothing and applies '
                    'nothing, and never suggests lifting the safety earth.',
        epilog='The input is a JSON object. `budget` needs loads and takes circuit, voltage_v, breaker_amps, length_m, '
               'wire_awg and gfci. `ground-loop` needs interconnect and symptom or observed_hz, and takes mains_hz, '
               'ac_circuits, usb_connection, cable_tv_or_antenna_connected, parallel_power_cable_run_m and '
               'proposed_fixes. `audit` takes the whole JSON result of either, or an object with only plan that holds '
               'it. Exit status: 0 for the verdict pass or warn, 1 for the verdict fail, which includes anything '
               '`audit` cannot confirm, or if a file cannot be read or is not JSON, 2 on a usage error or a refused '
               'value.')
    _add_advisor_actions(command, 'power_command', run_power, (
        ('budget', 'load, starting current and voltage drop of a circuit, and the switching order'),
        ('ground-loop', 'likely causes of hum or buzz, safe remedies, and a check of proposed fixes'),
        ('audit', 'compute a budget or ground-loop result again from its inputs and check it')))


def add_noise_floor(commands):
    command = commands.add_parser(
        'noise-floor', help='check background noise and the daily noise dose', allow_abbrev=False,
        description='Rate the background noise and what it masks, add up the noise dose of a day, or audit such a '
                    'result. Read-only: writes nothing, plays nothing, applies nothing, and never suggests playing '
                    'louder.',
        epilog='The input is a JSON object. `floor` needs one of preset, octave_bands_db and ambient_dba, and takes '
               'ambient_dbc, target_listening_dba, session_minutes and safe_ceiling_dba. `exposure` needs segments, '
               'and takes target_spl_dba and hearing_protection_nrr. `audit` takes the whole JSON result of either; it '
               'passes a genuine result with a warning even if that has the status fail. Exit status: 0 for the status '
               'pass or warn, 1 for the status fail, or if a file cannot be read or is not JSON, 2 on a usage error or '
               'a refused value.')
    _add_advisor_actions(command, 'noise_floor_command', run_noise_floor, (
        ('floor', 'how loud the background noise is, what it masks, and the dose of a session'),
        ('exposure', 'the noise dose of a day of several segments, and the time that remains'),
        ('audit', 'compute a floor or exposure result again from its inputs and check it')))


def add_enclosure(commands):
    command = commands.add_parser(
        'enclosure', help='design, compare or audit sealed and ported speaker cabinets', allow_abbrev=False,
        description='Work out a sealed or ported cabinet for a driver, rank several of them, or audit a proposed one. '
                    'Read-only: writes nothing, plays nothing and applies nothing.',
        epilog='The input is a JSON object. `design` needs preset or driver, and takes alignment, vb_liters, fb_hz, '
               'port, input_power_watts, subsonic_hpf_hz, subsonic_hpf_type and target_qtc. `compare` needs '
               'candidates, 2 to 6 such objects with an optional name, and takes goal. `audit` takes the inputs of a '
               'design or its whole JSON result, or an object with only plan that holds one. Exit status: 0 for the '
               'verdict pass or warn, or if `compare` finds a safe candidate, 1 for the verdict fail, if no candidate '
               'is safe, or if a file cannot be read or is not JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'enclosure_command', run_enclosure, (
        ('design', 'size, response, port, subsonic filter and power limits of one cabinet'),
        ('compare', 'rank 2 to 6 cabinets for a goal'),
        ('audit', 'work out a proposed cabinet again from its inputs and check it')))


def add_bom(commands):
    command = commands.add_parser(
        'bom', help='check whether audio hardware fits together and what it costs', allow_abbrev=False,
        description='Check a chain of DAC, amplifiers, speakers and cables, compare a bill of materials with a budget, '
                    'or audit such a result. Read-only: writes nothing, plays nothing, applies nothing and buys '
                    'nothing.',
        epilog='The input is a JSON object. `chain` needs topology, dac, amps and speakers, and takes cables, '
               'bringup_accessories, distance_m and f_protect_hz. `budget` needs items, budget_usd and topology, and '
               'takes measurement_mic and tweeter_protection_cap. `audit` takes an object with kind (signal_chain or '
               'bom_budget), inputs, the input of that action, and result, its whole JSON result, or an object with '
               'only plan that holds these three; it passes a genuine result with a warning even if that has the '
               'status fail. Exit status: 0 for the status pass or warn, 1 for the status fail, or if a file cannot be '
               'read or is not JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'bom_command', run_bom, (
        ('chain', 'channels, loads, power, levels, cables and tweeter protection of a signal chain'),
        ('budget', 'the cost against a budget, what is missing and what could be left out'),
        ('audit', 'compute a chain or budget result again from its inputs and check it')))


def add_dsp_linter(commands):
    command = commands.add_parser(
        'dsp-linter', help='the same as lint-dsp, with configuration and options in one JSON object',
        allow_abbrev=False,
        description='Check a CamillaDSP configuration for speaker safety, show the response of its outputs, or compare '
                    'two configurations, like `lint-dsp`, but with the options in the input. Read-only: writes '
                    'nothing, plays nothing, applies nothing.',
        epilog='The input is a JSON object. `check` needs config, `diff` needs before_config and after_config, and '
               'both take sample_rate_hz, speaker_mode, tweeter_channels, tweeter_hpf_floor_hz, ported_sub_channels, '
               'port_tuning_hz and max_gain_db. `response` needs config and takes sample_rate_hz and frequencies_hz. '
               'Exit status: 0 for the verdict pass or warn, 1 for the verdict fail, or if a file cannot be read, is '
               'not JSON or has a configuration that cannot be calculated, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'dsp_linter_command', run_dsp_linter, (
        ('check', 'judge one configuration'),
        ('response', 'magnitude and phase of every output'),
        ('diff', 'compare two configurations and their safety')))


def add_listening_test(commands):
    command = commands.add_parser(
        'listening-test', help='plan and judge blind listening tests', allow_abbrev=False,
        description='Match the levels of configurations by cuts only, plan a blind test, judge its answers, or audit '
                    'such a result. Read-only: writes nothing, plays nothing, applies nothing, and never suggests a '
                    'boost.',
        epilog='The input is a JSON object. `level-match` needs configs, 2 to 6 objects with id, label and '
               'measured_spl_db or measured_lufs, and takes tolerance_db and max_cut_db. `plan` needs nothing and '
               'takes test_type (abx, ab_preference or abc_hr), trials, alpha, target_power, expected_accuracy, seed, '
               'listening_spl_dba, clip_seconds, rest_seconds and configs; only its JSON output has the answer key. '
               '`evaluate` needs trials, and correct, or for ab_preference prefer_a and prefer_b, and takes test_type '
               'and alpha. `audit` takes the whole JSON result of any of them, or an object with only plan that holds '
               'it. Exit status: 0 for the status pass or warn, 1 for the status fail, or if a file cannot be read or '
               'is not JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'listening_test_command', run_listening_test, (
        ('level-match', 'the cuts that make every configuration as loud as the quietest one'),
        ('plan', 'number of trials, blind schedule and sound exposure of a test'),
        ('evaluate', 'what the answers of a finished test show'),
        ('audit', 'compute a result again from its inputs and check it')))


def add_maintenance(commands):
    command = commands.add_parser(
        'maintenance', help='check drift from the baseline and what maintenance is due', allow_abbrev=False,
        description='Compare a checkup of today with the baseline, say which maintenance task is due, or audit such a '
                    'result. Read-only: writes nothing, plays nothing and applies nothing.',
        epilog='The input is a JSON object. `drift` needs baseline and current, two objects with at least one metric '
               'in common: spl_db, thd_pct, noise_floor_dbfs, channel_balance_db, crossover_phase_shift_deg and '
               'usb_xruns_per_hour. `schedule` needs at least one of days_since_amp_dust_clean, '
               'days_since_terminal_check, days_since_gfci_test, days_since_baseline_sweep, days_since_config_backup '
               'and environment_class (conditioned, unconditioned_mild or unconditioned_dusty_humid); a task without '
               'a record is due now. `audit` takes an object with inputs, the input of that action, and result, its '
               'whole JSON result, or an object with only plan that holds these two; it passes a genuine result with a '
               'warning even if that has the status fail. Exit status: 0 for the status pass or warn, 1 for the status '
               'fail, or if a file cannot be read or is not JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'maintenance_command', run_maintenance, (
        ('drift', 'what changed since the baseline, the likely causes and what to inspect'),
        ('schedule', 'which maintenance and safety tasks are due'),
        ('audit', 'compute a drift or schedule result again from its inputs and check it')))


def add_rack_thermal(commands):
    command = commands.add_parser(
        'rack-thermal', help='check the heat and the ventilation of an amplifier rack', allow_abbrev=False,
        description='Add up the heat of the devices in a rack, check the ventilation of its cabinet, or audit such a '
                    'result. Read-only: writes nothing, plays nothing, applies nothing and switches no fan.',
        epilog='The input is a JSON object. `heat-load` needs devices, a list of objects with kind and, by kind, '
               'rated_output_w, load_w, idle_w or heat_w. `ventilation` needs devices or total_heat_w, and takes '
               'target_max_internal_c, dust_filter_class, intake_exhaust_layout, vent_area_cm2, fan_cfm, fan_count '
               'and fan_dba_at_1m. Both take ambient_c or ambient_f, cabinet_width_mm, cabinet_height_mm and '
               'cabinet_depth_mm or cabinet_volume_l, cabinet_surface_m2 and cabinet_material. `audit` takes an object '
               'with inputs, the input of that action, and result, its whole JSON result, or an object with only plan '
               'that holds these two; it passes a genuine result with a warning even if that has the status fail. Exit '
               'status: 0 for the status pass or warn, 1 for the status fail, or if a file cannot be read or is not '
               'JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'rack_thermal_command', run_rack_thermal, (
        ('heat-load', 'the heat of every device, and whether the closed cabinet can lose it'),
        ('ventilation', 'the airflow a cabinet needs and how warm it gets inside'),
        ('audit', 'compute a heat load or ventilation result again from its inputs and check it')))


def add_environment(commands):
    command = commands.add_parser(
        'environment', help='check what temperature, humidity and dust do to sound and equipment', allow_abbrev=False,
        description='Work out how the climate moves the sound, whether the equipment may be switched on in it, what '
                    'changes between two seasons, or audit such a result. Read-only: writes nothing, plays nothing, '
                    'applies nothing, and never suggests a boost.',
        epilog='The input is a JSON object. `air` and `evaluate` need ambient_temp_c and relative_humidity_pct, and '
               'take baseline_temp_c, baseline_humidity_pct, pressure_kpa and distance_m. `air` also takes '
               'room_modes_hz and port_tuning_hz. `evaluate` also takes equipment_surface_temp_c, amp_max_ambient_c, '
               'amp_min_operating_c, amp_topology, enclosure_type, surround_material, dust_class, '
               'equipment_ip_rating, has_fan_or_filter, ventilation_clearance_cm and duty_hours. `seasons` needs '
               'winter and summer, or baseline and current, each an input of `evaluate`, and takes room_modes_hz, '
               'port_tuning_hz and what both seasons share. `audit` takes the whole JSON result of any of them, or an '
               'object with only plan that holds it; it passes a genuine result with a warning even if that has the '
               'status fail. Exit status: 0 for the status pass or warn, 1 for the status fail, or if a file cannot be '
               'read or is not JSON, 2 on a usage error or a refused value.')
    _add_advisor_actions(command, 'environment_command', run_environment, (
        ('air', 'speed of sound, room modes, port tuning and treble absorption in a climate'),
        ('evaluate', 'whether a climate is safe for the equipment, and how far to hold it back'),
        ('seasons', 'compare two climates, such as winter and summer'),
        ('audit', 'compute a result again from its inputs and check it')))


def add_cabling(commands):
    command = commands.add_parser(
        'cabling', help='check speaker wire gauge, cable loss and hum risk', allow_abbrev=False,
        description='Work out what a run of speaker cable or a signal cable costs and whether it suits the run, or '
                    'audit such a result. Read-only: writes nothing, plays nothing and applies nothing.',
        epilog='The input is a JSON object. `speaker-run` needs awg (10 to 22), nominal_impedance_ohm and either '
               'length_m or length_ft, one way, and takes conductor (copper or cca), min_impedance_ohm, '
               'amp_damping_factor, continuous_power_w, routing (exposed, in_wall, conduit or overhead_garage) and '
               'jacket_rating (none, cl2, cl3, cmr or plenum). `interconnect` needs topology (balanced_xlr, '
               'balanced_trs, unbalanced_rca or unbalanced_ts), source_impedance_ohm, capacitance_pf_per_m, '
               'parallel_ac_exposure (none, near_120v_branch, near_240v_compressor_or_welder or fluorescent_ballast) '
               'and either length_m or length_ft, and takes load_impedance_ohm. `audit` takes an object with inputs, '
               'the input of that action, and result, its whole JSON result, or an object with only plan that holds '
               'these two; it passes a genuine result with a warning even if that has the status fail. Exit status: 0 '
               'for the status pass or warn, 1 for the status fail, or if a file cannot be read or is not JSON, 2 on a '
               'usage error or a refused value.')
    _add_advisor_actions(command, 'cabling_command', run_cabling, (
        ('speaker-run', 'the loss, the damping and the gauge of a run of speaker cable'),
        ('interconnect', 'the treble loss and the hum risk of a signal cable'),
        ('audit', 'compute a speaker run or interconnect result again from its inputs and check it')))


def build_parser():
    parser = argparse.ArgumentParser(prog='garage-audio', description='Check and inspect a Garage Audio host.')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    command = commands.add_parser('version', help='print the package version')
    command.set_defaults(run=run_version)

    command = commands.add_parser(
        'doctor', help='check this host and say how to fix what is missing',
        description='Read-only checks. Changes nothing, opens no sound device and prints no secrets.',
        epilog='Exit status: 0 if no check failed (warnings do not count), 1 if any did, 2 on a usage error.')
    command.add_argument('--json', action='store_true', help='print JSON')
    command.add_argument('--config', metavar='PATH', help='boot configuration to check (default: '
                         'GARAGE_AUDIO_BOOT_CONFIG, then /etc/garage-audio/audio-boot.json)')
    command.add_argument('--phase', choices=('preinstall', 'installed', 'running'),
                         help='how far along the host should be: preinstall skips service checks, installed requires '
                              'the boot configuration, running also requires configured services to answer')
    command.set_defaults(run=run_doctor)

    command = commands.add_parser('status', help='show whether this host is set up and its last recorded state')
    command.add_argument('--json', action='store_true', help='print JSON')
    command.set_defaults(run=run_status)

    add_status_page(commands)

    command = commands.add_parser(
        'init', help='write configuration candidates for review', allow_abbrev=False,
        description='Write configuration candidates, filled in from the examples, into a directory for review. '
                    'Needs no root and no DAC, installs nothing and starts nothing. Asks for missing values only on '
                    'a terminal; otherwise it uses the documented defaults and says which.',
        epilog='The same answers give the same files. A generated carrier MAC is recorded in answers.json and reused '
               'by later runs into the same directory. Exit status: 0 on success, 1 if existing files differ and '
               'were left alone, 2 on an invalid value.')
    command.add_argument('--output', metavar='DIR', default='garage-audio-setup',
                         help='where to write (default: ./garage-audio-setup)')
    command.add_argument('--dashboard-only', action='store_true',
                         help='write only what the dashboard needs and print the commands that start it, without a DAC')
    command.add_argument('--install-root', metavar='PATH', help='install root on the audio host')
    command.add_argument('--parent-interface', metavar='NAME', help='wired network interface of the audio host')
    command.add_argument('--lan-ip', metavar='IP', help='LAN address of the audio host')
    command.add_argument('--carrier-mac', metavar='MAC',
                         help='locally administered MAC for the carrier (default: generate one)')
    command.add_argument('--answers', metavar='FILE',
                         help='JSON object with install_root, parent_interface, lan_ip and carrier_mac, all optional; '
                              'asks nothing. Options win over the file')
    command.add_argument('--force', action='store_true', help='replace files this command wrote earlier')
    command.add_argument('--dry-run', action='store_true', help='show what would be written; write nothing')
    command.add_argument('--json', action='store_true', help='print JSON and ask nothing')
    command.add_argument('--source', metavar='DIR', help='checkout with the example files (default: found by itself)')
    command.set_defaults(run=run_init)

    add_backup(commands)
    add_restore(commands)
    add_support_bundle(commands)
    add_tune(commands)
    add_bundle(commands)
    add_routing(commands)
    add_target(commands)
    add_room_modes(commands)
    add_decay(commands)
    add_multisub(commands)
    add_loudness(commands)
    add_sync(commands)
    add_gain_staging(commands)
    add_mic_check(commands)
    add_limiter(commands)
    add_treatment(commands)
    add_lint_dsp(commands)
    add_coverage(commands)
    add_imaging(commands)
    add_phase(commands)
    add_profile_diff(commands)
    add_power(commands)
    add_noise_floor(commands)
    add_enclosure(commands)
    add_bom(commands)
    add_dsp_linter(commands)
    add_listening_test(commands)
    add_maintenance(commands)
    add_rack_thermal(commands)
    add_environment(commands)
    add_cabling(commands)

    add_mcp_config(commands, 'mcp-config')
    group = commands.add_parser('mcp', help='same as mcp-config, spelled `mcp config`')
    add_mcp_config(group.add_subparsers(dest='mcp_command', required=True, metavar='COMMAND'), 'config')
    return parser


def main(argv=None, host=None):
    args = build_parser().parse_args(argv)
    try:
        code = args.run(args, host)
        sys.stdout.flush()
        return code
    except KeyboardInterrupt:
        print('\ngarage-audio: interrupted', file=sys.stderr)
        return 130
    except BrokenPipeError:
        # The reader (head, less) left. Keep the flush at exit from failing again.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141  # as if ended by SIGPIPE, so that a cut-off report never looks like success


if __name__ == '__main__':
    sys.exit(main())
