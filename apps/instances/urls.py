from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.common.views import RequestTimingLogViewSet

from .views import (
    ClusterViewSet,
    DatabaseInstanceViewSet,
    DepartmentViewSet,
    InstanceDailyStatViewSet,
    PasswordRotationLogViewSet,
    TCPProbeAPIView,
)

router = DefaultRouter()
router.register("departments", DepartmentViewSet, basename="department")
router.register("clusters", ClusterViewSet, basename="cluster")
router.register("instances", DatabaseInstanceViewSet, basename="instance")
router.register("rotation-logs", PasswordRotationLogViewSet, basename="rotation-log")
router.register("daily-stats", InstanceDailyStatViewSet, basename="daily-stat")
router.register("request-logs", RequestTimingLogViewSet, basename="request-log")

urlpatterns = [
    path("", include(router.urls)),
    path("probe-tcp/", TCPProbeAPIView.as_view(), name="probe-tcp"),
]
