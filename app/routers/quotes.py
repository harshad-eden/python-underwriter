"""
Quote finalization, submission, and listing.

POST /api/underwriting/sessions/{id}/finalize     → generate quote + treaty check
POST /api/underwriting/quotes/{id}/submit-to-sales → full sales submission
GET  /api/underwriting/quotes                      → thin proxy (quotes listing)
GET  /api/underwriting/quotes/{id}/timeline        → thin proxy
POST /api/underwriting/quotes/{id}/timeline        → thin proxy
"""

import asyncio
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from sqlalchemy.orm import Session
from typing import Optional
from app.db import get_db
from app.models.quote_session import QuoteSession, SessionResult, Quote, MemberDistribution, SessionBenefit
from app.services.sales_api import (
    get_businesses,
    submit_quote_document,
    submit_quote_financials,
)
from app.services.cas_api import NoTreatyRulesConfigured, check_treaty_compliance
from app.services.nextjs_api import get_product, get_rate_card
from app.services.sales_api import get_business_detail
from app.services.proposal_pdf import generate_financial_proposal_pdf
from app.services.sales_quote_payload import build_sales_quote_payload
from app.services.summary import build_quote_state, build_summary_payload
import httpx
from app.config import settings

router = APIRouter(prefix="/api/underwriting", tags=["quotes"])


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _build_treaty_check_payload(
    *,
    premium_amount: float,
    covered_lives: int,
    compliance: dict | None = None,
    error: str | None = None,
    status: str | None = None,
    requires_review: bool | None = None,
    compliant: bool | None = None,
    raw_response: dict | None = None,
) -> dict:
    if status:
        return {
            "status": status,
            "requires_review": bool(requires_review),
            "checked_at": _utc_now_iso(),
            "premium_amount": premium_amount,
            "covered_lives": covered_lives,
            "compliant": compliant,
            "violations": [],
            "error": error,
            "raw_response": raw_response,
        }

    if error:
        return {
            "status": "CHECK_FAILED",
            "requires_review": True,
            "checked_at": _utc_now_iso(),
            "premium_amount": premium_amount,
            "covered_lives": covered_lives,
            "compliant": None,
            "violations": [],
            "error": error,
            "raw_response": None,
        }

    compliant = bool((compliance or {}).get("compliant", True))
    violations = (compliance or {}).get("violations") or []
    return {
        "status": "COMPLIANT" if compliant else "NON_COMPLIANT",
        "requires_review": not compliant,
        "checked_at": _utc_now_iso(),
        "premium_amount": premium_amount,
        "covered_lives": covered_lives,
        "compliant": compliant,
        "violations": violations,
        "error": None,
        "raw_response": compliance,
    }


def _build_finalize_response(quote: Quote) -> dict:
    return build_quote_state(quote) or {}


def _commit_quote_meta(db: Session, quote: Quote, meta: dict) -> None:
    quote.meta_data = meta
    if isinstance(meta.get("summary"), dict):
        quote_state = build_quote_state(quote) or {}
        quote.meta_data = {
            **meta,
            "summary": {
                **meta["summary"],
                "quote": quote_state,
            },
        }
    db.commit()
    db.refresh(quote)


def _build_submission_state(
    quote: Quote,
    *,
    comments: str,
    status: str,
    attempted_at: str,
    submitted_at: str | None = None,
    blocked_reason: str | None = None,
    error: str | None = None,
    document_response: dict | None = None,
    financials_response: dict | None = None,
) -> dict:
    meta = quote.meta_data if isinstance(quote.meta_data, dict) else {}
    previous = meta.get("submission") if isinstance(meta.get("submission"), dict) else {}
    return {
        "status": status,
        "submitted_to_sales": status == "SUBMITTED",
        "attempted_at": attempted_at,
        "submitted_at": submitted_at or previous.get("submitted_at"),
        "comments": comments,
        "blocked_reason": blocked_reason,
        "error": error,
        "document_response": document_response,
        "financials_response": financials_response,
    }


async def _load_summary_payload_for_session(
    session: QuoteSession,
    db: Session,
) -> dict:
    results = (
        db.query(SessionResult)
        .filter(SessionResult.session_id == session.id)
        .all()
    )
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

    business_data = await get_business_detail(session.business_id)
    if not business_data.get("success"):
        raise HTTPException(status_code=404, detail="Business not found")

    product, rate_card = await asyncio.gather(
        get_product(session.product_id),
        get_rate_card(session.product_id),
    )
    return build_summary_payload(
        session,
        business_data["result"],
        product,
        rate_card,
        distributions,
        benefits,
        results,
    )


# --- Finalize (generate quote + treaty check) ---

@router.post("/sessions/{session_id}/finalize")
async def finalize_session(session_id: str, db: Session = Depends(get_db)):
    """
    Generates a quote number, saves the quote, and runs the CAS treaty compliance check.
    Replaces: POST /api/quotes + direct browser call to CAS API.
    """
    session = db.query(QuoteSession).filter(QuoteSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if session.quote:
        # Already finalized — return existing quote
        return _build_finalize_response(session.quote)

    results = (
        db.query(SessionResult)
        .filter(SessionResult.session_id == session_id)
        .all()
    )
    benefits = (
        db.query(SessionBenefit)
        .filter(SessionBenefit.session_id == session_id)
        .all()
    )

    enabled_categories = {benefit.category for benefit in benefits if benefit.is_enabled}
    calculated_categories = {
        result.category
        for result in results
        if result.premium_breakdown
    }
    missing_categories = sorted(enabled_categories - calculated_categories)
    if missing_categories:
        raise HTTPException(
            status_code=400,
            detail=(
                "Cannot generate quote before recalculation is complete for: "
                + ", ".join(missing_categories)
            ),
        )

    summary_payload = await _load_summary_payload_for_session(session, db)
    total_premium = float(summary_payload.get("quote_amount") or 0)
    member_counts = summary_payload.get("member_counts") or {}
    covered_lives = int(member_counts.get("totalMembers") or 0)

    if not summary_payload.get("summary_data"):
        raise HTTPException(status_code=400, detail="Summary data is missing for this session")
    if total_premium <= 0:
        raise HTTPException(status_code=400, detail="Quote amount must be greater than zero")

    # Generate quote number
    quote_number = f"QT-{str(uuid.uuid4())[:8].upper()}"

    # Save quote
    quote = Quote(
        session_id=session_id,
        quote_number=quote_number,
        business_id=session.business_id,
        product_id=session.product_id,
        quote_amount=total_premium,
        status="QUOTE_CREATED",
        meta_data={
            "summary": summary_payload,
            "finalization": {
                "finalized_at": _utc_now_iso(),
                "covered_lives": covered_lives,
                "quote_amount": total_premium,
            },
            "categories": [
                {
                    "category": r.category,
                    "premium_breakdown": r.premium_breakdown,
                    "loading_factors": r.loading_factors,
                    "discount": r.discount,
                    "excess_of_loss": r.excess_of_loss,
                }
                for r in results
            ],
        },
    )
    db.add(quote)
    session.status = "FINALIZED"
    db.commit()
    db.refresh(quote)

    # Run treaty compliance check
    treaty_check_payload = _build_treaty_check_payload(
        premium_amount=total_premium,
        covered_lives=covered_lives,
        error="Treaty check has not run",
    )
    try:
        compliance = await check_treaty_compliance(
            business_id=session.business_id,
            quote_number=quote_number,
            product_id=session.product_id,
            premium_amount=total_premium,
            covered_lives=covered_lives,
        )
        treaty_check_payload = _build_treaty_check_payload(
            premium_amount=total_premium,
            covered_lives=covered_lives,
            compliance=compliance,
        )
    except NoTreatyRulesConfigured as e:
        treaty_check_payload = _build_treaty_check_payload(
            premium_amount=total_premium,
            covered_lives=covered_lives,
            status="NOT_CONFIGURED",
            requires_review=False,
            compliant=None,
            error=None,
            raw_response={"message": str(e)},
        )
    except Exception as e:
        # Treaty check failure is non-blocking
        print(f"Treaty compliance check failed: {e}")
        treaty_check_payload = _build_treaty_check_payload(
            premium_amount=total_premium,
            covered_lives=covered_lives,
            error=str(e),
        )

    quote.treaty_compliant = treaty_check_payload.get("compliant")
    quote.treaty_violations = treaty_check_payload.get("violations")
    meta = {
        **(quote.meta_data or {}),
        "treaty_check": treaty_check_payload,
    }
    _commit_quote_meta(db, quote, meta)

    return _build_finalize_response(quote)


# --- Submit to Sales ---

@router.post("/quotes/{quote_id}/submit-to-sales")
async def submit_to_sales(quote_id: str, request: Request, db: Session = Depends(get_db)):
    """
    Full Sales submission orchestration.
    Replaces: 2 direct Sales API calls + all data transformation in the modal.
    Frontend only sends { comments }.
    """
    body = await request.json()
    comments = body.get("comments", "")

    quote = db.query(Quote).filter(Quote.id == quote_id).first()
    if not quote:
        raise HTTPException(status_code=404, detail="Quote not found")

    if quote.status == "SUBMITTED":
        return {
            "success": True,
            "message": "Already submitted",
            **_build_finalize_response(quote),
        }

    # Build financial data from stored metadata
    meta = quote.meta_data if isinstance(quote.meta_data, dict) else {}
    attempted_at = _utc_now_iso()

    summary_payload = (meta.get("summary") or {}) if isinstance(meta, dict) else {}
    proposal = summary_payload.get("financial_proposal")
    if not proposal and quote.session:
        summary_payload = await _load_summary_payload_for_session(quote.session, db)
        meta["summary"] = summary_payload
        _commit_quote_meta(db, quote, meta)
        proposal = summary_payload.get("financial_proposal")

    if not proposal:
        raise HTTPException(status_code=400, detail="Financial proposal not available")

    product = await get_product(quote.product_id)
    sales_quote_payload = build_sales_quote_payload(
        quote_number=quote.quote_number,
        business_name=summary_payload.get("business_name") or proposal.get("client_name") or "Client",
        summary_payload=summary_payload,
        product=product,
        created_at=attempted_at,
        updated_at=attempted_at,
    )
    meta["sales_submission_payload"] = sales_quote_payload
    meta["submission"] = _build_submission_state(
        quote,
        comments=comments,
        status="PENDING",
        attempted_at=attempted_at,
    )
    _commit_quote_meta(db, quote, meta)

    pdf_bytes = generate_financial_proposal_pdf(proposal)

    # Call 1: POST PDF + comments to Sales API
    try:
        document_response = await submit_quote_document(
            business_id=quote.business_id,
            quote_id=quote.id,
            comments=comments,
            pdf_bytes=pdf_bytes,
        )
    except Exception as e:
        meta["submission"] = _build_submission_state(
            quote,
            comments=comments,
            status="DOCUMENT_FAILED",
            attempted_at=attempted_at,
            error=str(e),
        )
        _commit_quote_meta(db, quote, meta)
        raise HTTPException(status_code=502, detail=f"Failed to submit document to Sales API: {e}")

    # Call 2: POST financial data to Sales API
    try:
        financials_response = await submit_quote_financials(
            business_id=quote.business_id,
            quote_id=quote.id,
            financial_data=sales_quote_payload,
        )
    except Exception as e:
        meta["submission"] = _build_submission_state(
            quote,
            comments=comments,
            status="FINANCIALS_FAILED",
            attempted_at=attempted_at,
            error=str(e),
            document_response=document_response,
        )
        _commit_quote_meta(db, quote, meta)
        raise HTTPException(status_code=502, detail=f"Failed to submit financials to Sales API: {e}")

    # Update status
    quote.status = "SUBMITTED"
    if quote.session:
        quote.session.status = "SUBMITTED"
    meta["submission"] = _build_submission_state(
        quote,
        comments=comments,
        status="SUBMITTED",
        attempted_at=attempted_at,
        submitted_at=_utc_now_iso(),
        document_response=document_response,
        financials_response=financials_response,
    )
    _commit_quote_meta(db, quote, meta)

    return {
        "success": True,
        "message": "Quote submitted to sales successfully",
        **_build_finalize_response(quote),
    }


# --- Quotes listing (thin proxy) ---

@router.get("/quotes")
async def list_quotes(
    page: int = 0,
    size: int = 20,
    status: str = "QUOTE_CREATED",
    quote_type: str = None,
):
    """Thin proxy to Sales API for the Quotes tab."""
    return await get_businesses(page=page, size=size, status=status, quote_type=quote_type)


# --- Single business quote detail (thin proxy) ---

@router.get("/quotes/{business_id}")
async def get_quote_by_business(business_id: str):
    """Thin proxy: returns quote(s) for a given business ID from Sales API."""
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{settings.SALES_API_URL}/underwriter/quote/{business_id}",
            headers={"Authorization": settings.SALES_TOKEN},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()


# --- Timeline (thin proxy) ---

@router.get("/quotes/{business_id}/timeline")
async def get_timeline(business_id: str):
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{settings.SALES_API_URL}/quotation/writing/activity/{business_id}",
            headers={"Authorization": settings.SALES_TOKEN},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()


@router.post("/quotes/{business_id}/timeline")
async def post_timeline(
    business_id: str,
    quoteId: str = Form(...),
    remarks: str = Form(...),
    file: Optional[UploadFile] = File(None),
):
    """Forwards a timeline message (with optional file attachment) to the Sales API."""
    files_payload = {}
    if file:
        content = await file.read()
        files_payload["file"] = (file.filename, content, file.content_type)

    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{settings.SALES_API_URL}/quotation/writing/activity/{business_id}",
            headers={"Authorization": settings.SALES_TOKEN},
            data={"quoteId": quoteId, "remarks": remarks},
            files=files_payload if files_payload else None,
            timeout=30,
        )
        response.raise_for_status()
        return response.json()
