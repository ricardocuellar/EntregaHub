import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from deliveries.models import Comment, Decision, DeliveryVersion
from deliveries.test_versions import VersionFixtures, pdf_bytes, pdf_upload


class ApprovalJourney(VersionFixtures):
    """Real API writes; isolated test database and TemporaryDirectory storage."""

    def comment_url(self, version):
        return f'/api/versions/{version.pk}/comments/'

    def decision_url(self, version):
        return f'/api/versions/{version.pk}/decisions/'

    def submit(self, version):
        return self.client.post(f'/api/versions/{version.pk}/submit-review/', data='',
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def comment(self, version, text):
        return self.client.post(self.comment_url(version), {'text': text},
                                content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def approve(self, version, key=None, action='aprobar'):
        return self.client.post(self.decision_url(version), {
            'action': action, 'request_id': str(key or uuid.uuid4()),
        }, content_type='application/json', HTTP_X_CSRFTOKEN=self.token)

    def checked_json(self, response, status=200):
        self.assertEqual(response.status_code, status, response.content)
        self.assertIn('no-store', response['Cache-Control'])
        return response.json()

    def upload_draft(self, content):
        self.authenticate(self.collaborator)
        before = timezone.now()
        data = self.checked_json(self.post(pdf=pdf_upload(content)), 201)
        version = DeliveryVersion.objects.get(pk=data['id'])
        self.assertEqual(version.pk.version, 4)
        self.assertEqual(data['author'], str(self.collaborator.pk))
        self.assertEqual(parse_datetime(data['created_at']), version.created_at)
        self.assertLessEqual(before, version.created_at)
        self.assertLessEqual(version.created_at, timezone.now())
        self.assertEqual(data['status'], 'borrador')
        for field in ('submitted_by', 'submitted_at', 'decision'):
            self.assertIsNone(data[field])
        return version, data

    def reviewed(self):
        version, draft = self.upload_draft(pdf_bytes(width=120))
        internal = self.checked_json(self.comment(version, 'Nota interna anterior al envío'), 201)
        self.assertTrue(internal['is_internal'])
        before = timezone.now()
        review = self.checked_json(self.submit(version))
        self.assertEqual(review['status'], 'en_revision')
        self.assertEqual(review['submitted_by'], str(self.collaborator.pk))
        self.assertLessEqual(before, parse_datetime(review['submitted_at']))
        self.assertLessEqual(parse_datetime(review['submitted_at']), timezone.now())
        for field in ('id', 'number', 'author', 'created_at', 'download_url'):
            self.assertEqual(review[field], draft[field])
        public = []
        for user in (self.admin, self.collaborator, self.client_user):
            self.authenticate(user)
            public.append(self.checked_json(self.comment(version, f'Previo de {user.role}'), 201))
            self.assertFalse(public[-1]['is_internal'])
        return version, review, internal, public

    def snapshot(self, version):
        files = self.file_snapshot()
        return {
            'version': DeliveryVersion.objects.filter(pk=version.pk).values().get(),
            'decision': list(Decision.objects.filter(version=version).values()),
            'comments': list(Comment.objects.filter(version=version).order_by('pk').values()),
            'files': files,
            'sha256': {name: hashlib.sha256(content).hexdigest() for name, content in files.items()},
        }

    def download(self, version, expected):
        response = self.client.get(f'/api/versions/{version.pk}/download/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('attachment;', response['Content-Disposition'])
        self.assertEqual(response['Content-Type'], 'application/pdf')
        # Django's test client closes the stream safely when iteration finishes.
        content = b''.join(response.streaming_content)
        self.assertEqual(content, expected)
        self.assertEqual(hashlib.sha256(content).digest(), hashlib.sha256(expected).digest())

    def comments_visible_to(self, version, user, expected):
        self.authenticate(user)
        data = self.checked_json(self.client.get(self.comment_url(version)))
        self.assertEqual(data, {'count': len(expected), 'next': None, 'previous': None, 'results': expected})


class ApprovalIntegrityTests(ApprovalJourney, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def approved(self):
        version, review, internal, public = self.reviewed()
        previous = self.snapshot(version)
        self.authenticate(self.client_user)
        key = uuid.uuid4()
        before = timezone.now()
        decision = self.checked_json(self.approve(version, key), 201)
        saved = Decision.objects.get(version=version)
        self.assertEqual(saved.pk.version, 4)
        self.assertEqual(saved.actor_id, self.client_user.pk)
        self.assertEqual(saved.request_id, key)
        self.assertEqual(saved.action, 'aprobar')
        self.assertEqual(decision['version'], str(version.pk))
        self.assertEqual(parse_datetime(decision['created_at']), saved.created_at)
        self.assertLessEqual(before, saved.created_at)
        self.assertLessEqual(saved.created_at, timezone.now())
        approved = self.checked_json(self.client.get(self.detail_url(version)))
        self.assertEqual(approved, {**review, 'status': 'aprobada', 'decision': decision, 'comments_locked': True})
        current = self.snapshot(version)
        self.assertEqual(current['version'], {**previous['version'], 'status': 'aprobada'})
        for field in ('comments', 'files', 'sha256'):
            self.assertEqual(current[field], previous[field])
        return version, approved, internal, public, key

    def test_approved_rejects_mutations_and_retries_preserve_every_field_and_pdf(self):
        version, approved, internal, public, key = self.approved()
        frozen = self.snapshot(version)
        for user in (self.admin, self.collaborator, self.client_user):
            self.comments_visible_to(version, user, public if user == self.client_user else [internal, *public])
            self.assertEqual(self.checked_json(self.client.get(self.detail_url(version))), approved)
            self.download(version, pdf_bytes(width=120))
            # Explicitly observe approval before every attempt; a race cannot grant permission.
            for method in ('patch', 'delete'):
                for url, body in (
                    (self.detail_url(version), {'status': 'borrador', 'author': str(self.outsider.pk)}),
                    (self.decision_url(version), {'action': 'solicitar_cambios'}),
                    (self.comment_url(version), {'text': 'Reescrito'}),
                ):
                    with self.subTest(role=user.role, method=method, url=url):
                        response = getattr(self.client, method)(url, body, content_type='application/json',
                                                               HTTP_X_CSRFTOKEN=self.token)
                        self.assertEqual(response.status_code, 403 if url == self.detail_url(version)
                                         or (url == self.decision_url(version) and user != self.client_user)
                                         else 405)
                        self.assertIn('no-store', response['Cache-Control'])
                        self.assertEqual(self.snapshot(version), frozen)
            # Real multipart replacement attempts, rather than JSON filenames.
            for method in ('post', 'patch'):
                body = encode_multipart(BOUNDARY, {'pdf': pdf_upload(pdf_bytes(width=240))})
                response = self.client.generic(method.upper(), self.detail_url(version), body,
                                                content_type=MULTIPART_CONTENT,
                                                HTTP_X_CSRFTOKEN=self.token)
                self.assertEqual(response.status_code, 405 if method == 'post'
                                 and user != self.client_user else 403)
                self.assertIn('no-store', response['Cache-Control'])
                self.assertEqual(self.snapshot(version), frozen)
            self.checked_json(self.comment(version, 'Después de observar aprobada'), 409)
            self.assertEqual(self.snapshot(version), frozen)
            self.checked_json(self.submit(version), 403 if user == self.client_user else 409)
            self.assertEqual(self.snapshot(version), frozen)
        self.authenticate(self.client_user)
        # Exact retry is the sole accepted write response and creates nothing.
        self.assertEqual(self.checked_json(self.approve(version, key)), approved['decision'])
        for request_key, action in ((key, 'solicitar_cambios'), (None, 'aprobar'), (None, 'solicitar_cambios')):
            self.checked_json(self.approve(version, request_key, action), 409)
            self.assertEqual(self.snapshot(version), frozen)
        self.assertEqual(self.checked_json(self.client.get(self.versions_url()))['results'], [approved])
        events = self.checked_json(self.client.get('/api/dashboard/'))['activity']['results']
        self.assertEqual([e['id'] for e in events if e['kind'] == 'decision'], [approved['decision']['id']])
        self.assertNotIn(internal['text'], str(events))
        self.download(version, pdf_bytes(width=120))
        self.assertEqual(self.snapshot(version), frozen)

    def test_new_version_is_independent_and_open_versions_block_another_upload(self):
        version, approved, internal, public, _ = self.approved()
        frozen = self.snapshot(version)
        next_bytes = pdf_bytes(width=240)
        new, draft = self.upload_draft(next_bytes)
        self.assertNotEqual(new.pk, version.pk)
        self.assertNotEqual(new.pdf.name, version.pdf.name)
        self.assertEqual(new.number, version.number + 1)
        self.assertGreater(new.created_at, version.created_at)
        self.assertIsNone(new.submitted_by_id)
        self.assertIsNone(new.submitted_at)
        self.assertFalse(Decision.objects.filter(version=new).exists())
        self.assertFalse(Comment.objects.filter(version=new).exists())
        self.download(new, next_bytes)
        self.assertEqual(self.checked_json(self.client.get(self.comment_url(new)))['results'], [])
        self.assertEqual(self.checked_json(self.client.get(self.versions_url()))['results'], [approved, draft])
        # Snapshot includes all files, so account explicitly for the new owned file.
        frozen['files'][new.pdf.name] = next_bytes
        frozen['sha256'][new.pdf.name] = hashlib.sha256(next_bytes).hexdigest()
        self.assertEqual(self.snapshot(version), frozen)
        for state in ('borrador', 'en_revision'):
            with self.subTest(open_state=state):
                self.authenticate(self.collaborator)
                if state == 'en_revision':
                    self.checked_json(self.submit(new))
                open_snapshot = self.snapshot(new)
                for _ in range(2):
                    self.checked_json(self.post(), 409)
                    self.assertEqual(self.snapshot(new), open_snapshot)
                    self.assertEqual(self.snapshot(version), frozen)
                    self.assertEqual(DeliveryVersion.objects.count(), 2)
                self.assertFalse(Comment.objects.filter(version=new).exists())
                self.assertFalse(Decision.objects.filter(version=new).exists())
                for user in (self.admin, self.collaborator, self.client_user):
                    self.comments_visible_to(version, user, public if user == self.client_user else [internal, *public])
                    self.assertEqual(self.checked_json(self.client.get(self.detail_url(version))), approved)
                    self.download(version, pdf_bytes(width=120))
                    if state == 'borrador' and user == self.client_user:
                        for url in (self.detail_url(new), self.comment_url(new), draft['download_url']):
                            self.assertEqual(self.client.get(url).status_code, 404)
                        self.assertEqual(self.checked_json(self.client.get(self.versions_url()))['results'], [approved])
        self.assertEqual(self.snapshot(version), frozen)

    def test_approval_locks_earlier_versions_only_in_same_deliverable(self):
        version, _, internal, public = self.reviewed()
        self.authenticate(self.client_user)
        self.checked_json(self.approve(version, action='solicitar_cambios'), 201)
        # Even a higher approved number in the same project must not cross deliverables.
        other = self.fixture_version('en_revision', number=99,
                                     deliverable=self.make_deliverable(self.project))
        self.checked_json(self.approve(other), 201)
        new, _ = self.upload_draft(pdf_bytes(width=240))
        for state in ('borrador', 'en_revision'):
            if state == 'en_revision':
                self.authenticate(self.collaborator)
                self.checked_json(self.submit(new))
            for user in (self.admin, self.collaborator, self.client_user):
                self.authenticate(user)
                public.append(self.checked_json(self.comment(version, f'V2 {state}: {user.role}'), 201))
        frozen = self.snapshot(version)
        self.authenticate(self.client_user)
        self.checked_json(self.approve(new), 201)
        self.assertEqual(self.snapshot(version), frozen)
        for user in (self.admin, self.collaborator, self.client_user):
            self.comments_visible_to(version, user, public if user == self.client_user else [internal, *public])
            for target in (version, new):
                self.checked_json(self.comment(target, 'Cerrada por aprobación'), 409)
                detail = self.checked_json(self.client.get(self.detail_url(target)))
                self.assertIs(detail['comments_locked'], True)
                # The closed-object response takes precedence over invalid JSON/text.
                for body in ('{', '{"text":""}'):
                    self.checked_json(self.client.post(self.comment_url(target), body,
                                      content_type='application/json', HTTP_X_CSRFTOKEN=self.token), 409)
            self.assertEqual(self.snapshot(version), frozen)
            self.download(version, pdf_bytes(width=120))
            self.download(new, pdf_bytes(width=240))
            rows = self.checked_json(self.client.get(self.versions_url()))['results']
            self.assertEqual([r['comments_locked'] for r in rows], [True, True])
        self.authenticate(self.outsider)
        self.checked_json(self.comment(version, 'Sin acceso'), 404)
        self.assertEqual(self.snapshot(version), frozen)

        later, draft = self.upload_draft(pdf_bytes(width=360))
        self.assertEqual(later.number, 3)
        self.assertIs(draft['comments_locked'], False)
        for state in ('borrador', 'en_revision'):
            if state == 'en_revision':
                self.authenticate(self.collaborator)
                self.assertIs(self.checked_json(self.submit(later))['comments_locked'], False)
            for user in (self.admin, self.collaborator, self.client_user):
                self.authenticate(user)
                hidden = state == 'borrador' and user == self.client_user
                comment = self.checked_json(self.comment(later, f'V3 {state}: {user.role}'),
                                            404 if hidden else 201)
                if hidden:
                    self.checked_json(self.client.get(self.detail_url(later)), 404)
                else:
                    self.assertEqual(comment['is_internal'], state == 'borrador')
                    self.assertIs(self.checked_json(self.client.get(self.detail_url(later)))['comments_locked'], False)
        visible = self.checked_json(self.client.get(self.comment_url(later)))['results']
        self.assertEqual(len(visible), 3)
        self.assertTrue(all(not row['is_internal'] for row in visible))


class CommentApprovalConcurrencyTests(ApprovalJourney, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(connection.vendor, 'postgresql')
        self.create_fixtures()

    def ordered_race(self, first_action, later_approval=False):
        version, _, internal, public = self.reviewed()
        approval_version = version
        if later_approval:
            self.authenticate(self.client_user)
            self.checked_json(self.approve(version, action='solicitar_cambios'), 201)
            approval_version, _ = self.upload_draft(pdf_bytes(width=240))
            self.checked_json(self.submit(approval_version))
        before = self.snapshot(version)
        decision_count = Decision.objects.count()
        clients = {}
        for action in ('approve', 'comment'):
            self.authenticate(self.client_user)
            clients[action] = self.client, self.token
        first_locked, second_attempted, first_committed = Event(), Event(), Event()
        second_action = 'comment' if first_action == 'approve' else 'approve'

        def run(action):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_backend_pid()')
                    pid = cursor.fetchone()[0]
                locks = []

                def synchronize(execute, sql, params, many, context):
                    if 'FOR UPDATE' not in sql:
                        return execute(sql, params, many, context)
                    locks.append(sql)
                    if len(locks) == 1 and action == second_action:
                        # The first request already holds the project lock.
                        second_attempted.set()
                    result = execute(sql, params, many, context)
                    if len(locks) == 1 and action == first_action:
                        transaction.on_commit(first_committed.set)
                        first_locked.set()
                        if not second_attempted.wait(timeout=15):
                            raise AssertionError('Second connection did not reach the lock')
                    return result

                client, token = clients[action]
                with connection.execute_wrapper(synchronize):
                    if action == 'approve':
                        response = client.post(self.decision_url(approval_version), {
                            'action': 'aprobar', 'request_id': str(uuid.uuid4()),
                        }, content_type='application/json', HTTP_X_CSRFTOKEN=token)
                    else:
                        response = client.post(self.comment_url(version), {'text': 'Comentario concurrente'},
                                               content_type='application/json', HTTP_X_CSRFTOKEN=token)
                return pid, response, locks
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(run, first_action)
            self.assertTrue(first_locked.wait(timeout=15), 'First connection did not acquire project lock')
            second = executor.submit(run, second_action)
            results = {first_action: first.result(timeout=30), second_action: second.result(timeout=30)}
        self.assertTrue(first_committed.is_set())
        self.assertEqual(len({row[0] for row in results.values()}), 2)
        for _, _, locks in results.values():
            self.assertEqual(len(locks), 4)
            for sql, table in zip(locks, ('projects_project', 'accounts_user',
                                         'deliveries_deliverable', 'deliveries_deliveryversion')):
                self.assertIn(f'FROM "{table}"', sql)
        decision = self.checked_json(results['approve'][1], 201)
        accepted = first_action == 'comment'
        comment = self.checked_json(results['comment'][1], 201 if accepted else 409)
        after = self.snapshot(version)
        self.assertEqual(after['version'], before['version'] if later_approval
                         else {**before['version'], 'status': 'aprobada'})
        if later_approval:
            self.assertEqual(after['decision'], before['decision'])
        self.assertEqual(after['files'], before['files'])
        self.assertEqual(after['sha256'], before['sha256'])
        self.assertEqual(Decision.objects.count(), decision_count + 1)
        self.assertEqual(Comment.objects.count(), len(before['comments']) + int(accepted))
        for previous in before['comments']:
            self.assertEqual(Comment.objects.filter(pk=previous['id']).values().get(), previous)
        if accepted:
            self.assertLessEqual(parse_datetime(comment['created_at']), parse_datetime(decision['created_at']))
            public.append(comment)
        for user in (self.admin, self.collaborator, self.client_user):
            self.comments_visible_to(version, user, public if user == self.client_user else [internal, *public])
            detail = self.checked_json(self.client.get(self.detail_url(version)))
            self.assertEqual(detail['status'], 'cambios_solicitados' if later_approval else 'aprobada')
            self.assertEqual(detail['decision']['action'], 'solicitar_cambios' if later_approval else 'aprobar')
            approved_detail = self.checked_json(self.client.get(self.detail_url(approval_version)))
            self.assertEqual(approved_detail['decision'], decision)
            self.checked_json(self.comment(version, 'Ya observada aprobada'), 409)
            self.assertEqual(self.snapshot(version), after)
            self.download(version, pdf_bytes(width=120))

    def test_approval_commits_first_waiting_comment_is_rejected(self):
        self.ordered_race('approve')

    def test_comment_commits_first_is_preserved_then_approval_succeeds(self):
        self.ordered_race('comment')

    def test_later_approval_commits_first_waiting_earlier_comment_is_rejected(self):
        self.ordered_race('approve', later_approval=True)

    def test_earlier_comment_commits_first_is_preserved_by_later_approval(self):
        self.ordered_race('comment', later_approval=True)
