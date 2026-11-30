output "dataset_id" {
  description = "ORBEE_AUDIT_DATASET."
  value       = google_bigquery_dataset.audit.dataset_id
}

output "project_id" {
  description = "ORBEE_PROJECT."
  value       = var.project_id
}

output "sink_writer_identity" {
  description = "Service account the log sink writes with."
  value       = local.writer_identity
}

output "parent" {
  description = "ORBEE_PARENT."
  value       = "${var.parent_type == "organization" ? "organizations" : "folders"}/${var.parent_id}"
}

output "reader_roles" {
  description = "Roles granted to reader_members on the parent (empty when parent_reader_access is none)."
  value       = local.parent_reader_roles
}
