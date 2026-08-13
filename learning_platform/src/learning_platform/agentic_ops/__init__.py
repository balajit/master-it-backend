"""Agentic operations primitives for deterministic triage."""

from __future__ import annotations

from typing import Any

# Map exported symbol names to their concrete leaf module path
_EXPORTS: dict[str, tuple[str, str]] = {
    # Settings
    "AgenticOpsSettings": ("learning_platform.agentic_ops.settings", "AgenticOpsSettings"),

    # Contracts
    "CancelAgentActionRequest": ("learning_platform.agentic_ops.contracts.mcp", "CancelAgentActionRequest"),
    "CanceledAgentActionResult": ("learning_platform.agentic_ops.contracts.mcp", "CanceledAgentActionResult"),
    "ColumnNullStat": ("learning_platform.agentic_ops.contracts.mcp", "ColumnNullStat"),
    "DatabaseEntriesReportPage": ("learning_platform.agentic_ops.contracts.mcp", "DatabaseEntriesReportPage"),
    "ExecutedAgentActionResult": ("learning_platform.agentic_ops.contracts.mcp", "ExecutedAgentActionResult"),
    "ExecuteDeleteDocumentProcessRunsRequest": ("learning_platform.agentic_ops.contracts.mcp", "ExecuteDeleteDocumentProcessRunsRequest"),
    "ForeignKeyGap": ("learning_platform.agentic_ops.contracts.mcp", "ForeignKeyGap"),
    "ManagedDocumentEntry": ("learning_platform.agentic_ops.contracts.mcp", "ManagedDocumentEntry"),
    "MissingEntryTable": ("learning_platform.agentic_ops.contracts.mcp", "MissingEntryTable"),
    "PreparedAgentActionResult": ("learning_platform.agentic_ops.contracts.mcp", "PreparedAgentActionResult"),
    "PrepareDeleteDocumentProcessRunsRequest": ("learning_platform.agentic_ops.contracts.mcp", "PrepareDeleteDocumentProcessRunsRequest"),
    "ReportScope": ("learning_platform.agentic_ops.contracts.mcp", "ReportScope"),
    "RollBackAgentActionRequest": ("learning_platform.agentic_ops.contracts.mcp", "RollBackAgentActionRequest"),
    "RolledBackAgentActionResult": ("learning_platform.agentic_ops.contracts.mcp", "RolledBackAgentActionResult"),
    "SliceDocumentPagesRequest": ("learning_platform.agentic_ops.contracts.mcp", "SliceDocumentPagesRequest"),
    "SliceDocumentPagesResult": ("learning_platform.agentic_ops.contracts.mcp", "SliceDocumentPagesResult"),
    "TableEntryRow": ("learning_platform.agentic_ops.contracts.mcp", "TableEntryRow"),
    "TableReport": ("learning_platform.agentic_ops.contracts.mcp", "TableReport"),

    # MCP Client
    "McpActionClient": ("learning_platform.agentic_ops.mcp.client", "McpActionClient"),
    "McpClientError": ("learning_platform.agentic_ops.mcp.client", "McpClientError"),
    "McpReportClient": ("learning_platform.agentic_ops.mcp.client", "McpReportClient"),
    "extract_mcp_payload": ("learning_platform.agentic_ops.mcp.client", "extract_mcp_payload"),
    "parse_tool_result_payload": ("learning_platform.agentic_ops.mcp.client", "parse_tool_result_payload"),

    # MCP Servers & Constants
    "MCP_ACTION_SERVER_NAME": ("learning_platform.agentic_ops.mcp_server", "MCP_ACTION_SERVER_NAME"),
    "MCP_REPORT_SERVER_NAME": ("learning_platform.agentic_ops.mcp_server", "MCP_REPORT_SERVER_NAME"),
    "MCP_SERVER_NAME": ("learning_platform.agentic_ops.mcp_server", "MCP_SERVER_NAME"),
    "STREAMABLE_HTTP_ACTION_PATH": ("learning_platform.agentic_ops.mcp_server", "STREAMABLE_HTTP_ACTION_PATH"),
    "STREAMABLE_HTTP_PATH": ("learning_platform.agentic_ops.mcp_server", "STREAMABLE_HTTP_PATH"),
    "STREAMABLE_HTTP_REPORT_PATH": ("learning_platform.agentic_ops.mcp_server", "STREAMABLE_HTTP_REPORT_PATH"),
    "create_action_mcp_server": ("learning_platform.agentic_ops.mcp_server", "create_action_mcp_server"),
    "create_mcp_server": ("learning_platform.agentic_ops.mcp_server", "create_mcp_server"),
    "create_report_mcp_server": ("learning_platform.agentic_ops.mcp_server", "create_report_mcp_server"),
    "run_stdio_action_server": ("learning_platform.agentic_ops.mcp_server", "run_stdio_action_server"),
    "run_stdio_report_server": ("learning_platform.agentic_ops.mcp_server", "run_stdio_report_server"),
    "run_stdio_server": ("learning_platform.agentic_ops.mcp_server", "run_stdio_server"),
    "run_streamable_http_action_server": ("learning_platform.agentic_ops.mcp_server", "run_streamable_http_action_server"),
    "run_streamable_http_report_server": ("learning_platform.agentic_ops.mcp_server", "run_streamable_http_report_server"),
    "run_streamable_http_server": ("learning_platform.agentic_ops.mcp_server", "run_streamable_http_server"),

    # Rules
    "build_default_rule_set": ("learning_platform.agentic_ops.rules.defaults", "build_default_rule_set"),
    "CrossTableMinimumRule": ("learning_platform.agentic_ops.rules.models", "CrossTableMinimumRule"),
    "ForeignKeyIntegrityRule": ("learning_platform.agentic_ops.rules.models", "ForeignKeyIntegrityRule"),
    "RequiredColumnsRule": ("learning_platform.agentic_ops.rules.models", "RequiredColumnsRule"),
    "RuleSet": ("learning_platform.agentic_ops.rules.models", "RuleSet"),
    "TableNonEmptyRule": ("learning_platform.agentic_ops.rules.models", "TableNonEmptyRule"),
    "TriageRule": ("learning_platform.agentic_ops.rules.models", "TriageRule"),

    # Triage
    "ReportProvider": ("learning_platform.agentic_ops.triage.agent", "ReportProvider"),
    "TriageAgent": ("learning_platform.agentic_ops.triage.agent", "TriageAgent"),
    "TriageFinding": ("learning_platform.agentic_ops.triage.models", "TriageFinding"),
    "TriageResult": ("learning_platform.agentic_ops.triage.models", "TriageResult"),
    "TriageStats": ("learning_platform.agentic_ops.triage.models", "TriageStats"),
    "TriageVerdict": ("learning_platform.agentic_ops.triage.models", "TriageVerdict"),
    "TriageService": ("learning_platform.agentic_ops.triage.service", "TriageService"),
}


def __getattr__(name: str) -> Any:
    """Lazy-load exported attributes on demand to prevent circular imports."""
    if name in _EXPORTS:
        module_path, attr_name = _EXPORTS[name]
        import importlib
        module = importlib.import_module(module_path)
        return getattr(module, attr_name)
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")


__all__ = list(_EXPORTS.keys())