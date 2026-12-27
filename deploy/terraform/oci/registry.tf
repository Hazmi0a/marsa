# OCI Container Registry (HD-13): one private repository per image. Images are built once per release,
# signed and scanned (04 SC-31, SC-32); nothing is pulled from the internet at run time (HD-14 rule 5).
resource "oci_artifacts_container_repository" "images" {
  for_each       = toset(["platform", "gateway", "portal", "keycloak"])
  compartment_id = var.compartment_ocid
  display_name   = "marsa-${var.env}/${each.key}"
  is_public      = false
  is_immutable   = true
  freeform_tags  = var.tags
}
