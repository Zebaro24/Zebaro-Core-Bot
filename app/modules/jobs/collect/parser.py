import json
import logging
from datetime import datetime
from urllib.parse import quote, urlparse

from bs4 import BeautifulSoup
from playwright.async_api import Browser, Page, Response, TimeoutError, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright_stealth import Stealth

from app.core.config import settings
from app.modules.jobs.collect.home import home_proxy, home_proxy_up
from app.modules.jobs.collect.listeners.base import BaseListeners
from app.modules.jobs.collect.listeners.bazait import BazaITListeners
from app.modules.jobs.collect.listeners.djinni import DjinniListeners
from app.modules.jobs.collect.listeners.dou import DouListeners
from app.modules.jobs.collect.listeners.happymonday import HappyMondayListeners
from app.modules.jobs.collect.listeners.jooble import JoobleListeners
from app.modules.jobs.collect.listeners.linkedin import LinkedInListeners
from app.modules.jobs.collect.listeners.no_fluff_jobs import NoFluffJobsListeners
from app.modules.jobs.collect.listeners.robota_ua import RobotaUAListeners
from app.modules.jobs.collect.listeners.wellfound import WellfoundListeners
from app.modules.jobs.collect.listeners.work_ua import WorkUAListeners
from app.modules.jobs.collect.runs import new_counts
from app.modules.jobs.collect.search_window import mark_full_pass, pages_for, window_seconds
from app.modules.jobs.container import Job, JobStorage, known_count

logger = logging.getLogger("job_searcher.parser")


def platform_names() -> set[str]:
    """Names of the platforms the current searches cover, as they are stored on a Job."""
    from app.modules.jobs.collect.urls import urls

    names = set()
    for url in urls:
        listeners = _LISTENERS.get(urlparse(url).netloc)
        if listeners and listeners.platform_name:
            names.add(listeners.platform_name)
    return names


def _is_challenge(title: str, content: str) -> bool:
    # The title first: Cloudflare puts a long inline stylesheet before it, so on Work.ua's
    # vacancy pages "Трохи зачекайте…" sat past any fixed slice of the HTML and went unseen.
    head = f"{title}\n{content[:4000]}".lower()
    return any(marker in head for marker in _CHALLENGE_MARKERS)


_LISTENERS: dict[str, BaseListeners] = {
    "www.work.ua": WorkUAListeners(),
    "robota.ua": RobotaUAListeners(),
    "nofluffjobs.com": NoFluffJobsListeners(),
    "ua.jooble.org": JoobleListeners(),
    "djinni.co": DjinniListeners(),
    "jobs.dou.ua": DouListeners(),
    "happymonday.ua": HappyMondayListeners(),
    "app.bazait.com": BazaITListeners(),
    "wellfound.com": WellfoundListeners(),
    "www.linkedin.com": LinkedInListeners(),
}

_PAGE_TIMEOUT_MS = 10_000
_RENDER_TIMEOUT_MS = 8_000
# A bot-check interstitial reloads itself after a few seconds; this is the second chance
# the list gets before the source is written off as blocked.
_CHALLENGE_WAIT_MS = 6_000
# Upper bound of vacancy pages opened per site in one run: the very first run after adding a
# source can see a hundred new vacancies, and each page costs a couple of seconds. Per site, not
# per run: a run-wide 60 went to DOU's eight searches first, and Robota.ua's vacancies arrived
# with "the site shows the description only on its page" (06.10.2026).
MAX_DETAIL_PAGES = 40

# Which browser the Playwright server launches for us. Its default is "chromium headless
# shell" — a stripped build that Cloudflare recognises: Work.ua, Robota.ua and HappyMonday
# answered it with a "Трохи зачекайте…" page on every run. The full Chromium in its new
# headless mode, from the same image, got through all three in a live check (23.09.2026).
_LAUNCH_OPTIONS = {"channel": "chromium", "headless": True}


def browser_endpoint() -> str:
    """The Playwright server address with the launch options it passes to the browser."""
    separator = "&" if "?" in settings.playwright_ws_endpoint else "?"
    return f"{settings.playwright_ws_endpoint}{separator}launch-options={quote(json.dumps(_LAUNCH_OPTIONS))}"


# A headless browser's own user agent says HeadlessChrome and its context has no locale or
# timezone. The Cloudflare-guarded boards look exactly at that fingerprint, so every page is
# opened from a context that looks like the browser a person in Kyiv would use.
_CONTEXT_OPTIONS = {
    "user_agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
    ),
    "locale": "uk-UA",
    "timezone_id": "Europe/Kyiv",
    "viewport": {"width": 1440, "height": 900},
    "extra_http_headers": {"Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8,en-US;q=0.7,en;q=0.6"},
}

# Text a bot check leaves on the page instead of the vacancies.
_CHALLENGE_MARKERS = (
    "just a moment",
    "трохи зачекайте",  # Cloudflare's page in Ukrainian — what Work.ua and Robota.ua show
    "один момент",
    "checking your browser",
    "challenge-platform",
    "cf-challenge",
    "enable javascript and cookies",
)


class JobParser:
    def __init__(self, urls: list[str], job_storage: JobStorage) -> None:
        self.urls = urls
        self.job_storage = job_storage
        # The home PC was needed and did not answer: its boards were skipped (the alert reads it).
        self.home_down = False
        self.home_skipped: list[str] = []  # the boards skipped for it, in the order of the searches
        self.browser_down = False  # Playwright was not there: nothing was opened
        # Per board: searches opened, cards on their pages, pages that failed, searches skipped (runs.py).
        self.counts: dict[str, dict[str, int]] = {}
        self.seen: dict[str, set[str]] = {}  # per board, the ids of its cards: the day counts distinct ones

    def _count(self, listeners: BaseListeners, field: str, n: int = 1) -> None:
        if listeners.platform_name:
            self.counts.setdefault(listeners.platform_name, new_counts())[field] += n

    @staticmethod
    async def _goto(page: Page, url: str) -> Response | None:
        try:
            return await page.goto(url, wait_until="load", timeout=_PAGE_TIMEOUT_MS)
        except TimeoutError:
            raise
        except PlaywrightError as e:
            # One dropped connection (net::ERR_CONNECTION_CLOSED) left the tab still navigating, to
            # Chromium's error page and then to the failed URL, and every next goto on it was
            # "interrupted by another navigation": one blip cost the run ten searches (08.12.2026).
            # Let the tab settle, then try once more.
            logger.warning("Opening %s failed (%s) — letting the tab settle, one more try", url, str(e).splitlines()[0])
            try:
                await page.wait_for_load_state("load", timeout=_RENDER_TIMEOUT_MS)
            except PlaywrightError:
                pass
            return await page.goto(url, wait_until="load", timeout=_PAGE_TIMEOUT_MS)

    @staticmethod
    async def _get_page_content(page: Page, url: str, wait_selector: str | None = None) -> str:
        status = None
        try:
            response = await JobParser._goto(page, url)
            status = response.status if response else None
        except TimeoutError:
            logger.error("Timeout for %s — continuing with current page state", url)

        if wait_selector:
            try:
                await page.wait_for_selector(wait_selector, timeout=_RENDER_TIMEOUT_MS)
            except TimeoutError:
                # Either the site renders nothing for us, or it shows a bot check that
                # reloads itself — worth one more wait before giving the source up.
                if _is_challenge(await page.title(), await page.content()):
                    logger.warning("Bot check on %s (HTTP %s), waiting it out", url, status)
                    await page.wait_for_timeout(_CHALLENGE_WAIT_MS)
                    try:
                        await page.wait_for_selector(wait_selector, timeout=_RENDER_TIMEOUT_MS)
                    except TimeoutError:
                        logger.error("%s is blocked by a bot check (HTTP %s) — no vacancies", url, status)
                else:
                    logger.warning(
                        "%s did not appear on %s (HTTP %s, title %r) — nothing rendered",
                        wait_selector,
                        url,
                        status,
                        await page.title(),
                    )
        return str(await page.content())

    @staticmethod
    async def _new_page(browser: Browser, proxy: dict[str, str] | None = None) -> Page:
        context = await browser.new_context(**_CONTEXT_OPTIONS, proxy=proxy)  # type: ignore[arg-type]
        page = await context.new_page()
        await Stealth().apply_stealth_async(page)
        return page

    async def _home_page(self, browser: Browser, needed: bool) -> Page | None:
        """A page that goes out through the owner's PC, when it is configured, needed and up."""
        proxy = home_proxy()
        if not needed or proxy is None:
            return None
        if not await home_proxy_up(proxy):
            self.home_down = True
            return None
        return await self._new_page(browser, proxy)

    @staticmethod
    def _page_for(listeners: BaseListeners, direct: Page, home: Page | None) -> Page | None:
        """Where a board is opened from; None — it needs the home PC and the PC is not there."""
        if not listeners.via_home or home_proxy() is None:
            return direct  # no home proxy configured: straight from the server, as before
        return home

    @staticmethod
    async def _playwright_available() -> bool:
        from app.core.service_manager import ServiceManager

        if not await ServiceManager.get_instance().check_infra_health("playwright"):
            logger.warning("Playwright unavailable, skipping")
            return False
        return True

    async def parse_urls(self) -> None:
        if not await self._playwright_available():
            self.browser_down = True
            return

        logger.info("Starting parse for %d URLs", len(self.urls))
        async with async_playwright() as pw:
            browser = await pw.chromium.connect(browser_endpoint())
            direct = await self._new_page(browser)
            needs_home = any(self.get_listeners(urlparse(url).netloc).via_home for url in self.urls)
            home = await self._home_page(browser, needs_home)
            started = datetime.utcnow()
            windows: dict[str, int] = {}
            full_pass: dict[str, bool] = {}

            for url_text in self.urls:
                netloc = urlparse(url_text).netloc
                listeners = self.get_listeners(netloc)
                page = self._page_for(listeners, direct, home)
                if page is None:
                    logger.info("Skipping %s: the home PC is not reachable", url_text)
                    self._count(listeners, "skipped")
                    if listeners.platform_name and listeners.platform_name not in self.home_skipped:
                        self.home_skipped.append(listeners.platform_name)
                    continue
                via = " (via the home PC)" if page is home else ""
                self._count(listeners, "searches")
                name = listeners.platform_name
                if not (listeners.windowed and name):
                    await self._parse_search_page(page, listeners, url_text, url_text, via)
                    continue
                if name not in windows:
                    windows[name] = await window_seconds(name, started)
                    logger.info("%s window: %.1f h", name, windows[name] / 3600)
                found = await self._parse_windowed(page, listeners, url_text, windows[name], via)
                full_pass[name] = full_pass.get(name, True) and found > 0

            await browser.close()

        # Every search of the board got cards: the next run's window starts from here.
        for name, complete in full_pass.items():
            if complete:
                await mark_full_pass(name, started)

        logger.info("Parse complete. Total: %d jobs", len(self.job_storage.jobs))

    async def _parse_search_page(
        self, page: Page, listeners: BaseListeners, page_url: str, search_url: str, via: str, first: bool = True
    ) -> list[Job]:
        """One list page into the storage. The vacancies keep `search_url` — the search as it is
        listed in urls.py, whatever window or page was asked for — so the funnel's keys stay put."""
        netloc = urlparse(page_url).netloc
        logger.info("Parsing: %s%s", page_url, via)
        try:
            html_content = await self._get_page_content(page, page_url, listeners.get_list_wait_selector())
        except Exception:
            # A page that fails to load must not cost every other source its vacancies.
            logger.exception("Could not open %s, moving on to the next search", page_url)
            self._count(listeners, "failed")
            return []

        jobs = self._parse_list(listeners, BeautifulSoup(html_content, "html.parser"), search_url)
        self._count(listeners, "cards", len(jobs))
        if listeners.platform_name:
            self.seen.setdefault(listeners.platform_name, set()).update(
                key for job in jobs if (key := job.job_id or job.link)
            )
        repeated = sum(not self.job_storage.add_job(job) for job in jobs)

        if jobs:
            logger.info("Found %d jobs on %s (%d already found by another search)", len(jobs), netloc, repeated)
            return jobs
        title = await self._title(page)
        if _is_challenge(title or "", html_content):
            # A bot check the wait did not get past: the board turned us away this time, its
            # parser is fine — the day's message says "blocked", not "broken" (08.12.2026).
            self._count(listeners, "blocked")
        elif first:
            # A source that suddenly gives nothing is a broken selector or a block,
            # and silence in the logs is how it stayed unnoticed for weeks.
            logger.warning("Found 0 jobs on %s (page title %r)", netloc, title)
        return jobs

    async def _parse_windowed(self, page: Page, listeners: BaseListeners, url: str, window_s: int, via: str) -> int:
        """A windowed search, page after page while a page is full and brings an unseen id."""
        found = 0
        for number in range(pages_for(window_s)):
            first = number == 0
            jobs = await self._parse_search_page(
                page, listeners, listeners.search_url(url, window_s, number), url, via, first
            )
            found += len(jobs)
            ids = [job.job_id for job in jobs if job.job_id]
            if len(jobs) < (listeners.page_size or 0) or await known_count(listeners.platform_name, ids) == len(ids):
                break
        return found

    @staticmethod
    async def _title(page: Page) -> str | None:
        # Only for the log line: a page mid-navigation or crashed must not end the run.
        try:
            return await page.title()
        except Exception:
            return None

    @staticmethod
    def _parse_list(listeners: BaseListeners, soup: BeautifulSoup, search_url: str | None = None) -> list[Job]:
        jobs = []
        for job_elem in listeners.get_all_jobs(soup):
            try:
                jobs.append(
                    Job(
                        platform_name=listeners.platform_name,
                        job_id=listeners.get_job_id(job_elem),
                        title=listeners.get_title(job_elem),
                        company=listeners.get_company(job_elem),
                        description=listeners.get_description(job_elem),
                        location=listeners.get_location(job_elem),
                        date=listeners.get_date(job_elem),
                        link=listeners.get_link(job_elem),
                        search_url=search_url,
                        **listeners.get_details(job_elem),
                    )
                )
            except Exception as e:
                # One odd card (an ad, a half-rendered tooltip) used to raise out of the whole
                # run — and then no vacancy from any site arrived.
                logger.warning("Skipped a %s card that did not parse: %s", listeners.platform_name, e)
        return jobs

    async def fetch_descriptions(self, jobs: list[Job]) -> None:
        """Replace list snippets with the full description from each vacancy's own page.

        The lists show a couple of lines at best (DOU, Work.ua) or nothing at all (Robota.ua,
        No Fluff Jobs, HappyMonday, BazaIT). Both the relevance score and the Telegram message
        are only as good as this text. Call it after the title filter, so pages of vacancies
        that are rejected anyway are never opened.
        """
        per_site: dict[str | None, int] = {}
        targets = []
        for job in jobs:
            listeners = self.get_listeners_by_platform(job.platform_name)
            if not job.link or not listeners or not listeners.detail_description:
                continue
            if per_site.get(job.platform_name, 0) < (listeners.max_detail_pages or MAX_DETAIL_PAGES):
                per_site[job.platform_name] = per_site.get(job.platform_name, 0) + 1
                targets.append(job)
        if not targets or not await self._playwright_available():
            return

        logger.info("Fetching full descriptions for %d vacancies", len(targets))
        fetched = 0
        # Work.ua lets the list through but guards every vacancy page with a check no headless
        # browser passes (checked 23.09.2026). Each blocked page costs ~20 s of waiting, so
        # after the first one the rest of that site keeps its list snippet.
        blocked: set[str | None] = set()
        async with async_playwright() as pw:
            browser = await pw.chromium.connect(browser_endpoint())
            direct = await self._new_page(browser)
            home = await self._home_page(browser, any(self._via_home(job) for job in targets))

            for job in targets:
                listeners = self.get_listeners_by_platform(job.platform_name)
                if listeners is None or not job.link or job.platform_name in blocked:
                    continue
                page = self._page_for(listeners, direct, home)
                if page is None:
                    continue
                try:
                    html_content = await self._get_page_content(
                        page, listeners.detail_url(job.link), listeners.detail_description
                    )
                    description = listeners.get_detail_description(BeautifulSoup(html_content, "html.parser"))
                    if not description and _is_challenge(await page.title(), html_content):
                        blocked.add(job.platform_name)
                        logger.warning(
                            "%s vacancy pages are behind a bot check — its vacancies keep the list snippet",
                            job.platform_name,
                        )
                        continue
                except Exception as e:
                    # One broken page must not cost the rest of the batch its descriptions.
                    logger.warning("Could not read the vacancy page %s: %s", job.link, e)
                    continue
                if description and len(description) > len(job.description or ""):
                    job.description = description
                    fetched += 1

            await browser.close()

        logger.info("Full descriptions: %d of %d", fetched, len(targets))

    def _via_home(self, job: Job) -> bool:
        listeners = self.get_listeners_by_platform(job.platform_name)
        return bool(listeners and listeners.via_home)

    @staticmethod
    def get_listeners(netloc: str) -> BaseListeners:
        if netloc not in _LISTENERS:
            raise ValueError(f"No listeners registered for: {netloc}")
        return _LISTENERS[netloc]

    @staticmethod
    def get_listeners_by_platform(platform_name: str | None) -> BaseListeners | None:
        return next((listeners for listeners in _LISTENERS.values() if listeners.platform_name == platform_name), None)
