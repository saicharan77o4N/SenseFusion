"""Optional mission initialization progress for the owning request."""
from contextvars import ContextVar

startup_reporter = ContextVar('startup_reporter', default=None)


def report_startup(stage):
    report = startup_reporter.get()
    if report is not None:
        report(stage)
