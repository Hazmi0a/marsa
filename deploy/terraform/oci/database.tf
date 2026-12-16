# OCI Database with PostgreSQL (HD-06): one service for platform tables, app data (JSONB) and Keycloak.
# Automatic backups; copies to the second Saudi region are configured with the backup policy (03 Data architecture).
resource "oci_psql_db_system" "main" {
  compartment_id              = var.compartment_ocid
  display_name                = local.name
  db_version                  = var.psql_version
  shape                       = var.psql_shape
  instance_ocpu_count         = var.psql_ocpus
  instance_memory_size_in_gbs = var.psql_memory_gb
  instance_count              = var.psql_instance_count

  network_details {
    subnet_id = oci_core_subnet.db.id
  }

  storage_details {
    system_type           = "OCI_OPTIMIZED_STORAGE"
    is_regionally_durable = true
  }

  credentials {
    username = var.psql_admin_username
    password_details {
      password_type  = "VAULT_SECRET"
      secret_id      = oci_vault_secret.generated["psql-admin-password"].id
      secret_version = "1"
    }
  }

  management_policy {
    backup_policy {
      kind           = "DAILY"
      backup_start   = "01:00"
      retention_days = var.backup_retention_days
    }
  }

  freeform_tags = var.tags
}
