"""CatalogDiscovery P2.1: provider-neutral discovery and catalog recipe engine.

This package decides WHAT goes into managed catalog rows. It never serves
Odin/AIOMetadata requests and never publishes; Agent 1's rotation layer calls
:class:`discovery.adapter.DiscoveryGenerator` with already-cached data.

Standard library only (Python 3.12+).

This product uses the TMDB API but is not endorsed or certified by TMDB.
"""

__version__ = "0.4.0"

TMDB_ATTRIBUTION = "This product uses the TMDB API but is not endorsed or certified by TMDB."
