"""Best-effort synthetic demo notifications; the ledger is never retried by this worker."""

import json
import logging
import os
from threading import Event, Thread
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

LOG = logging.getLogger(__name__)
SUBJECTS = {
    "transfer": "PayLink demo payment receipt",
    "invitation": "PayLink demo joint-account invitation",
}
OPTIONS = Config(connect_timeout=2, read_timeout=5, retries={"total_max_attempts": 1})


def enqueue(kind: str, reference: UUID) -> None:
    queue = os.getenv("PAYLINK_NOTIFICATION_QUEUE_URL")
    if not queue:
        return
    try:
        boto3.client("sqs", config=OPTIONS).send_message(
            QueueUrl=queue,
            MessageGroupId=kind,
            MessageDeduplicationId=f"{kind}:{reference}",
            MessageBody=json.dumps({"kind": kind, "reference": str(reference)}),
        )
    except (BotoCoreError, ClientError) as exc:
        LOG.warning("Notification queue unavailable: %s", type(exc).__name__)
    else:
        LOG.info("Demo notification queued: %s", kind)


def deliver(job, ses, sender, destination, configuration_set):
    kind, reference = job["kind"], UUID(job["reference"])
    subject = SUBJECTS[kind]
    ses.send_email(
        FromEmailAddress=sender,
        Destination={"ToAddresses": [destination]},
        ConfigurationSetName=configuration_set,
        Content={"Simple": {
            "Subject": {"Data": subject},
            "Body": {"Text": {"Data": (
                f"{subject}. Demo reference: {reference}. "
                "Sign in to PayLink to view details. No real money was moved."
            )}},
        }},
    )


def worker(queue, sender, destination, configuration_set, stop):
    sqs, ses = (boto3.client(service, config=OPTIONS) for service in ("sqs", "sesv2"))
    while not stop.is_set():
        try:
            result = sqs.receive_message(QueueUrl=queue, MaxNumberOfMessages=1, WaitTimeSeconds=3)
            for message in result.get("Messages", []):
                deliver(json.loads(message["Body"]), ses, sender, destination, configuration_set)
                sqs.delete_message(QueueUrl=queue, ReceiptHandle=message["ReceiptHandle"])
        except (BotoCoreError, ClientError, ValueError, KeyError, TypeError) as exc:
            LOG.warning("Demo notification not delivered: %s", type(exc).__name__)
            stop.wait(3)


def start_worker():
    settings = [os.getenv(f"PAYLINK_{name}") for name in (
        "NOTIFICATION_QUEUE_URL", "EMAIL_FROM", "EMAIL_DEMO_RECIPIENT", "SES_CONFIGURATION_SET",
    )]
    if not all(value and value != "disabled" for value in settings):
        return lambda: None
    stop = Event()
    thread = Thread(target=worker, args=(*settings, stop), daemon=True, name="paylink-notifications")
    thread.start()
    return stop.set
