# Project Marsa: managed OCI target (D1, HD-13, HD-15). Builds network, OKE, registry, managed PostgreSQL,
# Object Storage and Vault in one tenancy; the Helm release (next step) runs the platform on the cluster.
# Terraform chosen over OpenTofu for now (decided 10 Dec 2026); the scripts run unchanged on OpenTofu.
terraform {
  required_version = ">= 1.6"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 7.0"
    }
  }
  # State in an OCI Object Storage bucket (S3-compatible backend); set per environment with -backend-config.
  backend "s3" {}
}

provider "oci" {
  region = var.region
}
