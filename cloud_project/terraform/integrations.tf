data "aws_caller_identity" "current" {}

data "aws_kms_alias" "deployment" {
  name = "alias/${var.project_name}-deployment"
}

locals {
  account_id = data.aws_caller_identity.current.account_id
  bedrock_inference_resources = [
    "arn:aws:bedrock:${var.paybot_region}::foundation-model/${var.paybot_model_id}",
  ]
}

variable "enable_backend_integrations" {
  type    = bool
  default = true
}

variable "paybot_region" {
  description = "Bedrock region for PayBot; us-east-1 has no Nova on-demand quota on this account"
  type        = string
  default     = "us-east-2"
}

variable "paybot_model_id" {
  type    = string
  default = "amazon.nova-lite-v1:0"
}

variable "backend_image_tag" {
  type    = string
  default = null
}

variable "notification_from_email" {
  type    = string
  default = null
}

variable "notification_to_email" {
  type    = string
  default = null

  validation {
    condition     = (var.notification_from_email == null) == (var.notification_to_email == null)
    error_message = "Provide both verified demo email addresses or leave email delivery disabled."
  }
}

variable "alarm_email" {
  type    = string
  default = null
}

resource "aws_sns_topic" "alarms" {
  name              = "${var.project_name}-alarms"
  kms_master_key_id = data.aws_kms_alias.deployment.target_key_arn
}

resource "aws_sns_topic_policy" "alarms" {
  arn = aws_sns_topic.alarms.arn
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowPayLinkAlarms"
        Effect    = "Allow"
        Principal = { Service = "cloudwatch.amazonaws.com" }
        Action    = "sns:Publish"
        Resource  = aws_sns_topic.alarms.arn
        Condition = {
          StringEquals = { "aws:SourceAccount" = local.account_id }
          ArnLike      = { "aws:SourceArn" = "arn:aws:cloudwatch:${var.aws_region}:${local.account_id}:alarm:${var.project_name}-*" }
        }
      }
    ]
  })
}

resource "aws_sns_topic_subscription" "alarms" {
  count     = var.alarm_email == null ? 0 : 1
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_sqs_queue" "notification_failures" {
  name                      = "${var.project_name}-notification-failures.fifo"
  fifo_queue                = true
  kms_master_key_id         = data.aws_kms_alias.deployment.target_key_arn
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "notifications" {
  name                       = "${var.project_name}-notifications.fifo"
  fifo_queue                 = true
  kms_master_key_id          = data.aws_kms_alias.deployment.target_key_arn
  visibility_timeout_seconds = 60
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.notification_failures.arn
    maxReceiveCount     = 5
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "notification_failures" {
  queue_url = aws_sqs_queue.notification_failures.url
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.notifications.arn]
  })
}

resource "aws_sesv2_configuration_set" "notifications" {
  configuration_set_name = "${var.project_name}-notifications"

  delivery_options {}
}

resource "aws_iam_role" "backend_task" {
  name               = "${var.project_name}-backend-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_task_assume.json
}

resource "aws_iam_role_policy" "backend_services" {
  name = "${var.project_name}-backend-integrations"
  role = aws_iam_role.backend_task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([
      {
        Effect   = "Allow"
        Action   = "bedrock:InvokeModel"
        Resource = local.bedrock_inference_resources
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:ReceiveMessage", "sqs:DeleteMessage"]
        Resource = aws_sqs_queue.notifications.arn
      },
      {
        Effect    = "Allow"
        Action    = ["kms:GenerateDataKey", "kms:Decrypt"]
        Resource  = data.aws_kms_alias.deployment.target_key_arn
        Condition = { StringEquals = { "kms:ViaService" = "sqs.${var.aws_region}.amazonaws.com" } }
      }
      ], var.notification_from_email == null ? [] : [{
        Effect   = "Allow"
        Action   = "ses:SendEmail"
        Resource = "arn:aws:ses:${var.aws_region}:${local.account_id}:identity/${var.notification_from_email}"
        Condition = {
          StringEquals                = { "ses:FromAddress" = var.notification_from_email }
          "ForAllValues:StringEquals" = { "ses:Recipients" = var.notification_to_email }
        }
    }])
  })
}
