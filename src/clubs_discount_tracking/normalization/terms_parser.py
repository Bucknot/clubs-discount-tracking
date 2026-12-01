from __future__ import annotations

import re
from dataclasses import dataclass
from clubs_discount_tracking.models import BenefitType, Channel


def _parse_num(raw: str) -> float:
    return float(raw.replace(",", "").strip())


# Number token: supports both comma-grouped ("2,000", "1,250.5") and uncomma'd 4+ digit ("1759", "2000")
_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"

# Currency token (optional before or after digits, e.g. "100 ש"ח", "₪159", "159 ₪")
_AMT = rf"(?:₪\s*)?({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח|שקל(?:ים)?)?"
_AMT_REQ_CUR = rf"(?:₪\s*({_NUM})|({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח|שקל(?:ים)?))"

# "שובר בשווי 100 ש"ח ב-79 ש"ח" / "100 ₪ ב-75 ₪" / "במקום ₪240.2 רק ₪159"
_VOUCHER_PAIR_RE = re.compile(
    r"(?:שובר|גיפט\s*קארד|תו|כרטיס)?\s*(?:בשווי|בערך|במקום|ע\"ס|על\s*סך)\s*"
    rf"(?:₪\s*)?({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח|שקל(?:ים)?)?\s*"
    r"(?:ב-?|תמורת|רק\s*ב-?|בעלות\s*(?:של\s*)?|לשלם\s*רק\s*)\s*"
    rf"(?:₪\s*)?({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח|שקל(?:ים)?)?",
    re.I,
)

# Reverse order: "רק 79 ₪ במקום 100 ₪" / "ב₪159 במקום ₪240.2" / "החל מ-₪159 במקום ₪189"
_REVERSE_PAIR_RE = re.compile(
    r"(?:החל\s*מ-?|רק(?:\s*ב-?)?|ב-?|בעלות\s*)\s*"
    rf"(?:₪\s*({_NUM})|({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח))\s*"
    r"(?:בלבד\s*)?(?:במקום|בשווי)\s*"
    rf"(?:₪\s*)?({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח)?",
    re.I,
)

# Percentage discount: requires an explicit discount/cashback keyword so legal boilerplate
# like "דמי ביטול 5%" or "סטייה של עד 2%" is never misclassified as a discount!
_PCT_RE = re.compile(
    r"(?:(?:עד\s*)?(\d{1,2}(?:\.\d+)?)\s*%\s*(?:הנחה|off|קאשבק|cashback|החזר\s*כספי)|"
    r"(?:הנחה|החזר\s*כספי|קאשבק)\s*(?:של\s*|בגובה\s*)?(?:עד\s*)?(\d{1,2}(?:\.\d+)?)\s*%)",
    re.I,
)
# Loose bare percentage fallback ONLY used on short titles (never on terms_raw legal copy)
_BARE_PCT_RE = re.compile(r"(?:עד\s*)?(\d{1,2}(?:\.\d+)?)\s*%", re.I)

# Boilerplate free-shipping / free-pickup phrases stripped before checking _FREE_RE
_FREE_SHIPPING_RE = re.compile(
    r"(?:משלוח|הובלה|איסוף|הרכבה|התקנה|חניה)[^.,|]{0,30}(?:חינם|ללא\s*עלות)",
    re.I,
)

# Fixed NIS off: "30 ש"ח הנחה" / "הנחה של 50 ₪"
_FIXED_OFF_RE = re.compile(
    rf"(?:({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח)\s*(?:הנחה|מתנה|הטבה)|"
    rf"(?:הנחה|זיכוי|הטבה)\s*(?:של\s*|בסך\s*)?({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח))",
    re.I,
)

# Single fixed price: "כרטיס ב-29 ₪" / "החל מ-49 ש"ח" / "ב-₪1759"
_FIXED_PRICE_RE = re.compile(
    rf"(?:החל\s*מ-?|ב-?|רק\s*ב-?|בעלות\s*(?:של\s*)?)\s*(?:₪\s*({_NUM})|({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח))",
    re.I,
)

# Min spend: "בקנייה מעל 150 ש"ח" / "מינימום הזמנה 100 ₪" / "ברכישה מ-200 ש"ח"
_MIN_SPEND_RE = re.compile(
    r"(?:בקניי?ה\s*(?:מעל|מ-?|בסך|ב-?)|מינימום\s*(?:הזמנה|קניי?ה|עסקה)?\s*(?:של\s*)?|ברכישה\s*(?:מעל|מ-?))\s*"
    rf"({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח)?",
    re.I,
)

# Cap / max discount or transaction cap: "עד 1,000 ש"ח לעסקה" / "עד תקרה של 500 ₪"
_CAP_RE = re.compile(
    r"(?:עד\s*(?:סכום\s*של\s*|תקרה\s*של\s*|ל-?)?|מוגבל\s*ל-?)\s*"
    rf"({_NUM})\s*(?:₪|ש\"ח|ש״ח|שח)\s*(?:לעסקה|בחודש|לחודש|למימוש|הנחה)?",
    re.I,
)

# Monthly credit card spend requirement: "מותנה בהוצאה חודשית של 1,500 ש"ח" / "חיוב חודשי מעל 2,000 ₪"
_MONTHLY_CARD_SPEND_RE = re.compile(
    r"(?:הוצאה\s*חודשית|חיוב\s*חודשי|שימוש\s*חודשי|מחזור\s*חודשי)[^\d]{0,25}"
    r"(\d{1,3}(?:,\d{3})*)\s*(?:₪|ש\"ח|ש״ח|שח)?",
    re.I,
)

# BOGO / 1+1
_BOGO_RE = re.compile(r"(?:1\s*\+\s*1|אחד\s*פלוס\s*אחד|כרטיס\s*שני\s*(?:חינם|מתנה)|2\s*במחיר\s*1)", re.I)

# Cashback / standing billing discount / free perk
_CASHBACK_RE = re.compile(r"(?:קאשבק|cashback|החזר\s*כספי|צבירת\s*נקודות)", re.I)
_STANDING_RE = re.compile(r"(?:במעמד\s*החיוב|הנחה\s*אוטומטית|הנחה\s*קבועה\s*בחיוב)", re.I)
_FREE_RE = re.compile(r"(?:חינם|ללא\s*עלות|מתנה\s*ללא\s*תמורה|(?<!\d)0\s*(?:₪|ש\"ח))", re.I)

# Double discount
_NO_DOUBLE_RE = re.compile(r"(?:ללא\s*כפל\s*מבצעים|אין\s*כפל\s*מבצעים|ללא\s*כפל\s*הנחות)", re.I)
_YES_DOUBLE_RE = re.compile(r"(?:כולל\s*כפל\s*מבצעים|יש\s*כפל\s*מבצעים|ניתן\s*לכפל\s*מבצעים)", re.I)

# Channel
_ONLINE_ONLY_RE = re.compile(r"(?:באתר\s*בלבד|אונליין\s*בלבד|באפליקציה\s*בלבד|למימוש\s*באתר\s*בלבד|online\s*only)", re.I)
_INSTORE_ONLY_RE = re.compile(r"(?:בסניפים\s*בלבד|למימוש\s*בסניפים\s*בלבד|לא\s*תקף\s*באתר|בחנויות\s*בלבד)", re.I)

# Expiry date DD.MM.YYYY or DD/MM/YYYY
_DATE_RE = re.compile(
    r"(?:בתוקף\s*עד|תוקף\s*עד|עד\s*(?:תאריך\s*)?|למימוש\s*עד)\s*(\d{1,2})[./](\d{1,2})[./](20\d{2}|\d{2})"
)


@dataclass
class ParsedTerms:
    benefit_type: BenefitType = BenefitType.VOUCHER
    original_price_nis: float | None = None
    club_price_nis: float | None = None
    discount_percent: float | None = None
    discount_amount_nis: float | None = None
    min_spend_nis: float | None = None
    max_discount_nis: float | None = None
    requires_monthly_card_spend_nis: float | None = None
    double_discount_allowed: bool | None = None
    channel: Channel = Channel.BOTH
    expires_at: str | None = None


def parse_hebrew_terms(title: str, description: str = "", terms_raw: str = "") -> ParsedTerms:
    """
    Deterministically extract structured economic fields and redemption constraints
    from Israeli Hebrew/English benefit text.
    """
    full_text = " | ".join(p for p in (title, description, terms_raw) if p)
    res = ParsedTerms()

    # 1. Voucher / price comparison pair (highest precision)
    # Normalize glued "ב₪159במקום₪240" spacing before matching
    full_text = re.sub(r"(במקום|בשווי|החל\s*מ-?)", r" \1 ", full_text)
    full_text = re.sub(r"([א-ת])(ב-?₪)", r"\1 \2", full_text)
    full_text = re.sub(r"\s+", " ", full_text)

    m_pair = _VOUCHER_PAIR_RE.search(full_text)
    if m_pair:
        orig, club = _parse_num(m_pair.group(1)), _parse_num(m_pair.group(2))
        if orig > club > 0:
            res.original_price_nis = orig
            res.club_price_nis = club
            res.discount_amount_nis = round(orig - club, 2)
            res.discount_percent = round(((orig - club) / orig) * 100.0, 2)
            res.benefit_type = BenefitType.VOUCHER
    else:
        m_rev = _REVERSE_PAIR_RE.search(full_text)
        if m_rev:
            club_raw = m_rev.group(1) or m_rev.group(2)
            club, orig = _parse_num(club_raw), _parse_num(m_rev.group(3))
            if orig > club > 0:
                res.original_price_nis = orig
                res.club_price_nis = club
                res.discount_amount_nis = round(orig - club, 2)
                res.discount_percent = round(((orig - club) / orig) * 100.0, 2)
                res.benefit_type = BenefitType.VOUCHER

    # 2. 1+1 / BOGO
    if _BOGO_RE.search(full_text):
        res.benefit_type = BenefitType.BOGO_1_PLUS_1
        if res.discount_percent is None:
            res.discount_percent = 50.0

    # 3. Explicit percentage discount (never match bare % inside legal/return terms)
    offer_copy = " | ".join(p for p in (title, description) if p)
    if res.discount_percent is None:
        m_pct = _PCT_RE.search(full_text)
        raw_pct = (m_pct.group(1) or m_pct.group(2)) if m_pct else None
        if raw_pct is None and title:
            m_bare = _BARE_PCT_RE.search(title)
            if m_bare:
                raw_pct = m_bare.group(1)
        if raw_pct is not None:
            pct = float(raw_pct)
            if 0 < pct <= 95:
                res.discount_percent = pct
                if _STANDING_RE.search(full_text):
                    res.benefit_type = BenefitType.STANDING_BILLING_DISCOUNT
                elif _CASHBACK_RE.search(offer_copy):
                    res.benefit_type = BenefitType.CASHBACK
                else:
                    res.benefit_type = BenefitType.PERCENT_DISCOUNT

    # 4. Fixed amount off (e.g. "30 ש"ח הנחה")
    if res.discount_amount_nis is None:
        m_off = _FIXED_OFF_RE.search(full_text)
        if m_off:
            raw_amt = m_off.group(1) or m_off.group(2)
            amt = _parse_num(raw_amt)
            if amt > 0:
                res.discount_amount_nis = amt
                if res.benefit_type == BenefitType.VOUCHER and res.discount_percent is None:
                    res.benefit_type = BenefitType.FIXED_AMOUNT_OFF

    # 5. Single fixed price fallback (e.g. "כרטיס ב-29 ₪")
    if res.club_price_nis is None and res.discount_percent is None and res.discount_amount_nis is None:
        m_fp = _FIXED_PRICE_RE.search(title or full_text)
        if m_fp:
            price = _parse_num(m_fp.group(1) or m_fp.group(2))
            if price > 0:
                res.club_price_nis = price
                res.benefit_type = BenefitType.FIXED_PRICE

    # 6. Free perk (strip free-shipping / free-pickup phrases first!)
    if (
        res.discount_percent is None
        and res.club_price_nis is None
        and res.discount_amount_nis is None
    ):
        cleaned_free_text = _FREE_SHIPPING_RE.sub(" ", offer_copy)
        if _FREE_RE.search(cleaned_free_text):
            res.benefit_type = BenefitType.FREE_PERK
            res.club_price_nis = 0.0

    # 7. Constraints: min spend, cap, monthly card spend
    m_min = _MIN_SPEND_RE.search(full_text)
    if m_min:
        res.min_spend_nis = _parse_num(m_min.group(1))

    m_cap = _CAP_RE.search(full_text)
    if m_cap:
        val = _parse_num(m_cap.group(1))
        # Avoid confusing cap with the min spend if they matched the exact same number
        if val != res.min_spend_nis:
            res.max_discount_nis = val

    m_mon = _MONTHLY_CARD_SPEND_RE.search(full_text)
    if m_mon:
        res.requires_monthly_card_spend_nis = _parse_num(m_mon.group(1))

    # 8. Double discount (kefel mivtzaim)
    if _NO_DOUBLE_RE.search(full_text):
        res.double_discount_allowed = False
    elif _YES_DOUBLE_RE.search(full_text):
        res.double_discount_allowed = True

    # 9. Channel (online vs in-store)
    if _ONLINE_ONLY_RE.search(full_text):
        res.channel = Channel.ONLINE
    elif _INSTORE_ONLY_RE.search(full_text):
        res.channel = Channel.IN_STORE

    # 10. Expiry date -> ISO YYYY-MM-DD
    m_date = _DATE_RE.search(full_text)
    if m_date:
        day, month, year = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
        if year < 100:
            year += 2000
        if 1 <= month <= 12 and 1 <= day <= 31:
            res.expires_at = f"{year:04d}-{month:02d}-{day:02d}"

    return res
