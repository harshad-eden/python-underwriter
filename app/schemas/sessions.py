from pydantic import BaseModel
from typing import Optional
from datetime import datetime
from app.schemas.calculate import (
    BenefitInput,
    LoadingFactorsInput,
    DiscountInput,
    ExcessOfLossInput,
)


class CreateSessionRequest(BaseModel):
    business_id: str
    product_id: str


class BootstrapSessionRequest(BaseModel):
    business_id: str


class SessionResponse(BaseModel):
    id: str
    business_id: str
    product_id: str
    status: str
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class BenefitConfigItem(BaseModel):
    benefit_type: str       # "inpatient" | "outpatient" | "dental" | "optical" | "maternity"
    is_enabled: bool
    cover_limit: Optional[str] = None
    scheme: str = "Insured" # "Insured" | "Fund-Managed"


class SaveBenefitsRequest(BaseModel):
    category: str
    benefits: list[BenefitConfigItem]


class DiscountConfig(BaseModel):
    type: str   # "percentage" | "value"
    value: float = 0


class LoadingFactors(BaseModel):
    age_distribution: Optional[dict] = None
    service_providers: Optional[dict] = None


class ExcessOfLossConfig(BaseModel):
    enabled: bool = False
    scheme: str = "Insured"
    attachment_point: Optional[float] = None
    limit_of_liability: Optional[float] = None


class SaveAdjustmentsRequest(BaseModel):
    category: str
    loading_factors: Optional[LoadingFactors] = None
    discount: Optional[DiscountConfig] = None
    excess_of_loss: Optional[ExcessOfLossConfig] = None


class RecalculateSessionRequest(BaseModel):
    category: str
    benefits: list[BenefitInput]
    loading_factors: Optional[LoadingFactorsInput] = None
    discount: Optional[DiscountInput] = None
    excess_of_loss: Optional[ExcessOfLossInput] = None
