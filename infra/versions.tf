terraform {
  required_version = "~> 1.13.4"
  backend "gcs" {
    prefix = "jobs-digest/foundation"
  }
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12.0"
    }
  }
}

provider "google" {
  project = var.project
  region  = var.region
}
