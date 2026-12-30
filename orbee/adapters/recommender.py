"""Google's recommendations from the Recommender API, and where to ask for them from Cloud Asset Inventory.

The Recommender API answers one (project, location, recommender) at a time, refuses a wildcard
location and, except for unattended projects, an organization parent: Cloud Asset Inventory tells
which projects and locations hold a resource worth asking about. The API needs to be on only in
ORBEE_PROJECT, the quota project, not in the projects read. Read over REST: listing does not
justify the client library.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from google.api_core.exceptions import Forbidden, GoogleAPICallError

from orbee.adapters._errors import reason
from orbee.core.errors import SourceUnavailableError
from orbee.core.waste import (
    KEPT_STATES,
    UNATTENDED,
    Inventory,
    Recommendation,
    Recommender,
    RecommenderCall,
    Resource,
    monthly,
)

RECOMMENDER_API = "https://recommender.googleapis.com/v1"
PROJECT_ASSET_TYPE = "cloudresourcemanager.googleapis.com/Project"
_TIMEOUT_SECONDS = 30
_PAGE_SIZE = 100
_DURATION = re.compile(r"^(\d+(?:\.\d+)?)s$")
_PROJECT_TARGET = re.compile(r"^//cloudresourcemanager\.googleapis\.com/projects/(\d+)$")


class RecommenderApiSource:
    """`get(url, params, timeout)` is an authorized GET sending ORBEE_PROJECT as the quota project."""

    def __init__(self, get: Callable[..., Any], quota_project: str) -> None:
        self._get = get
        self._quota_project = quota_project

    @property
    def description(self) -> str:
        return f"Recommender API (read in place, quota project {self._quota_project})"

    def recommendations(self, target: RecommenderCall) -> list[Recommendation]:
        items = self._list(target.parent, target.recommender)
        return [
            parsed
            for item in items
            if (parsed := _recommendation(item, target.recommender, target.project, target.location)) is not None
        ]

    def unattended_projects(self, organization: str) -> list[Recommendation]:
        items = self._list(f"{organization}/locations/global/recommenders/{UNATTENDED.id}", UNATTENDED)
        found = []
        for item in items:
            project = _target_project(item)
            if project is not None and (parsed := _recommendation(item, UNATTENDED, project, "global")) is not None:
                found.append(parsed)
        return found

    def _list(self, parent: str, recommender: Recommender) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        token = None
        while True:
            params: dict[str, Any] = {"pageSize": _PAGE_SIZE}
            if token:
                params["pageToken"] = token
            try:
                response = self._get(
                    f"{RECOMMENDER_API}/{parent}/recommendations", params=params, timeout=_TIMEOUT_SECONDS
                )
            except Exception as exc:  # transport errors: requests, google.auth refresh
                raise SourceUnavailableError(f"reading {parent} failed: {exc}") from exc
            body = _json(response)
            if response.status_code != 200:
                raise _error(response.status_code, body, parent, recommender, self._quota_project)
            items.extend(body.get("recommendations") or [])
            token = body.get("nextPageToken")
            if not token:
                return items


def _error(status: int, body: dict[str, Any], parent: str, recommender: Recommender, quota_project: str) -> Exception:
    message = (body.get("error") or {}).get("message") or f"HTTP {status}"
    if status == 403 and ("SERVICE_DISABLED" in str(body) or "has not been used" in message):
        return SourceUnavailableError(
            f"the Recommender API is off in {quota_project}: enable recommender.googleapis.com there ({message})"
        )
    if status == 403:
        return SourceUnavailableError(f"you need {recommender.permission} (Orbee Reader, or roles/recommender.viewer)")
    if status == 429:
        return SourceUnavailableError(f"Recommender read quota exhausted: retry in a minute ({message})")
    return SourceUnavailableError(f"reading {parent} failed: {message}")


def _recommendation(
    item: dict[str, Any], recommender: Recommender, project: str, location: str
) -> Recommendation | None:
    state = (item.get("stateInfo") or {}).get("state")
    if state not in KEPT_STATES:
        return None
    targets = item.get("targetResources") or []
    return Recommendation(
        recommender=recommender,
        name=str(item.get("name", "")),
        project=project,
        location=location,
        target=str(targets[0]) if targets else "",
        description=str(item.get("description", "")),
        subtype=item.get("recommenderSubtype"),
        priority=item.get("priority"),
        state=state,
        last_refresh=_time(item.get("lastRefreshTime")),
        monthly_cost=_monthly_cost(item),
    )


def _monthly_cost(item: dict[str, Any]):
    projection = (item.get("primaryImpact") or {}).get("costProjection") or {}
    cost = projection.get("cost") or {}
    match = _DURATION.match(str(projection.get("duration", "")))
    if not cost.get("currencyCode") or match is None:
        return None
    amount = int(cost.get("units") or 0) + int(cost.get("nanos") or 0) / 1e9
    return monthly(cost["currencyCode"], amount, timedelta(seconds=float(match.group(1))))


def _target_project(item: dict[str, Any]) -> str | None:
    for target in item.get("targetResources") or []:
        if found := _PROJECT_TARGET.match(str(target)):
            return found.group(1)
    return None


def _time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _json(response: Any) -> dict[str, Any]:
    if not response.content:
        return {}
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class CloudAssetResourceInventory:
    """`search` is AssetServiceClient.search_all_resources."""

    def __init__(self, search: Any) -> None:
        self._search = search

    @property
    def description(self) -> str:
        return "Cloud Asset Inventory (resources the recommenders look at)"

    def inventory(self, parent: str, asset_types: Sequence[str]) -> Inventory:
        try:
            results = list(
                self._search(
                    request={"scope": parent, "asset_types": [*asset_types, PROJECT_ASSET_TYPE], "page_size": 500}
                )
            )
        except Forbidden as exc:
            raise SourceUnavailableError(
                f"cannot list the resources under {parent}: you need cloudasset.assets.searchAllResources "
                f"({reason(exc)})"
            ) from exc
        except GoogleAPICallError as exc:
            raise SourceUnavailableError(f"listing the resources under {parent} failed: {reason(exc)}") from exc
        projects: dict[str, str] = {}
        organization = parent if parent.startswith("organizations/") else None
        for result in results:
            if result.asset_type != PROJECT_ASSET_TYPE:
                continue
            organization = organization or (result.organization or None)
            if result.state == "ACTIVE":
                number = result.project.removeprefix("projects/")
                projects[number] = _project_id(result) or number
        resources = tuple(
            Resource(result.asset_type, number, result.location)
            for result in results
            if result.asset_type != PROJECT_ASSET_TYPE
            and result.location
            and (number := result.project.removeprefix("projects/")) in projects
        )
        return Inventory(resources, projects, organization)


def _project_id(result: Any) -> str | None:
    attributes = result.additional_attributes
    try:
        value = attributes.get("projectId") if attributes else None
    except AttributeError:
        value = None
    if value:
        return str(value)
    name = str(result.name)
    return name.rsplit("/", 1)[-1] if "/projects/" in name else None
