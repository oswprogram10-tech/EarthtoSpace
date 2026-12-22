"""External body models (ETS-GFX-S10-41-ASSEMBLY-01): registration schema, validator and fail-closed registry.

41 bodies + the Sun, three GLB levels each. The models are the user's own files on a local disk: never in git, never
in the installer, never downloaded. Nothing in the game imports this package yet and the switch is OFF by default;
whatever is missing or unconfirmed answers "use the existing view".
"""

from .contract import (ASSEMBLY_ID, ENV_DIR, ENV_MANIFEST, ENV_SWITCH, GLB_LODS, SCHEMA, Issue, body_table,
                       engine_level, glb_lod)
from .registry import BodyAssetRegistry, BodyModel, enabled
from .validate import Report, validate

__all__ = ["ASSEMBLY_ID", "BodyAssetRegistry", "BodyModel", "ENV_DIR", "ENV_MANIFEST", "ENV_SWITCH", "GLB_LODS",
           "Issue", "Report", "SCHEMA", "body_table", "enabled", "engine_level", "glb_lod", "validate"]
