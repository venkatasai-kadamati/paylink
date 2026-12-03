import json
import os
from urllib.error import URLError
from urllib.request import Request, urlopen

import boto3
from botocore.exceptions import ClientError


def services(ecs, cluster, names):
    result = ecs.describe_services(cluster=cluster, services=list(names))
    by_name = {service["serviceName"]: service for service in result["services"]}
    if result["failures"] or set(by_name) != names or any(
        service["status"] != "ACTIVE" for service in by_name.values()
    ):
        raise RuntimeError("Both PayLink ECS services must be active")
    return by_name


def stable(service):
    deployments = service["deployments"]
    return (
        len(deployments) == 1
        and deployments[0]["rolloutState"] == "COMPLETED"
        and service["pendingCount"] == 0
        and service["runningCount"] == service["desiredCount"]
    )


def suspend_scaling(cluster, backend, suspend):
    client = boto3.client("application-autoscaling")
    resource_id = f"service/{cluster}/{backend}"
    dimension = "ecs:service:DesiredCount"
    suspension = {
        "DynamicScalingInSuspended": suspend,
        "DynamicScalingOutSuspended": suspend,
        "ScheduledScalingSuspended": suspend,
    }
    targets = client.describe_scalable_targets(
        ServiceNamespace="ecs", ResourceIds=[resource_id], ScalableDimension=dimension
    )["ScalableTargets"]
    if len(targets) != 1:
        raise RuntimeError("Expected one backend scalable target")
    if targets[0].get("SuspendedState") == suspension:
        return
    client.register_scalable_target(
        ServiceNamespace="ecs",
        ResourceId=resource_id,
        ScalableDimension=dimension,
        SuspendedState=suspension,
    )


def change_db(action, identifier):
    try:
        action(DBInstanceIdentifier=identifier)
    except ClientError as exc:
        if exc.response["Error"]["Code"] not in {"InvalidDBInstanceState", "InvalidDBInstanceStateFault"}:
            raise
        # A concurrent RDS transition can invalidate the status we just read. Recheck on the next tick.


def public_health(base_url):
    try:
        with urlopen(Request(f"{base_url}/", method="GET"), timeout=5) as site:
            if site.status != 200:
                return False
        with urlopen(f"{base_url}/api/health", timeout=5) as api:
            health = json.load(api)
            return (
                api.status == 200
                and isinstance(health, dict)
                and health.get("status") == "ok"
                and health.get("database") == "connected"
            )
    except (URLError, TimeoutError, ValueError):
        return False


def handler(event, _context):
    action = event["action"]
    if action not in {"stop", "start"}:
        raise ValueError("Expected action 'stop' or 'start'")

    cluster, backend, frontend, identifier = (
        os.environ[key] for key in ("CLUSTER", "BACKEND", "FRONTEND", "DB_IDENTIFIER")
    )
    ecs, rds = boto3.client("ecs"), boto3.client("rds")
    phase = event.get("phase", "initial")
    status = rds.describe_db_instances(DBInstanceIdentifier=identifier)["DBInstances"][0]["DBInstanceStatus"]
    names = {backend, frontend}

    if action == "stop":
        current = services(ecs, cluster, names)
        if phase == "initial":
            if any(not stable(service) for service in current.values()):
                raise RuntimeError("Skipping overnight stop: an ECS service is deploying or scaling")
            suspend_scaling(cluster, backend, True)
        for name in (frontend, backend):
            if current[name]["desiredCount"] != 0:
                ecs.update_service(cluster=cluster, service=name, desiredCount=0)
        drained = all(
            service["desiredCount"] == service["runningCount"] == service["pendingCount"] == 0
            for service in current.values()
        )
        if drained and status == "available":
            change_db(rds.stop_db_instance, identifier)
        return {"action": action, "phase": "draining", "done": drained and status == "stopped"}

    pending = {"action": action, "done": False}
    if status == "stopped":
        change_db(rds.start_db_instance, identifier)
    if status != "available":
        return pending

    desired = {
        backend: int(os.environ["BACKEND_COUNT"]),
        frontend: int(os.environ["FRONTEND_COUNT"]),
    }
    current = services(ecs, cluster, names)
    if phase != "checking":
        for name, count in desired.items():
            if current[name]["desiredCount"] < count:
                ecs.update_service(cluster=cluster, service=name, desiredCount=count)
        suspend_scaling(cluster, backend, False)
    ready = all(
        current[name]["runningCount"] >= count and stable(current[name])
        for name, count in desired.items()
    )
    return {
        "action": action,
        "phase": "checking",
        "done": ready and public_health(os.environ["PUBLIC_URL"]),
    }
