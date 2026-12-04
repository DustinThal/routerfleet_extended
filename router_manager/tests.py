from django.test import TestCase

from router_manager.models import BackupSchedule, Router, RouterStatus


class RelatedRowSignalTests(TestCase):
    def test_every_router_gets_status_and_schedule(self):
        router = Router.objects.create(
            name='signal-test', address='192.0.2.20', router_type='routeros')
        self.assertTrue(RouterStatus.objects.filter(router=router).exists())
        self.assertTrue(BackupSchedule.objects.filter(router=router).exists())
