"""Minimal P0 contracts. No API, model, strategy, or market execution."""
from dataclasses import dataclass
from datetime import datetime, date
from math import isfinite
import re


def parse_aware(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('Timestamp must include a timezone')
    return result


@dataclass(frozen=True)
class ResearchScope:
    etf: str
    benchmark: str
    as_of: str
    dataset_id: str
    taxonomy_version: str

    def __post_init__(self):
        if not all(re.fullmatch(r'\d{6}\.(SZ|SH)', x) for x in (self.etf, self.benchmark)):
            raise ValueError('Explicit exchange-qualified ETF identifiers required')
        parse_aware(self.as_of)
        if not self.dataset_id or not self.taxonomy_version:
            raise ValueError('Dataset and taxonomy versions required')


@dataclass(frozen=True)
class DocumentReference:
    doc_id: str
    source_id: str
    url: str
    content_hash: str
    ingested_at: str
    published_at: str | None
    available_at: str | None
    availability_basis: str
    time_precision: str
    relation_status: str = 'candidate_not_accepted'
    annotation_status: str = 'waiting_review'

    def __post_init__(self):
        parse_aware(self.ingested_at)
        if not self.doc_id or not self.source_id or not re.fullmatch(r'[a-f0-9]{64}',self.content_hash):
            raise ValueError('Document identity, source and sha256 required')
        if not self.url.startswith(('https://','http://')):
            raise ValueError('An observed source URL required')
        for value in (self.published_at,self.available_at):
            if value is not None:
                parse_aware(value)
        if self.available_at is not None and not self.availability_basis:
            raise ValueError('Availability must have a documented basis')

    def knowable_at(self, as_of: str) -> bool:
        # Unknown availability never silently passes a historical cutoff.
        return self.available_at is not None and parse_aware(self.available_at) <= parse_aware(as_of)


@dataclass(frozen=True)
class ETFExposure:
    etf: str
    stock_code: str
    report_period_end: str
    available_at: str
    source_url: str
    weight_pct_nav: float
    mapping_kind: str = 'disclosed_fund_holdings_not_current_index_constituents'

    def __post_init__(self):
        date.fromisoformat(self.report_period_end)
        parse_aware(self.available_at)
        if not isfinite(self.weight_pct_nav) or not 0 <= self.weight_pct_nav <= 100:
            raise ValueError('Invalid disclosed weight')

    def knowable_at(self, as_of: str) -> bool:
        return parse_aware(self.available_at) <= parse_aware(as_of)


@dataclass(frozen=True)
class MarketDaily:
    symbol: str
    date: str
    open: float
    close: float
    high: float
    low: float
    volume_provider_raw: float
    amount_cny: float | None
    retrieved_at: str
    adjustment: str = 'none_fqt0'

    def __post_init__(self):
        date.fromisoformat(self.date)
        parse_aware(self.retrieved_at)
        if not all(isfinite(x) and x > 0 for x in (self.open,self.close,self.high,self.low)):
            raise ValueError('Invalid price')
        if not self.low <= min(self.open,self.close) <= max(self.open,self.close) <= self.high:
            raise ValueError('Invalid OHLC bounds')
        if not isfinite(self.volume_provider_raw) or self.volume_provider_raw < 0:
            raise ValueError('Invalid provider volume')
        if self.amount_cny is not None and (not isfinite(self.amount_cny) or self.amount_cny < 0):
            raise ValueError('Invalid amount')


@dataclass(frozen=True)
class QuoteSpan:
    quote: str
    start: int
    end: int

    def validate_against(self, body: str) -> None:
        if not 0 <= self.start < self.end <= len(body) or body[self.start:self.end] != self.quote:
            raise ValueError('Quote must match the referenced document version')
