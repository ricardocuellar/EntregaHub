import uuid

from django.test import Client, TestCase
from django.utils import timezone

from accounts.models import User
from deliveries.models import Comment, Deliverable, DeliveryVersion
from deliveries.test_versions import VersionFixtures
from projects.models import Membership


class DashboardTests(VersionFixtures, TestCase):
    url = '/api/dashboard/'

    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def comment(self, version, internal=False, author=None, **kwargs):
        return Comment.objects.create(version=version, author=author or self.admin,
                                      text='Comentario de prueba', is_internal=internal, **kwargs)

    def get(self, page=1):
        response = self.client.get(self.url, {'page': page})
        self.assertEqual(response.status_code, 200, response.content)
        for directive in ('private', 'no-store', 'no-cache', 'must-revalidate'):
            self.assertIn(directive, response['Cache-Control'])
        return response.json()

    def test_counts_do_not_multiply_by_versions_comments_or_memberships(self):
        versions = [self.fixture_version(status, number=index) for index, status in
                    enumerate(DeliveryVersion.Status.values, 1)]
        self.make_deliverable(self.project)  # No visible content for a client.
        draft_only = self.make_deliverable(self.project)
        self.fixture_version('borrador', deliverable=draft_only)
        self.fixture_version('en_revision', deliverable=self.other_deliverable)
        self.fixture_version('aprobada', deliverable=self.foreign_deliverable)
        self.comment(versions[1], author=self.outsider)  # Preserve actual historical actor.
        self.comment(versions[1])
        self.comment(versions[1], internal=True)
        self.comment(versions[0])  # Even a legacy noninternal draft comment is hidden.
        for user, projects, deliverables, counts, activity in [
            (self.admin, 3, 5, [2, 2, 1, 2], 11),
            (self.collaborator, 1, 3, [2, 1, 1, 1], 9),
            (self.client_user, 1, 1, [0, 1, 1, 1], 5),
        ]:
            with self.subTest(role=user.role):
                self.authenticate(user)
                data = self.get()
                self.assertEqual(set(data), {'projects_count', 'deliverables_count',
                                             'versions_by_status', 'activity'})
                self.assertEqual(data['projects_count'], projects)
                self.assertEqual(data['deliverables_count'], deliverables)
                self.assertEqual(data['versions_by_status'], dict(zip(DeliveryVersion.Status.values, counts)))
                self.assertEqual(data['activity']['count'], activity)
                self.assertEqual({row['kind'] for row in data['activity']['results']}, {'version', 'comment'})
                historical = [r for r in data['activity']['results'] if r['actor'] == str(self.outsider.pk)]
                self.assertEqual(len(historical), 1)
                self.assertEqual(historical[0]['actor_name'], self.outsider.username)

    def test_activity_contract_uuid_collision_and_stable_date_kind_id_order(self):
        version = self.fixture_version('en_revision')
        comments = [self.comment(version, id=version.pk), self.comment(version, id=uuid.uuid4())]
        timestamp = timezone.now()
        DeliveryVersion.objects.update(created_at=timestamp)
        Comment.objects.update(created_at=timestamp)
        self.authenticate(self.client_user)
        data = self.get()['activity']
        expected = [('comment', str(c.pk)) for c in sorted(comments, key=lambda c: c.pk)]
        expected += [('version', str(version.pk))]
        self.assertEqual([(r['kind'], r['id']) for r in data['results']], expected)
        self.assertEqual(data['count'], 3)
        for row in data['results']:
            self.assertEqual(set(row), {'kind', 'id', 'version', 'deliverable', 'actor', 'actor_name', 'created_at'})
            self.assertEqual(row['version'], str(version.pk))
            self.assertEqual(row['deliverable'], str(self.deliverable.pk))
            self.assertEqual(row['actor'], str(self.admin.pk))
            self.assertEqual(row['actor_name'], self.admin.first_name)
            self.assertEqual(row['created_at'], timestamp.isoformat().replace('+00:00', 'Z'))
            for field in ('id', 'version', 'deliverable', 'actor'):
                self.assertEqual(str(uuid.UUID(row[field])), row[field])
        # A newer comment goes first; ties still have a total order.
        Comment.objects.filter(pk=comments[0].pk).update(created_at=timestamp + timezone.timedelta(seconds=1))
        self.assertEqual(self.get()['activity']['results'][0]['id'], str(comments[0].pk))

    def test_page_only_paginates_activity_and_filters_before_count(self):
        version = self.fixture_version('en_revision')
        for index in range(47):
            self.comment(version, internal=index % 2 == 0)
        self.authenticate(self.client_user)
        first, second = self.get(), self.get(2)
        self.assertEqual(set(first['activity']), {'count', 'next', 'previous', 'results'})
        self.assertEqual(first['activity']['count'], 24)  # 23 comments + creation.
        self.assertEqual(len(first['activity']['results']), 20)
        self.assertEqual(len(second['activity']['results']), 4)
        self.assertEqual(first['activity']['next'], 'http://testserver/api/dashboard/?page=2')
        self.assertIsNone(first['activity']['previous'])
        self.assertIsNone(second['activity']['next'])
        self.assertEqual(second['activity']['previous'], 'http://testserver/api/dashboard/')
        for field in ('projects_count', 'deliverables_count', 'versions_by_status'):
            self.assertEqual(first[field], second[field])
        rows = first['activity']['results'] + second['activity']['results']
        self.assertEqual(len({(r['kind'], r['id']) for r in rows}), 24)
        self.assertEqual(self.get(), first)  # Read retries are unchanged.
        for page in [0, -1, 3, 'invalid']:
            self.assertEqual(self.client.get(self.url, {'page': page}).status_code, 404)
        overridden = self.client.get(self.url + '?page_size=100&ordering=id').json()
        self.assertEqual(overridden['activity']['results'], first['activity']['results'])
        self.assertEqual(overridden['activity']['count'], 24)

    def test_hidden_drafts_and_internal_comments_never_change_any_client_page(self):
        for index in range(21):
            self.fixture_version('cambios_solicitados', number=index + 1)
        visible = DeliveryVersion.objects.first()
        self.authenticate(self.client_user)
        before = [self.get(), self.get(2)]
        draft = self.fixture_version('borrador', number=9999)
        draft_only = self.make_deliverable(self.project)
        other_draft = self.fixture_version('borrador', deliverable=draft_only)
        for index in range(43):
            self.comment(visible, internal=True)
            self.comment(draft)
            self.comment(other_draft)
        self.assertEqual([self.get(), self.get(2)], before)
        self.assertEqual(self.client.get(self.url + '?page=3').status_code, 404)
        self.assertNotIn(str(draft.pk), str(before))
        self.assertEqual(before[0]['versions_by_status']['borrador'], 0)

    def test_empty_outsider_unassigned_client_wrong_organization_and_revocation(self):
        self.fixture_version('en_revision')
        empty = {'projects_count': 0, 'deliverables_count': 0,
                 'versions_by_status': dict.fromkeys(DeliveryVersion.Status.values, 0),
                 'activity': {'count': 0, 'next': None, 'previous': None, 'results': []}}
        self.authenticate(self.outsider)
        self.assertEqual(self.get(), empty)
        self.authenticate(self.client_user)
        Membership.objects.filter(project=self.project, user=self.client_user).delete()
        self.assertEqual(self.get(), empty)  # Same organization alone grants nothing.
        Membership.objects.create(project=self.project, user=self.client_user)
        User.objects.filter(pk=self.client_user.pk).update(organization=self.other_organization)
        # Foreign membership is compatible now, but exposes only its project (no versions).
        self.assertEqual(self.get(), {**empty, 'projects_count': 1})
        Membership.objects.filter(user=self.client_user).delete()
        self.assertEqual(self.get(), empty)
        self.authenticate(self.collaborator)
        Membership.objects.filter(user=self.collaborator).delete()
        self.assertEqual(self.get(), empty)

    def test_anonymous_and_inactive_accounts_are_denied(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        for user in (self.admin, self.collaborator, self.client_user):
            self.authenticate(user)
            self.assertEqual(self.client.get(self.url).status_code, 200)
            User.objects.filter(pk=user.pk).update(is_active=False)
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.assertEqual(self.client.get(self.url + '?page=2').status_code, 403)

    def test_reads_and_unsupported_methods_do_not_change_records_or_files(self):
        version = self.fixture_version('aprobada')
        self.comment(version)
        self.authenticate(self.admin)
        models = (Deliverable, DeliveryVersion, Comment)
        rows = {m: list(m.objects.order_by('pk').values()) for m in models}
        files = self.file_snapshot()
        self.get()
        self.get()
        for method in ('post', 'put', 'patch', 'delete'):
            self.assertEqual(getattr(self.client, method)(self.url, {}, content_type='application/json',
                             HTTP_X_CSRFTOKEN=self.token).status_code, 405)
        self.assertEqual({m: list(m.objects.order_by('pk').values()) for m in models}, rows)
        self.assertEqual(self.file_snapshot(), files)

    def test_account_switch_on_same_session_gets_only_new_accounts_data(self):
        self.fixture_version('borrador')
        self.authenticate(self.admin)
        self.assertEqual(self.get()['activity']['count'], 1)
        response = self.client.post('/api/auth/login/', {
            'username': self.client_user.username, 'password': self.password,
        }, content_type='application/json', HTTP_X_CSRFTOKEN=self.token)
        self.assertEqual(response.status_code, 200)
        data = self.get()
        self.assertEqual(data['activity']['results'], [])
        self.assertEqual(data['deliverables_count'], 0)
        self.assertEqual(data['versions_by_status']['borrador'], 0)
