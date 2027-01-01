"""Tariff tables: dated, sourced price lists used when real billing is not available.

Every table must name its provider, currency, source URL and retrieval date. Prices are kept
as :class:`decimal.Decimal` so cost arithmetic is exact. Tables are bundled as TOML files in
``renderbench/data/pricing`` and are never edited after publication; a price change is a new
file with a new id.
"""

from __future__ import annotations

import datetime as dt
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from importlib import resources

STALE_AFTER_DAYS = 60


class PricingError(ValueError):
    pass


@dataclass(frozen=True)
class TariffTable:
    id: str
    provider: str
    currency: str
    retrieved: dt.date
    source: str
    gpu_per_second: dict[str, Decimal]
    cpu_per_core_second: Decimal
    cpu_min_cores: Decimal
    memory_per_gib_second: Decimal
    memory_min_mib: int
    notes: tuple[str, ...] = field(default_factory=tuple)

    def age_days(self, today: dt.date | None = None) -> int:
        return ((today or dt.date.today()) - self.retrieved).days

    def is_stale(self, today: dt.date | None = None) -> bool:
        return self.age_days(today) > STALE_AFTER_DAYS

    def gpu_rate(self, gpu: str) -> Decimal:
        try:
            return self.gpu_per_second[gpu]
        except KeyError as exc:
            known = ", ".join(sorted(self.gpu_per_second))
            raise PricingError(f"no price for GPU {gpu!r} in {self.id}; known: {known}") from exc

    def per_second(self, gpu: str | None, cpu_cores: Decimal, memory_gib: Decimal) -> Decimal:
        """Price of one second of one container with the given resources."""
        cores = max(cpu_cores, self.cpu_min_cores)
        mem = max(memory_gib, Decimal(self.memory_min_mib) / Decimal(1024))
        rate = cores * self.cpu_per_core_second + mem * self.memory_per_gib_second
        if gpu is not None:
            rate += self.gpu_rate(gpu)
        return rate


def _dec(value: object, where: str) -> Decimal:
    if not isinstance(value, str):
        raise PricingError(f"{where}: price must be a decimal string, got {type(value).__name__}")
    try:
        d = Decimal(value)
    except InvalidOperation as exc:
        raise PricingError(f"{where}: not a decimal: {value!r}") from exc
    if not d.is_finite() or d < 0:
        raise PricingError(f"{where}: invalid price {value!r}")
    return d


def parse_table(data: dict) -> TariffTable:
    for key in ("id", "provider", "currency", "retrieved", "source", "gpu", "cpu", "memory"):
        if key not in data:
            raise PricingError(f"tariff table is missing {key!r}")
    retrieved = data["retrieved"]
    if not isinstance(retrieved, dt.date) or isinstance(retrieved, dt.datetime):
        raise PricingError("'retrieved' must be a TOML date")
    source = data["source"]
    if not isinstance(source, str) or not source.startswith("https://"):
        raise PricingError("'source' must be an https URL")
    gpus = {name: _dec(v, f"gpu.{name}") for name, v in data["gpu"].items()}
    if not gpus:
        raise PricingError("tariff table has no GPU prices")
    return TariffTable(
        id=str(data["id"]),
        provider=str(data["provider"]),
        currency=str(data["currency"]),
        retrieved=retrieved,
        source=source,
        gpu_per_second=gpus,
        cpu_per_core_second=_dec(data["cpu"].get("per_core_second"), "cpu.per_core_second"),
        cpu_min_cores=_dec(data["cpu"].get("min_cores", "0"), "cpu.min_cores"),
        memory_per_gib_second=_dec(data["memory"].get("per_gib_second"), "memory.per_gib_second"),
        memory_min_mib=int(data["memory"].get("min_mib", 0)),
        notes=tuple(data.get("notes", ())),
    )


def bundled_table_ids() -> list[str]:
    folder = resources.files("renderbench") / "data" / "pricing"
    return sorted(p.name.removesuffix(".toml") for p in folder.iterdir() if p.name.endswith(".toml"))


def load_bundled(table_id: str | None = None, provider: str = "modal") -> TariffTable:
    """Load a bundled table by id, or the newest table for ``provider``."""
    ids = [i for i in bundled_table_ids() if i.startswith(f"{provider}-")]
    if not ids:
        raise PricingError(f"no bundled tariff table for provider {provider!r}")
    chosen = table_id or ids[-1]  # ids end in ISO dates, so lexical order is date order
    if chosen not in ids:
        raise PricingError(f"unknown tariff table {chosen!r}; bundled: {', '.join(ids)}")
    text = (resources.files("renderbench") / "data" / "pricing" / f"{chosen}.toml").read_text("utf-8")
    table = parse_table(tomllib.loads(text))
    if table.id != chosen:
        raise PricingError(f"file {chosen}.toml declares id {table.id!r}")
    return table


__all__ = [
    "PricingError",
    "STALE_AFTER_DAYS",
    "TariffTable",
    "bundled_table_ids",
    "load_bundled",
    "parse_table",
]
