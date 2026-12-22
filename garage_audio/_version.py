"""The package version. ``__version__`` below is the only version literal; pyproject.toml reads it.

Standard library only and free of package imports, because setuptools reads this file at build time.
"""
import importlib.metadata

__version__ = '0.1.0'
DISTRIBUTION = 'garage-audio'


def version():
    """The installed distribution's version, or the literal where nothing is installed
    (a checkout, or the dashboard image, which only copies the source)."""
    try:
        return importlib.metadata.version(DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return __version__
