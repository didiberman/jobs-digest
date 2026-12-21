variable "project" {
  description = "Google Cloud project ID"
  type        = string
}
variable "region" {
  description = "Region of the deployed application and its buckets"
  type        = string
  default     = "europe-west3"
}
variable "timezone" {
  description = "Time zone for the daily scheduler"
  type        = string
  default     = "Europe/Berlin"
}
variable "buckets" {
  description = "Existing or new state and build bucket names"
  type        = object({ state = string, build = string })
}
variable "openrouter_secret" {
  description = "Secret name only. Secret values remain outside Terraform."
  type        = string
  default     = "jobs-digest-openrouter"
}
variable "repository_id" {
  description = "Immutable GitHub repository ID"
  type        = number
}
variable "owner_id" {
  description = "Immutable GitHub owner ID"
  type        = number
}
variable "adopt_existing" {
  description = "Import a deployment previously created by setup-gcp.sh"
  type        = bool
  default     = false
}
variable "runtime_ready" {
  description = "Enable schedule and runtime IAM after initial Cloud Run bootstrap"
  type        = bool
  default     = true
}
