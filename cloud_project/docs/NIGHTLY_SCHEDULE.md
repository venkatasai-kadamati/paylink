# Nightly PayLink schedule

With `enable_app_services = true`, set `enable_nightly_schedule = true` in the deployed stack's Terraform variables. It is off by default. The stack keeps its DNS, database storage, backups, and network; this is not a Terraform destroy/apply cycle.

| Chicago time | Action |
| --- | --- |
| 02:00 | Skip if ECS services are deploying or unstable. Suspend backend autoscaling, scale both services to zero, wait for their tasks to drain, then stop RDS. |
| 09:00 | Start RDS and wait until available, restore at least the configured task counts, resume backend autoscaling, and check the public home page and API/database health. |

EventBridge Scheduler uses `America/Chicago` with no flexible window. On spring-forward day, 02:00 does not exist and Scheduler skips the shutdown. The standard Step Functions execution times out after 27 minutes; check its history and the `<project>-nightly-failed` CloudWatch alarm if either run fails. The alarm uses the existing SNS topic; confirm its subscription if you expect email. RDS automatically starts after seven stopped days, but the usual stop lasts seven hours.

## Rehearsal and recovery

- Coordinate with deployers before the first stop; run Terraform, app deployments and one-off DB jobs outside the shutdown window. The ECS guard doesn't cover a concurrent Terraform apply or one-off job. Terraform still manages ECS desired counts; applying overnight could start tasks before RDS.
- After deployment, use the state machine ARN from `terraform output -raw nightly_workflow_arn`. Start a rehearsal with input `{"action":"stop"}` and confirm both services have zero running tasks and RDS is `stopped`. Then run with `{"action":"start"}` and confirm it succeeds in under 30 minutes, the home page and `/api/health` are healthy, and a read-only lookup returns the same known demo account and ledger records as before. The HTTP health check alone checks DB connectivity, not data preservation.
- To pause the schedule while the stack is off, disable the Scheduler schedules first; then run the state machine with `{"action":"start"}` and wait for recovery before applying with `enable_nightly_schedule = false`.

At one frontend and one backend task plus Single-AZ `db.t4g.micro`, the seven-hour window avoids up to about $0.25/night (~$7.51 per 30 days before startup/drain and automation costs), at the rates in [Cost Notes](COST_NOTES.md). RDS storage, NAT and its IPv4 address, ALB, DNS, WAF, stored images, secrets, and retained logs still incur charges.
