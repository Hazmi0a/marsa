# Object Storage (HD-11): quarantine (uploaded originals), published (served copies), backups.
# Reached from the cluster through the service gateway, never over the internet. Encrypted with the Vault key.
data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.compartment_ocid
}

resource "oci_objectstorage_bucket" "buckets" {
  for_each       = toset(["quarantine", "published", "backups"])
  compartment_id = var.compartment_ocid
  namespace      = data.oci_objectstorage_namespace.ns.namespace
  name           = "marsa-${var.env}-${each.key}"
  access_type    = "NoPublicAccess"
  storage_tier   = "Standard"
  versioning     = each.key == "backups" ? "Enabled" : "Disabled"
  kms_key_id     = oci_kms_key.main.id
  freeform_tags  = var.tags
}
