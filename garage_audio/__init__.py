"""Fail-closed garage audio controls."""


def __getattr__(name):
    # Resolved on first use, not imported here: the root bootstrap bundles (scripts/provision.py,
    # install-ma-enrollment.py, approve-audio-change) ship or trust this file without _version.py.
    if name in ('__version__', 'version'):
        from . import _version
        return getattr(_version, name)
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
