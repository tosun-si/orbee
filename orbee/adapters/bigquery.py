"""Admin Activity audit logs exported by the org-setup aggregated log sink (terraform/modules/org-setup).

With partitioned tables, the sink writes every Admin Activity entry of the organization (or
folder) to a single table partitioned on `timestamp`: one query covers every project.
"""

from __future__ import annotations

from google.api_core.exceptions import Forbidden, GoogleAPICallError, NotFound
from google.cloud import bigquery

from orbee.core.changes import ChangeEvent
from orbee.core.errors import SourceUnavailableError
from orbee.core.scope import Scope

ACTIVITY_TABLE = "cloudaudit_googleapis_com_activity"

QueryParameter = bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter

_CHANGES_SQL = """
SELECT
  timestamp,
  REGEXP_EXTRACT(logName, r'^([a-zA-Z]+/[^/]+)/logs/') AS container,
  protopayload_auditlog.serviceName AS service,
  protopayload_auditlog.methodName AS method,
  protopayload_auditlog.resourceName AS resource_name,
  protopayload_auditlog.authenticationInfo.principalEmail AS actor,
  insertId AS log_entry_id
FROM `{table}`
WHERE timestamp >= @since
  AND timestamp < @until
  AND (ARRAY_LENGTH(@projects) = 0 OR REGEXP_EXTRACT(logName, r'^projects/([^/]+)/') IN UNNEST(@projects))
ORDER BY timestamp DESC
LIMIT @limit
"""


def build_changes_query(table: str, scope: Scope, limit: int) -> tuple[str, list[QueryParameter]]:
    parameters: list[QueryParameter] = [
        bigquery.ScalarQueryParameter("since", "TIMESTAMP", scope.since),
        bigquery.ScalarQueryParameter("until", "TIMESTAMP", scope.until),
        bigquery.ArrayQueryParameter("projects", "STRING", sorted(scope.projects)),
        bigquery.ScalarQueryParameter("limit", "INT64", limit),
    ]
    return _CHANGES_SQL.format(table=table), parameters


class BigQueryAuditEventSource:
    def __init__(self, client: bigquery.Client, project: str, dataset: str, max_bytes_billed: int) -> None:
        self._client = client
        self._dataset = f"{project}.{dataset}"
        self._table = f"{self._dataset}.{ACTIVITY_TABLE}"
        self._max_bytes_billed = max_bytes_billed

    @property
    def description(self) -> str:
        return f"BigQuery {self._dataset} (Admin Activity audit logs)"

    def list_changes(self, scope: Scope, limit: int) -> list[ChangeEvent]:
        sql, parameters = build_changes_query(self._table, scope, limit)
        job_config = bigquery.QueryJobConfig(query_parameters=parameters, maximum_bytes_billed=self._max_bytes_billed)
        try:
            rows = self._client.query(sql, job_config=job_config).result()
        except NotFound as exc:
            # The sink creates the table with the first exported entry, minutes after it is applied.
            raise SourceUnavailableError(
                f"{self._table} not found: is the org-setup module applied, and has the sink exported any entry yet?"
            ) from exc
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"no access to {self._dataset}: you need roles/bigquery.dataViewer on it "
                "and roles/bigquery.jobUser on its project"
            ) from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"BigQuery query on {self._table} failed: {exc.message}") from exc
        return [_to_event(row) for row in rows]


def _to_event(row: bigquery.Row) -> ChangeEvent:
    return ChangeEvent(
        timestamp=row["timestamp"],
        container=row["container"] or "unknown",
        service=row["service"] or "unknown",
        method=row["method"] or "unknown",
        resource_name=row["resource_name"] or "",
        actor=row["actor"],
        log_entry_id=row["log_entry_id"],
    )
