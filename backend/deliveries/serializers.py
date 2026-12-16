from django.urls import reverse
from rest_framework import serializers

from deliveries.models import Comment, Decision, Deliverable, DeliveryVersion
from deliveries.queries import comments_locked
from deliveries.validators import validate_pdf


class DeliverableSerializer(serializers.ModelSerializer):
    project = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    created_by = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    title = serializers.CharField(min_length=1, max_length=150, trim_whitespace=True)
    description = serializers.CharField(
        required=False, allow_blank=True, max_length=2000, trim_whitespace=True,
    )

    class Meta:
        model = Deliverable
        fields = ['id', 'project', 'title', 'description', 'target_date', 'created_by', 'created_at']
        read_only_fields = ['id', 'project', 'created_by', 'created_at']

    def validate(self, attrs):
        errors = {
            field: 'Este campo lo fija el servidor.'
            for field in self.Meta.read_only_fields if field in self.initial_data
        }
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class CommentSerializer(serializers.ModelSerializer):
    version = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    author = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    author_name = serializers.SerializerMethodField()
    text = serializers.CharField(min_length=1, max_length=2000, trim_whitespace=True)

    class Meta:
        model = Comment
        fields = ['id', 'version', 'author', 'author_name', 'text', 'created_at', 'is_internal']
        read_only_fields = ['id', 'version', 'author', 'author_name', 'created_at', 'is_internal']

    def get_author_name(self, comment):
        return comment.author.first_name or comment.author.username

    def to_internal_value(self, data):
        if isinstance(data, dict):
            errors = {
                field: ['Este campo lo fija el servidor.' if field in self.Meta.read_only_fields
                        else 'Campo no permitido.']
                for field in data if field != 'text'
            }
            if errors:
                raise serializers.ValidationError(errors)
            if 'text' in data and not isinstance(data['text'], str):
                raise serializers.ValidationError({'text': ['Introduce un texto válido.']})
        return super().to_internal_value(data)


class DecisionSerializer(serializers.ModelSerializer):
    version = serializers.PrimaryKeyRelatedField(read_only=True, pk_field=serializers.UUIDField())
    actor = serializers.PrimaryKeyRelatedField(read_only=True, pk_field=serializers.UUIDField())
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = Decision
        fields = ['id', 'version', 'actor', 'actor_name', 'action', 'request_id', 'created_at']
        read_only_fields = fields

    def get_actor_name(self, decision):
        return decision.actor.first_name or decision.actor.username


class DecisionInputSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=Decision.Action.choices)
    request_id = serializers.UUIDField(required=True)

    def to_internal_value(self, data):
        if isinstance(data, dict):
            errors = {field: ['Campo no permitido; la autoría y el estado los fija el servidor.']
                      for field in data if field not in self.fields}
            if errors:
                raise serializers.ValidationError(errors)
        return super().to_internal_value(data)

    def validate_request_id(self, value):
        if value.version != 4:
            raise serializers.ValidationError('Se requiere un UUIDv4.')
        return value


class DeliveryVersionSerializer(serializers.ModelSerializer):
    comments_locked = serializers.SerializerMethodField()
    decision = DecisionSerializer(read_only=True, allow_null=True)
    submitted_by = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format="hex_verbose"),
    )
    deliverable = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    author = serializers.PrimaryKeyRelatedField(
        read_only=True, pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    author_name = serializers.SerializerMethodField()
    download_url = serializers.SerializerMethodField()
    pdf = serializers.FileField(write_only=True, allow_empty_file=False, validators=[validate_pdf])

    class Meta:
        model = DeliveryVersion
        fields = ['id', 'deliverable', 'number', 'author', 'author_name', 'created_at', 'status',
                  'download_url', 'pdf', 'submitted_by', 'submitted_at', 'decision', 'comments_locked']
        read_only_fields = ['id', 'deliverable', 'number', 'author', 'author_name', 'created_at', 'status',
                            'download_url', 'submitted_by', 'submitted_at', 'decision', 'comments_locked']

    def get_comments_locked(self, version):
        if hasattr(version, 'comments_locked'):
            return version.comments_locked
        return comments_locked(version)

    def get_author_name(self, version):
        return version.author.first_name or version.author.username

    def get_download_url(self, version):
        return reverse('version-download', kwargs={'pk': version.pk})

    def validate(self, attrs):
        errors = {
            field: 'Este campo lo fija el servidor.'
            for field in self.Meta.read_only_fields if field in self.initial_data
        }
        if errors:
            raise serializers.ValidationError(errors)
        return attrs
