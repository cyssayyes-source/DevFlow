"""Project model-facing progress from an immutable role-context snapshot."""

from __future__ import annotations

from typing import Any


FORMAT = "devflow.agent-state.v2"


def project_working_memory(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Keep source lineage in the snapshot and expose task facts to the role."""
    role, step_id = snapshot["role"], snapshot["step_id"]
    accepted = {item["step_id"]: item["acceptance_ref"] for item in snapshot["step_acceptances"]}
    plan = snapshot["plan"]
    projected_plan = None
    relevant_steps = {step_id}
    if plan is not None:
        value = plan["value"]
        steps = []
        for step in value["steps"]:
            step_key = step["step_id"]
            progress = {"step_id": step_key, "objective": step["objective"], "required": step["required"],
                        "depends_on": step["depends_on"], "acceptance_ref": accepted.get(step_key),
                        "acceptance_status": "accepted" if step_key in accepted else "pending"}
            steps.append({**step, **progress} if role == "planner" or step_key == step_id else progress)
            if step_key == step_id:
                relevant_steps.update(step["depends_on"])
        projected_plan = {**plan, "value": {"pointer": value["pointer"], "steps": steps}}

    evidence = []
    for item in snapshot["evidence"]:
        candidate_step = item["source"]["value"]["basis"]["step_id"]
        projected = {"evidence_id": item["evidence_id"], "kind": item["kind"],
                     "step_id": candidate_step, "candidate_ref": item["candidate_ref"]}
        if role in {"planner", "reporter"} or candidate_step in relevant_steps:
            projected["candidate"] = item["candidate"]
        evidence.append(projected)

    result = {"format": FORMAT, "role": role, "step_id": step_id,
              "based_input_seq": snapshot["based_input_seq"], "context_revision": snapshot["context_revision"],
              "run_status": snapshot["run_status"],
              "requirements": snapshot["requirements"],
              "plan": projected_plan, "evidence": evidence}
    if role == "planner":
        result["next_plan"] = snapshot["next_plan"]
    if "required_validation" in snapshot:
        result["required_validation"] = snapshot["required_validation"]
    return result
