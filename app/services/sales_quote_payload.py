from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


BENEFIT_LABELS = {
    "inpatient": "Inpatient",
    "outpatient": "Outpatient",
    "dental": "Dental",
    "optical": "Optical",
    "maternity": "Maternity",
}


def _parse_amount(value: Any) -> float:
    if value in (None, ""):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float("".join(ch for ch in str(value) if ch.isdigit() or ch in ".-"))
    except ValueError:
        return 0.0


def _isoformat(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    if isinstance(value, str) and value:
        return value.replace("+00:00", "Z")
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _tier_label(value: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        return "Category"
    normalized = normalized[0].upper() + normalized[1:].lower()
    if normalized.endswith("s") and not normalized.endswith("ss"):
        return normalized[:-1]
    return normalized


def _scheme_label(value: str) -> str:
    return "Fund_Management" if str(value or "").lower() in {"fund-managed", "fund managed"} else "Insured"


def _benefit_label(value: str) -> str:
    return BENEFIT_LABELS.get((value or "").lower(), (value or "").replace("-", " ").title())


def _build_sublimits(product_benefits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sublimits: list[dict[str, Any]] = []
    for item in product_benefits:
        sublimit: dict[str, Any] = {
            "description": item.get("benefit_name") or "",
            "allocation": str(item.get("allocated_limit") or "0"),
            "cover_types": ["Family/Individual"],
            "is_pre_auth_required": bool(item.get("requires_preauth")),
            "copay": 0,
        }

        wait_period_days = int(item.get("wait_period_days") or 0)
        if wait_period_days > 0:
            sublimit["waiting_period"] = f"{wait_period_days} days"

        sublimits.append(sublimit)

    return sublimits


def _build_benefits_payload(
    organized_benefits: dict[str, Any],
    product: dict[str, Any],
) -> list[dict[str, Any]]:
    tiers: list[dict[str, Any]] = []

    for tier_name, tier_data in (organized_benefits or {}).items():
        category_metadata = (tier_data or {}).get("categoryMetadata") or {}
        # Match the old frontend transformer exactly.
        tier_copay = category_metadata.get("copay") or 10
        benefit_categories: list[dict[str, Any]] = []

        for benefit_key, benefit_data in ((tier_data or {}).get("benefits") or {}).items():
            if not (benefit_data or {}).get("isEnabled"):
                continue

            source_benefits = (benefit_data or {}).get("benefits")
            if not isinstance(source_benefits, list):
                benefit_category = _benefit_label(benefit_key).lower()
                source_benefits = [
                    item
                    for item in (product.get("product_benefits") or [])
                    if str(item.get("benefit_category_code") or "").lower() == benefit_category
                ]

            benefit_categories.append(
                {
                    "category": _benefit_label(benefit_key),
                    "scheme": _scheme_label((benefit_data or {}).get("scheme") or "Insured"),
                    "allocation": str((benefit_data or {}).get("coverLimit") or "0"),
                    "cover_types": ["Family", "Individual"],
                    "copay": {"value": (benefit_data or {}).get("copay") or tier_copay},
                    "balance_threshold": 0,
                    "exclusions": [],
                    "sublimit": _build_sublimits(source_benefits),
                }
            )

        if benefit_categories:
            tiers.append(
                {
                    "benefit_tier": _tier_label(tier_name),
                    "benefit_category": benefit_categories,
                }
            )

    return tiers


def _build_categories_calculations(financials: dict[str, Any]) -> list[dict[str, Any]]:
    calculations: list[dict[str, Any]] = []
    for category_name, category_data in ((financials or {}).get("categories") or {}).items():
        insured = (category_data or {}).get("insured") or {}
        fund_managed = (category_data or {}).get("fund_managed") or {}
        totals = (category_data or {}).get("totals") or {}

        calculations.append(
            {
                "category": category_name,
                "insured": {
                    "base_premium": _parse_amount(insured.get("base_premium")),
                    "adjustments": _parse_amount(insured.get("adjustments")),
                    "discount": _parse_amount(insured.get("discount")),
                    "net_premium": _parse_amount(insured.get("net_premium")),
                    "phcf": _parse_amount(insured.get("phcf")),
                    "training_levy": _parse_amount(insured.get("training_levy")),
                    "total": _parse_amount(insured.get("total")),
                    "xol": {
                        "premium": _parse_amount(((insured.get("xol") or {}).get("premium"))),
                        "phcf": _parse_amount(((insured.get("xol") or {}).get("phcf"))),
                        "training_levy": _parse_amount(((insured.get("xol") or {}).get("training_levy"))),
                        "total": _parse_amount(((insured.get("xol") or {}).get("total"))),
                    },
                },
                "fund_managed": {
                    "fund_amount": _parse_amount(fund_managed.get("fund_amount")),
                    "admin_fee": _parse_amount(fund_managed.get("admin_fee")),
                    "vat": _parse_amount(fund_managed.get("vat")),
                    "fund_amount_after_tax": _parse_amount(fund_managed.get("fund_amount_after_tax")),
                    "fund_deposit": _parse_amount(fund_managed.get("fund_deposit")),
                    "xol": {
                        "premium": _parse_amount(((fund_managed.get("xol") or {}).get("premium"))),
                        "admin_fee": _parse_amount(((fund_managed.get("xol") or {}).get("admin_fee"))),
                        "vat": _parse_amount(((fund_managed.get("xol") or {}).get("vat"))),
                        "fund_amount_after_tax": _parse_amount(
                            ((fund_managed.get("xol") or {}).get("fund_amount_after_tax"))
                        ),
                        "fund_deposit": _parse_amount(((fund_managed.get("xol") or {}).get("fund_deposit"))),
                    },
                },
                "totals": {
                    "insured_including_xol": _parse_amount(totals.get("insured_including_xol")),
                    "fund_managed_including_xol": _parse_amount(
                        totals.get("fund_managed_including_xol")
                    ),
                    "category_total": _parse_amount(totals.get("category_total")),
                },
            }
        )

    return calculations


def _build_xol_payloads(
    summary_data: dict[str, Any],
    *,
    total_members: int,
    admin_fee_per_member: float,
    vat_percentage: float,
    phcf_percentage: float,
    training_levy_percentage: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grouped: list[dict[str, Any]] = []
    flattened: list[dict[str, Any]] = []

    for category_name, category_data in (summary_data or {}).items():
        category_items: list[dict[str, Any]] = []
        for item in (category_data or {}).get("eolSummary") or []:
            premium = float(item.get("premium") or 0)
            if premium <= 0:
                continue

            scheme = str(item.get("scheme") or "Insured")
            normalized_scheme = scheme.lower()
            xol_item: dict[str, Any] = {
                "benefitKey": item.get("benefitKey"),
                "scheme": normalized_scheme,
                "premium": round(premium, 2),
            }

            if normalized_scheme == "insured":
                phcf = premium * phcf_percentage
                training_levy = premium * training_levy_percentage
                after_tax = premium + phcf + training_levy
                xol_item.update(
                    {
                        "phcf": round(phcf, 2),
                        "training_levy": round(training_levy, 2),
                        "after_tax": round(after_tax, 2),
                    }
                )
            elif normalized_scheme in {"fund-managed", "fund managed"}:
                administration_fee = total_members * admin_fee_per_member
                vat = administration_fee * vat_percentage
                total = premium + administration_fee + vat
                xol_item.update(
                    {
                        "administration_fee": round(administration_fee, 2),
                        "vat": round(vat, 2),
                        "total": round(total, 2),
                    }
                )

            category_items.append(xol_item)
            flattened.append({"category": category_name, **xol_item})

        if category_items:
            grouped.append({"category": category_name, "xol": category_items})

    return grouped, flattened


def build_sales_quote_payload(
    *,
    quote_number: str,
    business_name: str,
    summary_payload: dict[str, Any],
    product: dict[str, Any],
    created_at: Any,
    updated_at: Any,
) -> dict[str, Any]:
    organized_benefits = summary_payload.get("organized_benefits") or {}
    summary_data = summary_payload.get("summary_data") or {}
    financials = summary_payload.get("financials") or {}
    member_counts = summary_payload.get("member_counts") or {}
    financial_proposal = summary_payload.get("financial_proposal") or {}
    constants = summary_payload.get("constants") or {}

    admin_fee_per_member = float(constants.get("admin_fee_per_member") or 1500)
    vat_percentage = float(constants.get("vat_percentage") or 0.16)
    phcf_percentage = float(constants.get("phcf_percentage") or 0.0025)
    training_levy_percentage = float(constants.get("training_levy_percentage") or 0.002)
    fund_deposit_percentage = float(constants.get("fund_deposit_percentage") or 0.5)
    stamp_duty = float(constants.get("stamp_duty") or 40)

    insured = ((financials or {}).get("combined") or {}).get("insured") or {}
    fund_managed = ((financials or {}).get("combined") or {}).get("fund_managed") or {}
    totals = ((financials or {}).get("combined") or {}).get("totals") or {}

    xol_data, xol_data_array = _build_xol_payloads(
        summary_data,
        total_members=int(member_counts.get("totalMembers") or 0),
        admin_fee_per_member=admin_fee_per_member,
        vat_percentage=vat_percentage,
        phcf_percentage=phcf_percentage,
        training_levy_percentage=training_levy_percentage,
    )

    created_at_iso = _isoformat(created_at)
    updated_at_iso = _isoformat(updated_at)

    payload = {
        "quote_number": quote_number,
        "metadata": {
            "client_name": business_name,
            "proposal_date": created_at_iso,
            "validity_period": "90 days",
            "year": str(financial_proposal.get("year") or datetime.now(timezone.utc).year),
            "status": "QUOTE_CREATED",
            "created_at": created_at_iso,
            "updated_at": updated_at_iso,
        },
        "benefits": _build_benefits_payload(organized_benefits, product),
        "financials": {
            "categories_calculations": _build_categories_calculations(financials),
            "base_premium": _parse_amount(insured.get("base_premium")),
            "adjustments": _parse_amount(insured.get("adjustments")),
            "discount": _parse_amount(insured.get("discount")),
            "insured": {
                "base_premium": _parse_amount(insured.get("base_premium")),
                "adjustments": _parse_amount(insured.get("adjustments")),
                "discount": _parse_amount(insured.get("discount")),
                "net_premium": _parse_amount(insured.get("net_premium")),
                "phcf": _parse_amount(insured.get("phcf")),
                "training_levy": _parse_amount(insured.get("training_levy")),
                "total": _parse_amount(insured.get("total")),
            },
            "fund_managed": {
                "fund_amount": _parse_amount(fund_managed.get("fund_amount")),
                "administration_fee": _parse_amount(fund_managed.get("admin_fee")),
                "vat": _parse_amount(fund_managed.get("vat")),
                "fund_amount_deposit": _parse_amount(fund_managed.get("fund_deposit")),
                "total": _parse_amount(fund_managed.get("fund_amount_after_tax")),
            },
            "insured_xol": {
                "premium": _parse_amount(((insured.get("xol") or {}).get("premium"))),
                "phcf": _parse_amount(((insured.get("xol") or {}).get("phcf"))),
                "training_levy": _parse_amount(((insured.get("xol") or {}).get("training_levy"))),
                "total": _parse_amount(((insured.get("xol") or {}).get("total"))),
            },
            "fund_managed_xol": {
                "fund_amount": _parse_amount(((fund_managed.get("xol") or {}).get("premium"))),
                "administration_fee": _parse_amount(((fund_managed.get("xol") or {}).get("admin_fee"))),
                "vat": _parse_amount(((fund_managed.get("xol") or {}).get("vat"))),
                "fund_amount_deposit": _parse_amount(((fund_managed.get("xol") or {}).get("fund_deposit"))),
                "total": _parse_amount(((fund_managed.get("xol") or {}).get("fund_amount_after_tax"))),
            },
            "totals": {
                "total_insured_including_xol": _parse_amount(totals.get("insured_including_xol")),
                "total_fund_managed_including_xol": _parse_amount(
                    totals.get("fund_managed_including_xol")
                ),
                "grand_total": _parse_amount(totals.get("grand_total")),
                "grand_total_after_stamp_duty": _parse_amount(
                    totals.get("grand_total_after_stamp_duty")
                ),
            },
            "stamp_duty": stamp_duty,
            "total_payable_amount": _parse_amount(totals.get("grand_total_after_stamp_duty")),
            "fundAmount": _parse_amount(fund_managed.get("fund_amount")) * 2,
        },
        "administration_fee": {
            "per_member_fee": admin_fee_per_member,
            "vat_percentage": vat_percentage * 100,
        },
        "calculations": {
            "phcf_percentage": phcf_percentage * 100,
            "training_levy_percentage": training_levy_percentage * 100,
            "fund_deposit_percentage": fund_deposit_percentage * 100,
        },
        "xol_data": xol_data,
        "xol_data_array": xol_data_array,
    }

    return payload
