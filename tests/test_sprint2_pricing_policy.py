from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from itertools import product
from types import SimpleNamespace

import pytest
from pydantic import ValidationError


def _create_payload():
    return {
        "origin_region": "Dubai",
        "destination_region": "Abu Dhabi",
        "weight_kg": "2.500",
        "sender_name": "Sender Customer",
        "sender_phone": "+971 501234567",
        "pickup_address": "10 Marina Street",
        "receiver_name": "Receiver Customer",
        "receiver_phone": "+971 509876543",
        "delivery_address": "20 Corniche Road",
    }


@pytest.mark.parametrize(
    ("destination", "shipment_type", "expected"),
    [
        ("Dubai", "STANDARD", "32.50"),
        ("  DUBAI  ", "STANDARD", "32.50"),
        ("Abu Dhabi", "STANDARD", "47.50"),
        ("Dubai", "EXPRESS", "48.75"),
        ("Abu Dhabi", "EXPRESS", "71.25"),
    ],
)
def test_default_pricing_uses_regions_weight_and_type(
    db, destination, shipment_type, expected
):
    from app.modules.shipments.pricing import PricingService
    from app.modules.shipments.schemas import EstimateDTO

    request = EstimateDTO(
        origin_region="  Dubai ",
        destination_region=destination,
        weight_kg="2.500",
        shipment_type=shipment_type,
    )
    cost = PricingService().calculate(request)
    assert cost.amount == Decimal(expected)
    assert cost.amount.as_tuple().exponent == -2
    assert cost.currency == "AED"


def test_custom_tariff_is_injected_and_uses_half_up_rounding(db):
    from app.modules.shipments.pricing import PricingService, Tariff
    from app.modules.shipments.schemas import EstimateDTO

    tariff = Tariff(
        same_region_base=Decimal(10),
        cross_region_base=Decimal(15),
        per_kg=Decimal("0.005"),
        standard_multiplier=Decimal(1),
        express_multiplier=Decimal(2),
        currency="USD",
    )
    service = PricingService(tariff)
    request = EstimateDTO(origin_region="a", destination_region="a", weight_kg="1")
    assert service.calculate(request).amount == Decimal("10.01")
    assert service.calculate(request).currency == "USD"
    assert service.calculate(
        request.model_copy(
            update={"destination_region": "b", "shipment_type": "EXPRESS"}
        )
    ).amount == Decimal("30.01")
    assert PricingService().calculate(request).currency == "AED"
    with pytest.raises(FrozenInstanceError):
        tariff.currency = "AED"


def test_decimal_context_does_not_change_quote_precision(db):
    from app.modules.shipments.pricing import PricingService
    from app.modules.shipments.schemas import EstimateDTO

    request = EstimateDTO(
        origin_region="Dubai", destination_region="Dubai", weight_kg="0.001"
    )
    with localcontext() as context:
        context.prec = 3
        cost = PricingService().calculate(request)
    assert cost.amount == Decimal("20.01")


@pytest.mark.parametrize(
    ("base", "per_kg", "multiplier", "weight"),
    [
        ("20.00499999999999999999999999999", "0", "1", "1"),
        ("20", "0.00499999999999999999999999999", "1", "1"),
        ("20", "0", "1.0002499999999999999999999999995", "1"),
        ("20", "4.99999999999999999999999999999", "1", "0.001"),
    ],
)
def test_configured_precision_preserves_values_just_below_half_cent(
    db, base, per_kg, multiplier, weight
):
    from app.modules.shipments.pricing import PricingService, Tariff
    from app.modules.shipments.schemas import EstimateDTO

    tariff = Tariff(
        same_region_base=Decimal(base),
        per_kg=Decimal(per_kg),
        standard_multiplier=Decimal(multiplier),
    )
    request = EstimateDTO(origin_region="a", destination_region="a", weight_kg=weight)
    with localcontext() as context:
        context.prec = 3
        assert PricingService(tariff).calculate(request).amount == Decimal("20.00")


def test_precise_tariff_validation_uses_exact_monetary_boundaries(db):
    from app.modules.shipments.pricing import PricingService, Tariff
    from app.modules.shipments.schemas import EstimateDTO

    tariff = Tariff(
        same_region_base=Decimal("9999999999.9949999999999999999999"),
        per_kg=Decimal(0),
        express_multiplier=Decimal(1),
    )
    request = EstimateDTO(origin_region="a", destination_region="a", weight_kg="1")
    assert PricingService(tariff).calculate(request).amount == Decimal("9999999999.99")
    with pytest.raises(ValueError, match="positive shipping cost"):
        Tariff(
            same_region_base=Decimal("0.00499999999999999999999999999999"),
            per_kg=Decimal(0),
        )


def test_redundant_weight_zeroes_do_not_affect_exact_pricing(db):
    from app.modules.shipments.pricing import PricingService
    from app.modules.shipments.schemas import EstimateDTO

    request = EstimateDTO(
        origin_region="a", destination_region="a", weight_kg="1." + "0" * 1000
    )
    assert PricingService().calculate(request).amount == Decimal("25.00")


@pytest.mark.parametrize(
    "overrides",
    [
        {"same_region_base": Decimal(-1)},
        {"cross_region_base": Decimal(-1)},
        {"per_kg": Decimal(-1)},
        {"per_kg": Decimal("NaN")},
        {"same_region_base": Decimal("Infinity")},
        {"cross_region_base": Decimal("-Infinity")},
        {"standard_multiplier": Decimal(0)},
        {"express_multiplier": Decimal(-1)},
        {"express_multiplier": Decimal("NaN")},
        {"currency": "aed"},
        {"currency": "AED "},
        {"currency": ""},
        {"currency": "TOOLONG"},
        {"same_region_base": Decimal(0), "per_kg": Decimal(0)},
        {"standard_multiplier": Decimal("0.00000001")},
        {"per_kg": Decimal("9999999999.99")},
        {"per_kg": Decimal("1E100")},
        {"same_region_base": Decimal("1E101")},
        {"per_kg": Decimal("1E-101")},
        {"express_multiplier": Decimal("1." + "0" * 100 + "1")},
    ],
)
def test_tariff_rejects_invalid_configuration(db, overrides):
    from app.modules.shipments.pricing import Tariff

    with pytest.raises(ValueError):
        Tariff(**overrides)


@pytest.mark.parametrize("rate", [5, 5.1, "5", True])
def test_tariff_requires_explicit_decimal_configuration(db, rate):
    from app.modules.shipments.pricing import Tariff

    with pytest.raises(TypeError, match="Decimal"):
        Tariff(per_kg=rate)


@pytest.mark.parametrize("weight", ["0.001", "1.234", "1000", "1000.000"])
def test_estimate_accepts_supported_exact_decimal_weights(db, weight):
    from app.modules.shipments.models import ShipmentType
    from app.modules.shipments.schemas import EstimateDTO

    request = EstimateDTO(
        origin_region="  Dubai ", destination_region=" Abu Dhabi ", weight_kg=weight
    )
    assert request.weight_kg == Decimal(weight)
    assert request.origin_region == "Dubai"
    assert request.destination_region == "Abu Dhabi"
    assert request.shipment_type == ShipmentType.STANDARD


@pytest.mark.parametrize(
    "weight",
    [
        "0",
        "-0.001",
        "1000.001",
        "0.0001",
        "1.2345",
        "NaN",
        "Infinity",
        "-Infinity",
        True,
    ],
)
def test_estimate_rejects_invalid_weights(db, weight):
    from app.modules.shipments.schemas import EstimateDTO

    with pytest.raises(ValidationError):
        EstimateDTO(origin_region="Dubai", destination_region="Dubai", weight_kg=weight)


@pytest.mark.parametrize(
    "changes",
    [
        {"origin_region": " "},
        {"destination_region": "x" * 101},
        {"shipment_type": "SAME_DAY"},
        {"sender_name": "x"},
        {"receiver_phone": "letters"},
        {"pickup_address": " "},
        {"delivery_address": "x" * 256},
    ],
)
def test_create_reuses_contact_address_and_region_validation(db, changes):
    from app.modules.shipments.schemas import CreateDTO

    with pytest.raises(ValidationError):
        CreateDTO(**(_create_payload() | changes))


@pytest.mark.parametrize(
    "field",
    [
        "cost",
        "currency",
        "customer_id",
        "tracking_id",
        "current_status",
        "payment_state",
        "status_logs",
        "unexpected",
    ],
)
def test_requests_reject_server_owned_and_unknown_fields(db, field):
    from app.modules.shipments.schemas import CreateDTO, EstimateDTO, UpdateDTO

    for model, payload in (
        (
            EstimateDTO,
            {"origin_region": "a", "destination_region": "b", "weight_kg": "1"},
        ),
        (CreateDTO, _create_payload()),
        (UpdateDTO, {"weight_kg": "1"}),
    ):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            model.model_validate(payload | {field: "untrusted"})


@pytest.mark.parametrize("field", list(_create_payload()) + ["shipment_type"])
def test_update_allows_partial_changes_but_rejects_explicit_null(db, field):
    from app.modules.shipments.schemas import UpdateDTO

    value = (_create_payload() | {"shipment_type": "EXPRESS"})[field]
    update = UpdateDTO.model_validate({field: value})
    assert set(update.model_dump(exclude_unset=True)) == {field}
    with pytest.raises(ValidationError, match="cannot be null"):
        UpdateDTO.model_validate({field: None})


def test_empty_update_is_rejected(db):
    from app.modules.shipments.schemas import UpdateDTO

    with pytest.raises(ValidationError, match="At least one"):
        UpdateDTO()


@pytest.mark.parametrize(
    ("status", "payment_state"),
    list(
        product(
            ["CREATED", "PICKED_UP", "IN_TRANSIT", "DELIVERED", "CANCELLED"],
            ["UNPAID", "PAID"],
        )
    ),
)
def test_policy_covers_every_status_and_payment_state(db, status, payment_state):
    from app.modules.shipments.models import PaymentState, ShipmentStatus
    from app.modules.shipments.policy import ShipmentPolicy

    shipment = SimpleNamespace(
        current_status=ShipmentStatus(status), payment_state=PaymentState(payment_state)
    )
    created = status == "CREATED"
    unpaid = payment_state == "UNPAID"
    assert ShipmentPolicy.can_edit(shipment) is (created and unpaid)
    assert ShipmentPolicy.can_cancel(shipment) is created
    assert ShipmentPolicy.can_pay(shipment) is (created and unpaid)


def test_shipment_response_maps_attributes_and_initial_status_log(db):
    from app.modules.shipments.schemas import ShipmentDTO

    now = datetime.now(UTC)
    record = SimpleNamespace(
        **_create_payload(),
        shipment_id=1,
        tracking_id="MVX-EXAMPLE",
        customer_id=2,
        shipment_type="STANDARD",
        cost=Decimal("47.50"),
        currency="AED",
        current_status="CREATED",
        payment_state="UNPAID",
        created_at=now,
        updated_at=now,
        status_logs=[
            SimpleNamespace(
                log_id=3,
                shipment_id=1,
                old_status=None,
                new_status="CREATED",
                changed_by=2,
                changed_at=now,
                event="CREATED",
            )
        ],
    )
    response = ShipmentDTO.model_validate(record)
    assert response.cost == Decimal("47.50")
    assert response.status_logs[0].old_status is None
    assert response.status_logs[0].event == "CREATED"
    assert response.model_dump(mode="json")["weight_kg"] == "2.500"


def test_tracking_ids_have_bounded_format_and_independent_random_values(db):
    import re

    from app.modules.shipments.tracking import TrackingIdGenerator

    identifiers = {TrackingIdGenerator.generate() for _ in range(200)}
    assert len(identifiers) == 200
    assert all(len(value) <= 40 for value in identifiers)
    assert all(re.fullmatch(r"MVX-[0-9A-F]{32}", value) for value in identifiers)
