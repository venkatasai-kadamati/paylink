mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = {
      json = <<-JSON
        {"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"sts:AssumeRole","Principal":{"Service":"ecs-tasks.amazonaws.com"}}]}
      JSON
    }
  }

  mock_data "aws_availability_zones" {
    defaults = {
      names = ["us-east-1a", "us-east-1b"]
    }
  }
}

mock_provider "aws" {
  alias = "us_east_1"
}

mock_provider "random" {}
mock_provider "archive" {}

run "foundation_before_bootstrap" {
  command = plan

  assert {
    condition     = aws_cloudwatch_metric_alarm.rds_cpu_high.dimensions["DBInstanceIdentifier"] == aws_db_instance.main.identifier
    error_message = "The RDS CPU alarm must use the instance identifier, not the resource ID."
  }

  assert {
    condition = (
      length(aws_route53_zone.public) == 0 &&
      length(aws_acm_certificate.public) == 0 &&
      length(aws_acm_certificate_validation.public) == 0 &&
      length(aws_route53_record.certificate_validation) == 0 &&
      length(aws_route53_record.cloudfront) == 0 &&
      output.public_dns_name_servers == null
    )
    error_message = "Deployments without a public domain should not create a hosted zone, certificate, or DNS records."
  }

  assert {
    condition     = aws_ecs_service.frontend.desired_count == 0 && aws_ecs_service.backend.desired_count == 0 && length(aws_appautoscaling_target.backend) == 0
    error_message = "No app replicas or autoscaling may start before the database bootstrap."
  }

  assert {
    condition     = length(aws_scheduler_schedule.nightly) == 0
    error_message = "The nightly schedules must be opt-in."
  }

  assert {
    condition     = [for s in local.bootstrap_secrets : s.name] == ["ADMIN_DATABASE_URL", "DATABASE_URL"]
    error_message = "The one-off task must inject owner and restricted DB credentials as secrets."
  }

  assert {
    condition = (
      aws_cloudfront_distribution.app.viewer_certificate[0].cloudfront_default_certificate &&
      aws_cloudfront_distribution.app.viewer_certificate[0].minimum_protocol_version == null &&
      aws_cloudfront_distribution.app.default_cache_behavior[0].viewer_protocol_policy == "redirect-to-https"
    )
    error_message = "Defer the TLS policy to the managed CloudFront certificate and redirect HTTP viewers to HTTPS."
  }
}

run "nightly_blocked_before_bootstrap" {
  command = plan

  variables {
    enable_nightly_schedule = true
    enable_app_services     = false
  }

  assert {
    condition     = length(aws_scheduler_schedule.nightly) == 0 && output.nightly_workflow_arn == null
    error_message = "An unbootstrapped app cannot be started by the scheduler."
  }
}

run "nightly_chicago_schedule" {
  command = plan

  variables {
    enable_nightly_schedule = true
    enable_app_services     = true
    public_dns_domain       = "example.com"
    frontend_desired_count  = 1
    backend_desired_count   = 1
  }

  override_resource {
    target          = aws_sfn_state_machine.nightly[0]
    override_during = plan
    values          = { arn = "arn:aws:states:us-east-1:123456789012:stateMachine:paylink-nightly" }
  }

  override_resource {
    target          = aws_lambda_function.nightly[0]
    override_during = plan
    values          = { arn = "arn:aws:lambda:us-east-1:123456789012:function:paylink-nightly" }
  }

  override_resource {
    target          = aws_acm_certificate.public[0]
    override_during = plan
    values = {
      arn = "arn:aws:acm:us-east-1:123456789012:certificate/example"
      domain_validation_options = [
        {
          domain_name           = "example.com"
          resource_record_name  = "_apex.example.com."
          resource_record_type  = "CNAME"
          resource_record_value = "_validation.acm-validations.aws."
        },
        {
          domain_name           = "www.example.com"
          resource_record_name  = "_www.www.example.com."
          resource_record_type  = "CNAME"
          resource_record_value = "_validation.acm-validations.aws."
        },
      ]
    }
  }

  assert {
    condition = (
      toset(keys(aws_scheduler_schedule.nightly)) == toset(["stop", "start"]) &&
      aws_scheduler_schedule.nightly["stop"].schedule_expression == "cron(0 2 * * ? *)" &&
      aws_scheduler_schedule.nightly["start"].schedule_expression == "cron(0 9 * * ? *)" &&
      alltrue([for action, schedule in aws_scheduler_schedule.nightly :
        schedule.schedule_expression_timezone == "America/Chicago" &&
        schedule.flexible_time_window[0].mode == "OFF" &&
        schedule.state == "ENABLED" &&
        schedule.target[0].arn == output.nightly_workflow_arn &&
        jsondecode(schedule.target[0].input).action == action
      ])
    )
    error_message = "Use exact Chicago cron times and send each action to the restore workflow."
  }

  assert {
    condition = (
      jsondecode(aws_sfn_state_machine.nightly[0].definition).TimeoutSeconds < 1800 &&
      aws_lambda_function.nightly[0].environment[0].variables["PUBLIC_URL"] == "https://example.com" &&
      aws_lambda_function.nightly[0].environment[0].variables["FRONTEND_COUNT"] == "1" &&
      aws_lambda_function.nightly[0].environment[0].variables["BACKEND_COUNT"] == "1"
    )
    error_message = "The workflow must verify public readiness before 09:30 using the configured host and capacity."
  }
}

run "public_dns_delegation" {
  command = plan

  variables {
    project_name = "paylink-class-demo"
  }

  override_resource {
    target          = aws_acm_certificate.public[0]
    override_during = plan
    values = {
      arn = "arn:aws:acm:us-east-1:123456789012:certificate/example"
      domain_validation_options = [
        {
          domain_name           = "paylinks.me"
          resource_record_name  = "_apex.paylinks.me."
          resource_record_type  = "CNAME"
          resource_record_value = "_validation.acm-validations.aws."
        },
        {
          domain_name           = "www.paylinks.me"
          resource_record_name  = "_www.www.paylinks.me."
          resource_record_type  = "CNAME"
          resource_record_value = "_validation.acm-validations.aws."
        },
      ]
    }
  }

  override_resource {
    target          = aws_cloudfront_distribution.app
    override_during = plan
    values = {
      domain_name    = "dza8myi3womws.cloudfront.net"
      hosted_zone_id = "Z2FDTNDATAQYW2"
    }
  }

  override_resource {
    target          = aws_route53_zone.public[0]
    override_during = plan
    values = {
      name_servers = ["ns-1.example.net", "ns-2.example.net", "ns-3.example.net", "ns-4.example.net"]
    }
  }

  assert {
    condition     = aws_route53_zone.public[0].name == "paylinks.me" && length(output.public_dns_name_servers) == 4
    error_message = "The hosted zone should use paylinks.me and expose its four assigned nameservers."
  }

  assert {
    condition = (
      aws_acm_certificate.public[0].domain_name == "paylinks.me" &&
      contains(aws_acm_certificate.public[0].subject_alternative_names, "www.paylinks.me") &&
      aws_acm_certificate.public[0].validation_method == "DNS" &&
      aws_route53_record.certificate_validation["paylinks.me"].name == "_apex.paylinks.me." &&
      aws_route53_record.certificate_validation["www.paylinks.me"].name == "_www.www.paylinks.me."
    )
    error_message = "ACM should validate the apex and www through DNS."
  }

  assert {
    condition = (
      toset(aws_cloudfront_distribution.app.aliases) == toset(["paylinks.me", "www.paylinks.me"]) &&
      !aws_cloudfront_distribution.app.viewer_certificate[0].cloudfront_default_certificate &&
      aws_cloudfront_distribution.app.viewer_certificate[0].acm_certificate_arn == aws_acm_certificate.public[0].arn &&
      aws_cloudfront_distribution.app.viewer_certificate[0].ssl_support_method == "sni-only" &&
      aws_cloudfront_distribution.app.viewer_certificate[0].minimum_protocol_version == "TLSv1.2_2021"
    )
    error_message = "CloudFront should use the validated ACM certificate and both domain aliases."
  }

  assert {
    condition = (
      toset(keys(aws_route53_record.cloudfront)) == toset(["paylinks.me:A", "paylinks.me:AAAA", "www.paylinks.me:A", "www.paylinks.me:AAAA"]) &&
      alltrue([for record in aws_route53_record.cloudfront : record.alias[0].name == "dza8myi3womws.cloudfront.net"])
    )
    error_message = "Both domains should resolve to CloudFront over IPv4 and IPv6."
  }

  assert {
    condition     = local.additional_app_origins == "https://paylinks.me,https://www.paylinks.me"
    error_message = "The backend should receive the HTTPS apex and www as additional origins."
  }
}

run "dheeraj_demo_password_is_bootstrap_only" {
  command = plan

  variables {
    public_demo_enabled              = true
    dheeraj_demo_password_secret_arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:dheeraj-demo-abcd12"
  }

  assert {
    condition = local.dheeraj_bootstrap_secrets == tolist([
      { name = "DHEERAJ_DEMO_PASSWORD", valueFrom = var.dheeraj_demo_password_secret_arn }
    ])
    error_message = "The bootstrap task must receive the Dheeraj password by secret ARN."
  }
}

run "presentation_profile" {
  command = plan

  variables {
    enable_app_services = true
  }

  assert {
    condition     = aws_ecs_service.frontend.desired_count == 2 && aws_ecs_service.backend.desired_count == 2 && aws_appautoscaling_target.backend[0].max_capacity == 4
    error_message = "The presentation profile should start two copies of each service and scale the API to four."
  }

  assert {
    condition     = aws_lb.app.internal && !aws_db_instance.main.publicly_accessible && aws_db_instance.main.multi_az
    error_message = "Keep the ALB and the Multi-AZ database private."
  }
}

run "lower_cost_profile" {
  command = plan

  variables {
    enable_app_services    = true
    frontend_desired_count = 1
    backend_desired_count  = 1
    backend_min_capacity   = 1
    backend_max_capacity   = 2
    db_multi_az            = false
    public_demo_enabled    = false
  }

  assert {
    condition     = aws_ecs_service.frontend.desired_count == 1 && aws_ecs_service.backend.desired_count == 1 && aws_appautoscaling_target.backend[0].min_capacity == 1 && !aws_db_instance.main.multi_az && output.build_config.public_demo_enabled == "false"
    error_message = "The lower-cost plan must keep single-copy capacity and respect the frontend demo build setting."
  }
}
