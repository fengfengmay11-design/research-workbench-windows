"""Run a foreground acceptance command with a disposable workbench data root."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


def stop(signum, frame):
    raise SystemExit(128 + signum)


def main(args):
    if not args:
        raise SystemExit('Usage: python3 scripts/test_session.py COMMAND [ARG ...]')
    with tempfile.TemporaryDirectory(prefix='workbench-test-') as directory:
        root = Path(directory).resolve()
        (root / '.workbench-test-session').touch()
        env = dict(os.environ, WORKBENCH_DATA_ROOT=str(root))
        child = subprocess.Popen(args, env=env)
        try:
            return child.wait()
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, stop)
    sys.exit(main(sys.argv[1:]))
