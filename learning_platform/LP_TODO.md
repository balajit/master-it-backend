Gaps for Triaging Agent
1. No Direct lp_documents → lp_pipeline_logs Link
- Pipeline logs only reference document_process_id (nullable), not document_id
- To trace a document's pipeline, must: lp_documents → find lp_document_process by abs_path=source → get document_process_id → query lp_pipeline_logs
- The scope.py resolver does this join but it's not exposed as a direct FK
2. lp_pipeline_logs.source Loses Context
- Stores only Path(file_path).name (basename), not full URL/path
- Can't distinguish two runs on same filename from different sources
- Makes correlation error-prone for URL sources
3. Unstructured output Field
- output is String(1024) storing either elapsed_seconds (as string) or error message
- No structured payload: node counts, unit counts, concept counts, graph nodes, etc.
- Can't answer "how many units did this stage produce?" from DB alone
4. No Stage Transition Timeline
- Events (STAGE_STARTED/COMPLETED/FAILED) are emitted to event bus but only result + output persisted
- No queryable timeline: when did normalizer start/complete? How long between stages?
5. Opaque resume_state_json
- JSON blob in lp_document_process with no standard schema
- Contains normalized_document, units, concepts, graph checkpoints but triaging agent can't easily parse "what was completed before failure"
6. Retry/Reprocess Correlation Missing
- run_mode indicates retry/reprocess but no original_process_id FK
- Can't link a retry run to its original failure for comparison
7. Free-Text Error Classification
- error_message in lp_document_process is unstructured text
- No error code/category (e.g., PARSER_TIMEOUT, ENRICHER_LLM_QUOTA, GRAPH_CYCLE)
- Triaging agent must regex-parse to categorize
8. Nullable document_process_id in Pipeline Logs
- Some logs may be orphaned (no process link)
- reporting_server.py line 23: document_process_id: Mapped[uuid.UUID | None]
9. No Aggregated Document Health View
- To assess a document: check lp_documents exists → check lp_document_process status → check lp_pipeline_logs for errors → check downstream tables (lp_books, lp_learning_units) have rows
- This requires 5+ separate queries; no materialized view or denormalized status column on lp_documents
10. Scope Resolution Limited to lp_documents/lp_courses
- GraphScopeResolver only seeds from lp_documents (by UUID), lp_courses, or all root tables
- Can't start from lp_document_process directly via scope tools (though fetch_full_tree_triage can)
Suggested Improvements (for a follow-up plan)
1. Add document_id FK to lp_pipeline_logs (nullable, for direct document correlation)
2. Store full source path/URL in lp_pipeline_logs (or add source_full column)
3. Structured stage output: Add stage_output_json column to lp_pipeline_logs with {nodes: N, units: M, concepts: K, elapsed_ms: X}
4. Add original_process_id FK to lp_document_process for retry chains
5. Error code enum column on lp_document_process (error_code: Enum)
6. Denormalize last_pipeline_status on lp_documents (success/failed/pending + timestamp)
7. Expose lp_document_process as a scope seed in GraphScopeResolver
