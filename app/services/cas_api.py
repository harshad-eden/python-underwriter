"""CAS treaty compliance API calls."""

import httpx
from app.config import settings


class NoTreatyRulesConfigured(Exception):
    """Raised when CAS has no treaty rules configured for the current treaty."""


def _extract_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except Exception:
        return response.text or f"CAS request failed with status {response.status_code}"

    result = payload.get("result") if isinstance(payload, dict) else None
    if isinstance(result, dict) and result.get("message"):
        return str(result["message"])
    if isinstance(payload, dict) and payload.get("message"):
        return str(payload["message"])
    return response.text or f"CAS request failed with status {response.status_code}"


async def check_treaty_compliance(
    business_id: str,
    quote_number: str,
    product_id: str,
    premium_amount: float,
    covered_lives: int = 0,
) -> dict:
    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{settings.CAS_API_URL}/treaty/check-treaty-compliance",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.CAS_TOKEN}",
            },
            json={
                "quote_id": quote_number,
                "premium_amount": premium_amount,
                "covered_lives": covered_lives,
            },
            timeout=30,
        )
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            message = _extract_error_message(response)
            if (
                response.status_code == 403
                and "no treaty rules found" in message.lower()
            ):
                raise NoTreatyRulesConfigured(message) from exc
            raise RuntimeError(message) from exc

        data = response.json()
        return data.get("result", data)
