# PayLink on AWS: deployment runbook

**Approval required.** Do not apply, push to ECR, run AWS tasks, or destroy without explicit authorization for the exact action and class account. The application uses only the isolated Amazon RDS PostgreSQL database and synthetic fixtures. Plan for about **$126/month** at presentation capacity or **$98/month** for the single-copy profile; see [cost assumptions](COST_NOTES.md). Leave the live stack running until teardown is separately approved.

For the full AWS service inventory and an overview, see the [AWS guide](AWS_GUIDE.md).

## What will be created

The [state root](../terraform/state/) creates the S3 bucket and its versioning, encryption and public-access controls, plus the deployment KMS key and alias. The [application root](../terraform/) provisions the workload. At the second apply the normal delta is two ECS desired-count updates and two scaling-resource additions. The two running profiles use the same Terraform resource types.

| Area | Application root |
| --- | --- |
| Network | One VPC; six subnets (public, private app and isolated DB pairs across two AZs); one internet gateway, one EIP, one public NAT gateway; four route tables, six route table associations, two app default routes via that NAT; one free S3 gateway endpoint; four security groups with eight rules. |
| Entry point | One internal ALB, one HTTP listener, one API path rule and two IP target groups; one CloudFront VPC origin and one CloudFront distribution (Price Class 100, dynamic responses uncached). |
| Image and compute | Two ECR repos plus two retention policies; one ECS cluster plus Fargate capacity configuration; three ARM64 Fargate task definitions (Next.js, FastAPI, one-off DB bootstrap) and two ECS services. Running stage adds one backend autoscaling target and one CPU target-tracking policy (60%). |
| Database and credentials | One private, encrypted RDS PostgreSQL 16 `db.t4g.micro` (20 GiB gp3, max 50 GiB, one-day backups) and its subnet group; two Secrets Manager secrets and two versions; three generated passwords/keys; three IAM roles, two managed-policy attachments and two inline policies. FastAPI only receives the restricted `paylink_api` URL and JWT key. The bootstrap execution role alone can read the owner URL. |
| Monitoring | Two CloudWatch log groups (7-day retention), one dashboard, three explicit alarms (ECS, ALB, RDS). AWS may create service-managed objects including CloudFront origin network interfaces, service-linked roles and scaling alarms; they are not separate Terraform plan entries. |
| Integrations | A CloudFront WAF web ACL, an SNS topic for the three explicit alarms, an SQS FIFO queue and dead-letter queue, an SES configuration set, and the IAM role and policy for backend integrations. The deployment KMS key protects these messaging resources (SNS and SQS), state, logs and application secrets. |

One NAT retains the demonstrated private topology without paying for duplicate NAT/endpoint capacity; losing its AZ can block new task starts and AWS API egress, even if healthy tasks in the other AZ continue serving. The cheaper profile starts one task per tier and disables the RDS standby, so it cannot demonstrate the same failover. Use the full profile when capturing availability evidence; neither profile is a production banking deployment.

## 1. Preflight and review

Run from the repository root in Bash. Use Terraform ≥1.10, Docker Buildx with **linux/arm64** support (native or a preconfigured compatible builder), AWS CLI, Python 3, jq and temporary class-account credentials. Confirm there is no prior stack at the chosen name/key: **do not** overwrite, import, or destroy the older demo. Check class permissions for VPC origins, IAM/PassRole, RDS, S3 and the backend lock object; a valid STS identity alone does not establish these permissions.

```bash
terraform -chdir=cloud_project/terraform fmt -check -recursive
terraform -chdir=cloud_project/terraform init -backend=false -input=false
terraform -chdir=cloud_project/terraform validate
terraform -chdir=cloud_project/terraform test
terraform -chdir=cloud_project/terraform/state init -backend=false -input=false
terraform -chdir=cloud_project/terraform/state validate
aws sts get-caller-identity
docker buildx inspect --bootstrap
```

Before authorization, only run an account-backed `plan -lock=false` against a known, authorized backend that is already configured (no lock object writes); do not run it concurrently with a deployment. AWS identity was unavailable in prep, so the offline test is **not** proof of quotas, permissions, deployed settings or AWS health.

Local containers (native architecture): after local `./scripts/install.sh`, install Playwright Chromium with `.venv/bin/python -m playwright install chromium` or set `CHROMIUM_EXECUTABLE_PATH` to an installed Chromium/Chrome. These use a separate, disposable PostgreSQL container and an Nginx path router to mirror the ALB:

```bash
docker build --build-arg NEXT_PUBLIC_DEMO_ENABLED=true -f cloud_project/docker/frontend.Dockerfile -t paylink-cloud-smoke-frontend .
docker build --target app -f backend/Dockerfile -t paylink-cloud-smoke-backend .
docker build -f cloud_project/docker/migrate.Dockerfile -t paylink-cloud-smoke-bootstrap .
./cloud_project/scripts/smoke_test.sh
```

## 2. After explicit approval: provision state and foundation

**Existing deployment:** The application uses the versioned, KMS-encrypted S3 backend in `us-east-1` at `paylink/terraform.tfstate`, with a native S3 lockfile. Reconnect with the same bucket, state object key and KMS key; do not run the bucket-creation or foundation steps again. With authorized read-only credentials, use `aws s3api head-object` for that bucket and object key to confirm it exists without downloading state, and `terraform state list` from the initialized application root to confirm it has the expected resources. If either check fails, stop; do not initialize or apply against a replacement key. No state migration is needed to reconnect.

For `paylink-class-demo`, pass `-var-file=class-demo.tfvars` and `-var="image_tag=<release-commit>"` to the application Terraform plan. This keeps the existing apex and `www` domain, one desired task per tier, and Single-AZ RDS. Include `backend_image_tag` only if the backend is intentionally on a separate release. Publish all release images and run the matching bootstrap task before starting the new app tasks when migrations are pending.

**New deployment only:** Keep the bucket-bootstrap root's local state private and persistent, backed up in an encrypted location outside Git. It tracks the bucket, its controls, and the deployment KMS key, not the application. It must not use the bucket it creates and later removes as its own backend. If an independent, retained administrative state bucket is provided, migrate only this root with `terraform init -migrate-state` to a distinct encrypted, locked key after verifying ownership and backing up the local state. Keep application state and plans out of Git; they can contain credentials despite redacted CLI output.

```bash
umask 077
export AWS_REGION=us-east-1
export AWS_DEFAULT_REGION="$AWS_REGION"
STATE=cloud_project/terraform/state
APP=cloud_project/terraform
PROJECT_NAME=paylink-example # Choose a short, unused name for the new stack.
terraform -chdir="$STATE" init -input=false
terraform -chdir="$STATE" plan -var="project_name=$PROJECT_NAME" -out=state.tfplan
terraform -chdir="$STATE" show state.tfplan
# Review the state-bucket plan before applying it.
terraform -chdir="$STATE" apply state.tfplan
BUCKET=$(terraform -chdir="$STATE" output -raw bucket)
KMS_KEY=$(terraform -chdir="$STATE" output -raw kms_key_arn)
```

Allow up to 15 minutes for newly enabled S3 versioning to propagate before the first state write. Treat old S3 state versions as sensitive. The backend role needs listing for the state bucket, read/write for the exact state key, read/write/delete for its `.tflock` object, and permission to use the chosen KMS key for state encryption and decryption.

```bash
terraform -chdir="$APP" init -reconfigure -input=false \
  -backend-config="bucket=$BUCKET" -backend-config="region=$AWS_REGION" \
  -backend-config="kms_key_id=$KMS_KEY"
cp "$APP/terraform.tfvars.example" "$APP/terraform.tfvars"
```

In `terraform.tfvars`, set `project_name` to the same name used for the state root, set `image_tag` to a fresh release identifier (e.g. `git rev-parse --short=12 HEAD`), and leave `enable_app_services = false`. Keep the presentation defaults (frontend/backend 2/2, backend 2–4, Multi-AZ DB) or set frontend/backend desired count and backend minimum to 1, backend maximum to 2 and `db_multi_az = false` for rehearsal. Leave `public_demo_enabled = true` only for the authorized synthetic demo window. Any release or demo-flag change requires a new image tag and image build; Next.js embeds the public flag at build time. For an update limited to FastAPI, use `backend_image_tag` to leave the website and bootstrap images unchanged.

```bash
terraform -chdir="$APP" plan -input=false -out=foundation.tfplan
terraform -chdir="$APP" show foundation.tfplan
# Verify account, target state, topology, cost, and no unexpected changes or deletions.
terraform -chdir="$APP" apply foundation.tfplan
./cloud_project/scripts/build_and_push.sh
./cloud_project/scripts/bootstrap_aws_data.sh
```

The foundation creates both ECS services at zero tasks. The bootstrap task runs the tracked migrations, provisions the restricted API role, loads the bank catalog and, if enabled, seeds the synthetic quick-test fixtures. It must exit zero before continuing. Existing demo fixtures are preserved on repeat runs, and quick-test sign-in does not use passwords. Pushes do not force any ECS service changes.

For the first demo-enabled bootstrap on a database without Dheeraj, store his initial password as a plain string **in AWS Secrets Manager** in the deployment region (not in Git, Terraform variables, or ECS overrides). Use the deployment KMS key and pass only the secret ARN as `-var="dheeraj_demo_password_secret_arn=<secret-arn>"` to Terraform. Only the bootstrap task reads it, and RDS stores an Argon2 hash. Repeat bootstrap runs leave the existing account and password unchanged. Supply the ARN again when recreating the database.

## 3. Enable services and capture evidence

Set `enable_app_services = true` in the same `terraform.tfvars` file and leave the release tag unchanged. Confirm the second plan only enables the desired capacity and autoscaling before applying:

```bash
terraform -chdir="$APP" plan -input=false -out=services.tfplan
terraform -chdir="$APP" show services.tfplan
terraform -chdir="$APP" apply services.tfplan
CLUSTER=$(terraform -chdir="$APP" output -raw ecs_cluster_name)
mapfile -t SERVICES < <(terraform -chdir="$APP" output -json ecs_service_names | jq -r '.[]')
aws ecs wait services-stable --cluster "$CLUSTER" --services "${SERVICES[@]}"
aws ecs describe-services --cluster "$CLUSTER" --services "${SERVICES[@]}" \
  --query 'services[].{name:serviceName,desired:desiredCount,running:runningCount,pending:pendingCount}'
for target in $(terraform -chdir="$APP" output -json alb_target_group_arns | jq -r '.[]'); do
  aws elbv2 describe-target-health --target-group-arn "$target" \
    --query 'TargetHealthDescriptions[].{state:TargetHealth.State,reason:TargetHealth.Reason}'
done
aws cloudfront wait distribution-deployed \
  --id "$(terraform -chdir="$APP" output -raw cloudfront_distribution_id)"
URL=$(terraform -chdir="$APP" output -raw cloudfront_url)
curl --fail --show-error --silent "$URL/api/health"
```

Check that both target groups have the expected healthy replicas and that health reports `{"status":"ok","database":"connected","simulation":true}`. At the CloudFront URL, verify anonymous access, Sai/Dheeraj sign-in, a session reload, a small **synthetic** transfer and matching balance/history/receipt, insights, and sign-out. The browser uses one origin and secure cookies; all demo writes go to the isolated RDS database. Load generation, killing a task and RDS failover are separate test actions that must be explicitly authorized before running.

If a target is unhealthy, inspect ECS events, bootstrap/application CloudWatch logs and the ALB target reason; don't print credentials. If the fresh rollout must be stopped, apply a reviewed plan with `enable_app_services = false`. Terraform reconciles the baseline desired count on later applies, so wait for scale-in before unrelated applies or explicitly review any count reset. For a later release rollback, reselect a retained, known-good image tag and plan; a container rollback does not roll back SQL migrations.

## 4. Tear down after separate confirmation

This is intended for ephemeral fixtures only: the RDS instance skips its final snapshot, ECR teardown deletes images, and the state bucket teardown deletes all versioned state objects. Do not use these commands if any account, name, bucket ownership, state or data is unexpected. For a data-preserving nightly break, use the [nightly schedule](NIGHTLY_SCHEDULE.md) instead.

```bash
# Confirm explicit approval to delete this exact disposable deployment.
terraform -chdir="$APP" plan -destroy -input=false -out=teardown.tfplan
terraform -chdir="$APP" show teardown.tfplan
terraform -chdir="$APP" apply teardown.tfplan
terraform -chdir="$APP" state list
# Only after the app state is empty and no other deployment uses the bucket:
terraform -chdir="$STATE" plan -destroy -input=false -out=state-teardown.tfplan
terraform -chdir="$STATE" show state-teardown.tfplan
terraform -chdir="$STATE" apply state-teardown.tfplan
```

Use read-only AWS checks/Billing to verify CloudFront, ALB, RDS, NAT/EIP and running tasks are gone. Cost Explorer reporting is delayed. Preserve only sanitized demo evidence, not plan or state copies.
