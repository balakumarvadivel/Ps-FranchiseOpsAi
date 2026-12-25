import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.database import get_db
from app.models.user import User, Outlet
from app.models.sales import Sale
from app.models.marketing_audit import Audit
from app.models.ai import Recommendation
from app.models.governance import DecisionAuditLog, RecommendationSource
from app.schemas.recommendations import (
    RecommendationOut, RecommendationDetailOut, RecommendationStatusUpdate,
)
from app.services.ai.health_score import compute_outlet_health_score
from app.services.ai.recommender import recommend_for_outlet, recommend_audit
from app.services.audit_trail import record_audit_event
from app.services.inventory_recommendations import inventory_recommendation_objects
from app.services.realtime import broker

router = APIRouter(prefix="/api/v1/recommendations", tags=["Business Recommendation Engine"])

ALLOWED_RECOMMENDATION_STATUSES = frozenset({
    "open", "proposed", "accepted", "in_progress", "resolved", "dismissed", "expired", "superseded",
})


@router.get("", response_model=list[RecommendationOut])
def list_recommendations(
    priority: Optional[str] = None,
    status_filter: Optional[str] = None,
    risk_class: Optional[str] = None,
    source_agent: Optional[str] = None,
    outlet_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    query = db.query(Recommendation)
    if allowed is not None:
        query = query.filter(Recommendation.outlet_id.in_(allowed) | Recommendation.outlet_id.is_(None))
    if priority:
        query = query.filter(Recommendation.priority == priority)
    if status_filter:
        query = query.filter(Recommendation.status == status_filter)
    if risk_class:
        query = query.filter(Recommendation.risk_class == risk_class)
    if source_agent:
        query = query.filter(Recommendation.source_agent == source_agent)
    if outlet_id:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        query = query.filter(Recommendation.outlet_id == outlet_id)

    priority_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    rows = query.all()
    return sorted(rows, key=lambda r: priority_rank.get(r.priority, 9))


@router.get("/{recommendation_id}", response_model=RecommendationDetailOut)
def get_recommendation_detail(
    recommendation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rec = db.query(Recommendation).filter(Recommendation.id == recommendation_id).first()
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and rec.outlet_id is not None and rec.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this recommendation")

    audit_rows = (
        db.query(DecisionAuditLog)
        .filter(
            DecisionAuditLog.entity_type == "recommendation",
            DecisionAuditLog.entity_id == rec.id,
        )
        .order_by(DecisionAuditLog.created_at.desc(), DecisionAuditLog.id.desc())
        .all()
    )
    out = RecommendationDetailOut.model_validate(rec)
    out.audit_history = [
        {
            "id": a.id,
            "event_name": a.event_name,
            "actor_type": a.actor_type,
            "actor_label": a.actor_label,
            "from_state": a.from_state,
            "to_state": a.to_state,
            "reason": a.reason,
            "metadata": a.metadata_json or {},
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in audit_rows
    ]
    return out


@router.put("/{recommendation_id}/status", response_model=RecommendationOut)
def update_recommendation_status(
    recommendation_id: int,
    payload: RecommendationStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rec = db.query(Recommendation).filter(Recommendation.id == recommendation_id).first()
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")

    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and rec.outlet_id is not None and rec.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this recommendation")

    if payload.status not in ALLOWED_RECOMMENDATION_STATUSES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid status value")

    prev_status = rec.status
    rec.status = payload.status
    record_audit_event(
        db,
        entity_type="recommendation",
        entity_id=rec.id,
        event_name="recommendation.status_changed",
        actor_type="user",
        actor_label=current_user.full_name,
        actor_user_id=current_user.id,
        outlet_id=rec.outlet_id,
        correlation_id=rec.correlation_id,
        from_state=prev_status,
        to_state=payload.status,
        reason=payload.reason,
    )
    db.commit()
    db.refresh(rec)

    broker.publish(
        "recommendation.updated",
        {"id": rec.id, "title": rec.title, "status": rec.status, "previous_status": prev_status},
        outlet_id=rec.outlet_id, source=f"user:{current_user.id}", correlation_id=rec.correlation_id,
    )
    return rec


@router.post("/refresh", dependencies=[Depends(require_role("admin", "regional_manager"))])
def refresh_recommendations(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Non-destructive recommendation refresh:
    Previously 'open' recommendations in scope are marked 'superseded'
    (preserving history, foreign keys, and audit continuity) instead of
    being hard-deleted.
    """
    allowed = scoped_outlet_ids(current_user, db)
    corr_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)

    stale_query = db.query(Recommendation).filter(Recommendation.status == "open")
    if allowed is not None:
        stale_query = stale_query.filter(Recommendation.outlet_id.in_(allowed))
    stale_rows = stale_query.all()
    stale_by_key = {(r.outlet_id, r.title): r for r in stale_rows}

    for old in stale_rows:
        old.status = "superseded"
        record_audit_event(
            db,
            entity_type="recommendation",
            entity_id=old.id,
            event_name="recommendation.superseded",
            actor_type="user",
            actor_label=current_user.full_name,
            actor_user_id=current_user.id,
            outlet_id=old.outlet_id,
            correlation_id=corr_id,
            from_state="open",
            to_state="superseded",
            reason="Superseded by recommendation engine refresh.",
        )

    today = date.today()
    window_start = today - timedelta(days=30)
    prev_start = window_start - timedelta(days=30)

    outlets_query = db.query(Outlet)
    if allowed is not None:
        outlets_query = outlets_query.filter(Outlet.id.in_(allowed))
    outlets = outlets_query.all()
    new_recs = []

    for outlet in outlets:
        health = compute_outlet_health_score(db, outlet.id)
        current = float(
            db.query(func.coalesce(func.sum(Sale.total_amount), 0))
            .filter(Sale.outlet_id == outlet.id, Sale.sale_date >= window_start)
            .scalar() or 0
        )
        previous = float(
            db.query(func.coalesce(func.sum(Sale.total_amount), 0))
            .filter(Sale.outlet_id == outlet.id, Sale.sale_date >= prev_start, Sale.sale_date < window_start)
            .scalar() or 0
        )
        growth = round(((current - previous) / previous) * 100, 2) if previous else 0.0

        new_recs.extend(recommend_for_outlet(outlet.name, outlet.id, health, growth))

        overdue_audit = db.query(Audit).filter(
            Audit.outlet_id == outlet.id, Audit.status != "completed", Audit.scheduled_date < today,
        ).order_by(Audit.scheduled_date).first()
        if overdue_audit:
            days_overdue = (today - overdue_audit.scheduled_date).days
            new_recs.append(recommend_audit(outlet.name, outlet.id, days_overdue))

    for outlet in outlets:
        new_recs.extend(inventory_recommendation_objects(db, outlet.id))

    created_models: list[Recommendation] = []
    for rec in new_recs:
        model = Recommendation(
            outlet_id=rec.outlet_id,
            title=rec.title,
            description=rec.description,
            priority=rec.priority,
            severity=rec.priority,
            category=rec.category,
            status="open",
            source_agent="recommendation_engine",
            correlation_id=corr_id,
            analysis_method=rec.analysis_method,
            confidence=rec.confidence,
            expected_impact=rec.impact,
            estimated_cost=rec.estimated_cost,
            risk_class=rec.risk_class,
            recommended_action_type=rec.recommended_action_type,
            evidence_json=rec.evidence or None,
            review_at=now + timedelta(days=3),
            expires_at=now + timedelta(days=7),
        )
        db.add(model)
        db.flush()
        created_models.append(model)

        prev = stale_by_key.get((rec.outlet_id, rec.title))
        if prev is not None:
            prev.superseded_by_id = model.id

        db.add(RecommendationSource(
            recommendation_id=model.id,
            agent_key="recommendation_engine",
            execution_id=None,
            evidence_json=rec.evidence or None,
        ))
        record_audit_event(
            db,
            entity_type="recommendation",
            entity_id=model.id,
            event_name="recommendation.created",
            actor_type="user",
            actor_label=current_user.full_name,
            actor_user_id=current_user.id,
            outlet_id=model.outlet_id,
            correlation_id=corr_id,
            from_state=None,
            to_state="open",
            metadata={"analysis_method": rec.analysis_method, "risk_class": rec.risk_class},
        )

    db.commit()

    if stale_rows:
        broker.publish(
            "recommendation.superseded",
            {"count": len(stale_rows), "correlation_id": corr_id},
            source="recommendation_engine", correlation_id=corr_id,
        )
    if created_models:
        broker.publish(
            "recommendation.created",
            {"count": len(created_models), "correlation_id": corr_id},
            source="recommendation_engine", correlation_id=corr_id,
        )

    return {
        "message": f"{len(created_models)} recommendation(s) generated ({len(stale_rows)} superseded).",
        "created": len(created_models),
        "superseded": len(stale_rows),
        "correlation_id": corr_id,
    }
