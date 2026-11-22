# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed, provider-only XDG catalog publication for captured desktop owners."""
import os
from pathlib import Path
from .model import root_file
from .storage import trusted_directory

external_provider_DATA = "/usr/share/karyo/profile-catalog/external_provider"
external_provider_DESKTOP = "org.wails.external_provider.desktop"
DATA_ENVIRONMENT = "XDG_DATA_DIRS=" + external_provider_DATA + ":/usr/local/share:/usr/share"


def require_external_provider_catalog(directory=external_provider_DATA):
    """Require packaged root-owned data; never create or adopt user launchers."""
    fd = trusted_directory(Path(directory) / "applications")
    try:
        value = root_file(external_provider_DESKTOP, dir_fd=fd)
        if not value.startswith("[Desktop Entry]\n"):
            raise ValueError("The private provider desktop entry is invalid")
    finally:
        os.close(fd)
