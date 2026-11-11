"""Two-step candidate discovery contract, separate from the old extraction meanings."""
from typing import Literal
from pydantic import Field
from backend.text.extraction_v02 import StrictModel, CausalEdge, locate_quote, compile_candidate


class RelationGateItem(StrictModel):
    relation_kind: Literal['causal_explanation','cooccurrence','purpose','definition',
                           'evidential_justification','contractual_trigger','undetermined']
    quote: str = Field(min_length=1, max_length=1200)
    rationale: str = Field(min_length=1, max_length=500)


class RelationGate(StrictModel):
    schema_version: Literal['narrative-relation-gate-v0.1']
    items: list[RelationGateItem] = Field(max_length=8)


class DiscoveredEdges(StrictModel):
    schema_version: Literal['narrative-discovery-v0.1']
    causal_edges: list[CausalEdge] = Field(max_length=4)
    abstention_reasons: list[str] = Field(max_length=8)


def validate_gate(raw, document):
    result = RelationGate.model_validate(raw).model_dump()
    for item in result['items']:
        item['span'] = locate_quote(item['quote'], document['body'])
    return result


def compile_discovery(raw, gate, document, scope):
    parsed = DiscoveredEdges.model_validate(raw).model_dump()
    allowed = [i['quote'] for i in gate['items'] if i['relation_kind'] == 'causal_explanation']
    for edge in parsed['causal_edges']:
        if edge['support_type'] != 'explicit':
            raise ValueError('Implied relations remain pending; this workflow admits explicit candidates only')
        if not any(q in a or a in q for q in edge['evidence_quotes'] for a in allowed):
            raise ValueError('Second-step edge is outside first-step causal-explanation spans')
    old = {'schema_version':'text-extraction-candidate-v0.2',
           'narrative_status':'has_causal_explanation' if parsed['causal_edges'] else 'none',
           'causal_edges':parsed['causal_edges'], 'object_tones':[],
           'affect_status':'no_explicit_expression', 'affect_references':[],
           'abstention_reasons':parsed['abstention_reasons']}
    compiled = compile_candidate(old, document, scope)
    for edge in compiled['causal_edges']:
        edge['relation_kind'] = 'causal_explanation'
    compiled.update(discovery_schema='narrative-discovery-v0.1',
        gate_schema='narrative-relation-gate-v0.1', semantic_gate_automatically_certified=False,
        review_status='two_step_model_candidate_waiting_review',affect_status='undetermined',
        affect_assessment='not_performed_in_causal_only_workflow',object_tone_assessment='not_performed')
    compiled['abstention_reasons'].append('因果发现流程未评估情绪与对象语气；空列表不代表没有情绪表达。')
    return compiled
