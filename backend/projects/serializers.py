from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers

from accounts.models import User
from projects.models import Membership, Organization, Project


class OrganizationSerializer(serializers.ModelSerializer):
    name = serializers.CharField(min_length=1, max_length=150, trim_whitespace=True)

    class Meta:
        model = Organization
        fields = ['id', 'name']
        read_only_fields = ['id']


class AccountSerializer(serializers.ModelSerializer):
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(), pk_field=serializers.UUIDField(format='hex_verbose'),
        required=False, allow_null=True,
    )
    name = serializers.SerializerMethodField()
    organization_name = serializers.CharField(source='organization.name', read_only=True, default=None)
    password = serializers.CharField(write_only=True, trim_whitespace=False)

    class Meta:
        model = User
        fields = [
            'id', 'username', 'first_name', 'name', 'role', 'organization',
            'organization_name', 'is_active', 'password',
        ]
        read_only_fields = ['id']

    def get_fields(self):
        fields = super().get_fields()
        fields['password'].required = self.instance is None
        return fields

    def get_name(self, user):
        return user.first_name or user.username

    def validate(self, attrs):
        errors = {
            field: 'Este campo no se puede modificar.'
            for field in ('is_staff', 'is_superuser') if field in self.initial_data
        }
        if self.instance is not None:
            if 'password' in attrs:
                errors['password'] = 'La contraseña solo se acepta al crear la cuenta.'
            if 'role' in attrs and attrs['role'] != self.instance.role:
                errors['role'] = 'El rol se conserva después de crear la cuenta.'
            if ('organization' in attrs
                    and getattr(attrs['organization'], 'pk', None) != self.instance.organization_id
                    and Membership.objects.filter(user=self.instance).exists()):
                errors['organization'] = 'Revoca las asignaciones antes de cambiar la organización.'

        role = attrs.get('role', self.instance.role if self.instance else User.Role.CLIENT)
        organization = attrs.get('organization', self.instance.organization if self.instance else None)
        if role == User.Role.CLIENT and organization is None:
            errors['organization'] = 'Una cuenta cliente requiere una organización existente.'
        elif role != User.Role.CLIENT and organization is not None:
            errors['organization'] = 'Solo las cuentas cliente llevan organización.'

        if self.instance is None:
            if 'password' not in attrs:
                errors['password'] = 'La contraseña es obligatoria.'
            else:
                candidate = User(**{key: value for key, value in attrs.items() if key != 'password'})
                try:
                    validate_password(attrs['password'], user=candidate)
                except DjangoValidationError as error:
                    errors['password'] = error.messages
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)

    def update(self, instance, validated_data):
        # Revalidar con la cuenta bloqueada: pueden aparecer asignaciones después de is_valid().
        with transaction.atomic():
            self.instance = User.objects.select_for_update().get(pk=instance.pk)
            return super().update(self.instance, self.validate(validated_data))


class ProjectSerializer(serializers.ModelSerializer):
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(), pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    title = serializers.CharField(min_length=1, max_length=150, trim_whitespace=True)
    description = serializers.CharField(
        required=False, allow_blank=True, max_length=2000, trim_whitespace=True,
    )

    class Meta:
        model = Project
        fields = ['id', 'organization', 'organization_name', 'title', 'description', 'created_at']
        read_only_fields = ['id', 'created_at']

    def get_fields(self):
        fields = super().get_fields()
        fields['organization'].required = self.instance is None
        return fields

    def validate_organization(self, organization):
        if self.instance is not None and organization.pk != self.instance.organization_id:
            raise serializers.ValidationError('La organización del proyecto no se puede cambiar.')
        return organization


class ParticipantAssignmentSerializer(serializers.Serializer):
    user = serializers.UUIDField(format='hex_verbose')


class MembershipSerializer(serializers.ModelSerializer):
    user = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(), pk_field=serializers.UUIDField(format='hex_verbose'),
    )
    username = serializers.CharField(source='user.username', read_only=True)
    name = serializers.SerializerMethodField()
    role = serializers.CharField(source='user.role', read_only=True)
    is_active = serializers.BooleanField(source='user.is_active', read_only=True)

    class Meta:
        model = Membership
        fields = ['id', 'user', 'username', 'name', 'role', 'is_active']
        read_only_fields = ['id']

    def get_name(self, membership):
        return membership.user.first_name or membership.user.username
