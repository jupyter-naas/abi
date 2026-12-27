"""``python -m naas_abi_apps.dependabot``: run the module until it is stopped.

Configuration: ``DEPENDABOT_<FIELD>`` (e.g. ``DEPENDABOT_REPOSITORIES``,
``DEPENDABOT_ACTIONS``), see ``naas_abi_apps.common.runtime``.
"""

from __future__ import annotations

import sys

from naas_abi_apps.common.runtime import main
from naas_abi_apps.dependabot import ABIModule

ENV_PREFIX = "DEPENDABOT"

if __name__ == "__main__":
    sys.exit(main(ABIModule, ENV_PREFIX))
