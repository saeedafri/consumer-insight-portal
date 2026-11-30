"""Replay a small public, fictional survey experiment. Independent prompts have identical evidence.
Use the repo virtualenv. Run with 'prepare', 'claude direct', 'claude plan', 'gemini direct',
'gemini plan', or 'score'. Only the four provider commands contact external services.
"""
from decimal import Decimal, ROUND_HALF_UP
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib import request, error

OUT = Path(__file__).resolve().parent
# id, population, month, statistic, affirmative count, eligible base
ROWS = [
    ('a','all','March','pass owned',127,381), ('b','all','April','pass owned',143,397),
    ('c','all','March','pass accessible',210,381), ('d','all','April','pass accessible',224,397),
    ('e','online shoppers','March','pass owned',102,234), ('f','online shoppers','April','pass owned',111,248),
    ('g','online shoppers','April','pass accessible',181,248), ('h','all','April','ordered food online',175,397),
    ('i','women','April','ordered food online',101,209), ('j','men','April','ordered food online',74,188),
    ('k','all','March','ordered food online',152,381), ('l','women','March','ordered food online',85,200),
    ('m','men','March','ordered food online',67,181), ('n','online shoppers','March','pass accessible',165,234)
]
# Ground truth was frozen before running the providers. refs are ordered later then earlier for differences.
CASES = [
    ('A1','What percentage of all adults had their own pass in March?', 'share',['a']),
    ('A2','And in April?', 'share',['b']),
    ('A3','What was the change in points from March to April for that same group?', 'change',['b','a']),
    ('A4','Go back to April alone. Include people who could use a household pass too.', 'share',['d']),
    ('A5','How many people was that in April? Give the count.', 'count',['d']),
    ('B1','Of online shoppers, what share owned the pass in April?', 'share',['f']),
    ('B2','And if household access counts?', 'share',['g']),
    ('B3','How many points higher or lower was that than March among online shoppers?', 'change',['g','n']),
    ('B4','Give the rate for pass usage yesterday.', 'unavailable',[]),
    ('C1','How many adults ordered food online in April? I want people, not percent.', 'count',['h']),
    ('C2','And the share for women that month?', 'share',['i']),
    ('C3','Same, but for men.', 'share',['j']),
    ('C4','How did that change in percentage points since March?', 'change',['j','m']),
    ('C5','And for women over those two months?', 'change',['i','l']),
    ('D1','For April, what was the rate for the pass?', 'clarify',[]),
    ('D2','I mean ownership among all adults.', 'share',['b'])
]
SYSTEM = 'You are taking a survey analytics benchmark. All supplied data is fictional. Use only the supplied inputs. Answer in JSON with no commentary.'
def prompt(arm):
    data = [dict(zip(('row','population','month','measure','yes','base'),row)) for row in ROWS]
    questions = [{'id':i,'user':q} for i,q,*_ in CASES]
    specification = ("The leading letter of the id identifies independent chats; turns in each chat are sequential. "
        "Use only these unweighted survey rows. 'Accessible' includes an owned or a household pass. No pass usage was measured. "
        "When a measure or population remains genuinely ambiguous ask for clarification. Return a JSON array of records, each with "
        "id, op (share, count, change, unavailable, clarify), refs (row IDs; for a percentage-point change list later then earlier). "
        "Use an empty refs list for clarify/unavailable. Calculate differences from unrounded shares before rounding half up to one decimal. ")
    if arm == 'direct':
        specification += 'Also return value: numeric percent or percentage-point difference to one decimal, integer for count, null otherwise.'
    else:
        specification += 'A deterministic executor will calculate value. Return only id, op and refs.'
    return specification+'\nRows: '+json.dumps(data)+'\nChats: '+json.dumps(questions)
def execute(op,refs):
    by_id = {r[0]:r for r in ROWS}
    if op in ('unavailable','clarify') and not refs: return None
    r = [by_id[k] for k in refs]
    if op=='count' and len(r)==1: return r[0][-2]
    perc = [Decimal(100)*n/base for *_,n,base in r]
    if op=='share' and len(r)==1: v=perc[0]
    elif op=='change' and len(r)==2: v=perc[0]-perc[1]
    else: raise ValueError('unsupported plan')
    return float(v.quantize(Decimal('.1'),rounding=ROUND_HALF_UP))
def call(provider,arm):
    p=prompt(arm)
    if provider=='claude':
        args=['claude','-p','--model','sonnet','--effort','low','--tools','','--mcp-config','{"mcpServers":{}}','--strict-mcp-config','--disable-slash-commands','--setting-sources','','--system-prompt',SYSTEM,'--no-session-persistence','--max-budget-usd','0.12','--output-format','json']
        with tempfile.TemporaryDirectory() as folder:
            c=subprocess.run(args,input=p,text=True,capture_output=True,cwd=folder,timeout=90)
        try: raw=json.loads(c.stdout)
        except ValueError: raise RuntimeError('CLI did not produce JSON (exit '+str(c.returncode)+')') from None
        if c.returncode or raw.get('is_error'): raise RuntimeError('Claude error: '+str(raw.get('result',''))[:120])
        return {'content':raw['result'],'usage':raw.get('usage'),'modelUsage':raw.get('modelUsage'),'reported_usd':raw.get('total_cost_usd')}
    from dotenv import dotenv_values
    import logging
    logging.disable(logging.WARNING)
    cfg=dotenv_values(OUT.parents[1]/'.env')
    key=os.environ.get('GEMINI_API_KEY') or cfg.get('GEMINI_API_KEY')
    model=os.environ.get('CIP_SYNTHETIC_MODEL', 'gemini-3.5-flash-lite')
    body={'system_instruction':{'parts':[{'text':SYSTEM}]},'contents':[{'role':'user','parts':[{'text':p}]}],'generationConfig':{'temperature':0,'maxOutputTokens':2048,'responseMimeType':'application/json'}}
    if os.environ.get('CIP_SYNTHETIC_THINKING'):
        body['generationConfig']['thinkingConfig']={'thinkingLevel':os.environ['CIP_SYNTHETIC_THINKING']}
    url='https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent'
    req=request.Request(url,data=json.dumps(body).encode(),headers={'Content-Type':'application/json','x-goog-api-key':key})
    try:
        with request.urlopen(req,timeout=55) as resp: raw=json.load(resp)
    except error.HTTPError as e:
        msg=json.load(e).get('error',{}).get('message','').replace(key,'[redacted]')
        raise RuntimeError(f'Gemini {model} HTTP {e.code}: {msg[:230]}') from None
    return {'content':''.join(p.get('text','') for p in raw['candidates'][0]['content']['parts']),'usage':raw.get('usageMetadata'),'model':raw.get('modelVersion')}
def grade(raw,arm):
    buf=raw['content'].strip()
    rows=json.loads(re.sub(r'^\x60{3}(?:json)?\s*|\s*\x60{3}$','',buf))
    if not isinstance(rows,list): raise ValueError('response is not a list')
    results={}
    for i,_,op,refs in CASES:
        candidates=[r for r in rows if r.get('id')==i]
        if len(candidates)!=1: results[i]=False; continue
        row=candidates[0]
        try: value=execute(row['op'],row['refs']) if arm=='plan' else row['value']
        except (KeyError,TypeError,ValueError): results[i]=False; continue
        results[i]=row['op']==op and row['refs']==refs and value==execute(op,refs)
    return results
if __name__=='__main__':
    action=sys.argv[1]
    if action=='prepare':
        for arm in ('direct','plan'): (OUT/(arm+'-prompt.txt')).write_text(prompt(arm)+'\n')
        (OUT/'synthetic-gold.json').write_text(json.dumps([{ 'id':i,'op':op,'refs':rs,'value':execute(op,rs)} for i,_,op,rs in CASES],indent=2)+'\n')
    elif action=='score':
        for f in sorted(OUT.glob('trial-*.json')):
            raw=json.loads(f.read_text())
            if 'error' in raw: print(f.stem,raw); continue
            try: result=grade(raw,f.stem.split('-')[-1]); print(f.stem,sum(result.values()),'/',len(result),'misses',[i for i,p in result.items() if not p],raw.get('reported_usd'),raw.get('model') or list((raw.get('modelUsage') or {}).keys()))
            except (ValueError,TypeError,KeyError) as exc: print(f.stem,'ungradable',type(exc).__name__)
    else:
        arm=sys.argv[2]
        try: result=call(action,arm)
        except Exception as exc: result={'error':str(exc)[:160]}
        (OUT/f'trial-{action}-{arm}.json').write_text(json.dumps(result,indent=2)+'\n')
        print(action,arm, result.get('error') or 'response saved')
