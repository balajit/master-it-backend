#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

HOST="${MCP_HOST:-127.0.0.1}"
REPORT_PORT="${MCP_REPORT_PORT:-8765}"
ACTION_PORT="${MCP_ACTION_PORT:-8766}"
REPORT_PATH="${MCP_REPORT_PATH:-/mcp/lp/reporting}"
ACTION_PATH="${MCP_ACTION_PATH:-/mcp/lp/actions}"

# Reporting server is consolidated (FastMCP with fallback to mcp.server.MCPServer):
#   - 3 legacy ReportScope tools: db.report_all_entries, db.report_missing_entries, db.report_table_page
#   - New tool: db.fetch_full_tree_triage (FullTreeTriageReportingService, bidirectional graph crawl)
#   - DB: vault-ready via open_bao.get_effective_db_url() — uses BAO_ADDR/BAO_ROLE_ID/BAO_SECRET_ID if set, else DATABASE_URL
#   - reporting_server_v1.py has been merged into reporting_server.py and deleted

echo "Starting Agentic Ops MCP servers (consolidated reporting_server.py — FastMCP, vault-ready)"
echo "- Host: ${HOST}"
echo "- Report: http://${HOST}:${REPORT_PORT}${REPORT_PATH} (4 tools: report_all_entries, report_missing_entries, report_table_page, fetch_full_tree_triage)"
echo "- Action: http://${HOST}:${ACTION_PORT}${ACTION_PATH}"
if [[ -n "${BAO_ADDR:-}" ]]; then
  echo "- DB: Vault (BAO_ADDR=${BAO_ADDR}, DB_HOST=${DB_HOST:-postgres}, DB_USER=${DB_USER:-postgres})"
else
  echo "- DB: DATABASE_URL=${DATABASE_URL:-postgresql+asyncpg://postgres_user:secure_password_here@localhost:5433/learning_platform_testing} (set BAO_ADDR/BAO_ROLE_ID/BAO_SECRET_ID for Vault)"
fi

cleanup() {
  echo "Stopping MCP servers..."
  if [[ -n "${REPORT_PID:-}" ]] && kill -0 "${REPORT_PID}" 2>/dev/null; then
    kill "${REPORT_PID}" || true
  fi
  if [[ -n "${ACTION_PID:-}" ]] && kill -0 "${ACTION_PID}" 2>/dev/null; then
    kill "${ACTION_PID}" || true
  fi
}

trap cleanup EXIT INT TERM

uv run python -m learning_platform.agentic_ops.mcp_server \
  --mode report \
  --transport streamable-http \
  --host "${HOST}" \
  --port "${REPORT_PORT}" \
  --path "${REPORT_PATH}" &
REPORT_PID=$!

uv run python -m learning_platform.agentic_ops.mcp_server \
  --mode action \
  --transport streamable-http \
  --host "${HOST}" \
  --port "${ACTION_PORT}" \
  --path "${ACTION_PATH}" &
ACTION_PID=$!

echo "MCP servers running (report PID=${REPORT_PID}, action PID=${ACTION_PID})"
echo "Press Ctrl+C to stop both servers."

wait "${REPORT_PID}" "${ACTION_PID}"
