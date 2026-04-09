"""
Calls to the existing Next.js app for product and rate card data.
These are temporary — when the backend dev consolidates to one DB,
these two functions get replaced with direct SQLAlchemy queries.
"""

import httpx
from app.config import settings


async def get_product(product_id: str) -> dict:
    """Fetches product details from Next.js /api/product."""
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{settings.NEXTJS_INTERNAL_URL}/api/product",
            params={"productId": product_id},
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        return data.get("data", {})


async def get_rate_card(product_id: str) -> dict:
    """
    Fetches the rate card from Next.js /api/product/rate-card.
    Returns the data dict: { "Inpatient": [...], "Outpatient": [...], ... }
    """
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{settings.NEXTJS_INTERNAL_URL}/api/product/rate-card",
            params={"productId": product_id},
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        # Next.js returns { success: true, data: { Inpatient: [...], ... } }
        return data.get("data", data)
