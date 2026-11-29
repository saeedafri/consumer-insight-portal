"""Who a signed-in person is to the portal and what they may do and see, from config/access.yml (role-based access):

  role         who they are: super_admin (the portal's owner), analyst (Coresight staff), client (an external
               organisation). Each role has a list of permissions (`roles:` in the file); can() is the one check
  permissions  admin_pages (every admin page; the Access screen can also give Logs, Upload survey and each Forsta page
               one by one, api/signin.py admin_page), manage_team_items (remove anyone's
               boards and views), all_features (every feature and survey whatever the tier), unlimited (no rate limit)
  tier         the package of features and study types the role's people get (staff: `staff.tier`, clients: their own)

Who holds which role: `people:` in the file (the super admin), else staff by their email domain, else a client by
theirs. Adding a role is a few lines of config: its permissions, then its people. Every sign-in is recorded with the
role it had (cip_access_session, cip_access_log). Also: a client organisation (None for Coresight staff), a tier (a package of features and study types), and each
survey's owner and visibility. The API asks here on every request (dictionary lookups, no database), and the session
cookie carries the person's scope so nginx can tell a person who sees everything from one who must be filtered."""
from __future__ import annotations

import json
from datetime import timezone
import time
from functools import lru_cache

import yaml
from sqlalchemy import text

from shared.core.config import REPO_ROOT

CONFIG = REPO_ROOT / "config" / "access.yml"
EVERYTHING = "*"     # the scope of a person who sees every survey and every feature


@lru_cache(maxsize=1)
def rules() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}


def profile(email: str) -> dict | None:
    """{email, role, tier, client, features, study_types} for an email, or None when config says to refuse it."""
    email = email.strip().lower()
    domain = email.rpartition("@")[2]
    r = rules()
    staff = r.get("staff") or {}
    client = next((cid for cid, c in (r.get("clients") or {}).items() if domain in (c.get("domains") or [])), None)
    named = next((role for role, emails in (r.get("people") or {}).items() if email in (emails or [])), None)
    if named:                                          # a role given by name (config `people:`): the super admin
        role, tier, client = named, staff.get("tier", "core"), None
    elif domain in (staff.get("domains") or []):
        role, tier, client = "analyst", staff.get("tier", "core"), None
    elif client:
        role, tier = "client", r["clients"][client].get("tier", "core")
    elif r.get("unknown", "refuse") == "refuse":
        return None
    else:
        role, tier = r["unknown"].get("role", "client"), r["unknown"].get("tier", "demo")
    if "all_features" in permissions_of(role):        # every feature and study type, whatever the tier
        tier = "enterprise"
    package = r["tiers"][tier]
    features = r["features"] if package["features"] == EVERYTHING else list(package["features"])
    if "all_features" not in permissions_of(role):     # the super admin's choice on the Access screen, else the package
        features = menus([f"person:{email}", f"client:{client}", role], tier)
    return {"email": email, "role": role, "tier": tier, "client": client, "features": features,
            "study_types": package["study_types"]}


def menus(choosers: list[str], tier: str) -> list[str]:
    """The features of the first of `choosers` the super admin chose menus for on the Access screen (cip_role_access:
    a person, then their client, then their role), else the tier's package without the chosen_only features. The one
    rule for the portal, the API and the MCP connector: all of them call profile()."""
    r, managed = rules(), managed_features()
    chosen = next((managed[c] for c in choosers if c in managed), None)
    if chosen is not None:
        return choice(chosen)
    package = r["tiers"][tier]["features"]
    every = package == EVERYTHING
    return [f for f in grown(r["features"] if every else package, r["features"] if every else None)
            if f not in r.get("chosen_only", [])]


def choice(saved) -> list[str]:
    """The features an Access screen choice gives (cip_role_access): {"on", "offered"} as saved since 15 Nov 2026, or
    a plain list saved before, when the screen offered fewer menus (grown)."""
    if isinstance(saved, dict):
        return grown(saved.get("on") or [], saved.get("offered") or [])
    return grown(saved, None)


def grown(on, offered) -> list[str]:
    """`on` among every feature, in the catalogue's order. A feature not `offered` when `on` was chosen (None: chosen
    before the menus were split, 15 Nov 2026) is on as the menu it grew from was (config grown_from; "*": always on
    then), so a package or a saved choice lost nothing when the list grew; a later one stays off until chosen."""
    r = rules()
    sources = r.get("grown_from") or {}
    offered = set(offered) if offered is not None else set(r["features"]) - set(sources)
    return [f for f in r["features"]
            if ((f in on) if f in offered else (sources.get(f) == EVERYTHING or sources.get(f) in on))]


def tree() -> list[dict]:
    """config/access.yml `menu`, as the Access screen draws it: [{group, items: [{key?, label, always?, admin?,
    children?}]}], each feature with its label (feature_labels)."""
    labels = rules().get("feature_labels") or {}

    def node(item) -> dict:
        if isinstance(item, str):
            return {"key": item, "label": labels.get(item, item)}
        return {**item, "children": [node(c) for c in item.get("children", [])]} if "children" in item else dict(item)
    return [{"group": g["group"], "items": [node(i) for i in g["items"]]} for g in rules().get("menu") or []]


def inherited(target: str) -> list[str] | None:
    """What a target of the Access screen ("analyst", "client:acme", "person:ana@x.com") gets with no choice of its
    own: a person their client's or role's menus, a client the client role's, a role its package. None: no such target."""
    r = rules()
    kind, _, name = target.partition(":")
    if kind == "person":
        who = profile(name)
        if not who or "all_features" in permissions_of(who["role"]):
            return None
        return menus([f"client:{who['client']}", who["role"]], who["tier"])
    if kind == "client":
        found = (r.get("clients") or {}).get(name)
        return menus(["client"], found.get("tier", "core")) if found else None
    said = (r.get("roles") or {}).get(target)
    if said is None or said.get("permissions") == EVERYTHING:
        return None
    default = r.get("staff") if target == "analyst" else r.get("unknown")   # `unknown` may be the word "refuse"
    return menus([], default.get("tier", "core") if isinstance(default, dict) else "core")


def permissions_of(role: str) -> set[str]:
    """A role's permissions from config/access.yml `roles:` ("*" = all of them)."""
    granted = ((rules().get("roles") or {}).get(role) or {}).get("permissions") or []
    return set(PERMISSIONS) if granted == EVERYTHING else set(granted)


PERMISSIONS = ("admin_pages", "manage_team_items", "all_features", "unlimited", "manage_roles")
MANAGED = {"at": -1e9, "roles": {}}   # cip_role_access as last read (managed_features)
MANAGED_SECONDS = 30                  # how stale it may be in another worker after the super admin saves


def managed_features() -> dict[str, list[str]]:
    """Each role's features (menus) as the super admin set them on the Access screen (cip_role_access), read at most
    every MANAGED_SECONDS. Empty before the first save, or with the database out of reach (then the packages apply)."""
    if time.monotonic() - MANAGED["at"] > MANAGED_SECONDS:
        try:
            from shared.core.database import get_engine   # here, not on top: the ETL reads access without the API's tables
            with get_engine("app").connect() as conn:
                rows = conn.execute(text("SELECT role, features, updated_at FROM cip_role_access")).all()
            MANAGED["roles"] = {role: chosen for role, features, _ in rows if (chosen := json.loads(features)) is not None}   # null: dropped
            # when access last changed (UTC): sign-in cookies older than this are re-checked (api/signin.stale_before)
            MANAGED["changed"] = max([MANAGED.get("changed", 0)] + [when.replace(tzinfo=timezone.utc).timestamp() for *_, when in rows if when])
        except Exception:   # noqa: BLE001   no table yet, or the database out of reach: keep what was read last
            pass
        MANAGED["at"] = time.monotonic()
    return MANAGED["roles"]


def menus_changed() -> None:
    """Called when the Access page saved or dropped menus (api/main.py applied): this process reads them again at once,
    and sign-in cookies issued before now are re-checked (api/signin.stale_before)."""
    MANAGED["at"], MANAGED["changed"] = -1e9, time.time()


def can(person: dict, permission: str) -> bool:
    """The one role check: may this person do `permission` (one of PERMISSIONS). Never through an API key: a key reads
    the data as its owner, with none of their admin powers (a leaked super admin's key managed every team's items;
    second review, 15 Nov 2026)."""
    return person.get("sid") != "api-key" and permission in permissions_of(person["role"])


def internal(person: dict) -> bool:
    return person["client"] is None and person["role"] != "client"


def scope(person: dict) -> str:
    """"*" for someone who sees every survey and feature, else "client:tier": the key their filtered answers are cached
    under, and the part of the cookie nginx reads (deploy/cip_auth.js)."""
    every = set(rules()["features"]) - set(rules().get("chosen_only", []))   # opt-in features are not nginx files: they never split the cache
    if internal(person) and person["study_types"] == EVERYTHING and set(person["features"]) >= every:
        return EVERYTHING
    # a weekly tracker closed with its menu takes its waves away (sees): two people of one client and tier who differ
    # in it must not share cached answers (15 Nov 2026)
    hidden = sorted(m for m in (rules().get("family_menus") or {}).values() if m not in person["features"])
    # staff see commissioned studies a client-less outsider does not: never one key for both (review of 20 Nov 2026)
    owner = person["client"] or ("staff" if internal(person) else "")
    return f"{owner}:{person['tier']}" + (f":without:{'+'.join(hidden)}" if hidden else "")


def owner(wave: dict) -> dict:
    """{client, visibility} of one wave (needs survey_id and survey_family): a survey_id entry, else its family's."""
    surveys = rules().get("surveys") or {}
    found = (surveys.get("ids") or {}).get(wave["survey_id"]) or (surveys.get("families") or {}).get(wave.get("survey_family")) or {}
    return {"client": found.get("client"), "visibility": found.get("visibility", surveys.get("default_visibility", "all"))}


def sees(person: dict, wave: dict, tracker_menus: bool = True) -> bool:
    """May this person open this wave: its weekly tracker's menu is theirs (family_menus; tracker_menus=False for a databank,
    whose own menu decides), their tier opens its study type, and its visibility admits them."""
    menu = (rules().get("family_menus") or {}).get(wave.get("survey_family")) if tracker_menus else None
    if menu and menu not in person["features"]:   # Shopping & Spending, or the China weekly tracker, off on the Access screen
        return False
    if person["study_types"] != EVERYTHING and wave.get("study_type") not in person["study_types"]:
        return False
    rule = owner(wave)
    if rule["visibility"] == "all" or internal(person):
        return True
    return rule["visibility"] == "client" and rule["client"] is not None and rule["client"] == person["client"]


def allows(person: dict, feature: str) -> bool:
    return feature in person["features"]


BUCKETS: dict[tuple[str, str], tuple[float, float]] = {}   # (email, kind) → (tokens left, when counted)
TODAY: dict[tuple[str, str], tuple[str, int]] = {}   # (email, kind) → (date, requests that day)


def spend(email: str, kind: str) -> bool:
    """One request from a per-person token bucket of `limits[kind]` a minute; False when it is empty.
    ponytail: per worker (2 workers allow twice the rate); a shared store if the limit must be exact."""
    person = profile(email) if "@" in email else None
    if person and can(person, "unlimited") and kind != "api":   # the super admin is never throttled; their API keys are
        return True
    rate = float((rules().get("limits") or {}).get(kind, 60))
    now = time.monotonic()
    tokens, at = BUCKETS.get((email, kind), (rate, now))
    tokens = min(rate, tokens + (now - at) * rate / 60)
    if tokens < 1:
        BUCKETS[(email, kind)] = (tokens, now)
        return False
    BUCKETS[(email, kind)] = (tokens - 1, now)
    return True


def display_name(email: str) -> str:
    """A person's name from their address ("jane.doe@x.com" is Jane Doe): /api/v1/me and the Ask log (api/ask_log.py)."""
    return email.split("@")[0].replace(".", " ").title()


def spend_today(email: str, kind: str, spend: bool = True) -> bool:
    """One request from a per-person allowance of `daily_limits[kind]` a day (config/access.yml); False once it is used up.
    spend=False only says whether one is left (api/main.py ask_answer, before it answers).
    api/ask_model.py reply_json, set up by api/main.py ask_answer: each AI call (a reading or a plan; repeats come
    from the readings, free), so one person or a script cannot spend the month's AI budget in a day.
    ponytail: per worker and in memory (a restart starts the day again); a shared store if it must be exact."""
    person = profile(email) if "@" in email else None
    if person and can(person, "unlimited"):
        return True
    day = time.strftime("%Y-%m-%d")
    seen_day, used = TODAY.get((email, kind), (day, 0))
    used = used if seen_day == day else 0
    if used >= int((rules().get("daily_limits") or {}).get(kind, 200)):
        return False
    if spend:
        TODAY[(email, kind)] = (day, used + 1)
    return True
