output "cluster_name" {
  description = "GKE Autopilot cluster name."
  value       = google_container_cluster.autopilot.name
}

output "cluster_location" {
  description = "GKE cluster region."
  value       = google_container_cluster.autopilot.location
}

output "cluster_endpoint" {
  description = "GKE control-plane endpoint."
  value       = google_container_cluster.autopilot.endpoint
  sensitive   = true
}

output "get_credentials_command" {
  description = "Command to configure kubectl for the cluster."
  value       = "gcloud container clusters get-credentials ${google_container_cluster.autopilot.name} --region ${var.region} --project ${var.project_id}"
}

output "artifact_registry_url" {
  description = "Docker repository URL for image pushes."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.docker.repository_id}"
}

output "vpc_name" {
  description = "VPC network name."
  value       = google_compute_network.vpc.name
}

output "subnet_name" {
  description = "GKE subnet name."
  value       = google_compute_subnetwork.gke.name
}

output "workload_service_account_email" {
  description = "Annotate the Kubernetes SA with this (iam.gke.io/gcp-service-account)."
  value       = google_service_account.workload.email
}

output "node_service_account_email" {
  description = "Least-privilege service account the Autopilot nodes run as."
  value       = google_service_account.nodes.email
}
