"""
SQLAlchemy models for the underwriting module.

Tables owned by this backend:
  - quote_sessions         : one draft per (business_id, underwriter)
  - member_distribution    : snapshot of member counts stored at client detail load
  - session_benefits       : benefit configuration per session + category
  - session_results        : calculated premium result stored after adjustments step
  - quotes                 : finalized quotes (quote number, status, metadata)
"""

import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    String,
    Integer,
    Float,
    Boolean,
    DateTime,
    ForeignKey,
    JSON,
    Text,
)
from sqlalchemy.orm import relationship
from app.db import Base


def _now():
    return datetime.now(timezone.utc)


def _uuid():
    return str(uuid.uuid4())


class QuoteSession(Base):
    __tablename__ = "quote_sessions"

    id = Column(String, primary_key=True, default=_uuid)
    business_id = Column(String, nullable=False, index=True)
    product_id = Column(String, nullable=False)
    status = Column(String, default="DRAFT")  # DRAFT | FINALIZED | SUBMITTED
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    member_distribution = relationship(
        "MemberDistribution", back_populates="session", cascade="all, delete-orphan"
    )
    benefits = relationship(
        "SessionBenefit", back_populates="session", cascade="all, delete-orphan"
    )
    results = relationship(
        "SessionResult", back_populates="session", cascade="all, delete-orphan"
    )
    quote = relationship(
        "Quote", back_populates="session", uselist=False, cascade="all, delete-orphan"
    )


class MemberDistribution(Base):
    """
    Snapshot of member counts per category, stored when the underwriter
    opens the client detail page. The calculate endpoint reads from here —
    it never receives member counts from the frontend.
    """

    __tablename__ = "member_distribution"

    id = Column(String, primary_key=True, default=_uuid)
    session_id = Column(String, ForeignKey("quote_sessions.id"), nullable=False)
    category = Column(String, nullable=False)   # e.g. "Employees", "Management"
    group_summary = Column(JSON, nullable=False) # e.g. {"M": 10, "M+1": 5, ...}
    total = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_now)

    session = relationship("QuoteSession", back_populates="member_distribution")


class SessionBenefit(Base):
    """
    Benefit configuration chosen by the underwriter at the risk assessment step.
    One row per session + category + benefit type.
    """

    __tablename__ = "session_benefits"

    id = Column(String, primary_key=True, default=_uuid)
    session_id = Column(String, ForeignKey("quote_sessions.id"), nullable=False)
    category = Column(String, nullable=False)       # e.g. "Employees"
    benefit_type = Column(String, nullable=False)   # e.g. "inpatient"
    is_enabled = Column(Boolean, default=True)
    cover_limit = Column(String, nullable=True)     # stored as string to match rate card keys
    scheme = Column(String, default="Insured")      # "Insured" | "Fund-Managed"
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    session = relationship("QuoteSession", back_populates="benefits")


class SessionResult(Base):
    """
    Calculated premium result stored after the adjustments step.
    The summary page reads from here — it does not recalculate.
    """

    __tablename__ = "session_results"

    id = Column(String, primary_key=True, default=_uuid)
    session_id = Column(String, ForeignKey("quote_sessions.id"), nullable=False)
    category = Column(String, nullable=False)
    loading_factors = Column(JSON, nullable=True)   # age distribution, service providers
    discount = Column(JSON, nullable=True)          # { type, value }
    excess_of_loss = Column(JSON, nullable=True)    # XOL config
    premium_breakdown = Column(JSON, nullable=True) # full result from calculate endpoint
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    session = relationship("QuoteSession", back_populates="results")


class Quote(Base):
    """
    Finalized quote record created when the underwriter clicks Generate Quote.
    """

    __tablename__ = "quotes"

    id = Column(String, primary_key=True, default=_uuid)
    session_id = Column(String, ForeignKey("quote_sessions.id"), nullable=False, unique=True)
    quote_number = Column(String, nullable=False, unique=True)
    business_id = Column(String, nullable=False)
    product_id = Column(String, nullable=False)
    quote_amount = Column(Float, nullable=True)
    status = Column(String, default="QUOTE_CREATED")  # QUOTE_CREATED | SUBMITTED
    treaty_compliant = Column(Boolean, nullable=True)
    treaty_violations = Column(JSON, nullable=True)
    meta_data = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_now)
    updated_at = Column(DateTime(timezone=True), default=_now, onupdate=_now)

    session = relationship("QuoteSession", back_populates="quote")
