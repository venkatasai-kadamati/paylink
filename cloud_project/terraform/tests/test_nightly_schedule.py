import unittest
from unittest.mock import patch

from cloud_project.terraform import nightly_schedule


def service(name, running=1, desired=1, rollout="COMPLETED"):
    return {
        "serviceName": name,
        "status": "ACTIVE",
        "pendingCount": 0,
        "runningCount": running,
        "desiredCount": desired,
        "deployments": [{"rolloutState": rollout}],
    }


class NightlyScheduleTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(nightly_schedule.os.environ, {
            "CLUSTER": "cluster",
            "FRONTEND": "front",
            "BACKEND": "back",
            "DB_IDENTIFIER": "postgres",
            "FRONTEND_COUNT": "1",
            "BACKEND_COUNT": "1",
            "PUBLIC_URL": "https://example.com",
        })
        boto = patch.object(nightly_schedule.boto3, "client")
        health = patch.object(nightly_schedule, "public_health")
        self.addCleanup(env.stop)
        self.addCleanup(boto.stop)
        self.addCleanup(health.stop)
        env.start()
        client = boto.start()
        self.clients = {name: unittest.mock.Mock() for name in ("ecs", "rds", "application-autoscaling")}
        client.side_effect = self.clients.__getitem__
        self.ecs, self.rds, self.scaling = self.clients.values()
        self.health = health.start()
        self.scaling.describe_scalable_targets.return_value = {"ScalableTargets": [{}]}

    def db_status(self, status):
        self.rds.describe_db_instances.return_value = {"DBInstances": [{"DBInstanceStatus": status}]}

    def ecs_services(self, *services):
        self.ecs.describe_services.return_value = {"services": services, "failures": []}

    def run_tick(self, action, **state):
        return nightly_schedule.handler({"action": action, **state}, None)

    def test_shutdown_skips_an_active_deployment(self):
        self.db_status("available")
        self.ecs_services(service("front", rollout="IN_PROGRESS"), service("back"))

        with self.assertRaisesRegex(RuntimeError, "deploying or scaling"):
            self.run_tick("stop")

        self.scaling.register_scalable_target.assert_not_called()
        self.ecs.update_service.assert_not_called()
        self.rds.stop_db_instance.assert_not_called()

    def test_tasks_drain_before_db_is_stopped(self):
        self.db_status("available")
        self.ecs_services(service("front"), service("back"))
        tick = self.run_tick("stop")
        self.assertFalse(tick["done"])
        self.assertTrue(self.scaling.register_scalable_target.call_args.kwargs["SuspendedState"]["DynamicScalingOutSuspended"])
        self.assertEqual([call.kwargs["desiredCount"] for call in self.ecs.update_service.call_args_list], [0, 0])
        self.rds.stop_db_instance.assert_not_called()

        self.ecs_services(service("front", 0, 0), service("back", 1, 0))
        self.assertFalse(self.run_tick(**tick)["done"])
        self.rds.stop_db_instance.assert_not_called()

        self.ecs_services(service("front", 0, 0), service("back", 0, 0))
        self.assertFalse(self.run_tick(**tick)["done"])
        self.rds.stop_db_instance.assert_called_once_with(DBInstanceIdentifier="postgres")

        self.db_status("stopped")
        self.assertTrue(self.run_tick(**tick)["done"])

    def test_restore_waits_for_db_then_ecs_and_public_health(self):
        self.db_status("stopped")
        tick = self.run_tick("start")
        self.assertFalse(tick["done"])
        self.rds.start_db_instance.assert_called_once_with(DBInstanceIdentifier="postgres")
        self.ecs.update_service.assert_not_called()

        self.db_status("starting")
        self.assertFalse(self.run_tick(**tick)["done"])
        self.ecs.update_service.assert_not_called()

        self.db_status("available")
        self.ecs_services(service("front", 0, 0), service("back", 0, 0))
        tick = self.run_tick(**tick)
        self.assertFalse(tick["done"])
        self.assertFalse(self.scaling.register_scalable_target.call_args.kwargs["SuspendedState"]["DynamicScalingOutSuspended"])
        self.assertEqual([call.kwargs["desiredCount"] for call in self.ecs.update_service.call_args_list], [1, 1])
        self.health.assert_not_called()

        self.ecs_services(service("front"), service("back"))
        self.health.side_effect = [False, True]
        self.assertFalse(self.run_tick(**tick)["done"])
        self.assertTrue(self.run_tick(**tick)["done"])
        self.health.assert_called_with("https://example.com")
