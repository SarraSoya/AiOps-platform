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
