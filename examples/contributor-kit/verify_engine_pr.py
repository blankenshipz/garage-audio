#!/usr/bin/env python3
"""Preflight for a pull request that adds an engine, an advisor or a test. Standard library only.

It reads the lists that the repository already keeps, and never has a copy of them:

* TESTS and LIVE_VARIABLES in scripts/run-synthetic-tests,
* LIVE, HELPERS, HELPER_PATTERN, UNREVIEWED, UNREVIEWED_MAX, WORKFLOW and JOB in tests/test_inventory.py,
* the test files named in that CI job.

These files are parsed, not run. Without --fast it also runs three read-only checks: check-no-host-values.py,
check-mcp-docs.py and gen-audio-boot-inputs.py --check. With --engine it imports that module and runs its --help, each
in a child process, so use it for code that you have read.

It runs no test, opens no audio device and changes no file. A pass does not say that an engine is correct or safe.

Exit status: 0 if nothing failed, 1 if a check failed, 2 for wrong arguments or a directory that is not this repository.
"""
import argparse
import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SCHEMA_VERSION = 1
KIND = 'contributor_preflight'
RUNNER = 'scripts/run-synthetic-tests'
INVENTORY = 'tests/test_inventory.py'
# tests/thermal_compression_advisor.py and tests/port_velocity_advisor.py look for these neighbours in the runner.
ADJACENT = ('group_delay_advisor.py', 'thermal_compression_advisor.py', 'port_velocity_advisor.py')
SCRIPTS = (
    ('host_values', 'No host-specific values', ('scripts/check-no-host-values.py',)),
    ('mcp_docs', 'MCP guide lists every tool', ('scripts/check-mcp-docs.py',)),
    ('boot_inputs', 'Installer manifest matches the tree', ('scripts/gen-audio-boot-inputs.py', '--check')),
)
ENGINE_NAME = re.compile(r'garage_audio(?:\.[A-Za-z_][A-Za-z0-9_]*)+')
SCRIPT_TIMEOUT_S, ENGINE_TIMEOUT_S, OUTPUT_LINES = 120, 30, 15
IMPORT = 'import importlib, sys; importlib.import_module(sys.argv[1])'


class PreflightError(ValueError):
    """The request cannot be carried out at all: exit status 2."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class SourceError(ValueError):
    """A file of the repository does not have the expected form: a failed check."""


def result(check, title, status, detail, problems=()):
    return {'id': check, 'title': title, 'status': status, 'detail': detail, 'problems': list(problems)}


def judged(check, title, problems, detail):
    return result(check, title, 'fail' if problems else 'pass',
                  f'{len(problems)} problem(s)' if problems else detail, problems)


# ---- reading the lists of the repository, without running them

def read(root, name):
    try:
        return (root / name).read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as error:
        raise SourceError(f'{name}: cannot be read ({type(error).__name__})') from None


def constants(root, name, wanted):
    """Top-level literals of a Python file. re.compile('...') counts as the text of its pattern."""
    try:
        tree = ast.parse(read(root, name))
    except (SyntaxError, ValueError) as error:
        raise SourceError(f'{name}: is not valid Python (line {getattr(error, "lineno", None)})') from None
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
            continue
        key, value = node.targets[0].id, node.value
        if key not in wanted:
            continue
        if isinstance(value, ast.Call) and ast.unparse(value.func) == 're.compile' and len(value.args) == 1:
            value = value.args[0]
        try:
            found[key] = ast.literal_eval(value)
        except ValueError:
            raise SourceError(f'{name}: {key} is not a plain literal') from None
        if not isinstance(found[key], wanted[key]):
            raise SourceError(f'{name}: {key} has an unexpected type')
        if isinstance(found[key], tuple) and not all(isinstance(item, str) for item in found[key]):
            raise SourceError(f'{name}: {key} must hold only texts')
    missing = [key for key in wanted if key not in found]
    if missing:
        raise SourceError(f'{name}: no top-level {", ".join(missing)}')
    return found


def runner_lists(root):
    return constants(root, RUNNER, {'TESTS': tuple, 'LIVE_VARIABLES': tuple})


def dependency_tests(root, workflow, job):
    """Test files named in one CI job, read the way tests/test_inventory.py does; comments do not count."""
    found = re.search(rf'^  {re.escape(job)}:[^\n]*\n(.*?)(?=^ {{0,2}}[^\s#]|\Z)', read(root, workflow), re.M | re.S)
    if not found:
        raise SourceError(f'{workflow}: no {job} job')
    return set(re.findall(r'\btests/([\w-]+\.py)\b', re.sub(r'(^|\s)#[^\n]*', r'\1', found[1])))


# ---- static checks

def check_adjacency(tests):
    problems = [f'{name} is listed {tests.count(name)} times, not once' for name in ADJACENT if tests.count(name) != 1]
    if not problems:
        start = tests.index(ADJACENT[0])
        if tests[start:start + len(ADJACENT)] != ADJACENT:
            places = ', '.join(f'{name} at {tests.index(name) + 1}' for name in ADJACENT)
            problems.append(f'not adjacent and in order: {places}. Add new tests at the END of TESTS in {RUNNER}')
    return judged('advisor_adjacency', 'Advisor tests stay adjacent', problems, ' -> '.join(ADJACENT))


def check_inventory(root, tests):
    lists = constants(root, INVENTORY, {'LIVE': tuple, 'HELPERS': tuple, 'UNREVIEWED': tuple, 'UNREVIEWED_MAX': int,
                                        'HELPER_PATTERN': str, 'WORKFLOW': str, 'JOB': str})
    try:
        helper = re.compile(lists['HELPER_PATTERN'])
    except re.error:
        raise SourceError(f'{INVENTORY}: HELPER_PATTERN is not a valid pattern') from None
    files = {path.name for path in (root / 'tests').glob('*.py')}
    dependency = dependency_tests(root, lists['WORKFLOW'], lists['JOB'])
    by_hand = [*lists['LIVE'], *lists['HELPERS'], *lists['UNREVIEWED']]
    automatic = set(tests) | dependency
    listed = automatic | set(by_hand)
    problems = [f'tests/{name} is in no group: add it at the end of TESTS in {RUNNER}'
                for name in sorted(files - listed) if not helper.search(name)]
    problems += [f'tests/{name} is listed, but does not exist' for name in sorted(listed - files)]
    problems += [f'{name} is listed twice in TESTS' for name in sorted({n for n in tests if tests.count(n) > 1})]
    problems += [f'{name} is listed twice in {INVENTORY}' for name in sorted({n for n in by_hand if by_hand.count(n) > 1})]
    for group in ('LIVE', 'UNREVIEWED'):
        problems += [f'{name} is in {group}, but is also run automatically'
                     for name in sorted(set(lists[group]) & automatic)]
    if len(lists['UNREVIEWED']) > lists['UNREVIEWED_MAX']:
        problems.append(f'UNREVIEWED in {INVENTORY} grew above UNREVIEWED_MAX: classify the new file instead')
    return judged('test_inventory', 'Every test file is classified', problems,
                  f'{len(files)} files, {len(tests)} of them in the synthetic runner')


# ---- checks that start a process

def run(root, argv, timeout, live=()):
    """(exit status or None, output, stdout). Variables that switch live checks on are not passed through."""
    env = {key: value for key, value in os.environ.items() if key not in live}
    env.update(PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE='1')
    try:
        done = subprocess.run(argv, cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, f'no result after {timeout} s', ''
    except OSError as error:
        return None, f'could not be started ({type(error).__name__})', ''
    out, err = (text.decode('utf-8', 'replace') for text in (done.stdout, done.stderr))
    return done.returncode, out + err, out


def excerpt(root, text):
    """The last lines, without the local paths of the checkout and the home directory."""
    for path, label in ((str(root), '<repo>'), (str(Path.home()), '~')):
        if len(path) > 1:
            text = text.replace(path, label)
    return [line.rstrip() for line in text.splitlines() if line.strip()][-OUTPUT_LINES:]


def check_scripts(root, fast, live):
    for check, title, command in SCRIPTS:
        shown = 'python3 ' + ' '.join(command)
        if not (root / command[0]).is_file():
            yield result(check, title, 'fail', 'script not found', [f'{command[0]} does not exist'])
        elif fast:
            yield result(check, title, 'skip', f'not run with --fast: {shown}')
        else:
            status, output, _ = run(root, [sys.executable, '-B', *command], SCRIPT_TIMEOUT_S, live)
            if status == 0:
                yield result(check, title, 'pass', shown)
            else:
                yield result(check, title, 'fail', f'{shown}: ' + ('no exit status' if status is None else
                                                                 f'exit {status}'), excerpt(root, output))


def check_untracked(root):
    """check-no-host-values.py reads only files that Git knows, so its pass can miss a new file."""
    check, title = 'untracked_files', 'Git knows every new file'
    status, _, out = run(root, ['git', 'ls-files', '-z', '--others', '--exclude-standard'], ENGINE_TIMEOUT_S)
    if status != 0:
        return result(check, title, 'warn', 'git could not list untracked files')
    names = [name for name in out.split('\0') if name]
    if names:
        shown = [ascii(name)[1:-1] for name in names[:OUTPUT_LINES]]
        if len(names) > len(shown):
            shown.append(f'and {len(names) - len(shown)} more')
        return result(check, title, 'warn', 'the host-value check did not read these; run "git add -N ." and repeat', shown)
    return result(check, title, 'pass', 'no untracked files')


def check_engine(root, module, live):
    """Import a planning engine and ask for its help. Two results."""
    titles = {'engine_import': f'{module} can be imported', 'engine_help': f'{module} --help answers'}

    def stopped(check, detail, problems=()):
        rest = [result('engine_help', titles['engine_help'], 'skip', 'the import failed')] * (check == 'engine_import')
        return [result(check, titles[check], 'fail', detail, problems), *rest]
    path = root.joinpath(*module.split('.')).with_suffix('.py')
    name = path.relative_to(root).as_posix()
    if not path.is_file():
        return stopped('engine_import', 'module not found', [f'{name} does not exist'])
    status, output, _ = run(root, [sys.executable, '-B', '-c', IMPORT, module], ENGINE_TIMEOUT_S, live)
    if status != 0:
        return stopped('engine_import', 'the import failed', excerpt(root, output))
    imported = result('engine_import', titles['engine_import'], 'pass', name)
    # Without both of these --help would be ignored, and the module might do its real work instead.
    tree = ast.parse(path.read_bytes())
    guard = any(isinstance(node, ast.If) and '__name__' in ast.unparse(node.test) for node in tree.body)
    parser = any(isinstance(node, (ast.Import, ast.ImportFrom)) and 'argparse' in ast.unparse(node)
                 for node in ast.walk(tree))
    if not guard or not parser:
        return [imported, *stopped('engine_help', 'no command line of its own, so it was not started', [
            f'{name} needs argparse and an "if __name__ == \'__main__\'" block; '
            'leave out --engine if its command is only in garage_audio/cli.py'])]
    status, output, out = run(root, [sys.executable, '-B', '-m', module, '--help'], ENGINE_TIMEOUT_S, live)
    if status != 0 or 'usage:' not in out.lower():
        detail = 'no exit status' if status is None else f'exit {status}' if status else 'no usage text on stdout'
        return [imported, *stopped('engine_help', detail, excerpt(root, output))]
    return [imported, result('engine_help', titles['engine_help'], 'pass', f'python3 -m {module} --help')]


# ---- report

def repository(path):
    try:
        root = Path(path).resolve()
        found = all((root / name).is_file() for name in (RUNNER, INVENTORY))
    except (OSError, ValueError, RuntimeError):
        found = False
    if not found:
        raise PreflightError('not_a_repository', f'--repo-root: needs {RUNNER} and {INVENTORY}; '
                                                 'run this from the root of a garage-audio checkout')
    return root


def engine_module(name):
    if not ENGINE_NAME.fullmatch(name):
        raise PreflightError('invalid_engine', '--engine: must look like garage_audio.<module>')
    if name.split('.')[1].startswith('audio_'):
        raise PreflightError('hardware_path', '--engine: garage_audio.audio_* is the hardware path, not a planning '
                                              'engine, and is never started here')
    return name


def preflight(repo_root='.', *, fast=False, engine=None):
    """Run the checks and return the report. Raises PreflightError if they cannot start."""
    root, module = repository(repo_root), None if engine is None else engine_module(engine)
    checks, live = [], ()
    try:
        lists = runner_lists(root)
    except SourceError as error:
        checks.append(result('runner_lists', 'Test runner can be read', 'fail', 'its lists were not found', [str(error)]))
    else:
        tests, live = lists['TESTS'], lists['LIVE_VARIABLES']
        checks += [result('runner_lists', 'Test runner can be read', 'pass', f'{len(tests)} tests in {RUNNER}'),
                   check_adjacency(tests)]
        try:
            checks.append(check_inventory(root, tests))
        except SourceError as error:
            checks.append(result('test_inventory', 'Every test file is classified', 'fail', 'a list was not found',
                                 [str(error)]))
    checks += check_scripts(root, fast, live)
    if not fast:
        checks.append(check_untracked(root))
    if module:
        checks += check_engine(root, module, live)
    summary = {status: sum(item['status'] == status for item in checks) for status in ('pass', 'fail', 'warn', 'skip')}
    ok = not summary['fail']
    return {'schema_version': SCHEMA_VERSION, 'kind': KIND, 'mode': 'fast' if fast else 'full', 'engine': module,
            'ok': ok, 'exit_code': 0 if ok else 1, 'summary': summary, 'checks': checks}


def text(report):
    lines = [f"Contributor preflight ({report['mode']})", '']
    for item in report['checks']:
        lines.append(f"{item['status'].upper():<4}  {item['title']}: {item['detail']}")
        lines += ['        ' + problem for problem in item['problems']]
    counts = report['summary']
    lines += ['', f"{'PASS' if report['ok'] else 'FAIL'}: {counts['pass']} passed, {counts['fail']} failed, "
                  f"{counts['warn']} warnings, {counts['skip']} skipped"]
    if report['ok']:
        lines.append('This ran no tests. Next: python3 scripts/run-synthetic-tests <your_test>.py test_inventory.py docs_links.py')
    return '\n'.join(lines)


def emit(output):
    """Print; a reader that leaves early, such as head, does not change the exit status."""
    try:
        print(output, flush=True)
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0], epilog=__doc__.strip().split('\n\n')[-1],
                                     allow_abbrev=False)
    parser.add_argument('--repo-root', default='.', metavar='DIR', help='root of the checkout (default: current directory)')
    parser.add_argument('--fast', action='store_true', help='only the static checks; do not run the three scripts')
    parser.add_argument('--engine', metavar='MODULE', help='also import garage_audio.<module> and run its --help')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    args = parser.parse_args(argv)
    try:
        report = preflight(args.repo_root, fast=args.fast, engine=args.engine)
    except PreflightError as error:
        if args.json:
            emit(json.dumps({'schema_version': SCHEMA_VERSION, 'kind': KIND, 'ok': False, 'exit_code': 2,
                             'error': {'code': error.code, 'message': str(error)}}, indent=2))
        else:
            print(f'error: {error}', file=sys.stderr)
        return 2
    emit(json.dumps(report, indent=2) if args.json else text(report))
    return report['exit_code']


if __name__ == '__main__':
    sys.exit(main())
