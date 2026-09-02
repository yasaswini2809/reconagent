"""
audit_trail.py

Append-only audit log for all governance decisions and reconciliation outcomes.

Every record/case in the system receives an audit trail that preserves:
- All status transitions (deterministic -> LLM triage -> human review -> decision)
- Deterministic rule information
- LLM model, confidence, and recommendation details
- Human approval/rejection decisions
- Timestamps for all events

The audit trail is append-only JSONL format, ensuring historical integrity.

SECURITY: Audit events NEVER contain API keys, secrets, or ground truth.
"""

import os
import json
from datetime import datetime, timezone
from uuid import uuid4


class AuditTrail:
    """
    Append-only audit trail manager.
    
    Stores events in a JSONL file where each line is a complete JSON event.
    Supports querying by case_id and provides timeline reconstruction.
    """
    
    def __init__(self, audit_file_path="data/audit/audit_trail.jsonl"):
        """Initialize audit trail manager.
        
        Args:
            audit_file_path: Path to the JSONL audit file.
        """
        self.audit_file_path = audit_file_path
        
        # Ensure directory exists
        os.makedirs(os.path.dirname(audit_file_path), exist_ok=True)
    
    def log_event(self, case_id, outcome, event_type, details=None):
        """
        Record an audit event. APPEND-ONLY operation.
        
        Args:
            case_id: Unique identifier for the case (payment_id, bank_txn_id, etc.)
            outcome: Governance state outcome (RESOLVED_DETERMINISTIC, HUMAN_REVIEW_REQUIRED, etc.)
            event_type: Type of event (DETERMINISTIC_CLASSIFICATION, LLM_TRIAGE, HUMAN_APPROVAL, etc.)
            details: Dict containing additional event context. Will be merged with standard fields.
                     Supported fields:
                     - rule: Name of deterministic rule that fired
                     - model: LLM model used (e.g. "gemini-3.6-flash")
                     - confidence: Confidence score (0.0-1.0)
                     - recommendation: LLM recommendation
                     - human_decision: Human approval/rejection
                     - exception_type: Classification from system
                     - reason: Explanation
                     - ranked_candidates: Candidates if LLM triage
        
        Returns:
            audit_id: Unique ID for this event
        """
        details = details or {}
        
        event = {
            "audit_id": str(uuid4()),
            "case_id": case_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "outcome": outcome,
        }
        
        # Add optional fields from details if present
        optional_fields = [
            "rule", "model", "confidence", "recommendation", "human_decision",
            "exception_type", "reason", "ranked_candidates", "checks"
        ]
        for field in optional_fields:
            if field in details:
                event[field] = details[field]
        
        # Append to JSONL file
        with open(self.audit_file_path, "a") as f:
            f.write(json.dumps(event) + "\n")
        
        return event["audit_id"]
    
    def get_case_history(self, case_id):
        """
        Retrieve all audit events for a given case_id, in chronological order.
        
        Args:
            case_id: The case identifier to query
            
        Returns:
            List of audit events (dicts) in chronological order
        """
        history = []
        if not os.path.exists(self.audit_file_path):
            return history
        
        with open(self.audit_file_path, "r") as f:
            for line in f:
                if line.strip():
                    event = json.loads(line)
                    if event.get("case_id") == case_id:
                        history.append(event)
        
        # Ensure chronological order
        history.sort(key=lambda e: e["timestamp"])
        return history
    
    def get_all_events(self):
        """
        Retrieve all audit events in chronological order.
        
        Returns:
            List of all audit events (dicts)
        """
        events = []
        if not os.path.exists(self.audit_file_path):
            return events
        
        with open(self.audit_file_path, "r") as f:
            for line in f:
                if line.strip():
                    events.append(json.loads(line))
        
        # Ensure chronological order
        events.sort(key=lambda e: e["timestamp"])
        return events
    
    def get_events_by_type(self, event_type):
        """
        Retrieve all events of a specific type.
        
        Args:
            event_type: The event type to filter by
            
        Returns:
            List of events matching the type
        """
        all_events = self.get_all_events()
        return [e for e in all_events if e.get("event_type") == event_type]
    
    def get_events_by_outcome(self, outcome):
        """
        Retrieve all events with a specific outcome.
        
        Args:
            outcome: The governance outcome to filter by
            
        Returns:
            List of events with that outcome
        """
        all_events = self.get_all_events()
        return [e for e in all_events if e.get("outcome") == outcome]
    
    def summarize_statistics(self):
        """
        Generate summary statistics from the audit trail.
        
        Returns:
            Dict with statistics about audit events
        """
        all_events = self.get_all_events()
        
        event_types = {}
        outcomes = {}
        models = {}
        
        for event in all_events:
            event_type = event.get("event_type")
            if event_type:
                event_types[event_type] = event_types.get(event_type, 0) + 1
            
            outcome = event.get("outcome")
            if outcome:
                outcomes[outcome] = outcomes.get(outcome, 0) + 1
            
            model = event.get("model")
            if model:
                models[model] = models.get(model, 0) + 1
        
        # Collect confidence scores
        confidences = [e.get("confidence") for e in all_events if e.get("confidence") is not None]
        
        return {
            "total_events": len(all_events),
            "event_types": event_types,
            "outcomes": outcomes,
            "models_used": models,
            "average_confidence": sum(confidences) / len(confidences) if confidences else None,
            "llm_calls": event_types.get("LLM_TRIAGE", 0),
            "human_approvals": event_types.get("HUMAN_APPROVAL", 0),
            "human_rejections": event_types.get("HUMAN_REJECTION", 0),
        }


# Global audit trail instance
_audit_trail_instance = None


def get_audit_trail(audit_file_path="data/audit/audit_trail.jsonl"):
    """
    Get or create the global audit trail instance.
    
    Args:
        audit_file_path: Path to use for the audit trail file
        
    Returns:
        AuditTrail instance
    """
    global _audit_trail_instance
    if _audit_trail_instance is None:
        _audit_trail_instance = AuditTrail(audit_file_path)
    return _audit_trail_instance


if __name__ == "__main__":
    # Simple test/demo
    audit = get_audit_trail()
    
    # Log a deterministic classification
    audit_id_1 = audit.log_event(
        case_id="pay_001",
        outcome="RESOLVED_DETERMINISTIC",
        event_type="DETERMINISTIC_CLASSIFICATION",
        details={
            "rule": "CLEAN_MATCH",
            "exception_type": None,
            "reason": "All checks passed: order, settlement, fee calculation, bank credit are consistent.",
        }
    )
    print(f"Logged deterministic event: {audit_id_1}")
    
    # Log an LLM triage
    audit_id_2 = audit.log_event(
        case_id="bnk_004",
        outcome="LLM_RECOMMENDATION_PENDING_REVIEW",
        event_type="LLM_TRIAGE",
        details={
            "model": "gemini-3.6-flash",
            "confidence": 0.72,
            "recommendation": "POSSIBLE_MATCH",
            "ranked_candidates": ["pay_420010", "pay_420061"],
        }
    )
    print(f"Logged LLM triage event: {audit_id_2}")
    
    # Log a human approval
    audit_id_3 = audit.log_event(
        case_id="bnk_004",
        outcome="APPROVED_BY_HUMAN",
        event_type="HUMAN_APPROVAL",
        details={
            "human_decision": "approved",
            "matched_payment_id": "pay_420010",
        }
    )
    print(f"Logged human approval: {audit_id_3}")
    
    # Retrieve case history
    history = audit.get_case_history("bnk_004")
    print(f"\nCase history for bnk_004:")
    for event in history:
        print(f"  {event['timestamp']}: {event['event_type']} -> {event['outcome']}")
    
    # Get statistics
    stats = audit.summarize_statistics()
    print(f"\nAudit Trail Statistics:")
    print(f"  Total events: {stats['total_events']}")
    print(f"  Event types: {stats['event_types']}")
    print(f"  Outcomes: {stats['outcomes']}")
