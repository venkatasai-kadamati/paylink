variable "enable_nightly_schedule" {
  description = "Stop app tasks and the database from 02:00 to 09:00 America/Chicago once app services are enabled."
  type        = bool
  default     = false
}

locals {
  nightly_enabled = var.enable_app_services && var.enable_nightly_schedule
  nightly_name    = "${var.project_name}-nightly"
  nightly_cron = {
    stop  = "cron(0 2 * * ? *)"
    start = "cron(0 9 * * ? *)"
  }
}

data "archive_file" "nightly" {
  count = local.nightly_enabled ? 1 : 0

  type        = "zip"
  source_file = "${path.module}/nightly_schedule.py"
  output_path = "${path.module}/.terraform/${local.nightly_name}.zip"
}

resource "aws_iam_role" "nightly_lambda" {
  count = local.nightly_enabled ? 1 : 0

  name = "${local.nightly_name}-lambda"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

resource "aws_cloudwatch_log_group" "nightly" {
  count = local.nightly_enabled ? 1 : 0

  name              = "/aws/lambda/${local.nightly_name}"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role_policy" "nightly_lambda" {
  count = local.nightly_enabled ? 1 : 0

  role = aws_iam_role.nightly_lambda[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ecs:DescribeServices", "ecs:UpdateService"]
        Resource = [aws_ecs_service.frontend.id, aws_ecs_service.backend.id]
      },
      {
        Effect   = "Allow"
        Action   = ["application-autoscaling:DescribeScalableTargets"]
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = ["application-autoscaling:RegisterScalableTarget"]
        Resource = aws_appautoscaling_target.backend[0].arn
      },
      {
        Effect   = "Allow"
        Action   = ["rds:DescribeDBInstances", "rds:StartDBInstance", "rds:StopDBInstance"]
        Resource = aws_db_instance.main.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.nightly[0].arn}:*"
      },
    ]
  })
}

resource "aws_lambda_function" "nightly" {
  count = local.nightly_enabled ? 1 : 0

  function_name    = local.nightly_name
  role             = aws_iam_role.nightly_lambda[0].arn
  handler          = "nightly_schedule.handler"
  runtime          = "python3.13"
  timeout          = 30
  filename         = data.archive_file.nightly[0].output_path
  source_code_hash = data.archive_file.nightly[0].output_base64sha256

  environment {
    variables = {
      DB_IDENTIFIER  = aws_db_instance.main.identifier
      CLUSTER        = aws_ecs_cluster.main.name
      FRONTEND       = aws_ecs_service.frontend.name
      BACKEND        = aws_ecs_service.backend.name
      FRONTEND_COUNT = tostring(var.frontend_desired_count)
      BACKEND_COUNT  = tostring(var.backend_desired_count)
      PUBLIC_URL     = "https://${coalesce(local.public_dns_domain, aws_cloudfront_distribution.app.domain_name)}"
    }
  }

  depends_on = [aws_iam_role_policy.nightly_lambda]
}

resource "aws_iam_role" "nightly_workflow" {
  count = local.nightly_enabled ? 1 : 0

  name = "${local.nightly_name}-workflow"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "states.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account_id }
        ArnEquals    = { "aws:SourceArn" = "arn:aws:states:${var.aws_region}:${local.account_id}:stateMachine:${local.nightly_name}" }
      }
    }]
  })
}

resource "aws_iam_role_policy" "nightly_workflow" {
  count = local.nightly_enabled ? 1 : 0

  role = aws_iam_role.nightly_workflow[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.nightly[0].arn
    }]
  })
}

resource "aws_sfn_state_machine" "nightly" {
  count = local.nightly_enabled ? 1 : 0

  name     = local.nightly_name
  type     = "STANDARD"
  role_arn = aws_iam_role.nightly_workflow[0].arn
  definition = jsonencode({
    StartAt        = "Reconcile"
    TimeoutSeconds = 1620
    States = {
      Reconcile = {
        Type     = "Task"
        Resource = aws_lambda_function.nightly[0].arn
        Next     = "Ready"
        Retry = [{
          ErrorEquals = ["Lambda.ServiceException", "Lambda.AWSLambdaException", "Lambda.SdkClientException", "Lambda.TooManyRequestsException"]
          MaxAttempts = 3
        }]
      }
      Ready = {
        Type    = "Choice"
        Choices = [{ Variable = "$.done", BooleanEquals = true, Next = "Complete" }]
        Default = "Wait"
      }
      Wait     = { Type = "Wait", Seconds = 20, Next = "Reconcile" }
      Complete = { Type = "Succeed" }
    }
  })

  depends_on = [aws_iam_role_policy.nightly_workflow]
}

resource "aws_scheduler_schedule_group" "nightly" {
  count = local.nightly_enabled ? 1 : 0

  name = local.nightly_name
}

resource "aws_iam_role" "nightly_scheduler" {
  count = local.nightly_enabled ? 1 : 0

  name = "${local.nightly_name}-scheduler"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "scheduler.amazonaws.com" }
      Condition = {
        StringEquals = { "aws:SourceAccount" = local.account_id }
        ArnEquals    = { "aws:SourceArn" = aws_scheduler_schedule_group.nightly[0].arn }
      }
    }]
  })
}

resource "aws_iam_role_policy" "nightly_scheduler" {
  count = local.nightly_enabled ? 1 : 0

  role = aws_iam_role.nightly_scheduler[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "states:StartExecution"
      Resource = aws_sfn_state_machine.nightly[0].arn
    }]
  })
}

resource "aws_scheduler_schedule" "nightly" {
  for_each = local.nightly_enabled ? local.nightly_cron : {}

  name                         = "${local.nightly_name}-${each.key}"
  group_name                   = aws_scheduler_schedule_group.nightly[0].name
  schedule_expression          = each.value
  schedule_expression_timezone = "America/Chicago"
  state                        = "ENABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_sfn_state_machine.nightly[0].arn
    role_arn = aws_iam_role.nightly_scheduler[0].arn
    input    = jsonencode({ action = each.key })

    retry_policy {
      maximum_event_age_in_seconds = 60
      maximum_retry_attempts       = 2
    }
  }

  depends_on = [aws_iam_role_policy.nightly_scheduler]
}

resource "aws_cloudwatch_metric_alarm" "nightly" {
  count = local.nightly_enabled ? 1 : 0

  alarm_name          = "${local.nightly_name}-failed"
  alarm_description   = "Nightly shutdown or restore failed; inspect Scheduler and Step Functions execution history."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  threshold           = 1
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]

  metric_query {
    id          = "failures"
    expression  = "SUM(METRICS())"
    return_data = true
  }

  dynamic "metric_query" {
    for_each = { failed = "ExecutionsFailed", timedout = "ExecutionsTimedOut" }
    content {
      id = metric_query.key
      metric {
        namespace   = "AWS/States"
        metric_name = metric_query.value
        period      = 60
        stat        = "Sum"
        dimensions  = { StateMachineArn = aws_sfn_state_machine.nightly[0].arn }
      }
    }
  }

  metric_query {
    id = "dropped"
    metric {
      namespace   = "AWS/Scheduler"
      metric_name = "InvocationDroppedCount"
      period      = 60
      stat        = "Sum"
      dimensions  = { ScheduleGroup = aws_scheduler_schedule_group.nightly[0].name }
    }
  }
}

output "nightly_workflow_arn" {
  description = "Step Functions workflow for manual overnight shutdown or restoration, when enabled."
  value       = one(aws_sfn_state_machine.nightly[*].arn)
}
