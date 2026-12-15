import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

from app.modules.shipments.models import ShipmentType
from app.modules.shipments.schemas import CostDTO, EstimateDTO

_CENT = Decimal("0.01")
_MAX_AMOUNT = Decimal("9999999999.99")
_MAX_CONFIG_DIGITS = 100
_MAX_CONFIG_EXPONENT = 100


def _working_precision(*values: Decimal) -> int:
    # Cover coefficient multiplication and exponent alignment in addition, with
    # room for a carry and final cent rounding. Ignore insignificant zeroes so
    # validated weights such as 1.000... do not inflate the arithmetic context.
    precision = 2
    for value in values:
        parts = value.as_tuple()
        exponent = parts.exponent
        if not isinstance(exponent, int):
            raise TypeError("Pricing operands must have finite Decimal exponents")
        digits = len(parts.digits)
        while digits > 1 and parts.digits[digits - 1] == 0:
            digits -= 1
            exponent += 1
        precision += digits + abs(exponent)
    return max(28, precision)


@dataclass(frozen=True, slots=True)
class Tariff:
    """Demo tariff defaults; replace explicitly when business rates are agreed.

    Monetary rates and multipliers use Decimal to avoid binary float rounding.
    Configurations must produce positive amounts within Numeric(12, 2) for
    every supported weight (0.001 through 1000 kg). Each configured Decimal is
    limited to 100 coefficient digits and exponent magnitude 100.
    """

    same_region_base: Decimal = Decimal(20)
    cross_region_base: Decimal = Decimal(35)
    per_kg: Decimal = Decimal(5)
    standard_multiplier: Decimal = Decimal(1)
    express_multiplier: Decimal = Decimal("1.5")
    currency: str = "AED"

    def __post_init__(self) -> None:
        rates = (self.same_region_base, self.cross_region_base, self.per_kg)
        multipliers = (self.standard_multiplier, self.express_multiplier)
        for value in (*rates, *multipliers):
            if not isinstance(value, Decimal):
                raise TypeError("Tariff rates and multipliers must be Decimal values")
            if not value.is_finite():
                raise ValueError("Tariff rates and multipliers must be finite")
            parts = value.as_tuple()
            if (
                len(parts.digits) > _MAX_CONFIG_DIGITS
                or not isinstance(parts.exponent, int)
                or abs(parts.exponent) > _MAX_CONFIG_EXPONENT
            ):
                raise ValueError("Tariff Decimal precision or exponent is too large")
        if any(rate < 0 for rate in rates):
            raise ValueError("Tariff rates cannot be negative")
        if any(multiplier <= 0 for multiplier in multipliers):
            raise ValueError("Tariff multipliers must be positive")
        if not isinstance(self.currency, str) or not re.fullmatch(
            r"[A-Z]{3}", self.currency
        ):
            raise ValueError("Tariff currency must be a three-letter uppercase code")
        try:
            with localcontext() as context:
                context.prec = _working_precision(
                    *rates, *multipliers, Decimal("0.001"), Decimal(1000)
                )
                for base in (self.same_region_base, self.cross_region_base):
                    for multiplier in multipliers:
                        minimum = (base + self.per_kg * Decimal("0.001")) * multiplier
                        maximum = (base + self.per_kg * Decimal(1000)) * multiplier
                        if minimum.quantize(_CENT, rounding=ROUND_HALF_UP) <= 0:
                            raise ValueError(
                                "Tariff must produce a positive shipping cost"
                            )
                        if (
                            maximum.quantize(_CENT, rounding=ROUND_HALF_UP)
                            > _MAX_AMOUNT
                        ):
                            raise ValueError(
                                "Tariff exceeds the supported monetary range"
                            )
        except ArithmeticError as exc:
            raise ValueError("Tariff exceeds the supported monetary range") from exc


class PricingService:
    def __init__(self, tariff: Tariff | None = None):
        self.tariff = tariff if tariff is not None else Tariff()

    def calculate(self, data: EstimateDTO) -> CostDTO:
        same_region = (
            data.origin_region.strip().casefold()
            == data.destination_region.strip().casefold()
        )
        base = (
            self.tariff.same_region_base
            if same_region
            else self.tariff.cross_region_base
        )
        multiplier = (
            self.tariff.express_multiplier
            if data.shipment_type == ShipmentType.EXPRESS
            else self.tariff.standard_multiplier
        )
        with localcontext() as context:
            context.prec = _working_precision(
                base, self.tariff.per_kg, data.weight_kg, multiplier
            )
            amount = (
                (base + self.tariff.per_kg * data.weight_kg) * multiplier
            ).quantize(_CENT, rounding=ROUND_HALF_UP)
        return CostDTO(amount=amount, currency=self.tariff.currency)
