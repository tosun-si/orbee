"""The query jobs of the whole organization from INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION: one query per region.

The query runs in ORBEE_PROJECT and reads the organization of that project. It needs
`bigquery.jobs.listAll` on the organization and `bigquery.jobs.create` on ORBEE_PROJECT; it
scans a few megabytes of job metadata, capped by ORBEE_MAX_BYTES_BILLED. The query text is
never selected: the answer names the jobs, the console shows them to whoever may read them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from google.api_core.exceptions import BadRequest, Forbidden, GoogleAPICallError, NotFound
from google.cloud import bigquery

from orbee.adapters._errors import reason
from orbee.core.bigquery_costs import CostlyJob, RegionUsage, Usage
from orbee.core.errors import SourceUnavailableError

MAX_GROUPS = 1000
"""Projects or principals returned per region: past it, the smallest are cut and the answer says so."""

_JOBS_SQL = """
WITH jobs AS (
  SELECT
    project_id,
    job_id,
    user_email,
    creation_time,
    statement_type,
    reservation_id,
    IFNULL(total_bytes_billed, 0) AS bytes_billed,
    IFNULL(total_slot_ms, 0) AS slot_ms
  FROM `{region}`.INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION
  WHERE creation_time >= @since
    AND creation_time < @until
    AND job_type = 'QUERY'
    -- A script's own job sums its child jobs: counting both would bill them twice.
    AND IFNULL(statement_type, '') != 'SCRIPT'
    AND (@folder IS NULL OR @folder IN UNNEST(folder_numbers))
)
SELECT
  (SELECT AS STRUCT 'total' AS name, COUNT(*) AS jobs, IFNULL(SUM(bytes_billed), 0) AS bytes_billed,
     IFNULL(SUM(slot_ms), 0) AS slot_ms FROM jobs) AS total,
  ARRAY(
    SELECT AS STRUCT project_id AS name, COUNT(*) AS jobs, SUM(bytes_billed) AS bytes_billed, SUM(slot_ms) AS slot_ms
    FROM jobs GROUP BY project_id ORDER BY bytes_billed DESC, slot_ms DESC LIMIT @groups
  ) AS projects,
  (SELECT COUNT(DISTINCT project_id) FROM jobs) AS project_count,
  ARRAY(
    SELECT AS STRUCT IFNULL(user_email, 'unknown') AS name, COUNT(*) AS jobs, SUM(bytes_billed) AS bytes_billed,
      SUM(slot_ms) AS slot_ms
    FROM jobs GROUP BY name ORDER BY bytes_billed DESC, slot_ms DESC LIMIT @groups
  ) AS principals,
  (SELECT COUNT(DISTINCT IFNULL(user_email, 'unknown')) FROM jobs) AS principal_count,
  ARRAY(
    SELECT AS STRUCT project_id, job_id, user_email, creation_time, statement_type, reservation_id, bytes_billed,
      slot_ms
    FROM jobs ORDER BY bytes_billed DESC, slot_ms DESC LIMIT @top
  ) AS top_jobs
"""


def build_jobs_query(
    region: str, since: datetime, until: datetime, folder: int | None, top: int
) -> tuple[str, list[bigquery.ScalarQueryParameter]]:
    parameters = [
        bigquery.ScalarQueryParameter("since", "TIMESTAMP", since),
        bigquery.ScalarQueryParameter("until", "TIMESTAMP", until),
        bigquery.ScalarQueryParameter("folder", "INT64", folder),
        bigquery.ScalarQueryParameter("groups", "INT64", MAX_GROUPS),
        bigquery.ScalarQueryParameter("top", "INT64", top),
    ]
    return _JOBS_SQL.format(region=region), parameters


class BigQueryJobsSource:
    def __init__(self, client: bigquery.Client, max_bytes_billed: int) -> None:
        self._client = client
        self._max_bytes_billed = max_bytes_billed

    @property
    def description(self) -> str:
        return f"BigQuery INFORMATION_SCHEMA.JOBS_BY_ORGANIZATION (query jobs, run in {self._client.project})"

    def usage(self, region: str, since: datetime, until: datetime, folder: int | None, top: int) -> RegionUsage:
        sql, parameters = build_jobs_query(region, since, until, folder, top)
        config = bigquery.QueryJobConfig(query_parameters=parameters, maximum_bytes_billed=self._max_bytes_billed)
        try:
            rows = list(self._client.query(sql, job_config=config, location=_location(region)).result())
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot read the jobs of the organization in {region}: you need bigquery.jobs.listAll on the "
                "organization (roles/bigquery.resourceViewer) and bigquery.jobs.create on "
                f"{self._client.project} (roles/bigquery.jobUser) ({reason(exc)})"
            ) from exc
        except (NotFound, BadRequest) as exc:
            raise SourceUnavailableError(f"cannot read the jobs in {region}: {reason(exc)}") from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"reading the jobs in {region} failed: {reason(exc)}") from exc
        row = rows[0]
        return RegionUsage(
            region=region,
            total=_usage(row["total"]),
            projects=tuple(_usage(item) for item in row["projects"]),
            principals=tuple(_usage(item) for item in row["principals"]),
            jobs=tuple(_job(item, region) for item in row["top_jobs"]),
            groups_cut=max(row["project_count"], row["principal_count"]) > MAX_GROUPS,
        )


def _location(region: str) -> str:
    """`region-eu` → `EU`, `region-europe-west1` → `europe-west1`: where the query job runs."""
    location = region.removeprefix("region-")
    return location.upper() if location in ("us", "eu") else location


def _usage(item: Any) -> Usage:
    return Usage(item["name"], int(item["jobs"]), int(item["bytes_billed"] or 0), int(item["slot_ms"] or 0))


def _job(item: Any, region: str) -> CostlyJob:
    return CostlyJob(
        project=item["project_id"],
        job_id=item["job_id"],
        region=region,
        principal=item["user_email"],
        created=item["creation_time"],
        statement_type=item["statement_type"],
        bytes_billed=int(item["bytes_billed"] or 0),
        slot_ms=int(item["slot_ms"] or 0),
        reservation=item["reservation_id"],
    )


class CloudAssetDatasetLocations:
    """`search` is AssetServiceClient.search_all_resources."""

    def __init__(self, search: Any) -> None:
        self._search = search

    @property
    def description(self) -> str:
        return "Cloud Asset Inventory (locations of the BigQuery datasets)"

    def locations(self, parent: str) -> list[str]:
        try:
            results = self._search(
                request={
                    "scope": parent,
                    "asset_types": ["bigquery.googleapis.com/Dataset"],
                    "page_size": 500,
                }
            )
            return sorted({result.location for result in results if result.location})
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot list the BigQuery datasets under {parent}: you need cloudasset.assets.searchAllResources "
                f"({reason(exc)})"
            ) from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"listing the BigQuery datasets under {parent} failed: {reason(exc)}") from exc
