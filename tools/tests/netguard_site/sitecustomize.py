"""Installs tools/tests/netguard.py in child Python processes of a guarded test run (tests-only).

Active only when NETGUARD_LOG is set (the netguard pytest plugin sets it and puts this folder first on
PYTHONPATH); otherwise it does nothing."""
import os
import sys

if os.environ.get("NETGUARD_LOG"):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        import netguard
        netguard.install()
    finally:
        del sys.path[0]
