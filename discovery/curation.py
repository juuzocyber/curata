"""P11.9 homepage curation switches.

Both are on in production. Evaluation turns them off one at a time to measure what each contributes:

* ``editorial``: homepage-wide subject diversity independent of media type, the extended editorial concept
  catalogue, and preferring a well-supported specific concept to a plain "genre + rating" shelf;
* ``personalization``: interest clusters from viewing history (semantic similarity of watched titles), concept
  fit from those interests, multiple-seed shelves, and shelf coherence (audience and format) in ranking;
* ``instructions`` (P12.1/P12.2): described themes. A dynamic shelf's written instruction is read on the host when
  no AI plan exists (discovery.semantic.described), instead of being ignored by the deterministic fallbacks; and the
  AI planner may propose ``describe`` themes (library retrieval) while a library is active;
* ``composition`` (P12.6): homepage-wide composition rules for AI-chosen themes (discovery.ai.composition) and
  feasibility refinement of AI themes before falling back.
"""
from __future__ import annotations

import os

FLAGS = {"editorial": True, "personalization": True, "instructions": True, "composition": True}
# Operator override (deployment, not the dashboard): CURATA_CURATION=off restores rc.2 planning without an image
# rollback; "editorial" or "personalization" keeps only that switch on.
_env = os.environ.get("CURATA_CURATION", "").strip().lower()
if _env:
    FLAGS = {name: (_env not in ("off", "0", "none") and (_env in ("on", "all") or name in _env.split(",")))
             for name in FLAGS}


def on(name: str) -> bool:
    return bool(FLAGS.get(name, False))
