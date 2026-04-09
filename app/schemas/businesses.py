from pydantic import BaseModel
from typing import Any


class BusinessListResponse(BaseModel):
    success: bool
    result: Any  # pass-through from Sales API


class MemberDistributionItem(BaseModel):
    category: str
    group_summary: dict[str, int]
    total: int


class ClientDetailResponse(BaseModel):
    client: dict[str, Any]
    member_distribution: list[MemberDistributionItem]
