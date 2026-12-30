# Orbee reads the audit and workload logs at the source, in Cloud Logging: the reader access below
# is all it needs. With export_audit_logs, one aggregated log sink also exports the Admin Activity
# audit logs of every project under the parent to a single BigQuery dataset (orbee --source
# bigquery): longer retention than the 400 days of the _Required bucket, and SQL.

locals {
  is_organization = var.parent_type == "organization"
  filter          = "logName:\"cloudaudit.googleapis.com%2Factivity\""
  export          = var.export_audit_logs ? 1 : 0
  destination     = "bigquery.googleapis.com/projects/${var.project_id}/datasets/${var.dataset_id}"
  writer_identity = one(concat(
    google_logging_organization_sink.audit[*].writer_identity,
    google_logging_folder_sink.audit[*].writer_identity,
  ))
}

resource "google_bigquery_dataset" "audit" {
  count = local.export

  project                         = var.project_id
  dataset_id                      = var.dataset_id
  location                        = var.location
  description                     = "Orbee: Admin Activity audit logs of ${var.parent_type} ${var.parent_id}, exported by the ${var.sink_name} log sink."
  default_partition_expiration_ms = var.retention_days * 24 * 60 * 60 * 1000
  labels                          = var.labels
}

resource "google_logging_organization_sink" "audit" {
  count = var.export_audit_logs && local.is_organization ? 1 : 0

  name             = var.sink_name
  org_id           = var.parent_id
  include_children = true
  destination      = local.destination
  filter           = local.filter
  description      = "Orbee: Admin Activity audit logs to BigQuery"

  bigquery_options {
    use_partitioned_tables = true
  }

  depends_on = [google_bigquery_dataset.audit]
}

resource "google_logging_folder_sink" "audit" {
  count = var.export_audit_logs && !local.is_organization ? 1 : 0

  name             = var.sink_name
  folder           = var.parent_id
  include_children = true
  destination      = local.destination
  filter           = local.filter
  description      = "Orbee: Admin Activity audit logs to BigQuery"

  bigquery_options {
    use_partitioned_tables = true
  }

  depends_on = [google_bigquery_dataset.audit]
}

resource "google_bigquery_dataset_iam_member" "sink_writer" {
  count = local.export

  project    = var.project_id
  dataset_id = google_bigquery_dataset.audit[0].dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = local.writer_identity
}

# Who runs Orbee (people, or the service account of a scheduled brief): read the dataset, and run
# query jobs in its project: the audit log queries, and the BigQuery costs (orbee bigquery-costs),
# with or without the export. Nothing else: Orbee is read-only.
resource "google_bigquery_dataset_iam_member" "readers" {
  for_each = var.export_audit_logs ? toset(var.reader_members) : toset([])

  project    = var.project_id
  dataset_id = google_bigquery_dataset.audit[0].dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = each.value
}

resource "google_project_iam_member" "readers_job_user" {
  for_each = toset(var.reader_members)

  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = each.value
}

# Reading at the source: list the projects under the parent, read their logs and the IAM
# policies of everything below it (Cloud Asset Inventory), the request metrics of its Cloud Run
# services, their Shared VPC host, the BigQuery query jobs and Google's recommendations to remove or
# shrink (never applied), inherited by every project. The custom role holds only what Orbee reads:
# no write permission.
locals {
  reader_permissions = [
    "bigquery.jobs.listAll",
    "cloudasset.assets.analyzeIamPolicy",
    "cloudasset.assets.searchAllIamPolicies",
    "cloudasset.assets.searchAllResources",
    "compute.projects.get",
    "logging.logEntries.list",
    "monitoring.timeSeries.list",
    "recommender.cloudsqlIdleInstanceRecommendations.list",
    "recommender.cloudsqlOverprovisionedInstanceRecommendations.list",
    "recommender.computeAddressIdleResourceRecommendations.list",
    "recommender.computeDiskIdleResourceRecommendations.list",
    "recommender.computeImageIdleResourceRecommendations.list",
    "recommender.computeInstanceGroupManagerMachineTypeRecommendations.list",
    "recommender.computeInstanceIdleResourceRecommendations.list",
    "recommender.computeInstanceMachineTypeRecommendations.list",
    "recommender.resourcemanagerProjectUtilizationRecommendations.list",
    "recommender.runServiceCostRecommendations.list",
    "resourcemanager.folders.get",
    "resourcemanager.projects.get",
  ]

  role_organization_id = local.is_organization ? var.parent_id : var.organization_id
  use_custom_role      = var.parent_reader_access == "custom_role"
  parent_reader_roles = {
    custom_role      = ["organizations/${coalesce(local.role_organization_id, "unset")}/roles/${var.custom_role_id}"]
    predefined_roles = ["roles/browser", "roles/logging.viewer", "roles/monitoring.viewer", "roles/cloudasset.viewer", "roles/compute.networkViewer", "roles/bigquery.resourceViewer", "roles/recommender.viewer"]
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
  description = "Read-only: list the projects and folders, read their logs, metrics, IAM policies, Shared VPC host, query jobs and recommendations."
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
