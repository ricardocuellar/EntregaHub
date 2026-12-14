from django.urls import reverse
from rest_framework import serializers

from deliveries.models import Comment, Deliverable, DeliveryVersion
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


class DeliveryVersionSerializer(serializers.ModelSerializer):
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
                  'download_url', 'pdf', 'submitted_by', 'submitted_at']
        read_only_fields = ['id', 'deliverable', 'number', 'author', 'author_name', 'created_at', 'status',
                            'download_url', 'submitted_by', 'submitted_at']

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
