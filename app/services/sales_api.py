"""
All calls to the external Sales API go through here.
The frontend never touches the Sales API directly.
"""

import httpx
from app.config import settings

HEADERS = {"Authorization": settings.SALES_TOKEN}


async def get_businesses(
    page: int = 0,
    size: int = 10,
    status: str = None,
    quote_type: str = None,
) -> dict:
    params = {"page": page, "size": size}
    if status:
        params["status"] = status
    if quote_type:
        params["quoteType"] = quote_type

    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{settings.SALES_API_URL}/quotation/writing/all",
            headers=HEADERS,
            params=params,
            timeout=30,
        )
        response.raise_for_status()
        return response.json()


async def get_business_detail(business_id: str) -> dict:
    async with httpx.AsyncClient() as client:
        response = await client.get(
            f"{settings.SALES_API_URL}/quotation/writing/{business_id}",
            headers=HEADERS,
            timeout=30,
        )
        response.raise_for_status()
        return response.json()


async def submit_quote_document(business_id: str, quote_id: str, comments: str, pdf_bytes: bytes) -> dict:
    """POST PDF + comments to Sales API (first of two submission calls)."""
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{settings.SALES_API_URL}/quotation/writing/{business_id}/{quote_id}",
            headers=HEADERS,
            files={"file": ("financial_proposal.pdf", pdf_bytes, "application/pdf")},
            data={"comment": comments},
            timeout=60,
        )
        response.raise_for_status()
        return response.json()


async def submit_quote_financials(business_id: str, quote_id: str, financial_data: dict) -> dict:
    """POST financial data to Sales API (second of two submission calls)."""
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{settings.SALES_API_URL}/underwriter/quote/{business_id}/{quote_id}",
            headers={**HEADERS, "Content-Type": "application/json"},
            json=financial_data,
            timeout=60,
        )
        response.raise_for_status()
        return response.json()
