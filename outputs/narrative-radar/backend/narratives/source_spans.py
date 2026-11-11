"""LLM selects frozen source IDs; the host alone recovers exact original quotation."""
from copy import deepcopy
import re
from typing import Literal
from pydantic import Field,create_model

from backend.text.extraction_v02 import CausalEdge,StrictModel
from backend.narratives.discovery import RelationGateItem,validate_gate


class GateSpanItem(StrictModel):
    relation_kind:RelationGateItem.model_fields['relation_kind'].annotation
    span_id:str=Field(pattern=r'^source-\d+$')
    rationale:str=Field(min_length=1,max_length=500)


class GateSpans(StrictModel):
    schema_version:Literal['narrative-source-span-gate-v0.1']
    items:list[GateSpanItem]=Field(max_length=4)


fields={k:(v.annotation,deepcopy(v)) for k,v in CausalEdge.model_fields.items() if k not in {'evidence_quotes','attribution_quotes'}}
fields.update(evidence_span_ids=(list[str],Field(min_length=1,max_length=4)),attribution_span_ids=(list[str],Field(max_length=4)))
EdgeSpans=create_model('EdgeSpans',__base__=StrictModel,**fields)


class DiscoverySpans(StrictModel):
    schema_version:Literal['narrative-source-span-discovery-v0.1']
    causal_edges:list[EdgeSpans]=Field(max_length=2)
    abstention_reasons:list[str]=Field(max_length=8)


def source_spans(document):
    body=document['body'];endpoints=[m.end() for m in re.finditer('[。！？]',body)]
    if not endpoints or endpoints[-1]<len(body):endpoints.append(len(body))
    sentences=[];start=0
    for end in endpoints:
        left=start
        while left<end and body[left].isspace():left+=1
        right=end
        while right>left and body[right-1].isspace():right-=1
        if left<right:sentences.append((left,right))
        start=end
    options=sentences+[(a[0],b[1]) for a,b in zip(sentences,sentences[1:])]
    rows=[];seen=set()
    for start,end in sorted(options):
        if (start,end) in seen or end-start>1200:continue
        seen.add((start,end));text=body[start:end]
        if body.count(text)!=1:continue
        rows.append({'span_id':'source-'+str(len(rows)),'start':start,'end':end,'quote':text,'body_hash':document['body_hash']})
    return rows


def exact_table(document,spans):
    table={}
    for s in spans:
        if s['span_id'] in table or s['body_hash']!=document['body_hash'] or document['body'][s['start']:s['end']]!=s['quote']:
            raise ValueError('Frozen source span changed')
        table[s['span_id']]=s
    return table


def recover_gate(raw,document,spans):
    parsed=GateSpans.model_validate(raw).model_dump();table=exact_table(document,spans)
    result={'schema_version':'narrative-relation-gate-v0.1','items':[]}
    for item in parsed['items']:
        if item['span_id'] not in table:raise ValueError('Unknown source span ID')
        result['items'].append({'relation_kind':item['relation_kind'],'quote':table[item['span_id']]['quote'],'rationale':item['rationale']})
    result=validate_gate(result,document)
    for item,original in zip(result['items'],parsed['items']):item['source_span_id']=original['span_id']
    return result


def recover_edges(raw,document,spans,gate=None):
    parsed=DiscoverySpans.model_validate(raw).model_dump();table=exact_table(document,spans)
    result={'schema_version':'narrative-discovery-v0.1','causal_edges':[],'abstention_reasons':parsed['abstention_reasons']}
    for edge in parsed['causal_edges']:
        edge=dict(edge)
        for ids,quotes in [('evidence_span_ids','evidence_quotes'),('attribution_span_ids','attribution_quotes')]:
            selected=edge.pop(ids)
            if len(set(selected))!=len(selected) or any(i not in table for i in selected):raise ValueError('Unknown or duplicate source span ID')
            if ids=='evidence_span_ids' and gate is not None and any(i not in {
                    g['source_span_id'] for g in gate['items'] if g['relation_kind']=='causal_explanation'} for i in selected):
                raise ValueError('Evidence references must use the selected causal gate spans')
            edge[quotes]=[table[i]['quote'] for i in selected]
        result['causal_edges'].append(edge)
    return result
