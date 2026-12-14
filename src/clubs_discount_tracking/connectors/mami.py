from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser

from clubs_discount_tracking.connectors.base import BaseConnector, ConnectorPayload
from clubs_discount_tracking.models import BenefitType, Channel, RawOffer, SyncStatus
from clubs_discount_tracking.normalization.terms_parser import parse_hebrew_terms

logger = logging.getLogger(__name__)

MAMI_BASE = "https://www.hi-mami.com"
MAMI_SITEMAP = f"{MAMI_BASE}/sitemap.xml"
MAMI_MONEY_REGULATIONS = f"{MAMI_BASE}/regulations/mamiplus-mamimoney"

# The default pipeline page budget (60) is far below the ~600 brands Mami publishes; this connector sizes itself.
MAMI_MAX_BRANDS = int(os.environ.get("CDT_MAMI_MAX_BRANDS", "1500"))
MAMI_WORKERS = int(os.environ.get("CDT_MAMI_WORKERS", "6"))

_ONLINE_SUFFIX_RE = re.compile(r"\s+(?:אונליין|אונלין|online|אתר|האתר)\s*$", re.IGNORECASE)
_TITLE_SUFFIX_RE = re.compile(r"\s+-\s+(?:קוד קופון|קופון|הנחות|הטבות).*$")
_END_RE = re.compile(r"מסתיים\s*ב-?\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?")
_START_RE = re.compile(r"החל\s*מ-?\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?")
_VALID_UNTIL_RE = re.compile(r"בתוקף\s*עד(?:\s*ה)?\s*-?\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?")
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def clean_brand_name(raw: str) -> str:
    """'Delta אונליין' -> 'Delta' so the merchant resolver matches the canonical merchant/aliases."""
    name = re.sub(r"\s+", " ", raw or "").strip()
    name = _ONLINE_SUFFIX_RE.sub("", name).strip()
    return name or (raw or "").strip()


def _mk_date(day: str, month: str, year: str | None, today: date) -> date | None:
    try:
        d, m = int(day), int(month)
        if year:
            y = int(year)
            y += 2000 if y < 100 else 0
            return date(y, m, d)
        cand = date(today.year, m, d)
        # dd.mm without a year: a date more than ~200 days in the past means next year's
        if cand < today - timedelta(days=200):
            cand = date(today.year + 1, m, d)
        return cand
    except ValueError:
        return None


def _first_date(rx: re.Pattern[str], text: str, today: date) -> date | None:
    if rx is _END_RE:
        if re.search(r"מסתיים\s+היום", text or ""):
            return today
        if re.search(r"מסתיים\s+מחר", text or ""):
            return today + timedelta(days=1)
    m = rx.search(text or "")
    return _mk_date(m.group(1), m.group(2), m.group(3), today) if m else None


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", t or "").strip()


def campaign_id_of(url: str) -> str | None:
    q = parse_qs(urlparse(url).query)
    v = q.get("campaignId") or q.get("campaignid")
    return v[0] if v else None


class MamiPublicConnector(BaseConnector):
    """
    Priority Club - Mami Club (hi-mami.com), public data only (no login, no cookies).

    The site serves a server-rendered HTML snapshot for every brand page, containing the member
    campaigns of the brand (including Mami Plus exclusives and Mami Money accrual lines). Per brand we read:
      * /brands/<slug>                    -> campaign list (title, end date, Mami Plus flag, accrual tag) + the
                                             brand-level "N% צבירת Mami Money" accrual block
      * /brands/<slug>?campaignId=<id>    -> full terms (תקנון ותנאים), details, validity, channel
    Percentages are those printed by Mami itself. Accrual (Mami Money) is stored as a CASHBACK offer that
    requires paying with the Mami Card (Mami Plus members; see /regulations/mamiplus-mamimoney).
    """

    connector_id = "mami_public"
    club_id = "mami"
    tier = 2
    requires_auth = False

    # ---------------------------------------------------------------- fetch
    def fetch(self, *, max_pages: int = 80, timeout: float = 20.0, today: date | None = None) -> ConnectorPayload:
        today = today or date.today()
        try:
            with self.make_http_client(timeout=timeout) as client:
                sm = client.get(MAMI_SITEMAP)
                sm.raise_for_status()
                brand_urls = self.brand_urls_from_sitemap(sm.text)[:MAMI_MAX_BRANDS]
                if not brand_urls:
                    return ConnectorPayload(status=SyncStatus.ERROR, error_message="mami sitemap had no brand pages")

                def get(url: str) -> str | None:
                    for attempt in range(3):
                        try:
                            resp = client.get(url)
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("mami GET %s error: %s", url, exc)
                            time.sleep(1 + attempt)
                            continue
                        if resp.status_code == 200:
                            return resp.text
                        if resp.status_code in (429, 500, 502, 503, 504):
                            time.sleep(2 * (attempt + 1))
                            continue
                        return None
                    return None

                def one_brand(url: str) -> tuple[list[RawOffer], bool]:
                    html = get(url)
                    if html is None:
                        return [], False
                    brand = self.parse_brand_page(html, url, today=today)
                    offers: list[RawOffer] = list(brand.accrual_offers)
                    for camp in brand.campaigns:
                        chtml = get(camp["url"])
                        offers.extend(self.build_campaign_offers(brand, camp, chtml, today=today))
                    return offers, True

                with ThreadPoolExecutor(max_workers=max(1, MAMI_WORKERS)) as pool:
                    results = list(pool.map(one_brand, brand_urls))

            ok = sum(1 for _, good in results if good)
            if ok < max(1, int(len(brand_urls) * 0.7)):
                return ConnectorPayload(
                    status=SyncStatus.ERROR,
                    error_message=f"mami: only {ok}/{len(brand_urls)} brand pages fetched",
                )
            offers: list[RawOffer] = []
            seen: set[str] = set()
            for brand_offers, _ in results:
                for o in brand_offers:
                    if o.external_id not in seen:
                        seen.add(o.external_id)
                        offers.append(o)
            logger.info("mami: %d brands, %d offers", ok, len(offers))
            return ConnectorPayload(offers=offers)
        except Exception as exc:
            logger.error("mami_public connector failed: %s", exc)
            return ConnectorPayload(status=SyncStatus.ERROR, error_message=str(exc))

    @staticmethod
    def brand_urls_from_sitemap(xml: str) -> list[str]:
        """Unique brand pages (campaign/product deep links and case-variants collapsed)."""
        out: list[str] = []
        seen: set[str] = set()
        for u in re.findall(r"<loc>(.*?)</loc>", xml):
            if "/brands/" not in u:
                continue
            base = u.split("?")[0].rstrip("/")
            slug = base.rsplit("/", 1)[-1]
            if not slug or slug.lower() in seen:
                continue
            seen.add(slug.lower())
            out.append(base)
        return out

    # ---------------------------------------------------------------- brand page
    class Brand:
        def __init__(self) -> None:
            self.slug = ""
            self.url = ""
            self.name = ""  # cleaned brand name used for merchant resolution
            self.display_name = ""  # H1 as printed by Mami
            self.description = ""
            self.search_words: list[str] = []
            self.campaigns: list[dict] = []
            self.accrual_offers: list[RawOffer] = []

    @classmethod
    def parse_brand_page(cls, html_text: str, page_url: str, *, today: date | None = None) -> "MamiPublicConnector.Brand":
        today = today or date.today()
        tree = LexborHTMLParser(html_text)
        b = cls.Brand()
        b.url = page_url.split("?")[0]
        b.slug = urlparse(page_url).path.rstrip("/").split("/")[-1]
        h1 = tree.css_first("main h1") or tree.css_first("h1")
        # Mami serves a generic landing page (other brands' campaigns, no <h1> in <main>) for unknown/retired slugs.
        has_brand_h1 = tree.css_first("main h1") is not None
        b.display_name = _clean(h1.text()) if h1 else b.slug.replace("-", " ").title()
        b.name = clean_brand_name(b.display_name)
        title_tag = tree.css_first("title")
        page_title = _clean(title_tag.text()) if title_tag else ""
        title_name = ""
        if "," in page_title:
            title_name = page_title.split(",")[0].strip()
        elif page_title:
            title_name = _TITLE_SUFFIX_RE.sub("", page_title).strip()
        meta = tree.css_first('meta[name="description"]')
        meta_desc = _clean(meta.attributes.get("content") or "") if meta else ""
        main = tree.css_first("main")
        desc_p = main.css_first("h1 + p") if main else None
        b.description = _clean(desc_p.text()) if desc_p else meta_desc
        b.search_words = [w for w in dict.fromkeys([b.name, b.display_name, title_name, b.slug.replace("-", " ")]) if w]

        if main is not None and has_brand_h1:
            seen_c: set[str] = set()
            for art in main.css("article"):
                a = art.css_first("a[href]")
                if a is None:
                    continue
                href = a.attributes.get("href") or ""
                cid = campaign_id_of(href)
                if not cid or cid in seen_c:
                    continue
                # only this brand's own campaigns (pages also embed "related"/sale carousels of other brands)
                href_slug = urlparse(href).path.rstrip("/").split("/")[-1]
                if href_slug.lower() != b.slug.lower():
                    continue
                seen_c.add(cid)
                h3 = art.css_first("h3")
                if h3 is None:
                    continue
                ptxts = [_clean(p.text()) for p in art.css("p")]
                full = urlparse(page_url)
                curl = href if href.startswith("http") else f"{full.scheme}://{full.netloc}{href}"
                art_text = _clean(art.text(separator=" "))
                b.campaigns.append(
                    {
                        "id": cid,
                        "url": curl,
                        "title": _clean(h3.text()),
                        "ptexts": ptxts,
                        "plus_only": "בלעדי למאמי plus" in art_text,
                        "accrual_tag": next((t for t in ptxts if "צבירה" in t), None),
                        "end": _first_date(_END_RE, art_text, today),
                        "start": _first_date(_START_RE, art_text, today),
                        "channel_label": next((t for t in ptxts if t.startswith("למימוש") or "בסניפ" in t), None),
                    }
                )

            # Brand-level accrual block (after the breadcrumb): "<p>6% צבירת Mami Money</p><p>…בתוקף עד 31.12.26</p>"
            for p in main.css("p"):
                txt = _clean(p.text())
                m = re.match(r"^(\d+(?:\.\d+)?)%\s*צבירת\s+Mami\s+Money", txt, re.IGNORECASE)
                if not m:
                    continue
                nxt = p.next
                while nxt is not None and getattr(nxt, "tag", None) != "p":
                    nxt = nxt.next
                note = _clean(nxt.text(separator=" ")) if nxt is not None else ""
                until = _first_date(_VALID_UNTIL_RE, note, today)
                if until and until < today:
                    continue
                pct = float(m.group(1))
                b.accrual_offers.append(cls._accrual_offer(b, pct, note, until))
                break
        return b

    @staticmethod
    def _accrual_offer(b: "MamiPublicConnector.Brand", pct: float, note: str, until: date | None, *, campaign: dict | None = None) -> RawOffer:
        pct_s = f"{pct:g}"
        src = campaign["url"] if campaign else b.url
        ext = f"accrual::{b.slug.lower()}::{pct_s}" + (f"::{campaign['id']}" if campaign else "")
        terms = (
            f"צבירת Mami Money בשיעור {pct_s}% בתשלום בכרטיס Mami Card (חברות מאמי plus המחזיקות Mami Card בתוקף, "
            f"לפי תקנון {MAMI_MONEY_REGULATIONS}). {note}"
        ).strip()
        if campaign and campaign.get("title"):
            terms += f" | קמפיין: {campaign['title']}"
        return RawOffer(
            club_id="mami",
            external_id=ext,
            title=f"{pct_s}% צבירת Mami Money ב-{b.name} בתשלום בכרטיס Mami Card",
            description=(b.description or "")[:300],
            raw_merchant_name=b.name,
            benefit_type=BenefitType.CASHBACK,
            discount_percent=pct,
            double_discount_allowed=True,
            channel=Channel.ONLINE if ("באתר" in note and "בסניפ" not in note) else None,
            search_words=b.search_words,
            terms_raw=terms[:900],
            source_url=src,
            expires_at=until.isoformat() if until else None,
        )

    # ---------------------------------------------------------------- campaign page
    @classmethod
    def build_campaign_offers(
        cls,
        b: "MamiPublicConnector.Brand",
        camp: dict,
        campaign_html: str | None,
        *,
        today: date | None = None,
    ) -> list[RawOffer]:
        today = today or date.today()
        end = camp.get("end")
        start = camp.get("start")
        details = terms = status_note = ""
        if campaign_html:
            ct = LexborHTMLParser(campaign_html)
            main = ct.css_first("main")
            if main is not None:
                for sec in main.css("section"):
                    h2 = sec.css_first("h2")
                    if h2 is not None and "פרטי" in h2.text():
                        details = _clean(" ".join(p.text(separator=" ") for p in sec.css("p")))
                    h3 = sec.css_first("h3")
                    if h3 is not None and "תקנון" in h3.text():
                        p = h3.next
                        while p is not None and getattr(p, "tag", None) != "p":
                            p = p.next
                        terms = _clean(p.text(separator=" ")) if p is not None else ""
                for p in main.css("p"):
                    t = _clean(p.text())
                    if t.startswith("מנגנון התגמול"):
                        status_note = t
                full_txt = _clean(main.text(separator=" "))
                end = _first_date(_VALID_UNTIL_RE, terms, today) or _first_date(_VALID_UNTIL_RE, full_txt, today) or end
                end = end or _first_date(_END_RE, full_txt, today)
        if end and end < today:
            return []  # expired
        if start and start > today and not camp.get("accrual_tag"):
            return []  # not started yet ("בקרוב")

        title = camp["title"]
        text_all = " | ".join(x for x in (details, terms) if x)
        lower_all = f"{title} {text_all} {camp.get('channel_label') or ''}"
        channel: Channel | None = None
        online = bool(re.search(r"באתר|אונליין|באפליקציה", lower_all))
        instore = bool(re.search(r"בסניפ|בחנויות|בחנות|בסניף", lower_all))
        if "באתר בלבד" in lower_all or (online and not instore):
            channel = Channel.ONLINE
        elif instore and not online:
            channel = Channel.IN_STORE
        elif instore and online:
            channel = Channel.BOTH

        pct_m = _PCT_RE.search(title)
        parsed = parse_hebrew_terms(title)
        benefit_type: BenefitType | None = None
        pct: float | None = None
        if "צבירה" in title and pct_m:
            benefit_type, pct = BenefitType.CASHBACK, float(pct_m.group(1))
        elif pct_m and "הנחה" in title:
            benefit_type, pct = BenefitType.PERCENT_DISCOUNT, float(pct_m.group(1))
        elif pct_m:
            pct = float(pct_m.group(1))
        else:
            benefit_type = parsed.benefit_type

        terms_parts = [x for x in (text_all, status_note) if x]
        if camp.get("plus_only"):
            terms_parts.insert(0, "בלעדי לחברות מאמי plus.")
        if camp.get("accrual_tag"):
            terms_parts.append(f"צבירה: {camp['accrual_tag']}")
        double_ok: bool | None = None
        if "ללא כפל" in text_all:
            double_ok = False

        offers = [
            RawOffer(
                club_id="mami",
                external_id=f"campaign::{camp['id']}",
                title=title if title.startswith(b.name) or b.name in title else f"{title} - {b.name}",
                description=(details or b.description)[:400],
                raw_merchant_name=b.name,
                benefit_type=benefit_type,
                discount_percent=pct,
                double_discount_allowed=double_ok,
                channel=channel,
                search_words=b.search_words,
                terms_raw=" | ".join(terms_parts)[:1200],
                source_url=camp["url"],
                expires_at=end.isoformat() if end else None,
            )
        ]
        tag = camp.get("accrual_tag") or ""
        am = re.match(r"^(\d+(?:\.\d+)?)%\s*צבירה", tag)
        already = any(o.external_id.startswith(f"accrual::{b.slug.lower()}::{float(am.group(1)):g}") for o in b.accrual_offers) if am else True
        if am and not already:
            offers.append(cls._accrual_offer(b, float(am.group(1)), f"({tag})", end, campaign=camp))
        return offers

    # ---------------------------------------------------------------- legacy single-page parser
    @staticmethod
    def parse_brand_html(html_text: str, page_url: str, *, today: date | None = None, include_generic: bool = True) -> list[RawOffer]:
        """Parse one brand page (no campaign-page terms). Falls back to a generic brand listing when no campaigns exist."""
        brand = MamiPublicConnector.parse_brand_page(html_text, page_url, today=today)
        tree = LexborHTMLParser(html_text)
        title_tag = tree.css_first("title")
        page_title = _clean(title_tag.text()) if title_tag else ""
        if "," in page_title:
            brand.name = page_title.split(",")[0].strip()
        results: list[RawOffer] = list(brand.accrual_offers)
        for camp in brand.campaigns:
            results.extend(MamiPublicConnector.build_campaign_offers(brand, camp, None, today=today))
        if not results and include_generic:
            desc = brand.description
            results.append(
                RawOffer(
                    club_id="mami",
                    external_id=f"brand::{brand.slug}",
                    title=f"הטבות וקופונים ב-{brand.name} ({brand.display_name}) דרך מועדון מאמי",
                    description=desc[:500],
                    raw_merchant_name=brand.name,
                    benefit_type=BenefitType.VOUCHER,
                    search_words=brand.search_words,
                    terms_raw=f"קוד קופון / הטבת מועדון מאמי ב-{brand.name}. {desc}"[:600],
                    source_url=brand.url,
                )
            )
        return results
