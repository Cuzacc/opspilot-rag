terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # Recommended: remote state in GCS (create the bucket once, then uncomment).
  # backend "gcs" {
  #   bucket = "<YOUR_TF_STATE_BUCKET>"
  #   prefix = "opspilot/terraform"
  # }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
