# Jobs Digest foundation

Use Terraform 1.13.4 and the locked Google provider 8.12.0. Run Terraform locally with an authorized operator identity. The release identity has no Terraform state access. The GCS backend uses locking and a dedicated, versioned bucket. Keep the bucket, saved plans, state and variable files private.

Terraform manages both application buckets, the image repository (it keeps the 5 newest images of each component and deletes older ones), five service accounts, GitHub federation, the scheduler, runtime access and release permissions. GitHub Actions owns application images, runtime configuration and secret mounts. Secret **values** stay in Secret Manager. The bootstrap script enables APIs and loads secret values and GitHub settings. It cannot grant the deployment identity project administrator permissions.

## Set up

Run the bootstrap script from the main README first. Set the same environment variables in this shell. Use a new globally unique backend bucket for this application. Skip the create and update commands when it already exists and has versioning and public access prevention enabled.

```bash
export TF_BUCKET="$PROJECT_ID-jobs-digest-tfstate"
gcloud storage buckets create "gs://$TF_BUCKET" --project="$PROJECT_ID" --location="${REGION:-europe-west3}" --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update "gs://$TF_BUCKET" --versioning
gcloud auth application-default login
cd infra
terraform init -backend-config="bucket=$TF_BUCKET"
cat > terraform.tfvars <<VARS
project = "$PROJECT_ID"
region = "${REGION:-europe-west3}"
timezone = "${SCHEDULE_TIMEZONE:-Europe/Berlin}"
buckets = {state="${STATE_BUCKET:-$PROJECT_ID-jobs-digest-state}", build="${BUILD_BUCKET:-$PROJECT_ID-jobs-digest-build}"}
repository_id = $(gh api "repos/$GITHUB_REPO" --jq .id)
owner_id = $(gh api "repos/$GITHUB_REPO" --jq .owner.id)
openrouter_secret = "${OPENROUTER_SECRET:-jobs-digest-openrouter}"
VARS
```

**Existing installations** must set `adopt_existing = true` in the variable file before the first plan. Verify that bucket names and project match the running app. Check the import plan for replacements or deletes and stop if any appear. Imports can stay in configuration. IAM members are additive. After a successful deployment with the new permissions, remove legacy unconditional dashboard access to the state bucket, its Apify and OpenRouter Secret Accessor grants, the deployer's Service Account User grant on the scheduler and the old project-wide Run Admin, Scheduler Admin, Cloud Build Editor and Service Usage Consumer grants for the deployer. Do not remove the conditional bindings.

**New installations only** should start with `runtime_ready = false` in the variable file. Review and apply the foundation plan below. Bootstrap the two private Cloud Run targets once with your operator identity. Use the same region and project as Terraform.

```bash
gcloud run jobs create jobs-digest --project="$PROJECT_ID" --region="${REGION:-europe-west3}" --image=us-docker.pkg.dev/cloudrun/container/hello --service-account="jobs-digest-runner@$PROJECT_ID.iam.gserviceaccount.com"
gcloud run deploy jobs-digest-dashboard --project="$PROJECT_ID" --region="${REGION:-europe-west3}" --image=us-docker.pkg.dev/cloudrun/container/hello --service-account="jobs-digest-dashboard@$PROJECT_ID.iam.gserviceaccount.com" --no-allow-unauthenticated
```

Set `runtime_ready = true` and review and apply the new plan. Deploy both components via GitHub Actions. Only after verifying the dashboard image, credentials and login mode, allow traffic to the application's login page with the following one-time grant.

```bash
gcloud run services add-iam-policy-binding jobs-digest-dashboard --project="$PROJECT_ID" --region="${REGION:-europe-west3}" --member=allUsers --role=roles/run.invoker
```

## Plan and release

Run these commands from this directory. Inspect resource names, IAM members, conditions and granted permissions. The policy check rejects deletes and replacements. On approval, apply that exact plan.

```bash
terraform fmt -check
terraform validate
terraform plan -out=release.tfplan
terraform show -json release.tfplan | jq -e 'all(.resource_changes[]; (.change.actions | index("delete")) == null)'
terraform show release.tfplan
# Only after approval
terraform apply release.tfplan
terraform plan -detailed-exitcode
```

Keep the approved plan and bucket generation for recovery. To roll back, revert the affected Terraform code, plan again and review the resulting IAM changes. For an incorrect import, back up state and remove only the incorrect binding from Terraform state before importing the correct resource. Never delete a live bucket to undo an import. Restore a previous state generation only after stopping concurrent writers and verifying the lineage. Roll application changes back with a revert through the protected branch. If restoring an older dashboard that reads live balances, restore its two secret grants before deploying it.
