"""Read-only startup progress outside the serialized mission owner."""
import re
from threading import Lock
from time import monotonic_ns

from src.startup import startup_reporter


class Initialization:
    def __init__(self):
        self.lock = Lock()
        self.ticket = None
        self.command = None
        self.clock = None

    def status(self):
        with self.lock:
            return self._status_locked()

    def _status_locked(self):
        if self.ticket is None:
            return None
        result = dict(self.ticket)
        result['elapsed_ms'] = ((result.pop('finished') or monotonic_ns()) - result.pop('begin')) // 1_000_000
        return result

    def submit(self, owner, service, request_id, clock, command):
        if (not isinstance(request_id, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', request_id)
                or clock is not None and (not isinstance(clock, str) or len(clock) > 100)):
            raise ValueError('Invalid initialization ID or clock')
        if not isinstance(command, dict) or command.get('action') not in ('start', 'restart', 'seek'):
            raise ValueError('Expected a start, restart or seek command')
        with self.lock:
            if self.ticket and self.ticket['id'] == request_id:
                if self.command != command or self.clock != clock:
                    raise RuntimeError('Initialization ID already used with other parameters')
                return self._status_locked()
            if self.ticket and self.ticket['state'] == 'loading':
                raise RuntimeError('Mission initialization is already running')
            self.ticket = dict(id=request_id, state='loading', stage='Queued for the mission owner',
                               error=None, begin=monotonic_ns(), finished=None)
            self.command, self.clock = command, clock
            owner.submit(self._run, service, clock, command)
            return self._status_locked()

    def _report(self, stage):
        with self.lock:
            self.ticket['stage'] = stage

    def _run(self, service, expected_clock, command):
        failure = None
        token = startup_reporter.set(self._report)
        try:
            snapshot = service.status(compact=True)
            playback = snapshot['playback']
            mission = playback['runtime']['mission'] if playback else None
            if (mission['clock_id'] if mission else None) != expected_clock:
                raise RuntimeError('Mission clock changed. Refresh status before retrying.')
            result = service.execute(command, compact=True)
            runtime = result['playback']['runtime']
            if runtime['state'] not in ('paused', 'running'):
                failure = next((row['message'] for row in runtime['errors']), 'Mission initialization failed.')
        except (Exception, KeyboardInterrupt) as exc:
            failure = str(exc) or type(exc).__name__
        finally:
            startup_reporter.reset(token)
            with self.lock:
                self.ticket.update(state='failed' if failure else 'ready',
                                   stage='Initialization failed' if failure else 'Mission ready',
                                   error=failure, finished=monotonic_ns())
