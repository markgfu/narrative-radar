"""Candidate-only narrative/target-tone/affect contract; no production metric binding."""
from typing import Annotated, Literal
import re
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from backend.text.corpus import digest
from backend.domain.schemas import QuoteSpan

Text = Annotated[str, StringConstraints(min_length=1, max_length=800)]
Quotes = Annotated[list[Text], Field(min_length=1, max_length=3)]
Chain = Annotated[list[Text], Field(min_length=1, max_length=4)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class CausalEdge(StrictModel):
    cause: Text
    effect: Text
    mechanism: Literal['N1','N2','N3','N4','OTHER']
    support_type: Literal['explicit','implied']
    relation_sign: Literal['positive','negative','unspecified']
    mode: Literal['affirmed','negated','conditional','uncertain']
    time_orientation: Literal['past','present','future','unspecified']
    epistemic_commitment: Literal['asserted','possible','uncommitted']
    condition_text: Text | None
    source_chain: Chain
    author_stance: Literal['endorses','rejects','reports','mixed','unknown']
    evidence_quotes: Quotes
    attribution_quotes: Annotated[list[Text], Field(max_length=2)]


class ObjectTone(StrictModel):
    target: Text
    tone: Literal['favorable','unfavorable','explicit_neutral','no_evaluative_content','mixed','undetermined']
    source_chain: Chain
    evidence_quotes: Quotes
    attribution_quotes: Annotated[list[Text], Field(max_length=2)]


class AffectReference(StrictModel):
    experiencer: Text
    experiencer_scope: Literal['named_person','reported_group','writer','unresolved']
    expression: Text
    label: Literal['worry','fear','panic','optimism','joy','anger','disappointment','other']
    reference_status: Literal['present','negated','attenuated','uncertain']
    perspective: Literal['reported_attributed_affect','self_report','writer_expression','undetermined']
    source_chain: Chain
    evidence_quotes: Quotes
    attribution_quotes: Annotated[list[Text], Field(max_length=2)]


class Extraction(StrictModel):
    schema_version: Literal['text-extraction-candidate-v0.2']
    narrative_status: Literal['has_causal_explanation','none','undetermined']
    causal_edges: Annotated[list[CausalEdge], Field(max_length=6)]
    object_tones: Annotated[list[ObjectTone], Field(max_length=5)]
    affect_status: Literal['references_detected','no_explicit_expression','undetermined']
    affect_references: Annotated[list[AffectReference], Field(max_length=5)]
    abstention_reasons: Annotated[list[Text], Field(max_length=8)]


class ExplicitCausalEdge(CausalEdge):
    support_type: Literal['explicit']


class GatedExtraction(Extraction):
    """Stage-two runtime limits, not a redefinition of the v0.2 source meanings."""
    causal_edges: Annotated[list[ExplicitCausalEdge], Field(max_length=2)]


def locate_quote(quote, body):
    """Resolve only a unique exact substring. Never normalize or guess the first occurrence."""
    if not isinstance(quote, str) or not quote:
        raise ValueError('Nonempty exact quotation required')
    starts = []
    pos = 0
    while (hit := body.find(quote, pos)) >= 0:
        starts.append(hit)
        pos = hit + 1
    if len(starts) != 1:
        raise ValueError('Quote missing or ambiguous; include more original context')
    span = {'quote':quote,'start':starts[0],'end':starts[0]+len(quote)}
    QuoteSpan(**span).validate_against(body)
    return span


def compile_candidate(raw, document, scope):
    parsed = Extraction.model_validate(raw)
    if digest(document['body']) != document['body_hash']:
        raise ValueError('Input body version changed')
    if (parsed.narrative_status == 'has_causal_explanation') != bool(parsed.causal_edges):
        raise ValueError('Narrative presence must agree with returned edges')
    if (parsed.affect_status == 'references_detected') != bool(parsed.affect_references):
        raise ValueError('Affect reference status must agree with returned records')
    if (parsed.narrative_status == 'undetermined' or parsed.affect_status == 'undetermined') and not parsed.abstention_reasons:
        raise ValueError('Undetermined requires a reason')
    result = parsed.model_dump()
    quote_count = 0
    for group in ('causal_edges','object_tones','affect_references'):
        for i, record in enumerate(result[group]):
            if record['source_chain'][0] != '本文作者':
                raise ValueError('Source chain convention starts at the document author')
            if len(record['source_chain']) > 1 and not record['attribution_quotes']:
                raise ValueError(f'{group}:{i+1}: attributed source requires a source-introducing span')
            if group == 'object_tones' and any(code not in document['body']
                for code in re.findall(r'(?<!\d)\d{6}(?!\d)',record['target'])):
                raise ValueError(f'{group}:{i+1}: target stock code is absent from the source body')
            if group == 'causal_edges' and (record['mode']=='conditional') != (record['condition_text'] is not None):
                raise ValueError('Conditional mode and condition text must agree')
            if group == 'causal_edges' and record['condition_text'] is not None:
                if not any(record['condition_text'] in q for q in record['evidence_quotes']):
                    raise ValueError('Condition must be stated in the evidence, not invented')
            if group == 'affect_references' and not any(record['expression'] in q for q in record['evidence_quotes']):
                raise ValueError('Affect expression must appear in the supporting original span')
            record['record_id'] = group + ':' + str(i+1)
            record['evidence'] = [locate_quote(q, document['body']) for q in record.pop('evidence_quotes')]
            record['attribution_evidence'] = [locate_quote(q, document['body']) for q in record.pop('attribution_quotes')]
            quote_count += len(record['evidence']) + len(record['attribution_evidence'])
            record['fact_verification'] = 'not_checked'
    result.update(doc_id=document['doc_id'],body_hash=document['body_hash'],url=document['url'],
        target_etf=scope['etf'],as_of=scope['as_of'],
        etf_link_basis='semiconductor_candidate_pool_not_validated_exposure',
        offset_resolved_by='deterministic_unique_exact_quote_not_model_guessed_position',
        quote_checks_passed=quote_count,coverage='selected_relations_not_exhaustive',
        review_status='model_candidate_waiting_Codex_review',human_gold=False,metric_eligible=False,
        quantitative_VAD_enabled=False,A_S_G_enabled=False)
    return result
