# OCI Vault (03 Secrets): master key for OKE secrets and volumes, and the platform secrets.
# Secret values are never in these scripts: they are generated here and read by the cluster at deploy time.

resource "oci_kms_vault" "main" {
  compartment_id = var.compartment_ocid
  display_name   = local.name
  vault_type     = "DEFAULT"
  freeform_tags  = var.tags
}

resource "oci_kms_key" "main" {
  compartment_id      = var.compartment_ocid
  display_name        = "${local.name}-master"
  management_endpoint = oci_kms_vault.main.management_endpoint
  protection_mode     = "HSM"
  key_shape {
    algorithm = "AES"
    length    = 32
  }
  freeform_tags = var.tags
}

# Generated secrets: database admin password, ticket/cookie signing secret, Keycloak apps-client secret.
resource "oci_vault_secret" "generated" {
  for_each               = toset(["psql-admin-password", "marsa-secret", "oidc-apps-secret", "keycloak-db-password", "marsa-db-password", "marsa-db-owner-password"])
  compartment_id         = var.compartment_ocid
  vault_id               = oci_kms_vault.main.id
  key_id                 = oci_kms_key.main.id
  secret_name            = "${local.name}-${each.key}"
  enable_auto_generation = true
  secret_generation_context {
    generation_type     = "PASSPHRASE"
    generation_template = "DBAAS_DEFAULT_PASSWORD"
    passphrase_length   = 32
  }
  freeform_tags = var.tags
}
