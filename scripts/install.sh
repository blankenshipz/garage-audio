#!/usr/bin/env bash
# Prepare a Garage Audio setup from this checkout: write configuration candidates, then
# check the host. Runs as an ordinary user. Never uses sudo, never starts a service or
# audio, and installs nothing outside the directories you name.
set -euo pipefail
unset CDPATH

usage() {
    cat <<'USAGE'
Usage: scripts/install.sh [--venv DIR] [--dry-run] [INIT OPTIONS]

Runs "garage-audio init" and then "garage-audio doctor --phase preinstall".

  --venv DIR   create or reuse a virtual environment there and install the
               garage-audio command into it (pip may download its build tools)
  --dry-run    write nothing; show what would be done
  -h, --help   show this help

Every other option goes to "garage-audio init", for example:
  scripts/install.sh --output ~/garage-setup --lan-ip 192.0.2.10
  scripts/install.sh --dashboard-only

PYTHON selects the interpreter (default python3; 3.13 or newer is needed).
Exit status: that of the first step that failed, otherwise 0.

All init options:
USAGE
}

say() { printf '%s\n' "$*" >&2; }

checkout=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
python=${PYTHON:-python3}
venv='' dry_run=false help=false
init_args=()
while (($#)); do
    case $1 in
        --venv) (($# > 1)) && [[ -n $2 ]] || { say 'install.sh: --venv needs a directory'; exit 2; }
                venv=$2; shift ;;
        --venv=?*) venv=${1#--venv=} ;;
        --dry-run) dry_run=true; init_args+=("$1") ;;
        -h|--help) help=true ;;
        *) init_args+=("$1") ;;
    esac
    shift
done

if [[ ! -f $checkout/garage_audio/cli.py || ! -f $checkout/.env.example ]]; then
    say "install.sh: $checkout is not a complete Garage Audio checkout"; exit 1
fi
if ! command -v -- "$python" >/dev/null; then
    say "install.sh: $python not found. Install Python 3.13 or newer, or set PYTHON."; exit 1
fi
if ! "$python" -c 'import sys; sys.exit(sys.version_info < (3, 13))'; then
    say "install.sh: Python 3.13 or newer is needed; $python is older. Set PYTHON to a newer one."; exit 1
fi

# -B writes no bytecode into the checkout; -P keeps the working directory off the import path.
export PYTHONPATH="$checkout"
garage_audio=("$python" -B -P -m garage_audio.cli)

if $help; then
    usage
    exec "${garage_audio[@]}" init --help
fi

if [[ -n $venv ]]; then
    if $dry_run; then
        say "Would create or reuse the virtual environment $venv and install garage-audio into it."
    else
        if [[ ! -f $venv/pyvenv.cfg ]]; then
            if [[ -e $venv && -n $(ls -A -- "$venv") ]]; then
                say "install.sh: $venv exists and is not a virtual environment"; exit 1
            fi
            "$python" -m venv -- "$venv"
        fi
        # --no-deps: these commands need only the standard library.
        if "$venv/bin/python" -m pip install --quiet --no-deps --editable "$checkout" >&2; then
            garage_audio=("$venv/bin/garage-audio")
            say "Installed: $venv/bin/garage-audio"
        else
            say 'Could not install the package (see above). Continuing from the checkout instead.'
        fi
    fi
fi

"${garage_audio[@]}" init --source "$checkout" ${init_args[@]+"${init_args[@]}"}

if $dry_run; then
    say 'Would then check this host: garage-audio doctor --phase preinstall'
    exit 0
fi
printf '\nChecking this host:\n'
status=0
"${garage_audio[@]}" doctor --phase preinstall || status=$?
if ((status)); then
    say 'The candidates were written, but the host is not ready. Fix the [FAIL] items above, then check again.'
fi
if [[ ${garage_audio[0]} == "$python" ]]; then
    say "To run the command again: PYTHONPATH=$(printf %q "$checkout") $(printf %q "$python") -m garage_audio.cli doctor"
fi
exit "$status"
