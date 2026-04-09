"""
Quote session endpoints — manages the multi-step wizard state server-side.

POST /api/underwriting/sessions/bootstrap              → create/resume session from business_id
GET  /api/underwriting/sessions/{id}                   → full adjustments context
POST /api/underwriting/sessions/{id}/recalculate       → persist changes + return premiums
POST /api/underwriting/sessions/{id}/benefits          → save benefit config
POST /api/underwriting/sessions/{id}/adjustments       → save adjustments + result metadata
GET  /api/underwriting/sessions/{id}/summary           → full financial breakdown
"""

import asyncio
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session
from app.db import get_db
from app.models.quote_session import (
    QuoteSession,
    SessionBenefit,
    SessionResult,
    MemberDistribution,
)
from app.schemas.calculate import CalculateResponse
from app.schemas.sessions import (
    BootstrapSessionRequest,
    CreateSessionRequest,
    RecalculateSessionRequest,
    SaveAdjustmentsRequest,
    SaveBenefitsRequest,
    SessionResponse,
)
from app.services.nextjs_api import get_product, get_rate_card
from app.services.excess_of_loss import get_excess_of_loss_rate_card
from app.services.premium import calculate_premiums
from app.services.proposal_pdf import generate_financial_proposal_pdf
from app.services.summary import build_summary_payload
from app.services.sales_api import get_business_detail

router = APIRouter(prefix="/api/underwriting/sessions", tags=["sessions"])

SUPPORTED_BENEFITS = ("inpatient", "outpatient", "dental", "optical", "maternity")


def _normalize_benefit_key(value: str) -> str:
    return (value or "").strip().lower().replace(" ", "-").replace("_", "-")


def _normalize_category_key(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized.endswith("ies"):
        return f"{normalized[:-3]}y"
    if normalized.endswith("s") and not normalized.endswith("ss"):
        return normalized[:-1]
    return normalized


def _coerce_string_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    if value in (None, ""):
        return []
    return [str(value)]


def _extract_member_distribution(business_result: dict) -> list[dict]:
    member_template = (
        business_result.get("member_template_record", {}).get("member_template") or []
    )
    member_distribution = []

    for item in member_template:
        category = (item.get("category") or "").strip()
        if not category:
            continue

        group_summary = {
            str(key).replace(" ", ""): int(value or 0)
            for key, value in (item.get("group_summary") or {}).items()
        }

        member_distribution.append(
            {
                "category": category,
                "group_summary": group_summary,
                "total": int(item.get("total") or 0),
            }
        )

    return member_distribution


def _build_benefits_lookup(benefits: list[SessionBenefit]) -> dict:
    benefits_by_category: dict[str, dict] = {}

    for benefit in benefits:
        benefits_by_category.setdefault(benefit.category, {})
        benefits_by_category[benefit.category][benefit.benefit_type] = {
            "is_enabled": benefit.is_enabled,
            "cover_limit": benefit.cover_limit,
            "scheme": benefit.scheme,
        }

    return benefits_by_category


def _available_limits(rate_card: dict, benefit_key: str) -> list[str]:
    entries = rate_card.get(benefit_key.capitalize(), [])
    limits: list[str] = []

    for entry in entries:
        cover_limit = entry.get("cover_limit")
        if cover_limit is None:
            continue
        limits.append(str(cover_limit))

    return limits


def _product_benefits_for_category(product: dict, benefit_key: str) -> list[dict]:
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


def _build_organized_benefits(
    business_result: dict,
    product: dict,
    rate_card: dict,
    stored_benefits: dict,
    member_distribution: list[dict],
) -> dict:
    sales_categories = {
        _normalize_category_key(item.get("scheme_category")): item
        for item in (business_result.get("benefits_limits_and_aggregation") or [])
        if item.get("scheme_category")
    }
    stored_benefits_lookup: dict[str, dict] = {}
    for category_name, category_benefits in stored_benefits.items():
        stored_benefits_lookup[_normalize_category_key(category_name)] = category_benefits

    categories_in_scope = [
        item["category"] for item in member_distribution if item.get("category")
    ]

    for category_name in sales_categories.values():
        raw_name = category_name.get("scheme_category")
        if raw_name and raw_name not in categories_in_scope:
            categories_in_scope.append(raw_name)

    organized: dict[str, dict] = {}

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
                "isEnabled": stored_benefit.get(
                    "is_enabled", bool(sales_benefit)
                ),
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
                "benefits": _product_benefits_for_category(product, benefit_key),
            }

    return organized


def _replace_member_distribution(
    db: Session, session_id: str, member_distribution: list[dict]
) -> None:
    db.query(MemberDistribution).filter(
        MemberDistribution.session_id == session_id
    ).delete()

    for item in member_distribution:
        db.add(
            MemberDistribution(
                session_id=session_id,
                category=item["category"],
                group_summary=item["group_summary"],
                total=item["total"],
            )
        )


def _seed_benefits_from_sales(
    db: Session, session_id: str, business_result: dict, member_distribution: list[dict]
) -> None:
    db.query(SessionBenefit).filter(SessionBenefit.session_id == session_id).delete()

    sales_categories = {
        _normalize_category_key(category.get("scheme_category")): category
        for category in (business_result.get("benefits_limits_and_aggregation") or [])
        if category.get("scheme_category")
    }

    seeded_category_names: set[str] = set()
    target_categories = [item["category"] for item in member_distribution if item.get("category")]

    for category_name in target_categories:
        sales_category = sales_categories.get(_normalize_category_key(category_name))
        if not sales_category:
            continue

        seeded_category_names.add(category_name)

        for benefit in sales_category.get("benefits") or []:
            benefit_key = _normalize_benefit_key(benefit.get("benefit_name"))
            if benefit_key not in SUPPORTED_BENEFITS:
                continue

            db.add(
                SessionBenefit(
                    session_id=session_id,
                    category=category_name,
                    benefit_type=benefit_key,
                    is_enabled=True,
                    cover_limit=str(benefit.get("benefit_limit") or ""),
                    scheme="Insured",
                )
            )

    for sales_category in sales_categories.values():
        raw_category_name = sales_category.get("scheme_category")
        if not raw_category_name or raw_category_name in seeded_category_names:
            continue

        for benefit in sales_category.get("benefits") or []:
            benefit_key = _normalize_benefit_key(benefit.get("benefit_name"))
            if benefit_key not in SUPPORTED_BENEFITS:
                continue

            db.add(
                SessionBenefit(
                    session_id=session_id,
                    category=raw_category_name,
                    benefit_type=benefit_key,
                    is_enabled=True,
                    cover_limit=str(benefit.get("benefit_limit") or ""),
                    scheme="Insured",
                )
            )


def _upsert_session_result(
    db: Session,
    session_id: str,
    category: str,
    loading_factors,
    discount,
    excess_of_loss,
    premium_breakdown: dict | None = None,
) -> None:
    existing = (
        db.query(SessionResult)
        .filter(
            SessionResult.session_id == session_id,
            SessionResult.category == category,
        )
        .first()
    )

    loading_payload = loading_factors.model_dump() if loading_factors else None
    discount_payload = discount.model_dump() if discount else None
    excess_of_loss_payload = excess_of_loss.model_dump() if excess_of_loss else None

    if existing:
        existing.loading_factors = loading_payload
        existing.discount = discount_payload
        existing.excess_of_loss = excess_of_loss_payload
        if premium_breakdown is not None:
            existing.premium_breakdown = premium_breakdown
        return

    db.add(
        SessionResult(
            session_id=session_id,
            category=category,
            loading_factors=loading_payload,
            discount=discount_payload,
            excess_of_loss=excess_of_loss_payload,
            premium_breakdown=premium_breakdown,
        )
    )


def _build_client_context(business_result: dict) -> dict:
    member_template_record = business_result.get("member_template_record") or {}
    return {
        "nature_of_business": business_result.get("nature_of_business"),
        "location_of_business": business_result.get("location_of_business"),
        "total_lives": member_template_record.get("total_lives"),
        "gender_split": member_template_record.get("predominant_gender_split"),
        "client_budget": business_result.get("client_budget"),
        "notes": business_result.get("notes"),
        "client_remarks": business_result.get("client_remarks"),
        "prior_bidding_rounds": business_result.get("prior_bidding_rounds"),
        "previous_lives_covered": business_result.get("previous_lives_covered"),
        "claims_experience": business_result.get("claims_experience"),
        "current_provider": business_result.get("current_provider"),
    }


def _build_product_context(product: dict) -> dict:
    product_rate_factors = product.get("product_rate_factors") or {}
    return {
        "product_id": product.get("product_id"),
        "product_name": product.get("product_name"),
        "product_code": product.get("product_code"),
        "currency_code": product.get("currency_code"),
        "allow_excess_of_loss": bool(product.get("allow_excess_of_loss")),
        "maximum_allowed_discount": product.get("maximum_allowed_discount") or 0,
        "product_rate_factors": product_rate_factors,
    }


def _build_saved_adjustments(results: list[SessionResult]) -> dict | None:
    for result in results:
        if result.loading_factors or result.discount or result.excess_of_loss:
            return {
                "loading_factors": result.loading_factors,
                "discount": result.discount,
                "excess_of_loss": result.excess_of_loss,
            }
    return None


def _build_saved_adjustments_by_category(results: list[SessionResult]) -> dict:
    saved: dict[str, dict] = {}

    for result in results:
        if result.loading_factors or result.discount or result.excess_of_loss:
            saved[result.category] = {
                "loading_factors": result.loading_factors,
                "discount": result.discount,
                "excess_of_loss": result.excess_of_loss,
            }

    return saved


async def _fetch_session_dependencies(session: QuoteSession) -> tuple[dict, dict, dict]:
    business_data, product, rate_card = await asyncio.gather(
        get_business_detail(session.business_id),
        get_product(session.product_id),
        get_rate_card(session.product_id),
    )

    if not business_data.get("success"):
        raise HTTPException(status_code=404, detail="Business not found")

    return business_data["result"], product, rate_card


def _build_session_context(
    session: QuoteSession,
    business_result: dict,
    product: dict,
    rate_card: dict,
    distributions: list[MemberDistribution],
    benefits: list[SessionBenefit],
    results: list[SessionResult],
) -> dict:
    member_distribution = [
        {
            "category": distribution.category,
            "group_summary": distribution.group_summary,
            "total": distribution.total,
        }
        for distribution in distributions
    ]
    benefits_by_category = _build_benefits_lookup(benefits)

    return {
        "id": session.id,
        "session_id": session.id,
        "business_id": session.business_id,
        "business_name": business_result.get("business_name"),
        "product_id": session.product_id,
        "status": session.status,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
        "member_distribution": member_distribution,
        "benefits_by_category": benefits_by_category,
        "organized_benefits": _build_organized_benefits(
            business_result,
            product,
            rate_card,
            benefits_by_category,
            member_distribution,
        ),
        "product": _build_product_context(product),
        "rate_card": {"success": True, "data": rate_card},
        "client_context": _build_client_context(business_result),
        "xol_rate_card": get_excess_of_loss_rate_card(),
        "ui_rules": {
            "allow_excess_of_loss": bool(product.get("allow_excess_of_loss")),
            "maximum_allowed_discount": product.get("maximum_allowed_discount") or 0,
        },
        "saved_adjustments": _build_saved_adjustments(results),
        "saved_adjustments_by_category": _build_saved_adjustments_by_category(results),
    }


@router.post("", response_model=SessionResponse)
def create_session(payload: CreateSessionRequest, db: Session = Depends(get_db)):
    """
    Legacy draft creation endpoint.
    Prefer /bootstrap for the underwriting flow because it builds the
    full server-side context from the business_id.
    """
    session = QuoteSession(
        business_id=payload.business_id,
        product_id=payload.product_id,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.post("/bootstrap")
async def bootstrap_session(
    payload: BootstrapSessionRequest, db: Session = Depends(get_db)
):
    """
    Creates or resumes a draft session from a business_id and seeds the backend
    with member distribution and initial benefit selections.
    """
    business_data = await get_business_detail(payload.business_id)
    if not business_data.get("success"):
        raise HTTPException(status_code=404, detail="Business not found")

    business_result = business_data["result"]
    product_id = business_result.get("product_id")
    if not product_id:
        raise HTTPException(
            status_code=400,
            detail="Business does not contain a product_id",
        )

    product, rate_card = await asyncio.gather(
        get_product(product_id),
        get_rate_card(product_id),
    )
    member_distribution = _extract_member_distribution(business_result)

    session = (
        db.query(QuoteSession)
        .filter(
            QuoteSession.business_id == payload.business_id,
            QuoteSession.status == "DRAFT",
        )
        .first()
    )

    if not session:
        session = QuoteSession(
            business_id=payload.business_id,
            product_id=product_id,
        )
        db.add(session)
        db.flush()

    product_changed = session.product_id != product_id
    if product_changed:
        session.product_id = product_id
        db.query(SessionBenefit).filter(
            SessionBenefit.session_id == session.id
        ).delete()
        db.query(SessionResult).filter(
            SessionResult.session_id == session.id
        ).delete()

    _replace_member_distribution(db, session.id, member_distribution)

    has_existing_benefits = (
        db.query(SessionBenefit)
        .filter(SessionBenefit.session_id == session.id)
        .count()
        > 0
    )
    if product_changed or not has_existing_benefits:
        _seed_benefits_from_sales(db, session.id, business_result, member_distribution)

    db.commit()
    db.refresh(session)

    distributions = (
        db.query(MemberDistribution)
        .filter(MemberDistribution.session_id == session.id)
        .all()
    )
    benefits = (
        db.query(SessionBenefit)
        .filter(SessionBenefit.session_id == session.id)
        .all()
    )
    results = (
        db.query(SessionResult)
        .filter(SessionResult.session_id == session.id)
        .all()
    )

    return _build_session_context(
        session,
        business_result,
        product,
        rate_card,
        distributions,
        benefits,
        results,
    )


@router.get("/{session_id}")
async def get_session(session_id: str, db: Session = Depends(get_db)):
    """Returns the full adjustments context for a session in one response."""
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    business_result, product, rate_card = await _fetch_session_dependencies(session)

    distributions = (
        db.query(MemberDistribution)
        .filter(MemberDistribution.session_id == session_id)
        .all()
    )
    benefits = (
        db.query(SessionBenefit)
        .filter(SessionBenefit.session_id == session_id)
        .all()
    )
    results = (
        db.query(SessionResult)
        .filter(SessionResult.session_id == session_id)
        .all()
    )

    return _build_session_context(
        session,
        business_result,
        product,
        rate_card,
        distributions,
        benefits,
        results,
    )


@router.post("/{session_id}/recalculate", response_model=CalculateResponse)
async def recalculate_session(
    session_id: str,
    payload: RecalculateSessionRequest,
    db: Session = Depends(get_db),
):
    """
    Persists the current benefit config and underwriting adjustments for a
    category, then returns the freshly calculated premium breakdown.
    """
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    distributions = (
        db.query(MemberDistribution)
        .filter(
            MemberDistribution.session_id == session_id,
            MemberDistribution.category == payload.category,
        )
        .all()
    )
    if not distributions:
        raise HTTPException(
            status_code=404,
            detail=f"No member distribution found for category {payload.category}",
        )

    member_counts: dict[str, int] = {}
    for distribution in distributions:
        member_counts.update(distribution.group_summary)

    rate_card = await get_rate_card(session.product_id)

    db.query(SessionBenefit).filter(
        SessionBenefit.session_id == session_id,
        SessionBenefit.category == payload.category,
    ).delete()

    for benefit in payload.benefits:
        db.add(
            SessionBenefit(
                session_id=session_id,
                category=payload.category,
                benefit_type=benefit.type,
                is_enabled=benefit.enabled,
                cover_limit=benefit.cover_limit,
                scheme=benefit.scheme,
            )
        )

    calculation = calculate_premiums(
        benefits=payload.benefits,
        member_counts=member_counts,
        rate_card=rate_card,
        loading_factors=payload.loading_factors,
        discount=payload.discount,
        excess_of_loss=payload.excess_of_loss,
    )

    _upsert_session_result(
        db,
        session_id,
        payload.category,
        payload.loading_factors,
        payload.discount,
        payload.excess_of_loss,
        calculation.model_dump(),
    )

    db.commit()
    return calculation


@router.post("/{session_id}/benefits")
def save_benefits(
    session_id: str, payload: SaveBenefitsRequest, db: Session = Depends(get_db)
):
    """
    Saves the benefit configuration chosen at the risk assessment step.
    Replaces localStorage write + create-product API call.
    """
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    db.query(SessionBenefit).filter(
        SessionBenefit.session_id == session_id,
        SessionBenefit.category == payload.category,
    ).delete()

    for benefit in payload.benefits:
        db.add(
            SessionBenefit(
                session_id=session_id,
                category=payload.category,
                benefit_type=benefit.benefit_type,
                is_enabled=benefit.is_enabled,
                cover_limit=benefit.cover_limit,
                scheme=benefit.scheme,
            )
        )

    db.commit()
    return {"success": True, "message": f"Benefits saved for {payload.category}"}


@router.post("/{session_id}/adjustments")
def save_adjustments(
    session_id: str, payload: SaveAdjustmentsRequest, db: Session = Depends(get_db)
):
    """
    Saves loading factors, discount, and XOL config for later summary reads.
    """
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    _upsert_session_result(
        db,
        session_id,
        payload.category,
        payload.loading_factors,
        payload.discount,
        payload.excess_of_loss,
    )
    db.commit()

    return {"success": True, "message": f"Adjustments saved for {payload.category}"}


@router.get("/{session_id}/summary")
async def get_summary(session_id: str, db: Session = Depends(get_db)):
    """
    Returns the full backend-owned summary payload for rendering the summary page.
    """
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    business_result, product, rate_card = await _fetch_session_dependencies(session)

    distributions = (
        db.query(MemberDistribution)
        .filter(MemberDistribution.session_id == session_id)
        .all()
    )
    benefits = (
        db.query(SessionBenefit)
        .filter(SessionBenefit.session_id == session_id)
        .all()
    )
    results = (
        db.query(SessionResult)
        .filter(SessionResult.session_id == session_id)
        .all()
    )

    return build_summary_payload(
        session,
        business_result,
        product,
        rate_card,
        distributions,
        benefits,
        results,
    )


@router.get("/{session_id}/financial-proposal/pdf")
async def get_financial_proposal_pdf(
    session_id: str,
    preview: bool = Query(False),
    db: Session = Depends(get_db),
):
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    business_result, product, rate_card = await _fetch_session_dependencies(session)

    distributions = (
        db.query(MemberDistribution)
        .filter(MemberDistribution.session_id == session_id)
        .all()
    )
    benefits = (
        db.query(SessionBenefit)
        .filter(SessionBenefit.session_id == session_id)
        .all()
    )
    results = (
        db.query(SessionResult)
        .filter(SessionResult.session_id == session_id)
        .all()
    )

    summary_payload = build_summary_payload(
        session,
        business_result,
        product,
        rate_card,
        distributions,
        benefits,
        results,
    )
    proposal = summary_payload.get("financial_proposal")
    if not proposal:
        raise HTTPException(status_code=404, detail="Financial proposal not available")

    pdf_bytes = generate_financial_proposal_pdf(proposal)
    filename = proposal.get("download_filename") or "financial_proposal.pdf"
    disposition = "inline" if preview else "attachment"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )
