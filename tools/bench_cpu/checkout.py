"""Which commit a measured checkout is at."""
import subprocess
from pathlib import Path


def commit(folder):
    """The checkout's short commit, or None when the folder is not the top of a git checkout. Local changes, such as the
    test patch, do not change it."""
    try:
        r = subprocess.run(['git', '-C', str(folder), 'rev-parse', '--show-toplevel', '--short=10', 'HEAD'],
                           capture_output=True, text=True, encoding='utf-8')
    except OSError:
        return None
    lines = r.stdout.split('\n')
    if r.returncode or Path(lines[0]).resolve() != Path(folder).resolve():
        return None
    return lines[1]
