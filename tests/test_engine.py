import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'App'))
import engine, random
M={'v':dict(id='v',name='v',kind='video',folder='Source',duration=10,has_audio=True),'m':dict(id='m',name='m',kind='audio',folder='Source',duration=20,has_audio=True),'r':dict(id='r',name='r',kind='video',folder='References',duration=5,has_audio=True)}
P=engine.Project(engine.blank('t'))
def bad(code,f,*a,**k):
    try: f(*a,**k)
    except engine.EditError as e: assert e.code==code,(e.code,str(e)); return str(e)
    raise AssertionError('no error')
A=lambda who,base=None,now=0,**op: P.apply(who,op,M,base,now)
A('claude',op='add',media='v',id='a'); A('claude',op='split',id='a',at=4,new_id='b')
base=P.d['rev']
A('you',op='trim',id='b',dur=3)
bad('conflict',A,'claude',base,op='set',id='b',props={'volume':.5})
A('claude',base,op='set',id='a',props={'volume':.5})          # untouched clip still editable
assert P.d['clips']['b']['dur']==3
P.holds['a']=100; bad('conflict',A,'claude',P.d['rev'],50,op='delete',id='a'); P.holds.clear()
P.lock('a',True); bad('locked',A,'claude',op='delete',id='a'); bad('locked',A,'you',op='delete',id='a'); P.lock('a',False)
# separate undo: undo claude's volume leaves my trim
P.undo('you','claude'); assert P.d['clips']['a']['volume']==1 and P.d['clips']['b']['dur']==3
bad('invalid',P.undo,'claude','you')
# undoing claude's split must refuse as I changed b later
print(bad('conflict',P.undo,'you','claude'))
P.undo('you','you'); P.undo('you','claude'); assert list(P.d['clips'])==['a'] and P.d['clips']['a']['dur']==10
P.undo('you','claude',redo=True); assert set(P.d['clips'])=={'a','b'}
bad('invalid',A,'you',op='add',media='r'); bad('invalid',A,'you',op='add',media='m',track='V1'); bad('overlap',A,'you',op='add',media='v',start=2)
A('you',op='add',media='v',id='c',start=4.2,dur=2,insert=True); assert P.d['clips']['c']['start']==4 and P.d['clips']['b']['start']==6
A('you',op='caption',text='x',start=5,dur=2,id='k')
A('you',op='delete',ids=['c'],ripple=True); assert P.d['clips']['b']['start']==4 and [c['start'] for c in P.d['clips'].values() if c['track']=='C1']==[4]
for v in ('x',float('nan'),True): bad('invalid',A,'you',op='set',id='a',props={'volume':v})
# random soak: never overlaps, and undoing everything returns to empty
P=engine.Project(engine.blank('t')); random.seed(4); n=0
for i in range(3000):
    ids=list(P.d['clips']); c=random.choice(ids) if ids else 'q'; r=random.random; w=random.choice(['you','claude'])
    op=random.choice([dict(op='add',media='v',start=r()*60,dur=.1+r()*5,insert=r()<.7),dict(op='move',id=c,start=r()*60,track=random.choice(['V1','V2','A1']),insert=True),dict(op='trim',id=c,start=r()*60,dur=r()*6),dict(op='split',id=c,at=r()*60),dict(op='delete',id=c,ripple=r()<.5),dict(op='cut_range',start=r()*20,end=20+r()*5),dict(op='undo'),dict(op='redo')])
    try:
        if op['op'] in('undo','redo'): P.undo('you',w,op['op']=='redo')
        else: P.apply(w,op,M)
        n+=1
    except engine.EditError: pass
    P.no_overlap({'clips':P.d['clips']},engine.TRACKS)
    for k,c in P.d['clips'].items(): assert k==c['id'] and c['dur']>0 and c['start']>=0 and c['in']>=0 and c['in']+c['dur']<=10.05
print('soak ok',n)
P.d['history'][:]=[]; start=repr(sorted(P.d['clips'].items()))
for i in range(150):
    try:P.apply(random.choice(['you','claude']),dict(op='add',media='v',start=r()*200,dur=2,insert=True),M)
    except engine.EditError:pass
while any(not e['undone'] for e in P.d['history']):
    e=[e for e in P.d['history'] if not e['undone']][-1]; P.undo('you',e['author'])
assert repr(sorted(P.d['clips'].items()))==start; print('full undo ok')
