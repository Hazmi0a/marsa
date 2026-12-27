# Terraform base: managed OCI target (OKE)

Builds one Marsa environment in an OCI tenancy, inside KSA (HD-13, HD-15, 05 P1 step 4):

| File | Builds |
|---|---|
| `network.tf` | VCN; public subnet for the load balancer only; private subnets for the Kubernetes API, workers and database; NAT and service gateways |
| `oke.tf` | OKE enhanced cluster (private API endpoint), node pool across fault domains (≥ 2 nodes, NFR-10), secrets and volumes encrypted with the Vault key |
| `registry.tf` | Private, immutable OCI Container Registry repositories for the four images |
| `database.tf` | OCI Database with PostgreSQL, regionally durable storage, daily backups |
| `storage.tf` | Object Storage buckets: quarantine, published, backups (no public access, Vault key) |
| `vault.tf` | Vault, HSM master key, generated secrets (DB passwords, signing secret, Keycloak client secret) |

The OCI load balancer is created by the gateway's Kubernetes Service in the Helm chart (next step), in the `lb` subnet.

## Use

```sh
cp envs/test.tfvars.example envs/test.tfvars      # fill in OCIDs (never committed)
terraform init -backend-config="bucket=marsa-tfstate" -backend-config="key=test/terraform.tfstate" \
  -backend-config="region=me-jeddah-1" -backend-config="endpoints={s3=\"https://<namespace>.compat.objectstorage.me-jeddah-1.oraclecloud.com\"}" \
  -backend-config="skip_region_validation=true" -backend-config="skip_credentials_validation=true" \
  -backend-config="skip_requesting_account_id=true" -backend-config="use_path_style=true"
terraform plan -var-file=envs/test.tfvars
```

Checked: `terraform validate` passes with Terraform 1.17 and the OCI provider 9.3. Not yet applied to a tenancy (needs the OCI tenancy from P0).

Still to do: Helm chart and its release step, bastion, cross-region backup copy, OCI Logging to the SIEM, CIS hardening of node images (NFR-21), sizing figures (⟦TO SUPPLY⟧).
