from django.contrib.auth.models import AnonymousUser, User
from django.test import RequestFactory, TestCase

from monitoring.views import monitoring_authorized
from user_manager.models import UserAcl


class MonitoringAuthorizationTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.viewer = User.objects.create_user('viewer-test', password='x')
        UserAcl.objects.create(user=self.viewer, user_level=10)

    def request(self, method='GET', user=None):
        request = self.factory.get('/') if method == 'GET' else self.factory.post('/')
        request.user = user or AnonymousUser()
        return request

    def test_anonymous_is_refused(self):
        self.assertFalse(monitoring_authorized(self.request()))

    def test_viewer_may_read(self):
        self.assertTrue(monitoring_authorized(self.request(user=self.viewer)))

    def test_viewer_may_not_change_state(self):
        self.assertFalse(monitoring_authorized(
            self.request('POST', self.viewer), min_level=20, state_change=True))
