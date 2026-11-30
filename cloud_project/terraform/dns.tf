variable "public_dns_domain" {
  description = "Optional public domain override. The live PayLink class stack defaults to pay-links.com."
  type        = string
  default     = null
}

locals {
  public_dns_domain      = var.public_dns_domain != null ? var.public_dns_domain : (var.project_name == "paylink-class-demo" ? "pay-links.com" : null)
  public_dns_names       = local.public_dns_domain == null ? [] : [local.public_dns_domain, "www.${local.public_dns_domain}"]
  additional_app_origins = join(",", [for host in local.public_dns_names : "https://${host}"])
  acm_validation_records = {
    for item in flatten(aws_acm_certificate.public[*].domain_validation_options) : item.domain_name => item
  }
}

resource "aws_route53_zone" "public" {
  count = local.public_dns_domain == null ? 0 : 1

  name = local.public_dns_domain
}

resource "aws_acm_certificate" "public" {
  provider = aws.us_east_1
  count    = local.public_dns_domain == null ? 0 : 1

  domain_name               = local.public_dns_domain
  subject_alternative_names = ["www.${local.public_dns_domain}"]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "certificate_validation" {
  for_each = toset(local.public_dns_names)

  zone_id = aws_route53_zone.public[0].zone_id
  name    = local.acm_validation_records[each.key].resource_record_name
  type    = local.acm_validation_records[each.key].resource_record_type
  records = [local.acm_validation_records[each.key].resource_record_value]
  ttl     = 300
}

resource "aws_acm_certificate_validation" "public" {
  provider = aws.us_east_1
  count    = local.public_dns_domain == null ? 0 : 1

  certificate_arn         = aws_acm_certificate.public[0].arn
  validation_record_fqdns = [for record in aws_route53_record.certificate_validation : record.fqdn]
}

resource "aws_route53_record" "cloudfront" {
  for_each = {
    for pair in setproduct(local.public_dns_names, ["A", "AAAA"]) : "${pair[0]}:${pair[1]}" => pair
  }

  zone_id = aws_route53_zone.public[0].zone_id
  name    = each.value[0]
  type    = each.value[1]

  alias {
    name                   = aws_cloudfront_distribution.app.domain_name
    zone_id                = aws_cloudfront_distribution.app.hosted_zone_id
    evaluate_target_health = false
  }
}

output "public_dns_name_servers" {
  description = "Route 53 nameservers to enter at the domain registrar."
  value       = one(aws_route53_zone.public[*].name_servers)
}
