import json
from unittest.mock import Mock
from uuid import uuid4

from botocore.exceptions import ClientError

from backend.app import notifications, paybot


def test_receipt_queue_uses_only_job_type_and_reference(monkeypatch):
    sqs = Mock()
    monkeypatch.setattr(notifications.boto3, "client", Mock(return_value=sqs))
    monkeypatch.setenv("PAYLINK_NOTIFICATION_QUEUE_URL", "queue")
    reference = uuid4()
    notifications.enqueue("transfer", reference)
    request = sqs.send_message.call_args.kwargs
    assert request["MessageDeduplicationId"] == f"transfer:{reference}"
    assert json.loads(request["MessageBody"]) == {"kind": "transfer", "reference": str(reference)}
    sqs.send_message.side_effect = ClientError({"Error": {"Code": "ServiceUnavailable"}}, "SendMessage")
    notifications.enqueue("transfer", reference)


def test_email_uses_only_configured_demo_destination():
    ses = Mock()
    notifications.deliver({"kind": "invitation", "reference": str(uuid4())}, ses,
                          "sender@example.test", "demo@example.test", "configuration")
    request = ses.send_email.call_args.kwargs
    assert request["Destination"] == {"ToAddresses": ["demo@example.test"]}
    assert request["Content"]["Simple"]["Subject"]["Data"] == "PayLink demo joint-account invitation"


def test_paybot_uses_sdk_role_credentials(monkeypatch):
    client = Mock()
    factory = Mock(return_value=client)
    monkeypatch.setattr(notifications.boto3, "client", factory)
    monkeypatch.setenv("PAYBOT_PROVIDER", "bedrock")
    monkeypatch.setenv("PAYBOT_BEDROCK_MODEL_ID", "amazon.nova-lite-v1:0")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    assert paybot.provider().client is client
    assert not any(key.startswith("aws_") for key in factory.call_args.kwargs)
