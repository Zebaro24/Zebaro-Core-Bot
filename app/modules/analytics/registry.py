"""The one list of services that may send events. A new service = an entry here + the script tag there.

`slug` is the project's slug on zebaro.dev (/work/<slug>): that is what ties a service's numbers to
its project page. A site is recognised by the Origin of the request; a service without a site sends
its own key, and only the key's SHA-256 is kept here (the repo is public):

    python -c "import secrets,hashlib; k=secrets.token_urlsafe(32); print(k, hashlib.sha256(k.encode()).hexdigest())"
"""

import hashlib
import hmac
from dataclasses import dataclass

VIEW = "view"  # a page view: every site may send it


@dataclass(frozen=True)
class Service:
    slug: str
    title: str
    domains: tuple[str, ...] = ()
    events: tuple[str, ...] = ()
    goals: tuple[str, ...] = ()  # of `events`: what the owner wants a visitor to do
    key_sha256: str = ""

    def accepts(self, event: str) -> bool:
        return event in self.events or (event == VIEW and bool(self.domains))


SERVICES: tuple[Service, ...] = (
    Service(
        slug="zebaro-dev",
        title="zebaro.dev",
        domains=("zebaro.dev",),
        events=("cv_download", "contact_sent", "project_open"),
        goals=("cv_download", "contact_sent"),
    ),
    Service(
        slug="bento",
        title="Bento",
        domains=("bento.zebaro.dev",),
        events=("demo_start",),
        goals=("demo_start",),
        key_sha256="6aa05a768bb9c7a062c1eedc114ea67da67fd59f7d938b39efc100f33c148831",
    ),
)
SITE = SERVICES[0]

# `pnpm dev` of the site against a local bot (DEBUG=True); production never takes it.
_DEV_ORIGIN = "http://localhost:3000"


def by_slug(slug: str) -> Service | None:
    return next((s for s in SERVICES if s.slug == slug), None)


def by_origin(origin: str, debug: bool = False) -> Service | None:
    if debug and origin == _DEV_ORIGIN:
        return SERVICES[0]
    return next((s for s in SERVICES if origin in {f"https://{domain}" for domain in s.domains}), None)


def by_key(key: str) -> Service | None:
    digest = hashlib.sha256(key.encode()).hexdigest()
    return next((s for s in SERVICES if s.key_sha256 and hmac.compare_digest(s.key_sha256, digest)), None)
