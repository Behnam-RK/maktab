# -----------------------------------------
# Charging
# -----------------------------------------
import os  # noqa: F401
import sys  # the interpreter, for exit codes


def charge(amount):
    """Charge a customer.

    Longer text.
    """
    total = amount * 2  # double it
    return total  # type: ignore[no-any-return]


class Invoice:
    pass


# TODO: retry on failure
# TODO(DEV-12): batch charges
def _helper():
    return sys.exit  # noqa: BLE001 — exits are fine here
