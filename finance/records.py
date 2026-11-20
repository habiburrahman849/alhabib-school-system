from django.db import models
from django.db.models.deletion import ProtectedError


class RetainedQuerySet(models.QuerySet):
    def delete(self):
        raise ProtectedError('Financial records must be retained.', self)


class RetainedRecord(models.Model):
    objects = RetainedQuerySet.as_manager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        raise ProtectedError('Financial records must be retained.', [self])


class CancellableRecord(RetainedRecord):
    is_cancelled = models.BooleanField(default=False)
    cancel_reason = models.TextField(blank=True)

    class Meta:
        abstract = True
