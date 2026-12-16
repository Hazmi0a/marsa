output "cluster_id" {
  value = oci_containerengine_cluster.main.id
}

output "registry" {
  description = "Image repositories (push signed release images here)"
  value       = { for k, r in oci_artifacts_container_repository.images : k => r.display_name }
}

output "database_endpoint" {
  value = oci_psql_db_system.main.network_details[0].primary_db_endpoint_private_ip
}

output "s3_endpoint" {
  description = "Object Storage S3-compatible endpoint for MARSA_S3_ENDPOINT"
  value       = "https://${data.oci_objectstorage_namespace.ns.namespace}.compat.objectstorage.${var.region}.oraclecloud.com"
}

output "buckets" {
  value = { for k, b in oci_objectstorage_bucket.buckets : k => b.name }
}

output "vault_secrets" {
  description = "Vault secret OCIDs the Helm release reads"
  value       = { for k, s in oci_vault_secret.generated : k => s.id }
}
