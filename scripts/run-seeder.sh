#!/usr/bin/env bash
# Runs the application-database seeder once in a cloud environment, then prints
# its log and exits with its exit code.
#
# Nothing schedules the seeder: an idle demo should cost nothing. This is how it
# gets run -- from a terminal, or by the "Seed an environment" workflow, which
# calls this same script so the two cannot drift apart.
set -euo pipefail

usage() {
  cat >&2 <<USAGE
usage: run-seeder.sh <environment> [command...]

examples:
  ./scripts/run-seeder.sh nonprod backfill --days 120 --signups-per-day 40
  ./scripts/run-seeder.sh nonprod run --rounds 1 --signups 40
  ./scripts/run-seeder.sh nonprod add-column --table users --column marketing_opt_in --type text
USAGE
  exit 2
}

ENVIRONMENT="${1:-}"
[[ -n "$ENVIRONMENT" ]] || usage
shift

CLUSTER="${ENVIRONMENT}-data-platform"
FAMILY="${SEEDER_TASK_FAMILY:-${ENVIRONMENT}-appdb-seeder}"
LOG_GROUP="/aws/ecs/${ENVIRONMENT}-data-platform"

# The network configuration is not part of a task definition, so it has to be
# supplied per run. Discovered from the environment's tags rather than
# hardcoded, so this keeps working when the VPC is rebuilt.
vpc_id=$(aws ec2 describe-vpcs \
  --filters "Name=tag:Name,Values=${ENVIRONMENT}-vpc" \
  --query 'Vpcs[0].VpcId' --output text)
[[ "$vpc_id" != "None" ]] || { echo "No VPC tagged ${ENVIRONMENT}-vpc." >&2; exit 1; }

subnets=$(aws ec2 describe-subnets \
  --filters "Name=vpc-id,Values=${vpc_id}" "Name=tag:Tier,Values=public" \
  --query 'Subnets[].SubnetId' --output text | tr '\t' ',')

security_group=$(aws ec2 describe-security-groups \
  --filters "Name=vpc-id,Values=${vpc_id}" "Name=tag:Name,Values=${ENVIRONMENT}-service" \
  --query 'SecurityGroups[0].GroupId' --output text)

container=$(aws ecs describe-task-definition --task-definition "$FAMILY" \
  --query 'taskDefinition.containerDefinitions[0].name' --output text)

overrides='{}'
if [[ $# -gt 0 ]]; then
  # `--args` so a command argument is passed as data, never spliced into a
  # shell or a JSON string.
  overrides=$(jq -n --arg name "$container" --args \
    '{containerOverrides: [{name: $name, command: $ARGS.positional}]}' "$@")
fi

echo "Starting ${FAMILY} in ${CLUSTER}: ${*:-<image default>}"
task_arn=$(aws ecs run-task \
  --cluster "$CLUSTER" \
  --task-definition "$FAMILY" \
  --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[${subnets}],securityGroups=[${security_group}],assignPublicIp=ENABLED}" \
  --overrides "$overrides" \
  --query 'tasks[0].taskArn' --output text)

task_id="${task_arn##*/}"
echo "Task ${task_id}. Waiting..."
aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$task_arn"

exit_code=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task_arn" \
  --query "tasks[0].containers[?name=='${container}'].exitCode | [0]" --output text)
reason=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task_arn" \
  --query 'tasks[0].stoppedReason' --output text)

echo
echo "=== log ========================================================"
aws logs get-log-events \
  --log-group-name "$LOG_GROUP" \
  --log-stream-name "ecs/${container}/${task_id}" \
  --query 'events[].message' --output text 2>/dev/null || echo "(no log stream yet)"

echo
echo "=== result ====================================================="
echo "exit code: ${exit_code}"
echo "reason:    ${reason}"

[[ "$exit_code" == "0" ]] || exit 1
