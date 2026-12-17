from itertools import pairwise

import pytest


@pytest.mark.parametrize("role", ["ADMIN", "SUPER_ADMIN", "BRANCH_MANAGER"])
def test_operator_lifecycle_is_complete_and_terminal_states_are_closed(db, role):
    from app.modules.shipments.models import ShipmentStatus as S
    from app.modules.shipments.validator import TransitionValidator as V
    from app.modules.users.models import Role

    assert len(S) == 8
    path = [
        S.CREATED,
        S.PICKED_UP,
        S.RECEIVED_AT_BRANCH,
        S.IN_TRANSIT,
        S.RECEIVED_AT_BRANCH,
        S.OUT_FOR_DELIVERY,
        S.DELIVERED,
    ]
    for old, new in pairwise(path):
        V.validate(old, new, Role(role))
        assert new in V.allowed_transitions(old, Role(role))
    for state in (S.DELIVERED, S.CANCELLED, S.RETURNED):
        assert V.allowed_transitions(state, Role(role)) == []


@pytest.mark.parametrize(
    "old,new",
    [
        ("CREATED", "DELIVERED"),
        ("CREATED", "CREATED"),
        ("DELIVERED", "PICKED_UP"),
        ("RETURNED", "IN_TRANSIT"),
        ("OUT_FOR_DELIVERY", "IN_TRANSIT"),
    ],
)
def test_invalid_transitions_are_conflicts(db, old, new):
    from app.core.errors import ConflictError
    from app.modules.shipments.models import ShipmentStatus
    from app.modules.shipments.validator import TransitionValidator
    from app.modules.users.models import Role

    with pytest.raises(ConflictError):
        TransitionValidator.validate(
            ShipmentStatus(old), ShipmentStatus(new), Role.BRANCH_MANAGER
        )


def test_customer_and_driver_roles_cannot_perform_branch_transitions(db):
    from app.core.errors import ForbiddenError
    from app.modules.shipments.models import ShipmentStatus as S
    from app.modules.shipments.validator import TransitionValidator as V
    from app.modules.users.models import Role

    V.validate(S.CREATED, S.CANCELLED, Role.CUSTOMER)
    V.validate(S.OUT_FOR_DELIVERY, S.DELIVERED, Role.DRIVER)
    V.validate(S.OUT_FOR_DELIVERY, S.RETURNED, Role.DRIVER)
    for role in (Role.CUSTOMER, Role.DRIVER):
        with pytest.raises(ForbiddenError):
            V.validate(S.CREATED, S.PICKED_UP, role)
