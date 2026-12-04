from django.core.exceptions import ValidationError
from django.db.models.signals import m2m_changed
from django.dispatch import receiver

from .models import TransformationProposal


@receiver(m2m_changed, sender=TransformationProposal.findings.through)
@receiver(m2m_changed, sender=TransformationProposal.evidence.through)
def protect_sealed_proposal_links(sender, instance, action, **kwargs):
    if action.startswith("pre_") and instance.links_sealed:
        raise ValidationError("Transformation proposal evidence links are immutable.")
