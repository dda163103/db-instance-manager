from django.contrib import admin

from .models import (
    Cluster,
    DatabaseInstance,
    Department,
    InstanceDailyStat,
    PasswordRotationLog,
)


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "code", "parent", "owner", "created_at")
    search_fields = ("name", "code", "owner")
    list_filter = ("parent",)


@admin.register(Cluster)
class ClusterAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "code", "department", "db_type", "environment", "created_at")
    search_fields = ("name", "code")
    list_filter = ("db_type", "environment", "department")


@admin.register(DatabaseInstance)
class DatabaseInstanceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "name",
        "host",
        "port",
        "cluster",
        "department",
        "role",
        "status",
        "last_probe_reachable",
        "password_rotated_at",
    )
    search_fields = ("name", "host", "username")
    list_filter = ("status", "role", "department", "cluster")
    readonly_fields = ("encrypted_password", "password_rotated_at", "last_probe_at", "last_probe_reachable")


@admin.register(PasswordRotationLog)
class PasswordRotationLogAdmin(admin.ModelAdmin):
    list_display = ("id", "instance", "trigger_source", "status", "rotated_at")
    list_filter = ("trigger_source", "status")
    readonly_fields = ("instance", "trigger_source", "status", "encrypted_password_snapshot", "error_message", "rotated_at")


@admin.register(InstanceDailyStat)
class InstanceDailyStatAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "stat_date",
        "dimension",
        "department",
        "cluster",
        "instance_count",
        "running_count",
        "updated_at",
    )
    list_filter = ("stat_date", "dimension", "department", "cluster")
