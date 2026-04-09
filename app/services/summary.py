from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.models.quote_session import (
    MemberDistribution,
    Quote,
    QuoteSession,
    SessionBenefit,
    SessionResult,
)

SUPPORTED_BENEFITS = ("inpatient", "outpatient", "dental", "optical", "maternity")

ADMIN_FEE_PER_PERSON = 1500
VAT_PERCENTAGE = 0.16
PHCF_PERCENTAGE = 0.0025
TRAINING_LEVY_PERCENTAGE = 0.002
STAMP_DUTY = 40
FUND_DEPOSIT_PERCENTAGE = 0.5

PROPOSAL_TERMS_AND_CONDITIONS = [
    "The proposal is valid for 90 days from the date issued.",
    "The premium payment is due before policy activation.",
    "The policy is subject to Kenya's Insurance Regulatory Authority (IRA) guidelines.",
    "Pre-existing conditions coverage is subject to underwriting terms.",
    "Claims are processed within 14 days upon submission of all required documents.",
]

PROPOSAL_PREPARED_BY = {
    "name": "Kevin Ochieng",
    "position": "Chief Underwriter",
    "company": "Eden Care Medical",
    "phone": "+254 768 908 789",
}

PROPOSAL_PAYMENT_TERMS = (
    "50% payable upon acceptance to activate the scheme. "
    "The remaining balance will be paid on a scheduled basis depending on utilisation (claims)."
)


def _normalize_benefit_key(value: str) -> str:
    return (value or "").strip().lower().replace(" ", "-").replace("_", "-")


def _normalize_category_key(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized.endswith("ies"):
        return f"{normalized[:-3]}y"
    if normalized.endswith("s") and not normalized.endswith("ss"):
        return normalized[:-1]
    return normalized


def _coerce_string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    if value in (None, ""):
        return []
    return [str(value)]


def _available_limits(rate_card: dict[str, Any], benefit_key: str) -> list[str]:
    entries = rate_card.get(benefit_key.capitalize(), [])
    limits: list[str] = []

    for entry in entries:
        cover_limit = entry.get("cover_limit")
        if cover_limit is None:
            continue
        limits.append(str(cover_limit))

    return limits


def _product_benefits_for_category(
    product: dict[str, Any],
    benefit_key: str,
) -> list[dict[str, Any]]:
    benefit_category = _normalize_benefit_key(benefit_key)
    category_aliases = {
        benefit_category,
        benefit_category.replace("-", ""),
    }

    return [
        item
        for item in (product.get("product_benefits") or [])
        if _normalize_benefit_key(item.get("benefit_category_code")) in category_aliases
    ]


def _build_benefits_lookup(benefits: list[SessionBenefit]) -> dict[str, dict[str, dict[str, Any]]]:
    benefits_by_category: dict[str, dict[str, dict[str, Any]]] = {}

    for benefit in benefits:
        benefits_by_category.setdefault(benefit.category, {})
        benefits_by_category[benefit.category][benefit.benefit_type] = {
            "is_enabled": benefit.is_enabled,
            "cover_limit": benefit.cover_limit,
            "scheme": benefit.scheme,
        }

    return benefits_by_category


def build_product_context(product: dict[str, Any]) -> dict[str, Any]:
    return {
        "product_id": product.get("product_id"),
        "product_name": product.get("product_name"),
        "product_code": product.get("product_code"),
        "currency_code": product.get("currency_code"),
        "allow_excess_of_loss": bool(product.get("allow_excess_of_loss")),
        "maximum_allowed_discount": product.get("maximum_allowed_discount") or 0,
        "product_rate_factors": product.get("product_rate_factors") or {},
    }


def build_organized_benefits(
    business_result: dict[str, Any],
    product: dict[str, Any],
    rate_card: dict[str, Any],
    stored_benefits: dict[str, dict[str, dict[str, Any]]],
    member_distribution: list[dict[str, Any]],
) -> dict[str, Any]:
    sales_categories = {
        _normalize_category_key(item.get("scheme_category")): item
        for item in (business_result.get("benefits_limits_and_aggregation") or [])
        if item.get("scheme_category")
    }
    stored_benefits_lookup: dict[str, dict[str, dict[str, Any]]] = {}
    for category_name, category_benefits in stored_benefits.items():
        stored_benefits_lookup[_normalize_category_key(category_name)] = category_benefits

    categories_in_scope = [
        item["category"] for item in member_distribution if item.get("category")
    ]

    for category_name in sales_categories.values():
        raw_name = category_name.get("scheme_category")
        if raw_name and raw_name not in categories_in_scope:
            categories_in_scope.append(raw_name)

    organized: dict[str, dict[str, Any]] = {}

    for category_name in categories_in_scope:
        sales_category = sales_categories.get(_normalize_category_key(category_name), {})
        sales_benefits = {
            _normalize_benefit_key(item.get("benefit_name")): item
            for item in (sales_category.get("benefits") or [])
            if _normalize_benefit_key(item.get("benefit_name")) in SUPPORTED_BENEFITS
        }
        category_benefits = stored_benefits.get(
            category_name,
            stored_benefits_lookup.get(_normalize_category_key(category_name), {}),
        )
        benefit_keys = sorted(set(sales_benefits) | set(category_benefits))

        organized[category_name] = {
            "categoryMetadata": {
                "copay": sales_category.get("copay") or 0,
                "serviceProviderAccess": _coerce_string_list(
                    sales_category.get("service_provider_access")
                ),
            },
            "benefits": {},
        }

        for benefit_key in benefit_keys:
            if benefit_key not in SUPPORTED_BENEFITS:
                continue

            sales_benefit = sales_benefits.get(benefit_key, {})
            stored_benefit = category_benefits.get(benefit_key, {})

            organized[category_name]["benefits"][benefit_key] = {
                "isEnabled": stored_benefit.get("is_enabled", bool(sales_benefit)),
                "coverLimit": stored_benefit.get("cover_limit")
                or str(sales_benefit.get("benefit_limit") or ""),
                "scheme": stored_benefit.get("scheme") or "Insured",
                "aggregationLevel": sales_benefit.get("aggregation_level")
                or product.get("aggregation_level_code")
                or "Shared",
                "copay": sales_category.get("copay") or 0,
                "serviceProvider": _coerce_string_list(
                    sales_category.get("service_provider_access")
                ),
                "availableLimits": _available_limits(rate_card, benefit_key),
                # Keep the raw product-benefit array so Sales submission can
                # mirror the old frontend transformer byte-for-byte in structure.
                "benefits": _product_benefits_for_category(product, benefit_key),
            }

    return organized


def _format_currency(amount: float, currency_code: str) -> str:
    return f"{currency_code} {amount:,.2f}"


def _parse_formatted_amount(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return float("".join(ch for ch in value if ch.isdigit() or ch in ".-"))
    except ValueError:
        return 0.0


def _format_limit_display(amount: float, currency_code: str) -> str:
    return f"Amount: {_format_currency(amount, currency_code)}"


def _build_copay_text(copay: Any, currency_code: str) -> str:
    if isinstance(copay, str) and "%" in copay:
        return (
            f"{copay} copay on outpatient, dental, and optical services. "
            "Inpatient and maternity are fully covered."
        )
    if isinstance(copay, (int, float)) and float(copay) > 0:
        return (
            f"{currency_code} {float(copay):,.0f} copay on outpatient, dental, and optical services. "
            "Inpatient and maternity are fully covered."
        )
    return (
        "No copay on outpatient, dental, and optical services. "
        "Inpatient and maternity are fully covered."
    )


def _calculate_total_people(group_summary: dict[str, int]) -> int:
    total = 0
    for member_type, count in (group_summary or {}).items():
        people_per_group = 1
        if "+" in member_type:
            try:
                people_per_group = 1 + int(member_type.split("+", 1)[1].strip())
            except ValueError:
                people_per_group = 1
        total += int(count or 0) * people_per_group
    return total


def _calculate_member_counts_from_distribution(
    distributions: list[dict[str, Any]],
) -> dict[str, int]:
    employees = 0
    dependents = 0

    for distribution in distributions:
        for member_type, count in (distribution.get("group_summary") or {}).items():
            count_value = int(count or 0)
            employees += count_value

            if "+" in member_type:
                try:
                    dependents_per_group = int(member_type.split("+", 1)[1].strip())
                except ValueError:
                    dependents_per_group = 0
                dependents += count_value * dependents_per_group

    return {
        "employees": employees,
        "dependents": dependents,
        "totalMembers": employees + dependents,
    }


def _build_member_distribution_rows(
    group_summary: dict[str, int],
    rate_card_row: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    for member_type, count in (group_summary or {}).items():
        rate_key = member_type.lower().replace("+", "")
        rate = float((rate_card_row or {}).get(rate_key, 0) or 0)
        count_value = int(count or 0)
        rows.append(
            {
                "category": member_type,
                "count": count_value,
                "rate": rate,
                "totalPremium": rate * count_value,
            }
        )

    return rows


def _get_rate_card_row(
    rate_card: dict[str, list[dict[str, Any]]],
    benefit_key: str,
    cover_limit: str | int | float | None,
) -> dict[str, Any] | None:
    benefit_category = benefit_key[:1].upper() + benefit_key[1:]

    for item in rate_card.get(benefit_category, []):
        if str(item.get("cover_limit")) == str(cover_limit or ""):
            return item
    return None


def _build_summary_data(
    results: list[SessionResult],
    organized_benefits: dict[str, Any],
    rate_card: dict[str, list[dict[str, Any]]],
    member_distribution: list[dict[str, Any]],
) -> dict[str, Any]:
    group_summary_by_category = {
        distribution["category"]: distribution.get("group_summary") or {}
        for distribution in member_distribution
    }

    summary_data: dict[str, Any] = {}

    for result in results:
        breakdown = result.premium_breakdown or {}
        if not breakdown:
            continue

        category_name = result.category
        category_benefits = (
            organized_benefits.get(category_name, {}).get("benefits") or {}
        )
        group_summary = group_summary_by_category.get(category_name, {})
        total_members = _calculate_total_people(group_summary)

        discount = result.discount or {"type": "value", "value": 0}
        discount_type = "percent" if discount.get("type") == "percentage" else "value"

        insured_per_benefit = (breakdown.get("insured") or {}).get("per_benefit") or {}
        fund_managed_detail = (
            (breakdown.get("fund_managed") or {}).get("per_benefit_detail") or {}
        )

        insured_benefits: list[dict[str, Any]] = []
        for benefit_key, base_premium in insured_per_benefit.items():
            benefit_config = category_benefits.get(benefit_key) or {}
            rate_card_row = _get_rate_card_row(
                rate_card,
                benefit_key,
                benefit_config.get("coverLimit"),
            )
            insured_benefits.append(
                {
                    "benefit": benefit_key,
                    "coverLimit": float(benefit_config.get("coverLimit") or 0),
                    "scheme": "Insured",
                    "basePremium": float(base_premium or 0),
                    "memberDistribution": _build_member_distribution_rows(
                        group_summary,
                        rate_card_row,
                    ),
                }
            )

        fund_managed_benefits: list[dict[str, Any]] = []
        for benefit_key, detail in fund_managed_detail.items():
            benefit_config = category_benefits.get(benefit_key) or {}
            rate_card_row = _get_rate_card_row(
                rate_card,
                benefit_key,
                benefit_config.get("coverLimit"),
            )
            fund_managed_benefits.append(
                {
                    "benefit": benefit_key,
                    "coverLimit": float(benefit_config.get("coverLimit") or 0),
                    "scheme": "Fund-Managed",
                    "memberDistribution": _build_member_distribution_rows(
                        group_summary,
                        rate_card_row,
                    ),
                    "wouldBePremium": float(detail.get("would_be_premium") or 0),
                    "fundDeposit": float(detail.get("fund_amount") or 0),
                    "totalMembers": total_members,
                }
            )

        xol_breakdown = breakdown.get("excess_of_loss") or {}
        eol_summary: list[dict[str, Any]] = []
        total_xol_premium = float(xol_breakdown.get("total_xol_premium") or 0)
        if total_xol_premium > 0:
            eol_summary.append(
                {
                    "benefitKey": "excess-of-loss",
                    "scheme": xol_breakdown.get("scheme") or "Insured",
                    "premium": total_xol_premium,
                }
            )

        summary_data[category_name] = {
            "insuredBenefits": insured_benefits,
            "fundManagedBenefits": fund_managed_benefits,
            "premiumSummary": {
                "insuredBaseTotal": float(
                    (breakdown.get("insured") or {}).get("base_premium") or 0
                ),
                "insuredAdjustedTotal": float(
                    (breakdown.get("insured") or {}).get("adjusted_premium") or 0
                ),
                "insuredAdjustedTotalAfterDiscount": float(
                    (breakdown.get("insured") or {}).get("grand_total") or 0
                ),
                "fundWouldBeTotal": sum(
                    float((item or {}).get("would_be_premium") or 0)
                    for item in fund_managed_detail.values()
                ),
                "fundAdjustedWouldBeTotal": sum(
                    float((item or {}).get("adjusted_would_be_premium") or 0)
                    for item in fund_managed_detail.values()
                ),
                "fundDepositTotal": float(
                    (breakdown.get("fund_managed") or {}).get("fund_amount") or 0
                ),
            },
            "discount": {
                "type": discount_type,
                "amount": float(discount.get("value") or 0),
            },
            "eolSummary": eol_summary,
            "universalAdjustments": {
                "ageDistribution": float(
                    (breakdown.get("insured") or {}).get("age_adjustment") or 0
                ),
                "serviceProviders": float(
                    (breakdown.get("insured") or {}).get("service_provider_adjustment")
                    or 0
                ),
                "total": float(
                    (breakdown.get("insured") or {}).get("adjustments") or 0
                ),
            },
        }

    return summary_data


def _build_financials(
    summary_data: dict[str, Any],
    currency_code: str,
) -> tuple[dict[str, Any], dict[str, Any], float]:
    categories: dict[str, Any] = {}
    combined_insured = {
        "base_premium": 0.0,
        "adjustments": 0.0,
        "discount": 0.0,
        "net_premium": 0.0,
        "phcf": 0.0,
        "training_levy": 0.0,
        "total": 0.0,
        "xol": {"premium": 0.0, "phcf": 0.0, "training_levy": 0.0, "total": 0.0},
    }
    combined_fund = {
        "fund_amount": 0.0,
        "admin_fee": 0.0,
        "vat": 0.0,
        "fund_amount_after_tax": 0.0,
        "fund_deposit": 0.0,
        "xol": {
            "premium": 0.0,
            "admin_fee": 0.0,
            "vat": 0.0,
            "fund_amount_after_tax": 0.0,
            "fund_deposit": 0.0,
        },
    }
    category_totals: dict[str, Any] = {}
    insured_including_xol = 0.0
    fund_managed_including_xol = 0.0

    for category_name, data in summary_data.items():
        base_premium = float(data.get("premiumSummary", {}).get("insuredBaseTotal") or 0)
        adjustments = float(data.get("universalAdjustments", {}).get("total") or 0)
        discount_config = data.get("discount") or {}
        discount_amount = float(discount_config.get("amount") or 0)
        if discount_config.get("type") == "percent":
            discount_amount = ((base_premium + adjustments) * discount_amount) / 100

        net_premium = max(0.0, base_premium + adjustments - discount_amount)
        phcf = net_premium * PHCF_PERCENTAGE
        training_levy = net_premium * TRAINING_LEVY_PERCENTAGE
        insured_total = net_premium + phcf + training_levy

        insured_xol_premium = sum(
            float(item.get("premium") or 0)
            for item in (data.get("eolSummary") or [])
            if (item.get("scheme") or "").lower() == "insured"
        )
        insured_xol_phcf = insured_xol_premium * PHCF_PERCENTAGE if insured_xol_premium > 0 else 0.0
        insured_xol_training = (
            insured_xol_premium * TRAINING_LEVY_PERCENTAGE if insured_xol_premium > 0 else 0.0
        )
        insured_xol_total = (
            insured_xol_premium + insured_xol_phcf + insured_xol_training
            if insured_xol_premium > 0
            else 0.0
        )

        fund_amount = float(data.get("premiumSummary", {}).get("fundDepositTotal") or 0)
        total_members = int((data.get("fundManagedBenefits") or [{}])[0].get("totalMembers") or 0)
        admin_fee = total_members * ADMIN_FEE_PER_PERSON if data.get("fundManagedBenefits") else 0.0
        vat = admin_fee * VAT_PERCENTAGE if data.get("fundManagedBenefits") else 0.0
        fund_amount_after_tax = fund_amount + admin_fee + vat
        fund_deposit = fund_amount_after_tax * FUND_DEPOSIT_PERCENTAGE

        fund_xol_premium = sum(
            float(item.get("premium") or 0)
            for item in (data.get("eolSummary") or [])
            if (item.get("scheme") or "").lower() == "fund-managed"
        )
        xol_admin_fee = total_members * ADMIN_FEE_PER_PERSON if fund_xol_premium > 0 else 0.0
        xol_vat = xol_admin_fee * VAT_PERCENTAGE if fund_xol_premium > 0 else 0.0
        xol_fund_amount_after_tax = (
            fund_xol_premium + xol_admin_fee + xol_vat if fund_xol_premium > 0 else 0.0
        )
        xol_fund_deposit = (
            xol_fund_amount_after_tax * FUND_DEPOSIT_PERCENTAGE if fund_xol_premium > 0 else 0.0
        )

        insured_total_with_xol = insured_total + insured_xol_total
        fund_total_with_xol = fund_deposit + xol_fund_deposit
        category_total = insured_total_with_xol + fund_total_with_xol

        category_totals[category_name] = {
            "insuredTotal": insured_total_with_xol,
            "fundManagedTotal": fund_total_with_xol,
            "categoryTotal": category_total,
        }

        categories[category_name] = {
            "insured": {
                "base_premium": _format_currency(base_premium, currency_code),
                "adjustments": _format_currency(adjustments, currency_code),
                "discount": _format_currency(discount_amount, currency_code),
                "net_premium": _format_currency(net_premium, currency_code),
                "phcf": _format_currency(phcf, currency_code),
                "training_levy": _format_currency(training_levy, currency_code),
                "total": _format_currency(insured_total, currency_code),
                "xol": {
                    "premium": _format_currency(insured_xol_premium, currency_code),
                    "phcf": _format_currency(insured_xol_phcf, currency_code),
                    "training_levy": _format_currency(insured_xol_training, currency_code),
                    "total": _format_currency(insured_xol_total, currency_code),
                },
            },
            "fund_managed": {
                "fund_amount": _format_currency(fund_amount, currency_code),
                "admin_fee": _format_currency(admin_fee, currency_code),
                "vat": _format_currency(vat, currency_code),
                "fund_amount_after_tax": _format_currency(
                    fund_amount_after_tax, currency_code
                ),
                "fund_deposit": _format_currency(fund_deposit, currency_code),
                "xol": {
                    "premium": _format_currency(fund_xol_premium, currency_code),
                    "admin_fee": _format_currency(xol_admin_fee, currency_code),
                    "vat": _format_currency(xol_vat, currency_code),
                    "fund_amount_after_tax": _format_currency(
                        xol_fund_amount_after_tax, currency_code
                    ),
                    "fund_deposit": _format_currency(xol_fund_deposit, currency_code),
                },
            },
            "totals": {
                "insured_including_xol": _format_currency(
                    insured_total_with_xol, currency_code
                ),
                "fund_managed_including_xol": _format_currency(
                    fund_total_with_xol, currency_code
                ),
                "category_total": _format_currency(category_total, currency_code),
            },
        }

        combined_insured["base_premium"] += base_premium
        combined_insured["adjustments"] += adjustments
        combined_insured["discount"] += discount_amount
        combined_insured["net_premium"] += net_premium
        combined_insured["phcf"] += phcf
        combined_insured["training_levy"] += training_levy
        combined_insured["total"] += insured_total
        combined_insured["xol"]["premium"] += insured_xol_premium
        combined_insured["xol"]["phcf"] += insured_xol_phcf
        combined_insured["xol"]["training_levy"] += insured_xol_training
        combined_insured["xol"]["total"] += insured_xol_total

        combined_fund["fund_amount"] += fund_amount
        combined_fund["admin_fee"] += admin_fee
        combined_fund["vat"] += vat
        combined_fund["fund_amount_after_tax"] += fund_amount_after_tax
        combined_fund["fund_deposit"] += fund_deposit
        combined_fund["xol"]["premium"] += fund_xol_premium
        combined_fund["xol"]["admin_fee"] += xol_admin_fee
        combined_fund["xol"]["vat"] += xol_vat
        combined_fund["xol"]["fund_amount_after_tax"] += xol_fund_amount_after_tax
        combined_fund["xol"]["fund_deposit"] += xol_fund_deposit

        insured_including_xol += insured_total_with_xol
        fund_managed_including_xol += fund_total_with_xol

    grand_total = insured_including_xol + fund_managed_including_xol
    grand_total_after_stamp_duty = grand_total + STAMP_DUTY

    financials = {
        "categories": categories,
        "combined": {
            "insured": {
                "base_premium": _format_currency(
                    combined_insured["base_premium"], currency_code
                ),
                "adjustments": _format_currency(
                    combined_insured["adjustments"], currency_code
                ),
                "discount": _format_currency(
                    combined_insured["discount"], currency_code
                ),
                "net_premium": _format_currency(
                    combined_insured["net_premium"], currency_code
                ),
                "phcf": _format_currency(combined_insured["phcf"], currency_code),
                "training_levy": _format_currency(
                    combined_insured["training_levy"], currency_code
                ),
                "total": _format_currency(combined_insured["total"], currency_code),
                "xol": {
                    "premium": _format_currency(
                        combined_insured["xol"]["premium"], currency_code
                    ),
                    "phcf": _format_currency(
                        combined_insured["xol"]["phcf"], currency_code
                    ),
                    "training_levy": _format_currency(
                        combined_insured["xol"]["training_levy"], currency_code
                    ),
                    "total": _format_currency(
                        combined_insured["xol"]["total"], currency_code
                    ),
                },
            },
            "fund_managed": {
                "fund_amount": _format_currency(
                    combined_fund["fund_amount"], currency_code
                ),
                "admin_fee": _format_currency(combined_fund["admin_fee"], currency_code),
                "vat": _format_currency(combined_fund["vat"], currency_code),
                "fund_amount_after_tax": _format_currency(
                    combined_fund["fund_amount_after_tax"], currency_code
                ),
                "fund_deposit": _format_currency(
                    combined_fund["fund_deposit"], currency_code
                ),
                "xol": {
                    "premium": _format_currency(
                        combined_fund["xol"]["premium"], currency_code
                    ),
                    "admin_fee": _format_currency(
                        combined_fund["xol"]["admin_fee"], currency_code
                    ),
                    "vat": _format_currency(
                        combined_fund["xol"]["vat"], currency_code
                    ),
                    "fund_amount_after_tax": _format_currency(
                        combined_fund["xol"]["fund_amount_after_tax"], currency_code
                    ),
                    "fund_deposit": _format_currency(
                        combined_fund["xol"]["fund_deposit"], currency_code
                    ),
                },
            },
            "totals": {
                "insured_including_xol": _format_currency(
                    insured_including_xol, currency_code
                ),
                "fund_managed_including_xol": _format_currency(
                    fund_managed_including_xol, currency_code
                ),
                "grand_total": _format_currency(grand_total, currency_code),
                "grand_total_after_stamp_duty": _format_currency(
                    grand_total_after_stamp_duty, currency_code
                ),
            },
        },
        "totals": {
            "grand_total": _format_currency(grand_total, currency_code),
            "grand_total_after_stamp_duty": _format_currency(
                grand_total_after_stamp_duty, currency_code
            ),
        },
    }

    return financials, category_totals, grand_total_after_stamp_duty


def _build_financial_breakdown(
    financial_categories: dict[str, Any],
    section: str,
    field: str,
    *,
    is_xol: bool = False,
) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []

    for category_name, category_data in financial_categories.items():
        section_data = category_data.get(section) or {}
        value = (section_data.get("xol") or {}).get(field) if is_xol else section_data.get(field)
        if _parse_formatted_amount(value) <= 0:
            continue
        entries.append({"label": category_name, "amount": value})

    return entries


def _build_financial_proposal(
    business_name: str | None,
    currency_code: str,
    organized_benefits: dict[str, Any],
    summary_data: dict[str, Any],
    member_counts: dict[str, int],
    financials: dict[str, Any],
) -> dict[str, Any]:
    proposal_date = datetime.now(timezone.utc)
    year = str(proposal_date.year)
    display_name = business_name or "Client"
    combined_financials = financials.get("combined") or {}
    financial_categories = financials.get("categories") or {}

    coverage_details: list[dict[str, Any]] = []
    for category_name, category_summary in summary_data.items():
        category_metadata = (organized_benefits.get(category_name) or {}).get("categoryMetadata") or {}
        insured_benefits = [
            {
                "benefit": benefit.get("benefit"),
                "funding_arrangement": benefit.get("scheme"),
                "limit": _format_limit_display(float(benefit.get("coverLimit") or 0), currency_code),
            }
            for benefit in category_summary.get("insuredBenefits") or []
        ]
        fund_managed_benefits = [
            {
                "benefit": benefit.get("benefit"),
                "funding_arrangement": benefit.get("scheme"),
                "limit": _format_limit_display(float(benefit.get("coverLimit") or 0), currency_code),
                "fund_amount": _format_currency(float(benefit.get("fundDeposit") or 0), currency_code),
            }
            for benefit in category_summary.get("fundManagedBenefits") or []
        ]
        xol_items = [
            {
                "benefit": item.get("benefitKey"),
                "scheme": item.get("scheme"),
                "premium": _format_currency(float(item.get("premium") or 0), currency_code),
            }
            for item in category_summary.get("eolSummary") or []
            if float(item.get("premium") or 0) > 0
        ]

        coverage_details.append(
            {
                "category": category_name,
                "copay_text": _build_copay_text(category_metadata.get("copay"), currency_code),
                "service_providers": category_metadata.get("serviceProviderAccess") or [],
                "insured_benefits": insured_benefits,
                "fund_managed_benefits": fund_managed_benefits,
                "xol_items": xol_items,
                "xol_total": _format_currency(
                    sum(float(item.get("premium") or 0) for item in category_summary.get("eolSummary") or []),
                    currency_code,
                ),
            }
        )

    fund_managed = combined_financials.get("fund_managed") or {}
    insured = combined_financials.get("insured") or {}
    totals = (combined_financials.get("totals") or {})

    fund_amount_schedule = _parse_formatted_amount(fund_managed.get("fund_deposit")) * 2
    xol_fund_amount_schedule = _parse_formatted_amount(
        ((fund_managed.get("xol") or {}).get("fund_deposit"))
    ) * 2

    insured_rows = [
        {
            "label": "Base Premium",
            "amount": insured.get("base_premium"),
            "breakdown": _build_financial_breakdown(financial_categories, "insured", "base_premium"),
        },
        {
            "label": "Adjustments",
            "amount": insured.get("adjustments"),
            "breakdown": _build_financial_breakdown(financial_categories, "insured", "adjustments"),
        },
        {
            "label": "Discount",
            "amount": insured.get("discount"),
            "breakdown": _build_financial_breakdown(financial_categories, "insured", "discount"),
            "negative": True,
        },
        {
            "label": "Premium After Discount and Adjustments",
            "amount": insured.get("net_premium"),
            "emphasis": "medium",
        },
        {"label": "PHCF (0.25%)", "amount": insured.get("phcf")},
        {"label": "Training Levy (0.2%)", "amount": insured.get("training_levy")},
        {"label": "Gross Premium", "amount": insured.get("total"), "emphasis": "medium"},
        {"label": "Excess of Loss (XOL)", "amount": (insured.get("xol") or {}).get("premium")},
        {"label": "PHCF on XOL (0.25%)", "amount": (insured.get("xol") or {}).get("phcf")},
        {
            "label": "Training Levy on XOL (0.2%)",
            "amount": (insured.get("xol") or {}).get("training_levy"),
        },
        {
            "label": "Excess of Loss After Tax",
            "amount": (insured.get("xol") or {}).get("total"),
            "emphasis": "medium",
        },
        {
            "label": "Gross Premium + Excess of Loss",
            "amount": totals.get("insured_including_xol"),
            "emphasis": "medium",
        },
        {
            "label": "Total Gross Premium (Inclusive of XOL)",
            "amount": totals.get("insured_including_xol"),
            "emphasis": "strong",
        },
    ]

    fund_rows = [
        {
            "label": "Fund Amount",
            "amount": fund_managed.get("fund_amount"),
            "breakdown": _build_financial_breakdown(financial_categories, "fund_managed", "fund_amount"),
            "emphasis": "medium",
        },
        {
            "label": f"Fund Administration Fee ({currency_code} 1,500 per member)",
            "amount": fund_managed.get("admin_fee"),
        },
        {
            "label": "VAT on Administration Fee (16%)",
            "amount": fund_managed.get("vat"),
        },
        {
            "label": "Total Fund Premium",
            "amount": fund_managed.get("fund_amount_after_tax"),
            "breakdown": _build_financial_breakdown(
                financial_categories, "fund_managed", "fund_amount_after_tax"
            ),
            "emphasis": "medium",
        },
        {
            "label": "Fund Amount Deposit (50%)",
            "amount": fund_managed.get("fund_deposit"),
            "emphasis": "medium",
        },
        {
            "label": "Excess of Loss",
            "amount": (fund_managed.get("xol") or {}).get("premium"),
            "breakdown": _build_financial_breakdown(
                financial_categories, "fund_managed", "premium", is_xol=True
            ),
            "emphasis": "medium",
        },
    ]

    if _parse_formatted_amount((fund_managed.get("xol") or {}).get("premium")) > 0:
        fund_rows.extend(
            [
                {
                    "label": "XOL Administration Fee (KES 1,500 per member)",
                    "amount": (fund_managed.get("xol") or {}).get("admin_fee"),
                },
                {
                    "label": "VAT on XOL Administration Fee (16%)",
                    "amount": (fund_managed.get("xol") or {}).get("vat"),
                },
                {
                    "label": "Total Fund Premium (XOL)",
                    "amount": (fund_managed.get("xol") or {}).get("fund_amount_after_tax"),
                    "emphasis": "medium",
                },
                {
                    "label": "Fund Amount Deposit (XOL, 50%)",
                    "amount": (fund_managed.get("xol") or {}).get("fund_deposit"),
                    "emphasis": "medium",
                },
            ]
        )

    fund_rows.append(
        {
            "label": "Total Payable for Fund Managed",
            "amount": totals.get("fund_managed_including_xol"),
            "emphasis": "strong",
            "breakdown": [
                {
                    "label": "Fund Amount Deposit (50%)",
                    "amount": fund_managed.get("fund_deposit"),
                },
                *(
                    [
                        {
                            "label": "Fund Amount Deposit (XOL, 50%)",
                            "amount": (fund_managed.get("xol") or {}).get("fund_deposit"),
                        }
                    ]
                    if _parse_formatted_amount((fund_managed.get("xol") or {}).get("fund_deposit")) > 0
                    else []
                ),
            ],
        }
    )

    payment_schedule = [
        {
            "title": "Fund Amount & Payment Schedule",
            "amount": _format_currency(fund_amount_schedule, currency_code),
            "payment_terms": PROPOSAL_PAYMENT_TERMS,
        }
    ]

    if xol_fund_amount_schedule > 0:
        payment_schedule.append(
            {
                "title": "Excess of Loss Fund Amount & Payment Schedule",
                "amount": _format_currency(xol_fund_amount_schedule, currency_code),
                "payment_terms": PROPOSAL_PAYMENT_TERMS,
            }
        )

    return {
        "title": f"{display_name.upper()} FINANCIAL PROPOSAL",
        "client_name": display_name,
        "year": year,
        "proposal_date": proposal_date.strftime("%m/%d/%Y"),
        "download_filename": f"Financial_Proposal_{display_name.replace(' ', '_')}.pdf",
        "general_information": {
            "client_name": display_name,
            "members_covered": member_counts.get("employees", 0),
            "dependents_covered": member_counts.get("dependents", 0),
        },
        "coverage_details": coverage_details,
        "payment_schedule": payment_schedule,
        "financial_summary": {
            "insured_title": "Insured Benefits (Combined value of all categories)",
            "insured_rows": insured_rows,
            "fund_managed_title": "Fund Managed (Combined value of all categories)",
            "fund_managed_rows": fund_rows,
            "grand_total": {
                "total_payable_label": "TOTAL PAYABLE (INSURED + FUND)",
                "total_payable_amount": totals.get("grand_total"),
                "stamp_duty_label": "Stamp Duty (KES 40/-)",
                "stamp_duty_amount": _format_currency(STAMP_DUTY, currency_code),
                "grand_total_label": "GRAND TOTAL",
                "grand_total_amount": totals.get("grand_total_after_stamp_duty"),
            },
        },
        "terms_and_conditions": PROPOSAL_TERMS_AND_CONDITIONS,
        "closing_note": (
            "Thank you for considering Eden Care Medical as your medical insurance provider. "
            "Please feel free to reach out for further clarifications."
        ),
        "prepared_by": PROPOSAL_PREPARED_BY,
    }


def _build_submission_state(quote: Quote) -> dict[str, Any]:
    meta = quote.meta_data if isinstance(quote.meta_data, dict) else {}
    submission = meta.get("submission") if isinstance(meta.get("submission"), dict) else {}

    status = submission.get("status")
    if not status:
        status = "SUBMITTED" if quote.status == "SUBMITTED" else "NOT_SUBMITTED"

    submitted_at = submission.get("submitted_at")
    submitted_to_sales = bool(
        quote.status == "SUBMITTED" or status == "SUBMITTED" or submitted_at
    )

    return {
        "status": status,
        "submitted_to_sales": submitted_to_sales,
        "attempted_at": submission.get("attempted_at"),
        "submitted_at": submitted_at,
        "comments": submission.get("comments"),
        "blocked_reason": submission.get("blocked_reason"),
        "error": submission.get("error"),
        "document_response": submission.get("document_response"),
        "financials_response": submission.get("financials_response"),
    }


def _is_missing_treaty_rules_case(treaty_check: dict[str, Any]) -> bool:
    status = str(treaty_check.get("status") or "").upper()
    error = str(treaty_check.get("error") or "")
    raw_response = treaty_check.get("raw_response")
    raw_message = ""

    if isinstance(raw_response, dict):
        result = raw_response.get("result")
        if isinstance(result, dict) and result.get("message"):
            raw_message = str(result["message"])
        elif raw_response.get("message"):
            raw_message = str(raw_response["message"])

    combined = " ".join(part for part in [error, raw_message] if part).lower()
    return status == "NOT_CONFIGURED" or "no treaty rules found" in combined


def build_quote_state(quote: Quote | None) -> dict[str, Any] | None:
    if not quote:
        return None

    meta = quote.meta_data if isinstance(quote.meta_data, dict) else {}
    treaty_check = (
        meta.get("treaty_check") if isinstance(meta.get("treaty_check"), dict) else {}
    )
    treaty_status = treaty_check.get("status")
    if treaty_status is None:
        if quote.treaty_compliant is True:
            treaty_status = "COMPLIANT"
        elif quote.treaty_compliant is False:
            treaty_status = "NON_COMPLIANT"
        elif quote.treaty_violations:
            treaty_status = "NON_COMPLIANT"

    if _is_missing_treaty_rules_case(treaty_check):
        treaty_status = "NOT_CONFIGURED"

    requires_treaty_review = bool(treaty_check.get("requires_review"))
    if treaty_status in {"NON_COMPLIANT", "CHECK_FAILED"}:
        requires_treaty_review = True
    elif treaty_status == "NOT_CONFIGURED":
        requires_treaty_review = False

    submission = _build_submission_state(quote)

    return {
        "quote_id": quote.id,
        "quote_number": quote.quote_number,
        "quote_amount": quote.quote_amount,
        "status": quote.status,
        "treaty_compliant": quote.treaty_compliant,
        "treaty_violations": quote.treaty_violations or [],
        "treaty_status": treaty_status,
        "requires_treaty_review": requires_treaty_review,
        "treaty_check_error": None if treaty_status == "NOT_CONFIGURED" else treaty_check.get("error"),
        "submitted_to_sales": submission.get("submitted_to_sales", False),
        "submission": submission,
    }


def build_summary_payload(
    session: QuoteSession,
    business_result: dict[str, Any],
    product: dict[str, Any],
    rate_card: dict[str, list[dict[str, Any]]],
    distributions: list[MemberDistribution],
    benefits: list[SessionBenefit],
    results: list[SessionResult],
) -> dict[str, Any]:
    member_distribution = [
        {
            "category": distribution.category,
            "group_summary": distribution.group_summary,
            "total": distribution.total,
        }
        for distribution in distributions
    ]
    benefits_by_category = _build_benefits_lookup(benefits)
    organized_benefits = build_organized_benefits(
        business_result,
        product,
        rate_card,
        benefits_by_category,
        member_distribution,
    )
    product_context = build_product_context(product)
    summary_data = _build_summary_data(
        results,
        organized_benefits,
        rate_card,
        member_distribution,
    )
    financials, totals, quote_amount = _build_financials(
        summary_data,
        product_context.get("currency_code") or "KES",
    )
    member_counts = _calculate_member_counts_from_distribution(member_distribution)
    financial_proposal = _build_financial_proposal(
        business_result.get("business_name"),
        product_context.get("currency_code") or "KES",
        organized_benefits,
        summary_data,
        member_counts,
        financials,
    )

    return {
        "session_id": session.id,
        "business_id": session.business_id,
        "business_name": business_result.get("business_name"),
        "product": product_context,
        "organized_benefits": organized_benefits,
        "member_distribution": member_distribution,
        "member_counts": member_counts,
        "summary_data": summary_data,
        "totals": totals,
        "financials": financials,
        "financial_proposal": financial_proposal,
        "quote_amount": quote_amount,
        "quote": build_quote_state(session.quote),
        "status": session.status,
        "constants": {
            "admin_fee_per_member": ADMIN_FEE_PER_PERSON,
            "vat_percentage": VAT_PERCENTAGE,
            "phcf_percentage": PHCF_PERCENTAGE,
            "training_levy_percentage": TRAINING_LEVY_PERCENTAGE,
            "fund_deposit_percentage": FUND_DEPOSIT_PERCENTAGE,
            "stamp_duty": STAMP_DUTY,
        },
    }
