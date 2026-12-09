from rest_framework import serializers

from deliveries.models import Deliverable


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
