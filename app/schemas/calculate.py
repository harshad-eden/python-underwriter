from pydantic import BaseModel
from typing import Optional


class BenefitInput(BaseModel):
    type: str           # "inpatient" | "outpatient" | "dental" | "optical" | "maternity"
    cover_limit: str    # matches rate card key e.g. "500000"
    scheme: str         # "Insured" | "Fund-Managed"
    enabled: bool


class AgeDistributionFactor(BaseModel):
    enabled: bool
    bracket: Optional[str] = None   # e.g. "36-45"
    factor: Optional[float] = 1.0


class ServiceProviderFactor(BaseModel):
    enabled: bool
    tier: Optional[str] = None      # "Tier 1" | "Tier 2" | "Tier 3"
    factor: Optional[float] = 1.0


class LoadingFactorsInput(BaseModel):
    age_distribution: Optional[AgeDistributionFactor] = None
    service_providers: Optional[ServiceProviderFactor] = None


class DiscountInput(BaseModel):
    type: str = "percentage"    # "percentage" | "value"
    value: float = 0


class ExcessOfLossInput(BaseModel):
    enabled: bool = False
    scheme: str = "Insured"
    attachment_point: Optional[float] = None
    limit_of_liability: Optional[float] = None


class CalculateRequest(BaseModel):
    session_id: str
    category: str
    benefits: list[BenefitInput]
    loading_factors: Optional[LoadingFactorsInput] = None
    discount: Optional[DiscountInput] = None
    excess_of_loss: Optional[ExcessOfLossInput] = None


# --- Response shapes ---

class BenefitPremiumResult(BaseModel):
    benefit: str
    cover_limit: float
    scheme: str
    base_premium: float


class InsuredSummary(BaseModel):
    per_benefit: dict[str, float]
    base_premium: float
    age_adjustment: float               # age distribution adjustment amount
    service_provider_adjustment: float  # service provider adjustment amount
    adjustments: float                  # total = age + service_provider
    adjusted_premium: float
    discount: float
    grand_total: float


class FundManagedBenefitDetail(BaseModel):
    would_be_premium: float
    adjusted_would_be_premium: float   # after loading factors applied (sequential)
    fund_amount: float                 # 70% of adjusted_would_be_premium
    admin_fee_per_member_rate: float
    administration_fee: float
    vat: float
    fund_management_fee: float
    total_cost: float


class FundManagedSummary(BaseModel):
    per_benefit: dict[str, float]
    per_benefit_detail: dict[str, FundManagedBenefitDetail]
    fund_amount: float    # total 70% fund amount across all fund-managed benefits
    admin_fee: float      # total_people × 1500 (actual headcount, not group count)
    vat: float            # always 0 on adjustment page — VAT added on summary page
    total: float          # fund_amount + admin_fee


class ExcessOfLossSummary(BaseModel):
    scheme: str
    attachment_point: float
    limit_of_liability: float
    rate: float
    number_of_families: int
    premium: float
    total_xol_premium: float


class CalculateResponse(BaseModel):
    insured: InsuredSummary
    fund_managed: FundManagedSummary
    excess_of_loss: Optional[ExcessOfLossSummary] = None
    grand_total_premium: float
