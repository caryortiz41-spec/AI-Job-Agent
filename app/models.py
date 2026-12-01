from sqlalchemy import Column, Integer, String, Float, DateTime
from datetime import datetime, timezone
from app.database import Base

class Job(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)
    company = Column(String)
    location = Column(String)
    salary_min = Column(Integer)
    salary_max = Column(Integer)
    url = Column(String, unique=True)
    match_score = Column(Float)
    match_explanation = Column(String)
    description = Column(String)
    source = Column(String)
    category = Column(String)
    application_notes = Column(String)
    applied_date = Column(String)
    follow_up_date = Column(String)
    status = Column(String, default="New")
    dismissed_at = Column(String, nullable=True)
    dismissal_revision = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc)
    )
