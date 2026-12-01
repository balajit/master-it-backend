from __future__ import annotations

import pytest
from fastapi import HTTPException

from authorization import require_instructor_or_admin


def test_students_cannot_use_instructor_policy() -> None:
    with pytest.raises(HTTPException) as error:
        require_instructor_or_admin({"id": 1, "roles": ["student"], "permissions": []})
    assert error.value.status_code == 403


def test_instructors_can_use_instructor_policy() -> None:
    require_instructor_or_admin({"id": 1, "roles": ["instructor"], "permissions": []})


def test_explicit_permission_can_use_instructor_policy() -> None:
    require_instructor_or_admin({"id": 1, "roles": [], "permissions": ["section:unlock"]})
