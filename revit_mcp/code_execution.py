# -*- coding: UTF-8 -*-
"""
Code Execution Module for Revit MCP
Handles direct execution of IronPython code in Revit context.

This is the general-purpose tool: the client sends Revit API code and it runs
inside Revit, so it can read or change any element.

Two modes:
    use_transaction=True (default): the code runs inside ONE transaction on the
        active document. The code must not start its own Transaction.
    use_transaction=False: no transaction is opened. The code manages its own
        transactions. Needed for EditFamily, LoadFamily and family documents.
"""
from pyrevit import routes, revit, DB
from .revit_failures import attach_failure_collector
import json
import logging
import sys
import traceback
from StringIO import StringIO

# Standard logger setup
logger = logging.getLogger(__name__)

_TRANSACTION_HINT = (
    "The code tried to start its own transaction while the tool already had "
    "one open. Run it again with use_transaction=false, or remove the "
    "Transaction lines from the code."
)


def register_code_execution_routes(api):
    """Register code execution routes with the API."""

    @api.route("/execute_code/", methods=["POST"])
    def execute_code(doc, request):
        """
        Execute IronPython code in Revit context.

        Expected payload:
        {
            "code": "python code as string",
            "description": "optional description of what the code does",
            "use_transaction": true
        }
        """
        try:
            # Parse the request data
            data = (
                json.loads(request.data)
                if isinstance(request.data, str)
                else request.data
            )
            code_to_execute = data.get("code", "")
            description = data.get("description", "Code execution")
            use_transaction = data.get("use_transaction", True)
            if isinstance(use_transaction, str):
                use_transaction = use_transaction.strip().lower() not in ("false", "0", "no")

            if not code_to_execute:
                return routes.make_response(
                    data={"error": "No code provided"}, status=400
                )

            logger.info("Executing code: {}".format(description))

            captured_output = StringIO()
            namespace = {
                "doc": doc,
                "app": doc.Application if doc is not None else None,
                "DB": DB,
                "revit": revit,
                "__builtins__": __builtins__,
                "print": lambda *args: captured_output.write(
                    " ".join(str(arg) for arg in args) + "\n"
                ),
            }

            t = None
            collector = None
            if use_transaction:
                t = DB.Transaction(doc, "MCP Code Execution: {}".format(description))
                t.Start()
                collector = attach_failure_collector(t)

            old_stdout = sys.stdout
            sys.stdout = captured_output
            try:
                exec(code_to_execute, namespace)
            except Exception as exec_error:
                sys.stdout = old_stdout
                if t is not None and t.HasStarted() and not t.HasEnded():
                    t.RollBack()
                error_text = str(exec_error) or type(exec_error).__name__
                error_traceback = traceback.format_exc()
                logger.error("Code execution failed: {}".format(error_text))

                payload = {
                    "status": "error",
                    "error": error_text,
                    "traceback": error_traceback,
                    "output": captured_output.getvalue(),
                    "code_attempted": code_to_execute,
                }
                if use_transaction and "transaction" in error_text.lower():
                    payload["hint"] = _TRANSACTION_HINT
                return routes.make_response(data=payload, status=500)
            finally:
                sys.stdout = old_stdout

            output = captured_output.getvalue()

            if t is not None and t.HasStarted() and not t.HasEnded():
                status = t.Commit()
                if status != DB.TransactionStatus.Committed:
                    return routes.make_response(
                        data={
                            "status": "error",
                            "error": "Revit rejected the changes and rolled them "
                            "back ({}).".format(status),
                            "revit_messages": collector.messages if collector else [],
                            "output": output,
                        },
                        status=500,
                    )

            shown_output = output if output else "Code executed successfully (no output)"
            response = {
                "status": "success",
                "description": description,
                "code_executed": code_to_execute,
            }
            if collector is not None and collector.messages:
                response["revit_warnings"] = collector.messages
                # The MCP client only shows "output", so list warnings there too.
                shown_output += "\nRevit warnings (dismissed automatically):\n- " + "\n- ".join(
                    collector.messages
                )
            response["output"] = shown_output
            return routes.make_response(data=response)

        except Exception as e:
            logger.error("Execute code request failed: {}".format(str(e)))
            return routes.make_response(
                data={
                    "error": str(e) or type(e).__name__,
                    "traceback": traceback.format_exc(),
                },
                status=500,
            )

    logger.info("Code execution routes registered successfully.")
