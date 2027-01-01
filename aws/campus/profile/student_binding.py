"""Deployment binding for the student-only worker. No staging or pilot transport."""
import os
import re

# No legacy environment exists in this image.
PILOT = PROJECT = None


def validate(ref, pipeline, flag):
    if (pipeline != "campus-us-sol-breadth" or flag is not None
            or not re.fullmatch("[a-z0-9]{20}", ref)
            or ref != os.environ.get("WRITTEN_PROFILE_STUDENT_PROJECT")
            or os.environ.get("WRITTEN_STUDENT_SOL") != "breadth-v1"):
        raise ValueError("student-project-binding")
    return False


def send(_):
    raise ValueError("replay-disabled")
