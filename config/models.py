"""Internal aggregate reports. Never register writeable editors in admin."""
from django.db import models


class AnalystReport(models.Model):
    end = models.DateTimeField(unique=True)
    digest = models.CharField(max_length=64, unique=True)
    metrics = models.JSONField()
    report = models.JSONField()
    discussion = models.JSONField(default=list)
    recorded = models.DateTimeField(auto_now_add=True)


class AnalystStudy(models.Model):
    origin = models.ForeignKey(AnalystReport, on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, db_index=True)
    author = models.CharField(max_length=24)
    version = models.CharField(max_length=96)
    text = models.TextField()
    ref = models.CharField(max_length=180)
    direction = models.CharField(max_length=8)
    started = models.DateTimeField(db_index=True)
    baseline = models.ForeignKey(AnalystReport, related_name='+', on_delete=models.PROTECT)
    recorded = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['origin', 'author', 'ref'], condition=models.Q(kind='forecast'),
                                    name='one_direction_per_author'),
            models.UniqueConstraint(fields=['kind', 'version', 'ref'], condition=~models.Q(kind='forecast'),
                                    name='one_change_per_metric'),
        ]


class AnalystCheck(models.Model):
    study = models.ForeignKey(AnalystStudy, on_delete=models.PROTECT, related_name='checks')
    day = models.PositiveSmallIntegerField()
    due = models.DateTimeField(db_index=True)
    observed = models.ForeignKey(AnalystReport, on_delete=models.PROTECT, null=True)
    status = models.CharField(max_length=18, default='Pending')
    flat = models.BooleanField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['study', 'day'], name='one_check_per_horizon')]
