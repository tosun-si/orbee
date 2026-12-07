"""Reads a Cloud Audit Logs payload, whichever form the Cloud Logging client hands it over in."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from google.cloud.audit.audit_log_pb2 import AuditLog
from google.protobuf.any_pb2 import Any as AnyProto
from google.protobuf.json_format import MessageToDict


@dataclass(frozen=True, slots=True)
class AuditFields:
    service: str | None = None
    method: str | None = None
    resource: str | None = None
    actor: str | None = None
    status_code: int = 0
    status_message: str = ""
    caller_ip: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    """Service-specific details, e.g. the VpcServiceControlAuditMetadata of a refused request."""


def audit_fields(payload: Any) -> AuditFields:
    """The fields Orbee reads from an AuditLog.

    The client hands over a dict, or the raw `Any` when the AuditLog nests a message of a type it
    cannot decode (an IAM CreateRole request, the AuditData of a BigQuery job): that one is
    unpacked as an AuditLog, its own fields are always known.
    """
    if isinstance(payload, AnyProto):
        audit_log = AuditLog()
        if not payload.Unpack(audit_log):
            return AuditFields()
        return AuditFields(
            service=audit_log.service_name or None,
            method=audit_log.method_name or None,
            resource=audit_log.resource_name or None,
            actor=audit_log.authentication_info.principal_email or None,
            status_code=audit_log.status.code,
            status_message=audit_log.status.message,
            caller_ip=audit_log.request_metadata.caller_ip or None,
            metadata=MessageToDict(audit_log.metadata),
        )
    if not isinstance(payload, Mapping):
        return AuditFields()
    authentication = payload.get("authenticationInfo")
    status = payload.get("status")
    status = status if isinstance(status, Mapping) else {}
    request = payload.get("requestMetadata")
    metadata = payload.get("metadata")
    return AuditFields(
        service=payload.get("serviceName"),
        method=payload.get("methodName"),
        resource=payload.get("resourceName"),
        actor=authentication.get("principalEmail") if isinstance(authentication, Mapping) else None,
        status_code=int(status.get("code") or 0),
        status_message=str(status.get("message") or ""),
        caller_ip=request.get("callerIp") if isinstance(request, Mapping) else None,
        metadata=metadata if isinstance(metadata, Mapping) else {},
    )
