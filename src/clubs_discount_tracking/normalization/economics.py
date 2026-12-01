from __future__ import annotations

from clubs_discount_tracking.models import BenefitType, EffectiveDealScore


def compute_effective_savings(
    *,
    benefit_type: str,
    discount_percent: float | None = None,
    discount_amount_nis: float | None = None,
    original_price_nis: float | None = None,
    club_price_nis: float | None = None,
    min_spend_nis: float | None = None,
    max_discount_nis: float | None = None,
    monthly_cap_nis: float | None = None,
    requires_monthly_card_spend_nis: float | None = None,
    double_discount_allowed: bool | None = None,
    purchase_amount_nis: float | None = None,
    is_stale: bool = False,
    in_user_wallet: bool = True,
) -> EffectiveDealScore:
    """
    Compute exact effective savings (NIS + %) and a normalized ranking score.
    Handles direct coupons, vouchers, 1+1, fixed discounts with min-spend,
    standing billing discounts, and two-hop multi-brand gift cards with caps.
    """
    warnings: list[str] = []
    if is_stale:
        warnings.append("Source data is older than 48h (stale snapshot)")
    if double_discount_allowed is False:
        warnings.append("No double discount (lelo kefel mivtzaim)")
    if requires_monthly_card_spend_nis and requires_monthly_card_spend_nis > 0:
        warnings.append(
            f"Requires {requires_monthly_card_spend_nis:,.0f} NIS monthly card spend"
        )
    if not in_user_wallet:
        warnings.append("Club not in your saved wallet")

    # 1. Check min-spend eligibility if purchase amount is provided
    if (
        purchase_amount_nis is not None
        and min_spend_nis is not None
        and purchase_amount_nis < min_spend_nis
    ):
        return EffectiveDealScore(
            eligible=False,
            ineligible_reason=f"Purchase {purchase_amount_nis:,.0f} NIS is below minimum spend {min_spend_nis:,.0f} NIS",
            effective_discount_percent=0.0,
            estimated_savings_nis=0.0,
            effective_final_price_nis=purchase_amount_nis,
            rank_score=-10.0,
            warnings=warnings,
            explanation=f"Ineligible: requires at least {min_spend_nis:,.0f} NIS spend.",
        )

    eff_pct = 0.0
    savings_nis: float | None = None
    explanation = ""

    # 2. Two-hop gift card / percentage / standing billing / cashback
    if benefit_type in (
        BenefitType.GIFTCARD_LOAD_DISCOUNT,
        BenefitType.PERCENT_DISCOUNT,
        BenefitType.STANDING_BILLING_DISCOUNT,
        BenefitType.CASHBACK,
    ):
        pct = discount_percent or 0.0
        if purchase_amount_nis is not None and purchase_amount_nis > 0:
            applicable_spend = purchase_amount_nis
            cap = monthly_cap_nis or max_discount_nis
            # For multi-brand cards, cap is a load cap (e.g. 1,000 NIS/month spendable)
            if benefit_type == BenefitType.GIFTCARD_LOAD_DISCOUNT and cap and applicable_spend > cap:
                applicable_spend = cap
                warnings.append(f"Discounted load capped at {cap:,.0f} NIS")
            raw_save = applicable_spend * (pct / 100.0)
            if benefit_type != BenefitType.GIFTCARD_LOAD_DISCOUNT and max_discount_nis and raw_save > max_discount_nis:
                raw_save = max_discount_nis
                warnings.append(f"Discount capped at {max_discount_nis:,.0f} NIS")
            savings_nis = round(raw_save, 2)
            eff_pct = round((savings_nis / purchase_amount_nis) * 100.0, 2)
            explanation = (
                f"{pct:.1f}% off -> saves {savings_nis:,.2f} NIS "
                f"({eff_pct:.1f}% effective on {purchase_amount_nis:,.0f} NIS)"
            )
        else:
            eff_pct = round(pct, 2)
            explanation = f"{pct:.1f}% discount ({benefit_type.replace('_', ' ')})"

    # 3. Fixed-value voucher (e.g. 100 NIS voucher for 79 NIS)
    elif benefit_type == BenefitType.VOUCHER and original_price_nis and club_price_nis is not None:
        voucher_save = max(0.0, original_price_nis - club_price_nis)
        voucher_pct = (voucher_save / original_price_nis) * 100.0 if original_price_nis > 0 else 0.0
        if purchase_amount_nis is not None and purchase_amount_nis > 0:
            if purchase_amount_nis >= original_price_nis:
                savings_nis = round(voucher_save, 2)
                eff_pct = round((savings_nis / purchase_amount_nis) * 100.0, 2)
                explanation = (
                    f"{original_price_nis:,.0f} NIS voucher for {club_price_nis:,.0f} NIS -> "
                    f"saves {savings_nis:,.2f} NIS ({eff_pct:.1f}% on {purchase_amount_nis:,.0f} NIS; "
                    f"single voucher)"
                )
            else:
                # Buying a voucher larger than your basket only saves if club_price < basket
                net_save = max(0.0, purchase_amount_nis - club_price_nis)
                savings_nis = round(net_save, 2)
                eff_pct = round((savings_nis / purchase_amount_nis) * 100.0, 2)
                warnings.append(
                    f"Voucher face value ({original_price_nis:,.0f} NIS) exceeds basket ({purchase_amount_nis:,.0f} NIS)"
                )
                explanation = f"Pay {club_price_nis:,.0f} NIS for {original_price_nis:,.0f} NIS voucher -> net {savings_nis:,.2f} NIS saved"
        else:
            savings_nis = round(voucher_save, 2)
            eff_pct = round(voucher_pct, 2)
            explanation = f"{original_price_nis:,.0f} NIS voucher for {club_price_nis:,.0f} NIS ({eff_pct:.1f}% off)"

    # 4. Fixed NIS off
    elif benefit_type == BenefitType.FIXED_AMOUNT_OFF and discount_amount_nis:
        if purchase_amount_nis is not None and purchase_amount_nis > 0:
            savings_nis = round(min(discount_amount_nis, purchase_amount_nis), 2)
            eff_pct = round((savings_nis / purchase_amount_nis) * 100.0, 2)
            explanation = f"{savings_nis:,.2f} NIS off ({eff_pct:.1f}% on {purchase_amount_nis:,.0f} NIS)"
        else:
            savings_nis = round(discount_amount_nis, 2)
            # Estimate effective % using min_spend if known, else heuristic baseline 200 NIS
            denom = min_spend_nis if (min_spend_nis and min_spend_nis > 0) else max(discount_amount_nis * 4, 100.0)
            eff_pct = round(min(90.0, (discount_amount_nis / denom) * 100.0), 2)
            explanation = f"{discount_amount_nis:,.0f} NIS off" + (
                f" (min spend {min_spend_nis:,.0f} NIS)" if min_spend_nis else ""
            )

    # 5. 1+1 / BOGO
    elif benefit_type == BenefitType.BOGO_1_PLUS_1:
        eff_pct = discount_percent or 50.0
        warnings.append("1+1 requires buying 2 eligible items/tickets")
        if purchase_amount_nis is not None and purchase_amount_nis > 0:
            savings_nis = round(purchase_amount_nis * (eff_pct / 100.0), 2)
        explanation = "1+1 offer (~50% effective when buying 2 items)"

    # 6. Fixed price (no original price known)
    elif benefit_type == BenefitType.FIXED_PRICE and club_price_nis is not None:
        eff_pct = discount_percent or 10.0  # conservative default so explicit %/vouchers rank higher
        explanation = f"Club price: {club_price_nis:,.0f} NIS"

    # 7. Free perk
    elif benefit_type == BenefitType.FREE_PERK:
        eff_pct = 100.0
        explanation = "Complimentary club perk (0 NIS)"

    else:
        eff_pct = discount_percent or 0.0
        explanation = "Club benefit (check terms for exact discount)"

    final_price = (
        round(max(0.0, purchase_amount_nis - savings_nis), 2)
        if (purchase_amount_nis is not None and savings_nis is not None)
        else club_price_nis
    )

    # Compute transparent ranking score (higher = better)
    rank = eff_pct
    if purchase_amount_nis is not None and savings_nis is not None:
        # Primarily sort by effective % (which is monotonic with NIS saved for a fixed basket)
        rank = eff_pct
    if benefit_type == BenefitType.BOGO_1_PLUS_1:
        # Slight tie-break discount vs unconditional 50% off
        rank -= 2.0
    if benefit_type == BenefitType.CASHBACK:
        # Cashback slightly less liquid than instant discount
        rank -= 1.0
    if double_discount_allowed is False:
        rank -= 1.5
    if requires_monthly_card_spend_nis and requires_monthly_card_spend_nis > 0:
        rank -= 2.0
    if is_stale:
        rank -= 5.0
    if not in_user_wallet:
        rank -= 15.0

    return EffectiveDealScore(
        eligible=True,
        effective_discount_percent=round(eff_pct, 2),
        estimated_savings_nis=savings_nis,
        effective_final_price_nis=final_price,
        rank_score=round(rank, 3),
        warnings=warnings,
        explanation=explanation,
    )
