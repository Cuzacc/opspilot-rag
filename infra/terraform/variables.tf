variable "project_id" {
  description = "GCP project ID to deploy into."
  type        = string
}

variable "region" {
  description = "GCP region for the VPC, Artifact Registry and the regional Autopilot cluster."
  type        = string
  default     = "asia-southeast1" # Singapore
}

variable "environment" {
  description = "Environment name used in labels (e.g. dev, staging, prod)."
  type        = string
  default     = "dev"
}

variable "name_prefix" {
  description = "Prefix for resource names."
  type        = string
  default     = "opspilot"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,18}$", var.name_prefix))
    error_message = "name_prefix must be 3-19 chars, lowercase letters, digits and hyphens."
  }
}

variable "cluster_name" {
  description = "GKE Autopilot cluster name."
  type        = string
  default     = "opspilot-autopilot"
}

variable "subnet_cidr" {
  description = "Primary CIDR of the GKE subnet (nodes)."
  type        = string
  default     = "10.10.0.0/20"
}

variable "pods_cidr" {
  description = "Secondary CIDR for GKE pods."
  type        = string
  default     = "10.20.0.0/16"
}

variable "services_cidr" {
  description = "Secondary CIDR for GKE services."
  type        = string
  default     = "10.30.0.0/20"
}

variable "release_channel" {
  description = "GKE release channel."
  type        = string
  default     = "REGULAR"

  validation {
    condition     = contains(["RAPID", "REGULAR", "STABLE"], var.release_channel)
    error_message = "release_channel must be RAPID, REGULAR or STABLE."
  }
}

variable "enable_private_nodes" {
  description = "Give nodes internal IPs only (egress via Cloud NAT)."
  type        = bool
  default     = true
}

variable "master_authorized_networks" {
  description = "CIDR blocks allowed to reach the public control-plane endpoint. Empty = unrestricted."
  type = list(object({
    cidr_block   = string
    display_name = string
  }))
  default = []
}

variable "deletion_protection" {
  description = "Prevent accidental cluster deletion via Terraform."
  type        = bool
  default     = true
}

variable "artifact_repository_id" {
  description = "Artifact Registry Docker repository ID."
  type        = string
  default     = "opspilot"
}

variable "k8s_namespace" {
  description = "Kubernetes namespace of the workload (for Workload Identity binding)."
  type        = string
  default     = "opspilot"
}

variable "k8s_service_account" {
  description = "Kubernetes service account name of the workload (for Workload Identity binding)."
  type        = string
  default     = "opspilot"
}

variable "labels" {
  description = "Extra labels applied to supported resources."
  type        = map(string)
  default     = {}
}
