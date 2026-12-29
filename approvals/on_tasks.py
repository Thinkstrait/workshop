"""What tasks.services has to know about approvals"""

from .models import Approval, Result


def missing_approvals(task):
    """The questions that have to be agreed before the task can be finished, and aren't yet"""
    found = Approval.objects.filter(task=task, is_condition=True).exclude(result=Result.AGREED)
    return list(found)
