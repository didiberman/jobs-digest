data "google_project" "current" {
  project_id = var.project
}

locals {
  accounts = {
    builder   = "Jobs digest Cloud Build identity"
    scheduler = "Jobs digest scheduler invoker"
    dashboard = "Jobs digest dashboard"
    runner    = "Jobs digest runtime"
    deployer  = "Jobs digest GitHub Actions deployer"
  }
  member = { for k, sa in google_service_account.app : k => "serviceAccount:${sa.email}" }
  pool   = "jobs-digest-github"
  repo   = "jobs-digest"
  path   = "projects/${var.project}/locations/${var.region}"
}

resource "google_service_account" "app" {
  for_each     = local.accounts
  account_id   = "jobs-digest-${each.key}"
  display_name = each.value
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_storage_bucket" "app" {
  for_each                    = var.buckets
  name                        = each.value
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_artifact_registry_repository" "images" {
  repository_id = local.repo
  location      = var.region
  description   = "Jobs digest container images"
  format        = "DOCKER"
  # Keep the 5 newest images of each component (worker, dashboard) for rollbacks; delete the rest.
  # KEEP wins over DELETE. Artifact Registry applies the policies about once a day.
  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-latest-5"
    action = "KEEP"
    most_recent_versions {
      keep_count = 5
    }
  }
  cleanup_policies {
    id     = "delete-older"
    action = "DELETE"
    condition {
      tag_state = "ANY"
    }
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = local.pool
  display_name              = "Jobs digest GitHub OIDC"
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  attribute_mapping = {
    "google.subject"                = "assertion.sub"
    "attribute.repository_id"       = "assertion.repository_id"
    "attribute.repository_owner_id" = "assertion.repository_owner_id"
    "attribute.ref"                 = "assertion.ref"
  }
  attribute_condition = "assertion.repository_id == '${var.repository_id}' && assertion.repository_owner_id == '${var.owner_id}' && assertion.ref == 'refs/heads/main' && assertion.workflow_ref.endsWith('/.github/workflows/deploy.yml@refs/heads/main') && assertion.event_name in ['push', 'workflow_dispatch']"
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_service_account_iam_member" "github" {
  service_account_id = google_service_account.app["deployer"].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/projects/${data.google_project.current.number}/locations/global/workloadIdentityPools/${google_iam_workload_identity_pool.github.workload_identity_pool_id}/attribute.repository_id/${var.repository_id}"
}

resource "google_cloud_scheduler_job" "daily" {
  count            = var.runtime_ready ? 1 : 0
  name             = local.repo
  region           = var.region
  schedule         = "0 9 * * *"
  time_zone        = var.timezone
  attempt_deadline = "180s"
  retry_config {
    max_backoff_duration = "3600s"
    min_backoff_duration = "5s"
    max_doublings        = 5
    max_retry_duration   = "0s"
    retry_count          = 0
  }
  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/${local.path}/jobs/jobs-digest:run"
    body        = base64encode("{}")
    oauth_token {
      service_account_email = google_service_account.app["scheduler"].email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }
  depends_on = [google_cloud_run_v2_job_iam_member.invoker]
  lifecycle {
    prevent_destroy = true
  }
}
