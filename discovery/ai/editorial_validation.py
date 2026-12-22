"""Local evidence screening for open-vocabulary editorial collections."""

from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
import re
import unicodedata

from ..model import MediaKey, MediaType
from .editorial_metadata import CLAIM_TYPES, POOL_REF, MetadataTheme, strip_verified_periods, supports_title_facts
from .editorial_shelf import EditorialCore, candidate_neighborhood
from .privacy import PrivateTitles

LABEL_LIMIT = 72
CONNECTION_LIMIT = 200
FIELDS = {"title", "connection", "medium", "intent", "claims", "supports"}
CATALOG_CLAIM = re.compile(r"\d|\b(?:award|awards|oscars?|emmys?|only|every|banned|first ever|top[- ]rated|"
                           r"highest[- ]rated|most popular|critically acclaimed|blockbusters?|box[- ]office|"
                           r"based on a true story|directed by|starring)\b", re.I)
REDACTED_COPY = re.compile(r"https?[:/]|www\.|[^\s@]+@[^\s@]+\.[^\s@]+|\b(?:bearer|api[ -]?key)\s*[:= ]|"
                           r"\b(?:sk|ghp|eyJ)[-_a-z0-9]{12,}|\b[A-Za-z0-9_-]{32,}\b", re.I)
FILLER = frozenset("that this they them their these those with from where while about after before when which "
                   "then have will would could into themselves story series lives life find finds become becomes "
                   "other each there through people film characters world what over time".split())


MINIMUM_MEMBERS = 2
SUPPLEMENT_SEARCH = 60      # titles read per search lane (core profile, premise description)
# P13 replay: the premise lane surfaced more candidates, but every one that passed the evidence gate was a keyword
# look-alike, so it stays off in production and remains available to research diagnostics.
PREMISE_LANE = False
# Rejections that describe a fact about the proposal itself. They never depend on interpretation.
HARD_REASONS = frozenset({"proposal_shape", "copy_invalid_or_private", "unverified_factual_claim",
                          "candidate_named_in_public_copy", "invalid_reference", "supply_idea_only",
                          "unsupported_collection", "evidence_unavailable", "unsupported_metadata_claim",
                          "unsupported_metadata_pool", "metadata_support_insufficient"})


def stem(word):
    """A light, language-agnostic suffix fold so "ghosts"/"ghost" and "remembers"/"remember" agree."""
    for suffix in ("ing", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4 and not word.endswith("ss"):
            return word[: -len(suffix)]
    return word


def story_terms(text):
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return {stem(term) for term in words if len(term) >= 4 and term not in FILLER}


@dataclass(frozen=True)
class Story:
    key: MediaKey
    passages: dict[str, str]
    labels: tuple[str, ...] = ()
    diagnostic_label: str | None = None


def unsafe_format(value):
    return ("<" in value or ">" in value or any(unicodedata.category(char)[0] == "C" or char in "\u2028\u2029" for char in value)
            or REDACTED_COPY.search(unicodedata.normalize("NFKC", value)))


def permitted(value, limit, private):
    return (isinstance(value, str) and 5 <= len(value.strip()) <= limit
            and not unsafe_format(value) and private.permits(value))


def safe_diagnostic_copy(value, limit, private):
    if permitted(value, limit, private):
        return " ".join(value.split())
    return None


class Validator:
    """Bind citations to local passages, then compare evidence with same-pool alternatives.

    Similarity gates interpretive claims. Factual catalog assertions and model-written
    explanations are never promoted to the public snapshot by this verifier.
    """

    def __init__(self, packet, encoder, private, *, metadata=None, identities=None, diagnostic_exclusions=(), today=None, pool=None):
        self.packet, self.encoder, self.private = packet, encoder, private
        self.metadata = metadata or {}
        self.identities = identities or {}
        self.diagnostic_exclusions = frozenset(diagnostic_exclusions)
        self.pool = pool
        self.today = today
        self.positions = {ref: i for i, ref in enumerate(packet)}
        self.texts = [" ".join(story.passages.values()) for story in packet.values()]
        self.catalog_names = PrivateTitles(names=[label for item in packet.values() for label in item.labels if label])
        self.vectors = None
        self.criteria = {}

    def review(self, row, medium: MediaType, diagnostics=None):
        traces = []
        if diagnostics is not None and isinstance(row, dict):
            for field, limit in (("title", LABEL_LIMIT), ("connection", CONNECTION_LIMIT)):
                value = safe_diagnostic_copy(row.get(field), limit, self.private)
                if value and self.catalog_names.permits(value):
                    diagnostics[field] = value
            kind = row.get("theme", "narrative")
            diagnostics["theme"] = kind if kind in ("narrative", "metadata", "combined") else "unknown"
            claims = row.get("claims")
            if isinstance(claims, list):
                diagnostics["claim_types"] = list(dict.fromkeys(
                    claim["type"] for claim in claims[:8] if isinstance(claim, dict) and claim.get("type") in CLAIM_TYPES))
            for link in (row.get("supports") if isinstance(row.get("supports"), list) else [])[:8]:
                entry = {"decision": "not_evaluated"}
                ref = link.get("ref") if isinstance(link, dict) else None
                member = self.packet.get(ref) if isinstance(ref, str) else None
                if member:
                    entry["ref"] = ref
                    if member.key not in self.diagnostic_exclusions:
                        entry["key"] = str(member.key)
                        imdb = self.identities.get(str(member.key))
                        if isinstance(imdb, str) and re.fullmatch(r"tt[0-9]{5,12}", imdb):
                            entry["imdb"] = imdb
                        if label := safe_diagnostic_copy(member.diagnostic_label, 120, self.private):
                            entry["label"] = label
                    evidence = link.get("evidence")
                    if isinstance(evidence, str) and evidence in member.passages:
                        entry["evidence"] = evidence
                        if member.key not in self.diagnostic_exclusions:
                            entry["evidence_sha256"] = sha256(member.passages[evidence].encode()).hexdigest()
                traces.append(entry)
        core, reason = self._review(row, medium, traces, diagnostics)
        if diagnostics is not None:
            for entry in traces:
                if entry["decision"] == "not_evaluated":
                    entry["reasons"] = [reason]
            diagnostics.update(outcome=reason, candidates=traces)
        return core, reason

    def _review(self, row, medium, traces, diagnostics):
        if not isinstance(row, dict) or set(row) not in (FIELDS, FIELDS | {"theme"}, FIELDS | {"theme", "pool"}) or row["medium"] != medium.value:
            return None, "proposal_shape"
        kind = row.get("theme", "narrative")
        if kind not in ("narrative", "metadata", "combined"):
            return None, "proposal_shape"
        pooled = "pool" in row
        if pooled and (kind == "narrative" or row["pool"] != POOL_REF or self.pool is None or row["claims"] != []):
            return None, "unsupported_metadata_pool"
        if pooled and diagnostics is not None:
            diagnostics["pool"] = POOL_REF
        title, connection = row["title"], row["connection"]
        copy_errors = []
        for field, value, limit in (("title", title, LABEL_LIMIT), ("connection", connection, CONNECTION_LIMIT)):
            if kind == "metadata" and (field == "connection" or pooled) and value == "":
                continue
            if not isinstance(value, str) or not 5 <= len(value.strip()) <= limit:
                copy_errors.append(f"{field}_length_or_type")
            elif unsafe_format(value):
                copy_errors.append(f"{field}_unsafe_format")
            elif not self.private.permits(value):
                copy_errors.append(f"{field}_privacy_screen")
        if copy_errors:
            if diagnostics is not None:
                diagnostics["copy_checks"] = copy_errors
            return None, "copy_invalid_or_private"
        metadata = None
        if kind != "narrative":
            if pooled:
                metadata = self.pool.theme
            elif self.today:
                metadata = MetadataTheme.parse(row["claims"], medium, self.today)
            if metadata is None or metadata.medium is not medium or self.today is None:
                return None, "unsupported_metadata_claim"
            if diagnostics is not None:
                diagnostics["claims"] = metadata.claims()
                if self.private.permits(metadata.label()):
                    diagnostics["resolved_theme"] = metadata.label()
        elif row["claims"] != []:
            return None, "unverified_factual_claim"
        title_facts = strip_verified_periods(unicodedata.normalize("NFKC", title), metadata.release if metadata else None)
        if CATALOG_CLAIM.search(title_facts) or not supports_title_facts(title_facts, medium, metadata, metadata_only=kind == "metadata"):
            return None, "unverified_factual_claim"
        if kind == "metadata" and CATALOG_CLAIM.search(
                strip_verified_periods(unicodedata.normalize("NFKC", connection), metadata.release)):
            return None, "unverified_factual_claim"
        if not self.catalog_names.permits(title):
            return None, "candidate_named_in_public_copy"
        if row["intent"] not in ("ready", "expand") or not isinstance(row["supports"], list) or not 1 <= len(row["supports"]) <= 8:
            return None, "unsupported_collection"
        cited = {}
        ref_traces = {}
        invalid = False
        for index, link in enumerate(row["supports"]):
            trace = traces[index] if traces else {}
            fields = ({"ref"}, {"ref", "evidence"}) if kind == "metadata" else ({"ref", "evidence"},)
            ref = link.get("ref") if isinstance(link, dict) else None
            code = link.get("evidence") if isinstance(link, dict) else None
            member = self.packet.get(ref) if isinstance(ref, str) else None
            if (not isinstance(link, dict) or set(link) not in fields or not member or member.key.media_type is not medium
                    or ref in cited or ("evidence" in link and (not isinstance(code, str) or code not in member.passages))):
                trace.update(decision="rejected", reasons=["invalid_reference"])
                invalid = True
                continue
            cited[ref] = member.passages.get(code)
            ref_traces[ref] = trace
        if invalid:
            return None, "invalid_reference"
        if row["intent"] == "expand":
            return None, "supply_idea_only"
        if len(cited) < 2 or len({self.packet[ref].key for ref in cited}) != len(cited):
            return None, "unsupported_collection"
        if metadata:
            for ref in tuple(cited):
                reasons = (["outside_prequalified_pool"] if pooled and ref not in self.pool.refs else
                           metadata.failures(self.metadata.get(str(self.packet[ref].key)), self.today))
                if reasons:
                    ref_traces[ref].update(decision="rejected", reasons=reasons)
                    del cited[ref]
            if kind == "metadata" or len(cited) < MINIMUM_MEMBERS:
                for ref in cited:
                    ref_traces[ref].update(decision="qualified", reasons=[])
                if len(cited) < MINIMUM_MEMBERS:
                    return None, "metadata_support_insufficient"
                public = metadata.label()
                if not permitted(public, LABEL_LIMIT, self.private):
                    return None, "copy_invalid_or_private"
                core = EditorialCore(public, "", medium, tuple(self.packet[ref].key for ref in cited), None,
                                     metadata=metadata, narrative=False)
                held = len(row["supports"]) - len(cited)
                return core, "accepted" if not held else f"accepted_{held}_held"
            if not self.private.permits(metadata.label()):
                return None, "copy_invalid_or_private"
        core, reason = self.ground(title, connection, medium, cited, ref_traces=ref_traces, metadata=metadata)
        if core and metadata:
            held = len(row["supports"]) - len(core.picks)
            return core, "accepted" if not held else f"accepted_{held}_held"
        return core, reason

    def ground(self, title, connection, medium, cited, *, ref_traces=None, metadata=None):
        import numpy as np

        if len(self.packet) < 12 or self.encoder is None:
            return None, "evidence_unavailable"
        # Consequence wording needs support for the stated effect, not merely the initiating event.
        consequence = re.split(r"\b(?:does|do) to\b", title, flags=re.I)
        axis = consequence[-1].strip() if len(consequence) == 2 else None
        if self.vectors is None:
            self.vectors = self.encoder.documents(self.texts, batch=12)
        query = self.encoder.documents([title, connection] + ([axis] if axis else []), batch=3)
        scores = self.vectors @ query.T
        median = np.median(scores, axis=0)
        relative = scores - median
        exact = self.encoder.documents(list(cited.values()), batch=8) @ query[1]

        def supported(index, citation):
            name, claim = relative[index, :2]
            return (claim >= 0.026 and (name >= -0.032 or claim >= 0.070)
                    and citation >= median[1] - 0.020
                    and (not axis or relative[index, 2] >= 0.055))

        # Interpretation is judged per title: a pick whose own story does not support the premise is held back,
        # and the collection stands only while at least two independently supported picks remain.
        kept = {}
        for i, (ref, text) in enumerate(cited.items()):
            if supported(self.positions[ref], exact[i]):
                kept[ref] = text
            if ref_traces is not None:
                reasons = [] if ref in kept else ["story_support_below_threshold"]
                if reasons:
                    name, claim = relative[self.positions[ref], :2]
                    if claim < 0.026:
                        reasons.append("connection_similarity")
                    if name < -0.032 and claim < 0.070:
                        reasons.append("title_similarity")
                    if exact[i] < median[1] - 0.020:
                        reasons.append("cited_passage_similarity")
                    if axis and relative[self.positions[ref], 2] < 0.055:
                        reasons.append("consequence_similarity")
                ref_traces[ref].update(decision="rejected" if reasons else "qualified", reasons=reasons)
        if len(kept) < MINIMUM_MEMBERS:
            return None, "story_support_uncertain"
        held = len(cited) - len(kept)

        # Tail members need story cues corroborated by more than one supported citation as well as stronger
        # semantic agreement. Cues drawn from the premise wording alone were measured and rejected: they admitted
        # keyword look-alikes (P13 replay, docs/CURATA_EXPERIMENTAL_EDITORIAL_RC.md). Sparse evidence leaves the
        # shorter, AI-only shelf.
        anchors = Counter(term for text in kept.values() for term in story_terms(text))
        cues = {term for term, n in anchors.items() if n >= 2}

        def supported_tail(values):
            return values[0] >= 0.044 and values[1] >= 0.078 and (not axis or values[2] >= 0.080)

        def cue_match(terms):
            return len(cues & terms) >= 2

        support = frozenset(story.key for ref, story in self.packet.items() if ref not in cited
                            and (metadata is None or not metadata.failures(self.metadata.get(str(story.key)), self.today))
                            and supported_tail(relative[self.positions[ref]])
                            and cue_match(story_terms(self.texts[self.positions[ref]])))
        picks = tuple(self.packet[ref].key for ref in kept)
        core = EditorialCore(title.strip(), connection.strip(), medium, picks, None, support, metadata=metadata)
        self.criteria[core] = (query, median, supported_tail, cues, cue_match)
        return core, "accepted" if not held else f"accepted_{held}_held"

    def search(self, core, catalog, *, premise=PREMISE_LANE):
        """Local titles worth checking as supplements: the core's neighbourhood and the premise's nearest titles.

        Returns ({key: lane}, {key: evidence window}) where a window holds the story sentences carrying the cues.
        """
        query, _median, _supported, cues, cue_match = self.criteria[core]
        excluded = {m.key for m in self.packet.values()}
        kind = core.medium.value
        keys = [key for key in catalog.keys[kind] if MediaKey.parse(key) not in excluded]
        ranked = candidate_neighborhood(catalog, core, keys)
        lanes = {key: "profile" for key in sorted(ranked, key=lambda key: (-ranked[key], str(key)))[:SUPPLEMENT_SEARCH]}
        # Broader local search: titles whose library description is closest to the verified premise itself, not
        # only to the picks' overall profile (picks that share a premise often differ in genre and tone). Either
        # way every addition must pass the same story-evidence gate.
        matrix = getattr(catalog, "vectors", {}).get(kind) if premise else None
        if matrix is not None and getattr(matrix, "size", 0) and matrix.shape[1] == query.shape[1]:
            allowed = set(keys)
            similarity = matrix @ query[1]
            premise = [catalog.keys[kind][i] for i in similarity.argsort()[::-1] if catalog.keys[kind][i] in allowed]
            for key in premise[:SUPPLEMENT_SEARCH]:
                lanes.setdefault(MediaKey.parse(key), "premise")
        windows = {}
        for key in lanes:
            identity = str(key)
            text = catalog.long_stories.get(identity) or catalog.story(identity)[0]
            spans = [span for span in re.split(r"(?<=[.!?])\s+", text) if 35 <= len(span) <= 260
                     and cue_match(story_terms(span))]
            if spans:
                windows[key] = " ".join(spans[:2])
        return lanes, windows

    def supplement(self, core, catalog):
        """Verify supplemental story evidence locally beyond the model's frozen packet."""
        if not core.narrative:
            return core
        query, median, supported, cues, _cue_match = self.criteria[core]
        if len(cues) < 2:
            return core
        _lanes, candidates = self.search(core, catalog)
        if not candidates:
            return core
        vectors = self.encoder.documents(list(candidates.values()), batch=12)
        scores = vectors @ query.T - median
        facts = getattr(catalog, "editorial_facts", None) or catalog.items
        added = frozenset(key for key, values in zip(candidates, scores, strict=True) if supported(values)
                          and (core.metadata is None or not core.metadata.failures(facts.get(str(key)), self.today)))
        return replace(core, support=core.support | added)
