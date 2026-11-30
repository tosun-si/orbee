# One aggregated log sink exports the Admin Activity audit logs of every project under the
# parent (organization or folder) to a single BigQuery dataset: Orbee answers cross-project
# questions with one query instead of one Cloud Logging call per project.

locals {
  is_organization = var.parent_type == "organization"
  filter          = "logName:\"cloudaudit.googleapis.com%2Factivity\""
  destination     = "bigquery.googleapis.com/projects/${var.project_id}/datasets/${google_bigquery_dataset.audit.dataset_id}"
  writer_identity = local.is_organization ? google_logging_organization_sink.audit[0].writer_identity : google_logging_folder_sink.audit[0].writer_identity
}

resource "google_bigquery_dataset" "audit" {
  project                         = var.project_id
  dataset_id                      = var.dataset_id
  location                        = var.location
  description                     = "Orbee: Admin Activity audit logs of ${var.parent_type} ${var.parent_id}, exported by the ${var.sink_name} log sink."
  default_partition_expiration_ms = var.retention_days * 24 * 60 * 60 * 1000
  labels                          = var.labels
}

resource "google_logging_organization_sink" "audit" {
  count = local.is_organization ? 1 : 0

  name             = var.sink_name
  org_id           = var.parent_id
  include_children = true
  destination      = local.destination
  filter           = local.filter
  description      = "Orbee: Admin Activity audit logs to BigQuery"

  bigquery_options {
    use_partitioned_tables = true
  }
}

resource "google_logging_folder_sink" "audit" {
  count = local.is_organization ? 0 : 1

  name             = var.sink_name
  folder           = var.parent_id
  include_children = true
  destination      = local.destination
  filter           = local.filter
  description      = "Orbee: Admin Activity audit logs to BigQuery"

  bigquery_options {
    use_partitioned_tables = true
  }
}

resource "google_bigquery_dataset_iam_member" "sink_writer" {
  project    = var.project_id
  dataset_id = google_bigquery_dataset.audit.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = local.writer_identity
}

# Who runs Orbee (people, or the service account of a scheduled brief): read the dataset and
# run query jobs in its project. Nothing else: Orbee is read-only.
resource "google_bigquery_dataset_iam_member" "readers" {
  for_each = toset(var.reader_members)

  project    = var.project_id
  dataset_id = google_bigquery_dataset.audit.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = each.value
}

resource "google_project_iam_member" "readers_job_user" {
  for_each = toset(var.reader_members)

  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = each.value
}

# Reading at the source: list the projects under the parent and read their logs, inherited by
# every project below it. The custom role holds only what Orbee reads: no write permission.
locals {
  reader_permissions = [
    "logging.logEntries.list",
    "resourcemanager.folders.get",
    "resourcemanager.projects.get",
  ]

  role_organization_id = local.is_organization ? var.parent_id : var.organization_id
  use_custom_role      = var.parent_reader_access == "custom_role"
  parent_reader_roles = {
    custom_role      = ["organizations/${coalesce(local.role_organization_id, "unset")}/roles/${var.custom_role_id}"]
    predefined_roles = ["roles/browser", "roles/logging.viewer"]
    none             = []
  }[var.parent_reader_access]

  parent_reader_bindings = {
    for pair in setproduct(var.reader_members, local.parent_reader_roles) : "${pair[1]} ${pair[0]}" => {
      member = pair[0]
      role   = pair[1]
    }
  }
}

resource "google_organization_iam_custom_role" "reader" {
  count = local.use_custom_role ? 1 : 0

  org_id      = local.role_organization_id
  role_id     = var.custom_role_id
  title       = "Orbee Reader"
  description = "Read-only: list the projects and folders, read their log entries."
  permissions = local.reader_permissions
  stage       = "GA"

  lifecycle {
    precondition {
      condition     = local.role_organization_id != null
      error_message = "Set organization_id: the custom role is created in the organization above the folder."
    }
  }
}

resource "google_organization_iam_member" "readers" {
  for_each = local.is_organization ? local.parent_reader_bindings : {}

  org_id = var.parent_id
  role   = each.value.role
  member = each.value.member

  depends_on = [google_organization_iam_custom_role.reader]
}

resource "google_folder_iam_member" "readers" {
  for_each = local.is_organization ? {} : local.parent_reader_bindings

  folder = "folders/${var.parent_id}"
  role   = each.value.role
  member = each.value.member

  depends_on = [google_organization_iam_custom_role.reader]
}
