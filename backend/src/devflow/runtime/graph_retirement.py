"""Retired unknown graph segments remain unreadable for active continuation."""

# A terminal receipt releases capacity, not the original segment's replay gate.
UNRETIRED_GRAPH_SEGMENTS = """
SELECT g.id FROM graph_segments g WHERE g.status IN ('reserved','unknown')
AND NOT EXISTS (
    SELECT 1 FROM graph_terminal_retirements t JOIN runs r ON r.id=t.run_id
    WHERE t.segment_id=g.id AND t.run_id=g.run_id AND g.status='unknown'
      AND t.execution_epoch=g.execution_epoch AND t.worker_id=g.worker_id
      AND t.request_hash=g.request_hash AND r.execution_epoch=t.execution_epoch
      AND r.worker_id=t.worker_id AND r.result_message_id=t.result_message_id
      AND r.status IN ('failed','cancelled'))
"""
