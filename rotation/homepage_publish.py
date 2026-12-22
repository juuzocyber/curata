"""Publish versioned homepage layouts with the rotation publisher's verified write protocol."""

from config_api import ConfigError

from .homepage import catalog_id
from .publish import Publisher, digest
from .store import RotationError


class HomepagePublisher(Publisher):
    def __init__(self, store, profile, origin, client, clock, *, target, private_token=None):
        super().__init__(store, profile, origin, client, None, clock, target=target)
        self.binding_origin = self.origin
        if private_token is not None:
            self.binding_origin = origin.rstrip('/') + '/s'
            self.origin = f"{self.binding_origin}/{private_token}"

    def execute(self, mode, **options):
        """Run while the dashboard holds the publication worker lock."""
        binding = self.store.binding(self.profile)
        pending = self.store.open_batch(self.profile)
        if mode == "switch":
            switch = options.get("switch")
            if not switch or switch["target"] != self.target or self.before_write is None:
                raise RotationError("Review the new configuration and backup settings before switching.")
        elif pending and pending["mode"] == "switch":
            staged = self.store.pending_switch(self.profile)
            if (mode not in {"reconcile", "abandon"} or not staged or staged["target"] != self.target
                    or staged["origin"] != self.binding_origin or staged["previous_target"] != binding["target"]
                    or staged["previous_origin"] != binding["origin"]):
                raise RotationError("Verify the pending switch using its original destination.")
        elif binding and (binding["target"] not in (None, self.target)
                          or binding["origin"] not in (None, self.binding_origin)):
            raise RotationError("The publication target or catalog URL changed after this homepage was bound.")
        if mode in {"reconcile", "abandon"}:
            if not pending:
                raise RotationError("There is no pending publication.")
            if pending["status"] == "ready":
                if mode == "reconcile":
                    return "ready"
                self.store.mark(pending["id"], "failed")
                return "abandoned"
            return self._reconcile(pending) if mode == "reconcile" else self._abandon(pending)
        batch = self.store.create_batch(self.profile, mode, int(self.clock()), origin=self.binding_origin, **options)
        if batch is None:
            return "idle"
        try:
            return self._dispatch(batch)
        except ConfigError:
            current = self.store.open_batch(self.profile)
            if current and current["status"] == "ready":
                self.store.mark(current["id"], "failed")
            raise

    def _fields(self, row):
        kind, key = row["kind"], row["key"]
        return {"type": kind, "name": row["name"], "source": "custom", "cacheTTL": 0,
                "sourceUrl": self._catalog_url(key, kind, row["group_id"])}

    def _rows(self, release):
        return {catalog_id(self.profile, row["key"], row["kind"]): row
                for row in self.store.rows_for_release(release)}

    def registration_digest(self, release):
        """Proof of the complete set of fields Curata last published, without retaining a retired link."""
        return digest({"catalogs": {key: self._fields(row) for key, row in self._rows(release).items()}})

    def _switch_previous(self, batch, catalogs):
        # A copied configuration may still point at the active feed. A returning
        # configuration may contain the exact rows from its last verified handoff.
        fields = {}
        for entry in catalogs:
            key = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(key, str) or not key.startswith(self._namespace):
                continue
            if key in fields:
                raise RotationError("Remove duplicate Curata catalogs in the new configuration before switching.")
            fields[key] = {k: entry.get(k) for k in ("type", "name", "source", "cacheTTL", "sourceUrl")}
        if not fields:
            return {}
        proof = digest({"catalogs": fields})
        staged = self.store.pending_switch(self.profile)
        if staged and staged["previous_digest"] == proof:
            return self._rows(batch["previous_snapshot"])
        prior = self.store.prior_registration(self.profile, self.target)
        if prior and prior["previous_digest"] == proof:
            return self._rows(prior["previous_snapshot"])
        raise RotationError("The new configuration has conflicting Curata catalogs. Review those entries in "
                            "AIOMetadata before switching. No changes were sent.")

    def _expected(self, batch, latest):
        catalogs = latest.get("catalogs")
        if not isinstance(catalogs, list):
            raise RotationError("The AIOMetadata configuration has no catalog list.")
        switching = batch["mode"] == "switch"
        previous = (self._switch_previous(batch, catalogs) if switching
                    else self._rows(self.store.binding(self.profile)["remote_release"]))
        following = self._rows(batch["next_snapshot"])
        if switching and not following:
            raise RotationError("No verified shelves are available to switch.")
        if batch["mode"] == "sync" and not any(str(entry.get("id")).startswith(self._namespace)
                                               for entry in catalogs if isinstance(entry, dict)):
            self._check_references(latest, previous.keys() - following.keys())
            previous = {}
        existing = {}
        for entry in catalogs:
            identity = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(identity, str):
                continue
            if identity in previous:
                # Switches already compared every field, including the previous feed URL,
                # against the receipt above. self._fields now uses the new private URL.
                fields = {} if switching else self._fields(previous[identity])
                if (identity in existing or type(entry.get("cacheTTL")) is not int
                        or any(entry.get(key) != value for key, value in fields.items())):
                    raise RotationError("A Curata catalog in AIOMetadata changed outside this workspace.")
                self._check_title_override(latest, identity, previous[identity]["key"])
                existing[identity] = entry
            elif identity in following or identity.startswith(self._namespace):
                raise RotationError("AIOMetadata already contains conflicting Curata catalogs. Review those entries before synchronizing this homepage.")
        if existing.keys() != previous.keys():
            raise RotationError("An expected Curata catalog is missing from AIOMetadata.")
        removed = previous.keys() - following.keys()
        self._check_references(latest, removed)

        additions = iter(self._entry(identity, row, existing.get(identity), latest) for identity, row in following.items())
        result = []
        owned_slots = len(previous)
        for entry in catalogs:
            identity = entry.get("id") if isinstance(entry, dict) else None
            if isinstance(identity, str) and identity in previous:
                owned_slots -= 1
                replacement = next(additions, None)
                if replacement:
                    result.append(replacement)
                if not owned_slots:
                    result.extend(additions)
            else:
                result.append(entry)
        if not previous:
            result.extend(additions)
        return {**latest, "catalogs": result}

    @property
    def _namespace(self):
        return catalog_id(self.profile, "", "movie").rsplit(".", 2)[0] + "."

    def _entry(self, identity, row, existing, latest):
        if existing is not None:
            metadata = existing.get("manifestData")
            return {**existing, **self._fields(row),
                    "manifestData": {**metadata, "name": row["name"]} if isinstance(metadata, dict)
                    else self._metadata(row)}
        result = {"id": identity, "enabled": True, "showInHome": True, "genres": [],
                  "enableRatingPosters": True, "manifestData": self._metadata(row), **self._fields(row)}
        display = latest.get("displayTypeOverrides")
        if isinstance(display, dict) and isinstance(display.get(row["kind"]), str) and display[row["kind"]]:
            result["displayType"] = display[row["kind"]]
        return result

    @staticmethod
    def _metadata(row):
        return {"id": row["key"], "type": row["kind"], "name": row["name"],
                "extra": [{"name": "skip", "isRequired": False}], "idPrefixes": ["tt", "tmdb:"]}

    @classmethod
    def _check_references(cls, value, removed):
        if not removed:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                if key == "catalogs":
                    continue
                if isinstance(child, str) and child in removed:
                    raise RotationError("A catalog being removed is referenced elsewhere in AIOMetadata.")
                cls._check_references(child, removed)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, str) and child in removed:
                    raise RotationError("A catalog being removed is referenced elsewhere in AIOMetadata.")
                cls._check_references(child, removed)
