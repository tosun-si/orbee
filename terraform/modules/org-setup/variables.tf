variable "project_id" {
  description = "Project that hosts the Orbee dataset. BigQuery storage and queries are billed there."
  type        = string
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

variable "parent_reader_roles" {
  description = <<-EOT
    Read-only roles granted to reader_members on the organization or folder, inherited by every
    project below: roles/browser lists the projects (orbee coverage, failures without --project),
    roles/logging.viewer reads the workload logs (orbee failures). The logs of every project become
    readable by reader_members: set [] to grant them project by project instead.
  EOT
  type        = list(string)
  default     = ["roles/browser", "roles/logging.viewer"]
}
