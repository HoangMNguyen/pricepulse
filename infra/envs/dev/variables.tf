variable "region" {
  type    = string
  default = "us-east-1"
}

variable "alert_recipients" {
  type        = list(string)
  description = "Digest recipients. Each must be SES-verified while the account is in the sandbox."
  validation {
    condition     = length(var.alert_recipients) > 0
    error_message = "At least one recipient is required."
  }
}

variable "ses_sender" {
  type        = string
  description = "Verified SES sender address."
}

variable "github_repo" {
  type        = string
  description = "owner/repo allowed to assume the deploy role via GitHub OIDC."
  default     = "HoangMNguyen/pricepulse"
}

variable "alert_min_discount_pct" {
  type    = number
  default = 20
}

variable "user_agent" {
  type    = string
  default = "pricepulse/0.1"
}

variable "sources" {
  type = map(object({
    schedule     = string
    min_products = number
  }))
  description = "Retailers to scrape, keyed by adapter code: daily schedule (UTC cron) and the ProductsSeen floor below which the low-products alarm fires. Adding a retailer is one adapter plus one entry here."
  default = {
    ikea   = { schedule = "cron(0 13 * * ? *)", min_products = 100 }
    uniqlo = { schedule = "cron(10 13 * * ? *)", min_products = 100 }
  }
}

variable "ikea_zip" {
  type        = string
  description = "ZIP code whose IKEA home-delivery status the scraper records. Shown on the public site. null = none."
  default     = null
  validation {
    condition     = var.ikea_zip == null || can(regex("^[0-9]{5}$", var.ikea_zip))
    error_message = "ikea_zip must be a 5-digit ZIP code."
  }
}

variable "ikea_stores" {
  type        = list(string)
  description = "IKEA store codes whose stock the scraper records, e.g. [\"211\"]. Each store adds one request per product page to the daily run (6 on 2026-12-20)."
  default     = []
  validation {
    condition = (
      length(var.ikea_stores) <= 80 &&
      alltrue([for s in var.ikea_stores : can(regex("^[0-9]{1,5}$", s))])
    )
    error_message = "ikea_stores takes at most 80 numeric store codes."
  }
}

variable "app_package" {
  type    = string
  default = "../../../build/app.zip"
}

variable "layer_package" {
  type    = string
  default = "../../../build/layer.zip"
}

variable "domain_name" {
  type        = string
  description = "Hostname for the site, e.g. pricepulse.example.com or example.com. null = *.cloudfront.net only."
  default     = null
}

variable "www_alias" {
  type        = bool
  description = "Also serve www.<domain_name>. Sensible for an apex domain, noise for a delegated subdomain."
  default     = false
}

variable "hosted_zone_id" {
  type        = string
  description = "Existing Route 53 zone for domain_name (e.g. registered through Route 53). null = create one."
  default     = null
}

variable "neon_org_id" {
  type        = string
  description = "Neon organization that owns the project (Neon console -> Organization settings)."
}

variable "domain_attached" {
  type        = bool
  description = "Set true once the NS delegation for domain_name resolves: validates the certificate and attaches the domain to CloudFront. Until then the site serves on *.cloudfront.net."
  default     = false
}
