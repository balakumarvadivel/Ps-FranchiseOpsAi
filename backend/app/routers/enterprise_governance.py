"""
Module 8.6 — Enterprise Optimization Governance & Evaluation REST API
----------------------------------------------------------------------
Prefix: /api/v1/enterprise-governance
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.database import get_db
from app.models.enterprise_governance import (
    EnterpriseGovernanceIssue,
    EnterpriseGovernancePolicy,
    EnterpriseGovernanceRun,
    EnterprisePolicyVersion,
)
from app.models.user import User
from app.schemas.enterprise_governance import (
    GovernanceIssueActionRequest,
    GovernanceIssueOut,
    GovernancePolicyOut,
    GovernancePolicyVersionOut,
    GovernanceRunCreate,
    GovernanceRunOut,
    PolicyUpdateRequest,
)
from app.services.enterprise_governance.engine import (
    GovernanceConflictError,
    GovernanceError,
    GovernanceForbiddenError,
    GovernanceNotFoundError,
    ensure_default_governance_policies,
    run_enterprise_governance_evaluation,
    transition_governance_issue,
    update_policy,
)

router = APIRouter(prefix="/api/v1/enterprise-governance", tags=["Enterprise Governance"])


def _get_run_or_err(db: Session, run_id: int, current_user: User) -> EnterpriseGovernanceRun:
    run = db.query(EnterpriseGovernanceRun).filter(EnterpriseGovernanceRun.id == run_id).first()
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Governance run not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and not set(run.outlet_ids_json or []).issubset(set(allowed)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this governance run")
    return run


@router.get("/policies", response_model=list[GovernancePolicyOut])
def list_policies(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_default_governance_policies(db)
    return db.query(EnterpriseGovernancePolicy).order_by(EnterpriseGovernancePolicy.id.asc()).all()


@router.get("/policies/{policy_id}", response_model=GovernancePolicyOut)
def get_policy(policy_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_default_governance_policies(db)
    pol = db.query(EnterpriseGovernancePolicy).filter(EnterpriseGovernancePolicy.id == policy_id).first()
    if not pol:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Governance policy not found")
    return pol


@router.get("/policies/{policy_id}/versions", response_model=list[GovernancePolicyVersionOut])
def get_policy_versions(policy_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return (
        db.query(EnterprisePolicyVersion)
        .filter(EnterprisePolicyVersion.policy_id == policy_id)
        .order_by(EnterprisePolicyVersion.version_number.desc())
        .all()
    )


@router.put(
    "/policies/{policy_id}",
    response_model=GovernancePolicyOut,
    dependencies=[Depends(require_role("admin"))],
)
def update_policy_endpoint(
    policy_id: int,
    payload: PolicyUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return update_policy(
            db,
            policy_id=policy_id,
            actor=current_user,
            thresholds=payload.thresholds,
            is_active=payload.is_active,
            is_blocking=payload.is_blocking,
            change_reason=payload.change_reason,
        )
    except GovernanceNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))


@router.post("/runs", response_model=GovernanceRunOut, status_code=status.HTTP_201_CREATED)
def create_governance_run(
    payload: GovernanceRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        run, _ = run_enterprise_governance_evaluation(
            db,
            current_user=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            requested_outlet_ids=payload.outlet_ids,
            region=payload.region,
            title=payload.title,
            idempotency_key=payload.idempotency_key,
        )
        return run
    except GovernanceForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except GovernanceError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/runs", response_model=list[GovernanceRunOut])
def list_governance_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rows = db.query(EnterpriseGovernanceRun).order_by(EnterpriseGovernanceRun.created_at.desc(), EnterpriseGovernanceRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        rows = [r for r in rows if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    return rows[offset: offset + limit]


@router.get("/runs/{run_id}", response_model=GovernanceRunOut)
def get_governance_run(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _get_run_or_err(db, run_id, current_user)


@router.get("/scorecard")
def get_latest_scorecard(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    allowed = scoped_outlet_ids(current_user, db)
    rows = db.query(EnterpriseGovernanceRun).order_by(EnterpriseGovernanceRun.created_at.desc(), EnterpriseGovernanceRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        rows = [r for r in rows if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    if not rows:
        return {"available": False, "scorecard": None}
    return {"available": True, "run_id": rows[0].id, "run_uid": rows[0].run_uid, "scorecard": rows[0].scorecard_json, "monitoring": rows[0].monitoring_json}


@router.get("/issues", response_model=list[GovernanceIssueOut])
def list_issues(
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(EnterpriseGovernanceIssue)
    if status_filter:
        q = q.filter(EnterpriseGovernanceIssue.status == status_filter.upper())
    if severity:
        q = q.filter(EnterpriseGovernanceIssue.severity == severity.lower())
    rows = q.order_by(EnterpriseGovernanceIssue.created_at.desc(), EnterpriseGovernanceIssue.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        rows = [r for r in rows if r.outlet_id in aset]
    return rows[:limit]


def _handle_issue_transition(db: Session, issue_id: int, target: str, payload: GovernanceIssueActionRequest, current_user: User):
    try:
        return transition_governance_issue(
            db,
            issue_id=issue_id,
            target_status=target,
            actor=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            reason=payload.reason,
        )
    except GovernanceNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    except GovernanceForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except GovernanceConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))


@router.post("/issues/{issue_id}/acknowledge", response_model=GovernanceIssueOut, dependencies=[Depends(require_role("admin", "regional_manager"))])
def acknowledge_issue(issue_id: int, payload: GovernanceIssueActionRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _handle_issue_transition(db, issue_id, "ACKNOWLEDGED", payload, current_user)


@router.post("/issues/{issue_id}/start-remediation", response_model=GovernanceIssueOut, dependencies=[Depends(require_role("admin", "regional_manager"))])
def start_remediation(issue_id: int, payload: GovernanceIssueActionRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _handle_issue_transition(db, issue_id, "IN_PROGRESS", payload, current_user)


@router.post("/issues/{issue_id}/resolve", response_model=GovernanceIssueOut, dependencies=[Depends(require_role("admin", "regional_manager"))])
def resolve_issue(issue_id: int, payload: GovernanceIssueActionRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _handle_issue_transition(db, issue_id, "RESOLVED", payload, current_user)


@router.post("/issues/{issue_id}/accept-risk", response_model=GovernanceIssueOut, dependencies=[Depends(require_role("admin"))])
def accept_issue_risk(issue_id: int, payload: GovernanceIssueActionRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _handle_issue_transition(db, issue_id, "ACCEPTED_RISK", payload, current_user)
