"""Run with python -m hydrolitagent.video_service.worker."""

import signal
import sys
import time

from .contract import state_root
from .errors import VideoError
from .jobs import VideoJobs


def _stop(*_):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, _stop)
    try:
        jobs = VideoJobs(state_root())
        while True:
            if not jobs.run_once():
                time.sleep(1)
    except KeyboardInterrupt:
        return 0
    except VideoError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
