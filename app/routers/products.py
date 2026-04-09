"""
GET /api/product/{product_id}           → full product (proxy, same shape as Next.js /api/product)
GET /api/product/{product_id}/rate-card → rate card   (proxy, same shape as Next.js /api/product/rate-card)
GET /api/product/{product_id}/benefits  → aggregated  (sub-benefits + available limits)
"""

from fastapi import APIRouter, HTTPException
from app.services.nextjs_api import get_product, get_rate_card

router = APIRouter(prefix="/api/product", tags=["products"])


@router.get("/{product_id}")
async def proxy_product(product_id: str):
    """
    Proxy for Next.js /api/product.
    Returns { data: <product> } — same shape so frontend adapters don't change.
    """
    try:
        product = await get_product(product_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Failed to fetch product: {e}")
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return {"data": product}


@router.get("/{product_id}/rate-card")
async def proxy_rate_card(product_id: str):
    """
    Proxy for Next.js /api/product/rate-card.
    Returns { data: { Inpatient: [...], ... } } — same shape.
    """
    try:
        rate_card = await get_rate_card(product_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Failed to fetch rate card: {e}")
    return {"data": rate_card}


@router.get("/{product_id}/benefits")
async def get_product_benefits(product_id: str):
    """
    Aggregates product sub-benefits and available cover limits per benefit category.
    The rate card has the limits; the product has the sub-benefits.
    """
    try:
        product = await get_product(product_id)
        rate_card = await get_rate_card(product_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Failed to fetch product data: {e}")

    if not product or not rate_card:
        raise HTTPException(status_code=404, detail="Product not found")

    benefit_categories = ["inpatient", "outpatient", "dental", "optical", "maternity"]
    result = {}

    for category in benefit_categories:
        category_cap = category.capitalize()

        # Available cover limits from rate card
        rate_card_entries = rate_card.get(category_cap, [])
        available_limits = [str(entry["cover_limit"]) for entry in rate_card_entries if entry.get("cover_limit")]

        # Sub-benefits from product
        sub_benefits = [
            b for b in (product.get("product_benefits") or [])
            if b.get("benefit_category_code", "").lower() == category
        ]

        result[category] = {
            "available_limits": available_limits,
            "sub_benefits": sub_benefits,
        }

    return {
        "product_id": product_id,
        "product_name": product.get("product_name"),
        "currency_code": product.get("currency_code", "KES"),
        "product_rate_factors": product.get("product_rate_factors"),
        "benefits": result,
    }
