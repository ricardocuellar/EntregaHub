import uuid

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from deliveries.models import Comment, DeliveryVersion
from deliveries.test_versions import VersionFixtures


class CommentModelTests(VersionFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.create_fixtures()

    def setUp(self):
        super().setUp()
        self.version = self.fixture_version(DeliveryVersion.Status.DRAFT)

    def make_comment(self, **overrides):
        fields = {
            'version': self.version,
            # No versions, deliverables or memberships refer to this author.
            'author': self.outsider,
            'text': 'Comentario ficticio de prueba',
            'is_internal': True,
        }
        fields.update(overrides)
        return Comment.objects.create(**fields)

    def test_direct_uuid4_primary_key(self):
        pk = Comment._meta.pk
        self.assertIn('id', Comment.__dict__)
        self.assertEqual(pk.name, 'id')
        self.assertIsInstance(pk, models.UUIDField)
        self.assertIs(pk.default, uuid.uuid4)
        self.assertFalse(pk.editable)
        first, second = self.make_comment(), self.make_comment()
        for comment in (first, second):
            comment.refresh_from_db()
            self.assertIsInstance(comment.pk, uuid.UUID)
            self.assertEqual(comment.pk.version, 4)
        self.assertNotEqual(first.pk, second.pk)

    def test_required_relations_and_persisted_content(self):
        before = timezone.now()
        comment = self.make_comment()
        after = timezone.now()
        comment.refresh_from_db()
        self.assertEqual(comment.version, self.version)
        self.assertEqual(comment.author, self.outsider)
        self.assertEqual(comment.text, 'Comentario ficticio de prueba')
        self.assertLessEqual(before, comment.created_at)
        self.assertLessEqual(comment.created_at, after)
        for name, related in (('version', self.version), ('author', self.outsider)):
            with self.subTest(field=name):
                field = Comment._meta.get_field(name)
                self.assertIsInstance(field, models.ForeignKey)
                self.assertIs(field.remote_field.on_delete, models.PROTECT)
                self.assertIs(field.remote_field.model, type(related))
                self.assertIs(field.target_field, related._meta.pk)
                self.assertFalse(field.null)
        self.assertEqual(Comment._meta.get_field('author').swappable_setting, 'AUTH_USER_MODEL')
        self.assertEqual(self.outsider._meta.label, settings.AUTH_USER_MODEL)
        text = Comment._meta.get_field('text')
        self.assertIsInstance(text, models.TextField)
        self.assertEqual(text.max_length, 2000)
        self.assertFalse(text.blank)
        self.assertTrue(Comment._meta.get_field('created_at').auto_now_add)

    def test_visibility_is_required_without_default_and_not_editable(self):
        field = Comment._meta.get_field('is_internal')
        self.assertIsInstance(field, models.BooleanField)
        self.assertFalse(field.null)
        self.assertFalse(field.blank)
        self.assertFalse(field.editable)
        self.assertFalse(field.has_default())
        fields = {'version': self.version, 'author': self.outsider, 'text': 'Prueba'}
        for visibility in ({}, {'is_internal': None}):
            with self.subTest(visibility=visibility):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Comment.objects.create(**fields, **visibility)
        self.assertFalse(Comment.objects.exists())

    def test_explicit_visibility_snapshot_survives_version_state_changes(self):
        # Explicit test fixtures; the future write flow must derive visibility
        # from the authorized version's state when creating the comment.
        internal = self.make_comment()
        expected = Comment.objects.filter(pk=internal.pk).values().get()
        for status in (DeliveryVersion.Status.IN_REVIEW,
                       DeliveryVersion.Status.CHANGES_REQUESTED,
                       DeliveryVersion.Status.APPROVED):
            with self.subTest(status=status):
                self.version.status = status
                self.version.save(update_fields=['status'])
                internal.refresh_from_db()
                self.assertTrue(internal.is_internal)
                self.assertEqual(Comment.objects.filter(pk=internal.pk).values().get(), expected)
        for number, status in enumerate((DeliveryVersion.Status.IN_REVIEW,
                                         DeliveryVersion.Status.CHANGES_REQUESTED), 2):
            version = self.fixture_version(status, number=number)
            public = self.make_comment(version=version, is_internal=False)
            version.status = DeliveryVersion.Status.APPROVED
            version.save(update_fields=['status'])
            public.refresh_from_db()
            self.assertFalse(public.is_internal)
            self.assertEqual(public.version_id, version.pk)
        self.assertEqual(internal.version_id, self.version.pk)

    def test_ordering_by_created_at_then_uuid_breaks_timestamp_ties(self):
        higher = self.make_comment(id=uuid.UUID('00000000-0000-4000-8000-000000000002'))
        lower = self.make_comment(id=uuid.UUID('00000000-0000-4000-8000-000000000001'))
        earlier = self.make_comment(id=uuid.UUID('00000000-0000-4000-8000-000000000003'))
        timestamp = timezone.now()
        Comment.objects.filter(pk__in=[higher.pk, lower.pk]).update(created_at=timestamp)
        Comment.objects.filter(pk=earlier.pk).update(created_at=timestamp - timezone.timedelta(days=1))
        self.assertEqual(Comment._meta.ordering, ['created_at', 'id'])
        self.assertEqual(list(Comment.objects.values_list('pk', flat=True)),
                         [earlier.pk, lower.pk, higher.pk])

    def test_comment_protects_version_and_preserves_pdf(self):
        comment = self.make_comment()
        files = self.file_snapshot()
        with self.assertRaises(ProtectedError) as error:
            self.version.delete()
        self.assertEqual(set(error.exception.protected_objects), {comment})
        self.assertTrue(DeliveryVersion.objects.filter(pk=self.version.pk).exists())
        self.assertTrue(Comment.objects.filter(pk=comment.pk, version=self.version).exists())
        self.assertEqual(self.file_snapshot(), files)

    def test_comment_alone_protects_its_author(self):
        comment = self.make_comment()
        with self.assertRaises(ProtectedError) as error:
            self.outsider.delete()
        self.assertEqual(set(error.exception.protected_objects), {comment})
        self.assertTrue(type(self.outsider).objects.filter(pk=self.outsider.pk).exists())
        self.assertTrue(Comment.objects.filter(pk=comment.pk, author=self.outsider).exists())
