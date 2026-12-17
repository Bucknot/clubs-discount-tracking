(() => {
  "use strict";

  const LANG_KEY = "nanoclaw_lang";
  const THEME_KEY = "nanoclaw_theme";

  // --- Shared Preference Helpers ---
  function getCookie(name) {
    const prefix = `${name}=`;
    const parts = document.cookie ? document.cookie.split(";") : [];
    for (let i = 0; i < parts.length; i++) {
      const c = parts[i].trim();
      if (c.startsWith(prefix)) {
        try {
          return decodeURIComponent(c.slice(prefix.length));
        } catch {
          return c.slice(prefix.length);
        }
      }
    }
    return null;
  }

  function setCookie(name, val) {
    document.cookie =
      name +
      "=" +
      encodeURIComponent(val) +
      "; path=/; max-age=31536000; SameSite=Lax" +
      (location.protocol === "https:" ? "; Secure" : "");
  }

  function getLS(name) {
    try {
      return localStorage.getItem(name);
    } catch {
      return null;
    }
  }

  function setLS(name, val) {
    try {
      localStorage.setItem(name, val);
    } catch {}
  }

  function setSharedPref(name, val) {
    setCookie(name, val);
    setLS(name, val);
  }

  function resolveSharedPrefs({ checkUrl = false } = {}) {
    let validLang = null;
    let validTheme = null;

    if (checkUrl) {
      const params = new URLSearchParams(location.search);
      const qLang = params.get("lang");
      const qTheme = params.get("theme");
      if (qLang === "he" || qLang === "en") validLang = qLang;
      if (qTheme === "light" || qTheme === "dark") validTheme = qTheme;

      if (validLang) setSharedPref(LANG_KEY, validLang);
      if (validTheme) setSharedPref(THEME_KEY, validTheme);

      if (params.has("lang") || params.has("theme")) {
        params.delete("lang");
        params.delete("theme");
        const qs = params.toString();
        const cleanUrl = location.pathname + (qs ? `?${qs}` : "") + location.hash;
        try {
          history.replaceState(null, "", cleanUrl);
        } catch {}
      }
    }

    const cLang = getCookie(LANG_KEY);
    const lsLang = getLS(LANG_KEY);
    const lang =
      validLang ||
      (cLang === "he" || cLang === "en" ? cLang : null) ||
      (lsLang === "he" || lsLang === "en" ? lsLang : null) ||
      "he";

    const cTheme = getCookie(THEME_KEY);
    const lsTheme = getLS(THEME_KEY);
    const theme =
      validTheme ||
      (cTheme === "light" || cTheme === "dark" ? cTheme : null) ||
      (lsTheme === "light" || lsTheme === "dark" ? lsTheme : null) ||
      "dark";

    return { lang, theme };
  }

  // --- Translations ---
  const I18N = {
    he: {
      doc_title: "מועדוני הנחות — השוואת הטבות",
      brand_title: "מועדוני הנחות",
      brand_subtitle: "השוואת הנחות במועדוני צרכנות, כרטיסי אשראי ותווי קנייה בישראל",
      apps_label: "אפליקציות",
      apps_aria: "חזרה לתפריט האפליקציות",
      lang_toggle_label: "English",
      lang_toggle_aria: "Switch to English",
      theme_to_light: "☀️ בהיר",
      theme_to_dark: "🌙 כהה",
      theme_toggle_aria: "החלפת ערכת נושא",
      nav_aria: "ניווט ראשי",
      tab_compare: "השוואת עסק",
      tab_compare_sub: "מצאו את ההנחה הטובה",
      tab_search: "חיפוש הטבות",
      tab_search_sub: "חיפוש חופשי וקטגוריות",
      tab_city: "לפי עיר",
      tab_city_sub: "סניפים והטבות בסביבה",
      tab_wallet: "הארנק שלי",
      tab_wallet_sub: "ניהול המועדונים שלי",
      tab_sources: "מקורות וסנכרון",
      tab_sources_sub: "סטטוס ועדכון נתונים",
      loading_short: "טוען…",
      stat_wallet_init: "ארנק: —",
      compare_merchant_label: 'בית עסק או מותג <span class="muted">(עברית / English)</span>',
      compare_merchant_ph: "למשל: פוקס, Fox, זארה, שופרסל, ארומה…",
      amount_label: "סכום (₪)",
      compare_btn: "השווה",
      quick_amounts_aria: "סכומים מהירים",
      amount_chip_label: "סכום:",
      channel_aria: "ערוץ רכישה",
      channel_any: "הכול",
      channel_in_store: "בסניף",
      channel_online: "אונליין",
      channel_both: "בסניף ובאונליין",
      compare_include_other: "כלול גם מועדונים שאינם בארנק שלי",
      popular_label: "פופולרי:",
      compare_empty_title: "מצאו את ההנחה הטובה ביותר לפני התשלום",
      compare_empty_desc: "הזינו שם של חנות, מסעדה או מותג בישראל כדי להשוות שוברים ישירים, הנחות כרטיסי אשראי ותווי קנייה רב-מותגיים בכל המועדונים שלכם.",
      search_query_label: "חיפוש הטבות, מוצרים או קטגוריות",
      search_query_ph: "למשל: קפה, קולנוע, ספא, סושי, מלון, coffee…",
      search_city_label: "עיר (אופציונלי)",
      search_city_ph: "למשל: תל אביב",
      optional_ph: "אופציונלי",
      search_btn: "חיפוש",
      search_include_giftcards: "כלול תווי קנייה רב-מותגיים",
      search_all_clubs: "חפש בכל המועדונים (לא רק בארנק שלי)",
      search_empty_title: "חיפוש סמנטי ומילות מפתח משולב",
      search_empty_desc: "חפשו בעברית או באנגלית בין מעל 53,000 הטבות פעילות, שוברים ורשתות תווי קנייה.",
      city_input_label: "עיר",
      city_input_ph: "למשל: תל אביב, חיפה, ירושלים…",
      city_cat_label: "קטגוריה (אופציונלי)",
      city_cat_ph: "למשל: מסעדות, פנאי",
      city_btn: "הצג הטבות",
      cities_label: "ערים:",
      city_all_clubs: "כלול את כל המועדונים",
      city_empty_title: "הטבות מקומיות וסניפי מסעדות",
      city_empty_desc: "בחרו עיר כדי לראות הטבות ושוברים התקפים בסניפים קרובים אליכם.",
      wallet_filter_label: "סינון מועדונים",
      wallet_filter_ph: "סינון לפי שם מועדון בעברית או באנגלית…",
      wallet_city_label: "עיר מועדפת",
      wallet_city_ph: "למשל: תל אביב",
      wallet_cat_all: "הכול",
      wallet_cat_selected: "בארנק שלי",
      wallet_cat_active: "עם הטבות",
      wallet_cat_credit_card: "כרטיסי אשראי",
      wallet_cat_consumer_club: "מועדונים",
      wallet_cat_union: "ארגונים",
      wallet_unsaved: "יש לך שינויים שלא נשמרו בארנק",
      wallet_discard: "ביטול",
      wallet_save: "שמור ארנק",
      wallet_empty_filter: "לא נמצאו מועדונים התואמים לסינון.",
      sources_title: "תקינות סנכרון ומקורות נתונים",
      sources_subtitle: "מחברים ליליים וחוקים מנוהלים המפעילים את fid-mcp",
      sources_refresh: "רענן",
      sources_sync_all: "סנכרן את כל המקורות",
      sources_sync_one: "סנכרן",
      sources_syncing: "מסנכרן…",
      modal_default_title: "פרטי ההטבה",
      modal_close: "סגור",
      modal_error: "שגיאה",
      modal_desc: "תיאור",
      modal_terms: "תנאים והגבלות",
      modal_limitations: "הגבלות בית העסק",
      modal_meta: "פרטים נוספים",
      modal_no_details: "אין פרטים נוספים זמינים.",
      modal_open_club: "פתיחה באתר המועדון ↗",
      meta_merchant: "בית עסק",
      meta_domain: "אתר",
      meta_updated: "עודכן לאחרונה",
      loading_default: "בודק מועדונים והנחות…",
      error_heading: "משהו השתבש",
      badge_multi_brand: "תו רב-מותגי",
      badge_two_hop: "תו קנייה רב-מותגי",
      badge_double_yes: "כפל מבצעים ✓",
      badge_double_no: "ללא כפל מבצעים",
      badge_stale: "נתונים לא עדכניים",
      badge_stale_snapshot: "צילום מצב לא עדכני",
      badge_outside_wallet: "לא בארנק",
      btn_details: "פרטים ותנאים",
      btn_full_terms: "תנאים מלאים וסניפים",
      btn_open_offer: "לפתיחת ההטבה ↗",
      spotlight_winner: "★ ההטבה המשתלמת ביותר בארנק שלך",
      metric_effective_off: "הנחה אפקטיבית",
      metric_you_save: "חיסכון משוער",
      metric_club_price: "מחיר מועדון",
      matched_label: "התאמות:",
      section_wallet_deals: "הטבות מהארנק שלי",
      section_other_clubs: "מועדונים אחרים (לא בארנק שלך)",
      section_search_results: "תוצאות חיפוש",
      compare_no_deals_desc: 'נסו לסמן "כלול גם מועדונים שאינם בארנק שלי", לשנות את ערוץ הרכישה ל"הכול", או להשתמש בלשונית החיפוש לחיפוש רחב יותר.',
      search_no_deals_desc: 'נסו מילת חיפוש קצרה יותר, איות בעברית/אנגלית, או סמנו "חפש בכל המועדונים".',
      city_no_deals_desc: 'נסו לסמן "כלול את כל המועדונים" או לחפש עיר סמוכה.',
      kpi_active_offers: "הטבות פעילות",
      kpi_merchants: "בתי עסק",
      kpi_giftcard_links: "קישורי תווי קנייה",
      kpi_alerts: "התראות מקורות",
      alert_check_source: "בדוק מקור",
      th_club: "מועדון",
      th_category: "קטגוריה",
      th_auth: "אימות",
      th_offers: "הטבות",
      th_giftcard_links: "קישורי תו קנייה",
      th_last_sync: "סנכרון אחרון",
      toast_full_sync_done: "הסנכרון המלא הושלם",
      benefit_types: {
        percent_discount: "אחוזי הנחה",
        fixed_amount_off: "הנחה בשקלים",
        fixed_price: "מחיר מועדון",
        bogo_1_plus_1: "1+1",
        giftcard_load_discount: "תו קנייה רב-מותגי",
        cashback: "קאשבק",
        standing_billing_discount: "הנחת חיוב קבועה",
        voucher: "שובר",
        free_perk: "הטבה חינם",
      },
      categories: {
        credit_card: "כרטיס אשראי",
        consumer_club: "מועדון צרכנות",
        union: "ארגון / ועד",
        gift_card: "תו קנייה",
        club: "מועדון",
      },
      auth_modes: {
        public: "ציבורי",
        session: "התחברות",
        curated: "מנוהל",
        api_key: "מפתח API",
        cookie: "עוגייה",
      },
      sync_statuses: {
        success: "הצליח",
        error: "שגיאה",
        warning: "אזהרה",
        stale: "לא עדכני",
        skipped: "דולג",
        running: "רץ",
      },
    },
    en: {
      doc_title: "Clubs Discounts — Benefits Optimizer",
      brand_title: "Clubs Discounts",
      brand_subtitle: "Israeli clubs, credit cards & multi-brand gift card optimizer",
      apps_label: "Apps",
      apps_aria: "Back to Apps Selection Menu",
      lang_toggle_label: "עברית",
      lang_toggle_aria: "עבור לעברית",
      theme_to_light: "☀️ Light",
      theme_to_dark: "🌙 Dark",
      theme_toggle_aria: "Toggle color theme",
      nav_aria: "Main sections",
      tab_compare: "Compare",
      tab_compare_sub: "Best deal for a store",
      tab_search: "Search",
      tab_search_sub: "Keywords & categories",
      tab_city: "By City",
      tab_city_sub: "Local branches & deals",
      tab_wallet: "My Wallet",
      tab_wallet_sub: "Manage your clubs",
      tab_sources: "Sources",
      tab_sources_sub: "Sync health & status",
      loading_short: "Loading…",
      stat_wallet_init: "Wallet: —",
      compare_merchant_label: 'Merchant or Brand <span class="muted">(עברית / English)</span>',
      compare_merchant_ph: "e.g. Fox, פוקס, Zara, שופרסל, ארומה…",
      amount_label: "Amount (₪)",
      compare_btn: "Compare",
      quick_amounts_aria: "Quick amounts",
      amount_chip_label: "Amount:",
      channel_aria: "Channel",
      channel_any: "Any",
      channel_in_store: "In-Store",
      channel_online: "Online",
      channel_both: "In-Store & Online",
      compare_include_other: "Include clubs outside my wallet",
      popular_label: "Popular:",
      compare_empty_title: "Find the best club discount before you pay",
      compare_empty_desc: "Enter any Israeli store, restaurant, or brand above to compare direct vouchers, credit-card discounts, and two-hop multi-brand gift cards across your clubs.",
      search_query_label: "Search benefits, products, or categories",
      search_query_ph: "e.g. קפה, קולנוע, ספא, sushi, coffee, hotel…",
      search_city_label: "City (optional)",
      search_city_ph: "e.g. תל אביב",
      optional_ph: "Optional",
      search_btn: "Search",
      search_include_giftcards: "Include multi-brand gift cards",
      search_all_clubs: "Search all clubs (not just my wallet)",
      search_empty_title: "Hybrid semantic & keyword search",
      search_empty_desc: "Search in Hebrew or English across 53,000+ active offers, vouchers, and gift card networks.",
      city_input_label: "City",
      city_input_ph: "e.g. Tel Aviv, Haifa, Jerusalem…",
      city_cat_label: "Category (optional)",
      city_cat_ph: "e.g. מסעדות, פנאי",
      city_btn: "Browse",
      cities_label: "Cities:",
      city_all_clubs: "Include all clubs",
      city_empty_title: "Local deals & restaurant branches",
      city_empty_desc: "Pick a city to see offers and vouchers valid in branches near you.",
      wallet_filter_label: "Filter clubs",
      wallet_filter_ph: "Filter by Hebrew or English club name…",
      wallet_city_label: "Preferred City",
      wallet_city_ph: "e.g. Tel Aviv",
      wallet_cat_all: "All",
      wallet_cat_selected: "In Wallet",
      wallet_cat_active: "With Offers",
      wallet_cat_credit_card: "Credit Cards",
      wallet_cat_consumer_club: "Clubs",
      wallet_cat_union: "Unions",
      wallet_unsaved: "You have unsaved wallet changes",
      wallet_discard: "Discard",
      wallet_save: "Save Wallet",
      wallet_empty_filter: "No clubs match your filter.",
      sources_title: "Sync Health & Data Sources",
      sources_subtitle: "Nightly connectors and curated rules powering fid-mcp",
      sources_refresh: "Refresh",
      sources_sync_all: "Sync All Sources",
      sources_sync_one: "Sync",
      sources_syncing: "Syncing…",
      modal_default_title: "Offer Details",
      modal_close: "Close",
      modal_error: "Error",
      modal_desc: "Description",
      modal_terms: "Terms & Conditions",
      modal_limitations: "Merchant Limitations",
      modal_meta: "Metadata",
      modal_no_details: "No additional details available.",
      modal_open_club: "Open on Club Site ↗",
      meta_merchant: "Merchant",
      meta_domain: "Domain",
      meta_updated: "Last updated",
      loading_default: "Querying clubs & discounts…",
      error_heading: "Something went wrong",
      badge_multi_brand: "Multi-Brand Card",
      badge_two_hop: "Two-Hop Gift Card",
      badge_double_yes: "Double Discount ✓",
      badge_double_no: "No Double Discount",
      badge_stale: "Stale data",
      badge_stale_snapshot: "Stale snapshot",
      badge_outside_wallet: "Not in wallet",
      btn_details: "Details & Terms",
      btn_full_terms: "Full Terms & Branches",
      btn_open_offer: "Open Offer ↗",
      spotlight_winner: "★ Best Deal in Your Wallet",
      metric_effective_off: "Effective Off",
      metric_you_save: "You Save",
      metric_club_price: "Club Price",
      matched_label: "Matched:",
      section_wallet_deals: "Your Wallet Deals",
      section_other_clubs: "Other Clubs (Not in Your Wallet)",
      section_search_results: "Search Results",
      compare_no_deals_desc: 'Try enabling "Include clubs outside my wallet", switching channel to "Any", or using the Search tab for broader semantic matching.',
      search_no_deals_desc: 'Try a shorter keyword, Hebrew/English spelling, or check "Search all clubs".',
      city_no_deals_desc: 'Try checking "Include all clubs" or searching a nearby city.',
      kpi_active_offers: "Active Offers",
      kpi_merchants: "Merchants",
      kpi_giftcard_links: "Two-Hop Gift Card Links",
      kpi_alerts: "Source Alerts",
      alert_check_source: "Check source",
      th_club: "Club",
      th_category: "Category",
      th_auth: "Auth",
      th_offers: "Offers",
      th_giftcard_links: "Gift Card Links",
      th_last_sync: "Last Sync",
      toast_full_sync_done: "Full sync completed",
      benefit_types: {
        percent_discount: "Percent Off",
        fixed_amount_off: "Amount Off",
        fixed_price: "Club Price",
        bogo_1_plus_1: "1+1",
        giftcard_load_discount: "Two-Hop Gift Card",
        cashback: "Cashback",
        standing_billing_discount: "Standing Card Discount",
        voucher: "Voucher",
        free_perk: "Free Perk",
      },
      categories: {
        credit_card: "Credit Card",
        consumer_club: "Consumer Club",
        union: "Union",
        gift_card: "Gift Card",
        club: "Club",
      },
      auth_modes: {
        public: "public",
        session: "session",
        curated: "curated",
        api_key: "api_key",
        cookie: "cookie",
      },
      sync_statuses: {
        success: "success",
        error: "error",
        warning: "warning",
        stale: "stale",
        skipped: "skipped",
        running: "running",
      },
    },
  };

  const initialPrefs = window.__nanoclawInitialPrefs || resolveSharedPrefs({ checkUrl: true });

  const state = {
    lang: initialPrefs.lang,
    theme: initialPrefs.theme,
    activeTab: "compare",
    channel: "any",
    wallet: { club_ids: [], preferred_city: "" },
    walletLoaded: false,
    draftWalletClubs: new Set(),
    draftPreferredCity: "",
    walletFilter: "",
    walletCategory: "all",
    clubs: [],
    sourcesHealth: null,
    lastCompareData: null,
    lastSearchResult: null,
    lastCityResult: null,
    lastModalData: null,
  };

  // --- Utilities ---
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function t(key) {
    const dict = I18N[state.lang] || I18N.he;
    return dict[key] !== undefined ? dict[key] : I18N.he[key] || key;
  }

  function esc(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtNum(val) {
    const num = Number(val || 0);
    return num.toLocaleString(state.lang === "he" ? "he-IL" : "en-US");
  }

  function fmtNis(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "";
    const num = Number(val);
    return `₪${num.toLocaleString("en-IL", { maximumFractionDigits: 2 })}`;
  }

  function fmtNisHtml(val) {
    const s = fmtNis(val);
    return s ? `<span class="bidi-ltr">${esc(s)}</span>` : "";
  }

  function fmtPct(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "";
    const num = Number(val);
    return `${num % 1 === 0 ? num.toFixed(0) : num.toFixed(1)}%`;
  }

  function fmtPctHtml(val) {
    const s = fmtPct(val);
    return s ? `<span class="bidi-ltr">${esc(s)}</span>` : "";
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      return d.toLocaleString(state.lang === "he" ? "he-IL" : "en-GB", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return iso;
    }
  }

  function channelLabel(ch) {
    if (ch === "in_store") return t("channel_in_store");
    if (ch === "online") return t("channel_online");
    return t("channel_both");
  }

  function benefitTypeLabel(type) {
    const map = t("benefit_types");
    return (map && map[type]) || type || "";
  }

  function categoryLabel(cat) {
    if (!cat) return "—";
    const map = t("categories");
    return (map && map[cat]) || cat;
  }

  function authModeLabel(mode) {
    const m = mode || "public";
    const map = t("auth_modes");
    return (map && map[m]) || m;
  }

  function syncStatusLabel(status) {
    if (!status) return "";
    const map = t("sync_statuses");
    return (map && map[status]) || status;
  }

  function fmtDealsCount(n) {
    if (state.lang === "he") {
      return n === 1 ? "הטבה אחת" : `${fmtNum(n)} הטבות`;
    }
    return n === 1 ? "1 deal" : `${fmtNum(n)} deals`;
  }

  function fmtClubsSelected(n) {
    if (state.lang === "he") {
      if (n === 0) return "לא נבחרו מועדונים";
      if (n === 1) return "נבחר מועדון אחד";
      return `נבחרו ${fmtNum(n)} מועדונים`;
    }
    return `${fmtNum(n)} club${n === 1 ? "" : "s"} selected`;
  }

  function fmtWalletPill(n) {
    if (state.lang === "he") {
      return n === 1 ? "ארנק: מועדון אחד" : `ארנק: ${fmtNum(n)} מועדונים`;
    }
    return `Wallet: ${fmtNum(n)} club${n === 1 ? "" : "s"}`;
  }

  function formatClubInline(he, en, id) {
    if (state.lang === "he") {
      if (he && en && he !== en) {
        return `${esc(he)} · <span class="bidi-ltr">${esc(en)}</span>`;
      }
      return esc(he || en || id);
    }
    if (en && he && he !== en) {
      return `${esc(en)} · <span dir="rtl">${esc(he)}</span>`;
    }
    return esc(en || he || id);
  }

  function formatClubPlain(he, en, id) {
    if (state.lang === "he") {
      if (he && en && he !== en) return `${he} (${en})`;
      return he || en || id || "";
    }
    if (en && he && he !== en) return `${en} (${he})`;
    return en || he || id || "";
  }

  function formatDiscountBadgeHtml(pct, clubPriceNis, benefitType) {
    if (pct > 0) {
      return state.lang === "he"
        ? `${fmtPctHtml(pct)} הנחה`
        : `${fmtPctHtml(pct)} off`;
    }
    if (clubPriceNis) {
      return fmtNisHtml(clubPriceNis);
    }
    return esc(benefitTypeLabel(benefitType));
  }

  function showToast(msg, isError = false) {
    const container = $("#toastContainer");
    const el = document.createElement("div");
    el.className = `toast${isError ? " error" : ""}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function apiFetch(path, options = {}) {
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try {
        const data = await resp.json();
        if (data.detail) msg = data.detail;
      } catch {}
      throw new Error(msg);
    }
    return resp.json();
  }

  function renderLoading(container, msg) {
    container.innerHTML = `
      <div class="loading-state">
        <div class="spinner"></div>
        <p>${esc(msg || t("loading_default"))}</p>
      </div>
    `;
  }

  function renderError(container, err) {
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">⚠️</div>
        <h2>${esc(t("error_heading"))}</h2>
        <p dir="auto">${esc(err.message || String(err))}</p>
      </div>
    `;
  }

  // --- Theme & Language Application ---
  function updateToggleButtons() {
    const langBtn = $("#langToggleBtn");
    if (langBtn) {
      langBtn.textContent = t("lang_toggle_label");
      langBtn.setAttribute("aria-label", t("lang_toggle_aria"));
    }
    const themeBtn = $("#themeToggleBtn");
    if (themeBtn) {
      themeBtn.textContent = state.theme === "dark" ? t("theme_to_light") : t("theme_to_dark");
      themeBtn.setAttribute("aria-label", t("theme_toggle_aria"));
    }
  }

  function applyStaticTranslations() {
    document.title = t("doc_title");
    $$("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    $$("[data-i18n-html]").forEach((el) => {
      el.innerHTML = t(el.dataset.i18nHtml);
    });
    $$("[data-i18n-placeholder]").forEach((el) => {
      el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
    });
    $$("[data-i18n-aria]").forEach((el) => {
      el.setAttribute("aria-label", t(el.dataset.i18nAria));
    });
    updateToggleButtons();
  }

  function applyTheme(theme, { persist = false } = {}) {
    const next = theme === "light" ? "light" : "dark";
    state.theme = next;
    document.documentElement.dataset.theme = next;
    if (persist) {
      setSharedPref(THEME_KEY, next);
    } else {
      setLS(THEME_KEY, next);
    }
    updateToggleButtons();
  }

  function rerenderDynamicViews() {
    updateHeaderStats();

    if (state.lastCompareData) {
      renderCompareResults(state.lastCompareData);
    } else {
      renderCompareEmpty();
    }

    if (state.lastSearchResult) {
      renderSearchResults(state.lastSearchResult.query, state.lastSearchResult.deals);
    } else {
      renderSearchEmpty();
    }

    if (state.lastCityResult) {
      renderCityResults(state.lastCityResult.city, state.lastCityResult.deals);
    } else {
      renderCityEmpty();
    }

    updateWalletDirtyState();
    if (state.clubs.length) {
      renderWalletGrid();
    }

    if (state.sourcesHealth) {
      renderSources(state.sourcesHealth);
    }

    if (!$("#detailModal").classList.contains("hidden") && state.lastModalData) {
      renderModalContent(state.lastModalData);
    }
  }

  function applyLang(lang, { persist = false, rerender = true } = {}) {
    const next = lang === "en" ? "en" : "he";
    state.lang = next;
    document.documentElement.lang = next;
    document.documentElement.dir = next === "he" ? "rtl" : "ltr";
    if (persist) {
      setSharedPref(LANG_KEY, next);
    } else {
      setLS(LANG_KEY, next);
    }
    applyStaticTranslations();
    if (rerender) {
      rerenderDynamicViews();
    }
  }

  function syncPrefsFromShared() {
    const prefs = resolveSharedPrefs({ checkUrl: false });
    if (prefs.theme !== state.theme) {
      applyTheme(prefs.theme, { persist: false });
    }
    if (prefs.lang !== state.lang) {
      applyLang(prefs.lang, { persist: false, rerender: true });
    }
  }

  // Wire header controls
  const appsLink = $("#appsMenuLink");
  if (appsLink) {
    appsLink.href = `https://${window.location.hostname}:8443/`;
  }

  $("#langToggleBtn").addEventListener("click", () => {
    const nextLang = state.lang === "he" ? "en" : "he";
    applyLang(nextLang, { persist: true, rerender: true });
  });

  $("#themeToggleBtn").addEventListener("click", () => {
    const nextTheme = state.theme === "dark" ? "light" : "dark";
    applyTheme(nextTheme, { persist: true });
  });

  window.addEventListener("focus", syncPrefsFromShared);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      syncPrefsFromShared();
    }
  });

  // --- Default Empty States ---
  function renderCompareEmpty() {
    $("#compareResults").innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">🏷️</div>
        <h2>${esc(t("compare_empty_title"))}</h2>
        <p>${esc(t("compare_empty_desc"))}</p>
      </div>
    `;
  }

  function renderSearchEmpty() {
    $("#searchResults").innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">🔍</div>
        <h2>${esc(t("search_empty_title"))}</h2>
        <p>${esc(t("search_empty_desc"))}</p>
      </div>
    `;
  }

  function renderCityEmpty() {
    $("#cityResults").innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">📍</div>
        <h2>${esc(t("city_empty_title"))}</h2>
        <p>${esc(t("city_empty_desc"))}</p>
      </div>
    `;
  }

  // --- Tabs ---
  function switchTab(tabId) {
    state.activeTab = tabId;
    $$(".tab").forEach((btn) => {
      const active = btn.dataset.tab === tabId;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    $$(".panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `panel-${tabId}`);
    });
    if (tabId === "wallet" && state.clubs.length === 0) {
      loadClubsAndWallet();
    }
    if (tabId === "sources" && !state.sourcesHealth) {
      loadSourcesHealth();
    }
    if (window.location.hash !== `#${tabId}`) {
      history.replaceState(null, "", `#${tabId}`);
    }
  }

  $$(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // --- Deal Card Rendering ---
  function renderDealCard(deal, { outsideWallet = false } = {}) {
    const econ = deal.economics || {};
    const pct = econ.effective_discount_percent || deal.discount_percent || 0;
    const badgeHtml = formatDiscountBadgeHtml(pct, deal.club_price_nis, deal.benefit_type);

    const badges = [];
    if (deal.kind === "multi_brand_instrument") {
      badges.push(`<span class="badge badge-giftcard">${esc(t("badge_multi_brand"))}</span>`);
    } else {
      badges.push(`<span class="badge">${esc(benefitTypeLabel(deal.benefit_type))}</span>`);
    }
    badges.push(`<span class="badge">${esc(channelLabel(deal.channel))}</span>`);
    if (deal.double_discount_allowed === true) {
      badges.push(`<span class="badge badge-double">${esc(t("badge_double_yes"))}</span>`);
    } else if (deal.double_discount_allowed === false) {
      badges.push(`<span class="badge badge-warn">${esc(t("badge_double_no"))}</span>`);
    }
    if (deal.is_stale) {
      badges.push(`<span class="badge badge-warn">${esc(t("badge_stale"))}</span>`);
    }
    if (outsideWallet) {
      badges.push(`<span class="badge">${esc(t("badge_outside_wallet"))}</span>`);
    }

    const warnings = (econ.warnings || []).filter((w) => !w.includes("stale snapshot"));
    const warningsHtml = warnings.length
      ? `<div class="deal-warnings">${warnings.map((w) => `<span dir="auto">⚠ ${esc(w)}</span>`).join("")}</div>`
      : "";

    let econHtml = econ.explanation ? esc(econ.explanation) : "";
    if (
      econ.estimated_savings_nis &&
      econ.effective_final_price_nis !== null &&
      econ.effective_final_price_nis !== undefined
    ) {
      econHtml =
        state.lang === "he"
          ? `חיסכון ${fmtNisHtml(econ.estimated_savings_nis)} ← לתשלום ${fmtNisHtml(econ.effective_final_price_nis)}`
          : `Save ${fmtNisHtml(econ.estimated_savings_nis)} → Pay ${fmtNisHtml(econ.effective_final_price_nis)}`;
    } else if (deal.original_price_nis && deal.club_price_nis) {
      econHtml =
        state.lang === "he"
          ? `${fmtNisHtml(deal.club_price_nis)} במקום ${fmtNisHtml(deal.original_price_nis)}`
          : `${fmtNisHtml(deal.club_price_nis)} instead of ${fmtNisHtml(deal.original_price_nis)}`;
    }

    const clubDisplay = formatClubInline(deal.club_name_he, deal.club_name_en, deal.club_id);

    return `
      <article class="deal-card${outsideWallet ? " outside-wallet" : ""}">
        <div class="deal-top">
          <div class="deal-club">${clubDisplay}</div>
          <div class="discount-badge${pct <= 0 ? " muted-badge" : ""}">${badgeHtml}</div>
        </div>
        <h4 class="deal-title" dir="auto">${esc(deal.title)}</h4>
        ${econHtml ? `<div class="deal-econ">${econHtml}</div>` : ""}
        <div class="badges-row">${badges.join("")}</div>
        ${deal.terms_summary ? `<p class="deal-terms" dir="auto">${esc(deal.terms_summary)}</p>` : ""}
        ${warningsHtml}
        <div class="deal-footer">
          <button type="button" class="btn btn-ghost btn-sm" data-detail-id="${esc(deal.id)}">${esc(t("btn_details"))}</button>
          ${deal.source_url ? `<a class="btn btn-primary btn-sm" href="${esc(deal.source_url)}" target="_blank" rel="noopener">${esc(t("btn_open_offer"))}</a>` : ""}
        </div>
      </article>
    `;
  }

  function renderSpotlight(deal, amount) {
    const econ = deal.economics || {};
    const pct = econ.effective_discount_percent || deal.discount_percent || 0;
    const clubLabel = formatClubPlain(deal.club_name_he, deal.club_name_en, deal.club_id);

    const metrics = [];
    if (pct > 0) {
      metrics.push(`
        <div class="metric-box">
          <div class="metric-val">${fmtPctHtml(pct)}</div>
          <div class="metric-lbl">${esc(t("metric_effective_off"))}</div>
        </div>
      `);
    }
    if (econ.estimated_savings_nis) {
      metrics.push(`
        <div class="metric-box">
          <div class="metric-val">${fmtNisHtml(econ.estimated_savings_nis)}</div>
          <div class="metric-lbl">${esc(t("metric_you_save"))}</div>
        </div>
      `);
    }
    if (econ.effective_final_price_nis !== null && econ.effective_final_price_nis !== undefined) {
      const finalLbl = amount
        ? state.lang === "he"
          ? `לתשלום (מתוך ${fmtNisHtml(amount)})`
          : `Final (from ${fmtNisHtml(amount)})`
        : esc(t("metric_club_price"));
      metrics.push(`
        <div class="metric-box">
          <div class="metric-val neutral">${fmtNisHtml(econ.effective_final_price_nis)}</div>
          <div class="metric-lbl">${finalLbl}</div>
        </div>
      `);
    }

    const badges = [];
    badges.push(`<span class="badge">${esc(clubLabel)}</span>`);
    if (deal.kind === "multi_brand_instrument") {
      badges.push(`<span class="badge badge-giftcard">${esc(t("badge_two_hop"))}</span>`);
    }
    badges.push(`<span class="badge">${esc(channelLabel(deal.channel))}</span>`);
    if (deal.double_discount_allowed === true) {
      badges.push(`<span class="badge badge-double">${esc(t("badge_double_yes"))}</span>`);
    }
    if (deal.is_stale) {
      badges.push(`<span class="badge badge-warn">${esc(t("badge_stale_snapshot"))}</span>`);
    }

    return `
      <div class="spotlight">
        <div class="spotlight-eyebrow">
          <span class="winner-tag">${esc(t("spotlight_winner"))}</span>
          <div class="badges-row">${badges.join("")}</div>
        </div>
        <div class="spotlight-grid">
          <div class="spotlight-main">
            <h3 dir="auto">${esc(deal.title)}</h3>
            ${econ.explanation ? `<p class="muted spotlight-expl" dir="auto">${esc(econ.explanation)}</p>` : ""}
            ${deal.terms_summary ? `<p class="deal-terms" dir="auto">${esc(deal.terms_summary)}</p>` : ""}
            <div class="spotlight-actions">
              <button type="button" class="btn btn-ghost btn-sm" data-detail-id="${esc(deal.id)}">${esc(t("btn_full_terms"))}</button>
              ${deal.source_url ? `<a class="btn btn-primary btn-sm" href="${esc(deal.source_url)}" target="_blank" rel="noopener">${esc(t("btn_open_offer"))}</a>` : ""}
            </div>
          </div>
          <div class="spotlight-metrics">${metrics.join("")}</div>
        </div>
      </div>
    `;
  }

  // --- Compare Tab ---
  $$(".amount-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("#compareAmount").value = chip.dataset.amount;
      $$(".amount-chip").forEach((c) => c.classList.toggle("active", c === chip));
      if ($("#compareMerchant").value.trim()) {
        runCompare();
      }
    });
  });

  $$(".merchant-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("#compareMerchant").value = chip.dataset.merchant;
      runCompare();
    });
  });

  $$("#panel-compare .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.channel = btn.dataset.channel;
      $$("#panel-compare .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      if ($("#compareMerchant").value.trim()) {
        runCompare();
      }
    });
  });

  $("#compareIncludeOther").addEventListener("change", () => {
    if ($("#compareMerchant").value.trim()) {
      runCompare();
    }
  });

  $("#compareForm").addEventListener("submit", (e) => {
    e.preventDefault();
    runCompare();
  });

  async function runCompare() {
    const merchant = $("#compareMerchant").value.trim();
    if (!merchant) return;
    const amountVal = $("#compareAmount").value.trim();
    const includeOther = $("#compareIncludeOther").checked;
    const container = $("#compareResults");
    const btn = $("#compareSubmitBtn");

    btn.disabled = true;
    const loadingMsg =
      state.lang === "he"
        ? `משווה הטבות עבור "${merchant}"…`
        : `Comparing deals for "${merchant}"…`;
    renderLoading(container, loadingMsg);

    try {
      const qs = new URLSearchParams({
        merchant,
        channel: state.channel,
        include_other_clubs: String(includeOther),
        limit: "30",
      });
      if (amountVal && Number(amountVal) > 0) qs.set("amount", amountVal);

      const data = await apiFetch(`/api/compare?${qs.toString()}`);
      state.lastCompareData = data;
      renderCompareResults(data);
    } catch (err) {
      state.lastCompareData = null;
      renderError(container, err);
    } finally {
      btn.disabled = false;
    }
  }

  function renderCompareResults(data) {
    const container = $("#compareResults");
    const parts = [];

    if (data.resolved_merchants && data.resolved_merchants.length > 0) {
      const pills = data.resolved_merchants
        .slice(0, 5)
        .map((m) => {
          const ordered =
            state.lang === "he"
              ? [m.canonical_name_he, m.canonical_name_en]
              : [m.canonical_name_en, m.canonical_name_he];
          const label = ordered.filter(Boolean).join(" / ");
          return `<span class="merchant-pill" dir="auto">${esc(label)}</span>`;
        })
        .join("");
      parts.push(`<div class="resolved-bar"><span>${esc(t("matched_label"))}</span>${pills}</div>`);
    }

    const walletDeals = data.my_wallet_deals || [];
    const otherDeals = data.other_club_deals || [];

    if (data.best_deal) {
      parts.push(renderSpotlight(data.best_deal, data.purchase_amount_nis));
    }

    if (walletDeals.length > 0) {
      const total = data.total_wallet_deals ?? walletDeals.length;
      const shownText =
        state.lang === "he"
          ? `מוצגות ${fmtNum(walletDeals.length)} מתוך ${fmtNum(total)}`
          : `${fmtNum(walletDeals.length)} of ${fmtNum(total)} shown`;
      parts.push(`
        <div class="section-head">
          <h3>${esc(t("section_wallet_deals"))}</h3>
          <span class="section-count">${esc(shownText)}</span>
        </div>
        <div class="deals-grid">
          ${walletDeals.map((d) => renderDealCard(d)).join("")}
        </div>
      `);
    } else if (!data.best_deal) {
      const emptyTitle =
        state.lang === "he"
          ? `לא נמצאו הטבות בארנק שלך עבור "${data.query}"`
          : `No deals found in your wallet for "${data.query}"`;
      parts.push(`
        <div class="empty-state">
          <div class="empty-icon">🤷</div>
          <h2>${esc(emptyTitle)}</h2>
          <p>${esc(t("compare_no_deals_desc"))}</p>
        </div>
      `);
    }

    if (otherDeals.length > 0) {
      parts.push(`
        <div class="section-head section-head-spaced">
          <h3>${esc(t("section_other_clubs"))}</h3>
          <span class="section-count">${esc(fmtDealsCount(otherDeals.length))}</span>
        </div>
        <div class="deals-grid">
          ${otherDeals.map((d) => renderDealCard(d, { outsideWallet: true })).join("")}
        </div>
      `);
    }

    container.innerHTML = parts.join("");
  }

  // --- Search Tab ---
  function renderSearchResults(query, deals) {
    const container = $("#searchResults");
    if (!deals.length) {
      const title =
        state.lang === "he"
          ? `לא נמצאו הטבות התואמות ל-"${query}"`
          : `No offers matched "${query}"`;
      container.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">🔍</div>
          <h2>${esc(title)}</h2>
          <p>${esc(t("search_no_deals_desc"))}</p>
        </div>
      `;
    } else {
      container.innerHTML = `
        <div class="section-head">
          <h3>${esc(t("section_search_results"))}</h3>
          <span class="section-count">${esc(fmtDealsCount(deals.length))}</span>
        </div>
        <div class="deals-grid">
          ${deals.map((d) => renderDealCard(d, { outsideWallet: d.in_user_wallet === false })).join("")}
        </div>
      `;
    }
  }

  $("#searchForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = $("#searchQuery").value.trim();
    if (!q) return;

    const container = $("#searchResults");
    const btn = $("#searchSubmitBtn");
    btn.disabled = true;
    const loadingMsg =
      state.lang === "he" ? `מחפש הטבות עבור "${q}"…` : `Searching offers for "${q}"…`;
    renderLoading(container, loadingMsg);

    try {
      const qs = new URLSearchParams({
        q,
        include_giftcards: String($("#searchIncludeGiftcards").checked),
        limit: "25",
      });
      const city = $("#searchCity").value.trim();
      const amount = $("#searchAmount").value.trim();
      if (city) qs.set("city", city);
      if (amount && Number(amount) > 0) qs.set("amount", amount);
      if ($("#searchAllClubs").checked && state.clubs.length) {
        qs.set("clubs", state.clubs.map((c) => c.id).join(","));
      }

      const deals = await apiFetch(`/api/search?${qs.toString()}`);
      state.lastSearchResult = { query: q, deals };
      renderSearchResults(q, deals);
    } catch (err) {
      state.lastSearchResult = null;
      renderError(container, err);
    } finally {
      btn.disabled = false;
    }
  });

  // --- City Tab ---
  function renderCityResults(city, deals) {
    const container = $("#cityResults");
    if (!deals.length) {
      const title =
        state.lang === "he"
          ? `לא נמצאו הטבות מקומיות ב-"${city}"`
          : `No local deals found in "${city}"`;
      container.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">📍</div>
          <h2>${esc(title)}</h2>
          <p>${esc(t("city_no_deals_desc"))}</p>
        </div>
      `;
    } else {
      const heading = state.lang === "he" ? `הטבות ב${city}` : `Deals in ${city}`;
      container.innerHTML = `
        <div class="section-head">
          <h3 dir="auto">${esc(heading)}</h3>
          <span class="section-count">${esc(fmtDealsCount(deals.length))}</span>
        </div>
        <div class="deals-grid">
          ${deals.map((d) => renderDealCard(d, { outsideWallet: d.in_user_wallet === false })).join("")}
        </div>
      `;
    }
  }

  $$(".city-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("#cityInput").value = chip.dataset.city;
      runCitySearch();
    });
  });

  $("#cityForm").addEventListener("submit", (e) => {
    e.preventDefault();
    runCitySearch();
  });

  async function runCitySearch() {
    const city = $("#cityInput").value.trim();
    if (city.length < 2) return;

    const container = $("#cityResults");
    const btn = $("#citySubmitBtn");
    btn.disabled = true;
    const loadingMsg =
      state.lang === "he" ? `מחפש הטבות ב${city}…` : `Finding deals in ${city}…`;
    renderLoading(container, loadingMsg);

    try {
      const qs = new URLSearchParams({ city, limit: "30" });
      const cat = $("#cityCategory").value.trim();
      if (cat) qs.set("category", cat);
      if ($("#cityAllClubs").checked && state.clubs.length) {
        qs.set("clubs", state.clubs.map((c) => c.id).join(","));
      }

      const deals = await apiFetch(`/api/city?${qs.toString()}`);
      state.lastCityResult = { city, deals };
      renderCityResults(city, deals);
    } catch (err) {
      state.lastCityResult = null;
      renderError(container, err);
    } finally {
      btn.disabled = false;
    }
  }

  // --- Wallet Tab ---
  $("#walletFilter").addEventListener("input", (e) => {
    state.walletFilter = e.target.value.trim().toLowerCase();
    renderWalletGrid();
  });

  $("#walletCity").addEventListener("input", (e) => {
    state.draftPreferredCity = e.target.value.trim();
    updateWalletDirtyState();
  });

  $$("#walletCategoryFilter .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.walletCategory = btn.dataset.filter;
      $$("#walletCategoryFilter .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      renderWalletGrid();
    });
  });

  $("#walletResetBtn").addEventListener("click", () => {
    state.draftWalletClubs = new Set(state.wallet.club_ids || []);
    state.draftPreferredCity = state.wallet.preferred_city || "";
    $("#walletCity").value = state.draftPreferredCity;
    renderWalletGrid();
    updateWalletDirtyState();
  });

  $("#walletSaveBtn").addEventListener("click", async () => {
    const btn = $("#walletSaveBtn");
    btn.disabled = true;
    try {
      const updated = await apiFetch("/api/wallet", {
        method: "PUT",
        body: JSON.stringify({
          club_ids: Array.from(state.draftWalletClubs).sort(),
          preferred_city: state.draftPreferredCity || null,
        }),
      });
      state.wallet = updated;
      state.draftWalletClubs = new Set(updated.club_ids || []);
      state.draftPreferredCity = updated.preferred_city || "";
      updateHeaderStats();
      updateWalletDirtyState();
      if (updated.preferred_city && !$("#cityInput").value) {
        $("#cityInput").value = updated.preferred_city;
      }
      const n = state.draftWalletClubs.size;
      const savedMsg =
        state.lang === "he"
          ? `הארנק נשמר (${n === 1 ? "מועדון אחד" : `${fmtNum(n)} מועדונים`})`
          : `Wallet saved (${fmtNum(n)} club${n === 1 ? "" : "s"})`;
      showToast(savedMsg);
    } catch (err) {
      const failMsg =
        state.lang === "he"
          ? `שמירת הארנק נכשלה: ${err.message}`
          : `Failed to save wallet: ${err.message}`;
      showToast(failMsg, true);
    } finally {
      btn.disabled = false;
    }
  });

  function updateWalletDirtyState() {
    const orig = new Set(state.wallet.club_ids || []);
    let dirty = orig.size !== state.draftWalletClubs.size;
    if (!dirty) {
      for (const id of orig) {
        if (!state.draftWalletClubs.has(id)) {
          dirty = true;
          break;
        }
      }
    }
    if ((state.wallet.preferred_city || "") !== state.draftPreferredCity) {
      dirty = true;
    }
    $("#walletSaveBar").classList.toggle("hidden", !dirty);
    $("#walletCountText").textContent = fmtClubsSelected(state.draftWalletClubs.size);
  }

  function renderWalletGrid() {
    const grid = $("#walletGrid");
    const q = state.walletFilter;
    const cat = state.walletCategory;

    const filtered = state.clubs.filter((c) => {
      const isSelected = state.draftWalletClubs.has(c.id);
      if (cat === "selected" && !isSelected) return false;
      if (cat === "active" && (c.active_offers || 0) + (c.instrument_merchants || 0) === 0) return false;
      if (["credit_card", "consumer_club", "union"].includes(cat) && c.category !== cat) return false;
      if (q) {
        const hay = `${c.id} ${c.name_en || ""} ${c.name_he || ""} ${c.notes || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    // Sort: selected first, then by active offers desc, then alphabetical in active language
    filtered.sort((a, b) => {
      const sa = state.draftWalletClubs.has(a.id) ? 1 : 0;
      const sb = state.draftWalletClubs.has(b.id) ? 1 : 0;
      if (sa !== sb) return sb - sa;
      const oa = (a.active_offers || 0) + (a.instrument_merchants || 0);
      const ob = (b.active_offers || 0) + (b.instrument_merchants || 0);
      if (oa !== ob) return ob - oa;
      if (state.lang === "he") {
        return (a.name_he || a.name_en || a.id).localeCompare(b.name_he || b.name_en || b.id, "he");
      }
      return (a.name_en || a.id).localeCompare(b.name_en || b.id, "en");
    });

    if (!filtered.length) {
      grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1;"><p>${esc(t("wallet_empty_filter"))}</p></div>`;
      return;
    }

    grid.innerHTML = filtered
      .map((c) => {
        const selected = state.draftWalletClubs.has(c.id);
        const offersCount = c.active_offers || 0;
        const instCount = c.instrument_merchants || 0;

        const primaryName = state.lang === "he" ? c.name_he || c.name_en || c.id : c.name_en || c.name_he || c.id;
        const secondaryName =
          state.lang === "he"
            ? c.name_en && c.name_en !== primaryName
              ? c.name_en
              : ""
            : c.name_he && c.name_he !== primaryName
              ? c.name_he
              : "";
        const secondaryDir = state.lang === "he" ? "ltr" : "rtl";

        const offersBadge =
          offersCount > 0
            ? state.lang === "he"
              ? `<span class="badge badge-double">${esc(fmtNum(offersCount))} הטבות</span>`
              : `<span class="badge badge-double">${esc(fmtNum(offersCount))} offers</span>`
            : "";

        const instBadge =
          instCount > 0
            ? state.lang === "he"
              ? `<span class="badge badge-giftcard">${esc(fmtNum(instCount))} בתי עסק בתו</span>`
              : `<span class="badge badge-giftcard">${esc(fmtNum(instCount))} gift card merchants</span>`
            : "";

        const minSpendBadge = c.monthly_spend_requirement_nis
          ? state.lang === "he"
            ? `<span class="badge badge-warn">מינימום ${fmtNisHtml(c.monthly_spend_requirement_nis)}/חודש</span>`
            : `<span class="badge badge-warn">Min ${fmtNisHtml(c.monthly_spend_requirement_nis)}/mo</span>`
          : "";

        return `
          <div class="club-card${selected ? " selected" : ""}" data-club-id="${esc(c.id)}" role="checkbox" aria-checked="${selected}" tabindex="0">
            <div class="club-card-head">
              <div class="club-names">
                <h4 dir="auto">${esc(primaryName)}</h4>
                ${secondaryName ? `<div class="club-sub" dir="${secondaryDir}">${esc(secondaryName)}</div>` : ""}
              </div>
              <div class="club-check">✓</div>
            </div>
            <div class="badges-row">
              <span class="badge">${esc(categoryLabel(c.category || "club"))}</span>
              ${offersBadge}
              ${instBadge}
              ${minSpendBadge}
            </div>
            ${c.notes ? `<p class="club-notes" dir="auto">${esc(c.notes)}</p>` : ""}
          </div>
        `;
      })
      .join("");

    $$("#walletGrid .club-card").forEach((card) => {
      const toggle = () => {
        const id = card.dataset.clubId;
        if (state.draftWalletClubs.has(id)) {
          state.draftWalletClubs.delete(id);
        } else {
          state.draftWalletClubs.add(id);
        }
        card.classList.toggle("selected");
        card.setAttribute("aria-checked", state.draftWalletClubs.has(id) ? "true" : "false");
        updateWalletDirtyState();
      };
      card.addEventListener("click", toggle);
      card.addEventListener("keydown", (e) => {
        if (e.key === " " || e.key === "Enter") {
          e.preventDefault();
          toggle();
        }
      });
    });
  }

  // --- Sources Tab ---
  $("#refreshSourcesBtn").addEventListener("click", () => loadSourcesHealth(true));
  $("#syncAllBtn").addEventListener("click", () => triggerSync(null, $("#syncAllBtn")));

  async function triggerSync(clubId, btn) {
    btn.disabled = true;
    btn.textContent = t("sources_syncing");
    try {
      await apiFetch("/api/sync", {
        method: "POST",
        body: JSON.stringify({ club_id: clubId, skip_embeddings: false }),
      });
      const doneMsg = clubId
        ? state.lang === "he"
          ? `הסנכרון הושלם עבור ${clubId}`
          : `Synced ${clubId}`
        : t("toast_full_sync_done");
      showToast(doneMsg);
      await loadSourcesHealth(true);
    } catch (err) {
      const errMsg =
        state.lang === "he" ? `הסנכרון נכשל: ${err.message}` : `Sync failed: ${err.message}`;
      showToast(errMsg, true);
    } finally {
      btn.disabled = false;
      btn.textContent = clubId ? t("sources_sync_one") : t("sources_sync_all");
    }
  }

  async function loadSourcesHealth(force = false) {
    if (state.sourcesHealth && !force) return;
    try {
      const data = await apiFetch("/api/health/sources");
      state.sourcesHealth = data;
      updateHeaderStats();
      renderSources(data);
    } catch (err) {
      $("#sourcesTableWrap").innerHTML = `<div class="empty-state"><p dir="auto">${esc(err.message)}</p></div>`;
    }
  }

  function renderSources(data) {
    const s = data.summary || {};
    $("#sourcesKpis").innerHTML = `
      <div class="kpi-card"><div class="kpi-num"><span class="bidi-ltr">${esc(fmtNum(s.active_offers || 0))}</span></div><div class="kpi-lbl">${esc(t("kpi_active_offers"))}</div></div>
      <div class="kpi-card"><div class="kpi-num"><span class="bidi-ltr">${esc(fmtNum(s.canonical_merchants || 0))}</span></div><div class="kpi-lbl">${esc(t("kpi_merchants"))}</div></div>
      <div class="kpi-card"><div class="kpi-num"><span class="bidi-ltr">${esc(fmtNum(s.two_hop_instrument_links || 0))}</span></div><div class="kpi-lbl">${esc(t("kpi_giftcard_links"))}</div></div>
      <div class="kpi-card"><div class="kpi-num" style="color:${s.alerts_count ? "var(--amber)" : "var(--green)"}"><span class="bidi-ltr">${esc(fmtNum(s.alerts_count || 0))}</span></div><div class="kpi-lbl">${esc(t("kpi_alerts"))}</div></div>
    `;

    const alerts = data.alerts || [];
    $("#sourcesAlertDot").classList.toggle("hidden", alerts.length === 0);
    $("#sourcesAlerts").innerHTML = alerts
      .map(
        (a) => `
        <div class="alert-banner${a.status === "error" ? " err" : ""}">
          <strong class="bidi-ltr">${esc(a.club_id)}</strong> (${esc(syncStatusLabel(a.status))}) — <span dir="auto">${esc(a.error_message || t("alert_check_source"))}</span>
          <span class="muted alert-date">${esc(fmtDate(a.finished_at))}</span>
        </div>
      `
      )
      .join("");

    const clubs = (data.clubs || []).slice().sort((a, b) => {
      const oa = (a.active_offers || 0) + (a.instrument_merchants || 0);
      const ob = (b.active_offers || 0) + (b.instrument_merchants || 0);
      return ob - oa;
    });

    $("#sourcesTableWrap").innerHTML = `
      <table>
        <thead>
          <tr>
            <th>${esc(t("th_club"))}</th>
            <th>${esc(t("th_category"))}</th>
            <th>${esc(t("th_auth"))}</th>
            <th>${esc(t("th_offers"))}</th>
            <th>${esc(t("th_giftcard_links"))}</th>
            <th>${esc(t("th_last_sync"))}</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          ${clubs
            .map((c) => {
              const ls = c.last_sync;
              const statusBadge = ls
                ? `<span class="badge ${ls.status === "success" ? "badge-double" : ls.status === "error" ? "badge-err" : "badge-warn"}">${esc(syncStatusLabel(ls.status))}</span>`
                : `<span class="muted">—</span>`;
              const primaryName = state.lang === "he" ? c.name_he || c.name_en || c.id : c.name_en || c.name_he || c.id;
              const secondaryName =
                state.lang === "he"
                  ? c.name_en && c.name_en !== primaryName
                    ? c.name_en
                    : ""
                  : c.name_he && c.name_he !== primaryName
                    ? c.name_he
                    : "";
              const secondaryDir = state.lang === "he" ? "ltr" : "rtl";
              return `
                <tr>
                  <td>
                    <strong dir="auto">${esc(primaryName)}</strong>
                    ${secondaryName ? `<div class="muted table-sub" dir="${secondaryDir}">${esc(secondaryName)}</div>` : ""}
                  </td>
                  <td>${esc(categoryLabel(c.category))}</td>
                  <td><span class="badge">${esc(authModeLabel(c.auth_mode))}</span></td>
                  <td><span class="bidi-ltr">${esc(fmtNum(c.active_offers || 0))}</span></td>
                  <td><span class="bidi-ltr">${esc(fmtNum(c.instrument_merchants || 0))}</span></td>
                  <td>${statusBadge} ${ls?.finished_at ? `<div class="muted table-time">${esc(fmtDate(ls.finished_at))}</div>` : ""}</td>
                  <td><button type="button" class="btn btn-ghost btn-sm sync-club-btn" data-club-id="${esc(c.id)}">${esc(t("sources_sync_one"))}</button></td>
                </tr>
              `;
            })
            .join("")}
        </tbody>
      </table>
    `;

    $$(".sync-club-btn").forEach((btn) => {
      btn.addEventListener("click", () => triggerSync(btn.dataset.clubId, btn));
    });
  }

  // --- Detail Modal ---
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-detail-id]");
    if (btn) {
      openDetailModal(btn.dataset.detailId);
    }
  });

  $("#modalCloseBtn").addEventListener("click", closeModal);
  $("#detailModal").addEventListener("click", (e) => {
    if (e.target === $("#detailModal")) closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeModal();
  });

  function closeModal() {
    $("#detailModal").classList.add("hidden");
    state.lastModalData = null;
  }

  function renderModalContent(d) {
    const title = d.title || (state.lang === "he" ? d.inst_name_he || d.inst_name_en : d.inst_name_en || d.inst_name_he) || d.id || d._fallbackId || "";
    $("#modalTitle").textContent = title;

    const badges = [];
    const clubLabel = formatClubPlain(d.club_name_he, d.club_name_en, "");
    if (clubLabel) {
      badges.push(`<span class="badge">${esc(clubLabel)}</span>`);
    }
    if (d.discount_percent) {
      const pctBadge =
        state.lang === "he"
          ? `${fmtPctHtml(d.discount_percent)} הנחה`
          : `${fmtPctHtml(d.discount_percent)} off`;
      badges.push(`<span class="badge badge-double">${pctBadge}</span>`);
    }
    if (d.club_price_nis) {
      badges.push(`<span class="badge">${fmtNisHtml(d.club_price_nis)}</span>`);
    }
    if (d.expires_at) {
      const dateStr = d.expires_at.slice(0, 10);
      const expText =
        state.lang === "he"
          ? `בתוקף עד <span class="bidi-ltr">${esc(dateStr)}</span>`
          : `Expires <span class="bidi-ltr">${esc(dateStr)}</span>`;
      badges.push(`<span class="badge badge-warn">${expText}</span>`);
    }
    $("#modalBadges").innerHTML = badges.join("");

    const blocks = [];
    if (d.description) {
      blocks.push(`<div class="detail-block"><h4>${esc(t("modal_desc"))}</h4><div class="detail-text" dir="auto">${esc(d.description)}</div></div>`);
    }
    const terms = d.terms_raw || d.terms_summary || "";
    if (terms) {
      blocks.push(`<div class="detail-block"><h4>${esc(t("modal_terms"))}</h4><div class="detail-text" dir="auto">${esc(terms)}</div></div>`);
    }
    if (d.limitations) {
      blocks.push(`<div class="detail-block"><h4>${esc(t("modal_limitations"))}</h4><div class="detail-text" dir="auto">${esc(d.limitations)}</div></div>`);
    }
    if (d.cities && d.cities.length) {
      const citiesHeading =
        state.lang === "he"
          ? `ערים תקפות (${fmtNum(d.cities.length)})`
          : `Valid Cities (${fmtNum(d.cities.length)})`;
      blocks.push(`
        <div class="detail-block">
          <h4>${esc(citiesHeading)}</h4>
          <div class="cities-list" dir="rtl">${d.cities.map((c) => `<span class="badge">${esc(c)}</span>`).join("")}</div>
        </div>
      `);
    }

    const metaRows = [];
    if (d.canonical_name_en || d.canonical_name_he) {
      const ordered =
        state.lang === "he"
          ? [d.canonical_name_he, d.canonical_name_en]
          : [d.canonical_name_en, d.canonical_name_he];
      metaRows.push(`${t("meta_merchant")}: ${ordered.filter(Boolean).join(" / ")}`);
    }
    if (d.website_domain) metaRows.push(`${t("meta_domain")}: ${d.website_domain}`);
    if (d.last_seen_at) metaRows.push(`${t("meta_updated")}: ${fmtDate(d.last_seen_at)}`);
    if (metaRows.length) {
      blocks.push(`<div class="detail-block"><h4>${esc(t("modal_meta"))}</h4><div class="detail-text">${esc(metaRows.join("\n"))}</div></div>`);
    }

    $("#modalBody").innerHTML = blocks.join("") || `<p class="muted">${esc(t("modal_no_details"))}</p>`;
    $("#modalFoot").innerHTML = `
      <button type="button" class="btn btn-ghost" id="modalCloseFoot">${esc(t("modal_close"))}</button>
      ${d.source_url ? `<a class="btn btn-primary" href="${esc(d.source_url)}" target="_blank" rel="noopener">${esc(t("modal_open_club"))}</a>` : ""}
    `;
    $("#modalCloseFoot").addEventListener("click", closeModal);
  }

  async function openDetailModal(benefitId) {
    const modal = $("#detailModal");
    modal.classList.remove("hidden");
    state.lastModalData = null;
    $("#modalTitle").textContent = t("loading_short");
    $("#modalBadges").innerHTML = "";
    $("#modalBody").innerHTML = `<div class="loading-state modal-loading"><div class="spinner"></div></div>`;
    $("#modalFoot").innerHTML = "";

    try {
      const d = await apiFetch(`/api/benefits/${encodeURIComponent(benefitId)}`);
      state.lastModalData = { ...d, _fallbackId: benefitId };
      renderModalContent(state.lastModalData);
    } catch (err) {
      $("#modalTitle").textContent = t("modal_error");
      $("#modalBody").innerHTML = `<p class="muted" dir="auto">${esc(err.message)}</p>`;
      $("#modalFoot").innerHTML = `<button type="button" class="btn btn-ghost" id="modalCloseFoot">${esc(t("modal_close"))}</button>`;
      $("#modalCloseFoot").addEventListener("click", closeModal);
    }
  }

  // --- Initial Bootstrap ---
  function updateHeaderStats() {
    if (state.sourcesHealth?.summary) {
      const s = state.sourcesHealth.summary;
      const offers = fmtNum(s.active_offers || 0);
      const merchants = fmtNum(s.canonical_merchants || 0);
      $("#statOffers").innerHTML =
        state.lang === "he"
          ? `<span class="bidi-ltr">${esc(offers)}</span> הטבות · <span class="bidi-ltr">${esc(merchants)}</span> בתי עסק`
          : `<span class="bidi-ltr">${esc(offers)}</span> offers · <span class="bidi-ltr">${esc(merchants)}</span> merchants`;
      $("#sourcesAlertDot").classList.toggle("hidden", !s.alerts_count);
    } else {
      $("#statOffers").textContent = t("loading_short");
    }

    if (state.walletLoaded && Array.isArray(state.wallet?.club_ids)) {
      $("#statWallet").textContent = fmtWalletPill(state.wallet.club_ids.length);
    } else {
      $("#statWallet").textContent = t("stat_wallet_init");
    }
  }

  async function loadClubsAndWallet() {
    try {
      const wallet = await apiFetch("/api/wallet");
      state.wallet = wallet;
      state.walletLoaded = true;
      state.draftWalletClubs = new Set(wallet.club_ids || []);
      state.draftPreferredCity = wallet.preferred_city || "";
      $("#walletCity").value = state.draftPreferredCity;
      if (wallet.preferred_city && !$("#cityInput").value) {
        $("#cityInput").value = wallet.preferred_city;
      }
      if (!state.clubs.length) {
        const clubs = await apiFetch("/api/clubs");
        state.clubs = clubs;
      }
      updateHeaderStats();
      updateWalletDirtyState();
      renderWalletGrid();
    } catch (err) {
      const msg =
        state.lang === "he"
          ? `לא ניתן לטעון את הארנק: ${err.message}`
          : `Could not load wallet: ${err.message}`;
      showToast(msg, true);
    }
  }

  async function init() {
    applyTheme(state.theme, { persist: false });
    applyLang(state.lang, { persist: false, rerender: false });
    updateHeaderStats();
    updateWalletDirtyState();

    const hash = window.location.hash.replace("#", "");
    if (["compare", "search", "city", "wallet", "sources"].includes(hash)) {
      switchTab(hash);
    }
    await loadSourcesHealth();
    if (state.sourcesHealth?.clubs?.length) {
      state.clubs = state.sourcesHealth.clubs;
    }
    await loadClubsAndWallet();
  }

  init();
})();
