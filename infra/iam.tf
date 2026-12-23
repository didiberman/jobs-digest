# The release identity can update these two workloads. Project IAM, scheduling
# and invoker policy are maintained separately by the infrastructure operator.
resource "google_project_iam_custom_role" "release" {
  project = var.project
  role_id = "jobsDigestRelease"
  title   = "Jobs Digest release operations"
  permissions = [
    "cloudbuild.builds.create", "cloudbuild.builds.get", "cloudbuild.operations.get",
    "cloudbuild.locations.get", "resourcemanager.projects.get", "run.operations.get",
    "serviceusage.services.use", "serviceusage.services.get"
  ]
}

resource "google_project_iam_member" "release" {
  project = var.project
  role    = google_project_iam_custom_role.release.name
  member  = local.member.deployer
}

resource "google_project_iam_custom_role" "update" {
  project     = var.project
  role_id     = "jobsDigestUpdate"
  title       = "Update Jobs Digest images and configuration"
  permissions = ["run.jobs.get", "run.jobs.update", "run.services.get", "run.services.update"]
}

resource "google_cloud_run_v2_job_iam_member" "update" {
  count    = var.runtime_ready ? 1 : 0
  name     = local.repo
  location = var.region
  role     = google_project_iam_custom_role.update.name
  member   = local.member.deployer
}

resource "google_cloud_run_v2_service_iam_member" "update" {
  count    = var.runtime_ready ? 1 : 0
  name     = "jobs-digest-dashboard"
  location = var.region
  role     = google_project_iam_custom_role.update.name
  member   = local.member.deployer
}

resource "google_cloud_run_v2_job_iam_member" "invoker" {
  for_each = var.runtime_ready ? toset(["scheduler", "dashboard"]) : toset([])
  name     = local.repo
  location = var.region
  role     = "roles/run.invoker"
  member   = local.member[each.key]
}

resource "google_service_account_iam_member" "act_as" {
  for_each           = toset(["builder", "runner", "dashboard"])
  service_account_id = google_service_account.app[each.key].name
  role               = "roles/iam.serviceAccountUser"
  member             = local.member.deployer
}

resource "google_project_iam_member" "logs" {
  project = var.project
  role    = "roles/logging.logWriter"
  member  = local.member.builder
}

resource "google_artifact_registry_repository_iam_member" "images" {
  for_each   = { deployer = "reader", builder = "writer" }
  repository = google_artifact_registry_repository.images.repository_id
  location   = var.region
  role       = "roles/artifactregistry.${each.value}"
  member     = local.member[each.key]
}

resource "google_storage_bucket_iam_member" "build" {
  for_each = { for pair in setproduct(["builder", "deployer"], ["objectUser", "legacyBucketReader"]) : join("-", pair) => pair }
  bucket   = google_storage_bucket.app["build"].name
  role     = "roles/storage.${each.value[1]}"
  member   = local.member[each.value[0]]
}

resource "google_storage_bucket_iam_member" "runner" {
  bucket = google_storage_bucket.app["state"].name
  role   = "roles/storage.objectUser"
  member = local.member.runner
}

resource "google_storage_bucket_iam_member" "dashboard" {
  for_each = {
    objectViewer = ["state.json", "digest.json", "run_lock.json"]
    objectUser   = ["config.json", "run_request.json"]
  }
  bucket = google_storage_bucket.app["state"].name
  role   = "roles/storage.${each.key}"
  member = local.member.dashboard
  condition {
    title      = "digest-dashboard-${each.key}"
    expression = join(" || ", [for name in each.value : "resource.name == 'projects/_/buckets/${var.buckets.state}/objects/${name}'"])
  }
}

resource "google_secret_manager_secret_iam_member" "access" {
  for_each = {
    jobs-digest-apify              = "runner"
    jobs-digest-gmail              = "runner"
    (var.openrouter_secret)        = "runner"
    jobs-digest-dashboard-password = "dashboard"
    jobs-digest-dashboard-session  = "dashboard"
  }
  secret_id = each.key
  role      = "roles/secretmanager.secretAccessor"
  member    = local.member[each.value]
}

# CV & applications: the dashboard writes tailored CVs with the same OpenRouter key.
resource "google_secret_manager_secret_iam_member" "dashboard_openrouter" {
  secret_id = var.openrouter_secret
  role      = "roles/secretmanager.secretAccessor"
  member    = local.member.dashboard
}

resource "google_storage_bucket_iam_member" "applications" {
  bucket = google_storage_bucket.app["state"].name
  role   = "roles/storage.objectUser"
  member = local.member.dashboard
  condition {
    title      = "digest-dashboard-applications"
    expression = "resource.name.startsWith('projects/_/buckets/${var.buckets.state}/objects/applications/')"
  }
}

# A separate grant keeps the dashboard's config access unchanged during rollout.
resource "google_storage_bucket_iam_member" "inbox" {
  bucket = google_storage_bucket.app["state"].name
  role   = "roles/storage.objectUser"
  member = local.member.dashboard
  condition {
    title      = "digest-dashboard-inbox"
    expression = "resource.name == 'projects/_/buckets/${var.buckets.state}/objects/inbox.json'"
  }
}
