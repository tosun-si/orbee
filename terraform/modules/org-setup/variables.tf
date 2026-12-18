variable "project_id" {
  description = "Project that hosts the Orbee dataset (export_audit_logs). BigQuery storage and queries are billed there."
  type        = string
}

variable "export_audit_logs" {
  description = <<-EOT
    Export the Admin Activity audit logs of the parent to BigQuery (orbee --source bigquery), for
    a retention beyond the 400 days of Cloud Logging or SQL. Off: Orbee reads them in Cloud
    Logging and the module only grants the reader access. The export holds the entries from its
    creation on.
  EOT
  type        = bool
  default     = false
}

variable "parent_type" {
  description = "Resource hierarchy node whose projects Orbee covers: organization or folder."
  type        = string
  default     = "organization"

  validation {
    condition     = contains(["organization", "folder"], var.parent_type)
    error_message = "parent_type must be organization or folder."
  }
}

variable "parent_id" {
  description = "Numeric ID of the organization or folder (e.g. 123456789012)."
  type        = string

  validation {
    condition     = can(regex("^[0-9]+$", var.parent_id))
    error_message = "parent_id must be the numeric ID, without the organizations/ or folders/ prefix."
  }
}

variable "location" {
  description = "BigQuery dataset location."
  type        = string
  default     = "EU"
}

variable "dataset_id" {
  description = "BigQuery dataset receiving the audit logs (ORBEE_AUDIT_DATASET)."
  type        = string
  default     = "orbee_audit"
}

variable "sink_name" {
  description = "Name of the aggregated log sink."
  type        = string
  default     = "orbee-audit"
}

variable "retention_days" {
  description = "Days of audit logs kept in BigQuery. 400 matches the retention of the _Required log bucket."
  type        = number
  default     = 400

  validation {
    condition     = var.retention_days >= 1
    error_message = "retention_days must be at least 1."
  }
}

variable "reader_members" {
  description = "Principals that run Orbee, e.g. [\"group:platform-team@example.com\"]."
  type        = list(string)
  default     = []
}

variable "labels" {
  description = "Labels on the dataset."
  type        = map(string)
  default     = { managed-by = "orbee" }
}

variable "parent_reader_access" {
  description = <<-EOT
    How reader_members read the projects under the parent (orbee coverage, orbee failures):
    - custom_role: an "Orbee Reader" role with only resourcemanager.projects.get,
      resourcemanager.folders.get, logging.logEntries.list, monitoring.timeSeries.list,
      cloudasset.assets.searchAllIamPolicies, cloudasset.assets.searchAllResources,
      cloudasset.assets.analyzeIamPolicy, compute.projects.get and bigquery.jobs.listAll, created
      in the organization;
    - predefined_roles: roles/browser, roles/logging.viewer, roles/monitoring.viewer,
      roles/cloudasset.viewer, roles/compute.networkViewer and roles/bigquery.resourceViewer (no
      custom role to create);
    - none: grant access project by project yourself.
    Either way, the logs of every project below the parent become readable by reader_members.
  EOT
  type        = string
  default     = "custom_role"

  validation {
    condition     = contains(["custom_role", "predefined_roles", "none"], var.parent_reader_access)
    error_message = "parent_reader_access must be custom_role, predefined_roles or none."
  }
}

variable "organization_id" {
  description = "Organization the custom role is created in, when parent_type is folder and parent_reader_access is custom_role."
  type        = string
  default     = null
}

variable "custom_role_id" {
  description = "ID of the Orbee Reader custom role in the organization."
  type        = string
  default     = "orbeeReader"
}
