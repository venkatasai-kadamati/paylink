variable "public_dns_domain" {
  description = "Optional domain for a public Route 53 hosted zone."
  type        = string
  default     = null
}

resource "aws_route53_zone" "public" {
  count = var.public_dns_domain == null ? 0 : 1

  name = var.public_dns_domain
}

output "public_dns_name_servers" {
  description = "Route 53 nameservers to enter at the domain registrar."
  value       = one(aws_route53_zone.public[*].name_servers)
}
