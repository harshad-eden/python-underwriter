"""
Business listing and client detail endpoints.

GET /api/underwriting/businesses         → thin proxy to Sales API
GET /api/underwriting/businesses/{id}    → display payload for client detail page
"""

from fastapi import APIRouter, HTTPException, Query
from app.services.sales_api import get_businesses, get_business_detail

router = APIRouter(prefix="/api/underwriting/businesses", tags=["businesses"])


@router.get("")
async def list_businesses(
    page: int = Query(0),
    size: int = Query(10),
    status: str = Query(None),
    quote_type: str = Query(None),
):
    """
    Thin proxy — forwards to Sales API and returns the result as-is.
    Frontend calls this instead of calling Sales API directly.
    """
    return await get_businesses(page=page, size=size, status=status, quote_type=quote_type)


@router.get("/{business_id}")
async def get_client_detail(business_id: str):
    """
    Thin display payload for the client detail page.
    Session creation is handled separately by the bootstrap endpoint when
    the underwriter clicks "Prepare Quote".
    """
    data = await get_business_detail(business_id)

    if not data.get("success"):
        raise HTTPException(status_code=404, detail="Business not found")

    result = data["result"]

    # Extract member distribution from the member template
    member_template = result.get("member_template_record", {}).get("member_template") or []

    member_distribution = []
    for item in member_template:
        category = item.get("category", "").strip()
        if not category:
            continue
        member_distribution.append({
            "category": category,
            "group_summary": item.get("group_summary", {}),
            "total": item.get("total", 0),
        })

    return {
        "client": result,
        "member_distribution": member_distribution,
    }
