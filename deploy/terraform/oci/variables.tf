# One variable set per environment (envs/*.tfvars) is the only thing that changes between copies (HD-15).

variable "region" {
  description = "OCI region inside KSA: me-jeddah-1 (primary default) or me-riyadh-1 (NFR-01)"
  type        = string
  default     = "me-jeddah-1"
  validation {
    condition     = contains(["me-jeddah-1", "me-riyadh-1"], var.region)
    error_message = "Marsa runs only in the Saudi OCI regions (NFR-01)."
  }
}

variable "compartment_ocid" {
  description = "Compartment that holds this environment"
  type        = string
}

variable "env" {
  description = "Short environment name, used in resource names (e.g. test, pilot)"
  type        = string
}

variable "vcn_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "admin_cidrs" {
  description = "Networks allowed to reach the Kubernetes API endpoint (bastion, operator VPN)"
  type        = list(string)
}

variable "kubernetes_version" {
  description = "OKE Kubernetes version, e.g. v1.34.1 (list: oci ce cluster-options get --cluster-option-id all)"
  type        = string
}

variable "node_shape" {
  type    = string
  default = "VM.Standard.E5.Flex"
}

variable "node_ocpus" {
  description = "OCPUs per worker node (TO SUPPLY: sizing, 03 HLD)"
  type        = number
  default     = 2
}

variable "node_memory_gb" {
  type    = number
  default = 16
}

variable "node_count" {
  description = "Worker nodes, spread across fault domains; at least 2 so each container runs twice (NFR-10)"
  type        = number
  default     = 3
  validation {
    condition     = var.node_count >= 2
    error_message = "At least two worker nodes (NFR-10)."
  }
}

variable "node_image_ocid" {
  description = "OKE worker node image for the region and Kubernetes version (hardened per NFR-21)"
  type        = string
}

variable "ssh_public_key" {
  description = "Key for break-glass node access through the bastion only"
  type        = string
  default     = ""
}

variable "psql_version" {
  type    = string
  default = "16"
}

variable "psql_shape" {
  description = "OCI Database with PostgreSQL shape (TO SUPPLY: sizing)"
  type        = string
  default     = "PostgreSQL.VM.Standard.E5.Flex"
}

variable "psql_ocpus" {
  type    = number
  default = 2
}

variable "psql_memory_gb" {
  type    = number
  default = 32
}

variable "psql_instance_count" {
  description = "1 = primary only; 2+ adds read replicas / failover (managed PostgreSQL HA option)"
  type        = number
  default     = 1
}

variable "psql_admin_username" {
  type    = string
  default = "marsa_admin"
}

variable "backup_retention_days" {
  description = "Managed PostgreSQL backup retention (admin setting default is keep forever; PDPL specialist to confirm, 04 SC-24)"
  type        = number
  default     = 35
}

variable "tags" {
  type    = map(string)
  default = { project = "marsa" }
}
