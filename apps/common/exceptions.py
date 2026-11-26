from django.db import IntegrityError
from django.db.models.deletion import ProtectedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def custom_exception_handler(exc, context):
    """统一异常处理：将外键删除保护与唯一索引并发冲突转换为明确的 400 响应。"""
    response = exception_handler(exc, context)
    if response is not None:
        return response

    if isinstance(exc, ProtectedError):
        model_labels = sorted(
            {obj._meta.verbose_name for obj in exc.protected_objects}
        )
        related_desc = "、".join(str(label) for label in model_labels) or "下级资源"
        return Response(
            {
                "detail": f"当前对象仍关联下属资源（{related_desc}），请先清理或迁移关联资源后再删除。",
                "protected_count": len(exc.protected_objects),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, IntegrityError):
        return Response(
            {
                "detail": "数据唯一性或完整性约束冲突，请检查名称、编码或主机端口是否重复。",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    return None
