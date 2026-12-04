from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from fleet_commander.command_functions import abort_command_task, claim_command_task
from fleet_commander.models import (
    Command,
    CommandJob,
    CommandSchedule,
    CommandTask,
    format_interval,
    parse_interval,
)
from router_manager.models import Router


class IntervalTests(TestCase):
    def test_round_trip(self):
        self.assertEqual(parse_interval('7d'), 10080)
        self.assertEqual(parse_interval('24h'), 1440)
        self.assertEqual(parse_interval('30m'), 30)
        self.assertEqual(parse_interval('0'), 0)
        self.assertEqual(format_interval(10080), '7d')
        self.assertEqual(format_interval(1440), '1d')
        self.assertEqual(format_interval(0), 'One time')


class ScheduleTests(TestCase):
    def setUp(self):
        self.command = Command.objects.create(name='schedule-test', enabled=True, max_retry=1)

    def test_one_time_schedule(self):
        start = timezone.now() + timedelta(minutes=5)
        schedule = CommandSchedule.objects.create(
            command=self.command, enabled=True, start_at=start, repeat_interval=0)
        self.assertEqual(schedule.calculate_next_run, start)
        # A real single run happens at (or after) its start time.
        schedule.last_run = start + timedelta(seconds=1)
        self.assertIsNone(schedule.calculate_next_run)

    def test_recurring_schedule_is_in_the_future(self):
        schedule = CommandSchedule.objects.create(
            command=self.command, enabled=True,
            start_at=timezone.now() - timedelta(days=2), repeat_interval=60)
        next_run = schedule.calculate_next_run
        self.assertIsNotNone(next_run)
        self.assertGreater(next_run, timezone.now())


class ClaimTests(TestCase):
    def setUp(self):
        self.command = Command.objects.create(name='claim-test', enabled=True, max_retry=1)
        self.router = Router.objects.create(
            name='claim-router', address='192.0.2.10', router_type='routeros')
        self.job = CommandJob.objects.create(command=self.command, exec_source='manual')
        self.task = CommandTask.objects.create(
            job=self.job, router=self.router, command_payload='')

    def test_claim_is_exclusive_and_abort_wins(self):
        token = claim_command_task(self.task)
        self.assertIsNotNone(token)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'running')
        self.assertIsNone(claim_command_task(self.task))

        self.assertTrue(abort_command_task(self.task, reason='test abort'))
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'aborted')
        self.assertEqual(self.task.error_message, 'test abort')
