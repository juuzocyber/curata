"""Private dashboard state, independent of catalog publication and provider storage."""

from contextlib import closing, contextmanager
from hashlib import sha256, scrypt
from hmac import compare_digest
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import tempfile
import time

from .draft import InputError, empty, new_id, normalize

SESSION_TTL = 30 * 86400
EDITORIAL_DIAGNOSTICS_TTL = 14 * 86400
EDITORIAL_DIAGNOSTICS_LIMIT = 12
CONTROL_SCHEMA = """
CREATE TABLE IF NOT EXISTS instance_control (
    name TEXT PRIMARY KEY, value BLOB NOT NULL, expires INTEGER
);
"""
SCHEMA = CONTROL_SCHEMA + """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password BLOB NOT NULL, salt BLOB NOT NULL, first_owner INTEGER UNIQUE CHECK(first_owner = 1)
);
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL UNIQUE REFERENCES accounts(id),
    step INTEGER NOT NULL DEFAULT 2, completed INTEGER NOT NULL DEFAULT 0,
    settings TEXT NOT NULL DEFAULT '{}', revision INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions (
    token BLOB PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS draft_versions (
    profile TEXT NOT NULL REFERENCES profiles(id), revision INTEGER NOT NULL, saved INTEGER NOT NULL,
    payload TEXT NOT NULL, PRIMARY KEY(profile, revision)
);
CREATE TABLE IF NOT EXISTS draft_backups (
    profile TEXT NOT NULL, revision INTEGER NOT NULL, created INTEGER NOT NULL,
    PRIMARY KEY(profile, revision), FOREIGN KEY(profile, revision) REFERENCES draft_versions(profile, revision)
);
CREATE TABLE IF NOT EXISTS catalog_identities (
    profile TEXT NOT NULL REFERENCES profiles(id), id TEXT NOT NULL, type TEXT NOT NULL, PRIMARY KEY(profile, id)
);
CREATE TABLE IF NOT EXISTS secrets (
    profile TEXT NOT NULL REFERENCES profiles(id), name TEXT NOT NULL, sealed BLOB NOT NULL,
    PRIMARY KEY(profile, name)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, profile TEXT NOT NULL REFERENCES profiles(id), kind TEXT NOT NULL,
    revision INTEGER NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
    payload TEXT, created INTEGER NOT NULL, finished INTEGER
);
CREATE INDEX IF NOT EXISTS jobs_by_profile ON jobs(profile,kind,created);
CREATE UNIQUE INDEX IF NOT EXISTS one_dashboard_job ON jobs(profile,kind) WHERE status IN ('queued','running');
CREATE TABLE IF NOT EXISTS editorial_diagnostics (
    job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    expires INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS editorial_diagnostics_expiry ON editorial_diagnostics(expires);
"""


class Conflict(InputError):
    pass


class CredentialError(InputError):
    pass


def private_directory(root):
    root = Path(root).resolve()
    root.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        info = root.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Use a dashboard data directory with mode 0700 owned by the service user.")
    if (root / ".restore-incomplete").exists():
        raise Conflict("This restore is incomplete. Repeat the restore in an empty directory.")
    return root


@contextmanager
def process_lock(root):
    """Acquire before any migrations, restart recovery or service construction."""
    root = private_directory(root)
    with closing(sqlite3.connect(root / "process.lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError:
            raise Conflict("A dashboard or operator command is already running for this data directory.") from None
        yield


def validate_password(password, confirm):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise InputError("Use 12 to 256 characters for your password.")
    if password != confirm:
        raise InputError("The passwords do not match.")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def password_hash(password, salt):
    return scrypt(password.encode(), salt=salt, n=2**16, r=8, p=2, maxmem=128 * 1024 * 1024)


def token_hash(token):
    return sha256(token.encode()).digest()


class Vault:
    def __init__(self, root, *, allow_create=True, isolated=False):
        self.cipher = None
        path = root / "credentials.key"
        if os.name == "nt" and (isolated or path.exists()):
            # A private evaluation has its own random key, wrapped for this Windows account.
            from cryptography.fernet import Fernet
            from tracker.secrets import _dpapi_protect
            from discovery.credentials import _dpapi_unprotect
            if not path.exists():
                if not allow_create:
                    raise CredentialError("Restore the original evaluation key before starting Curata.")
                with path.open("xb") as output:
                    output.write(_dpapi_protect(Fernet.generate_key()))
                    output.flush()
                    os.fsync(output.fileno())
            if path.is_symlink() or not path.is_file():
                raise CredentialError("Use the original evaluation credential key.")
            self.cipher = Fernet(_dpapi_unprotect(path.read_bytes()))
        if os.name != "nt":
            from cryptography.fernet import Fernet

            supplied = None if isolated else os.environ.get("CATALOG_DISCOVERY_DASHBOARD_KEY")
            if supplied:
                self.cipher = Fernet(supplied.encode("ascii"))
                return
            path = root / "credentials.key"
            if not path.exists():
                if not allow_create:
                    raise CredentialError("Restore the original credential key before starting Curata.")
                with tempfile.NamedTemporaryFile(dir=root, delete=False) as handle:
                    handle.write(Fernet.generate_key())
                    handle.flush()
                    os.fsync(handle.fileno())
                temporary = Path(handle.name)
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
                finally:
                    temporary.unlink()
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise PermissionError("The dashboard credential key must be a private file owned by the service user.")
            self.cipher = Fernet(path.read_bytes())

    def seal(self, profile, name, data):
        blob = encode([profile, name, data]).encode()
        if self.cipher is not None:
            return self.cipher.encrypt(blob)
        from tracker.secrets import _dpapi_protect
        return _dpapi_protect(blob)

    def open(self, profile, name, blob):
        if self.cipher is not None:
            raw = self.cipher.decrypt(blob)
        else:
            from discovery.credentials import _dpapi_unprotect
            raw = _dpapi_unprotect(blob)
        owner, label, data = json.loads(raw)
        if (owner, label) != (profile, name):
            raise ValueError("Dashboard credential binding is invalid.")
        return data


class State:
    def __init__(self, root, *, isolated=False):
        self.isolated = isolated
        self.root = private_directory(root)
        self.path = self.root / "dashboard.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        self.vault = self._verified_vault()

    def _verified_vault(self):
        """Check legacy rows and sealed feed tokens before permitting new writes."""
        links = []
        home = self.root / "homepage.sqlite3"
        if home.is_file():
            with closing(sqlite3.connect(home.as_uri() + "?mode=ro", uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='home_links'").fetchone():
                    links = db.execute("SELECT profile,scope,digest,sealed FROM home_links").fetchall()
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='home_switches'").fetchone():
                    links.extend(db.execute("""SELECT b.profile,'s',s.digest,s.sealed
                        FROM home_switches s JOIN home_batches b ON b.id=s.batch
                        WHERE b.status IN ('ready','sending','blocked')"""))
        with self.db(write=True) as db:
            marker = db.execute("SELECT value FROM instance_control WHERE name='vault'").fetchone()
            saved = db.execute("SELECT profile,name,sealed FROM secrets").fetchall()
            try:
                vault = Vault(self.root, allow_create=not (marker or saved or links), isolated=self.isolated)
                if marker and vault.open("", "instance", marker[0]) != "curata":
                    raise ValueError
                for profile, name, sealed in saved:
                    vault.open(profile, name, sealed)
                for profile, scope, digest, sealed in links:
                    token = vault.open(profile, f"homepage-link-{scope}", sealed)
                    if not compare_digest(token_hash(token), digest):
                        raise ValueError
                if not marker:
                    db.execute("INSERT INTO instance_control(name,value) VALUES ('vault',?)",
                               (vault.seal("", "instance", "curata"),))
                return vault
            except (PermissionError, CredentialError):
                raise
            except Exception:
                raise CredentialError("Cannot unlock saved credentials. Check the original credential key or "
                                      "Windows user and the integrity of the backup.") from None

    @contextmanager
    def db(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def has_owner(self):
        with self.db() as db:
            return db.execute("SELECT 1 FROM accounts WHERE first_owner=1").fetchone() is not None

    def recovery_pending(self):
        with self.db() as db:
            return db.execute("SELECT 1 FROM instance_control WHERE name='recovery'").fetchone() is not None

    def issue_setup_code(self):
        code = secrets.token_urlsafe(18)
        with self.db(write=True) as db:
            if db.execute("SELECT 1 FROM accounts").fetchone():
                raise Conflict("An account already exists. Sign in or reset the owner password.")
            db.execute("INSERT OR REPLACE INTO instance_control VALUES ('setup',?,?)",
                       (token_hash(code), int(time.time()) + 900))
        return code

    def completed_owners(self):
        with self.db() as db:
            return [row[0] for row in db.execute("""SELECT p.id FROM profiles p JOIN accounts a ON a.id=p.owner
                WHERE p.completed=1 AND a.first_owner=1""")]

    def setup(self, username, password, initial=None, *, require_code=False, code=None):
        salt = secrets.token_bytes(32)
        hashed = password_hash(password, salt)
        owner, profile = new_id("a"), new_id("p")
        with self.db(write=True) as db:
            if db.execute("SELECT 1 FROM accounts").fetchone():
                raise Conflict("The owner account already exists. Sign in to continue.")
            if require_code:
                row = db.execute("SELECT value FROM instance_control WHERE name='setup' AND expires>?",
                                 (time.time(),)).fetchone()
                if not (row and isinstance(code, str) and len(code) == 24 and compare_digest(row[0], token_hash(code))):
                    return None
            db.execute("DELETE FROM instance_control WHERE name='setup'")
            db.execute("INSERT INTO accounts VALUES (?,?,?,?,1)", (owner, username, hashed, salt))
            db.execute("INSERT INTO profiles(id,owner) VALUES (?,?)", (profile, owner))
            self._write_draft(db, profile, 1, normalize(initial or empty()))
            return self._session(db, owner)

    def login(self, username, password):
        with self.db() as db:
            user = db.execute("SELECT id,password,salt FROM accounts WHERE username=?", (username,)).fetchone()
        actual = password_hash(password, user["salt"] if user else bytes(32))
        if not compare_digest(actual, user["password"] if user else bytes(64)) or user is None:
            return None
        with self.db(write=True) as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id=? AND password=?",
                              (user["id"], user["password"])).fetchone():
                return None
            return self._session(db, user["id"])

    def _session(self, db, owner):
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (token_hash(token), owner, now + SESSION_TTL))
        return token

    def user(self, token):
        if not token or len(token) != 43:
            return None
        with self.db() as db:
            row = db.execute("""SELECT a.username,a.first_owner,p.id AS profile,p.step,p.completed
                FROM sessions s JOIN accounts a ON a.id=s.owner JOIN profiles p ON p.owner=a.id
                WHERE s.token=? AND s.expires>?""", (token_hash(token), time.time())).fetchone()
            return dict(row) if row else None

    def logout(self, token):
        with self.db(write=True) as db:
            db.execute("DELETE FROM sessions WHERE token=?", (token_hash(token),))

    def update_account(self, *, token=None, current=None, password=None, operator=False):
        """Revoke the owner's sessions and optionally replace their password in the same transaction."""
        with self.db(write=True) as db:
            owner = db.execute("SELECT id,salt,password FROM accounts WHERE first_owner=1").fetchone()
            if not owner:
                raise Conflict("This workspace has no owner yet.")
            if not operator:
                session = token and db.execute("SELECT 1 FROM sessions WHERE token=? AND owner=? AND expires>?",
                                               (token_hash(token), owner["id"], time.time())).fetchone()
                if not session:
                    return False
                if password is not None and not (
                    isinstance(current, str) and 1 <= len(current) <= 256 and
                    compare_digest(password_hash(current, owner["salt"]), owner["password"])
                ):
                    return False
            if password is not None:
                validate_password(password, password)
                salt = secrets.token_bytes(32)
                db.execute("UPDATE accounts SET salt=?,password=? WHERE id=?",
                           (salt, password_hash(password, salt), owner["id"]))
            db.execute("DELETE FROM sessions WHERE owner=?", (owner["id"],))
            return True

    def step(self, profile, value):
        with self.db(write=True) as db:
            db.execute("UPDATE profiles SET step=? WHERE id=? AND completed=0", (value, profile))

    def finish(self, profile):
        with self.db(write=True) as db:
            db.execute("UPDATE profiles SET step=6,completed=1 WHERE id=?", (profile,))

    def integrations(self, profile):
        with self.db() as db:
            row = db.execute("SELECT settings FROM profiles WHERE id=?", (profile,)).fetchone()
            return json.loads(row["settings"])

    @staticmethod
    def invalidate_preferences(db, profile, options):
        # This existing revision already fences preview reuse, publication and scheduled generation.
        options["tracker_revision"] = options.get("tracker_revision", 0) + 1
        db.execute("DELETE FROM jobs WHERE profile=? AND kind IN ('preview','editor-preview')", (profile,))

    def set_integration(self, profile, name, settings, secret=None, *, remove=False, select_tracker=None):
        """Commit a change of tracker with its credentials and invalidate account-specific previews together."""
        blob = self.vault.seal(profile, name, secret) if secret is not None else None
        with self.db(write=True) as db:
            record = db.execute("SELECT settings FROM profiles WHERE id=?", (profile,)).fetchone()
            options = json.loads(record["settings"])
            if select_tracker is not None:
                options["active_tracker"] = select_tracker
                self.invalidate_preferences(db, profile, options)
                db.execute("DELETE FROM secrets WHERE profile=? AND name='review-answers'", (profile,))
            if remove:
                options.pop(name, None)
                db.execute("DELETE FROM secrets WHERE profile=? AND name=?", (profile, name))
            else:
                options[name] = settings
                if blob is not None:
                    db.execute("INSERT OR REPLACE INTO secrets VALUES (?,?,?)", (profile, name, blob))
            db.execute("UPDATE profiles SET settings=? WHERE id=?", (encode(options), profile))

    def secret(self, profile, name):
        with self.db() as db:
            row = db.execute("SELECT sealed FROM secrets WHERE profile=? AND name=?", (profile, name)).fetchone()
        return self.vault.open(profile, name, row["sealed"]) if row else None

    def connection_revision(self, profile, name):
        """Changing or revalidating a sealed credential invalidates existing confirmations."""
        with self.db() as db:
            row = db.execute("SELECT sealed FROM secrets WHERE profile=? AND name=?", (profile, name)).fetchone()
        return sha256(row["sealed"]).digest() if row else None

    def delete_secret(self, profile, name):
        with self.db(write=True) as db:
            db.execute("DELETE FROM secrets WHERE profile=? AND name=?", (profile, name))

    def update_secret(self, profile, name, value):
        """Replace a sealed secret in one transaction; False when it no longer exists (removed meanwhile)."""
        blob = self.vault.seal(profile, name, value)
        with self.db(write=True) as db:
            return db.execute("UPDATE secrets SET sealed=? WHERE profile=? AND name=?", (blob, profile, name)).rowcount == 1

    def draft(self, profile):
        with self.db() as db:
            row = db.execute("""SELECT p.revision,d.payload,d.saved FROM profiles p JOIN draft_versions d
                ON d.profile=p.id AND d.revision=p.revision WHERE p.id=?""", (profile,)).fetchone()
            return {"revision": row["revision"], "draft": normalize(json.loads(row["payload"])), "saved": row["saved"]}

    def draft_at(self, profile, revision):
        with self.db() as db:
            row = db.execute("SELECT payload FROM draft_versions WHERE profile=? AND revision=?",
                             (profile, revision)).fetchone()
            return normalize(json.loads(row["payload"])) if row else empty()

    def draft_backups(self, profile):
        with self.db() as db:
            return [dict(row) for row in db.execute("""SELECT revision,created FROM draft_backups
                WHERE profile=? ORDER BY revision DESC""", (profile,))]

    def save(self, profile, revision, value, *, backup=False, restore=None):
        data = normalize(value) if restore is None else None
        with self.db(write=True) as db:
            row = db.execute("SELECT revision FROM profiles WHERE id=?", (profile,)).fetchone()
            if row["revision"] != revision:
                raise Conflict("This draft was saved elsewhere. Reload it before applying your changes.")
            if restore is not None:
                saved_draft = db.execute("""SELECT d.payload FROM draft_versions d JOIN draft_backups b
                    ON d.profile=b.profile AND d.revision=b.revision WHERE b.profile=? AND b.revision=?""",
                    (profile, restore)).fetchone()
                if saved_draft is None:
                    raise InputError("Choose an available draft backup.")
                data = normalize(json.loads(saved_draft["payload"]))
            if backup or restore is not None:
                db.execute("INSERT OR IGNORE INTO draft_backups VALUES (?,?,?)", (profile, revision, int(time.time())))
            new_revision = revision + 1
            saved = self._write_draft(db, profile, new_revision, data)
            db.execute("UPDATE profiles SET revision=? WHERE id=?", (new_revision, profile))
        return {"revision": new_revision, "draft": data, "saved": saved}

    def _write_draft(self, db, profile, revision, data):
        for group in data["groups"]:
            for row in group["rows"]:
                existing = db.execute("SELECT type FROM catalog_identities WHERE profile=? AND id=?",
                                      (profile, row["id"])).fetchone()
                if existing and existing["type"] != row["type"]:
                    raise InputError("Changing media type requires replacing the catalog with a new identity.")
                db.execute("INSERT OR IGNORE INTO catalog_identities VALUES (?,?,?)",
                           (profile, row["id"], row["type"]))
        saved = int(time.time())
        db.execute("INSERT INTO draft_versions VALUES (?,?,?,?)", (profile, revision, saved, encode(data)))
        return saved

    def recover(self):
        with self.db(write=True) as db:
            db.execute("""UPDATE jobs SET status='failed', message='Interrupted by restart. Start again.',
                payload=NULL, finished=? WHERE status IN ('queued','running')""", (int(time.time()),))
            self._prune_editorial_diagnostics(db, int(time.time()))

    def start_job(self, profile, kind, revision):
        key = new_id("j")
        with self.db(write=True) as db:
            current = db.execute("""SELECT id FROM jobs WHERE profile=? AND kind=? AND status IN ('queued','running')""",
                                 (profile, kind)).fetchone()
            if current:
                raise Conflict("This operation is already running.")
            db.execute("""INSERT INTO jobs(id,profile,kind,revision,status,message,created)
                VALUES (?,?,?,?,'queued','Queued',?)""", (key, profile, kind, revision, int(time.time())))
        return key

    def update_job(self, key, status, message, progress=0, payload=None):
        ended = status in ("done", "failed")
        now = int(time.time()) if ended else None
        audit = None
        if payload and "_editorial_diagnostics" in payload:
            payload = dict(payload)
            audit = payload.pop("_editorial_diagnostics")
        with self.db(write=True) as db:
            if status == "done" and isinstance(audit, dict):
                owner = db.execute("""SELECT 1 FROM jobs j JOIN profiles p ON p.id=j.profile
                    JOIN accounts a ON a.id=p.owner WHERE j.id=? AND j.kind='preview'
                    AND j.status IN ('queued','running') AND a.first_owner=1 AND p.completed=1""", (key,)).fetchone()
                if owner and (payload.get("draft") or {}).get("experimental"):
                    expiry = now + EDITORIAL_DIAGNOSTICS_TTL
                    db.execute("INSERT INTO editorial_diagnostics VALUES (?,?,?)", (key, expiry, encode(audit)))
                    draft = payload["draft"]
                    payload["draft"] = draft | {"experimental": draft["experimental"] | {"diagnostics_until": expiry}}
                    self._prune_editorial_diagnostics(db, now)
            updated = db.execute("""UPDATE jobs SET status=?,message=?,progress=?,payload=?,finished=?
                WHERE id=? AND status IN ('queued','running')""",
                (status, message, progress, encode(payload) if payload is not None else None, now, key))
            if ended and updated.rowcount:
                profile, kind = db.execute("SELECT profile,kind FROM jobs WHERE id=?", (key,)).fetchone()
                db.execute("""DELETE FROM jobs WHERE id IN (
                    SELECT id FROM jobs WHERE profile=? AND kind=? AND finished IS NOT NULL
                    AND NOT EXISTS (SELECT 1 FROM editorial_diagnostics WHERE job=jobs.id)
                    ORDER BY rowid DESC LIMIT -1 OFFSET 16)""", (profile, kind))

    @staticmethod
    def _prune_editorial_diagnostics(db, now):
        db.execute("PRAGMA secure_delete=ON")
        db.execute("DELETE FROM editorial_diagnostics WHERE expires<=?", (now,))
        db.execute("""DELETE FROM editorial_diagnostics WHERE job IN (
            SELECT d.job FROM editorial_diagnostics d JOIN jobs j ON j.id=d.job
            ORDER BY j.rowid DESC LIMIT -1 OFFSET ?)""", (EDITORIAL_DIAGNOSTICS_LIMIT,))

    def prune_editorial_diagnostics(self, now):
        with self.db(write=True) as db:
            self._prune_editorial_diagnostics(db, now)

    def editorial_diagnostics(self, profile, key):
        with self.db() as db:
            row = db.execute("""SELECT d.payload FROM editorial_diagnostics d JOIN jobs j ON j.id=d.job
                JOIN profiles p ON p.id=j.profile JOIN accounts a ON a.id=p.owner
                WHERE j.profile=? AND j.id=? AND j.status='done' AND d.expires>? AND a.first_owner=1 AND p.completed=1""",
                             (profile, key, time.time())).fetchone()
            return json.loads(row[0]) if row else None

    def job(self, profile, key):
        with self.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE profile=? AND id=?", (profile, key)).fetchone()
            return self._job(row)

    def forget_tracker_previews(self, profile):
        with self.db(write=True) as db:
            db.execute("DELETE FROM jobs WHERE profile=? AND kind IN ('preview','editor-preview')", (profile,))

    def cancel_device(self, profile):
        with self.db(write=True) as db:
            db.execute("""UPDATE jobs SET status='failed', message='Device authorization was cancelled.',
                payload=NULL, finished=? WHERE profile=? AND kind='trakt-device' AND status IN ('queued','running')""",
                (int(time.time()), profile))

    def latest(self, profile, kind, revision=None, *, status=None, standard_only=False):
        args = [profile, kind]
        where = "profile=? AND kind=?"
        if revision is not None:
            where += " AND revision=?"
            args.append(revision)
        if status is not None:
            where += " AND status=?"
            args.append(status)
        if standard_only:
            where += " AND json_extract(payload, '$.draft.experimental') IS NULL"
        with self.db() as db:
            row = db.execute(f"SELECT * FROM jobs WHERE {where} ORDER BY rowid DESC LIMIT 1", args).fetchone()
            return self._job(row)

    @staticmethod
    def _job(row):
        if row is None:
            return None
        value = dict(row)
        value["payload"] = json.loads(value["payload"]) if value["payload"] else None
        return value

    def private_dir(self, profile):
        path = self.root / profile
        path.mkdir(mode=0o777 if os.name == "nt" else 0o700, exist_ok=True)
        return path
