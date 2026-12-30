"""The writer and independent reviewer support the same two base contracts."""

import re

from .budget import Gap
from .branch import NOTES
from .carriers import CarrierRequest
from .catalog import CARRIER, CARRIER_NOTES, CatalogError, ENV_FILE, PILOT
from .pilot import DepthRequest


ENV_BLOB = "3cba4d534914eae64c74e6641472dea42b7a5d3a"
PUBLIC_BLOB = "08ca0d9246db5af6795b1a3f8e4e8fbce3f544e9"
OBSERVED = DepthRequest(10, "ignore", "observed")


class UnsupportedBase(CatalogError):
    """A valid local snapshot falls outside the inspected writer/reviewer pair."""


def check_base(gap: Gap, git) -> None:
    """Read the exact base from either the reviewed repo or a private branch."""
    def require_blob(path, expected, description):
        blob = git("rev-parse", "--verify", f"{gap.revision}:{path}").strip()
        if not re.fullmatch("[0-9a-f]{40}", blob):
            raise CatalogError("Could not verify the base file.")
        if blob != expected:
            raise UnsupportedBase(f"unexpected base {description}")

    if isinstance(gap.request, CarrierRequest):
        if git("ls-tree", gap.revision, "--", CARRIER, CARRIER_NOTES):
            raise UnsupportedBase("new script or documentation already present at base")
    else:
        if gap.request != OBSERVED or gap.empty != "NA":
            raise UnsupportedBase("outside the reviewed pilot")
        require_blob(PILOT, PUBLIC_BLOB, "workflow")
        # A patch preserves mode, and documentation must be a new file.
        if git("ls-tree", gap.revision, "--", PILOT, NOTES) != f"100644 blob {PUBLIC_BLOB}\t{PILOT}\n":
            raise UnsupportedBase("unexpected workflow mode or existing documentation")
    require_blob(ENV_FILE, ENV_BLOB, "environment")
