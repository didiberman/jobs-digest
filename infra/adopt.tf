# Only needed on the first plan for an existing installation. Member resources
# use additive set semantics and preserve grants to unrelated identities.
import {
  for_each = var.adopt_existing ? local.accounts : {}
  to       = google_service_account.app[each.key]
  id       = "projects/${var.project}/serviceAccounts/jobs-digest-${each.key}@${var.project}.iam.gserviceaccount.com"
}
import {
  for_each = var.adopt_existing ? var.buckets : {}
  to       = google_storage_bucket.app[each.key]
  id       = each.value
}
import {
  for_each = var.adopt_existing ? toset(["images"]) : toset([])
  to       = google_artifact_registry_repository.images
  id       = "${local.path}/repositories/${local.repo}"
}
import {
  for_each = var.adopt_existing ? toset(["pool"]) : toset([])
  to       = google_iam_workload_identity_pool.github
  id       = "projects/${var.project}/locations/global/workloadIdentityPools/${local.pool}"
}
import {
  for_each = var.adopt_existing ? toset(["provider"]) : toset([])
  to       = google_iam_workload_identity_pool_provider.github
  id       = "projects/${var.project}/locations/global/workloadIdentityPools/${local.pool}/providers/github"
}
import {
  for_each = var.adopt_existing && var.runtime_ready ? toset(["schedule"]) : toset([])
  to       = google_cloud_scheduler_job.daily[0]
  id       = "${local.path}/jobs/jobs-digest"
}
