# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep one externally authorized exit under observation for a live login."""
from threading import Event, Thread
import time

from .vpn_chain_guard import LEASE_SECONDS


def _now():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class ExitWatch:
    """One trusted publication, with no automatic discovery after revocation.

    The caller enforces exclusive group membership throughout the assignment.
    Observations verify local service state and must use bounded operations.
    A delayed sample cannot authorize a different service or route generation.
    """

    def __init__(self, controller, assignment, observe):
        self._controller = controller
        self.assignment = assignment
        self._observe = observe
        self._stop = Event()
        self._error = None
        self._deadline = None
        self._thread = Thread(target=self._run, name='exit-observer', daemon=True)

    @classmethod
    def start(cls, controller, path, ticket, *, group, members, tunnel_index, observe):
        if not callable(observe):
            raise ValueError('Missing local exit observer')
        assignment = controller.publish_exits(path, ticket, group=group, members=members,
                                              tunnel_index=tunnel_index)
        try:
            watch = cls(controller, assignment, observe)
            if not watch._refresh():
                raise RuntimeError('No verified application exit') from watch._error
            watch._thread.start()
        except BaseException:
            controller.withdraw_assignment(assignment)
            raise
        return watch

    def _sample(self):
        try:
            binding = self._observe(self.assignment)
        except Exception as error:
            # Failed provider reads revoke only this assignment. Keep the
            # independent service available for the next authorized discovery.
            self._error = error
            return None
        return None if self._stop.is_set() else binding

    def _refresh(self):
        start = _now()
        if self._deadline is not None and start >= self._deadline:
            return False
        if not self._controller.renew_exit(self.assignment.path, self.assignment, self._sample,
                                           continue_before=self._deadline):
            return False
        # Measure from the start of observation, including suspended time.
        self._deadline = start + LEASE_SECONDS
        return True

    def _run(self):
        try:
            while not self._stop.wait(LEASE_SECONDS / 5):
                if not self._refresh():
                    break
        except BaseException as error:
            self._error = error
        finally:
            self._stop.set()
            try:
                self._controller.withdraw_assignment(self.assignment)
            except BaseException as error:
                self._error = error

    def close(self):
        """Revoke before waiting for a potentially blocked provider read."""
        self._stop.set()
        try:
            self._controller.withdraw_assignment(self.assignment)
        finally:
            self._thread.join(LEASE_SECONDS + 1)
        if self._thread.is_alive() or self._error is not None:
            raise RuntimeError('Exit observation did not finish cleanly') from self._error
