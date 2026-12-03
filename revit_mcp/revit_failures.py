# -*- coding: UTF-8 -*-
"""
Keep Revit from opening warning/error dialogs during MCP transactions.

When a transaction posts a warning or error and nobody handles it, Revit shows
a modal dialog and waits for a click. While that dialog is open, Revit stops
processing MCP requests, so every call after it times out. The collector below
handles the failures in code instead:
    - warnings are recorded and deleted, so the transaction can commit
    - errors are recorded and the transaction is rolled back
No dialog is shown in either case. The recorded text is returned to the client.

IronPython 2.7 compatible (no f-strings).
"""

from pyrevit import DB


class FailureCollector(DB.IFailuresPreprocessor):
    """IFailuresPreprocessor that records messages instead of showing dialogs."""

    def __init__(self):
        self.messages = []

    def PreprocessFailures(self, failures_accessor):
        try:
            must_roll_back = False
            for failure in list(failures_accessor.GetFailureMessages()):
                try:
                    self.messages.append(failure.GetDescriptionText())
                except Exception:
                    pass
                if failure.GetSeverity() == DB.FailureSeverity.Warning:
                    failures_accessor.DeleteWarning(failure)
                else:
                    must_roll_back = True
            if must_roll_back:
                return DB.FailureProcessingResult.ProceedWithRollBack
            return DB.FailureProcessingResult.Continue
        except Exception:
            return DB.FailureProcessingResult.ProceedWithRollBack


def attach_failure_collector(transaction):
    """Attach a new FailureCollector to a started transaction and return it."""
    collector = FailureCollector()
    options = transaction.GetFailureHandlingOptions()
    options.SetFailuresPreprocessor(collector)
    options.SetClearAfterRollback(True)
    transaction.SetFailureHandlingOptions(options)
    return collector
