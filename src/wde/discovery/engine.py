"""DiscoveryEngine (Module C orchestrator, architecture §5.9).

Runs the sources for one page state, reconciles into DiscoveredElements,
corroborates with event instrumentation, optionally runs the visual interface,
computes the state fingerprint and builds the page summary. Discovery never
interacts — it observes and returns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from playwright.async_api import Page

from wde.discovery.mutation import MutationReport, MutationWatcher
from wde.discovery.reconcile import DiscoveredElement, merge_event_sources, reconcile
from wde.discovery.sources import A11yScanner, DomScanner, EventInstrumentor, SourceReport
from wde.discovery.summary import build_page_summary
from wde.discovery.visual import VisualReport, VisualScanner
from wde.errors import IdentityError
from wde.identity.state import route_of, state_fingerprint
from wde.logging_setup import get_logger

log = get_logger(__name__)


@dataclass
class PageDiscovery:
    route: str
    url: str
    state_fingerprint: str
    elements: list[DiscoveredElement]
    page_title: str = ""
    events: list[dict] = field(default_factory=list)
    sources_report: list[SourceReport] = field(default_factory=list)
    mutations: MutationReport | None = None
    visual_report: VisualReport | None = None
    page_summary: dict = field(default_factory=dict)

    @property
    def uncertain_elements(self) -> list[DiscoveredElement]:
        return [e for e in self.elements if e.uncertain]


class DiscoveryEngine:
    def __init__(
        self,
        *,
        rescan_config: dict | None = None,
        vision=None,
        enable_visual: bool = True,
        enable_a11y: bool = True,
    ) -> None:
        rescan = rescan_config or {}
        self.dom = DomScanner()
        self.a11y = A11yScanner()
        self.events = EventInstrumentor()
        self.mutations = MutationWatcher(
            debounce_ms=int(rescan.get("debounce_ms", 800)),
            max_per_page=int(rescan.get("max_per_page", 12)),
        )
        self.visual = VisualScanner(vision) if (vision and enable_visual) else None

    async def scan(self, page: Page, *, with_mutations: bool = False, dom_only: bool = False) -> PageDiscovery:
        """Discover everything interactive on the current page state.

        ``dom_only`` runs the cheap pass used at intermediate scroll positions
        (see wde.scrolling.engine): DOM + events, no CDP a11y session and no
        visual pass.
        """
        await self.events.install(page)
        await self.mutations.install(page)

        url = page.url
        route = route_of(url)
        observations: list[tuple[dict, str]] = []
        sources_report: list[SourceReport] = []

        dom_obs, dom_report = await self.dom.scan(page)
        observations.extend((obs, self.dom.source) for obs in dom_obs)
        sources_report.append(dom_report)

        ax_report: SourceReport | None = None
        if not dom_only:
            ax_obs, ax_report = await self.a11y.scan(page)
            observations.extend((obs, self.a11y.source) for obs in ax_obs)
            sources_report.append(ax_report)

        elements = reconcile(observations)

        events = await self.events.collect(page)
        merge_event_sources(elements, events)

        visual_report: VisualReport | None = None
        if self.visual is not None and not dom_only:
            new_candidates, visual_report = await self.visual.scan(page, elements)
            for obs in new_candidates:
                from wde.discovery.sources import element_identity

                elements.append(
                    DiscoveredElement(observation=obs, identity_hash=element_identity(obs), sources={"visual"})
                )

        if with_mutations:
            mutation_report = await self.mutations.wait_for_changes(page)
        else:
            mutation_report = MutationReport()

        # KI-017 normalization: the state fingerprint is computed from the
        # DOM-sourced identity set only, so a dom-only intermediate scan and a
        # full multi-source scan of the SAME surface yield the SAME fingerprint
        # (a11y-only and visual-only identities deliberately do not contribute
        # — one surface, one pages row; the a11y reconciliation audit pass still
        # detects them as missing elements if discovery missed them).
        identity_hashes = [e.identity_hash for e in elements
                           if not e.collision and self.dom.source in e.sources]
        fingerprint = state_fingerprint(route, identity_hashes)
        page_title = await _title(page)

        discovery = PageDiscovery(
            route=route,
            url=url,
            state_fingerprint=fingerprint,
            elements=elements,
            page_title=page_title,
            events=events,
            sources_report=sources_report,
            mutations=mutation_report,
            visual_report=visual_report,
        )
        discovery.page_summary = build_page_summary(
            route=route,
            page_title=page_title,
            state_fingerprint=fingerprint,
            elements=[e.observation for e in elements],
        )
        if not fingerprint:
            raise IdentityError(f"State fingerprint could not be computed for {url}")
        log.info(
            "discovery.scanned",
            route=route,
            elements=len(elements),
            uncertain=len(discovery.uncertain_elements),
            events=len(events),
        )
        return discovery


async def _title(page: Page) -> str:
    try:
        return await page.title()
    except Exception:  # noqa: BLE001 - title unavailable mid-navigation
        return ""


def host_of(url: str) -> str:
    return urlsplit(url).netloc
