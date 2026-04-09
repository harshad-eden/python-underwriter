"""
All premium calculation logic lives here.
This is the Python equivalent of premium-calculation-service.ts (adjustment page logic).

Adjustment page constants — taxes/VAT/fund deposit are NOT applied here:
  Fund Amount     = 70% of adjusted would-be premium   (not 50% — that is summary-page fund deposit)
  Admin Fee       = KES 1,500 × total actual people     (principal + dependents, not group count)
  VAT             = 0 on adjustment page                (added on summary page)
  PHCF            = 0 on adjustment page                (added on summary page)
  Training Levy   = 0 on adjustment page                (added on summary page)
  Stamp Duty      = 0 on adjustment page                (added once on summary page)

Loading factor application:
  Insured    — PARALLEL: both age and provider adjustments applied to the same base total
  Fund-Managed — SEQUENTIAL: age applied first, provider applied to the age-adjusted amount
"""

from app.schemas.calculate import (
    CalculateResponse,
    BenefitInput,
    LoadingFactorsInput,
    DiscountInput,
    ExcessOfLossInput,
    InsuredSummary,
    FundManagedSummary,
    FundManagedBenefitDetail,
    ExcessOfLossSummary,
)
from typing import Optional
from app.services.excess_of_loss import calculate_family_count, get_xol_rate

# --- Adjustment page constants ---
FUND_AMOUNT_RATE = 0.70         # 70% — fund amount shown on adjustment page
ADMIN_FEE_PER_PERSON = 1500     # KES per actual person (principal + dependents)
FUND_MANAGED_XOL_RATE = 0.70    # same adjustment-page multiplier used by the legacy UI
# VAT, PHCF, training levy, stamp duty, and the 50% fund deposit are applied on the summary page


def _total_people_count(member_counts: dict[str, int]) -> int:
    """
    Actual number of people (principal + dependents), not number of family groups.

    Examples:
      {"M": 10, "M+1": 5, "M+2": 3}
      → 10×1 + 5×2 + 3×3 = 10 + 10 + 9 = 29 people
    """
    total = 0
    for member_type, count in member_counts.items():
        if "+" in member_type:
            dependents = int(member_type.split("+")[1].strip())
            people_per_group = 1 + dependents
        else:
            people_per_group = 1
        total += count * people_per_group
    return total


def _get_rate_for_member_type(rate_card_item: dict, member_type: str) -> float:
    """
    Maps member type string (e.g. 'M+2') to the rate card field (e.g. 'm2').
    Rate card fields: m, m1, m2, m3, m4, m5, m6, m7, m8, m9, m10
    """
    key = member_type.replace("+", "").replace(" ", "").lower()  # "M+2" → "m2"
    return float(rate_card_item.get(key, 0) or 0)


def _calculate_base_premium(
    benefit: BenefitInput,
    member_counts: dict[str, int],
    rate_card: dict,
) -> float:
    """
    Base premium = sum over all member types of (rate × count).
    Looks up the matching rate card entry by cover_limit.
    Same formula for both Insured and Fund-Managed.
    """
    benefit_category = benefit.type.capitalize()  # "inpatient" → "Inpatient"
    category_rates: list[dict] = rate_card.get(benefit_category, [])

    matching_row = next(
        (row for row in category_rates if str(row.get("cover_limit")) == str(benefit.cover_limit)),
        None,
    )

    if not matching_row:
        return 0.0

    total = 0.0
    for member_type, count in member_counts.items():
        rate = _get_rate_for_member_type(matching_row, member_type)
        total += rate * count

    return total


def _apply_insured_loading(
    base_premium: float,
    loading_factors: Optional[LoadingFactorsInput],
) -> tuple[float, float]:
    """
    Insured loading — PARALLEL.
    Both age and provider adjustments are applied to the same base total.
    Returns (age_adjustment_amount, service_provider_adjustment_amount).
    """
    if not loading_factors:
        return 0.0, 0.0

    age_adj = 0.0
    sp_adj = 0.0

    if loading_factors.age_distribution and loading_factors.age_distribution.enabled:
        factor = loading_factors.age_distribution.factor or 1.0
        age_adj = base_premium * (factor - 1)

    if loading_factors.service_providers and loading_factors.service_providers.enabled:
        factor = loading_factors.service_providers.factor or 1.0
        sp_adj = base_premium * (factor - 1)

    return age_adj, sp_adj


def _apply_fund_managed_loading(
    would_be_premium: float,
    loading_factors: Optional[LoadingFactorsInput],
) -> float:
    """
    Fund-managed loading — SEQUENTIAL.
    Age is applied first, then provider is applied to the already-age-adjusted amount.
    Returns the adjusted would-be premium.
    """
    adjusted = would_be_premium

    if not loading_factors:
        return adjusted

    if loading_factors.age_distribution and loading_factors.age_distribution.enabled:
        factor = loading_factors.age_distribution.factor or 1.0
        adjusted += would_be_premium * (factor - 1)

    if loading_factors.service_providers and loading_factors.service_providers.enabled:
        factor = loading_factors.service_providers.factor or 1.0
        adjusted += adjusted * (factor - 1)  # applied to age-adjusted, not original

    return adjusted


def _apply_discount(amount: float, discount: Optional[DiscountInput]) -> float:
    """Returns the discount amount to subtract."""
    if not discount or discount.value == 0:
        return 0.0
    if discount.type == "percentage":
        return amount * (discount.value / 100)
    return float(discount.value)  # flat value


def _extract_inpatient_limit(benefits: list[BenefitInput]) -> Optional[float]:
    inpatient = next(
        (
            benefit
            for benefit in benefits
            if benefit.enabled and (benefit.type or "").lower() == "inpatient"
        ),
        None,
    )
    if not inpatient or inpatient.cover_limit in (None, ""):
        return None
    try:
        return float(inpatient.cover_limit)
    except (TypeError, ValueError):
        return None


def _calculate_xol_premium(
    benefits: list[BenefitInput],
    member_counts: dict[str, int],
    excess_of_loss: Optional[ExcessOfLossInput],
) -> Optional[ExcessOfLossSummary]:
    if not excess_of_loss or not excess_of_loss.enabled:
        return None

    attachment_point = excess_of_loss.attachment_point
    limit_of_liability = excess_of_loss.limit_of_liability
    if attachment_point is None or limit_of_liability is None:
        return None

    rate = get_xol_rate(attachment_point, limit_of_liability)
    if rate is None:
        return None

    inpatient_limit = _extract_inpatient_limit(benefits)
    if inpatient_limit is not None and float(attachment_point) < inpatient_limit:
        return None

    family_count = calculate_family_count(member_counts)
    scheme = excess_of_loss.scheme or "Insured"
    scheme_normalized = scheme.strip().lower()

    premium = (rate / 100) * float(limit_of_liability) * family_count
    if scheme_normalized == "fund-managed":
        premium *= FUND_MANAGED_XOL_RATE

    return ExcessOfLossSummary(
        scheme="Fund-Managed" if scheme_normalized == "fund-managed" else "Insured",
        attachment_point=float(attachment_point),
        limit_of_liability=float(limit_of_liability),
        rate=float(rate),
        number_of_families=int(family_count),
        premium=float(premium),
        total_xol_premium=float(premium),
    )


def calculate_premiums(
    benefits: list[BenefitInput],
    member_counts: dict[str, int],
    rate_card: dict,
    loading_factors: Optional[LoadingFactorsInput] = None,
    discount: Optional[DiscountInput] = None,
    excess_of_loss: Optional[ExcessOfLossInput] = None,
) -> CalculateResponse:
    """
    Main calculation function called by the /calculate endpoint.
    Produces the numbers shown on the adjustment page.
    """
    total_people = _total_people_count(member_counts)

    insured_per_benefit: dict[str, float] = {}
    fund_managed_per_benefit: dict[str, float] = {}
    fund_managed_per_benefit_detail: dict[str, FundManagedBenefitDetail] = {}

    insured_base = 0.0
    total_fund_amount = 0.0
    total_fund_admin_fee = 0.0

    for benefit in benefits:
        if not benefit.enabled:
            continue

        base = _calculate_base_premium(benefit, member_counts, rate_card)

        if benefit.scheme == "Insured":
            insured_per_benefit[benefit.type] = base
            insured_base += base

        else:  # Fund-Managed — sequential loading, 70% fund amount, no VAT
            fund_managed_per_benefit[benefit.type] = base

            adjusted_would_be = _apply_fund_managed_loading(base, loading_factors)
            fund_amount = adjusted_would_be * FUND_AMOUNT_RATE
            administration_fee = total_people * ADMIN_FEE_PER_PERSON
            vat = 0.0
            fund_management_fee = administration_fee
            total_cost = fund_management_fee

            fund_managed_per_benefit_detail[benefit.type] = FundManagedBenefitDetail(
                would_be_premium=base,
                adjusted_would_be_premium=adjusted_would_be,
                fund_amount=fund_amount,
                admin_fee_per_member_rate=ADMIN_FEE_PER_PERSON,
                administration_fee=administration_fee,
                vat=vat,
                fund_management_fee=fund_management_fee,
                total_cost=total_cost,
            )
            total_fund_amount += fund_amount
            total_fund_admin_fee += administration_fee

    # --- Insured: parallel loading, then discount ---
    age_adj, sp_adj = _apply_insured_loading(insured_base, loading_factors)
    total_adjustments = age_adj + sp_adj
    adjusted_premium = insured_base + total_adjustments
    discount_amount = _apply_discount(adjusted_premium, discount)
    insured_grand_total = adjusted_premium - discount_amount

    # --- Fund-Managed: admin fee only applies when there is at least one fund-managed benefit ---
    has_fund_managed_benefits = len(fund_managed_per_benefit_detail) > 0
    admin_fee = total_fund_admin_fee if has_fund_managed_benefits else 0.0
    vat = 0.0  # VAT is added on the summary page, not here
    fund_managed_total = total_fund_amount + admin_fee if has_fund_managed_benefits else 0.0

    xol_summary = _calculate_xol_premium(benefits, member_counts, excess_of_loss)
    xol_total = xol_summary.total_xol_premium if xol_summary else 0.0

    grand_total = insured_grand_total + fund_managed_total + xol_total

    return CalculateResponse(
        insured=InsuredSummary(
            per_benefit=insured_per_benefit,
            base_premium=insured_base,
            age_adjustment=age_adj,
            service_provider_adjustment=sp_adj,
            adjustments=total_adjustments,
            adjusted_premium=adjusted_premium,
            discount=discount_amount,
            grand_total=insured_grand_total,
        ),
        fund_managed=FundManagedSummary(
            per_benefit=fund_managed_per_benefit,
            per_benefit_detail=fund_managed_per_benefit_detail,
            fund_amount=total_fund_amount,
            admin_fee=admin_fee,
            vat=vat,
            total=fund_managed_total,
        ),
        excess_of_loss=xol_summary,
        grand_total_premium=grand_total,
    )
