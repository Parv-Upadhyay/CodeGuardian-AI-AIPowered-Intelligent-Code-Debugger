from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, DateTime, Boolean, ForeignKey, Text
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class ProjectModel(Base):
    __tablename__ = "projects"

    project_id = Column(String, primary_key=True)
    name = Column(String, nullable=False)
    root_path = Column(String, nullable=False, unique=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    sessions = relationship("SessionModel", back_populates="project", cascade="all, delete-orphan")
    issues = relationship("IssueModel", back_populates="project", cascade="all, delete-orphan")


class SessionModel(Base):
    __tablename__ = "sessions"

    session_id = Column(String, primary_key=True)
    project_id = Column(String, ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    start_time = Column(DateTime, default=lambda: datetime.now(timezone.utc))
    end_time = Column(DateTime, nullable=True)
    issues_detected = Column(Integer, default=0)
    issues_resolved = Column(Integer, default=0)
    summary = Column(Text, nullable=True)

    project = relationship("ProjectModel", back_populates="sessions")
    issues = relationship("IssueModel", back_populates="session")


class IssueModel(Base):
    __tablename__ = "issues"

    issue_id = Column(String, primary_key=True)
    project_id = Column(String, ForeignKey("projects.project_id", ondelete="CASCADE"), nullable=False)
    session_id = Column(String, ForeignKey("sessions.session_id", ondelete="SET NULL"), nullable=True)
    file_path = Column(String, nullable=False)
    line_start = Column(Integer, nullable=False)
    line_end = Column(Integer, nullable=False)
    col_start = Column(Integer, default=0)
    col_end = Column(Integer, default=0)
    category = Column(String, nullable=False)
    severity = Column(String, nullable=False)
    confidence = Column(String, nullable=False)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    root_cause = Column(Text, nullable=True)
    source = Column(String, default="AST")
    status = Column(String, default="OPEN")
    evidence = Column(Text, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    project = relationship("ProjectModel", back_populates="issues")
    session = relationship("SessionModel", back_populates="issues")
    fixes = relationship("FixModel", back_populates="issue", cascade="all, delete-orphan")
    feedback = relationship("FeedbackModel", back_populates="issue", cascade="all, delete-orphan")


class FixModel(Base):
    __tablename__ = "fixes"

    fix_id = Column(String, primary_key=True)
    issue_id = Column(String, ForeignKey("issues.issue_id", ondelete="CASCADE"), nullable=False)
    original_code = Column(Text, nullable=False)
    replacement_code = Column(Text, nullable=False)
    diff_patch = Column(Text, nullable=False)
    explanation = Column(Text, nullable=False)
    side_effects = Column(Text, nullable=True)
    iteration = Column(Integer, default=1)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    issue = relationship("IssueModel", back_populates="fixes")
    validations = relationship("ValidationModel", back_populates="fix", cascade="all, delete-orphan")


class ValidationModel(Base):
    __tablename__ = "validations"

    validation_id = Column(String, primary_key=True)
    fix_id = Column(String, ForeignKey("fixes.fix_id", ondelete="CASCADE"), nullable=False)
    status = Column(String, nullable=False)  # VERIFIED, PARTIALLY_VERIFIED, FAILED, NOT_ENOUGH_EVIDENCE
    tests_generated = Column(Integer, default=0)
    tests_passed = Column(Integer, default=0)
    test_output = Column(Text, nullable=True)
    static_checks_passed = Column(Boolean, default=False)
    details = Column(Text, nullable=True)
    validated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    fix = relationship("FixModel", back_populates="validations")


class FeedbackModel(Base):
    __tablename__ = "feedback"

    feedback_id = Column(String, primary_key=True)
    issue_id = Column(String, ForeignKey("issues.issue_id", ondelete="CASCADE"), nullable=False)
    fix_id = Column(String, ForeignKey("fixes.fix_id", ondelete="SET NULL"), nullable=True)
    action = Column(String, nullable=False)  # ACCEPT, REJECT, NOT_USEFUL, FALSE_POSITIVE, ALREADY_FIXED
    comments = Column(Text, nullable=True)
    submitted_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    issue = relationship("IssueModel", back_populates="feedback")
