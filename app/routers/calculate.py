"""
Premium calculation endpoint.

POST /api/underwriting/calculate

This is the most important endpoint. It:
1. Reads member distribution from DB (stored at client detail load)
2. Fetches rate card from Next.js /api/product/rate-card
3. Runs all premium calculations
4. Returns the full breakdown — frontend just displays the numbers
"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.db import get_db
from app.models.quote_session import MemberDistribution, SessionResult
from app.schemas.calculate import CalculateRequest, CalculateResponse
from app.services.premium import calculate_premiums
from app.services.nextjs_api import get_rate_card

router = APIRouter(prefix="/api/underwriting", tags=["calculate"])


@router.post("/calculate", response_model=CalculateResponse)
async def calculate(payload: CalculateRequest, db: Session = Depends(get_db)):
    """
    Triggered every time the user changes an input on the adjustments page.
    - Dropdowns: call immediately
    - Number inputs: frontend debounces ~500ms before calling
    """
    # 1. Load member distribution from DB
    distributions = (
        db.query(MemberDistribution)
        .filter(
            MemberDistribution.session_id == payload.session_id,
            MemberDistribution.category == payload.category,
        )
        .all()
    )

    if not distributions:
        raise HTTPException(
            status_code=404,
            detail=f"No member distribution found for session {payload.session_id}, category {payload.category}. "
                   "Make sure the client detail page was loaded first.",
        )

    # Build a flat member count dict: {"M": 10, "M+1": 5, ...}
    member_counts: dict[str, int] = {}
    for dist in distributions:
        member_counts.update(dist.group_summary)

    # 2. Fetch rate card from Next.js (replaces full rate card fetched to browser)
    #    We need the product_id — get it from the session
    from app.models.quote_session import QuoteSession
    session = db.query(QuoteSession).filter(QuoteSession.id == payload.session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    rate_card = await get_rate_card(session.product_id)

    # 3. Run all calculations on the backend
    result = calculate_premiums(
        benefits=payload.benefits,
        member_counts=member_counts,
        rate_card=rate_card,
        loading_factors=payload.loading_factors,
        discount=payload.discount,
        excess_of_loss=payload.excess_of_loss,
    )

    # 4. Store the latest calculated result against the session
    existing = (
        db.query(SessionResult)
        .filter(
            SessionResult.session_id == payload.session_id,
            SessionResult.category == payload.category,
        )
        .first()
    )
    if existing:
        existing.premium_breakdown = result.model_dump()
    else:
        db.add(
            SessionResult(
                session_id=payload.session_id,
                category=payload.category,
                premium_breakdown=result.model_dump(),
            )
        )
    db.commit()

    return result
