# Network zones (03 Deployment targets): public subnet for the load balancer only; private subnets for
# the Kubernetes API, worker nodes and the database. Outbound only through NAT (client IdP, SIEM) and
# the service gateway (Object Storage, Registry) inside OCI.

data "oci_core_services" "all" {
  filter {
    name   = "name"
    values = ["All .* Services In Oracle Services Network"]
    regex  = true
  }
}

locals {
  name = "marsa-${var.env}"
  osn  = data.oci_core_services.all.services[0]
  subnets = {
    lb      = cidrsubnet(var.vcn_cidr, 8, 0)  # 10.40.0.0/24  public: OCI load balancer
    api     = cidrsubnet(var.vcn_cidr, 8, 1)  # 10.40.1.0/24  private: Kubernetes API endpoint
    workers = cidrsubnet(var.vcn_cidr, 6, 1)  # 10.40.4.0/22  private: worker nodes and pods
    db      = cidrsubnet(var.vcn_cidr, 8, 10) # 10.40.10.0/24 private: managed PostgreSQL
  }
}

resource "oci_core_vcn" "main" {
  compartment_id = var.compartment_ocid
  display_name   = local.name
  cidr_blocks    = [var.vcn_cidr]
  dns_label      = "marsa${var.env}"
  freeform_tags  = var.tags
}

resource "oci_core_internet_gateway" "igw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-igw"
  freeform_tags  = var.tags
}

resource "oci_core_nat_gateway" "nat" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-nat"
  freeform_tags  = var.tags
}

resource "oci_core_service_gateway" "sgw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sgw"
  services {
    service_id = local.osn.id
  }
  freeform_tags = var.tags
}

resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-public"
  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_internet_gateway.igw.id
  }
  freeform_tags = var.tags
}

resource "oci_core_route_table" "private" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-private"
  route_rules {
    destination       = "0.0.0.0/0"
    network_entity_id = oci_core_nat_gateway.nat.id
  }
  route_rules {
    destination       = local.osn.cidr_block
    destination_type  = "SERVICE_CIDR_BLOCK"
    network_entity_id = oci_core_service_gateway.sgw.id
  }
  freeform_tags = var.tags
}

# ---------------------------------------------------------------- security lists
resource "oci_core_security_list" "lb" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-lb"
  ingress_security_rules {
    protocol = "6"
    source   = "0.0.0.0/0"
    tcp_options {
      min = 443
      max = 443
    }
  }
  egress_security_rules {
    protocol    = "6"
    destination = local.subnets.workers
  }
  freeform_tags = var.tags
}

resource "oci_core_security_list" "api" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-k8s-api"
  dynamic "ingress_security_rules" {
    for_each = concat(var.admin_cidrs, [local.subnets.workers])
    content {
      protocol = "6"
      source   = ingress_security_rules.value
      tcp_options {
        min = 6443
        max = 6443
      }
    }
  }
  ingress_security_rules {
    protocol = "6"
    source   = local.subnets.workers
    tcp_options {
      min = 12250
      max = 12250
    }
  }
  egress_security_rules {
    protocol    = "6"
    destination = local.subnets.workers
  }
  egress_security_rules {
    protocol         = "6"
    destination      = local.osn.cidr_block
    destination_type = "SERVICE_CIDR_BLOCK"
  }
  freeform_tags = var.tags
}

resource "oci_core_security_list" "workers" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-workers"
  ingress_security_rules {
    protocol = "all"
    source   = local.subnets.workers
  }
  ingress_security_rules {
    protocol = "6"
    source   = local.subnets.api
  }
  ingress_security_rules {
    protocol = "6"
    source   = local.subnets.lb
  }
  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
  }
  freeform_tags = var.tags
}

resource "oci_core_security_list" "db" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-db"
  ingress_security_rules {
    protocol = "6"
    source   = local.subnets.workers
    tcp_options {
      min = 5432
      max = 5432
    }
  }
  freeform_tags = var.tags
}

# ---------------------------------------------------------------- subnets
resource "oci_core_subnet" "lb" {
  compartment_id    = var.compartment_ocid
  vcn_id            = oci_core_vcn.main.id
  display_name      = "${local.name}-lb"
  cidr_block        = local.subnets.lb
  dns_label         = "lb"
  route_table_id    = oci_core_route_table.public.id
  security_list_ids = [oci_core_security_list.lb.id]
  freeform_tags     = var.tags
}

resource "oci_core_subnet" "api" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  display_name               = "${local.name}-k8s-api"
  cidr_block                 = local.subnets.api
  dns_label                  = "k8sapi"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.api.id]
  freeform_tags              = var.tags
}

resource "oci_core_subnet" "workers" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  display_name               = "${local.name}-workers"
  cidr_block                 = local.subnets.workers
  dns_label                  = "workers"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.workers.id]
  freeform_tags              = var.tags
}

resource "oci_core_subnet" "db" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  display_name               = "${local.name}-db"
  cidr_block                 = local.subnets.db
  dns_label                  = "db"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.db.id]
  freeform_tags              = var.tags
}
