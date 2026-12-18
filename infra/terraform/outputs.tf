output "instance_id" { value = aws_instance.node.id }
output "public_url" { value = "http://${aws_instance.node.public_ip}" }
output "data_bucket" { value = local.bucket_name }
output "bundle_key" { value = aws_s3_object.bundle.key }
output "automatic_shutdown_hours" { value = var.max_runtime_hours }
output "phase1_active_session_projection_usd" {
  value       = 0.71
  description = "Eight hours t3.large plus one public IPv4, excluding retained EBS."
}
output "phase1_parked_monthly_projection_usd" {
  value       = 4.00
  description = "50 GiB gp3 retained for a full month; S3 requests/storage are additional pennies."
}
output "incident_queue_url" { value = aws_sqs_queue.incidents.id }
output "incident_dlq_url" { value = aws_sqs_queue.incident_dlq.id }
output "forecast_function_name" { value = aws_lambda_function.forecast.function_name }
output "phase3_managed_monthly_projection_usd" {
  value       = 1.20
  description = "Two alarms plus bounded SQS/Lambda/log usage; metric publication is budgeted separately."
}
output "selected_profile_projection_usd" {
  value = {
    persistent_monthly  = 8.20 + (var.enable_ecr ? 0.10 : 0) + (var.database_profile == "rds_gp2" ? 27.00 : 0)
    bounded_session     = 0.71 + (var.enable_optional_worker ? 0.37 : 0) + (var.enable_optional_alb ? 0.20 : 0)
    planned_maximum     = 8.20 + (var.enable_ecr ? 0.10 : 0) + (var.database_profile == "rds_gp2" ? 27.00 : 0) + 0.71 + (var.enable_optional_worker ? 0.37 : 0) + (var.enable_optional_alb ? 0.20 : 0)
    benchmark_start_cap = 36
    overall_plan_cap    = 40
  }
  description = "Conservative selected-profile projection; benchmark execution is blocked at $36."
}

output "ecr_repository_url" {
  value = var.enable_ecr ? aws_ecr_repository.application[0].repository_url : null
}

output "rds_endpoint" {
  value     = var.database_profile != "ebs_pgvector" ? aws_db_instance.database[0].address : null
  sensitive = true
}

output "ha_public_url" {
  value       = var.enable_ha_profile ? "https://${aws_lb.ha[0].dns_name}" : null
  description = "Optional three-node profile endpoint; null in the economical profile."
}
