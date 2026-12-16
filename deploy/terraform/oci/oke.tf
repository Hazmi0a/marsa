# OKE (HD-13, decided 10 Dec 2026): Oracle runs the control plane; a node pool spread across fault domains
# runs at least two copies of each container (NFR-10). The load balancer is created by the gateway's
# Kubernetes Service (Helm chart) in the public lb subnet.

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.compartment_ocid
}

resource "oci_containerengine_cluster" "main" {
  compartment_id     = var.compartment_ocid
  name               = local.name
  kubernetes_version = var.kubernetes_version
  vcn_id             = oci_core_vcn.main.id
  type               = "ENHANCED_CLUSTER"

  endpoint_config {
    subnet_id            = oci_core_subnet.api.id
    is_public_ip_enabled = false # reached through the bastion / operator VPN only (03 Admin access)
  }

  cluster_pod_network_options {
    cni_type = "OCI_VCN_IP_NATIVE"
  }

  options {
    service_lb_subnet_ids = [oci_core_subnet.lb.id]
    kubernetes_network_config {
      services_cidr = "10.96.0.0/16"
    }
    persistent_volume_config {
      freeform_tags = var.tags
    }
    service_lb_config {
      freeform_tags = var.tags
    }
  }

  kms_key_id    = oci_kms_key.main.id # Kubernetes secrets encrypted with the Vault key (NFR-06)
  freeform_tags = var.tags
}

resource "oci_containerengine_node_pool" "main" {
  compartment_id     = var.compartment_ocid
  cluster_id         = oci_containerengine_cluster.main.id
  name               = "${local.name}-pool"
  kubernetes_version = var.kubernetes_version
  node_shape         = var.node_shape
  ssh_public_key     = var.ssh_public_key != "" ? var.ssh_public_key : null

  node_shape_config {
    ocpus         = var.node_ocpus
    memory_in_gbs = var.node_memory_gb
  }

  node_source_details {
    source_type = "IMAGE"
    image_id    = var.node_image_ocid
  }

  node_config_details {
    size = var.node_count
    dynamic "placement_configs" {
      for_each = data.oci_identity_availability_domains.ads.availability_domains
      content {
        availability_domain = placement_configs.value.name
        subnet_id           = oci_core_subnet.workers.id
        fault_domains       = ["FAULT-DOMAIN-1", "FAULT-DOMAIN-2", "FAULT-DOMAIN-3"]
      }
    }
    node_pool_pod_network_option_details {
      cni_type       = "OCI_VCN_IP_NATIVE"
      pod_subnet_ids = [oci_core_subnet.workers.id]
    }
    is_pv_encryption_in_transit_enabled = true
    kms_key_id                          = oci_kms_key.main.id
    freeform_tags                       = var.tags
  }

  node_eviction_node_pool_settings {
    eviction_grace_duration = "PT30M"
  }

  freeform_tags = var.tags
}
