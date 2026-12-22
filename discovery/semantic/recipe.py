"""The ``concept`` recipe: a story/mood/premise theme answered by the discovery library (P11.3).

Available only while a library session is active (the engine sets it for the duration of an operation);
otherwise ``build`` returns None and the strategist never proposes it, so pages without a library are exactly
the accepted deterministic ones. Stored rows of this recipe stay readable without a library.
"""
from __future__ import annotations

from ..filters import Filters, all_of, any_of
from ..model import MediaType
from ..ranking import RankProfile
from ..recipes import CatalogRecipe, VariantPlan, _floor, _noise
from .concepts import CONCEPTS, available
from ..tmdb import SourceQuery
from .hybrid import LABEL, current


class ConceptTheme(CatalogRecipe):
    id = "concept"
    description = "A story, mood or premise theme retrieved semantically from the discovery library."
    requires_library = True

    def variants(self, media_type, signals, today):
        if current() is None:
            return []
        return [{"concept": c.key} for c in available(media_type)]

    def facets(self, params, media_type):
        c = CONCEPTS.get(params.get("concept", ""))
        from .concepts import FAMILY_OF
        facets = {f"concept:{params.get('concept')}"}
        if FAMILY_OF.get(params.get("concept", "")):
            facets.add(f"cfam:{FAMILY_OF[params['concept']]}")       # P11.9: related concepts look alike
        if params.get("lang"):
            facets.add(f"lang:{params['lang']}")                     # P11.10 compositional attributes
        if params.get("anime"):
            facets.add("anime")
        if params.get("facet"):
            facets.add(f"story:{params['facet']}")
        if c is not None:
            facets |= {f"genre:{g}" for g in (c.genres_movie if media_type is MediaType.MOVIE else c.genres_tv)}
        return frozenset(facets)

    def build(self, params, ctx):
        c = CONCEPTS.get(params.get("concept", ""))
        if c is None or not c.enabled or ctx.media_type not in c.media_types or current() is None:
            return None
        m = ctx.media_type
        movie = m is MediaType.MOVIE
        req = c.genres_movie if movie else c.genres_tv
        opt = c.any_movie if movie else c.any_tv
        # P11.10: one compositional attribute (language, anime format, hidden gems or the modern era)
        from .concepts import GEMS, composed_title
        attribute = next((a for a in ("lang", "anime", "gems", "modern") if params.get(a)), None)
        title = c.title
        language = c.language
        excluded = frozenset()
        facet = params.get("facet")
        if facet:
            from .. import curation
            from ..concept_evidence import FACETS, restrictions
            if attribute or not curation.on("editorial") or not isinstance(facet, str):
                return None
            excluded = restrictions(current(), c.key, facet, m)
            if excluded is None:
                return None
            title = FACETS[facet].heading
        if attribute is not None:
            title = composed_title(c.key, params, m)
            if title is None:
                return None
            if attribute == "lang":
                if c.language and c.language != params["lang"]:
                    return None
                language = params["lang"]
            if attribute == "anime":
                if c.language and c.language != "ja":
                    return None
                language = "ja"
                req = tuple(dict.fromkeys((*req, 16)))
        # inferred audience exclusions from the strategist (children's titles, animation for non-viewers)
        none = (frozenset(int(g) for g in params.get("genres_none") or ()) | frozenset(c.genres_none))             - set(req) - set(opt)
        votes_min, votes_max, rating_min = _floor(m, 100, 40), None, 6.3
        if attribute == "gems":
            votes_min, votes_max, rating_min = GEMS["movie" if movie else "series"]
        f = _noise(m) & Filters(genres=all_of(*req) + (any_of(*opt) if opt else ()), genres_none=none,
                                votes_min=votes_min, votes_max=votes_max, rating_min=rating_min,
                                date_min="2010-01-01" if attribute == "modern" else None,
                                languages=frozenset({language}) if language else frozenset(),
                                languages_none=frozenset({"en"}) if c.non_english and not language else frozenset())
        # TMDB contributes only the hydration of each found title (details, filters, identity); without a library
        # session there is no shelf, never a guessed one.
        from ..concept_evidence import POOL_SIZE
        k = POOL_SIZE
        only = (("only", f"lang:{params['lang']}"),) if attribute == "lang" else             (("only", "anime"),) if attribute == "anime" else ()
        source = SourceQuery("semantic", m, params=(("mode", "text"), ("k", str(k)), ("q", c.query), *only),
                             weight=1.0, label=LABEL)
        return VariantPlan(
            title=title, sources=(source,), filters=f, min_items=8, required_labels=frozenset({LABEL}),
            exclude=excluded,
            rank=RankProfile(quality=0.3, confidence=0.1, popularity=0.05, novelty=0.05, relevance=0.45,
                             affinity=0.05, temperature=0.04, diversity=0.25, genre_cap=1.0, language_cap=0.6),
            explanation=f"Semantic concept {c.key!r}: library retrieval for {c.query!r}; hard filters "
                        f"genres {list(req)}{' any of ' + str(list(opt)) if opt else ''}"
                        f"{', language ' + c.language if c.language else ''}"
                        f"{', non-English' if c.non_english else ''}; votes and rating floors.",
        )

